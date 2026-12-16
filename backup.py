# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""バックアップ・復元（DB + 添付ファイルを1つのZIPに）"""
import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile

import config

MANIFEST = "kijunboard-backup.json"


def create_backup(dest_dir=None, label=""):
    dest_dir = dest_dir or config.BACKUP_DIR
    os.makedirs(dest_dir, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"kijunboard-{stamp}{('-' + label) if label else ''}.zip"
    path = os.path.join(dest_dir, name)
    with tempfile.TemporaryDirectory() as tmp:
        snap = os.path.join(tmp, "kijunboard.sqlite3")
        src = sqlite3.connect(config.DB_PATH)
        dst = sqlite3.connect(snap)
        with dst:
            src.backup(dst)   # オンラインバックアップAPI（稼働中でも整合性のあるコピー）
        src.close()
        dst.close()
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(snap, "kijunboard.sqlite3")
            n = 0
            for root, _, files in os.walk(config.UPLOAD_DIR):
                for fn in files:
                    full = os.path.join(root, fn)
                    z.write(full, os.path.join("uploads", os.path.relpath(full, config.UPLOAD_DIR)))
                    n += 1
            z.writestr(MANIFEST, json.dumps({"app": config.APP_NAME, "version": config.VERSION,
                                             "created": stamp, "uploads": n}, ensure_ascii=False))
    return path


_NAME_RE = re.compile(r"^kijunboard-[0-9A-Za-z_.-]+\.zip$")


def is_backup_name(name):
    """バックアップ保存先のファイル名として妥当か（パス区切り・上位ディレクトリ参照を拒否）"""
    return bool(name) and os.path.basename(name) == name and ".." not in name and bool(_NAME_RE.match(name))


def list_backups():
    out = []
    for fn in sorted(os.listdir(config.BACKUP_DIR), reverse=True):
        if is_backup_name(fn):
            p = os.path.join(config.BACKUP_DIR, fn)
            out.append((fn, os.path.getsize(p), dt.datetime.fromtimestamp(os.path.getmtime(p))))
    return out


def prune(keep=30):
    for fn, _, _ in list_backups()[keep:]:
        os.remove(os.path.join(config.BACKUP_DIR, fn))


def validate(zip_path):
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        if "kijunboard.sqlite3" not in names or MANIFEST not in names:
            raise ValueError("KijunBoard のバックアップファイルではありません")
        for n in names:
            parts = n.replace("\\", "/").split("/")
            if n.startswith("/") or ".." in parts or ":" in parts[0]:
                raise ValueError("不正なパスを含むファイルです")
            if n not in ("kijunboard.sqlite3", MANIFEST) and not n.startswith("uploads/"):
                raise ValueError(f"想定外のファイルを含みます: {n}")
        with tempfile.TemporaryDirectory() as tmp:
            z.extract("kijunboard.sqlite3", tmp)
            con = sqlite3.connect(os.path.join(tmp, "kijunboard.sqlite3"))
            ok = con.execute("PRAGMA integrity_check").fetchone()[0]
            con.close()
            if ok != "ok":
                raise ValueError("データベースが破損しています: " + ok)


def restore(zip_path):
    """現在のデータを自動バックアップしてから置き換える。呼び出し側でDB接続を閉じること"""
    validate(zip_path)
    before = create_backup(label="before-restore")
    with zipfile.ZipFile(zip_path) as z, tempfile.TemporaryDirectory() as tmp:
        z.extractall(tmp)
        for ext in ("", "-wal", "-shm"):
            p = config.DB_PATH + ext
            if os.path.exists(p):
                os.remove(p)
        shutil.copy2(os.path.join(tmp, "kijunboard.sqlite3"), config.DB_PATH)
        up = os.path.join(tmp, "uploads")
        if os.path.isdir(up):
            shutil.rmtree(config.UPLOAD_DIR, ignore_errors=True)
            shutil.copytree(up, config.UPLOAD_DIR)
        else:
            os.makedirs(config.UPLOAD_DIR, exist_ok=True)
    return before


def orphan_uploads():
    """どの記録（根拠資料・届出書類）からも参照されていない添付ファイル [(相対パス, サイズ)]"""
    from models import Evidence, FilingDocument
    used = {e.stored_name for e in Evidence.select(Evidence.stored_name) if e.stored_name}
    used |= {d.stored_name for d in FilingDocument.select(FilingDocument.stored_name) if d.stored_name}
    out = []
    for root, _, files in os.walk(config.UPLOAD_DIR):
        for fn in files:
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, config.UPLOAD_DIR).replace(os.sep, "/")
            if rel not in used:
                out.append((rel, os.path.getsize(full)))
    return out


def remove_orphans(files):
    n = size = 0
    base = os.path.realpath(config.UPLOAD_DIR)
    for rel, sz in files:
        p = os.path.realpath(os.path.join(config.UPLOAD_DIR, rel))
        if p.startswith(base + os.sep) and os.path.isfile(p):
            os.remove(p)
            n += 1
            size += sz
    return n, size
