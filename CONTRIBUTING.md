# 貢献ガイド（CONTRIBUTING）

KijunBoard への関心をお寄せいただきありがとうございます。不具合の報告、機能の提案、ドキュメントの改善、プルリクエストを歓迎します。

## はじめに必ずお読みください

- **個人情報・内部資料を含めないでください。** Issue・プルリクエスト・スクリーンショット・テストデータに、実在の患者・職員の情報や病院の内部資料を含めないでください。デモデータ（`python manage.py demo`）の架空データを使ってください。
- **脆弱性は公開の Issue に書かないでください。** [SECURITY.md](SECURITY.md) の方法で非公開で報告してください。
- **制度の数値・要件をコードに埋め込まないでください。** 施設基準の要件・基準値・周期は、要件テンプレートやマスタで扱う設計です。

## コントリビューターライセンス契約（CLA）

本プロジェクトは **AGPL-3.0 と商用ライセンスのデュアルライセンス** で提供しています（[COMMERCIAL_LICENSE.md](COMMERCIAL_LICENSE.md)）。
商用ライセンスでも貢献を含めて提供できるよう、プルリクエストを送る方には [CLA.md](CLA.md) への同意をお願いしています。

- プルリクエストのテンプレートにある **CLA のチェックボックスにチェック** を入れてください。
- チェックが無いプルリクエストは、自動チェック（GitHub Actions の `CLA`）が失敗し、マージできません。
- 一度同意すると、同じアカウントからの今後の貢献にも適用されます。
- 所属先（勤務先の病院・企業など）の業務として貢献する場合は、事前に所属先の許可を得てください。
- 貢献者は自身の貢献の著作権を保持します。CLA は権利者への利用許諾であり、著作権の譲渡ではありません。

## 開発環境

```bash
git clone https://github.com/monou-jp/kijunboard.git
cd kijunboard
python -m venv .venv
# Windows: .venv\Scripts\activate   macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# デモデータで起動（データは data/ に作られます。Git には含まれません）
python manage.py demo --yes
KB_DEMO=1 KB_DEBUG=1 python app.py        # Windows PowerShell: $env:KB_DEMO="1"; python app.py
```

## テスト

追加の依存は不要です（標準ライブラリの `unittest`）。一時ディレクトリにDBを作るため、手元の `data/` には影響しません。

```bash
python -m unittest discover -s tests -v
```

プルリクエストでは GitHub Actions で Windows / Linux・複数の Python バージョンのテストが自動実行されます。

## コーディング方針

- Python 3.10 以上で動くこと。依存ライブラリは極力増やさない（閉域網の病院でも導入しやすくするため）。
- 外部 CDN・外部 API を使わない。CSS/JS は `static/` に同梱する。
- 画面のスクリプトは `static/app.js` に書く（Content-Security-Policy でインラインスクリプト・`onclick` 属性等を禁止しています）。
- 更新系の操作は POST + CSRF トークン（`{{ m.csrf_field() }}`）+ `@require(権限)` で実装し、`audit()` で監査ログを残す。
- リダイレクト先をユーザー入力から受け取る場合は `safe_next()` / `safe_back()` を使う。
- ユーザー入力は Jinja2 の自動エスケープに任せ、`|safe` や `Markup()` を使う場合は入力値を必ず `escape()` する。
- 新しいソースファイルの先頭には次のヘッダを付けてください。

  ```python
  # SPDX-License-Identifier: AGPL-3.0-only
  # Copyright (c) 2026 門王 (monou.jp)
  ```

## プルリクエストの流れ

1. 大きな変更の場合は、先に Issue で方針を相談してください。
2. `main` から作業ブランチを作成し、変更・テストを追加してください。
3. テストが通ることを確認してプルリクエストを作成し、テンプレートのチェックリストと CLA のチェックボックスを記入してください。
4. レビュー後、メンテナーがマージします。

## 第三者のコードを含める場合

他のプロジェクトのコードやライブラリを含める場合は、AGPL-3.0 および商用ライセンスと両立するライセンス（MIT、BSD、Apache-2.0 など）であることを確認し、プルリクエストに出典とライセンスを明記してください。[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) への追記もお願いします。GPL 系など商用ライセンスでの再許諾と両立しないライセンスのコードは取り込めません。
