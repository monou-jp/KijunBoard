# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""KijunBoard の結合テスト（標準ライブラリの unittest のみ。追加の依存なし）

    python -m unittest discover -s tests -v

一時ディレクトリにDBを作って WSGI アプリを直接呼び出します。既存の data/ には触れません。
"""
import io
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile
from http.cookies import SimpleCookie
from urllib.parse import urlsplit, urlencode

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="kijunboard_test_")
os.environ["KB_DATA_DIR"] = TMP
os.environ["KB_DEMO"] = "0"
os.environ["KB_MAX_UPLOAD_MB"] = "1"
sys.path.insert(0, ROOT)

import app as kbapp  # noqa: E402
import backup  # noqa: E402
import config  # noqa: E402
import csvio  # noqa: E402
import demo  # noqa: E402
from models import Session, User, Evidence, AuditLog, db  # noqa: E402

PW = demo.DEMO_PASSWORD


def tearDownModule():
    db.close()
    shutil.rmtree(TMP, ignore_errors=True)


class Client:
    """最小限の WSGI テストクライアント（Cookie を保持）"""

    def __init__(self):
        self.cookies = {}

    def req(self, method, path, data=None, files=None, headers=None, raw=None):
        u = urlsplit(path)
        body, ctype = b"", ""
        if files is not None:
            boundary = "----kbtestboundary"
            parts = []
            for k, v in (data or {}).items():
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
            for k, (fn, content) in files.items():
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"\r\n'
                             f"Content-Type: application/octet-stream\r\n\r\n".encode() + content + b"\r\n")
            parts.append(f"--{boundary}--\r\n".encode())
            body, ctype = b"".join(parts), f"multipart/form-data; boundary={boundary}"
        elif raw is not None:
            body, ctype = raw, "text/csv"
        elif data is not None:
            body, ctype = urlencode(data).encode(), "application/x-www-form-urlencoded"
        env = {
            "REQUEST_METHOD": method, "PATH_INFO": u.path, "QUERY_STRING": u.query,
            "SERVER_NAME": "localhost", "SERVER_PORT": "8080", "SERVER_PROTOCOL": "HTTP/1.1",
            "wsgi.url_scheme": "http", "wsgi.input": io.BytesIO(body), "wsgi.errors": sys.stderr,
            "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": ctype, "REMOTE_ADDR": "127.0.0.1",
            "SCRIPT_NAME": "", "HTTP_COOKIE": "; ".join(f"{k}={v}" for k, v in self.cookies.items()),
        }
        for k, v in (headers or {}).items():
            env["HTTP_" + k.upper().replace("-", "_")] = v
        st = {}

        def start_response(status, hdrs, exc_info=None):
            st["status"], st["headers"] = status, hdrs

        it = kbapp.application(env, start_response)
        try:
            out = b"".join(it)
        finally:
            if hasattr(it, "close"):
                it.close()
        headers = {}
        for k, v in st["headers"]:
            headers.setdefault(k.lower(), []).append(v)
            if k.lower() == "set-cookie":
                c = SimpleCookie()
                c.load(v)
                for name, m in c.items():
                    if m.value == "" or (m["expires"] and "1970" in m["expires"]):
                        self.cookies.pop(name, None)
                    else:
                        self.cookies[name] = m.value
        return Resp(int(st["status"][:3]), headers, out)

    def get(self, path, **kw):
        return self.req("GET", path, **kw)

    def post(self, path, data=None, **kw):
        return self.req("POST", path, data=data, **kw)

    def csrf(self):
        m = re.search(rb'name="_csrf" value="([^"]+)"', self.get("/account/password").body)
        return m.group(1).decode() if m else ""

    def login(self, username, password=PW):
        return self.post("/login", {"username": username, "password": password, "next": "/"})


class Resp:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body

    def header(self, name):
        return (self.headers.get(name.lower()) or [""])[0]

    @property
    def text(self):
        return self.body.decode("utf-8", "replace")


def logged_in(username):
    c = Client()
    r = c.login(username)
    assert r.status in (302, 303), (username, r.status)
    return c


# ---------------------------------------------------------------- 初回セットアップ（空のDB）
class Test01Setup(unittest.TestCase):
    def test_setup_flow(self):
        c = Client()
        r = c.get("/login")
        self.assertIn(r.status, (302, 303))
        self.assertTrue(r.header("Location").endswith("/setup"))
        # パスワードポリシー違反
        r = c.post("/setup", {"hospital_name": "テスト病院", "username": "boss", "name": "管理者",
                              "password": "short", "password2": "short"})
        self.assertEqual(r.status, 200)
        self.assertIn("10文字以上", r.text)
        r = c.post("/setup", {"hospital_name": "テスト病院", "fiscal_start_month": "4", "username": "boss",
                              "name": "管理者", "password": "Passw0rd-long", "password2": "Passw0rd-long",
                              "load_samples": "1"})
        self.assertIn(r.status, (302, 303))
        self.assertEqual(User.select().count(), 1)
        # 2回目のセットアップはできない
        r = Client().post("/setup", {"username": "evil", "name": "x", "password": "Passw0rd-long",
                                     "password2": "Passw0rd-long"})
        self.assertIn(r.status, (302, 303))
        self.assertEqual(User.select().count(), 1)


# ---------------------------------------------------------------- デモデータでの各種テスト
class Test02App(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        demo.reset_demo()

    # --- 認証
    def test_login_and_hashed_session(self):
        c = logged_in("admin")
        tok = c.cookies["kb_session"]
        self.assertFalse(Session.select().where(Session.token == tok).exists(),
                         "セッショントークンが平文でDBに保存されている")
        self.assertEqual(c.get("/").status, 200)

    def test_login_failure_and_lockout(self):
        c = Client()
        for _ in range(5):
            r = c.login("viewer", "wrong-password-x")
            self.assertEqual(r.status, 200)
        # ロック中は正しいパスワードでも入れない
        r = c.login("viewer")
        self.assertEqual(r.status, 200)
        self.assertNotIn("kb_session", c.cookies)
        u = User.get(User.username == "viewer")
        u.locked_until, u.failed_count = None, 0
        u.save()
        self.assertIn(Client().login("viewer").status, (302, 303))

    def test_unknown_user_same_message(self):
        a = Client().login("no-such-user", "whatever-123").text
        b = Client().login("iji", "whatever-123").text
        msg = "ユーザー名またはパスワードが違うか"
        self.assertIn(msg, a)
        self.assertIn(msg, b)

    def test_open_redirect_blocked(self):
        for nxt in ("//evil.example/", "/\\evil.example/", "https://evil.example/", "/\r\nX: y"):
            c = Client()
            r = c.post("/login", {"username": "iji", "password": PW, "next": nxt})
            self.assertIn(r.status, (302, 303))
            loc = r.header("Location")
            self.assertNotIn("evil", loc, nxt)
            self.assertTrue(urlsplit(loc).path == "/", loc)

    def test_login_redirect_keeps_query(self):
        r = Client().get("/filings?st=ng")
        self.assertIn(r.status, (302, 303))
        self.assertIn("next=/filings%3Fst%3Dng", r.header("Location"))

    def test_csrf_required(self):
        c = logged_in("iji")
        r = c.post("/metrics/new", {"code": "X1", "name": "x"})
        self.assertEqual(r.status, 400)
        r = c.post("/metrics/new", {"code": "X1", "name": "x", "_csrf": "bad"})
        self.assertEqual(r.status, 400)
        r = c.post("/metrics/new", {"code": "X1", "name": "x", "_csrf": c.csrf()})
        self.assertIn(r.status, (302, 303))

    def test_role_enforced(self):
        c = logged_in("viewer")
        tok = c.csrf()
        self.assertEqual(c.post("/metrics/new", {"code": "V1", "name": "x", "_csrf": tok}).status, 403)
        self.assertEqual(c.get("/admin/users").status, 403)
        self.assertEqual(c.get("/csv/export/audit").status, 403)

    def test_password_change_revokes_other_sessions(self):
        c1, c2 = logged_in("kango"), logged_in("kango")
        r = c1.post("/account/password", {"current": PW, "new": "NewPassw0rd!", "new2": "NewPassw0rd!",
                                          "_csrf": c1.csrf()})
        self.assertIn(r.status, (302, 303))
        self.assertEqual(c1.get("/").status, 200)
        self.assertIn(c2.get("/").status, (302, 303))  # 別端末はログアウトされる
        from core import hash_pw
        u = User.get(User.username == "kango")
        u.password_hash = hash_pw(PW)
        u.save()

    # --- 画面の巡回（全ロールで 5xx が出ないこと）
    def test_crawl_all_pages(self):
        for username in ("admin", "iji", "jimucho", "anzen", "viewer"):
            c = logged_in(username)
            seen, queue, errors = set(), ["/"], []
            while queue and len(seen) < 400:
                p = queue.pop(0)
                if p in seen or "/logout" in p:
                    continue
                seen.add(p)
                r = c.get(p)
                if r.status >= 500:
                    errors.append((p, r.status))
                    continue
                if r.status != 200 or "text/html" not in r.header("Content-Type"):
                    continue
                for m in re.finditer(r'href="(/[^"#]*)', r.text):
                    link = m.group(1).replace("&amp;", "&")
                    if not link.startswith("/static") and link not in seen:
                        queue.append(link)
            self.assertEqual(errors, [], username)
            self.assertGreater(len(seen), 50)

    # --- セキュリティヘッダ
    def test_security_headers(self):
        r = logged_in("viewer").get("/")
        csp = r.header("Content-Security-Policy")
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline' 'unsafe-eval", csp)
        self.assertEqual(r.header("X-Content-Type-Options"), "nosniff")
        self.assertEqual(r.header("Cache-Control"), "no-store")
        # インラインのイベントハンドラ・javascript: URL が残っていないこと
        tpl_dir = os.path.join(ROOT, "templates")
        for root, _, files in os.walk(tpl_dir):
            for fn in files:
                with open(os.path.join(root, fn), encoding="utf-8") as fp:
                    s = fp.read()
                self.assertIsNone(re.search(r"\son[a-z]+=\"", s), fn)
                self.assertNotIn("javascript:", s, fn)

    def test_static_vendor_present(self):
        c = Client()
        for p in ("/static/vendor/bootstrap/bootstrap.min.css", "/static/vendor/bootstrap/bootstrap.bundle.min.js",
                  "/static/vendor/bootstrap-icons/bootstrap-icons.min.css",
                  "/static/vendor/bootstrap-icons/fonts/bootstrap-icons.woff2", "/static/app.js"):
            self.assertEqual(c.get(p).status, 200, p)
        self.assertIn(c.get("/static/../config.py").status, (403, 404))

    def test_healthz(self):
        r = Client().get("/healthz")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.text, "ok")

    # --- 添付ファイル
    def test_upload_rules(self):
        c = logged_in("iji")
        from models import FilingRequirement
        fr = FilingRequirement.select().where(FilingRequirement.active == True).first()
        tok = c.csrf()
        r = c.post(f"/freqs/{fr.id}/evidence", {"_csrf": tok, "title": "x"},
                   files={"file": ("evil.html", b"<script>alert(1)</script>")})
        self.assertEqual(r.status, 400)
        big = b"0" * (3 * 1024 * 1024)
        r = c.post(f"/freqs/{fr.id}/evidence", {"_csrf": tok, "title": "big"}, files={"file": ("big.pdf", big)})
        self.assertEqual(r.status, 413)
        r = c.post(f"/freqs/{fr.id}/evidence", {"_csrf": tok, "title": "ok", "back": "//evil.example"},
                   files={"file": ("../../note.txt", b"hello")})
        self.assertIn(r.status, (302, 303))
        self.assertNotIn("evil", r.header("Location"))
        e = Evidence.select().order_by(Evidence.id.desc()).first()
        self.assertEqual(e.file_name, "note.txt")
        d = c.get(f"/evidence/{e.id}/download")
        self.assertEqual(d.status, 200)
        self.assertEqual(d.body, b"hello")
        self.assertIn("attachment", d.header("Content-Disposition"))

    def test_submitter_needs_assignment(self):
        from models import FilingRequirement, Task
        c = logged_in("anzen")
        u = User.get(User.username == "anzen")
        fr = (FilingRequirement.select().where(FilingRequirement.active == True,
                                               (FilingRequirement.assignee != u) | FilingRequirement.assignee.is_null())
              .first())
        Task.delete().where(Task.freq == fr, Task.assignee == u).execute()
        r = c.post(f"/freqs/{fr.id}/evidence", {"_csrf": c.csrf(), "title": "paper"})
        self.assertEqual(r.status, 403)

    # --- CSV
    def test_csv_formula_escape_roundtrip(self):
        self.assertEqual(csvio.csv_safe("=1+1"), "'=1+1")
        self.assertEqual(csvio.csv_safe("-1.5"), "-1.5")
        self.assertEqual(csvio.csv_safe("@SUM(A1)"), "'@SUM(A1)")
        self.assertEqual(csvio.csv_unescape("'=1+1"), "=1+1")
        self.assertEqual(csvio.csv_unescape("'abc"), "'abc")
        c = logged_in("iji")
        r = c.post("/activities/training", {"_csrf": c.csrf(), "title": "=HYPERLINK(\"http://x\")研修",
                                            "held_on": "2026-01-10"})
        self.assertIn(r.status, (302, 303))
        out = c.get("/csv/export/training").text
        self.assertIn("'=HYPERLINK", out)
        self.assertNotIn(",=HYPERLINK", out)

    def test_csv_import_dry_run_and_errors(self):
        c = logged_in("iji")
        csv_text = "職員番号,氏名,状態\nT001,テスト 一郎,在職\nT002,テスト 二郎,不明\n".encode("cp932")
        r = c.post("/csv/import/staff", {"_csrf": c.csrf(), "dry_run": "1"}, files={"file": ("s.csv", csv_text)})
        self.assertEqual(r.status, 200)
        from models import Staff
        self.assertIsNone(Staff.get_or_none(Staff.code == "T001"))
        r = c.post("/csv/import/staff", {"_csrf": c.csrf()}, files={"file": ("s.csv", csv_text)})
        self.assertEqual(r.status, 200)
        self.assertIsNotNone(Staff.get_or_none(Staff.code == "T001"))
        self.assertIsNone(Staff.get_or_none(Staff.code == "T002"))

    # --- API
    def test_api_token(self):
        from models import set_setting
        set_setting("api_token", "test-token-123")
        self.assertEqual(Client().get("/api/v1/summary").status, 401)
        self.assertEqual(Client().get("/api/v1/summary", headers={"X-API-Token": "wrong"}).status, 401)
        self.assertEqual(Client().get("/api/v1/summary", headers={"X-API-Token": "æ¥"}).status, 401)
        r = Client().get("/api/v1/summary", headers={"X-API-Token": "test-token-123"})
        self.assertEqual(r.status, 200)
        self.assertIn("filings", r.text)
        body = "研修名,実施日,対象者数,受講者数\nAPI研修,2026-02-01,10,9\n".encode()
        r = Client().post("/api/v1/import/training?dry_run=1", raw=body, headers={"X-API-Token": "test-token-123"})
        self.assertEqual(r.status, 200)
        self.assertIn('"dry_run": true', r.text)
        r = Client().post("/api/v1/import/training", raw=b"\x81\x20\x81", headers={"X-API-Token": "test-token-123"})
        self.assertEqual(r.status, 400)
        set_setting("api_token", "")
        self.assertEqual(Client().post("/api/v1/import/training", raw=body,
                                       headers={"X-API-Token": ""}).status, 401)

    # --- 管理
    def test_settings_validation(self):
        c = logged_in("admin")
        r = c.get("/admin/settings")
        self.assertEqual(r.status, 200)
        r = c.post("/admin/settings", {"_csrf": c.csrf(), "hospital_name": "x", "fiscal_start_month": "13",
                                       "warn_days": "30", "qual_warn_days": "60", "report_month": "7",
                                       "report_day": "31"})
        self.assertIn(r.status, (302, 303))
        from models import get_setting
        self.assertNotEqual(get_setting("fiscal_start_month"), "13")

    def test_backup_and_orphans(self):
        c = logged_in("admin")
        self.assertEqual(c.get("/admin/backup/download/..%5Cconfig.py").status, 400)
        self.assertEqual(c.get("/admin/backup/download/x.zip").status, 400)
        r = c.post("/admin/backup/create", {"_csrf": c.csrf()})
        self.assertIn(r.status, (302, 303))
        name = backup.list_backups()[0][0]
        self.assertTrue(backup.is_backup_name(name))
        d = c.get("/admin/backup/download/" + name)
        self.assertEqual(d.status, 200)
        with zipfile.ZipFile(io.BytesIO(d.body)) as z:
            self.assertIn("kijunboard.sqlite3", z.namelist())
        # 孤立ファイルを作って整理
        os.makedirs(os.path.join(config.UPLOAD_DIR, "999901"), exist_ok=True)
        with open(os.path.join(config.UPLOAD_DIR, "999901", "orphan.pdf"), "wb") as fp:
            fp.write(b"x")
        self.assertIn("999901/orphan.pdf", [p for p, _ in backup.orphan_uploads()])
        r = c.post("/admin/uploads/cleanup", {"_csrf": c.csrf(), "confirm": "削除"})
        self.assertIn(r.status, (302, 303))
        self.assertFalse(os.path.exists(os.path.join(config.UPLOAD_DIR, "999901", "orphan.pdf")))

    def test_backup_validate_rejects_bad_zip(self):
        p = os.path.join(TMP, "bad.zip")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("kijunboard.sqlite3", b"")
            z.writestr(backup.MANIFEST, "{}")
            z.writestr("../evil.txt", "x")
        with self.assertRaises(ValueError):
            backup.validate(p)

    def test_user_deactivation_revokes_session(self):
        admin = logged_in("admin")
        target = logged_in("jimucho")
        self.assertEqual(target.get("/").status, 200)
        u = User.get(User.username == "jimucho")
        r = admin.post(f"/admin/users/{u.id}", {"_csrf": admin.csrf(), "name": u.name, "role": u.role,
                                                "dept": u.dept, "active": "0"})
        self.assertIn(r.status, (302, 303))
        self.assertIn(target.get("/").status, (302, 303))
        u = User.get(User.username == "jimucho")
        u.active = True
        u.save()

    def test_audit_log_records(self):
        c = logged_in("viewer")
        from models import Staff
        s = Staff.select().first()
        c.get(f"/staff/{s.id}")
        self.assertTrue(AuditLog.select().where(AuditLog.action == "view", AuditLog.target == "staff",
                                                AuditLog.username == "viewer").exists())
        self.assertEqual(logged_in("admin").get("/admin/audit?page=abc").status, 200)

    def test_manual_judgment_and_switch_guard(self):
        from models import FilingRequirement, Filing, StandardTemplate
        c = logged_in("jimucho")
        fr = FilingRequirement.select().where(FilingRequirement.active == False).first()
        if fr:
            r = c.post(f"/freqs/{fr.id}/judge", {"_csrf": c.csrf(), "result": "ok"})
            self.assertEqual(r.status, 400)
        fl = Filing.select().first()
        other = StandardTemplate.select().where(StandardTemplate.code != fl.template.code).first()
        r = c.post(f"/filings/{fl.id}/switch", {"_csrf": c.csrf(), "template_id": other.id})
        self.assertEqual(r.status, 400)


if __name__ == "__main__":
    unittest.main()
