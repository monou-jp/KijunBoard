# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""確認依頼タスク・研修/委員会実績・実績値・定例報告・適時調査"""
import datetime as dt
import json

from bottle import request, abort
from markupsafe import Markup, escape

from core import (app, render, require, current_user, audit, flash, go, f, fint, ffloat, fdate, q,
                  safe_back, fobj)
from models import (Task, FilingRequirement, Filing, User, TrainingSession, CommitteeMeeting,
                    Metric, MetricValue, RequirementTemplate, ReportCycle, ReportItem,
                    ChecklistItemMaster, Inspection, Finding, TASK_STATUS, FINDING_STATUS,
                    get_setting, setting_int, now)
import judge


# ---------------------------------------------------------------- タスク・確認依頼
@app.get("/tasks")
@require("viewer")
def tasks():
    u = current_user()
    scope, st = q("scope") or ("mine" if not u.can("editor") else "all"), q("st") or "open"
    query = Task.select().order_by(Task.due.asc(nulls="LAST"), Task.created_at.desc())
    if scope == "mine":
        query = query.where(Task.assignee == u)
    if st == "open":
        query = query.where(Task.status != "完了")
    return render("tasks.html", rows=list(query), scope=scope, st=st)


@app.route("/tasks/new", method=["GET", "POST"])
@require("editor")
def task_new():
    fr = FilingRequirement.get_or_none(id=request.params.get("freq")) if request.params.get("freq") else None
    fl = fr.filing if fr else (Filing.get_or_none(id=request.params.get("filing")) if request.params.get("filing") else None)
    if request.method == "POST":
        if not f("title"):
            flash("件名は必須です", "danger")
            go(request.path + ("?" + request.query_string if request.query_string else ""))
        t = Task.create(title=f("title"), filing=fl, freq=fr, assignee=fobj(User, "assignee_id"),
                        requester=current_user(), due=fdate("due"), body=f("body"))
        audit("create", "task", t.id, t.title)
        flash("確認依頼を登録しました")
        go(f"/tasks/{t.id}")
    title = ""
    if fr:
        title = f"【確認依頼】{fl.name}／{fr.req.title}"
    body = ""
    if fr:
        body = (fr.req.evidence_hint and f"用意してほしい資料: {fr.req.evidence_hint}\n") or ""
        body += f"現在の判定: {judge.STATUS_LABEL.get(fr.status)}（{fr.status_reason}）"
    due = fr.next_due if fr and fr.next_due else dt.date.today() + dt.timedelta(days=14)
    return render("task_form.html", fr=fr, fl=fl, title=title, body=body, due=due,
                  users=list(User.select().where(User.active == True).order_by(User.dept, User.name)))


@app.get("/tasks/<tid:int>")
@require("viewer")
def task_detail(tid):
    t = Task.get_or_none(id=tid) or abort(404)
    from models import master_labels
    return render("task_detail.html", t=t, statuses=TASK_STATUS, ev_kinds=master_labels("evidence_kind"))


@app.post("/tasks/<tid:int>")
@require("submitter")
def task_update(tid):
    t = Task.get_or_none(id=tid) or abort(404)
    u = current_user()
    if not u.can("editor") and t.assignee_id != u.id:
        abort(403)
    st = f("status")
    if st not in TASK_STATUS:
        abort(400)
    if st in ("完了", "差戻し") and not u.can("editor"):
        st = "提出済"
    before = t.status
    t.status, t.updated_at = st, now()
    if f("response"):
        stamp = f"[{now():%Y/%m/%d %H:%M} {u.name}] "
        t.response = (t.response + "\n" if t.response else "") + stamp + f("response")
    t.save()
    audit("update", "task", t.id, f"{before} → {st}")
    flash("更新しました")
    go(f"/tasks/{tid}")


# ---------------------------------------------------------------- 研修・委員会の実績
@app.get("/activities")
@require("viewer")
def activities():
    tr = list(TrainingSession.select().order_by(TrainingSession.held_on.desc()).limit(200))
    cm = list(CommitteeMeeting.select().order_by(CommitteeMeeting.held_on.desc()).limit(200))
    return render("activities.html", tr=tr, cm=cm)


@app.post("/activities/training")
@require("submitter")
def training_add():
    if not f("title") or not fdate("held_on"):
        flash("研修名と実施日は必須です", "danger")
    else:
        t = TrainingSession.create(title=f("title"), held_on=fdate("held_on"), target_count=fint("target_count"),
                                   attended_count=fint("attended_count"), dept=f("dept"), note=f("note"))
        audit("create", "training_session", t.id, f"{t.title} {t.held_on}")
        judge.refresh_all(user=current_user())
        flash("研修実績を登録しました")
    go("/activities")


@app.post("/activities/committee")
@require("submitter")
def committee_add():
    if not f("committee") or not fdate("held_on"):
        flash("委員会名と開催日は必須です", "danger")
    else:
        c = CommitteeMeeting.create(committee=f("committee"), held_on=fdate("held_on"),
                                    attendees=fint("attendees"), has_minutes=f("has_minutes") == "1",
                                    note=f("note"))
        audit("create", "committee_meeting", c.id, f"{c.committee} {c.held_on}")
        judge.refresh_all(user=current_user())
        flash("委員会開催実績を登録しました")
    go("/activities")


@app.post("/activities/<kind>/<aid:int>/delete")
@require("editor")
def activity_delete(kind, aid):
    M = {"training": TrainingSession, "committee": CommitteeMeeting}.get(kind) or abort(404)
    o = M.get_or_none(id=aid) or abort(404)
    audit("delete", M.__name__, o.id)
    o.delete_instance()
    judge.refresh_all(user=current_user())
    go("/activities")


# ---------------------------------------------------------------- 実績値
def metric_rules(m):
    """この実績値を参照している要件（基準値など）"""
    out = []
    for fr in FilingRequirement.select().join(RequirementTemplate).where(
            FilingRequirement.active == True, RequirementTemplate.kind == "metric"):
        p = fr.params
        if p.get("metric_code") == m.code:
            out.append((fr, p))
    return out


def svg_chart(vals, rules, width=640, height=220):
    """依存ライブラリなしの折れ線SVG"""
    if not vals:
        return Markup('<div class="text-muted small">データがありません</div>')
    ys = [v.value for v in vals]
    lines = []
    for fr, p in rules:
        try:
            lines.append((float(p["threshold"]), float(p.get("warn_margin", 0) or 0), p.get("op", "<=")))
        except (KeyError, ValueError, TypeError):
            pass
    allv = ys + [t for t, _, _ in lines]
    lo, hi = min(allv), max(allv)
    pad = (hi - lo) * 0.15 or 1
    lo, hi = lo - pad, hi + pad
    L, R, T, B = 48, 12, 12, 28
    w, h = width - L - R, height - T - B
    n = len(vals)
    X = lambda i: L + (w * i / max(n - 1, 1))
    Y = lambda v: T + h - (v - lo) / (hi - lo) * h
    parts = [f'<svg viewBox="0 0 {width} {height}" class="kb-chart" role="img" aria-label="推移グラフ">']
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        y = Y(v)
        parts.append(f'<line x1="{L}" x2="{width - R}" y1="{y:.1f}" y2="{y:.1f}" class="grid"/>')
        parts.append(f'<text x="{L - 6}" y="{y + 4:.1f}" text-anchor="end" class="axis">{v:.1f}</text>')
    for t, mg, op in lines:
        if mg:
            y1, y2 = (Y(t), Y(t - mg)) if op == "<=" else (Y(t + mg), Y(t))
            parts.append(f'<rect x="{L}" y="{min(y1, y2):.1f}" width="{w}" height="{abs(y2 - y1):.1f}" class="warnband"/>')
        parts.append(f'<line x1="{L}" x2="{width - R}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" class="threshold"/>')
        parts.append(f'<text x="{width - R}" y="{Y(t) - 4:.1f}" text-anchor="end" class="thlabel">基準 {escape(op)} {t:g}</text>')
    pts = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(ys))
    parts.append(f'<polyline points="{pts}" class="series"/>')
    step = max(1, n // 8)
    for i, v in enumerate(vals):
        parts.append(f'<circle cx="{X(i):.1f}" cy="{Y(v.value):.1f}" r="3" class="dot"><title>{v.ym}: {v.value:g}</title></circle>')
        if i % step == 0 or i == n - 1:
            parts.append(f'<text x="{X(i):.1f}" y="{height - 8}" text-anchor="middle" class="axis">{v.ym[2:]}</text>')
    parts.append("</svg>")
    return Markup("".join(parts))


@app.get("/metrics")
@require("viewer")
def metrics():
    rows = []
    for m in Metric.select().order_by(Metric.code):
        vals = judge.metric_series(m, 12)
        rules = metric_rules(m)
        sts = [fr.status for fr, _ in rules]
        rows.append((m, vals, rules, judge.worst(sts) if sts else None,
                     svg_chart(vals, rules, 320, 90)))
    return render("metrics.html", rows=rows)


@app.post("/metrics/new")
@require("editor")
def metric_new():
    if not f("code") or not f("name"):
        flash("コードと名称は必須です", "danger")
    elif Metric.get_or_none(Metric.code == f("code")):
        flash("そのコードは既にあります", "danger")
    else:
        m = Metric.create(code=f("code"), name=f("name"), unit=f("unit"), note=f("note"))
        audit("create", "metric", m.id, m.name)
    go("/metrics")


@app.get("/metrics/<mid:int>")
@require("viewer")
def metric_detail(mid):
    m = Metric.get_or_none(id=mid) or abort(404)
    vals = judge.metric_series(m, 36)
    rules = metric_rules(m)
    today = dt.date.today()
    last_month = (today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
    return render("metric_detail.html", m=m, vals=vals, rules=rules, chart=svg_chart(vals, rules),
                  default_ym=last_month)


@app.post("/metrics/<mid:int>/values")
@require("editor")
def metric_value(mid):
    m = Metric.get_or_none(id=mid) or abort(404)
    ym = f("ym")[:7].replace("/", "-")
    try:
        dt.datetime.strptime(ym, "%Y-%m")
    except ValueError:
        flash("年月は YYYY-MM で入力してください", "danger")
        go(f"/metrics/{mid}")
    v = ffloat("value")
    if v is None:
        flash("数値を入力してください", "danger")
        go(f"/metrics/{mid}")
    mv = MetricValue.get_or_none(MetricValue.metric == m, MetricValue.ym == ym)
    if mv:
        audit("update", "metric_value", mv.id, f"{m.code} {ym}: {mv.value} → {v}")
        mv.value, mv.note, mv.updated_by, mv.updated_at = v, f("note"), current_user(), now()
        mv.save()
    else:
        mv = MetricValue.create(metric=m, ym=ym, value=v, note=f("note"), updated_by=current_user())
        audit("create", "metric_value", mv.id, f"{m.code} {ym}: {v}")
    for fr, _ in metric_rules(m):
        judge.refresh(fr, user=current_user())
    flash(f"{ym} の実績を保存しました")
    go(f"/metrics/{mid}")


@app.post("/metric-values/<vid:int>/delete")
@require("editor")
def metric_value_delete(vid):
    mv = MetricValue.get_or_none(id=vid) or abort(404)
    mid = mv.metric_id
    audit("delete", "metric_value", mv.id, f"{mv.metric.code} {mv.ym}: {mv.value}")
    mv.delete_instance()
    go(f"/metrics/{mid}")


# ---------------------------------------------------------------- 定例報告
@app.get("/report")
@require("viewer")
def report_list():
    cycles = list(ReportCycle.select().order_by(ReportCycle.year.desc()))
    stats = {c.id: (c.items.where(ReportItem.done == True).count(), c.items.count()) for c in cycles}
    return render("report_list.html", cycles=cycles, stats=stats, this_year=dt.date.today().year)


@app.post("/report/new")
@require("editor")
def report_new():
    y = fint("year")
    if not y or ReportCycle.get_or_none(ReportCycle.year == y):
        flash("年が不正か、既に作成済みです", "danger")
        go("/report")
    try:
        due = dt.date(y, setting_int("report_month", 7), setting_int("report_day", 31))
    except ValueError:
        due = None
    c = ReportCycle.create(year=y, due=fdate("due") or due)
    for i, m in enumerate(ChecklistItemMaster.select().order_by(ChecklistItemMaster.sort)):
        ReportItem.create(cycle=c, title=m.title, sort=i, due=c.due)
    audit("create", "report_cycle", c.id, y)
    go(f"/report/{y}")


@app.get("/report/<year:int>")
@require("viewer")
def report_detail(year):
    c = ReportCycle.get_or_none(ReportCycle.year == year) or abort(404)
    judge.refresh_all()
    filings = [(fl, *judge.filing_status(fl)) for fl in
               Filing.select().where(Filing.status == "算定中").order_by(Filing.category, Filing.name)]
    return render("report_detail.html", c=c, items=list(c.items.order_by(ReportItem.sort)),
                  filings=filings, users=list(User.select().where(User.active == True)))


@app.post("/report/<year:int>")
@require("editor")
def report_update(year):
    c = ReportCycle.get_or_none(ReportCycle.year == year) or abort(404)
    c.due, c.submitted_on, c.note = fdate("due"), fdate("submitted_on"), f("note")
    c.save()
    for it in c.items:
        done = f(f"done_{it.id}") == "1"
        if done and not it.done:
            it.done_at = now()
        it.done = done
        it.assignee = fobj(User, f"assignee_{it.id}")
        it.note = f(f"note_{it.id}")
        it.save()
    if f("new_item"):
        ReportItem.create(cycle=c, title=f("new_item"), sort=c.items.count() + 1, due=c.due)
    audit("update", "report_cycle", c.id, year)
    flash("保存しました")
    go(f"/report/{year}")


# ---------------------------------------------------------------- 適時調査・指摘事項
@app.get("/inspections")
@require("viewer")
def inspections():
    rows = list(Inspection.select().order_by(Inspection.held_on.desc(nulls="LAST")))
    open_f = list(Finding.select().where(Finding.status.in_(["未対応", "対応中"])).order_by(Finding.due.asc(nulls="LAST")))
    return render("inspections.html", rows=rows, open_f=open_f)


@app.post("/inspections/new")
@require("editor")
def inspection_new():
    if not f("title"):
        flash("件名は必須です", "danger")
        go("/inspections")
    i = Inspection.create(title=f("title"), held_on=fdate("held_on"), kind=f("kind") or "適時調査", note=f("note"))
    audit("create", "inspection", i.id, i.title)
    go(f"/inspections/{i.id}")


@app.get("/inspections/<iid:int>")
@require("viewer")
def inspection_detail(iid):
    i = Inspection.get_or_none(id=iid) or abort(404)
    return render("inspection_detail.html", i=i, findings=list(i.findings),
                  filings=list(Filing.select().order_by(Filing.name)), statuses=FINDING_STATUS)


@app.post("/inspections/<iid:int>/findings")
@require("editor")
def finding_add(iid):
    i = Inspection.get_or_none(id=iid) or abort(404)
    if f("content"):
        x = Finding.create(inspection=i, filing=fobj(Filing, "filing_id"), content=f("content"),
                           severity=f("severity") or "指摘", due=fdate("due"))
        audit("create", "finding", x.id, x.content[:60])
    go(f"/inspections/{iid}")


@app.post("/findings/<fid:int>")
@require("editor")
def finding_update(fid):
    x = Finding.get_or_none(id=fid) or abort(404)
    st = f("status")
    if st in FINDING_STATUS:
        x.status = st
    x.response, x.due, x.updated_at = f("response"), fdate("due"), now()
    x.save()
    audit("update", "finding", x.id, st)
    flash("更新しました")
    go(safe_back(f"/inspections/{x.inspection_id}"))
