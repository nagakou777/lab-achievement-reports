"""管理画面のログイン（/admin/login・/admin/logout）。.env の ADMIN_USER / ADMIN_PASSWORD で入る（未設定なら開けない）。

ログインの画面でユーザー名とパスワードを確かめ、署名付きのクッキーを渡す。クッキーは HOURS 時間で切れる。
ログアウトはクッキーを消す。ログインしている間だけ、上のバーに「ログアウト」を出す（base.html の admin_user）。
署名の鍵はユーザー名とパスワードから作るので、.env のパスワードを変えると、それまでのログインは全部切れる。

    ログインが続く時間を変えたいとき … HOURS
    ログインしていないときの動きを変えたいとき … require_admin
"""
import base64
import hashlib
import hmac
import os
import time
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from core import db
from core.web_templates import templates

ADMIN_USER = os.environ.get("ADMIN_USER", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
COOKIE = "gyoseki_admin"
HOURS = 8
FAIL_WAIT = 1.0   # 失敗したときに待つ秒数（総当たりを遅くする）

router = APIRouter()


def login_configured():
    return bool(ADMIN_USER and ADMIN_PASSWORD)


def _signing_key():
    return hashlib.sha256(f"gyoseki-admin|{ADMIN_USER}|{ADMIN_PASSWORD}".encode()).digest()


def _sign(body):
    return hmac.new(_signing_key(), body.encode(), hashlib.sha256).hexdigest()


def make_token(user, now=None):
    """クッキーの値：<ユーザー名|切れる時刻 を base64>.<署名>。"""
    body = f"{user}|{int(now or time.time()) + HOURS * 3600}"
    return base64.urlsafe_b64encode(body.encode()).decode().rstrip("=") + "." + _sign(body)


def admin_user(request):
    """ログインしていればユーザー名、していなければ ""（切れた・署名が合わない・設定が無いときも ""）。"""
    if not login_configured():
        return ""
    raw = request.cookies.get(COOKIE, "")
    head, _, sig = raw.partition(".")
    try:
        body = base64.urlsafe_b64decode(head + "=" * (-len(head) % 4)).decode()
        user, until = body.rsplit("|", 1)
        until = int(until)
    except (ValueError, UnicodeDecodeError):
        return ""
    if not hmac.compare_digest(sig, _sign(body)) or until < time.time() or not hmac.compare_digest(user, ADMIN_USER):
        return ""
    return user


def require_admin(request: Request):
    """管理画面の入口。ログインしていなければ、画面を開くときはログインの画面へ、送信のときは 401。"""
    if not login_configured():
        raise HTTPException(403, "管理画面のログインが設定されていません（.env の ADMIN_USER / ADMIN_PASSWORD）。")
    user = admin_user(request)
    if user:
        return user
    if request.method == "GET":
        here = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        raise HTTPException(303, headers={"Location": "/admin/login?next=" + quote(here)})
    raise HTTPException(401, "管理画面のログインが切れました。ログインし直してから、もう一度操作してください（/admin/login）。")


def _safe_next(value):
    """ログインの後に戻る先：このシステムの中のパスだけ（外のサイトへは飛ばさない）。"""
    return value if value.startswith("/") and not value.startswith("//") and "\\" not in value else "/admin"


def _login_page(request, next_url, error="", status=200):
    return templates.TemplateResponse(request, "admin_login.html", {"next": next_url, "error": error,
                                                                    "ready": login_configured()}, status_code=status)


@router.get("/admin/login", response_class=HTMLResponse)
def login_form(request: Request, next: str = "/admin"):
    if admin_user(request):
        return RedirectResponse(_safe_next(next), status_code=303)
    return _login_page(request, _safe_next(next))


@router.post("/admin/login")
async def login(request: Request):
    form = await request.form()
    next_url = _safe_next(str(form.get("next") or "/admin"))
    user, password = str(form.get("user") or ""), str(form.get("password") or "")
    if not login_configured():
        return _login_page(request, next_url, status=403)
    if not (hmac.compare_digest(user, ADMIN_USER) and hmac.compare_digest(password, ADMIN_PASSWORD)):
        time.sleep(FAIL_WAIT)
        db.log("管理画面", "ログインに失敗", request.client.host if request.client else "")
        return _login_page(request, next_url, "ユーザー名かパスワードが違います。", status=401)
    db.log(user, "管理画面にログイン", "")
    res = RedirectResponse(next_url, status_code=303)
    res.set_cookie(COOKIE, make_token(user), max_age=HOURS * 3600, httponly=True, samesite="lax", path="/")
    return res


@router.post("/admin/logout")
def logout(request: Request):
    user = admin_user(request)
    if user:
        db.log(user, "管理画面からログアウト", "")
    res = RedirectResponse("/", status_code=303)
    res.delete_cookie(COOKIE, path="/")
    return res
