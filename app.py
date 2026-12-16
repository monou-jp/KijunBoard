# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""KijunBoard（キジュンボード）— 施設基準・届出管理システム

起動: python app.py   （既定 http://127.0.0.1:8080/ 。院内LANに公開する場合は KB_HOST=0.0.0.0）
"""
import threading
import time

import config
from models import init_db, db
from core import app
import routes_auth      # noqa: F401
import routes_filings   # noqa: F401
import routes_master    # noqa: F401
import routes_staff     # noqa: F401
import routes_ops       # noqa: F401
import routes_io        # noqa: F401

init_db()


def _demo_reset_loop():
    import demo
    while True:
        time.sleep(config.DEMO_RESET_HOURS * 3600)
        try:
            demo.reset_demo()
            print("[demo] データをリセットしました")
        except Exception as e:  # pragma: no cover
            print("[demo] リセット失敗:", e)


if config.URL_PREFIX:
    import bottle
    root = bottle.Bottle()
    root.mount(config.URL_PREFIX, app)
    application = root
else:
    application = app


def main():
    if config.DEMO_MODE:
        import demo
        from models import User
        if User.select().count() == 0:
            demo.reset_demo()
        threading.Thread(target=_demo_reset_loop, daemon=True).start()
        print(f"[demo] デモモード: {config.DEMO_RESET_HOURS}時間ごとに全データをリセットします（本番運用では KB_DEMO=0）")
    db.close()
    print(f"{config.APP_NAME} {config.VERSION}  http://{config.HOST}:{config.PORT}{config.URL_PREFIX}/")
    if config.HOST in ("127.0.0.1", "localhost"):
        print("  ※このPCからのみ接続できます。院内の他の端末から使う場合は KB_HOST=0.0.0.0 を指定してください")
    import bottle
    bottle.debug(config.DEBUG)
    try:
        import waitress
    except ImportError:
        waitress = None
    if waitress:
        kw = {}
        if config.TRUST_PROXY:
            # リバースプロキシが付けた X-Forwarded-For / -Proto / -Host を信頼する
            kw = dict(trusted_proxy="*", trusted_proxy_count=1,
                      trusted_proxy_headers={"x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"})
        waitress.serve(application, host=config.HOST, port=config.PORT, threads=8,
                       max_request_body_size=config.MAX_RESTORE_MB * 1024 * 1024,
                       ident=config.APP_NAME, **kw)
    else:
        print("  ※waitress が無いため開発用サーバ(wsgiref)で起動します。本番では pip install waitress を推奨")
        bottle.run(application, host=config.HOST, port=config.PORT, server="wsgiref",
                   debug=config.DEBUG, reloader=False, quiet=not config.DEBUG)


if __name__ == "__main__":
    main()
