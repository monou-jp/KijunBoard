# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""KijunBoard 設定。環境変数で上書きできる。"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _env_bool(name, default):
    return os.environ.get(name, "1" if default else "0").strip().lower() in ("1", "true", "yes", "on")


DATA_DIR = os.environ.get("KB_DATA_DIR", os.path.join(BASE_DIR, "data"))
DB_PATH = os.path.join(DATA_DIR, "kijunboard.sqlite3")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")

# 既定はこのPCからのみ接続可能。院内LANに公開する場合は KB_HOST=0.0.0.0
HOST = os.environ.get("KB_HOST", "127.0.0.1")
PORT = int(os.environ.get("KB_PORT", "8080"))
DEBUG = _env_bool("KB_DEBUG", False)

# デモモード: 1 でログイン画面にデモアカウントを表示し、定期的に全データをリセットする。
# 本番運用では絶対に有効にしないこと（全データが消えます）。
DEMO_MODE = _env_bool("KB_DEMO", False)
DEMO_RESET_HOURS = float(os.environ.get("KB_DEMO_RESET_HOURS", "6"))

SESSION_HOURS = float(os.environ.get("KB_SESSION_HOURS", "8"))
MAX_UPLOAD_MB = int(os.environ.get("KB_MAX_UPLOAD_MB", "30"))
if DEMO_MODE:
    # 公開デモでのファイル置き場としての悪用を防ぐ
    MAX_UPLOAD_MB = min(MAX_UPLOAD_MB, 5)
# バックアップZIPのアップロード（復元）だけは大きめに許可する
MAX_RESTORE_MB = int(os.environ.get("KB_MAX_RESTORE_MB", "2048"))
# 院内リバースプロキシ配下で https 運用する場合は 1
COOKIE_SECURE = _env_bool("KB_COOKIE_SECURE", False)
# リバースプロキシ配下で X-Forwarded-For の値を監査ログのIPとして使う場合は 1
# （プロキシを介さず直接公開している場合に 1 にすると、IPを詐称できるため 0 のまま）
TRUST_PROXY = _env_bool("KB_TRUST_PROXY", False)
# サブディレクトリ配置（例 /kijunboard）
URL_PREFIX = os.environ.get("KB_URL_PREFIX", "").strip().strip("/")
URL_PREFIX = ("/" + URL_PREFIX) if URL_PREFIX else ""

APP_NAME = "KijunBoard"
APP_NAME_JA = "キジュンボード"
VERSION = "0.2.0"

# AGPL-3.0 第13条への対応: 利用者に対応するソースコードの入手先を示す。
# 改変して院外・院内に提供する場合は、改変後のソースコードの公開先に変更してください。
SOURCE_URL = os.environ.get("KB_SOURCE_URL", "https://github.com/monou-jp/KijunBoard")

for d in (DATA_DIR, UPLOAD_DIR, BACKUP_DIR):
    os.makedirs(d, exist_ok=True)
