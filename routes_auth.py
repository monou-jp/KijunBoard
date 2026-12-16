# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""ログイン・初期セットアップ・ダッシュボード"""
import datetime as dt

from bottle import request

import config
from core import (app, render, require, login_user, logout_user, current_user, audit,
                  flash, go, f, fint, hash_pw, check_pw, dummy_check_pw, pw_policy_error,
                  safe_next, client_ip, revoke_sessions)
from models import (User, Filing, FilingRequirement, Task, StaffAlert, Deadline, Finding,
                    ReportCycle, AuditLog, set_setting, get_setting, setting_int, now, db)
import judge


@app.get("/login")
def login_form():
    if User.select().count() == 0:
        go("/setup")
    return render("login.html", next=safe_next(request.query.getunicode("next", "/")), error=None)


@app.post("/login")
def login_post():
    username, pw = f("username"), f("password")
    nxt = safe_next(f("next"))
    u = User.get_or_none(User.username == username)
    locked = bool(u and u.locked_until and u.locked_until > now())
    if u is None:
        dummy_check_pw(pw)
        ok = False
    else:
        ok = check_pw(pw, u.password_hash)
    if ok and u.active and not locked:
        login_user(u)
        AuditLog.create(user=u, username=u.username, action="login", target="user",
                        target_id=u.id, ip=client_ip())
        go(nxt)
    # ユーザーの存在有無が分からないよう、ロック中も同じ文言にする
    err = "ユーザー名またはパスワードが違うか、アカウントが一時的にロックされています"
    if u and not locked:
        u.failed_count += 1
        if u.failed_count >= 5:
            u.locked_until = now() + dt.timedelta(minutes=15)
            u.failed_count = 0
        u.save()
    AuditLog.create(username=username[:50], action="login_failed", target="user",
                    detail="locked" if locked else "", ip=client_ip())
    return render("login.html", next=nxt, error=err)


@app.route("/logout", method=["GET", "POST"])
def logout():
    if current_user():
        audit("logout", "user")
    logout_user()
    go("/login")


@app.route("/setup", method=["GET", "POST"])
def setup():
    """初回起動時のみ：病院名と管理者の作成"""
    if User.select().count() > 0:
        go("/login")
    err = None
    if request.method == "POST":
        pw = f("password")
        err = pw_policy_error(pw)
        if not f("username") or not f("name"):
            err = "ユーザー名と氏名を入力してください"
        if not err and pw != (f("password2")):
            err = "確認用パスワードが一致しません"
        fsm = fint("fiscal_start_month", 4)
        if not err and not 1 <= fsm <= 12:
            err = "年度の開始月は1〜12で入力してください"
        if not err:
            with db.atomic():
                # 同時に2人がセットアップした場合に管理者が2人できないよう、トランザクション内で再確認
                if User.select().count() > 0:
                    go("/login")
                set_setting("hospital_name", f("hospital_name") or "（未設定）病院")
                set_setting("fiscal_start_month", fsm)
                set_setting("bed_count", f("bed_count"))
                u = User.create(username=f("username"), name=f("name"), dept=f("dept"),
                                role="admin", password_hash=hash_pw(pw))
                if f("load_samples") == "1":
                    import demo
                    demo.load_sample_templates()
            login_user(u)
            AuditLog.create(user=u, username=u.username, action="setup", target="system",
                            ip=client_ip())
            go("/")
    return render("setup.html", error=err, user=None)


@app.route("/account/password", method=["GET", "POST"])
@require("viewer")
def account_password():
    u = current_user()
    err = None
    if request.method == "POST":
        if config.DEMO_MODE:
            flash("デモモードではパスワードを変更できません", "warning")
            go("/")
        cur = f("current")
        new = f("new")
        if not check_pw(cur, u.password_hash):
            err = "現在のパスワードが違います"
        else:
            err = pw_policy_error(new)
            if not err and new != (f("new2")):
                err = "確認用パスワードが一致しません"
            if not err and check_pw(new, u.password_hash):
                err = "現在と同じパスワードは使えません"
        if not err:
            u.password_hash = hash_pw(new)
            u.must_change_pw = False
            u.save()
            # 他の端末のセッションは無効にする
            revoke_sessions(u, keep_current=True)
            audit("update", "user_password", u.id)
            flash("パスワードを変更しました")
            go("/")
    return render("password.html", error=err)


@app.get("/")
@require("viewer")
def dashboard():
    u = current_user()
    judge.refresh_all(user=None)
    today = dt.date.today()
    warn_days = setting_int("warn_days", 30)
    filings = list(Filing.select().where(Filing.status != "辞退・取下げ").order_by(Filing.category, Filing.name))
    rows = []
    counts = {"ok": 0, "warn": 0, "ng": 0, "unknown": 0}
    for fl in filings:
        st, reasons = judge.filing_status(fl)
        counts[st] = counts.get(st, 0) + 1
        rows.append((fl, st, reasons))
    rows.sort(key=lambda r: -judge.RANK.get(r[1], 1))

    # 期限一覧（次回期限・経過措置・期限）
    horizon = today + dt.timedelta(days=max(warn_days * 3, 90))
    due = []
    for fr in (FilingRequirement.select().join(Filing)
               .where(FilingRequirement.active == True, FilingRequirement.next_due.is_null(False),
                      FilingRequirement.next_due <= horizon, Filing.status != "辞退・取下げ")):
        due.append((fr.next_due, fr.req.title, fr.filing, f"/freqs/{fr.id}"))
    for fl in filings:
        if fl.transitional_deadline and fl.transitional_deadline <= horizon:
            due.append((fl.transitional_deadline, "経過措置期限", fl, f"/filings/{fl.id}"))
    for d in Deadline.select().where(Deadline.done == False, Deadline.due <= horizon):
        due.append((d.due, d.title, d.filing, f"/filings/{d.filing_id}" if d.filing_id else "/"))
    cyc = ReportCycle.get_or_none(ReportCycle.year == today.year)
    if cyc and cyc.due and not cyc.submitted_on and cyc.due <= horizon:
        due.append((cyc.due, f"{cyc.year}年 定例報告", None, f"/report/{cyc.year}"))
    due.sort(key=lambda x: x[0])

    my_tasks = list(Task.select().where(Task.assignee == u, Task.status.not_in(["完了"]))
                    .order_by(Task.due.asc(nulls="LAST")))
    open_tasks = Task.select().where(Task.status.not_in(["完了"])).count()
    alerts = list(StaffAlert.select().where(StaffAlert.state.in_(["未確認", "変更届要"]))
                  .order_by(StaffAlert.created_at.desc()))
    findings = Finding.select().where(Finding.status.in_(["未対応", "対応中"])).count()
    return render("dashboard.html", rows=rows, counts=counts, due=due[:30], my_tasks=my_tasks,
                  open_tasks=open_tasks, alerts=alerts, findings=findings)
