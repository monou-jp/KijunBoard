# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""CSV・帳票・ZIP出力・バックアップ・管理画面・API"""
import csv
import datetime as dt
import io
import json
import os
import secrets
import tempfile
import zipfile
from urllib.parse import quote

import bottle
from bottle import request, response, abort

import config
import csvio
import backup
from core import (app, render, require, current_user, audit, flash, go, f, fint, fdate, q,
                  hash_pw, pw_policy_error, upload_path, client_ip, revoke_sessions)
from models import (db, User, Setting, Master, AuditLog, ChecklistItemMaster, Filing,
                    FilingRequirement, RequirementTemplate, Evidence, FilingDocument, Assignment,
                    Staff, ReportCycle, ReportItem, Judgment, Finding, DEFAULT_SETTINGS,
                    DEFAULT_MASTERS, ROLES, Session, get_setting, set_setting, now)
import judge


def _attach(data, filename, ctype):
    response.content_type = ctype
    response.set_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(filename)}")
    return data


# ---------------------------------------------------------------- CSV
IMPORT_ROLE = {"training": "submitter", "committee": "submitter"}


@app.get("/csv")
@require("viewer")
def csv_page():
    return render("csv.html", specs=csvio.SPECS, export_only=csvio.EXPORT_ONLY, result=None)


@app.get("/csv/export/<kind>")
@require("viewer")
def csv_export(kind):
    if kind == "audit" and not current_user().can("admin"):
        abort(403)
    if kind not in csvio.SPECS and kind not in csvio.EXPORT_ONLY and kind != "audit":
        abort(404)
    data = csvio.export(kind)
    audit("export", "csv", kind)
    return _attach(data, f"kijunboard_{kind}_{dt.date.today():%Y%m%d}.csv", "text/csv; charset=utf-8")


@app.get("/csv/template/<kind>")
@require("viewer")
def csv_template(kind):
    if kind not in csvio.SPECS:
        abort(404)
    return _attach(csvio.template_csv(kind), f"kijunboard_{kind}_template.csv", "text/csv; charset=utf-8")


@app.post("/csv/import/<kind>")
@require("submitter")
def csv_import(kind):
    if kind not in csvio.SPECS:
        abort(404)
    if not current_user().can(IMPORT_ROLE.get(kind, "editor")):
        abort(403)
    up = request.files.get("file")
    if not up or not up.raw_filename:
        flash("ファイルを選択してください", "danger")
        go("/csv")
    try:
        text = csvio.decode(up.file.read())
    except ValueError as e:
        flash(str(e), "danger")
        go("/csv")
    rows = csvio.read_rows(kind, text)
    dry = f("dry_run") == "1"
    added, updated, errors = csvio.import_rows(kind, rows, dry_run=dry)
    if not dry:
        audit("import", "csv", kind, f"add={added} update={updated} errors={len(errors)}")
        judge.refresh_all(user=current_user())
    result = dict(kind=kind, label=csvio.SPECS[kind]["label"], added=added, updated=updated,
                  errors=errors[:200], total=len(rows), dry=dry)
    return render("csv.html", specs=csvio.SPECS, export_only=csvio.EXPORT_ONLY, result=result)


# ---------------------------------------------------------------- 帳票（印刷・PDF）
def _filing_pack(fl):
    judge.refresh_filing(fl)
    st, reasons = judge.filing_status(fl)
    reqs = list(fl.reqs.where(FilingRequirement.active == True).join(RequirementTemplate)
                .order_by(RequirementTemplate.sort))
    return dict(fl=fl, st=st, reasons=reasons, reqs=reqs,
                assigns=[a for a in fl.assignments if a.active_on(dt.date.today())],
                docs=list(fl.documents.order_by(FilingDocument.doc_date)),
                findings=list(fl.findings))


@app.get("/print/ledger")
@require("viewer")
def print_ledger():
    judge.refresh_all()
    rows = [(fl, *judge.filing_status(fl)) for fl in Filing.select().order_by(Filing.category, Filing.name)]
    audit("print", "ledger")
    return render("print/ledger.html", rows=rows)


@app.get("/print/filing/<fid:int>")
@require("viewer")
def print_filing(fid):
    fl = Filing.get_or_none(id=fid) or abort(404)
    audit("print", "filing", fid)
    return render("print/filing.html", packs=[_filing_pack(fl)], title=f"施設基準個票 {fl.name}")


@app.get("/print/inspection")
@require("viewer")
def print_inspection():
    """適時調査用：算定中の全施設基準の個票をまとめて"""
    packs = [_filing_pack(fl) for fl in Filing.select().where(Filing.status == "算定中")
             .order_by(Filing.category, Filing.name)]
    audit("print", "inspection_pack")
    return render("print/filing.html", packs=packs, title="適時調査 準備資料（施設基準別 要件・根拠資料一覧）")


@app.get("/print/staff")
@require("viewer")
def print_staff():
    today = dt.date.today()
    rows = [a for a in Assignment.select().join(Filing).where(Filing.status == "算定中")
            .order_by(Filing.name, Assignment.role) if a.active_on(today)]
    audit("print", "staff_assignments", "", f"n={len(rows)}")
    return render("print/staff.html", rows=rows)


@app.get("/print/report/<year:int>")
@require("viewer")
def print_report(year):
    c = ReportCycle.get_or_none(ReportCycle.year == year) or abort(404)
    judge.refresh_all()
    filings = [(fl, *judge.filing_status(fl)) for fl in Filing.select().where(Filing.status == "算定中")
               .order_by(Filing.category, Filing.name)]
    return render("print/report.html", c=c, items=list(c.items.order_by(ReportItem.sort)), filings=filings)


# ---------------------------------------------------------------- 根拠資料ZIP
def _safe(s):
    for ch in '\\/:*?"<>|':
        s = s.replace(ch, "_")
    return s.strip()[:60] or "_"


def _build_zip(filings):
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".zip")
    tmp.close()
    index = []
    with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED) as z:
        for fl in filings:
            base = _safe(fl.name)
            for d in fl.documents:
                p = upload_path(d.stored_name) if d.stored_name else None
                arc = f"{base}/00_届出書類/{_safe(d.kind)}_{d.id}_{_safe(d.file_name)}" if p and os.path.exists(p) else ""
                if arc:
                    z.write(p, arc)
                index.append([fl.name, "届出書類", d.kind, d.title, d.doc_date or "", "", arc or "（ファイルなし）"])
            reqs = list(fl.reqs.where(FilingRequirement.active == True).join(RequirementTemplate)
                        .order_by(RequirementTemplate.sort))
            for i, fr in enumerate(reqs, 1):
                evs = list(fr.evidences)
                if not evs:
                    index.append([fl.name, fr.req.title, "", "（根拠資料未登録）", "", "", ""])
                for e in evs:
                    p = upload_path(e.stored_name) if e.stored_name else None
                    arc = ""
                    if p and os.path.exists(p):
                        arc = f"{base}/{i:02d}_{_safe(fr.req.title)}/{e.id}_{_safe(e.file_name)}"
                        z.write(p, arc)
                    index.append([fl.name, fr.req.title, e.kind, e.title, e.doc_date or "", e.valid_until or "",
                                  arc or "（紙保管・ファイルなし）"])
        buf = io.StringIO()
        buf.write("﻿")
        w = csv.writer(buf, lineterminator="\r\n")
        w.writerow(["施設基準", "要件", "種類", "資料名", "作成日", "有効期限", "ZIP内パス"])
        w.writerows(index)
        z.writestr("00_根拠資料一覧.csv", buf.getvalue().encode("utf-8"))
    return tmp.name


@app.get("/export/evidence/<fid:int>")
@require("viewer")
def export_evidence_one(fid):
    fl = Filing.get_or_none(id=fid) or abort(404)
    return _send_zip(_build_zip([fl]), f"根拠資料_{_safe(fl.name)}_{dt.date.today():%Y%m%d}.zip", fl.name)


@app.get("/export/evidence")
@require("viewer")
def export_evidence_all():
    fls = list(Filing.select().where(Filing.status == "算定中").order_by(Filing.name))
    return _send_zip(_build_zip(fls), f"根拠資料_全施設基準_{dt.date.today():%Y%m%d}.zip", "all")


def _send_zip(path, name, what):
    audit("export", "evidence_zip", "", what)
    with open(path, "rb") as fp:
        data = fp.read()
    os.remove(path)
    return _attach(data, name, "application/zip")


# ---------------------------------------------------------------- 管理: ユーザー
@app.get("/admin/users")
@require("admin")
def admin_users():
    return render("admin_users.html", rows=list(User.select().order_by(User.active.desc(), User.dept, User.name)))


@app.route("/admin/users/new", method=["GET", "POST"])
@app.route("/admin/users/<uid:int>", method=["GET", "POST"])
@require("admin")
def admin_user_form(uid=None):
    u = User.get_or_none(id=uid) if uid else None
    if uid and u is None:
        abort(404)
    if request.method == "POST":
        if config.DEMO_MODE and u is not None:
            flash("デモモードでは既存ユーザーを変更できません（新規作成は可能）", "warning")
            go("/admin/users")
        role = f("role")
        if role not in dict(ROLES):
            abort(400)
        if u is None:
            if not f("username") or not f("name") or User.get_or_none(User.username == f("username")):
                flash("ユーザー名が空か重複しています", "danger")
                go("/admin/users/new")
            err = pw_policy_error(f("password"))
            if err:
                flash(err, "danger")
                go("/admin/users/new")
            u = User.create(username=f("username"), name=f("name"), dept=f("dept"), role=role,
                            password_hash=hash_pw(f("password")), must_change_pw=True)
            audit("create", "user", u.id, f"{u.username} role={role}")
        else:
            me = current_user()
            if u.id == me.id and (role != "admin" or f("active") != "1"):
                flash("自分自身の管理者権限・有効状態は変更できません", "danger")
                go(f"/admin/users/{u.id}")
            before = f"role={u.role} active={u.active}"
            was_active, was_role = u.active, u.role
            u.name, u.dept, u.role, u.active = f("name") or u.name, f("dept"), role, f("active") == "1"
            if f("password"):
                err = pw_policy_error(f("password"))
                if err:
                    flash(err, "danger")
                    go(f"/admin/users/{u.id}")
                u.password_hash, u.must_change_pw = hash_pw(f("password")), True
                u.locked_until, u.failed_count = None, 0
            u.save()
            # 無効化・権限変更・パスワードリセット時は既存のログイン状態を破棄する
            if f("password") or (was_active and not u.active) or was_role != u.role:
                revoke_sessions(u)
            audit("update", "user", u.id, f"{before} → role={u.role} active={u.active}"
                  + (" password_reset" if f("password") else ""))
        flash("保存しました")
        go("/admin/users")
    from models import master_labels
    return render("admin_user_form.html", u=u, depts=master_labels("dept"))


# ---------------------------------------------------------------- 管理: 設定・マスタ
SETTING_RANGES = {"fiscal_start_month": (1, 12), "warn_days": (0, 365), "qual_warn_days": (0, 730),
                  "report_month": (1, 12), "report_day": (1, 31)}

SETTING_LABELS = [
    ("hospital_name", "病院名", "text", ""),
    ("bed_count", "許可病床数（参考表示用）", "text", ""),
    ("fiscal_start_month", "年度の開始月", "number", "研修回数の「今年度」集計に使用"),
    ("warn_days", "要注意にする日数（期限の何日前から）", "number", ""),
    ("qual_warn_days", "資格期限の要注意日数", "number", ""),
    ("report_month", "定例報告の期限（月）", "number", "サンプル値。毎年、地方厚生局の案内で確認してください"),
    ("report_day", "定例報告の期限（日）", "number", "同上"),
    ("login_banner", "ログイン画面のお知らせ", "text", ""),
]


@app.route("/admin/settings", method=["GET", "POST"])
@require("admin")
def admin_settings():
    if request.method == "POST":
        for k, (lo, hi) in SETTING_RANGES.items():
            try:
                ok = lo <= int(f(k)) <= hi
            except ValueError:
                ok = False
            if not ok:
                label = dict((x[0], x[1]) for x in SETTING_LABELS)[k]
                flash(f"「{label}」は {lo}〜{hi} の整数で入力してください", "danger")
                go("/admin/settings")
        changes = {}
        for k, *_ in SETTING_LABELS:
            v = f(k)
            if v != get_setting(k):
                changes[k] = [get_setting(k), v]
                set_setting(k, v)
        if f("regen_api") == "1":
            set_setting("api_token", secrets.token_urlsafe(32))
            changes["api_token"] = "regenerated"
        if f("clear_api") == "1":
            set_setting("api_token", "")
            changes["api_token"] = "cleared"
        audit("update", "settings", "", changes)
        flash("設定を保存しました")
        go("/admin/settings")
    vals = {k: get_setting(k) for k, *_ in SETTING_LABELS}
    return render("admin_settings.html", labels=SETTING_LABELS, vals=vals,
                  api_token=get_setting("api_token"))


MASTER_KINDS = [("category", "施設基準の区分"), ("qualification", "資格"), ("job_type", "職種"),
                ("dept", "部署"), ("evidence_kind", "根拠資料の種類"), ("doc_kind", "届出書類の種類")]


@app.route("/admin/masters", method=["GET", "POST"])
@require("admin")
def admin_masters():
    if request.method == "POST":
        act = f("act")
        if act == "add" and f("label") and f("kind") in dict(MASTER_KINDS):
            m = Master.create(kind=f("kind"), label=f("label"), sort=fint("sort", 99))
            audit("create", "master", m.id, f"{m.kind}: {m.label}")
        elif act == "toggle":
            m = Master.get_or_none(id=fint("id")) or abort(404)
            m.active = not m.active
            m.save()
            audit("update", "master", m.id, f"active={m.active}")
        elif act == "rename":
            m = Master.get_or_none(id=fint("id")) or abort(404)
            audit("update", "master", m.id, f"{m.label} → {f('label')}")
            m.label, m.sort = f("label") or m.label, fint("sort", m.sort)
            m.save()
        elif act == "checklist_add" and f("label"):
            ChecklistItemMaster.create(title=f("label"), sort=fint("sort", 99), is_sample=False)
            audit("create", "checklist_master", "", f("label"))
        elif act == "checklist_del":
            c = ChecklistItemMaster.get_or_none(id=fint("id")) or abort(404)
            audit("delete", "checklist_master", c.id, c.title)
            c.delete_instance()
        go("/admin/masters#" + (f("kind") or "checklist"))
    data = {k: list(Master.select().where(Master.kind == k).order_by(Master.sort, Master.id)) for k, _ in MASTER_KINDS}
    return render("admin_masters.html", kinds=MASTER_KINDS, data=data,
                  checklist=list(ChecklistItemMaster.select().order_by(ChecklistItemMaster.sort)))


@app.get("/admin/audit")
@require("admin")
def admin_audit():
    query = AuditLog.select().order_by(AuditLog.ts.desc())
    if q("user"):
        query = query.where(AuditLog.username.contains(q("user")))
    if q("action"):
        query = query.where(AuditLog.action == q("action"))
    if q("target"):
        query = query.where(AuditLog.target.contains(q("target")))
    if q("from"):
        query = query.where(AuditLog.ts >= q("from"))
    if q("to"):
        query = query.where(AuditLog.ts < q("to") + " 99")
    try:
        page = max(1, int(q("page") or 1))
    except ValueError:
        page = 1
    total = query.count()
    rows = list(query.paginate(page, 100))
    actions = [a.action for a in AuditLog.select(AuditLog.action).distinct()]
    return render("admin_audit.html", rows=rows, page=page, total=total, actions=actions, qs=request.query)


# ---------------------------------------------------------------- 管理: バックアップ
@app.get("/admin/backup")
@require("admin")
def admin_backup():
    orphans = backup.orphan_uploads()
    return render("admin_backup.html", rows=backup.list_backups(), orphans=len(orphans),
                  orphan_size=sum(sz for _, sz in orphans))


@app.post("/admin/backup/create")
@require("admin")
def admin_backup_create():
    p = backup.create_backup()
    backup.prune(keep=60)
    audit("backup", "system", "", os.path.basename(p))
    flash(f"バックアップを作成しました: {os.path.basename(p)}")
    go("/admin/backup")


@app.get("/admin/backup/download/<name>")
@require("admin")
def admin_backup_download(name):
    if not backup.is_backup_name(name):
        abort(400)
    audit("download", "backup", "", name)
    return bottle.static_file(name, root=config.BACKUP_DIR, download=name)


@app.post("/admin/backup/restore")
@require("admin")
def admin_backup_restore():
    if config.DEMO_MODE:
        abort(403, "デモモードでは復元できません")
    if f("confirm") != "復元":
        flash("確認欄に「復元」と入力してください", "danger")
        go("/admin/backup")
    up = request.files.get("file")
    name = f("name")
    tmp_path = None
    if up and up.raw_filename:
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".zip")
        while True:
            chunk = up.file.read(1024 * 1024)
            if not chunk:
                break
            tmp.write(chunk)
        tmp.close()
        path = tmp_path = tmp.name
        src_name = os.path.basename(up.raw_filename)
    elif backup.is_backup_name(name) and os.path.isfile(os.path.join(config.BACKUP_DIR, name)):
        path = os.path.join(config.BACKUP_DIR, name)
        src_name = name
    else:
        flash("復元するファイルを指定してください", "danger")
        go("/admin/backup")
    me = current_user().username
    try:
        backup.validate(path)
        db.close()
        before = backup.restore(path)
    except (ValueError, OSError, zipfile.BadZipFile) as e:
        flash(f"復元できませんでした: {e}", "danger")
        go("/admin/backup")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)
    db.connect(reuse_if_open=True)
    from models import init_db
    init_db()
    # バックアップ時点のログイン状態は引き継がない
    Session.delete().execute()
    AuditLog.create(username=me, action="restore", target="system", ip=client_ip(),
                    detail=f"from={src_name} before={os.path.basename(before)}")
    flash(f"復元しました（復元前のデータは {os.path.basename(before)} に保存）。再ログインしてください", "warning")
    go("/login")


@app.post("/admin/uploads/cleanup")
@require("admin")
def admin_uploads_cleanup():
    """記録が削除され、どこからも参照されていない添付ファイルを削除する（事前に自動バックアップ）"""
    files = backup.orphan_uploads()
    if not files:
        flash("整理対象のファイルはありません")
        go("/admin/backup")
    if f("confirm") != "削除":
        flash("確認欄に「削除」と入力してください", "danger")
        go("/admin/backup")
    p = backup.create_backup(label="before-cleanup")
    n, size = backup.remove_orphans(files)
    audit("delete", "orphan_uploads", "", f"files={n} bytes={size} backup={os.path.basename(p)}")
    flash(f"未参照ファイル {n}件（{size / 1024 / 1024:.1f}MB）を削除しました。削除前の状態は {os.path.basename(p)} に保存しています")
    go("/admin/backup")


@app.post("/admin/demo-reset")
@require("admin")
def admin_demo_reset():
    if not config.DEMO_MODE:
        abort(403, "デモモードではありません")
    import demo
    demo.reset_demo()
    go("/login")


# ---------------------------------------------------------------- API（同シリーズ製品・院内ツール連携用）
def _api_token_ok():
    # environ を直接読む（不正なバイト列でもヘッダ復号エラーにならないように）
    tok = request.environ.get("HTTP_X_API_TOKEN", "")
    st = get_setting("api_token")
    return bool(st and tok and secrets.compare_digest(tok.encode("latin-1", "replace"), st.encode()))


def _api_user():
    if _api_token_ok():
        return "api"
    from core import current_user as cu
    u = cu()
    return u.username if u else None


@app.get("/api/v1/summary")
def api_summary():
    who = _api_user()
    if not who:
        abort(401, "認証が必要です")
    judge.refresh_all()
    out = []
    for fl in Filing.select().order_by(Filing.name):
        st, reasons = judge.filing_status(fl)
        out.append({"id": fl.id, "name": fl.name, "category": fl.category, "receipt_no": fl.receipt_no,
                    "status": fl.status, "judgement": st, "reasons": reasons,
                    "requirements": [{"title": fr.req.title, "kind": fr.req.kind, "status": fr.status,
                                      "reason": fr.status_reason,
                                      "next_due": fr.next_due.isoformat() if fr.next_due else None}
                                     for fr in fl.reqs.where(FilingRequirement.active == True)]})
    AuditLog.create(username=who, action="api", target="summary", ip=client_ip())
    response.content_type = "application/json; charset=utf-8"
    return json.dumps({"hospital": get_setting("hospital_name"), "generated": now().isoformat(),
                       "filings": out}, ensure_ascii=False)


@app.post("/api/v1/import/<kind>")
def api_import(kind):
    """同シリーズ製品からの取込（研修・委員会・実績値）。本文にCSV、X-API-Token必須"""
    if not _api_token_ok():
        abort(401, "APIトークンが不正です")
    if kind not in ("training", "committee", "metric_values"):
        abort(404)
    try:
        text = csvio.decode(request.body.read())
    except ValueError as e:
        abort(400, str(e))
    dry = request.query.get("dry_run") == "1"
    added, updated, errors = csvio.import_rows(kind, csvio.read_rows(kind, text), dry_run=dry)
    if dry:
        response.content_type = "application/json; charset=utf-8"
        return json.dumps({"dry_run": True, "added": added, "updated": updated, "errors": errors},
                          ensure_ascii=False)
    judge.refresh_all()
    AuditLog.create(username="api", action="import", target="csv", target_id=kind,
                    detail=f"add={added} update={updated} errors={len(errors)}", ip=client_ip())
    response.content_type = "application/json; charset=utf-8"
    return json.dumps({"added": added, "updated": updated, "errors": errors}, ensure_ascii=False)


@app.get("/healthz")
def healthz():
    """死活監視用（認証不要・個人情報を含まない）"""
    db.execute_sql("SELECT 1")
    response.content_type = "text/plain; charset=utf-8"
    return "ok"


@app.get("/static/<path:path>")
def static(path):
    return bottle.static_file(path, root=os.path.join(config.BASE_DIR, "static"))
