"""同じフォームを2回保存しない（写真・進捗資料・報告・出張報告・記録の書き出し）。

ボタンを続けて押すと、ブラウザは同じ内容を2回送る。1回目の保存が終わる前に2回目が届くので、
画面側でボタンを押せなくするだけでは防ぎきれない（static/submit.js。古い画面・遅い回線など）。
そこで、フォームを開いたときに1回限りの番号（form_token）を埋め込み、保存する直前に
submissions テーブルに入れる。同じ番号がもう入っていたら、2回目は保存しない。

番号を入れるのは、入力のまちがい・確かめの画面を出し終えて、保存すると決まってから
（それまでは何度出し直しても同じ番号を使い続ける）。NASに保存できなかったときは番号を戻す
（直してもう一度送れるように）。
"""
import secrets
from datetime import datetime, timedelta

from core import db
from core.i18n import msg

KEEP_DAYS = 30


def new_token():
    return secrets.token_urlsafe(16)


def install(templates):
    templates.env.globals["new_form_token"] = new_token


def claim(token):
    """保存してよければ True。番号がない（この仕組みより前に開いた画面）ときも True。"""
    if not token:
        return True
    with db.connect() as conn:
        old = (datetime.now() - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
        conn.execute("DELETE FROM submissions WHERE created_at < ?", (old,))
        cur = conn.execute("INSERT OR IGNORE INTO submissions (token, created_at) VALUES (?, ?)", (token, db.now()))
        return cur.rowcount == 1


def finish(token, url):
    if token:
        with db.connect() as conn:
            conn.execute("UPDATE submissions SET result_url = ? WHERE token = ?", (url, token))


def release(token):
    if token:
        with db.connect() as conn:
            conn.execute("DELETE FROM submissions WHERE token = ?", (token,))


def twice_response(request, templates, token, what):
    """2回目の送信に返す画面。"""
    with db.connect() as conn:
        row = conn.execute("SELECT result_url FROM submissions WHERE token = ?", (token,)).fetchone()
    return templates.TemplateResponse(request, "submitted_twice.html", {
        "what": what, "url": row["result_url"] if row else "",
    }, status_code=409)


def saved_after_open(existing, what_ja="この報告", what_en="This report", input_kept=False):
    """開いた後に、ほかの人（別のタブ）が同じ記録を保存していたときの知らせ（報告・出張報告の共通）。"""
    when = existing["updated_at"].replace("T", " ")
    return msg(f"{what_ja}は、あなたが開いた後に保存されています（{when}）。"
               + ("あなたの入力はこの画面に残っています。" if input_kept else "")
               + "別のタブで今の内容を確かめ、このまま上書きしてよければ、もう一度「保存」を押してください"
               "（上書きされる内容は修正の履歴に残ります）。",
               f"{what_en} was saved after you opened it ({when}). "
               + ("Your input is still on this screen. " if input_kept else "")
               + "Check its current content in another tab. To overwrite it, press “Save” again"
               " (the overwritten content stays in the revision history).")
