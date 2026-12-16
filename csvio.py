# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""CSV インポート／エクスポート

- 文字コードは UTF-8(BOM付き) で出力。取込は UTF-8 / UTF-8 BOM / Shift_JIS(cp932) を自動判別
- 列名は日本語。別名（同シリーズ製品や既存Excel台帳の列名）も受け付ける
- Excel で開いたときに数式として実行されないよう、= + - @ で始まる文字列には ' を付けて出力し、
  取込時には取り除く（CSVインジェクション対策）
"""
import csv
import io
import json

from models import (db, Filing, StandardTemplate, Edition, User, Staff, Qualification, Assignment,
                    TrainingSession, CommitteeMeeting, Metric, MetricValue, RequirementTemplate,
                    Judgment, Task, AuditLog, FilingRequirement, REQ_KIND_LABEL, STAFF_STATUS,
                    FILING_STATUS, ASSIGN_ROLES, now)
from core import parse_date

KIND_BY_LABEL = {v: k for k, v in REQ_KIND_LABEL.items()}


def _b(v):
    return str(v).strip().lower() in ("1", "true", "yes", "y", "○", "〇", "有", "あり", "常勤", "済")


def _i(v, d=0):
    try:
        return int(float(str(v).replace(",", "")))
    except (TypeError, ValueError):
        return d


def _ds(d):
    return d.strftime("%Y-%m-%d") if d else ""


# 列定義: (正式列名, [別名...])
SPECS = {
    "filings": {
        "label": "施設基準台帳",
        "cols": [("名称", ["施設基準名", "施設基準", "届出名称"]), ("テンプレートコード", ["コード"]),
                 ("区分", []), ("届出日", []), ("受理番号", ["受理記号番号"]), ("算定開始日", []),
                 ("状態", []), ("担当者ユーザー名", ["担当者"]), ("対象病棟・部署", ["対象", "病棟"]),
                 ("経過措置期限", []), ("備考", [])],
    },
    "staff": {
        "label": "職員",
        "cols": [("職員番号", ["職員コード", "社員番号", "ID"]), ("氏名", ["名前"]), ("かな", ["フリガナ", "ふりがな"]),
                 ("部署", ["所属"]), ("職種", []), ("常勤", ["常勤区分"]), ("状態", ["在職区分"]),
                 ("状態変更日", []), ("備考", [])],
    },
    "qualifications": {
        "label": "資格",
        "cols": [("職員番号", ["職員コード", "社員番号"]), ("資格名", ["資格"]), ("取得日", []),
                 ("有効期限", ["期限"]), ("備考", [])],
    },
    "assignments": {
        "label": "専従・専任配置",
        "cols": [("職員番号", ["職員コード"]), ("施設基準名称", ["施設基準", "名称"]), ("役割", ["区分"]),
                 ("開始日", []), ("終了日", []), ("備考", [])],
    },
    "training": {
        "label": "研修実績（研修管理システム等から）",
        "cols": [("研修名", ["タイトル", "研修タイトル", "title"]), ("実施日", ["開催日", "date"]),
                 ("対象者数", ["対象人数"]), ("受講者数", ["受講人数", "参加者数"]), ("部署", ["対象部署"]),
                 ("備考", [])],
    },
    "committee": {
        "label": "委員会開催実績（委員会運営システム等から）",
        "cols": [("委員会名", ["委員会", "会議名"]), ("開催日", ["日付", "date"]), ("出席者数", ["出席人数"]),
                 ("議事録", ["議事録有無"]), ("備考", [])],
    },
    "metric_values": {
        "label": "実績値（月次）",
        "cols": [("指標コード", ["コード"]), ("年月", ["月"]), ("値", ["実績値", "数値"]), ("備考", [])],
    },
    "requirements": {
        "label": "要件テンプレート（版ごと）",
        "cols": [("版名", []), ("テンプレートコード", []), ("施設基準名", []), ("区分", []),
                 ("表示順", []), ("要件種別", []), ("要件名", []), ("説明", []), ("判定パラメータJSON", []),
                 ("周期（月）", ["周期"]), ("根拠資料", []), ("根拠資料必須", [])],
    },
}
EXPORT_ONLY = {
    "judgments": "判定履歴",
    "tasks": "確認依頼",
}


_FORMULA_CHARS = ("=", "+", "-", "@", "\t", "\r")


def _is_number(v):
    try:
        float(v)
        return True
    except ValueError:
        return False


def csv_safe(v):
    """表計算ソフトで数式として解釈される値を無害化する"""
    if isinstance(v, str) and v.startswith(_FORMULA_CHARS) and not _is_number(v):
        return "'" + v
    return v


def csv_unescape(v):
    if len(v) > 1 and v[0] == "'" and v[1] in "=+-@\t\r":
        return v[1:]
    return v


def colnames(kind):
    return [c for c, _ in SPECS[kind]["cols"]]


def decode(raw):
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("文字コードを判別できません（UTF-8 か Shift_JIS で保存してください）")


def read_rows(kind, text):
    rdr = csv.reader(io.StringIO(text))
    try:
        header = [h.strip() for h in next(rdr)]
    except StopIteration:
        return []
    alias = {}
    for name, alts in SPECS[kind]["cols"]:
        for a in [name] + alts:
            alias[a] = name
    idx = {alias[h]: i for i, h in enumerate(header) if h in alias}
    rows = []
    for line in rdr:
        if not any(x.strip() for x in line):
            continue
        rows.append({k: (csv_unescape(line[i].strip()) if i < len(line) else "") for k, i in idx.items()})
    return rows


def write_csv(header, rows):
    buf = io.StringIO()
    buf.write("﻿")
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for r in rows:
        w.writerow([csv_safe(v) for v in r])
    return buf.getvalue().encode("utf-8")


# ---------------------------------------------------------------- export
def export(kind):
    if kind == "filings":
        rows = [[fl.name, fl.template.code, fl.category, _ds(fl.filed_date), fl.receipt_no, _ds(fl.start_date),
                 fl.status, fl.owner.username if fl.owner else "", fl.ward, _ds(fl.transitional_deadline), fl.note]
                for fl in Filing.select().order_by(Filing.name)]
        return write_csv(colnames(kind), rows)
    if kind == "staff":
        rows = [[s.code, s.name, s.kana, s.dept, s.job_type, "1" if s.fulltime else "0", s.status,
                 _ds(s.status_from), s.note] for s in Staff.select().order_by(Staff.code)]
        return write_csv(colnames(kind), rows)
    if kind == "qualifications":
        rows = [[x.staff.code, x.name, _ds(x.acquired), _ds(x.expires), x.note]
                for x in Qualification.select().join(Staff).order_by(Staff.code)]
        return write_csv(colnames(kind), rows)
    if kind == "assignments":
        rows = [[a.staff.code, a.filing.name, a.role, _ds(a.start), _ds(a.end), a.note]
                for a in Assignment.select()]
        return write_csv(colnames(kind), rows)
    if kind == "training":
        rows = [[t.title, _ds(t.held_on), t.target_count, t.attended_count, t.dept, t.note]
                for t in TrainingSession.select().order_by(TrainingSession.held_on)]
        return write_csv(colnames(kind), rows)
    if kind == "committee":
        rows = [[c.committee, _ds(c.held_on), c.attendees, "1" if c.has_minutes else "0", c.note]
                for c in CommitteeMeeting.select().order_by(CommitteeMeeting.held_on)]
        return write_csv(colnames(kind), rows)
    if kind == "metric_values":
        rows = [[v.metric.code, v.ym, v.value, v.note]
                for v in MetricValue.select().join(Metric).order_by(Metric.code, MetricValue.ym)]
        return write_csv(colnames(kind), rows)
    if kind == "requirements":
        rows = []
        for r in (RequirementTemplate.select().join(StandardTemplate).join(Edition)
                  .order_by(Edition.valid_from, StandardTemplate.code, RequirementTemplate.sort)):
            t = r.template
            rows.append([t.edition.name, t.code, t.name, t.category, r.sort, REQ_KIND_LABEL.get(r.kind, r.kind),
                         r.title, r.description, r.params, r.cycle_months, r.evidence_hint,
                         "1" if r.evidence_required else "0"])
        return write_csv(colnames(kind), rows)
    if kind == "judgments":
        rows = [[j.ts.strftime("%Y-%m-%d %H:%M"), j.freq.filing.name, j.freq.req.title, j.edition_name,
                 {"ok": "充足", "warn": "要注意", "ng": "不足"}.get(j.result, j.result),
                 "自動" if j.method == "auto" else "担当者確認", j.reason, j.comment,
                 j.user.name if j.user else "", j.approved_by.name if j.approved_by else ""]
                for j in Judgment.select().order_by(Judgment.ts)]
        return write_csv(["日時", "施設基準", "要件", "版", "結果", "方法", "理由", "コメント", "記録者", "承認者"], rows)
    if kind == "tasks":
        rows = [[t.id, t.title, t.filing.name if t.filing else "", t.assignee.name if t.assignee else "",
                 _ds(t.due), t.status, t.body, t.response] for t in Task.select().order_by(Task.id)]
        return write_csv(["ID", "件名", "施設基準", "担当", "期限", "状態", "依頼内容", "回答"], rows)
    if kind == "audit":
        rows = [[a.ts.strftime("%Y-%m-%d %H:%M:%S"), a.username, a.action, a.target, a.target_id, a.detail, a.ip]
                for a in AuditLog.select().order_by(AuditLog.ts)]
        return write_csv(["日時", "ユーザー", "操作", "対象", "対象ID", "内容", "IPアドレス"], rows)
    raise KeyError(kind)


def template_csv(kind):
    return write_csv(colnames(kind), [])


# ---------------------------------------------------------------- import
def _template_by_code(code):
    return (StandardTemplate.select().join(Edition).where(StandardTemplate.code == code)
            .order_by(Edition.valid_from.desc()).first())


def import_rows(kind, rows, dry_run=False):
    """戻り値: (追加件数, 更新件数, エラー[(行番号, メッセージ)])"""
    added = updated = 0
    errors = []
    with db.atomic() as tx:
        for n, r in enumerate(rows, start=2):
            try:
                res = _import_one(kind, r)
                if res == "add":
                    added += 1
                elif res == "update":
                    updated += 1
            except ValueError as e:
                errors.append((n, str(e)))
        if dry_run:
            tx.rollback()
    return added, updated, errors


def _import_one(kind, r):
    g = lambda k: r.get(k, "")
    if kind == "staff":
        if not g("職員番号") or not g("氏名"):
            raise ValueError("職員番号と氏名は必須")
        st = g("状態") or "在職"
        if st not in STAFF_STATUS:
            raise ValueError(f"状態は {'/'.join(STAFF_STATUS)} のいずれか")
        vals = dict(name=g("氏名"), kana=g("かな"), dept=g("部署"), job_type=g("職種"),
                    fulltime=_b(g("常勤")) if g("常勤") else True, status=st,
                    status_from=parse_date(g("状態変更日")), note=g("備考"), updated_at=now())
        s = Staff.get_or_none(Staff.code == g("職員番号"))
        if s:
            Staff.update(**vals).where(Staff.id == s.id).execute()
            return "update"
        Staff.create(code=g("職員番号"), **vals)
        return "add"
    if kind == "qualifications":
        s = Staff.get_or_none(Staff.code == g("職員番号"))
        if not s:
            raise ValueError(f"職員番号 {g('職員番号')} が見つかりません")
        if not g("資格名"):
            raise ValueError("資格名は必須")
        x = Qualification.get_or_none(Qualification.staff == s, Qualification.name == g("資格名"))
        vals = dict(acquired=parse_date(g("取得日")), expires=parse_date(g("有効期限")), note=g("備考"))
        if x:
            Qualification.update(**vals).where(Qualification.id == x.id).execute()
            return "update"
        Qualification.create(staff=s, name=g("資格名"), **vals)
        return "add"
    if kind == "assignments":
        s = Staff.get_or_none(Staff.code == g("職員番号"))
        fl = Filing.get_or_none(Filing.name == g("施設基準名称"))
        if not s:
            raise ValueError(f"職員番号 {g('職員番号')} が見つかりません")
        if not fl:
            raise ValueError(f"施設基準「{g('施設基準名称')}」が台帳にありません")
        role = g("役割") or "専従"
        if role not in ASSIGN_ROLES:
            raise ValueError(f"役割は {'/'.join(ASSIGN_ROLES)} のいずれか")
        a = Assignment.get_or_none(Assignment.staff == s, Assignment.filing == fl, Assignment.role == role)
        vals = dict(start=parse_date(g("開始日")), end=parse_date(g("終了日")), note=g("備考"))
        if a:
            Assignment.update(**vals).where(Assignment.id == a.id).execute()
            return "update"
        Assignment.create(staff=s, filing=fl, role=role, **vals)
        return "add"
    if kind == "filings":
        if not g("名称"):
            raise ValueError("名称は必須")
        t = _template_by_code(g("テンプレートコード")) if g("テンプレートコード") else None
        if t is None:
            t = StandardTemplate.select().join(Edition).where(StandardTemplate.name == g("名称")) \
                .order_by(Edition.valid_from.desc()).first()
        if t is None:
            raise ValueError("対応するテンプレートがありません（テンプレートコードを指定するか、先にテンプレートを作成）")
        owner = User.get_or_none(User.username == g("担当者ユーザー名")) if g("担当者ユーザー名") else None
        if g("状態") and g("状態") not in FILING_STATUS:
            raise ValueError(f"状態は {'/'.join(FILING_STATUS)} のいずれか")
        vals = dict(category=g("区分") or t.category, filed_date=parse_date(g("届出日")), receipt_no=g("受理番号"),
                    start_date=parse_date(g("算定開始日")), status=g("状態") or "算定中", owner=owner,
                    ward=g("対象病棟・部署"), transitional_deadline=parse_date(g("経過措置期限")), note=g("備考"))
        fl = None
        if g("受理番号"):
            fl = Filing.get_or_none(Filing.receipt_no == g("受理番号"))
        fl = fl or Filing.get_or_none(Filing.name == g("名称"))
        if fl:
            Filing.update(name=g("名称"), updated_at=now(), **vals).where(Filing.id == fl.id).execute()
            return "update"
        fl = Filing.create(name=g("名称"), template=t, **vals)
        from routes_filings import instantiate
        instantiate(fl, t)
        return "add"
    if kind == "training":
        d = parse_date(g("実施日"))
        if not g("研修名") or not d:
            raise ValueError("研修名と実施日は必須")
        x = TrainingSession.get_or_none(TrainingSession.title == g("研修名"), TrainingSession.held_on == d)
        vals = dict(target_count=_i(g("対象者数")), attended_count=_i(g("受講者数")), dept=g("部署"),
                    note=g("備考"), source="CSV")
        if x:
            TrainingSession.update(**vals).where(TrainingSession.id == x.id).execute()
            return "update"
        TrainingSession.create(title=g("研修名"), held_on=d, **vals)
        return "add"
    if kind == "committee":
        d = parse_date(g("開催日"))
        if not g("委員会名") or not d:
            raise ValueError("委員会名と開催日は必須")
        x = CommitteeMeeting.get_or_none(CommitteeMeeting.committee == g("委員会名"), CommitteeMeeting.held_on == d)
        vals = dict(attendees=_i(g("出席者数")), has_minutes=_b(g("議事録")) if g("議事録") else True,
                    note=g("備考"), source="CSV")
        if x:
            CommitteeMeeting.update(**vals).where(CommitteeMeeting.id == x.id).execute()
            return "update"
        CommitteeMeeting.create(committee=g("委員会名"), held_on=d, **vals)
        return "add"
    if kind == "metric_values":
        m = Metric.get_or_none(Metric.code == g("指標コード"))
        if not m:
            raise ValueError(f"指標コード {g('指標コード')} が未登録です（実績値画面で先に登録）")
        d = parse_date(g("年月"))
        if not d:
            raise ValueError("年月は YYYY-MM 形式")
        try:
            v = float(g("値").replace(",", ""))
        except ValueError:
            raise ValueError("値が数値ではありません")
        ym = d.strftime("%Y-%m")
        x = MetricValue.get_or_none(MetricValue.metric == m, MetricValue.ym == ym)
        if x:
            MetricValue.update(value=v, note=g("備考"), updated_at=now()).where(MetricValue.id == x.id).execute()
            return "update"
        MetricValue.create(metric=m, ym=ym, value=v, note=g("備考"))
        return "add"
    if kind == "requirements":
        ed = Edition.get_or_none(Edition.name == g("版名"))
        if not ed:
            raise ValueError(f"版「{g('版名')}」がありません（先に版を作成）")
        if not g("テンプレートコード") or not g("要件名"):
            raise ValueError("テンプレートコードと要件名は必須")
        t = StandardTemplate.get_or_none(StandardTemplate.edition == ed, StandardTemplate.code == g("テンプレートコード"))
        if not t:
            prev = _template_by_code(g("テンプレートコード"))
            t = StandardTemplate.create(edition=ed, code=g("テンプレートコード"),
                                        name=g("施設基準名") or g("テンプレートコード"), category=g("区分"), prev=prev)
        kind_code = KIND_BY_LABEL.get(g("要件種別"), g("要件種別") or "other")
        if kind_code not in REQ_KIND_LABEL:
            raise ValueError(f"要件種別「{g('要件種別')}」が不正")
        params = g("判定パラメータJSON") or "{}"
        try:
            json.loads(params)
        except ValueError:
            raise ValueError("判定パラメータJSONが不正")
        vals = dict(sort=_i(g("表示順")), kind=kind_code, description=g("説明"), params=params,
                    cycle_months=_i(g("周期（月）")), evidence_hint=g("根拠資料"), evidence_required=_b(g("根拠資料必須")))
        r = RequirementTemplate.get_or_none(RequirementTemplate.template == t, RequirementTemplate.title == g("要件名"))
        if r:
            RequirementTemplate.update(**vals).where(RequirementTemplate.id == r.id).execute()
            return "update"
        r = RequirementTemplate.create(template=t, title=g("要件名"), **vals)
        for fl in Filing.select().where(Filing.template == t):
            FilingRequirement.create(filing=fl, req=r, assignee=fl.owner)
        return "add"
    raise ValueError("未対応の種類")
