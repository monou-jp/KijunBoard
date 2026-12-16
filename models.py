# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""データモデル（peewee + SQLite）"""
import datetime as dt
import json

from peewee import (SqliteDatabase, Model, CharField, TextField, IntegerField,
                    FloatField, BooleanField, DateField, DateTimeField,
                    ForeignKeyField)

import config

db = SqliteDatabase(config.DB_PATH, pragmas={
    "journal_mode": "wal",
    "foreign_keys": 1,
    "busy_timeout": 5000,
})


def now():
    return dt.datetime.now().replace(microsecond=0)


class Base(Model):
    class Meta:
        database = db


# ---------------------------------------------------------------- 権限
ROLES = [
    ("viewer", "閲覧"),
    ("submitter", "資料提出"),      # 委員会・研修担当など。依頼された要件の根拠資料を提出
    ("editor", "施設基準担当"),     # 台帳・要件・職員・実績の入力
    ("approver", "承認・管理職"),   # 判定の承認、変更届要否の決定
    ("admin", "システム管理者"),
]
ROLE_LABEL = dict(ROLES)
ROLE_LEVEL = {r: i for i, (r, _) in enumerate(ROLES)}


class User(Base):
    username = CharField(unique=True)
    name = CharField()
    dept = CharField(default="")
    role = CharField(default="viewer")
    password_hash = CharField()
    active = BooleanField(default=True)
    must_change_pw = BooleanField(default=False)
    failed_count = IntegerField(default=0)
    locked_until = DateTimeField(null=True)
    last_login = DateTimeField(null=True)
    created_at = DateTimeField(default=now)

    def can(self, role):
        return ROLE_LEVEL.get(self.role, 0) >= ROLE_LEVEL[role]

    @property
    def role_label(self):
        return ROLE_LABEL.get(self.role, self.role)


class Session(Base):
    token = CharField(unique=True)
    user = ForeignKeyField(User, backref="sessions", on_delete="CASCADE")
    csrf = CharField()
    expires_at = DateTimeField()
    created_at = DateTimeField(default=now)


class AuditLog(Base):
    ts = DateTimeField(default=now, index=True)
    user = ForeignKeyField(User, null=True, on_delete="SET NULL")
    username = CharField(default="")
    action = CharField()        # view / create / update / delete / login / export ...
    target = CharField(default="")
    target_id = CharField(default="")
    detail = TextField(default="")
    ip = CharField(default="")


class Setting(Base):
    key = CharField(unique=True)
    value = TextField(default="")


DEFAULT_SETTINGS = {
    "hospital_name": "（未設定）病院",
    "fiscal_start_month": "4",        # 年度開始月
    "warn_days": "30",                # 期限の何日前から要注意にするか
    "qual_warn_days": "60",           # 資格期限の何日前から要注意
    "report_month": "7",              # 定例報告の月（サンプル。地方厚生局の案内で確認）
    "report_day": "31",
    "login_banner": "",
    "bed_count": "",
}


def get_setting(key):
    s = Setting.get_or_none(Setting.key == key)
    if s is None:
        return DEFAULT_SETTINGS.get(key, "")
    return s.value


def set_setting(key, value):
    s, _ = Setting.get_or_create(key=key, defaults={"value": str(value)})
    s.value = str(value)
    s.save()


def setting_int(key, default=0):
    try:
        return int(get_setting(key))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- マスタ
class Master(Base):
    """病院側で追加・変更できる汎用マスタ。kind: category / qualification / job_type / dept / evidence_kind / doc_kind"""
    kind = CharField(index=True)
    label = CharField()
    sort = IntegerField(default=0)
    active = BooleanField(default=True)
    note = TextField(default="")


def master_labels(kind):
    return [m.label for m in Master.select().where(Master.kind == kind, Master.active == True)
            .order_by(Master.sort, Master.id)]


# ---------------------------------------------------------------- 改定版・テンプレート
class Edition(Base):
    """診療報酬改定などの版（適用期間）"""
    name = CharField()
    valid_from = DateField()
    valid_to = DateField(null=True)
    note = TextField(default="")
    is_sample = BooleanField(default=False)
    created_at = DateTimeField(default=now)

    @property
    def is_current(self):
        today = dt.date.today()
        return self.valid_from <= today and (self.valid_to is None or today <= self.valid_to)


class StandardTemplate(Base):
    """施設基準のテンプレート（版ごと）"""
    edition = ForeignKeyField(Edition, backref="templates", on_delete="RESTRICT")
    code = CharField(index=True)      # 版をまたいで同じ施設基準を識別するコード（病院独自でよい）
    name = CharField()
    category = CharField(default="")
    description = TextField(default="")
    source_note = TextField(default="")   # 根拠となる告示・通知の名称（自由記載）
    is_sample = BooleanField(default=False)
    prev = ForeignKeyField("self", null=True, backref="next_versions", on_delete="SET NULL")
    created_at = DateTimeField(default=now)


REQ_KINDS = [
    ("staff", "人員配置（専従・専任）", True),
    ("qualification", "必要資格", True),
    ("training", "必須研修", True),
    ("committee", "委員会開催", True),
    ("metric", "実績値", True),
    ("posting", "掲示物", False),
    ("record", "記録・マニュアル整備", False),
    ("other", "その他（担当者確認）", False),
]
REQ_KIND_LABEL = {k: l for k, l, _ in REQ_KINDS}
REQ_KIND_AUTO = {k: a for k, _, a in REQ_KINDS}


class RequirementTemplate(Base):
    template = ForeignKeyField(StandardTemplate, backref="requirements", on_delete="CASCADE")
    sort = IntegerField(default=0)
    kind = CharField()
    title = CharField()
    description = TextField(default="")
    params = TextField(default="{}")     # 判定パラメータ(JSON)
    cycle_months = IntegerField(default=0)   # 確認・実施の周期（0=周期なし）
    evidence_hint = TextField(default="")    # 根拠資料として何を用意するか
    evidence_required = BooleanField(default=False)

    @property
    def p(self):
        try:
            return json.loads(self.params or "{}")
        except ValueError:
            return {}

    @property
    def kind_label(self):
        return REQ_KIND_LABEL.get(self.kind, self.kind)


# ---------------------------------------------------------------- 台帳
FILING_STATUS = ["算定中", "届出準備中", "辞退・取下げ"]


class Filing(Base):
    template = ForeignKeyField(StandardTemplate, backref="filings", on_delete="RESTRICT")
    name = CharField()
    category = CharField(default="")
    filed_date = DateField(null=True)
    receipt_no = CharField(default="")
    start_date = DateField(null=True)
    end_date = DateField(null=True)
    status = CharField(default="算定中")
    owner = ForeignKeyField(User, null=True, backref="owned_filings", on_delete="SET NULL")
    ward = CharField(default="")            # 病棟・部署など対象範囲
    transitional_deadline = DateField(null=True)   # 経過措置の期限
    transitional_note = TextField(default="")
    note = TextField(default="")
    handover_note = TextField(default="")   # 引継ぎメモ（何を・いつ・どこを見るか）
    created_at = DateTimeField(default=now)
    updated_at = DateTimeField(default=now)


class FilingRequirement(Base):
    """届出ごとの要件インスタンス。改定で版を切り替えると旧インスタンスは active=False で残る"""
    filing = ForeignKeyField(Filing, backref="reqs", on_delete="CASCADE")
    req = ForeignKeyField(RequirementTemplate, backref="instances", on_delete="RESTRICT")
    active = BooleanField(default=True)
    assignee = ForeignKeyField(User, null=True, backref="assigned_reqs", on_delete="SET NULL")
    params_override = TextField(default="")    # 病院・病棟ごとの値の上書き(JSON)
    note = TextField(default="")
    # 判定キャッシュ
    status = CharField(default="unknown")   # ok / warn / ng / unknown
    status_reason = TextField(default="")
    next_due = DateField(null=True)
    checked_at = DateTimeField(null=True)
    archived_at = DateTimeField(null=True)

    @property
    def params(self):
        p = dict(self.req.p)
        if self.params_override:
            try:
                p.update(json.loads(self.params_override))
            except ValueError:
                pass
        return p


class Judgment(Base):
    """判定履歴（自動・手動）。版名をスナップショットで保持"""
    freq = ForeignKeyField(FilingRequirement, backref="judgments", on_delete="CASCADE")
    ts = DateTimeField(default=now)
    result = CharField()          # ok / warn / ng
    method = CharField()          # auto / manual
    reason = TextField(default="")
    comment = TextField(default="")
    user = ForeignKeyField(User, null=True, on_delete="SET NULL")
    edition_name = CharField(default="")
    approved_by = ForeignKeyField(User, null=True, on_delete="SET NULL", backref="approved_judgments")
    approved_at = DateTimeField(null=True)


class Evidence(Base):
    """根拠資料（要件にひもづけ）"""
    filing = ForeignKeyField(Filing, backref="evidences", on_delete="CASCADE")
    freq = ForeignKeyField(FilingRequirement, null=True, backref="evidences", on_delete="SET NULL")
    title = CharField()
    kind = CharField(default="")
    doc_date = DateField(null=True)
    valid_until = DateField(null=True)
    file_name = CharField(default="")     # 元ファイル名
    stored_name = CharField(default="")   # uploads 内の保存名
    sha256 = CharField(default="")
    note = TextField(default="")
    uploaded_by = ForeignKeyField(User, null=True, on_delete="SET NULL")
    created_at = DateTimeField(default=now)


class FilingDocument(Base):
    """届出書類・受理通知・変更届の控え"""
    filing = ForeignKeyField(Filing, backref="documents", on_delete="CASCADE")
    kind = CharField(default="届出書")
    title = CharField()
    doc_date = DateField(null=True)
    file_name = CharField(default="")
    stored_name = CharField(default="")
    sha256 = CharField(default="")
    note = TextField(default="")
    uploaded_by = ForeignKeyField(User, null=True, on_delete="SET NULL")
    created_at = DateTimeField(default=now)


class Deadline(Base):
    """経過措置・期限付き要件・その他の期限"""
    filing = ForeignKeyField(Filing, null=True, backref="deadlines", on_delete="CASCADE")
    title = CharField()
    due = DateField()
    done = BooleanField(default=False)
    note = TextField(default="")


# ---------------------------------------------------------------- 職員
STAFF_STATUS = ["在職", "休職", "退職"]
ASSIGN_ROLES = ["専従", "専任", "配置", "兼務"]


class Staff(Base):
    code = CharField(unique=True)
    name = CharField()
    kana = CharField(default="")
    dept = CharField(default="")
    job_type = CharField(default="")
    fulltime = BooleanField(default=True)
    status = CharField(default="在職")
    status_from = DateField(null=True)
    note = TextField(default="")
    updated_at = DateTimeField(default=now)


class Qualification(Base):
    staff = ForeignKeyField(Staff, backref="quals", on_delete="CASCADE")
    name = CharField()
    acquired = DateField(null=True)
    expires = DateField(null=True)
    note = TextField(default="")


class Assignment(Base):
    staff = ForeignKeyField(Staff, backref="assignments", on_delete="CASCADE")
    filing = ForeignKeyField(Filing, backref="assignments", on_delete="CASCADE")
    role = CharField(default="専従")
    start = DateField(null=True)
    end = DateField(null=True)
    note = TextField(default="")

    def active_on(self, d):
        return (self.start is None or self.start <= d) and (self.end is None or d <= self.end)


class StaffAlert(Base):
    """専従・専任者の異動等で発生する変更届要否確認アラート"""
    staff = ForeignKeyField(Staff, backref="alerts", on_delete="CASCADE")
    event = CharField()          # 退職 / 休職 / 異動 / 配置終了
    event_date = DateField(null=True)
    filing = ForeignKeyField(Filing, backref="staff_alerts", on_delete="CASCADE")
    detail = TextField(default="")
    state = CharField(default="未確認")   # 未確認 / 変更届要 / 変更届不要 / 届出済
    decided_by = ForeignKeyField(User, null=True, on_delete="SET NULL")
    decided_at = DateTimeField(null=True)
    decision_note = TextField(default="")
    created_at = DateTimeField(default=now)


# ---------------------------------------------------------------- 研修・委員会（取込データ）
class TrainingSession(Base):
    title = CharField()
    held_on = DateField()
    target_count = IntegerField(default=0)
    attended_count = IntegerField(default=0)
    dept = CharField(default="")
    source = CharField(default="手入力")    # 手入力 / CSV(研修管理) 等
    note = TextField(default="")


class CommitteeMeeting(Base):
    committee = CharField()
    held_on = DateField()
    attendees = IntegerField(default=0)
    has_minutes = BooleanField(default=True)
    source = CharField(default="手入力")
    note = TextField(default="")


# ---------------------------------------------------------------- 実績値
class Metric(Base):
    code = CharField(unique=True)
    name = CharField()
    unit = CharField(default="")
    note = TextField(default="")


class MetricValue(Base):
    metric = ForeignKeyField(Metric, backref="values", on_delete="CASCADE")
    ym = CharField(index=True)      # YYYY-MM
    value = FloatField()
    note = TextField(default="")
    updated_by = ForeignKeyField(User, null=True, on_delete="SET NULL")
    updated_at = DateTimeField(default=now)

    class Meta:
        indexes = ((("metric", "ym"), True),)


# ---------------------------------------------------------------- タスク・確認依頼
TASK_STATUS = ["依頼中", "対応中", "提出済", "完了", "差戻し"]


class Task(Base):
    title = CharField()
    filing = ForeignKeyField(Filing, null=True, backref="tasks", on_delete="CASCADE")
    freq = ForeignKeyField(FilingRequirement, null=True, backref="tasks", on_delete="SET NULL")
    assignee = ForeignKeyField(User, null=True, backref="tasks", on_delete="SET NULL")
    requester = ForeignKeyField(User, null=True, backref="requested_tasks", on_delete="SET NULL")
    due = DateField(null=True)
    status = CharField(default="依頼中")
    body = TextField(default="")
    response = TextField(default="")
    created_at = DateTimeField(default=now)
    updated_at = DateTimeField(default=now)


# ---------------------------------------------------------------- 定例報告・適時調査
class ChecklistItemMaster(Base):
    """定例報告チェックリストのひな形（病院側で編集）"""
    title = CharField()
    sort = IntegerField(default=0)
    note = TextField(default="")
    is_sample = BooleanField(default=True)


class ReportCycle(Base):
    year = IntegerField(unique=True)
    due = DateField(null=True)
    submitted_on = DateField(null=True)
    note = TextField(default="")


class ReportItem(Base):
    cycle = ForeignKeyField(ReportCycle, backref="items", on_delete="CASCADE")
    title = CharField()
    sort = IntegerField(default=0)
    assignee = ForeignKeyField(User, null=True, on_delete="SET NULL")
    due = DateField(null=True)
    done = BooleanField(default=False)
    done_at = DateTimeField(null=True)
    note = TextField(default="")


class Inspection(Base):
    """適時調査・個別指導などの実施記録"""
    title = CharField()
    held_on = DateField(null=True)
    kind = CharField(default="適時調査")
    note = TextField(default="")


FINDING_STATUS = ["未対応", "対応中", "改善済", "報告済"]


class Finding(Base):
    inspection = ForeignKeyField(Inspection, backref="findings", on_delete="CASCADE")
    filing = ForeignKeyField(Filing, null=True, backref="findings", on_delete="SET NULL")
    content = TextField()
    severity = CharField(default="指摘")    # 口頭指摘 / 文書指摘 / 返還対象 など
    response = TextField(default="")
    due = DateField(null=True)
    status = CharField(default="未対応")
    updated_at = DateTimeField(default=now)


ALL_MODELS = [User, Session, AuditLog, Setting, Master, Edition, StandardTemplate,
              RequirementTemplate, Filing, FilingRequirement, Judgment, Evidence,
              FilingDocument, Deadline, Staff, Qualification, Assignment, StaffAlert,
              TrainingSession, CommitteeMeeting, Metric, MetricValue, Task,
              ChecklistItemMaster, ReportCycle, ReportItem, Inspection, Finding]


DEFAULT_MASTERS = {
    "category": ["基本診療料（入院基本料）", "基本診療料（入院基本料等加算）", "基本診療料（特定入院料）",
                 "特掲診療料", "入院時食事療養", "その他"],
    "qualification": ["看護師", "准看護師", "医師", "薬剤師", "管理栄養士", "社会福祉士", "精神保健福祉士",
                      "理学療法士", "作業療法士", "言語聴覚士", "臨床検査技師", "診療放射線技師",
                      "医療安全管理者研修修了", "感染管理認定看護師", "認知症ケア研修修了", "診療情報管理士"],
    "job_type": ["医師", "看護師", "准看護師", "看護補助者", "薬剤師", "管理栄養士", "MSW",
                 "リハビリ職", "検査技師", "放射線技師", "事務"],
    "dept": ["医事課", "看護部", "薬剤部", "栄養科", "リハビリテーション科", "地域連携室", "医療安全管理室",
             "感染対策室", "診療情報管理室", "総務課"],
    "evidence_kind": ["研修記録", "議事録", "掲示物写真", "名簿", "マニュアル", "勤務表", "実績集計", "その他"],
    "doc_kind": ["届出書", "受理通知", "変更届", "辞退届", "その他"],
}

DEFAULT_CHECKLIST = [
    "定例報告の様式・提出方法を地方厚生局の案内で確認（様式はサンプル。毎年確認）",
    "届出中施設基準の一覧と受理番号を台帳と照合",
    "人員配置（専従・専任）の現況を確認",
    "必要資格・研修修了の現況を確認",
    "実績値（平均在院日数等）を最新月まで入力",
    "変更届が必要な事項がないか確認",
    "報告書類の作成",
    "事務長・管理職の確認・決裁",
    "提出・控えの保管",
]


def init_db():
    db.connect(reuse_if_open=True)
    db.create_tables(ALL_MODELS, safe=True)
    if Master.select().count() == 0:
        for kind, labels in DEFAULT_MASTERS.items():
            for i, l in enumerate(labels):
                Master.create(kind=kind, label=l, sort=i)
    if ChecklistItemMaster.select().count() == 0:
        for i, t in enumerate(DEFAULT_CHECKLIST):
            ChecklistItemMaster.create(title=t, sort=i)
