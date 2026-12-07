"""活動写真のアップロード（/photos、ログインなし）。

写真は「行事」ごとにまとめる。同じ行事の写真を何人が別々に上げても、
行事は1つ・NASのフォルダも1つ（行事を作ったときに決めたフォルダ）に入り、
研究室誌の「一年間の軌跡」にも1回だけ出る。

研究室誌は外に出さない（研究室の中だけ）ので、顔写真も載せてよい。そのため、載せてよいかはHPだけの話で、
研究室誌用の一覧（outputs.annual）では「載せない」も含めて全部の写真を数える。

    既にある行事に追加する … 一覧から選ぶ（直近1年の行事）
    新しい行事を作る       … 名前・日付・場所を入れる。似た名前の行事が近い日付にあれば、
                             そこに追加するか確かめる（別々の行事にしてしまうのを防ぐ）

HPに載せてよいかは、行事のフォルダの中のフォルダで分ける（PUBLISH_DIRS）:
    <写真のフォルダ>/<年度>/<初日>_<行事名>_<場所>/載せてよい/
                                                  /載せない/
NASでは誰でもファイルを消したり移したりできるので、枚数や載せてよいかをDBに持つと
NASの中身とずれる。そこで、行事の画面（/photos/events/<番号>）・研究室誌用の一覧では、
毎回NASのフォルダを読んで表示する。載せてよいかを変えるときは、エクスプローラーで
ファイルを隣のフォルダに移せばよい。行事のフォルダの直下に置かれたファイルは「分けていない」
（載せてよいか分からない＝載せない扱い）として出す。
"""
import re
import unicodedata
from datetime import date, timedelta

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from core import db
from core import nas
from core import once
from core.i18n import msg, loc, from_error
from core import upload as upload_limits
from core.web_templates import templates
from rules import validate

router = APIRouter()
once.install(templates)

# 似た行事とみなす日付の差（日）
SIMILAR_DAYS = 14

# 行事のフォルダの中の、載せてよいか別のフォルダ名
PUBLISH_DIRS = {True: "載せてよい", False: "載せない"}


def event_photos(event):
    """NASの今の中身：{"ok": [...], "ng": [...], "unsorted": [...], "folders": {...}, "error": ""}。"""
    folder, _, rel = event["folder"].partition("|")
    result = {"ok": [], "ng": [], "unsorted": [], "other_dirs": [], "error": "",
              "folder": nas.unc_of(folder, rel),
              "ok_folder": nas.unc_of(folder, f"{rel}/{PUBLISH_DIRS[True]}"),
              "ng_folder": nas.unc_of(folder, f"{rel}/{PUBLISH_DIRS[False]}")}
    try:
        result["unsorted"], dirs = nas.list_files(folder, rel)
        result["ok"], _ = nas.list_files(folder, f"{rel}/{PUBLISH_DIRS[True]}")
        result["ng"], _ = nas.list_files(folder, f"{rel}/{PUBLISH_DIRS[False]}")
        result["other_dirs"] = [d for d in dirs if d not in PUBLISH_DIRS.values()]
    except Exception as err:  # NASが読めなくても画面は出す
        print(f"写真のフォルダを読めません: {err!r}", flush=True)
        result["error"] = str(err)
    return result


def _normalize(name):
    """比べるための名前：全角半角をそろえ、空白・記号を除き、小文字にする。"""
    name = unicodedata.normalize("NFKC", name or "").lower()
    return re.sub(r"[\s・、,.\-_()（）]", "", name)


def _recent_events():
    since = (date.today() - timedelta(days=400)).isoformat()
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM events WHERE start_date >= ? ORDER BY start_date DESC, id DESC",
            (since,),
        ).fetchall()


def _similar_event(name, start):
    """名前が同じ（または片方がもう片方を含む）で、日付が近い行事。"""
    key = _normalize(name)
    day = validate._date(start)
    if not key or not day:
        return None
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM events").fetchall()
    for e in rows:
        other = _normalize(e["name"])
        e_day = validate._date(e["start_date"])
        if e_day and abs((e_day - day).days) <= SIMILAR_DAYS and (key == other or key in other or other in key):
            return e
    return None


def _render_form(request, values, errors, similar=None, status=200):
    return templates.TemplateResponse(request, "photos.html", {
        "members": db.members(active_only=True),
        "events": _recent_events(),
        "ready": bool(db.get_setting("folder_photos")),
        "max_photos": upload_limits.photo_limits()["max_files"],
        "values": values, "errors": errors, "similar": similar,
    }, status_code=status)


@router.get("/photos", response_class=HTMLResponse)
def photos_form(request: Request):
    values = {}
    if request.query_params.get("event"):
        values = {"mode": "existing", "event_id": request.query_params["event"]}
    return _render_form(request, values, [])


@router.post("/photos", response_class=HTMLResponse)
async def photos_upload(request: Request):
    form = await request.form()
    values = {k: v for k, v in form.items() if isinstance(v, str)}
    files = [f for f in form.getlist("files") if not isinstance(f, str) and f.filename]
    errors = []
    if not values.get("uploader", "").strip():
        errors.append(msg("「アップロードする人」は必須です。", "“Uploaded by” is required."))
    if not files:
        errors.append(msg("写真を選んでください。", "Choose the photos."))
    limit = upload_limits.photo_limits()
    if len(files) > limit["max_files"]:
        errors.append(msg(f"一度に上げられる写真は{limit['max_files']}枚までです（{len(files)}枚選ばれています）。"
                          "分けて上げてください。同じ行事に足すときは「既にある行事に追加する」を選びます。",
                          f"Up to {limit['max_files']} photos can be uploaded at once ({len(files)} chosen)."
                          " Upload them in parts. To add to the same event, choose “Add to an existing event”."))
    too_big = [f.filename for f in files if (f.size or 0) > limit["max_file_bytes"]]
    if too_big:
        mb = limit["max_file_bytes"] // (1024 * 1024)
        errors.append(msg(f"1枚{mb} MBまでです：{'、'.join(too_big)}", f"Each photo must be {mb} MB or less: {', '.join(too_big)}"))
    if not db.get_setting("folder_photos"):
        errors.append(msg("写真の保存先がまだ決まっていません。管理者に連絡してください。",
                          "The photo folder is not set yet. Please contact the administrator."))
    if values.get("publish") not in ("ok", "ng"):
        errors.append(msg("HPに載せてよいかを選んでください。", "Choose whether the photos may be published on the website."))

    event = None
    mode = values.get("mode", "new")
    if mode == "existing":
        with db.connect() as conn:
            event = conn.execute("SELECT * FROM events WHERE id = ?", (values.get("event_id") or 0,)).fetchone()
        if not event:
            errors.append(msg("追加する行事を選んでください。", "Choose the event to add to."))
    else:
        name = values.get("event_name", "").strip()
        start = values.get("start_date", "").strip()
        end = values.get("end_date", "").strip()
        if not name:
            errors.append(msg("「行事・出張の名前」は必須です。", "“Event or trip name” is required."))
        if not start:
            errors.append(msg("「日付（初日）」は必須です。", "“Date (first day)” is required."))
        if start and end and end < start:
            errors.append(msg(f"最終日（{end}）が初日（{start}）より前になっています。", f"The last day ({end}) is before the first day ({start})."))
        if not errors:
            similar = _similar_event(name, start)
            if similar and values.get("confirm_new") != str(similar["id"]):
                errors.append(msg("同じ行事がもう作られているかもしれません。", "The same event may already exist."))
                return _render_form(request, values, errors, similar=similar, status=400)

    if errors:
        return _render_form(request, values, errors, status=400)

    # ボタンを続けて押した2回目は保存しない（写真が二重に上がっていた。2026-10-21）
    token = values.get("form_token", "")
    if not once.claim(token):
        return once.twice_response(request, templates, token, msg("写真のアップロード", "photo upload"))

    if not event:
        folder = db.get_setting("folder_photos")
        sub = "_".join(x for x in [start, name, values.get("place", "").strip()] if x)
        rel = "/".join(nas.safe_name(d, "_") for d in [db.fiscal_year(start), sub])
        with db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO events (name, start_date, end_date, place, folder, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (name, start, end, values.get("place", "").strip(), f"{folder}|{rel}", values["uploader"], db.now()),
            )
            event = conn.execute("SELECT * FROM events WHERE id = ?", (cur.lastrowid,)).fetchone()

    folder, _, rel = event["folder"].partition("|")
    publish = values["publish"] == "ok"
    sub_dirs = nas.split_rel(rel) + [PUBLISH_DIRS[publish]]
    saved, failed = [], []
    for upload in files:
        try:
            saved_rel = nas.save_file(folder, sub_dirs, upload.filename, upload.file)
        except Exception as err:  # 1枚の失敗で全体をエラーにしない
            print(f"写真を保存できません: {err!r}", flush=True)
            failed.append(msg(f"{upload.filename}: ", f"{upload.filename}: ") + from_error(err))
            continue
        saved.append(upload.filename)
        with db.connect() as conn:
            conn.execute(
                """INSERT INTO photos (event_id, uploader, rel_path, original_name, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (event["id"], values["uploader"], f"{folder}|{saved_rel}", upload.filename, db.now()),
            )
    if saved:
        once.finish(token, f"/photos/events/{event['id']}")
    else:
        once.release(token)  # 1枚も保存できなかったら、もう一度送れるように
    return templates.TemplateResponse(request, "photos_done.html", {
        "saved": saved, "failed": failed, "folder_unc": nas.unc_of(folder, "/".join(sub_dirs)),
        "event": event, "publish": publish,
    })


@router.get("/photos/events", response_class=HTMLResponse)
def event_list(request: Request):
    rows = db.events()
    # 年度で絞る（既定は今の年度）。行事が溜まっても見やすいように
    current = db.current_fy()
    years = sorted({y for y in (db.fy_of(e["start_date"]) for e in rows) if y} | {current}, reverse=True)
    fy = request.query_params.get("fy", "")
    fy = int(fy) if fy.isdigit() else current
    return templates.TemplateResponse(request, "photo_events.html", {
        "rows": [e for e in rows if db.fy_of(e["start_date"]) == fy], "fy": fy, "years": years})


@router.get("/photos/events/{event_id}", response_class=HTMLResponse)
def event_detail(request: Request, event_id: int):
    with db.connect() as conn:
        event = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        if not event:
            return HTMLResponse(loc(msg("この行事は見つかりません。", "This event was not found."), request), status_code=404)
        uploads = conn.execute(
            """SELECT uploader, COUNT(*) AS n, MAX(created_at) AS last FROM photos WHERE event_id = ?
               GROUP BY uploader ORDER BY last DESC""", (event_id,)).fetchall()
    return templates.TemplateResponse(request, "photo_event.html", {
        "e": event, "p": event_photos(event), "uploads": uploads, "dirs": PUBLISH_DIRS,
    })
