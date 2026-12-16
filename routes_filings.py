# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""施設基準台帳・要件インスタンス・根拠資料・届出書類"""
import datetime as dt
import json

from bottle import request, abort

from core import (app, render, require, current_user, audit, diff, flash, go, f, fint,
                  fdate, q, save_upload, send_upload, safe_back, fobj)
from models import (Filing, FilingRequirement, StandardTemplate, Edition, RequirementTemplate,
                    Judgment, Evidence, FilingDocument, Deadline, Assignment, Task, StaffAlert,
                    Finding, User, FILING_STATUS, master_labels, now)
import judge


def instantiate(filing, template):
    """テンプレートの要件を届出に展開（既存の active 要件は旧版としてアーカイブ）"""
    old = list(filing.reqs.where(FilingRequirement.active == True))
    old_by_title = {fr.req.title: fr for fr in old}
    for fr in old:
        fr.active = False
        fr.archived_at = now()
        fr.save()
    for rt in template.requirements.order_by(RequirementTemplate.sort):
        prev = old_by_title.get(rt.title)
        new = FilingRequirement.create(filing=filing, req=rt,
                                       assignee=prev.assignee if prev else filing.owner,
                                       params_override=prev.params_override if prev else "",
                                       note=prev.note if prev else "")
        if prev:
            # 同名要件の根拠資料は新版へ引き継ぐ（判定履歴は旧版要件に残る）
            Evidence.update(freq=new).where(Evidence.freq == prev).execute()


def users_for_select():
    return list(User.select().where(User.active == True).order_by(User.dept, User.name))


FIELDS = ["name", "category", "filed_date", "receipt_no", "start_date", "end_date", "status",
          "ward", "transitional_deadline", "transitional_note", "note", "handover_note"]


def form_vals():
    owner = fobj(User, "owner_id")
    return {"name": f("name"), "category": f("category"), "filed_date": fdate("filed_date"),
            "receipt_no": f("receipt_no"), "start_date": fdate("start_date"),
            "end_date": fdate("end_date"), "status": f("status") if f("status") in FILING_STATUS else "算定中", "ward": f("ward"),
            "transitional_deadline": fdate("transitional_deadline"),
            "transitional_note": f("transitional_note"), "note": f("note"),
            "handover_note": f("handover_note"), "owner": owner}


@app.get("/filings")
@require("viewer")
def filings():
    judge.refresh_all()
    st_filter, cat, kw = q("st"), q("cat"), q("kw")
    query = Filing.select().order_by(Filing.category, Filing.name)
    if cat:
        query = query.where(Filing.category == cat)
    if kw:
        query = query.where(Filing.name.contains(kw) | Filing.receipt_no.contains(kw))
    rows = []
    for fl in query:
        st, reasons = judge.filing_status(fl)
        if st_filter and st != st_filter:
            continue
        rows.append((fl, st, reasons))
    return render("filings.html", rows=rows, cats=master_labels("category"), st=st_filter,
                  cat=cat, kw=kw)


@app.route("/filings/new", method=["GET", "POST"])
@require("editor")
def filing_new():
    if request.method == "POST":
        tpl = StandardTemplate.get_or_none(id=fint("template_id"))
        if not tpl or not f("name"):
            flash("名称とテンプレートは必須です", "danger")
            go("/filings/new")
        v = form_vals()
        fl = Filing.create(template=tpl, **v)
        instantiate(fl, tpl)
        judge.refresh_filing(fl)
        audit("create", "filing", fl.id, {k: str(x) for k, x in v.items()})
        flash("施設基準を登録しました")
        go(f"/filings/{fl.id}")
    tpls = list(StandardTemplate.select().join(Edition).order_by(Edition.valid_from.desc(),
                                                                 StandardTemplate.category, StandardTemplate.name))
    tid = request.query.get("template_id")
    pre = StandardTemplate.get_or_none(id=tid) if tid else None
    return render("filing_form.html", fl=None, tpls=tpls, pre=pre, users=users_for_select(),
                  cats=master_labels("category"), statuses=FILING_STATUS)


@app.route("/filings/<fid:int>/edit", method=["GET", "POST"])
@require("editor")
def filing_edit(fid):
    fl = Filing.get_or_none(id=fid) or abort(404)
    if request.method == "POST":
        v = form_vals()
        d = diff(fl, FIELDS + ["owner_id"], {**v, "owner_id": v["owner"].id if v["owner"] else None})
        for k, x in v.items():
            setattr(fl, k, x)
        fl.updated_at = now()
        fl.save()
        audit("update", "filing", fl.id, d)
        flash("更新しました")
        go(f"/filings/{fid}")
    return render("filing_form.html", fl=fl, tpls=None, pre=None, users=users_for_select(),
                  cats=master_labels("category"), statuses=FILING_STATUS)


@app.post("/filings/<fid:int>/delete")
@require("admin")
def filing_delete(fid):
    fl = Filing.get_or_none(id=fid) or abort(404)
    if f("confirm") != fl.name:
        flash("確認のため名称を正確に入力してください", "danger")
        go(f"/filings/{fid}/edit")
    audit("delete", "filing", fl.id, fl.name)
    fl.delete_instance(recursive=True)
    flash("削除しました")
    go("/filings")


@app.get("/filings/<fid:int>")
@require("viewer")
def filing_detail(fid):
    fl = Filing.get_or_none(id=fid) or abort(404)
    judge.refresh_filing(fl)
    st, reasons = judge.filing_status(fl)
    reqs = list(fl.reqs.where(FilingRequirement.active == True).join(RequirementTemplate)
                .order_by(RequirementTemplate.sort))
    archived = list(fl.reqs.where(FilingRequirement.active == False)
                    .order_by(FilingRequirement.archived_at.desc()))
    newer = list(StandardTemplate.select().join(Edition).where(
        StandardTemplate.code == fl.template.code, StandardTemplate.id != fl.template_id,
        Edition.valid_from > fl.template.edition.valid_from))
    audit("view", "filing", fl.id)
    return render("filing_detail.html", fl=fl, st=st, reasons=reasons, reqs=reqs,
                  archived=archived, newer=newer,
                  docs=list(fl.documents.order_by(FilingDocument.doc_date.desc())),
                  deadlines=list(fl.deadlines.order_by(Deadline.due)),
                  assigns=list(fl.assignments.order_by(Assignment.role)),
                  tasks=list(fl.tasks.order_by(Task.created_at.desc()).limit(20)),
                  alerts=list(fl.staff_alerts.order_by(StaffAlert.created_at.desc())),
                  findings=list(fl.findings), doc_kinds=master_labels("doc_kind"),
                  evidences=list(fl.evidences.order_by(Evidence.created_at.desc())))


@app.post("/filings/<fid:int>/refresh")
@require("editor")
def filing_refresh(fid):
    fl = Filing.get_or_none(id=fid) or abort(404)
    judge.refresh_filing(fl, user=current_user())
    flash("再判定しました")
    go(f"/filings/{fid}")


@app.post("/filings/<fid:int>/documents")
@require("editor")
def doc_upload(fid):
    fl = Filing.get_or_none(id=fid) or abort(404)
    info = save_upload("file")
    if not info:
        flash("ファイルを選択してください", "danger")
        go(f"/filings/{fid}")
    d = FilingDocument.create(filing=fl, kind=f("kind") or "その他", title=f("title") or info["file_name"],
                              doc_date=fdate("doc_date"), note=f("note"),
                              uploaded_by=current_user(), **info)
    audit("create", "filing_document", d.id, f"{fl.name}: {d.title}")
    flash("書類を保管しました")
    go(f"/filings/{fid}#docs")


@app.get("/documents/<did:int>/download")
@require("viewer")
def doc_download(did):
    d = FilingDocument.get_or_none(id=did) or abort(404)
    audit("download", "filing_document", d.id, d.title)
    return send_upload(d.stored_name, d.file_name)


@app.post("/documents/<did:int>/delete")
@require("approver")
def doc_delete(did):
    d = FilingDocument.get_or_none(id=did) or abort(404)
    fid = d.filing_id
    audit("delete", "filing_document", d.id, d.title)
    d.delete_instance()   # 実ファイルはバックアップ整合性のため残す（管理画面で整理）
    flash("削除しました")
    go(f"/filings/{fid}#docs")


@app.post("/filings/<fid:int>/deadlines")
@require("editor")
def deadline_add(fid):
    fl = Filing.get_or_none(id=fid) or abort(404)
    if not f("title") or not fdate("due"):
        flash("期限名と日付を入力してください", "danger")
    else:
        d = Deadline.create(filing=fl, title=f("title"), due=fdate("due"), note=f("note"))
        audit("create", "deadline", d.id, f"{fl.name}: {d.title} {d.due}")
    go(f"/filings/{fid}#deadlines")


@app.post("/deadlines/<did:int>/toggle")
@require("editor")
def deadline_toggle(did):
    d = Deadline.get_or_none(id=did) or abort(404)
    d.done = not d.done
    d.save()
    audit("update", "deadline", d.id, f"done={d.done}")
    go(f"/filings/{d.filing_id}#deadlines")


# ---------------------------------------------------------------- 版の切替（改定対応）
@app.post("/filings/<fid:int>/switch")
@require("approver")
def filing_switch(fid):
    fl = Filing.get_or_none(id=fid) or abort(404)
    tpl = StandardTemplate.get_or_none(id=fint("template_id")) or abort(404)
    old = fl.template
    if tpl.code != old.code:
        abort(400, "同じテンプレートコードの版にのみ切り替えられます")
    if tpl.id == old.id:
        flash("既にこの版を使用しています", "info")
        go(f"/filings/{fid}")
    fl.template = tpl
    fl.updated_at = now()
    fl.save()
    instantiate(fl, tpl)
    judge.refresh_filing(fl, user=current_user())
    audit("update", "filing_edition", fl.id, f"{old.edition.name} → {tpl.edition.name}")
    flash(f"要件を「{tpl.edition.name}」版に切り替えました。旧版の判定履歴は残っています")
    go(f"/filings/{fid}")


# ---------------------------------------------------------------- 要件インスタンス
@app.get("/freqs/<rid:int>")
@require("viewer")
def freq_detail(rid):
    fr = FilingRequirement.get_or_none(id=rid) or abort(404)
    if fr.active:
        judge.refresh(fr)
    js = list(fr.judgments.order_by(Judgment.ts.desc()))
    return render("freq_detail.html", fr=fr, js=js,
                  evs=list(fr.evidences.order_by(Evidence.doc_date.desc(nulls="LAST"))),
                  tasks=list(fr.tasks.order_by(Task.created_at.desc())),
                  users=users_for_select(), ev_kinds=master_labels("evidence_kind"),
                  params_json=json.dumps(fr.params, ensure_ascii=False, indent=1))


@app.post("/freqs/<rid:int>/judge")
@require("editor")
def freq_judge(rid):
    fr = FilingRequirement.get_or_none(id=rid) or abort(404)
    res = f("result")
    if res not in ("ok", "warn", "ng"):
        abort(400)
    if not fr.active:
        abort(400, "旧版の要件には確認結果を記録できません")
    j = Judgment.create(freq=fr, result=res, method="manual", comment=f("comment"),
                        user=current_user(), edition_name=fr.req.template.edition.name,
                        reason="担当者確認")
    judge.refresh(fr, record=False)
    audit("create", "judgment", j.id, f"{fr.filing.name}/{fr.req.title}: {res}")
    flash("確認結果を記録しました")
    go(f"/freqs/{rid}")


@app.post("/judgments/<jid:int>/approve")
@require("approver")
def judgment_approve(jid):
    j = Judgment.get_or_none(id=jid) or abort(404)
    j.approved_by = current_user()
    j.approved_at = now()
    j.save()
    audit("approve", "judgment", j.id)
    flash("承認しました")
    go(f"/freqs/{j.freq_id}")


@app.post("/freqs/<rid:int>/settings")
@require("editor")
def freq_settings(rid):
    fr = FilingRequirement.get_or_none(id=rid) or abort(404)
    ov = f("params_override")
    if ov:
        try:
            json.loads(ov)
        except ValueError:
            flash("上書きパラメータはJSON形式で入力してください", "danger")
            go(f"/freqs/{rid}")
    before = {"assignee": fr.assignee_id, "override": fr.params_override, "note": fr.note}
    fr.assignee = fobj(User, "assignee_id")
    fr.params_override = ov
    fr.note = f("note")
    fr.save()
    judge.refresh(fr, user=current_user())
    audit("update", "filing_requirement", fr.id,
          {"before": before, "after": {"assignee": fr.assignee_id, "override": ov, "note": fr.note}})
    flash("更新しました")
    go(f"/freqs/{rid}")


@app.post("/freqs/<rid:int>/evidence")
@require("submitter")
def evidence_upload(rid):
    fr = FilingRequirement.get_or_none(id=rid) or abort(404)
    u = current_user()
    if not u.can("editor") and fr.assignee_id != u.id and not Task.select().where(
            Task.freq == fr, Task.assignee == u).exists():
        abort(403, "この要件の資料提出を依頼されていません")
    info = save_upload("file") or {}
    if not info and not f("title"):
        flash("ファイルまたは資料名を入力してください", "danger")
        go(f"/freqs/{rid}")
    e = Evidence.create(filing=fr.filing, freq=fr, title=f("title") or info.get("file_name", ""),
                        kind=f("kind"), doc_date=fdate("doc_date"), valid_until=fdate("valid_until"),
                        note=f("note"), uploaded_by=u, **info)
    judge.refresh(fr, user=u)
    audit("create", "evidence", e.id, f"{fr.filing.name}/{fr.req.title}: {e.title}")
    flash("根拠資料を登録しました")
    go(safe_back(f"/freqs/{rid}"))


@app.get("/evidence/<eid:int>/download")
@require("viewer")
def evidence_download(eid):
    e = Evidence.get_or_none(id=eid) or abort(404)
    if not e.stored_name:
        abort(404, "ファイルは添付されていません（紙保管等）")
    audit("download", "evidence", e.id, e.title)
    return send_upload(e.stored_name, e.file_name)


@app.post("/evidence/<eid:int>/delete")
@require("editor")
def evidence_delete(eid):
    e = Evidence.get_or_none(id=eid) or abort(404)
    rid = e.freq_id
    fid = e.filing_id
    audit("delete", "evidence", e.id, e.title)
    e.delete_instance()
    flash("削除しました")
    go(f"/freqs/{rid}" if rid else f"/filings/{fid}")
