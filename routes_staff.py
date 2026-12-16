# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""職員・資格・配置（簡易台帳）と、異動時の変更届アラート"""
from bottle import request, abort

from core import (app, render, require, current_user, audit, diff, flash, go, f, fint, fdate, q,
                  safe_back)
from models import (Staff, Qualification, Assignment, StaffAlert, Filing, STAFF_STATUS,
                    ASSIGN_ROLES, master_labels, now)
import judge

ALERT_STATES = ["未確認", "変更届要", "変更届不要", "届出済"]


@app.get("/staff")
@require("viewer")
def staff_list():
    kw, dept, st = q("kw"), q("dept"), q("st") or "在職"
    query = Staff.select().order_by(Staff.dept, Staff.kana, Staff.name)
    if kw:
        query = query.where(Staff.name.contains(kw) | Staff.kana.contains(kw) | Staff.code.contains(kw))
    if dept:
        query = query.where(Staff.dept == dept)
    if st != "all":
        query = query.where(Staff.status == st)
    rows = list(query)
    audit("view", "staff_list", "", f"kw={kw} dept={dept} st={st} n={len(rows)}")
    return render("staff_list.html", rows=rows, kw=kw, dept=dept, st=st,
                  depts=master_labels("dept"), statuses=STAFF_STATUS)


def staff_form_vals():
    return dict(code=f("code"), name=f("name"), kana=f("kana"), dept=f("dept"),
                job_type=f("job_type"), fulltime=f("fulltime") == "1", note=f("note"))


@app.route("/staff/new", method=["GET", "POST"])
@require("editor")
def staff_new():
    if request.method == "POST":
        v = staff_form_vals()
        if not v["code"] or not v["name"]:
            flash("職員番号と氏名は必須です", "danger")
            go("/staff/new")
        if Staff.get_or_none(Staff.code == v["code"]):
            flash("その職員番号は既に登録されています", "danger")
            go("/staff/new")
        s = Staff.create(**v)
        audit("create", "staff", s.id, v)
        go(f"/staff/{s.id}")
    return render("staff_form.html", s=None, depts=master_labels("dept"), jobs=master_labels("job_type"))


@app.route("/staff/<sid:int>/edit", method=["GET", "POST"])
@require("editor")
def staff_edit(sid):
    s = Staff.get_or_none(id=sid) or abort(404)
    if request.method == "POST":
        v = staff_form_vals()
        d = diff(s, list(v), v)
        old_dept = s.dept
        for k, x in v.items():
            setattr(s, k, x)
        s.updated_at = now()
        s.save()
        audit("update", "staff", s.id, d)
        if old_dept != s.dept and s.assignments.count():
            n = judge.raise_staff_alerts(s, f"異動（{old_dept}→{s.dept}）", None)
            if n:
                flash(f"配置先の施設基準 {len(n)}件に変更届確認アラートを出しました", "warning")
        go(f"/staff/{sid}")
    return render("staff_form.html", s=s, depts=master_labels("dept"), jobs=master_labels("job_type"))


@app.get("/staff/<sid:int>")
@require("viewer")
def staff_detail(sid):
    s = Staff.get_or_none(id=sid) or abort(404)
    audit("view", "staff", s.id, s.name)
    impact = judge.affected_by_staff(s)
    return render("staff_detail.html", s=s, quals=list(s.quals), assigns=list(s.assignments),
                  alerts=list(s.alerts.order_by(StaffAlert.created_at.desc())), impact=impact,
                  qual_names=master_labels("qualification"), roles=ASSIGN_ROLES,
                  filings=list(Filing.select().where(Filing.status != "辞退・取下げ").order_by(Filing.name)),
                  statuses=STAFF_STATUS)


@app.post("/staff/<sid:int>/status")
@require("editor")
def staff_status(sid):
    """退職・休職・復職の登録 → 影響する施設基準を洗い出してアラート"""
    s = Staff.get_or_none(id=sid) or abort(404)
    st, d = f("status"), fdate("status_from")
    if st not in STAFF_STATUS:
        abort(400)
    old = s.status
    s.status, s.status_from, s.updated_at = st, d, now()
    s.save()
    audit("update", "staff_status", s.id, f"{old} → {st} ({d})")
    if st in ("退職", "休職") and old != st:
        alerts = judge.raise_staff_alerts(s, st, d)
        if f("end_assignments") == "1" and d:
            for a in s.assignments:
                if a.end is None or a.end > d:
                    a.end = d
                    a.save()
        for fl in {a.filing for a in s.assignments}:
            judge.refresh_filing(fl, user=current_user())
        if alerts:
            flash(f"影響する施設基準が {len(alerts)}件あります。変更届の要否を確認してください", "warning")
        else:
            flash("専従・専任の配置はありませんでした")
    else:
        flash("更新しました")
    go(f"/staff/{sid}")


@app.post("/staff/<sid:int>/quals")
@require("editor")
def qual_add(sid):
    s = Staff.get_or_none(id=sid) or abort(404)
    if f("name"):
        qq = Qualification.create(staff=s, name=f("name"), acquired=fdate("acquired"),
                                  expires=fdate("expires"), note=f("note"))
        audit("create", "qualification", qq.id, f"{s.name}: {qq.name}")
        for fl in {a.filing for a in s.assignments}:
            judge.refresh_filing(fl, user=current_user())
    go(f"/staff/{sid}#quals")


@app.post("/quals/<qid:int>/delete")
@require("editor")
def qual_delete(qid):
    qq = Qualification.get_or_none(id=qid) or abort(404)
    sid = qq.staff_id
    audit("delete", "qualification", qq.id, f"{qq.staff.name}: {qq.name}")
    qq.delete_instance()
    go(f"/staff/{sid}#quals")


@app.post("/staff/<sid:int>/assign")
@require("editor")
def assign_add(sid):
    s = Staff.get_or_none(id=sid) or abort(404)
    fl = Filing.get_or_none(id=fint("filing_id")) or abort(400)
    a = Assignment.create(staff=s, filing=fl, role=f("role") or "専従", start=fdate("start"),
                          end=fdate("end"), note=f("note"))
    audit("create", "assignment", a.id, f"{s.name} → {fl.name} ({a.role})")
    judge.refresh_filing(fl, user=current_user())
    go(f"/staff/{sid}#assign")


@app.post("/assignments/<aid:int>/end")
@require("editor")
def assign_end(aid):
    a = Assignment.get_or_none(id=aid) or abort(404)
    d = fdate("end")
    a.end = d
    a.save()
    audit("update", "assignment", a.id, f"end={d}")
    if a.role in ("専従", "専任"):
        n = judge.raise_staff_alerts(a.staff, "配置終了", d)
        if n:
            flash(f"変更届確認アラートを {len(n)}件出しました", "warning")
    judge.refresh_filing(a.filing, user=current_user())
    go(f"/staff/{a.staff_id}#assign")


@app.post("/assignments/<aid:int>/delete")
@require("editor")
def assign_delete(aid):
    a = Assignment.get_or_none(id=aid) or abort(404)
    sid, fl = a.staff_id, a.filing
    audit("delete", "assignment", a.id, f"{a.staff.name} → {fl.name}")
    a.delete_instance()
    judge.refresh_filing(fl, user=current_user())
    go(safe_back(f"/staff/{sid}#assign"))


# ---------------------------------------------------------------- アラート
@app.get("/alerts")
@require("viewer")
def alerts():
    st = q("st") or "open"
    query = StaffAlert.select().order_by(StaffAlert.created_at.desc())
    if st == "open":
        query = query.where(StaffAlert.state.in_(["未確認", "変更届要"]))
    return render("alerts.html", rows=list(query), st=st, states=ALERT_STATES)


@app.post("/alerts/<aid:int>")
@require("approver")
def alert_decide(aid):
    a = StaffAlert.get_or_none(id=aid) or abort(404)
    st = f("state")
    if st not in ALERT_STATES:
        abort(400)
    a.state, a.decision_note, a.decided_by, a.decided_at = st, f("decision_note"), current_user(), now()
    a.save()
    audit("update", "staff_alert", a.id, f"{st}: {a.decision_note}")
    if st == "変更届要" and f("make_deadline") == "1" and fdate("due"):
        from models import Deadline
        Deadline.create(filing=a.filing, title=f"変更届提出（{a.staff.name} {a.event}）", due=fdate("due"))
    flash("判断を記録しました")
    go(safe_back("/alerts"))
