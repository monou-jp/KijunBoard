#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""CGI 起動スクリプト（レンタルサーバ等で Python の常駐ができない環境用）

- 1回のリクエストごとにプロセスが起動するため、常駐型（python app.py）より遅くなります。
- データの保存先は公開ディレクトリの外にしてください。例（.htaccess に記述）:
      SetEnv KB_DATA_DIR /home/ユーザー名/kijunboard-data
- 同梱の .htaccess は static/ と index.cgi 以外へのアクセスを拒否します。
"""
import os
import sys

# プロジェクトディレクトリをモジュール検索パスに追加
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import bottle  # noqa: E402
import config  # noqa: E402
from app import application  # noqa: E402

# デモモードで、まだデータが無い場合だけデモデータを投入する
# （CGIでは常駐スレッドが使えないため、定期リセットは cron で `python manage.py demo` 等を実行）
if config.DEMO_MODE:
    from models import User
    if User.select().count() == 0:
        import demo
        demo.reset_demo()

bottle.run(application, server="cgi", debug=config.DEBUG, quiet=True)
