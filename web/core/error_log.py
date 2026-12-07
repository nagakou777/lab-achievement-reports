"""思いがけない失敗（プログラムの例外）の扱い。

- 画面：共通のエラー画面（templates/error.html）。時刻・番号・開いていたURLを出し、「番号を管理者に伝えて」と案内する。
- 記録：/data/errors.jsonl に1行1件（時刻・番号・方法・URL・画面・例外・Traceback）。コンテナを作り直しても消えない
  （docker logs は作り直すと消える）。入力した中身（フォームの値・ファイル）は記録しない。
- 見る：管理画面「エラーの記録」（/admin/errors）。この7日間にあれば、管理画面のトップに警告を出す。

想定している失敗（入力の誤り・NASが読めない・見つからない）は、各画面がその場で案内する。ここに来るのはそれ以外だけ。
記録の形を変えたいときは record()、画面を変えたいときは page()、読み方は recent()。
"""
import json
import os
import secrets
import traceback
from datetime import datetime, timedelta

from fastapi import Request
from fastapi.responses import HTMLResponse

from core import version

LOG_PATH = os.environ.get("ERROR_LOG_PATH", "/data/errors.jsonl")
MAX_BYTES = 2_000_000   # これを超えたら古い半分を捨てる（何年分も貯めない）
SHOWN = 200             # 管理画面に出す件数


def record(request: Request, exc: BaseException) -> dict:
    """1件を記録して返す。記録できなくても（ディスクが一杯など）画面は出す。"""
    entry = {
        "at": datetime.now().isoformat(timespec="seconds"),
        "id": secrets.token_hex(3),
        "method": request.method,
        "path": request.url.path,
        "query": request.url.query,
        "error": f"{type(exc).__name__}: {exc}"[:500],
        "traceback": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[-8000:],
        "version": version.APP_VERSION,
    }
    try:
        _trim()
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return entry


def _trim():
    """大きくなりすぎたら、新しい方の半分だけ残す。"""
    try:
        if os.path.getsize(LOG_PATH) <= MAX_BYTES:
            return
    except OSError:
        return
    with open(LOG_PATH, encoding="utf-8") as f:
        lines = f.readlines()
    with open(LOG_PATH, "w", encoding="utf-8") as f:
        f.writelines(lines[len(lines) // 2:])


def recent(limit: int = SHOWN) -> list:
    """新しい順に最大 limit 件。壊れた行は飛ばす。"""
    try:
        with open(LOG_PATH, encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return []
    rows = []
    for line in reversed(lines):
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
        if len(rows) >= limit:
            break
    return rows


def count_since(days: int = 7) -> int:
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    return sum(1 for r in recent(10_000) if r.get("at", "") >= since)


def page(request: Request, entry: dict) -> HTMLResponse:
    """共通のエラー画面。画面の部品そのものが壊れているときは、飾りのない文で返す。"""
    from core.web_templates import templates   # web_templates は多くの部品を読むので、使うときに読む
    try:
        return templates.TemplateResponse(request, "error.html", {"entry": entry}, status_code=500)
    except Exception:   # テンプレートの失敗でもう一度エラー画面に来ないように
        return HTMLResponse(
            "<!DOCTYPE html><meta charset='utf-8'><title>Error</title>"
            f"<h1>エラーが起きました / An error occurred</h1>"
            f"<p>{entry['at']} 番号 / No. {entry['id']}</p>"
            "<p>この番号を管理者に伝えてください。/ Please tell the administrator this number.</p>"
            "<p><a href='/'>トップへ / Home</a></p>",
            status_code=500)


async def handler(request: Request, exc: Exception):
    """FastAPI の exception_handler(Exception) に登録する（main.py）。"""
    return page(request, record(request, exc))
