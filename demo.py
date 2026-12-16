# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""サンプル要件テンプレートとデモ用ダミーデータ

注意: ここに含まれる施設基準名・要件・数値はすべて「動作確認用のサンプル」です。
実際の運用では、最新の告示・通知・地方厚生局の資料で確認し、病院側で修正してください。
"""
import datetime as dt
import json
import os
import random
import shutil
import uuid

import config
from models import (db, ALL_MODELS, init_db, Edition, StandardTemplate, RequirementTemplate, User,
                    Filing, FilingRequirement, Judgment, Evidence, FilingDocument, Deadline, Staff,
                    Qualification, Assignment, TrainingSession, CommitteeMeeting, Metric, MetricValue,
                    Task, ReportCycle, ReportItem, ChecklistItemMaster, Inspection, Finding,
                    set_setting, AuditLog)

DEMO_PASSWORD = "demo-pass-2026"
SAMPLE_NOTE = "【サンプル】数値・要件は動作確認用の例です。必ず最新の告示・通知で確認し修正してください。"

# (code, name, category, [ (kind, title, params, cycle, evidence_hint, evidence_required) ])
SAMPLE_TEMPLATES = [
    ("ACUTE-GEN", "急性期一般入院料（サンプル）", "基本診療料（入院基本料）", [
        ("metric", "平均在院日数", {"metric_code": "ALOS", "op": "<=", "threshold": 21, "warn_margin": 1.5, "months": 3}, 0,
         "病棟別・月別の平均在院日数集計表", False),
        ("metric", "重症度、医療・看護必要度 該当患者割合", {"metric_code": "NURSING_NEED", "op": ">=", "threshold": 25, "warn_margin": 2, "months": 3}, 0,
         "必要度の集計表（直近3か月）", False),
        ("metric", "月平均夜勤時間数", {"metric_code": "NIGHT_HOURS", "op": "<=", "threshold": 72, "warn_margin": 3, "months": 1}, 0,
         "様式9 勤務実績表", False),
        ("record", "様式9（勤務実績）の月次作成・保管", {}, 1, "様式9（月次）", True),
    ]),
    ("SAFETY-2", "医療安全対策加算2（サンプル）", "基本診療料（入院基本料等加算）", [
        ("staff", "医療安全管理者（専任）の配置", {"role": "専任", "qualification": "医療安全管理者研修修了", "min_count": 1}, 0,
         "配置辞令・研修修了証の写し", False),
        ("committee", "医療安全管理委員会の定期開催", {"keyword": "医療安全"}, 1, "委員会議事録", False),
        ("training", "医療安全に関する職員研修（年2回）", {"keyword": "医療安全", "times_per_year": 2, "min_rate": 80}, 6,
         "研修記録・受講者名簿", False),
        ("posting", "医療安全管理体制の院内掲示", {}, 12, "掲示物の写真（掲示場所がわかるもの）", True),
        ("record", "医療安全管理指針・マニュアルの整備", {}, 12, "指針・マニュアル（最新版）", True),
    ]),
    ("INFECT-3", "感染対策向上加算3（サンプル）", "基本診療料（入院基本料等加算）", [
        ("staff", "感染制御チーム 専任看護師", {"role": "専任", "job_type": "看護師", "min_count": 1}, 0, "チーム名簿", False),
        ("staff", "感染制御チーム 医師", {"role": "配置", "job_type": "医師", "min_count": 1}, 0, "チーム名簿", False),
        ("committee", "院内感染対策委員会の開催", {"keyword": "感染対策"}, 1, "委員会議事録", False),
        ("training", "院内感染対策研修（年2回）", {"keyword": "感染", "times_per_year": 2}, 6, "研修記録", False),
        ("other", "連携医療機関とのカンファレンス参加", {}, 3, "参加記録", True),
        ("posting", "院内感染対策の院内掲示", {}, 12, "掲示物写真", True),
    ]),
    ("DISCHARGE-1", "入退院支援加算1（サンプル）", "基本診療料（入院基本料等加算）", [
        ("staff", "入退院支援部門 専従職員", {"role": "専従", "min_count": 1}, 0, "部門配置表", False),
        ("staff", "病棟 専任職員", {"role": "専任", "min_count": 2}, 0, "病棟配置表", False),
        ("metric", "連携機関との面会回数（年換算）", {"metric_code": "LIAISON", "op": ">=", "threshold": 20, "warn_margin": 3, "months": 1}, 0,
         "面会記録の集計", False),
        ("record", "退院支援計画書の様式整備", {}, 12, "様式", False),
    ]),
    ("DEMENTIA-2", "認知症ケア加算2（サンプル）", "基本診療料（入院基本料等加算）", [
        ("qualification", "認知症ケア研修修了看護師の配置", {"qualification": "認知症ケア研修修了", "role": "配置", "min_count": 3}, 0,
         "研修修了証の写し・病棟配置表", False),
        ("training", "認知症ケアに関する院内研修", {"keyword": "認知症"}, 12, "研修記録", False),
        ("record", "認知症ケアマニュアルの整備", {}, 12, "マニュアル", True),
    ]),
    ("MEDREC", "診療録管理体制加算（サンプル）", "基本診療料（入院基本料等加算）", [
        ("qualification", "診療記録管理者の配置", {"qualification": "診療情報管理士", "role": "専任", "min_count": 1}, 0, "配置辞令", False),
        ("metric", "退院時要約 2週間以内作成率", {"metric_code": "SUMMARY_RATE", "op": ">=", "threshold": 90, "warn_margin": 3, "months": 1}, 0,
         "作成率の月次集計", False),
        ("committee", "診療録管理委員会の開催", {"keyword": "診療録"}, 3, "議事録", False),
        ("record", "診療記録管理規程の整備", {}, 12, "規程", True),
    ]),
    ("DATA-SUB", "データ提出加算（サンプル）", "基本診療料（入院基本料等加算）", [
        ("other", "データの期限内提出", {}, 3, "提出完了の記録", False),
        ("staff", "データ作成担当者", {"role": "配置", "min_count": 1}, 0, "担当者名簿", False),
    ]),
    ("MEAL-1", "入院時食事療養（Ⅰ）（サンプル）", "入院時食事療養", [
        ("qualification", "管理栄養士の配置", {"qualification": "管理栄養士", "role": "配置", "min_count": 1}, 0, "配置表", False),
        ("posting", "食事療養に関する院内掲示", {}, 12, "掲示物写真", True),
        ("record", "検食簿の記録", {}, 1, "検食簿", False),
    ]),
]


def load_sample_templates():
    """初期セットアップ時にサンプル版とテンプレートを入れる（実在の要件を保証しない）"""
    if Edition.select().where(Edition.is_sample == True).exists():
        return Edition.select().where(Edition.is_sample == True).first()
    ed = Edition.create(name="サンプル版（要修正）", valid_from=dt.date(2024, 6, 1), is_sample=True,
                        note=SAMPLE_NOTE)
    _make_templates(ed)
    return ed


def _make_templates(ed):
    out = {}
    for code, name, cat, reqs in SAMPLE_TEMPLATES:
        t = StandardTemplate.create(edition=ed, code=code, name=name, category=cat, is_sample=True,
                                    description=SAMPLE_NOTE, source_note="（告示・通知名を記載）")
        for i, (kind, title, params, cyc, hint, req_ev) in enumerate(reqs, 1):
            RequirementTemplate.create(template=t, sort=i * 10, kind=kind, title=title,
                                       params=json.dumps(params, ensure_ascii=False), cycle_months=cyc,
                                       evidence_hint=hint, evidence_required=req_ev)
        out[code] = t
    return out


# ---------------------------------------------------------------- デモ用ダミーデータ
def _pdf(text_lines):
    """ASCII のみの極小PDF（デモ添付用）"""
    content = "BT /F1 14 Tf 60 780 Td " + " ".join(f"({l}) Tj 0 -22 Td" for l in text_lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n"
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offs)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n"
    return out.encode("latin-1")


def _store(lines, name):
    sub = "demo"
    os.makedirs(os.path.join(config.UPLOAD_DIR, sub), exist_ok=True)
    stored = f"{sub}/{uuid.uuid4().hex}.pdf"
    with open(os.path.join(config.UPLOAD_DIR, stored), "wb") as fp:
        fp.write(_pdf(lines))
    return {"file_name": name, "stored_name": stored, "sha256": ""}


def reset_demo():
    """全データを消してデモデータを投入（デモモード・開発用）"""
    from core import hash_pw
    import judge
    from routes_filings import instantiate

    db.connect(reuse_if_open=True)
    db.drop_tables(ALL_MODELS, safe=True)
    shutil.rmtree(config.UPLOAD_DIR, ignore_errors=True)
    os.makedirs(config.UPLOAD_DIR, exist_ok=True)
    init_db()
    rnd = random.Random(42)
    today = dt.date.today()
    T = lambda days: today + dt.timedelta(days=days)

    set_setting("hospital_name", "デモ記念病院（架空）")
    set_setting("bed_count", "一般 150床")
    set_setting("login_banner", "これは公開デモです。データは定期的にリセットされます。実在の患者・職員情報は入力しないでください。")

    pw = hash_pw(DEMO_PASSWORD)
    users = {}
    for un, name, dept, role in [("admin", "管理 太郎", "総務課", "admin"),
                                 ("iji", "医事 花子", "医事課", "editor"),
                                 ("jimucho", "事務 長介", "総務課", "approver"),
                                 ("kango", "看護 部子", "看護部", "submitter"),
                                 ("anzen", "安全 守", "医療安全管理室", "submitter"),
                                 ("viewer", "閲覧 見子", "医事課", "viewer")]:
        users[un] = User.create(username=un, name=name, dept=dept, role=role, password_hash=pw)

    # 版：旧版 → 新版（どちらもサンプル）
    ed_old = Edition.create(name="前回改定版（サンプル）", valid_from=dt.date(today.year - 2, 6, 1),
                            valid_to=dt.date(today.year, 5, 31), is_sample=True, note=SAMPLE_NOTE)
    ed_new = Edition.create(name="今回改定版（サンプル）", valid_from=dt.date(today.year, 6, 1),
                            is_sample=True, note=SAMPLE_NOTE + " 前回版から複製し、一部要件を変更した例。")
    old = _make_templates(ed_old)
    from routes_master import clone_template
    new = {code: clone_template(t, ed_new) for code, t in old.items()}
    # 新版での変更例
    r = new["ACUTE-GEN"].requirements.where(RequirementTemplate.title.contains("必要度")).get()
    p = r.p
    p["threshold"] = 27
    r.params = json.dumps(p)
    r.description = "今回改定で基準値が変わった例（サンプル）"
    r.save()
    RequirementTemplate.create(template=new["SAFETY-2"], sort=60, kind="other",
                               title="医療安全対策地域連携の評価（相互評価）", cycle_months=12,
                               description="今回改定で追加された例（サンプル）", evidence_hint="評価報告書")

    # 実績値
    metrics = {}
    for code, name, unit in [("ALOS", "平均在院日数（一般病棟）", "日"), ("NURSING_NEED", "看護必要度 該当患者割合", "%"),
                             ("NIGHT_HOURS", "月平均夜勤時間数", "時間"), ("SUMMARY_RATE", "退院時要約 2週間以内作成率", "%"),
                             ("LIAISON", "連携機関との面会回数（年換算）", "回")]:
        metrics[code] = Metric.create(code=code, name=name, unit=unit)
    base = {"ALOS": 17.5, "NURSING_NEED": 29.0, "NIGHT_HOURS": 67.0, "SUMMARY_RATE": 95.0, "LIAISON": 28}
    first = dt.date(today.year, today.month, 1)
    for k in range(18, 0, -1):
        y, m = first.year, first.month - k
        while m <= 0:
            y, m = y - 1, m + 12
        ym = f"{y:04d}-{m:02d}"
        for code, mt in metrics.items():
            trend = (18 - k) / 18
            v = base[code]
            if code == "ALOS":
                v += trend * 2.6 + rnd.uniform(-0.5, 0.5)       # 基準(21)に近づいていく
            elif code == "NURSING_NEED":
                v -= trend * 2.5 + rnd.uniform(-0.8, 0.8)
            elif code == "NIGHT_HOURS":
                v += trend * 3.5 + rnd.uniform(-1, 1)
            elif code == "SUMMARY_RATE":
                v += rnd.uniform(-2, 2)
            else:
                v += rnd.uniform(-3, 3)
            MetricValue.create(metric=mt, ym=ym, value=round(v, 1))

    # 職員
    staff_rows = [
        ("S001", "青木 誠", "あおき まこと", "医療安全管理室", "看護師", ["看護師", "医療安全管理者研修修了"]),
        ("S002", "井上 由美", "いのうえ ゆみ", "感染対策室", "看護師", ["看護師", "感染管理認定看護師"]),
        ("S003", "上田 健一", "うえだ けんいち", "医局", "医師", ["医師"]),
        ("S004", "岡本 さくら", "おかもと さくら", "地域連携室", "看護師", ["看護師"]),
        ("S005", "加藤 翔", "かとう しょう", "地域連携室", "MSW", ["社会福祉士"]),
        ("S006", "木村 恵", "きむら めぐみ", "3階病棟", "看護師", ["看護師", "認知症ケア研修修了"]),
        ("S007", "工藤 彩", "くどう あや", "4階病棟", "看護師", ["看護師", "認知症ケア研修修了"]),
        ("S008", "小林 直子", "こばやし なおこ", "5階病棟", "看護師", ["看護師", "認知症ケア研修修了"]),
        ("S009", "斉藤 拓也", "さいとう たくや", "3階病棟", "看護師", ["看護師"]),
        ("S010", "佐々木 舞", "ささき まい", "4階病棟", "看護師", ["看護師"]),
        ("S011", "鈴木 陽子", "すずき ようこ", "診療情報管理室", "事務", ["診療情報管理士"]),
        ("S012", "高橋 亮", "たかはし りょう", "医事課", "事務", []),
        ("S013", "田中 美穂", "たなか みほ", "栄養科", "管理栄養士", ["管理栄養士"]),
        ("S014", "中村 浩二", "なかむら こうじ", "医療安全管理室", "薬剤師", ["薬剤師", "医療安全管理者研修修了"]),
        ("S015", "西田 愛", "にしだ あい", "5階病棟", "看護師", ["看護師", "認知症ケア研修修了"]),
    ]
    S = {}
    for code, name, kana, dept, job, quals in staff_rows:
        s = Staff.create(code=code, name=name, kana=kana, dept=dept, job_type=job)
        for qn in quals:
            Qualification.create(staff=s, name=qn, acquired=dt.date(2015 + rnd.randint(0, 8), rnd.randint(1, 12), 1))
        S[code] = s

    # 台帳：前回版で届出 → 今回版に切替（判定履歴が旧版に残る）
    filing_info = [
        ("ACUTE-GEN", "急性期一般入院料4", "（近厚）第1001号", dt.date(2018, 4, 1), "一般病棟（3〜5階）"),
        ("SAFETY-2", "医療安全対策加算2", "（安全２）第120号", dt.date(2019, 4, 1), ""),
        ("INFECT-3", "感染対策向上加算3", "（感染対策３）第88号", dt.date(2022, 4, 1), ""),
        ("DISCHARGE-1", "入退院支援加算1", "（入退支）第45号", dt.date(2020, 10, 1), ""),
        ("DEMENTIA-2", "認知症ケア加算2", "（認ケア）第67号", dt.date(2021, 4, 1), "3〜5階病棟"),
        ("MEDREC", "診療録管理体制加算2", "（診療録２）第210号", dt.date(2016, 4, 1), ""),
        ("DATA-SUB", "データ提出加算2", "（データ提）第33号", dt.date(2018, 10, 1), ""),
        ("MEAL-1", "入院時食事療養（Ⅰ）", "（食）第501号", dt.date(2010, 4, 1), ""),
    ]
    F = {}
    for code, name, rno, start, ward in filing_info:
        fl = Filing.create(template=old[code], name=name, category=old[code].category, filed_date=start - dt.timedelta(days=20),
                           receipt_no=rno, start_date=start, owner=users["iji"], ward=ward,
                           handover_note="毎月10日までに前月の実績値を入力。研修・委員会の実績は各担当がCSVで取込。")
        instantiate(fl, old[code])
        F[code] = fl
        FilingDocument.create(filing=fl, kind="受理通知", title=f"{name} 受理通知", doc_date=start - dt.timedelta(days=5),
                              uploaded_by=users["iji"], **_store([f"{code} receipt notice (DEMO)", rno.encode('ascii', 'ignore').decode()], f"受理通知_{name}.pdf"))

    F["ACUTE-GEN"].transitional_deadline = T(40)
    F["ACUTE-GEN"].transitional_note = "評価方法の変更に関する経過措置（サンプル）"
    F["ACUTE-GEN"].save()
    Deadline.create(filing=F["DATA-SUB"], title="次回データ提出（サンプル）", due=T(18))

    # 配置
    A = lambda sc, fc, role, start=None, end=None: Assignment.create(staff=S[sc], filing=F[fc], role=role,
                                                                     start=start or dt.date(2023, 4, 1), end=end)
    A("S001", "SAFETY-2", "専任")
    A("S014", "SAFETY-2", "配置")
    A("S002", "INFECT-3", "専任")
    A("S003", "INFECT-3", "配置")
    A("S004", "DISCHARGE-1", "専従")
    A("S005", "DISCHARGE-1", "専従")
    A("S009", "DISCHARGE-1", "専任")
    A("S010", "DISCHARGE-1", "専任")
    A("S006", "DEMENTIA-2", "配置")
    A("S007", "DEMENTIA-2", "配置", end=T(21))           # もうすぐ配置終了 → 要注意
    A("S008", "DEMENTIA-2", "配置")
    A("S011", "MEDREC", "専任")
    A("S012", "DATA-SUB", "配置")
    A("S013", "MEAL-1", "配置")

    # 研修・委員会（取込データの想定）
    fy = today.year if today.month >= 4 else today.year - 1
    for y in (fy - 1, fy):
        TrainingSession.create(title="医療安全研修（全職員）", held_on=dt.date(y, 6, 12), target_count=180,
                               attended_count=171, source="CSV")
        TrainingSession.create(title="院内感染対策研修", held_on=dt.date(y, 7, 3), target_count=180, attended_count=165, source="CSV")
    TrainingSession.create(title="院内感染対策研修（後期）", held_on=dt.date(fy - 1, 12, 4), target_count=180,
                           attended_count=160, source="CSV")
    TrainingSession.create(title="医療安全研修（後期・全職員）", held_on=dt.date(fy - 1, 11, 20), target_count=180,
                           attended_count=150, source="CSV")
    TrainingSession.create(title="認知症ケア研修", held_on=T(-300), target_count=40, attended_count=36, source="CSV")
    for k in range(0, 15):
        d = dt.date(today.year, today.month, 1) - dt.timedelta(days=30 * k)
        if d.replace(day=15) <= today:
            CommitteeMeeting.create(committee="医療安全管理委員会", held_on=d.replace(day=15), attendees=12, source="CSV")
        if k > 1:   # 直近2か月の感染対策委員会が未取込 → 期限超過の例
            CommitteeMeeting.create(committee="院内感染対策委員会", held_on=d.replace(day=20), attendees=10, source="CSV")
        if k % 3 == 1:
            CommitteeMeeting.create(committee="診療録管理委員会", held_on=d.replace(day=8), attendees=7, source="CSV",
                                    has_minutes=(k != 1))

    # 一部の判定履歴（旧版で担当者確認）
    for fr in FilingRequirement.select():
        if fr.req.kind in ("posting", "record", "other"):
            days = rnd.choice([40, 120, 200, 300])
            if fr.req.cycle_months:
                days = min(days, fr.req.cycle_months * 30 - 12)
            Judgment.create(freq=fr, result="ok", method="manual", user=users["iji"],
                            comment="現物確認", edition_name=ed_old.name, reason="担当者確認",
                            ts=dt.datetime.combine(T(-days), dt.time(10, 0)))
    for fl in F.values():
        judge.refresh_filing(fl)

    # 今回版へ切替（食事療養だけは未切替のまま＝「新しい版があります」の表示例）
    for code, fl in F.items():
        if code == "MEAL-1":
            continue
        fl.template = new[code]
        fl.save()
        instantiate(fl, new[code])

    # 新版で担当者確認を記録
    for fr in FilingRequirement.select().where(FilingRequirement.active == True):
        if fr.req.kind in ("posting", "record", "other") and fr.filing.template.edition_id == ed_new.id:
            if "相互評価" in fr.req.title:
                continue   # 未確認 → 要注意の例
            days = rnd.choice([20, 45, 70, 100, 130])
            if fr.req.cycle_months:
                days = min(days, fr.req.cycle_months * 30 - 12)
            Judgment.create(freq=fr, result="ok", method="manual", user=users["iji"],
                            comment="改定後の要件で再確認", edition_name=ed_new.name, reason="担当者確認",
                            ts=dt.datetime.combine(T(-days), dt.time(15, 0)),
                            approved_by=users["jimucho"], approved_at=dt.datetime.combine(T(-days + 2), dt.time(9, 0)))
        if fr.req.evidence_required and fr.req.kind in ("posting", "record") and fr.filing.name != "認知症ケア加算2":
            Evidence.create(filing=fr.filing, freq=fr, title=f"{fr.req.title}（{today.year}年度）", kind="掲示物写真" if fr.req.kind == "posting" else "マニュアル",
                            doc_date=T(-60), uploaded_by=users["anzen"],
                            **_store(["Evidence document (DEMO)", fr.req.kind], f"{fr.req.title}.pdf"))
    for fl in F.values():
        judge.refresh_filing(fl)

    # 休職イベント → 変更届確認アラート
    s = S["S004"]
    s.status, s.status_from = "休職", T(-5)
    s.save()
    judge.raise_staff_alerts(s, "休職", T(-5))

    # タスク
    def freq_of(code, kw):
        return (FilingRequirement.select().join(RequirementTemplate)
                .where(FilingRequirement.filing == F[code], FilingRequirement.active == True,
                       RequirementTemplate.title.contains(kw)).first())
    fr = freq_of("SAFETY-2", "研修")
    Task.create(title="【確認依頼】後期 医療安全研修の日程と受講者名簿", filing=F["SAFETY-2"], freq=fr, assignee=users["anzen"],
                requester=users["iji"], due=T(10), body="今年度2回目の研修日程が決まったら登録をお願いします。")
    fr = freq_of("DEMENTIA-2", "マニュアル")
    Task.create(title="【確認依頼】認知症ケアマニュアル最新版のPDF提出", filing=F["DEMENTIA-2"], freq=fr, assignee=users["kango"],
                requester=users["iji"], due=T(5), status="対応中", body="改訂済みの版をアップロードしてください。",
                response=f"[{T(-2):%Y/%m/%d} 看護 部子] 看護部会で最終確認中です")
    fr = freq_of("INFECT-3", "委員会")
    Task.create(title="【確認依頼】先月の院内感染対策委員会の開催状況", filing=F["INFECT-3"], freq=fr, assignee=users["kango"],
                requester=users["iji"], due=T(-3), body="開催記録が取り込まれていません。")

    # 定例報告
    c = ReportCycle.create(year=today.year, due=dt.date(today.year, 7, 31),
                           submitted_on=dt.date(today.year, 7, 25) if today.month > 7 else None)
    for i, m in enumerate(ChecklistItemMaster.select().order_by(ChecklistItemMaster.sort)):
        done = today.month > 7 or i < 4
        ReportItem.create(cycle=c, title=m.title, sort=i, due=c.due, done=done, assignee=users["iji"],
                          done_at=dt.datetime.combine(dt.date(today.year, 7, 1 + i), dt.time(10)) if done else None)

    # 適時調査
    ins = Inspection.create(title=f"{today.year - 1}年度 適時調査", held_on=dt.date(today.year - 1, 11, 14), kind="適時調査",
                            note="（デモ）調査官2名。書面確認と病棟ラウンド")
    Finding.create(inspection=ins, filing=F["ACUTE-GEN"], content="様式9の夜勤時間数の計算に、夜勤専従者の扱いの誤りがあった",
                   severity="文書指摘", response="計算方法を見直し、勤務表システムの設定を修正。過去分を再計算", status="改善済")
    Finding.create(inspection=ins, filing=F["SAFETY-2"], content="医療安全研修の受講者名簿に日付・署名欄の記載漏れ",
                   severity="口頭指摘", response="名簿様式を改訂中", status="対応中", due=T(30))

    AuditLog.create(username="system", action="demo_reset", target="system")
    return True


if __name__ == "__main__":
    init_db()
    reset_demo()
    print(f"デモデータを投入しました（ユーザー admin / iji / jimucho / kango / anzen / viewer、パスワード {DEMO_PASSWORD}）")
