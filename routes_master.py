# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""改定版・施設基準テンプレート・要件テンプレート"""
import json

from bottle import request, abort

from core import (app, render, require, current_user, audit, flash, go, f, fint, ffloat,
                  fdate, q)
from models import (Edition, StandardTemplate, RequirementTemplate, Filing, FilingRequirement,
                    Metric, REQ_KINDS, ASSIGN_ROLES, master_labels, db)

PARAM_KEYS = {
    "staff": ["role", "job_type", "qualification", "min_count", "fulltime_only"],
    "qualification": ["role", "job_type", "qualification", "min_count", "fulltime_only"],
    "training": ["keyword", "times_per_year", "min_rate"],
    "committee": ["keyword", "times_per_year"],
    "metric": ["metric_code", "op", "threshold", "warn_margin", "months", "max_age_months"],
}
NUM_KEYS = {"min_count": int, "times_per_year": int, "months": int, "max_age_months": int,
            "min_rate": float, "threshold": float, "warn_margin": float}


def params_from_form(kind):
    p = {}
    for k in PARAM_KEYS.get(kind, []):
        if k == "fulltime_only":
            p[k] = f("p_fulltime_only") == "1"
            continue
        v = f("p_" + k)
        if v == "":
            continue
        if k in NUM_KEYS:
            try:
                v = NUM_KEYS[k](v)
            except ValueError:
                continue
        p[k] = v
    extra = f("params_extra")
    if extra:
        try:
            p.update(json.loads(extra))
        except ValueError:
            flash("追加パラメータのJSONが不正なため無視しました", "warning")
    return p


# ---------------------------------------------------------------- 版
@app.get("/editions")
@require("viewer")
def editions():
    eds = list(Edition.select().order_by(Edition.valid_from.desc()))
    return render("editions.html", eds=eds)


@app.post("/editions/new")
@require("editor")
def edition_new():
    if not f("name") or not fdate("valid_from"):
        flash("版の名称と適用開始日は必須です", "danger")
        go("/editions")
    e = Edition.create(name=f("name"), valid_from=fdate("valid_from"), valid_to=fdate("valid_to"),
                       note=f("note"))
    src = Edition.get_or_none(id=fint("clone_from"))
    n = 0
    if src:
        with db.atomic():
            for t in src.templates:
                clone_template(t, e)
                n += 1
        if f("close_prev") == "1" and e.valid_from:
            import datetime as dt
            src.valid_to = e.valid_from - dt.timedelta(days=1)
            src.save()
    audit("create", "edition", e.id, f"{e.name} clone_from={src.name if src else ''} templates={n}")
    flash(f"版「{e.name}」を作成しました" + (f"（{n}件のテンプレートを複製。内容を新しい告示・通知に合わせて修正してください）" if n else ""))
    go(f"/templates?edition={e.id}")


@app.post("/editions/<eid:int>/edit")
@require("editor")
def edition_edit(eid):
    e = Edition.get_or_none(id=eid) or abort(404)
    e.name, e.valid_from, e.valid_to, e.note = f("name") or e.name, fdate("valid_from") or e.valid_from, fdate("valid_to"), f("note")
    e.save()
    audit("update", "edition", e.id, e.name)
    flash("更新しました")
    go("/editions")


def clone_template(t, edition):
    nt = StandardTemplate.create(edition=edition, code=t.code, name=t.name, category=t.category,
                                 description=t.description, source_note=t.source_note,
                                 is_sample=t.is_sample, prev=t)
    for r in t.requirements:
        RequirementTemplate.create(template=nt, sort=r.sort, kind=r.kind, title=r.title,
                                   description=r.description, params=r.params,
                                   cycle_months=r.cycle_months, evidence_hint=r.evidence_hint,
                                   evidence_required=r.evidence_required)
    return nt


# ---------------------------------------------------------------- テンプレート
@app.get("/templates")
@require("viewer")
def templates():
    eds = list(Edition.select().order_by(Edition.valid_from.desc()))
    eid = q("edition")
    ed = Edition.get_or_none(id=eid) if eid else next((e for e in eds if e.is_current), eds[0] if eds else None)
    tpls = list(ed.templates.order_by(StandardTemplate.category, StandardTemplate.name)) if ed else []
    used = {t.id: Filing.select().where(Filing.template == t).count() for t in tpls}
    return render("templates.html", eds=eds, ed=ed, tpls=tpls, used=used)


@app.route("/templates/new", method=["GET", "POST"])
@require("editor")
def template_new():
    if request.method == "POST":
        ed = Edition.get_or_none(id=fint("edition_id")) or abort(400)
        if not f("code") or not f("name"):
            flash("コードと名称は必須です", "danger")
            go(f"/templates/new?edition={ed.id}")
        t = StandardTemplate.create(edition=ed, code=f("code"), name=f("name"), category=f("category"),
                                    description=f("description"), source_note=f("source_note"))
        audit("create", "template", t.id, t.name)
        go(f"/templates/{t.id}")
    return render("template_form.html", t=None, eds=list(Edition.select().order_by(Edition.valid_from.desc())),
                  ed_id=q("edition"), cats=master_labels("category"))


@app.route("/templates/<tid:int>/edit", method=["GET", "POST"])
@require("editor")
def template_edit(tid):
    t = StandardTemplate.get_or_none(id=tid) or abort(404)
    if request.method == "POST":
        t.code, t.name, t.category = f("code") or t.code, f("name") or t.name, f("category")
        t.description, t.source_note = f("description"), f("source_note")
        t.is_sample = f("is_sample") == "1"
        t.save()
        audit("update", "template", t.id, t.name)
        flash("更新しました")
        go(f"/templates/{t.id}")
    return render("template_form.html", t=t, eds=None, ed_id=None, cats=master_labels("category"))


@app.get("/templates/<tid:int>")
@require("viewer")
def template_detail(tid):
    t = StandardTemplate.get_or_none(id=tid) or abort(404)
    reqs = list(t.requirements.order_by(RequirementTemplate.sort))
    filings = list(Filing.select().where(Filing.template == t))
    history = []
    p = t.prev
    while p:
        history.append(p)
        p = p.prev
    return render("template_detail.html", t=t, reqs=reqs, filings=filings, history=history,
                  newer=list(t.next_versions), eds=list(Edition.select().order_by(Edition.valid_from.desc())))


@app.post("/templates/<tid:int>/clone")
@require("editor")
def template_clone(tid):
    t = StandardTemplate.get_or_none(id=tid) or abort(404)
    ed = Edition.get_or_none(id=fint("edition_id")) or abort(400)
    nt = clone_template(t, ed)
    audit("create", "template", nt.id, f"clone of {t.id} into {ed.name}")
    flash(f"「{ed.name}」版に複製しました")
    go(f"/templates/{nt.id}")


@app.post("/templates/<tid:int>/delete")
@require("admin")
def template_delete(tid):
    t = StandardTemplate.get_or_none(id=tid) or abort(404)
    if Filing.select().where(Filing.template == t).exists() or \
            FilingRequirement.select().join(RequirementTemplate).where(RequirementTemplate.template == t).exists():
        flash("届出や判定履歴で使われているテンプレートは削除できません", "danger")
        go(f"/templates/{tid}")
    eid = t.edition_id
    audit("delete", "template", t.id, t.name)
    t.delete_instance(recursive=True)
    go(f"/templates?edition={eid}")


def _in_use(r):
    return FilingRequirement.select().where(FilingRequirement.req == r).exists()


@app.route("/templates/<tid:int>/reqs/new", method=["GET", "POST"])
@app.route("/reqtpl/<rid:int>/edit", method=["GET", "POST"])
@require("editor")
def reqtpl_form(tid=None, rid=None):
    r = RequirementTemplate.get_or_none(id=rid) if rid else None
    t = r.template if r else (StandardTemplate.get_or_none(id=tid) or abort(404))
    if request.method == "POST":
        kind = f("kind")
        vals = dict(kind=kind, title=f("title"), description=f("description"),
                    params=json.dumps(params_from_form(kind), ensure_ascii=False),
                    cycle_months=fint("cycle_months"), evidence_hint=f("evidence_hint"),
                    evidence_required=f("evidence_required") == "1", sort=fint("sort"))
        if not vals["title"]:
            flash("要件名は必須です", "danger")
            go(request.path)
        if r:
            before = {k: getattr(r, k) for k in vals}
            for k, v in vals.items():
                setattr(r, k, v)
            r.save()
            audit("update", "requirement_template", r.id, {"before": before, "after": vals})
            if _in_use(r):
                flash("判定中の届出にも即時反映されます。改定による変更は「版」を新しく作って行ってください", "warning")
        else:
            if not vals["sort"]:
                vals["sort"] = (t.requirements.count() + 1) * 10
            r = RequirementTemplate.create(template=t, **vals)
            audit("create", "requirement_template", r.id, vals)
            # 既に届出済みの施設基準にも要件を追加
            for fl in Filing.select().where(Filing.template == t):
                FilingRequirement.create(filing=fl, req=r, assignee=fl.owner)
        go(f"/templates/{t.id}")
    return render("reqtpl_form.html", r=r, t=t, kinds=REQ_KINDS, roles=ASSIGN_ROLES,
                  quals=master_labels("qualification"), jobs=master_labels("job_type"),
                  metrics=list(Metric.select()), p=(r.p if r else {}), keys=PARAM_KEYS,
                  in_use=(_in_use(r) if r else False))


@app.post("/reqtpl/<rid:int>/delete")
@require("editor")
def reqtpl_delete(rid):
    r = RequirementTemplate.get_or_none(id=rid) or abort(404)
    tid = r.template_id
    if _in_use(r):
        flash("届出で使われている要件は削除できません。新しい版で外してください", "danger")
    else:
        audit("delete", "requirement_template", r.id, r.title)
        r.delete_instance()
    go(f"/templates/{tid}")
