"""DB（SQLiteファイル）を、NASの2か所にコピーする。

1. 管理画面で選んだフォルダ（ファイルの本体と同じNAS）
2. .env の DB_BACKUP2_*（別のNAS。ファイルの本体のNASが壊れてもDBのバックアップが残るように）
毎日 .env の BACKUP_HOUR 時に1回。管理画面の「今すぐバックアップ」からも実行できる。
SQLite の backup 機能でコピーを作ってから送るので、書き込み中でも壊れたコピーにならない。
片方に失敗しても、もう片方には置く。結果は置き先ごとに settings（last_backup・last_backup2 と *_error）に残す。
"""
import os
import sqlite3
import tempfile
import time
from datetime import datetime

from core import db
from core import nas

BACKUP_HOUR = int(os.environ.get("BACKUP_HOUR", "3"))


def any_target():
    return bool(db.get_setting("folder_backups")) or nas.backup2_configured()


def run(who="自動"):
    """戻り値は (置いた場所のリスト, 失敗の理由のリスト)。"""
    folder = db.get_setting("folder_backups")
    if not any_target():
        raise nas.NasError("バックアップ先のフォルダが管理画面で選ばれておらず、.env の2つ目の置き先もありません。")
    saved, errors = [], []
    targets = []
    if folder:
        targets.append(("last_backup", "NAS（管理画面で選んだフォルダ）",
                        lambda name, f: nas.unc_of(folder, nas.save_file(folder, [], name, f))))
    if nas.backup2_configured():
        targets.append(("last_backup2", "別のNAS（.env）", nas.save_backup2))
    name = f"gyoseki_{datetime.now():%Y%m%d_%H%M%S}.sqlite3"
    with tempfile.NamedTemporaryFile(suffix=".sqlite3") as tmp:
        src = sqlite3.connect(db.DB_PATH)
        dst = sqlite3.connect(tmp.name)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        for key, label, save in targets:
            try:
                with open(tmp.name, "rb") as f:
                    where = save(name, f)
            except Exception as err:
                db.set_setting(f"{key}_error", f"{db.now()} {err}")
                errors.append(f"{label}: {err}")
                continue
            db.set_setting(key, f"{db.now()} {where}")
            db.set_setting(f"{key}_error", "")
            saved.append(where)
    db.log(who, "バックアップ", "、".join(saved + [f"失敗 {e}" for e in errors]))
    return saved, errors


def backup_loop():
    last_day = None
    while True:
        now = datetime.now()
        if now.hour == BACKUP_HOUR and now.date() != last_day:
            last_day = now.date()
            if any_target():
                try:
                    run()
                except Exception as err:  # バックアップの失敗でアプリを止めない
                    db.set_setting("last_backup_error", f"{db.now()} {err}")
        time.sleep(300)
