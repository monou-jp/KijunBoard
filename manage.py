# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 門王 (monou.jp)
"""管理コマンド

  python manage.py serve                 サーバ起動（app.py と同じ）
  python manage.py init                  DB作成のみ（初期設定は画面で）
  python manage.py demo [--yes]          全データを消してデモデータを投入（--yes で確認を省略）
  python manage.py backup [保存先]        バックアップZIPを作成（タスクスケジューラ/cron 用）
  python manage.py restore ファイル.zip   バックアップから復元（サーバ停止中に実行）
  python manage.py create-admin ユーザー名 [氏名]
  python manage.py reset-password ユーザー名
  python manage.py sample-templates      サンプル要件テンプレートを追加
  python manage.py cleanup-uploads       どの記録からも参照されていない添付ファイルを削除
  python manage.py version               バージョン表示
"""
import getpass
import os
import sys

import config
from models import init_db, User, Session, db


def _ask_password():
    pw = getpass.getpass("パスワード: ")
    if pw != getpass.getpass("パスワード（確認）: "):
        print("確認用パスワードが一致しません")
        return None
    from core import pw_policy_error
    err = pw_policy_error(pw)
    if err:
        print(err)
        return None
    return pw


ASSUME_YES = False


def _confirm(msg):
    if ASSUME_YES:
        return True
    return input(f"{msg} [yes/no]: ").strip().lower() == "yes"


def main(argv):
    global ASSUME_YES
    if "--yes" in argv:
        ASSUME_YES = True
        argv = [a for a in argv if a != "--yes"]
    if len(argv) < 2 or argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        return 0 if len(argv) >= 2 else 1
    cmd = argv[1]
    if cmd == "version":
        print(config.APP_NAME, config.VERSION)
        return 0
    init_db()
    if cmd == "serve":
        import app
        app.main()
    elif cmd == "init":
        print("DBを作成しました:", config.DB_PATH)
    elif cmd == "demo":
        if not _confirm("全データを削除してデモデータを投入します。よろしいですか？"):
            return 1
        import demo
        demo.reset_demo()
        print("デモデータを投入しました。ユーザー admin / iji / jimucho / kango / anzen / viewer、"
              f"パスワード {demo.DEMO_PASSWORD}")
    elif cmd == "backup":
        import backup
        p = backup.create_backup(argv[2] if len(argv) > 2 else None)
        if len(argv) <= 2:
            backup.prune(keep=60)
        print("作成:", p)
    elif cmd == "restore":
        if len(argv) < 3 or not os.path.isfile(argv[2]):
            print("使い方: python manage.py restore バックアップ.zip")
            return 1
        if not _confirm("現在のデータをバックアップの内容で置き換えます（サーバは停止しておいてください）。よろしいですか？"):
            return 1
        import backup
        db.close()
        try:
            before = backup.restore(argv[2])
        except ValueError as e:
            print("復元できませんでした:", e)
            return 1
        db.connect(reuse_if_open=True)
        init_db()
        Session.delete().execute()
        print("復元しました。復元前のデータ:", before)
    elif cmd == "create-admin":
        if len(argv) < 3:
            print("使い方: python manage.py create-admin ユーザー名 [氏名]")
            return 1
        if User.get_or_none(User.username == argv[2]):
            print("そのユーザー名は既に存在します。パスワードを再設定する場合は reset-password を使ってください")
            return 1
        pw = _ask_password()
        if not pw:
            return 1
        from core import hash_pw
        User.create(username=argv[2], name=argv[3] if len(argv) > 3 else argv[2], role="admin",
                    password_hash=hash_pw(pw))
        print("OK: 管理者を作成しました")
    elif cmd == "reset-password":
        if len(argv) < 3:
            print("使い方: python manage.py reset-password ユーザー名")
            return 1
        u = User.get_or_none(User.username == argv[2])
        if u is None:
            print("ユーザーが見つかりません:", argv[2])
            return 1
        pw = _ask_password()
        if not pw:
            return 1
        from core import hash_pw
        u.password_hash, u.locked_until, u.failed_count, u.active = hash_pw(pw), None, 0, True
        u.save()
        Session.delete().where(Session.user == u).execute()
        print("OK: パスワードを再設定し、ロックを解除しました")
    elif cmd == "sample-templates":
        import demo
        ed = demo.load_sample_templates()
        print("サンプル版:", ed.name)
    elif cmd == "cleanup-uploads":
        import backup
        files = backup.orphan_uploads()
        if not files:
            print("整理対象のファイルはありません")
            return 0
        size = sum(sz for _, sz in files)
        if not _confirm(f"未参照ファイル {len(files)}件（{size / 1024 / 1024:.1f}MB）を削除します。"
                        "削除前にバックアップを作成します。よろしいですか？"):
            return 1
        p = backup.create_backup(label="before-cleanup")
        n, size = backup.remove_orphans(files)
        print(f"削除: {n}件 / バックアップ: {p}")
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
