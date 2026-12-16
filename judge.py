# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""要件の充足判定ロジック

判定結果:
  ok   = 充足
  warn = 要注意（期限が近い・確認待ち・未入力・余裕が少ない）
  ng   = 不足（要件割れ・期限超過）

数値・周期はすべて要件テンプレートのパラメータ（病院側で編集可）から読む。
コードには制度の具体的な数値を持たない。
"""
import calendar
import datetime as dt

from models import (FilingRequirement, Judgment, Assignment, TrainingSession,
                    CommitteeMeeting, Metric, MetricValue, Evidence, Deadline,
                    Filing, Staff, StaffAlert, setting_int, now, REQ_KIND_AUTO, db)

RANK = {"ok": 0, "unknown": 1, "warn": 2, "ng": 3}
STATUS_LABEL = {"ok": "充足", "warn": "要注意", "ng": "不足", "unknown": "未判定", "off": "対象外"}


def worst(statuses):
    w = "ok"
    for s in statuses:
        if RANK.get(s, 1) > RANK.get(w, 0):
            w = s
    return w


def add_months(d, months):
    m = d.month - 1 + months
    y = d.year + m // 12
    m = m % 12 + 1
    return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def fiscal_year_start(today):
    sm = setting_int("fiscal_start_month", 4) or 4
    y = today.year if today.month >= sm else today.year - 1
    return dt.date(y, sm, 1)


def _due_status(next_due, today, warn_days):
    if next_due < today:
        return "ng", f"期限超過（{next_due:%Y/%m/%d}）"
    if (next_due - today).days <= warn_days:
        return "warn", f"期限間近（{next_due:%Y/%m/%d}まで{(next_due - today).days}日）"
    return "ok", f"次回期限 {next_due:%Y/%m/%d}"


# ---------------------------------------------------------------- 各種別の判定
def _judge_staff(fr, p, today, warn_days):
    role = p.get("role", "")
    qual = p.get("qualification", "")
    job = p.get("job_type", "")
    need = int(p.get("min_count", 1) or 1)
    fulltime_only = str(p.get("fulltime_only", False)).strip().lower() in ("true", "1", "yes")
    qual_warn = setting_int("qual_warn_days", 60)

    hits, soon_out, notes = [], [], []
    q = Assignment.select().where(Assignment.filing == fr.filing)
    for a in q:
        if role and a.role != role:
            continue
        if not a.active_on(today):
            continue
        s = a.staff
        if s.status != "在職":
            notes.append(f"{s.name}は{s.status}")
            continue
        if job and s.job_type != job:
            continue
        if fulltime_only and not s.fulltime:
            continue
        if qual:
            qs = [x for x in s.quals if x.name == qual]
            valid = [x for x in qs if x.expires is None or x.expires >= today]
            if not valid:
                notes.append(f"{s.name}は「{qual}」なし/期限切れ")
                continue
            if all(x.expires is not None and (x.expires - today).days <= qual_warn for x in valid):
                soon_out.append(f"{s.name}の資格期限 {min(x.expires for x in valid):%Y/%m/%d}")
        if a.end and (a.end - today).days <= warn_days:
            soon_out.append(f"{s.name}の配置終了 {a.end:%Y/%m/%d}")
        hits.append(s.name)

    label = "・".join(x for x in [role, job, qual] if x) or "配置"
    base = f"{label}: {len(hits)}名 / 必要{need}名"
    if hits:
        base += f"（{', '.join(hits)}）"
    if len(hits) < need:
        return "ng", base + ("。" + "、".join(notes) if notes else ""), None
    if soon_out and len(hits) - len(soon_out) < need:
        return "warn", base + "。" + "、".join(soon_out), None
    return "ok", base, None


def _judge_periodic(rows, cycle, today, warn_days, p, fy_start, what):
    """研修・委員会の共通判定。rows は (日付, 補足dict) の新しい順リスト"""
    if cycle:
        warn_days = min(warn_days, max(7, cycle * 30 // 3))   # 周期が短い要件は警告開始を遅らせる
    past = [r for r in rows if r[0] <= today]
    if not past:
        return "ng", f"{what}の実施記録がありません", today
    last_date, info = past[0]
    status, reason = "ok", f"直近 {last_date:%Y/%m/%d}"
    next_due = None
    if cycle:
        next_due = add_months(last_date, cycle)
        s2, r2 = _due_status(next_due, today, warn_days)
        status, reason = s2, reason + "、" + r2
    times = int(p.get("times_per_year", 0) or 0)
    if times:
        cnt = len([r for r in past if r[0] >= fy_start])
        reason += f"、今年度 {cnt}/{times}回"
        if cnt < times:
            status = worst([status, "warn"])
    min_rate = float(p.get("min_rate", 0) or 0)
    if min_rate and info.get("target"):
        rate = info["attended"] * 100.0 / info["target"]
        reason += f"、直近受講率 {rate:.0f}%（基準{min_rate:.0f}%）"
        if rate < min_rate:
            status = worst([status, "warn"])
    if info.get("no_minutes"):
        status = worst([status, "warn"])
        reason += "、議事録未確認"
    return status, reason, next_due


def _judge_training(fr, p, today, warn_days):
    kw = p.get("keyword", "") or fr.req.title
    rows = [(t.held_on, {"target": t.target_count, "attended": t.attended_count})
            for t in TrainingSession.select().where(TrainingSession.title.contains(kw))
            .order_by(TrainingSession.held_on.desc())]
    return _judge_periodic(rows, fr.req.cycle_months, today, warn_days, p,
                           fiscal_year_start(today), f"研修「{kw}」")


def _judge_committee(fr, p, today, warn_days):
    kw = p.get("keyword", "") or fr.req.title
    rows = [(m.held_on, {"no_minutes": not m.has_minutes})
            for m in CommitteeMeeting.select().where(CommitteeMeeting.committee.contains(kw))
            .order_by(CommitteeMeeting.held_on.desc())]
    return _judge_periodic(rows, fr.req.cycle_months, today, warn_days, p,
                           fiscal_year_start(today), f"委員会「{kw}」")


def metric_series(metric, months=24):
    vals = list(MetricValue.select().where(MetricValue.metric == metric)
                .order_by(MetricValue.ym.desc()).limit(months))
    return list(reversed(vals))


def _judge_metric(fr, p, today, warn_days):
    code = p.get("metric_code", "")
    m = Metric.get_or_none(Metric.code == code)
    if m is None:
        return "warn", f"実績値マスタ「{code}」が未登録です", None
    try:
        threshold = float(p.get("threshold"))
    except (TypeError, ValueError):
        return "warn", "基準値が未設定です（要件テンプレートで設定）", None
    op = p.get("op", "<=")
    margin = float(p.get("warn_margin", 0) or 0)
    n = int(p.get("months", 1) or 1)
    vals = list(MetricValue.select().where(MetricValue.metric == m)
                .order_by(MetricValue.ym.desc()).limit(n))
    if not vals:
        return "warn", f"{m.name}の実績が未入力です", None
    avg = sum(v.value for v in vals) / len(vals)
    latest = vals[0].ym
    try:
        y, mo = map(int, latest.split("-"))
    except ValueError:
        return "warn", f"{m.name}の年月の形式が不正です（{latest}）", None
    span = f"直近{len(vals)}か月平均" if n > 1 else f"{latest}"
    reason = f"{span} {avg:.2f}{m.unit}（基準 {op} {threshold:g}{m.unit}）"
    if op == "<=":
        ok, near = avg <= threshold, avg > threshold - margin
    else:
        ok, near = avg >= threshold, avg < threshold + margin
    status = "ng" if not ok else ("warn" if margin and near else "ok")
    if status == "warn":
        reason += "、基準まで余裕が少ない"
    # データの鮮度
    stale = (today.year * 12 + today.month) - (y * 12 + mo)
    if stale > int(p.get("max_age_months", 2) or 2):
        status = worst([status, "warn"])
        reason += f"、最新入力が{latest}（入力遅れ）"
    if len(vals) < n:
        reason += f"、データ{len(vals)}/{n}か月"
    return status, reason, None


def _judge_manual(fr, p, today, warn_days):
    last = (Judgment.select().where(Judgment.freq == fr, Judgment.method == "manual")
            .order_by(Judgment.ts.desc()).first())
    if last is None:
        return "warn", "担当者の確認記録がありません（確認待ち）", None
    d = last.ts.date()
    who = last.user.name if last.user else "不明"
    status = last.result
    reason = f"{d:%Y/%m/%d} {who} 確認: {STATUS_LABEL.get(last.result)}"
    if last.comment:
        reason += f"（{last.comment[:40]}）"
    next_due = None
    if fr.req.cycle_months:
        next_due = add_months(d, fr.req.cycle_months)
        wd = min(warn_days, max(7, fr.req.cycle_months * 30 // 3))
        s2, r2 = _due_status(next_due, today, wd)
        if s2 != "ok":
            status = worst([status, s2])
            reason += "、再確認" + r2
    return status, reason, next_due


JUDGES = {
    "staff": _judge_staff,
    "qualification": _judge_staff,
    "training": _judge_training,
    "committee": _judge_committee,
    "metric": _judge_metric,
}


def judge(fr, today=None):
    today = today or dt.date.today()
    warn_days = setting_int("warn_days", 30)
    p = fr.params
    fn = JUDGES.get(fr.req.kind, _judge_manual)
    status, reason, next_due = fn(fr, p, today, warn_days)
    if fr.req.evidence_required:
        ev = [e for e in Evidence.select().where(Evidence.freq == fr)
              if e.valid_until is None or e.valid_until >= today]
        if not ev:
            status = worst([status, "warn"])
            reason += "。根拠資料が未登録"
        else:
            soon = [e for e in ev if e.valid_until and (e.valid_until - today).days <= warn_days]
            if soon:
                status = worst([status, "warn"])
                reason += f"。根拠資料の有効期限間近（{soon[0].title}）"
    return status, reason, next_due


def refresh(fr, user=None, record=True):
    """判定してキャッシュ更新。自動判定の結果が変わったら履歴に残す"""
    status, reason, next_due = judge(fr)
    changed = status != fr.status
    fr.status, fr.status_reason, fr.next_due, fr.checked_at = status, reason, next_due, now()
    fr.save()
    if record and changed and REQ_KIND_AUTO.get(fr.req.kind):
        Judgment.create(freq=fr, result=status, method="auto", reason=reason, user=user,
                        edition_name=fr.req.template.edition.name)
    return status


def refresh_all(user=None):
    # 1トランザクションにまとめて書き込み回数を減らす（SQLiteでは大幅に速くなる）
    with db.atomic():
        for fr in (FilingRequirement.select().join(Filing)
                   .where(FilingRequirement.active == True, Filing.status != "辞退・取下げ")):
            refresh(fr, user=user)


def refresh_filing(filing, user=None):
    with db.atomic():
        for fr in filing.reqs.where(FilingRequirement.active == True):
            refresh(fr, user=user)


def filing_status(filing, today=None):
    """届出全体の状態と理由リスト"""
    today = today or dt.date.today()
    if filing.status == "辞退・取下げ":
        return "off", []
    warn_days = setting_int("warn_days", 30)
    sts, reasons = [], []
    for fr in filing.reqs.where(FilingRequirement.active == True):
        sts.append(fr.status)
        if fr.status in ("ng", "warn", "unknown"):
            reasons.append(f"{fr.req.title}: {fr.status_reason}")
    if filing.transitional_deadline:
        s, r = _due_status(filing.transitional_deadline, today, warn_days)
        if s != "ok":
            sts.append(s)
            reasons.append("経過措置 " + r)
    for d in filing.deadlines.where(Deadline.done == False):
        s, r = _due_status(d.due, today, warn_days)
        if s != "ok":
            sts.append(s)
            reasons.append(f"{d.title} {r}")
    open_alerts = filing.staff_alerts.where(StaffAlert.state.in_(["未確認", "変更届要"])).count()
    if open_alerts:
        sts.append("warn")
        reasons.append(f"職員異動による変更届確認 {open_alerts}件")
    if not sts:
        return "unknown", ["要件が登録されていません"]
    return worst(sts), reasons


# ---------------------------------------------------------------- 職員異動の影響分析
def affected_by_staff(staff, event_date=None):
    """この職員が専従・専任・配置で関わる届出と、その人を外した場合の要件割れ見込み"""
    d = event_date or dt.date.today()
    out = []
    for a in staff.assignments:
        if not a.active_on(d) and not a.active_on(dt.date.today()):
            continue
        f = a.filing
        if f.status == "辞退・取下げ":
            continue
        breaks = []
        for fr in f.reqs.where(FilingRequirement.active == True):
            if fr.req.kind not in ("staff", "qualification"):
                continue
            p = fr.params
            if p.get("role") and p["role"] != a.role:
                continue
            # 当該職員を除いた人数
            need = int(p.get("min_count", 1) or 1)
            others = 0
            for b in Assignment.select().where(Assignment.filing == f, Assignment.id != a.id):
                if p.get("role") and b.role != p["role"]:
                    continue
                if not b.active_on(d) or b.staff.status != "在職":
                    continue
                if p.get("job_type") and b.staff.job_type != p["job_type"]:
                    continue
                if p.get("qualification") and not any(
                        q.name == p["qualification"] and (q.expires is None or q.expires >= d)
                        for q in b.staff.quals):
                    continue
                others += 1
            if others < need:
                breaks.append(f"{fr.req.title}（残り{others}名/必要{need}名）")
        out.append((a, f, breaks))
    return out


def raise_staff_alerts(staff, event, event_date, user=None):
    created = []
    for a, f, breaks in affected_by_staff(staff, event_date):
        if a.role not in ("専従", "専任") and not breaks:
            continue
        detail = f"{staff.name}（{a.role}）が{event}。"
        detail += ("要件割れの可能性: " + "、".join(breaks)) if breaks else "残りの人員で要件は満たす見込み。届出内容（氏名等）の変更要否を確認してください。"
        created.append(StaffAlert.create(staff=staff, event=event, event_date=event_date,
                                         filing=f, detail=detail))
    return created
