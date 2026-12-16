# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""アプリ共通：認証・セッション・CSRF・監査ログ・テンプレート描画・アップロード"""
import datetime as dt
import functools
import hashlib
import hmac
import json
import os
import secrets
import uuid

import bottle
from bottle import request, response, redirect, abort
from jinja2 import Environment, FileSystemLoader, select_autoescape

import config
from models import (User, Session, AuditLog, get_setting, now, ROLE_LABEL, ROLES,
                    REQ_KIND_LABEL, db)

app = bottle.Bottle()
bottle.BaseRequest.MEMFILE_MAX = config.MAX_UPLOAD_MB * 1024 * 1024

# ---------------------------------------------------------------- パスワード
PBKDF2_ITER = 260000


def hash_pw(pw):
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), PBKDF2_ITER).hex()
    return f"pbkdf2${PBKDF2_ITER}${salt}${h}"


def check_pw(pw, stored):
    try:
        _, it, salt, h = stored.split("$")
        h2 = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(it)).hex()
        return hmac.compare_digest(h, h2)
    except Exception:
        return False


# ユーザーが存在しない場合も同じ計算時間をかけ、応答時間からユーザー名を推測されにくくする
_DUMMY_HASH = None


def dummy_check_pw(pw):
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_pw(secrets.token_hex(8))
    check_pw(pw, _DUMMY_HASH)


def pw_policy_error(pw):
    if len(pw) < 10:
        return "パスワードは10文字以上にしてください"
    kinds = sum([any(c.isdigit() for c in pw), any(c.isalpha() for c in pw),
                 any(not c.isalnum() for c in pw)])
    if kinds < 2:
        return "英字・数字・記号のうち2種類以上を含めてください"
    return None


# ---------------------------------------------------------------- セッション
COOKIE = "kb_session"


def _token_hash(tok):
    """DB（およびバックアップ）にはセッショントークンのハッシュだけを保存する"""
    return hashlib.sha256(tok.encode()).hexdigest()


def _cookie_path():
    return (config.URL_PREFIX or "") + "/"


def client_ip():
    """監査ログ用の接続元IP。KB_TRUST_PROXY=1 のときだけ X-Forwarded-For を信頼する"""
    if config.TRUST_PROXY:
        fwd = request.environ.get("HTTP_X_FORWARDED_FOR", "")
        if fwd:
            # 末尾 = 信頼するプロキシが直接受け付けた接続元（先頭はクライアントが詐称できる）
            return fwd.split(",")[-1].strip()[:64]
    return (request.environ.get("REMOTE_ADDR") or "")[:64]


def revoke_sessions(user, keep_current=False):
    """パスワード変更・無効化時などにそのユーザーのセッションを破棄する"""
    cond = (Session.user == user)
    if keep_current:
        cur = current_session()
        if cur is not None:
            cond = cond & (Session.id != cur.id)
    Session.delete().where(cond).execute()


def login_user(user):
    # 期限切れセッションの掃除
    Session.delete().where(Session.expires_at < now()).execute()
    tok = secrets.token_urlsafe(32)
    Session.create(token=_token_hash(tok), user=user, csrf=secrets.token_urlsafe(24),
                   expires_at=now() + dt.timedelta(hours=config.SESSION_HOURS))
    response.set_cookie(COOKIE, tok, path=_cookie_path(), httponly=True, samesite="Lax",
                        secure=config.COOKIE_SECURE)
    user.last_login = now()
    user.failed_count = 0
    user.locked_until = None
    user.save()


def logout_user():
    tok = request.get_cookie(COOKIE)
    if tok:
        Session.delete().where(Session.token == _token_hash(tok)).execute()
    response.delete_cookie(COOKIE, path=_cookie_path())


def current_session():
    if "kb.sess" in request.environ:
        return request.environ["kb.sess"]
    sess = None
    tok = request.get_cookie(COOKIE)
    if tok:
        sess = Session.get_or_none(Session.token == _token_hash(tok))
        if sess and (sess.expires_at < now() or not sess.user.active):
            sess.delete_instance()
            sess = None
        elif sess:
            # スライディング延長（10分以上経っていれば）
            new_exp = now() + dt.timedelta(hours=config.SESSION_HOURS)
            if (new_exp - sess.expires_at).total_seconds() > 600:
                sess.expires_at = new_exp
                sess.save()
    request.environ["kb.sess"] = sess
    return sess


def current_user():
    s = current_session()
    return s.user if s else None


def url(path):
    return config.URL_PREFIX + path


def go(path):
    redirect(url(path))


def safe_next(value, default="/"):
    """リダイレクト先として安全なアプリ内パスか検証する（オープンリダイレクト対策）"""
    v = (value or "").strip()
    if (not v.startswith("/") or v.startswith("//") or "\\" in v
            or any(ord(c) < 32 for c in v)):
        return default
    return v


def safe_back(default):
    return safe_next(f("back"), default)


def require(role="viewer"):
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            u = current_user()
            if u is None:
                nxt = request.path + ("?" + request.query_string if request.query_string else "")
                go("/login?next=" + bottle.urlquote(nxt))
            if u.must_change_pw and request.path not in ("/account/password", "/logout"):
                go("/account/password")
            if not u.can(role):
                abort(403, "この操作の権限がありません")
            if request.method == "POST":
                sess = current_session()
                tok = request.forms.get("_csrf") or request.headers.get("X-CSRF-Token")
                if not tok or not hmac.compare_digest(tok.encode(), sess.csrf.encode()):
                    abort(400, "CSRFトークンが不正です。画面を再読み込みしてください")
            return fn(*a, **kw)
        return wrapper
    return deco


# ---------------------------------------------------------------- 監査ログ
def audit(action, target="", target_id="", detail=""):
    u = current_user()
    if isinstance(detail, (dict, list)):
        detail = json.dumps(detail, ensure_ascii=False, default=str)
    AuditLog.create(user=u, username=(u.username if u else ""), action=action,
                    target=target, target_id=str(target_id or ""), detail=detail or "",
                    ip=client_ip())


def diff(obj, fields, form_vals):
    """変更前後の差分 dict（監査ログ用）"""
    out = {}
    for f in fields:
        old = getattr(obj, f, None)
        new = form_vals.get(f)
        if str(old if old is not None else "") != str(new if new is not None else ""):
            out[f] = [str(old) if old is not None else "", str(new) if new is not None else ""]
    return out


# ---------------------------------------------------------------- flash
def flash(msg, kind="success"):
    response.set_cookie("kb_flash", json.dumps([[kind, msg]], ensure_ascii=False).encode().hex(),
                        path=_cookie_path(), httponly=True, samesite="Lax", secure=config.COOKIE_SECURE)


def pop_flash():
    raw = request.get_cookie("kb_flash")
    if not raw:
        return []
    response.delete_cookie("kb_flash", path=_cookie_path())
    try:
        return json.loads(bytes.fromhex(raw).decode())
    except Exception:
        return []


# ---------------------------------------------------------------- 入力値
def f(name, default=""):
    v = request.forms.getunicode(name)
    return v.strip() if v is not None else default


def fint(name, default=0):
    try:
        return int(f(name))
    except ValueError:
        return default


def ffloat(name, default=None):
    try:
        return float(f(name))
    except ValueError:
        return default


def fobj(model, name):
    """フォームのID値を対象モデルのインスタンスに変換（存在しなければ None）"""
    i = fint(name)
    return model.get_or_none(model.id == i) if i else None


def parse_date(s):
    if not s:
        return None
    s = s.strip().replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%Y-%m", "%Y%m%d"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def fdate(name):
    return parse_date(f(name))


def q(name, default=""):
    v = request.query.getunicode(name)
    return v.strip() if v is not None else default


# ---------------------------------------------------------------- アップロード
ALLOWED_EXT = {".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".xlsx", ".xls",
               ".docx", ".doc", ".csv", ".txt", ".pptx", ".zip"}


def save_upload(field):
    up = request.files.get(field)
    if not up or not up.raw_filename:
        return None
    name = os.path.basename(up.raw_filename.replace("\\", "/"))
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_EXT:
        abort(400, f"この形式のファイルは添付できません: {ext}")
    sub = dt.date.today().strftime("%Y%m")
    os.makedirs(os.path.join(config.UPLOAD_DIR, sub), exist_ok=True)
    stored = f"{sub}/{uuid.uuid4().hex}{ext}"
    path = os.path.join(config.UPLOAD_DIR, stored)
    h = hashlib.sha256()
    with open(path, "wb") as fp:
        while True:
            chunk = up.file.read(65536)
            if not chunk:
                break
            h.update(chunk)
            fp.write(chunk)
    return {"file_name": name, "stored_name": stored, "sha256": h.hexdigest()}


def upload_path(stored):
    p = os.path.realpath(os.path.join(config.UPLOAD_DIR, stored))
    if not p.startswith(os.path.realpath(config.UPLOAD_DIR) + os.sep):
        abort(404)
    return p


def send_upload(stored, download_name):
    p = upload_path(stored)
    if not os.path.exists(p):
        abort(404, "ファイルがありません")
    resp = bottle.static_file(os.path.basename(p), root=os.path.dirname(p), download=True)
    from urllib.parse import quote
    resp.set_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(download_name)}")
    return resp


# ---------------------------------------------------------------- テンプレート
env = Environment(loader=FileSystemLoader(os.path.join(config.BASE_DIR, "templates")),
                  autoescape=select_autoescape(["html"]), trim_blocks=True, lstrip_blocks=True)


def _d(v, fmt="%Y/%m/%d"):
    if not v:
        return ""
    return v.strftime(fmt)


def _days_left(v):
    if not v:
        return None
    return (v - dt.date.today()).days


env.filters["d"] = _d
env.filters["dt"] = lambda v: _d(v, "%Y/%m/%d %H:%M")
env.filters["days_left"] = _days_left
env.filters["nl2br"] = lambda s: s


def render(tpl, **ctx):
    from judge import STATUS_LABEL
    sess = current_session()
    ctx.setdefault("user", sess.user if sess else None)
    ctx.update(csrf=(sess.csrf if sess else ""), url=url, cfg=config,
               hospital_name=get_setting("hospital_name"), flashes=pop_flash(),
               login_banner=get_setting("login_banner"),
               ROLE_LABEL=ROLE_LABEL, ROLES=ROLES, KIND_LABEL=REQ_KIND_LABEL,
               ST=STATUS_LABEL, today=dt.date.today(), now=dt.datetime.now(), path=request.path)
    return env.get_template(tpl).render(**ctx)


def _body_limit():
    if request.path == "/admin/backup/restore":
        return config.MAX_RESTORE_MB * 1024 * 1024
    # 添付ファイル本体 + フォーム項目の余裕
    return config.MAX_UPLOAD_MB * 1024 * 1024 + 1024 * 1024


@app.hook("before_request")
def _before():
    try:
        length = int(request.environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    if length > _body_limit():
        abort(413, f"ファイルが大きすぎます（上限 {config.MAX_UPLOAD_MB}MB）")
    db.connect(reuse_if_open=True)


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; "
       "base-uri 'self'; form-action 'self'; frame-ancestors 'self'")


@app.hook("after_request")
def _after():
    response.set_header("X-Content-Type-Options", "nosniff")
    response.set_header("X-Frame-Options", "SAMEORIGIN")
    response.set_header("Referrer-Policy", "same-origin")
    response.set_header("Content-Security-Policy", CSP)
    response.set_header("Permissions-Policy", "geolocation=(), microphone=(), camera=(self)")
    if config.COOKIE_SECURE:
        response.set_header("Strict-Transport-Security", "max-age=31536000")
    if request.path.startswith("/static/"):
        response.set_header("Cache-Control", "public, max-age=86400")
    else:
        response.set_header("Cache-Control", "no-store")
    # スレッドごとの接続を残さない（復元時に古いDBファイルを掴み続けないように）
    if not db.is_closed() and not db.in_transaction():
        db.close()


def error_page(err):
    try:
        return render("error.html", err=err)
    except Exception:  # DB障害時などはテンプレートを使わずに返す
        from markupsafe import escape
        return f"<h1>{escape(err.status_line)}</h1>"


for code in (400, 401, 403, 404, 405, 413, 500):
    app.error(code)(error_page)
