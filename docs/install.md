# インストールガイド

KijunBoard は Python と SQLite だけで動きます。専用サーバがなくても、院内LANにつながった事務用PC 1台で運用できます。

- [動作環境](#動作環境)
- [Windows に導入する](#windows-に導入する)
- [Linux に導入する（systemd）](#linux-に導入するsystemd)
- [Docker で導入する](#docker-で導入する)
- [閉域網（インターネットに出られない環境）への導入](#閉域網インターネットに出られない環境への導入)
- [HTTPS・リバースプロキシ配下での運用](#httpsリバースプロキシ配下での運用)
- [レンタルサーバ等で CGI として動かす](#レンタルサーバ等で-cgi-として動かす)
- [環境変数一覧](#環境変数一覧)
- [初期セットアップ](#初期セットアップ)

## 動作環境

| 項目 | 内容 |
|---|---|
| OS | Windows 10/11・Windows Server、Linux、macOS |
| Python | 3.10 以上（3.12 以上推奨） |
| 依存ライブラリ | Bottle / peewee / Jinja2 / Waitress（`requirements.txt`） |
| ブラウザ | Microsoft Edge・Google Chrome・Safari・Firefox の最新版（スマホ・タブレット可） |
| ディスク | プログラム約2MB＋DB＋添付ファイル（根拠資料のPDF・写真の量による） |

## Windows に導入する

### 1. Python をインストール

[python.org](https://www.python.org/downloads/windows/) からインストーラを取得し、**「Add python.exe to PATH」にチェックを入れて** インストールします。

### 2. KijunBoard を配置

GitHub の **Code → Download ZIP** で取得して展開するか、`git clone` します。ここでは `C:\kijunboard` に置いた例で説明します。

```powershell
cd C:\kijunboard
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

> PowerShell でスクリプトの実行が拒否される場合は、`.venv\Scripts\activate.bat`（コマンドプロンプト）を使うか、仮想環境を使わずに `pip install -r requirements.txt` を実行してください。

### 3. データの保存先を決める（推奨）

DB・添付ファイル・バックアップは既定で `C:\kijunboard\data\` に保存されます。プログラムと分けたい場合（別ドライブなど）は環境変数 `KB_DATA_DIR` で指定します。

### 4. 起動

```powershell
$env:KB_HOST = "0.0.0.0"          # 院内の他の端末から接続する場合
$env:KB_DATA_DIR = "D:\kijunboard-data"   # 任意
python app.py
```

ブラウザで `http://（このPCのIPアドレス）:8080/` を開くと初期セットアップ画面が表示されます。
Windows ファイアウォールの確認が出た場合は「プライベートネットワーク」のみ許可してください。

### 5. 常駐させる（タスクスケジューラ）

1. `C:\kijunboard\start.bat` を作成します。

   ```bat
   @echo off
   cd /d C:\kijunboard
   set KB_HOST=0.0.0.0
   set KB_DATA_DIR=D:\kijunboard-data
   .venv\Scripts\python.exe app.py
   ```

2. タスクスケジューラで「基本タスクの作成」→ トリガー「コンピューターの起動時」→ 操作「プログラムの開始」で `start.bat` を指定します。
3. プロパティで「ユーザーがログオンしているかどうかにかかわらず実行する」を選び、「停止するまでの時間」の制限を外します。

## Linux に導入する（systemd）

```bash
sudo useradd --system --home /opt/kijunboard kijunboard
sudo git clone https://github.com/monou-jp/kijunboard.git /opt/kijunboard
cd /opt/kijunboard
sudo python3 -m venv .venv
sudo .venv/bin/pip install -r requirements.txt
sudo mkdir -p /var/lib/kijunboard && sudo chown kijunboard: /var/lib/kijunboard
```

`/etc/systemd/system/kijunboard.service`:

```ini
[Unit]
Description=KijunBoard
After=network.target

[Service]
User=kijunboard
WorkingDirectory=/opt/kijunboard
Environment=KB_HOST=0.0.0.0
Environment=KB_PORT=8080
Environment=KB_DATA_DIR=/var/lib/kijunboard
ExecStart=/opt/kijunboard/.venv/bin/python app.py
Restart=on-failure
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/var/lib/kijunboard
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now kijunboard
```

## Docker で導入する

```bash
git clone https://github.com/monou-jp/kijunboard.git
cd kijunboard
docker compose up -d
```

- データは名前付きボリューム `kijunboard-data`（コンテナ内 `/data`）に保存されます。
- 設定は `compose.yaml` の `environment` で変更します。
- バックアップはコンテナ内で `docker compose exec kijunboard python manage.py backup` を実行すると `/data/backups/` に作成されます。

## 閉域網（インターネットに出られない環境）への導入

インターネットにつながる別のPC（同じOS・同じPythonのバージョン）で wheel を取得し、持ち込みます。

```bash
# インターネットにつながるPCで
pip download -r requirements.txt -d wheels

# 院内のPCで（wheels フォルダと KijunBoard 一式を持ち込んで）
pip install --no-index --find-links wheels -r requirements.txt
```

KijunBoard は実行時に外部への通信を一切行いません（画面の CSS/JS/フォントも同梱）。

## HTTPS・リバースプロキシ配下での運用

院内LANでも、パスワードや個人情報を暗号化して送るため、可能であれば HTTPS 化を推奨します。KijunBoard 自体は HTTP で待ち受け、手前に nginx・Apache・IIS などのリバースプロキシを置いて HTTPS を終端します。

```bash
KB_HOST=127.0.0.1 KB_COOKIE_SECURE=1 KB_TRUST_PROXY=1 python app.py
```

- `KB_COOKIE_SECURE=1`：ログインの Cookie を HTTPS でのみ送る
- `KB_TRUST_PROXY=1`：プロキシが付ける `X-Forwarded-For` / `X-Forwarded-Proto` を信頼し、監査ログに実際の接続元IPを記録する。**プロキシを介さず直接アクセスできる構成では 1 にしないでください**（IPを詐称できてしまいます）
- サブディレクトリで公開する場合は `KB_URL_PREFIX=/kijunboard`

nginx の設定例:

```nginx
server {
    listen 443 ssl;
    server_name kijunboard.example.local;
    ssl_certificate     /etc/ssl/certs/kijunboard.crt;
    ssl_certificate_key /etc/ssl/private/kijunboard.key;
    client_max_body_size 100m;   # 添付・復元ファイルの上限に合わせる

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

## レンタルサーバ等で CGI として動かす

Python を常駐させられない環境向けに、`index.cgi` と `.htaccess`（Apache 用）を同梱しています。

1. 一式をアップロードし、`index.cgi` に実行権限（`chmod 755`）を付けます。改行コードは LF にしてください。
2. `index.cgi` 1行目の Python のパスを環境に合わせます（例 `#!/usr/bin/python3`）。
3. **データの保存先を公開ディレクトリの外にしてください。** `.htaccess` に次を追記します。

   ```apache
   SetEnv KB_DATA_DIR /home/ユーザー名/kijunboard-data
   ```

   同梱の `.htaccess` は `static/` と `index.cgi` 以外へのアクセスを拒否しますが、サーバの設定によっては `.htaccess` が無効な場合があります。ブラウザで `https://（サイト）/data/kijunboard.sqlite3` や `https://（サイト）/config.py` にアクセスし、**ダウンロードできないこと（403 または 404）を必ず確認**してください。
4. ライブラリはサーバの案内に従って `pip install --user -r requirements.txt` などで導入します。

CGI はリクエストごとにプロセスが起動するため、常駐型より応答が遅くなります。

## 環境変数一覧

| 変数 | 既定 | 内容 |
|---|---|---|
| `KB_HOST` | `127.0.0.1` | 待受アドレス。院内LANの他の端末から使う場合は `0.0.0.0` |
| `KB_PORT` | `8080` | 待受ポート |
| `KB_DATA_DIR` | `./data` | DB・添付・バックアップの保存先（別ドライブ推奨） |
| `KB_SESSION_HOURS` | `8` | ログイン有効時間（操作で延長） |
| `KB_MAX_UPLOAD_MB` | `30` | 添付ファイルの上限（MB） |
| `KB_MAX_RESTORE_MB` | `2048` | 画面から復元する際のバックアップZIPの上限（MB） |
| `KB_COOKIE_SECURE` | `0` | HTTPS 配下なら `1` |
| `KB_TRUST_PROXY` | `0` | リバースプロキシの `X-Forwarded-*` を信頼する場合 `1` |
| `KB_URL_PREFIX` | なし | サブディレクトリ配置（例 `/kijunboard`） |
| `KB_DEMO` | `0` | デモモード（公開デモ用。**全データを定期的に消去**） |
| `KB_DEMO_RESET_HOURS` | `6` | デモモードの自動リセット間隔（時間） |
| `KB_DEBUG` | `0` | デバッグ表示（開発時のみ） |
| `KB_SOURCE_URL` | GitHub のURL | 画面下部「ソースコード」のリンク先（改変版を提供する場合は改変後の公開先に。AGPL-3.0 第13条） |

`.env.example` に記入例があります。

## 初期セットアップ

初回アクセス時に初期セットアップ画面が表示され、病院名・年度開始月・最初の管理者を作成します。
**この画面は管理者が作成されるまで誰でも開けるため、起動したら速やかに完了させてください。**

「サンプルの要件テンプレートを入れる」にチェックすると、修正前提のサンプル版が入ります。続きは [getting-started.md](getting-started.md) を参照してください。
