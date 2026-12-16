# 第三者のソフトウェア（THIRD PARTY NOTICES）

KijunBoard 本体は AGPL-3.0（または商用ライセンス）で提供されますが、以下の第三者のソフトウェアを含む、または利用します。

## 同梱しているもの（`static/vendor/`）

| 名称 | バージョン | ライセンス | 同梱ファイル |
|---|---|---|---|
| [Bootstrap](https://getbootstrap.com/) | 5.3.8 | MIT | `static/vendor/bootstrap/`（ライセンス全文: `static/vendor/bootstrap/LICENSE`） |
| [Bootstrap Icons](https://icons.getbootstrap.com/) | 1.13.2 | MIT | `static/vendor/bootstrap-icons/`（ライセンス全文: `static/vendor/bootstrap-icons/LICENSE`） |

いずれも npm レジストリで配布されている公式パッケージ（`bootstrap@5.3.8`、`bootstrap-icons@1.13.2`）の `dist` から、ソースマップ参照のみを除いて取り出したものです。

## 実行時に利用するもの（同梱せず、`pip install` で導入）

| 名称 | ライセンス | 用途 |
|---|---|---|
| [Bottle](https://bottlepy.org/) | MIT | Web フレームワーク |
| [peewee](https://github.com/coleifer/peewee) | MIT | データベース（SQLite）アクセス |
| [Jinja2](https://palletsprojects.com/p/jinja/)（および依存する MarkupSafe） | BSD-3-Clause | 画面テンプレート |
| [Waitress](https://github.com/Pylons/waitress) | ZPL-2.1 | 本番向け WSGI サーバ |
