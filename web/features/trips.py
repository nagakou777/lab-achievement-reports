"""出張（業績とは別の記録）。

    /trips                 … 出張報告の一覧（中止・削除したものは出さない）
    /trips/new             … 発表の無い出張（聴講・打合せなど）を出す
    /trips/{番号}           … 出張の画面（出張報告の中身と、つながった発表）
    /trips/{番号}/edit      … 出張先・日程などを直す
    /trips/{番号}/files     … 出張報告のファイル（Word・PDFなど。形式は問わない）を出す。出張のフォルダに置く（リマインドのリンク先は /trips/{番号}）
    /trips/{番号}/cancel    … 中止になった（一覧・リマインドから外す。取り消せる）
    /trips/{番号}/history   … 修正の履歴（戻すのは管理画面）
    /trips/{番号}/relink    … 出張のフォルダの付け直し（relink.py）

出張報告の本文は、システムの欄ではなく、ファイルで出す。ファイルは各人のフォルダの
出張/<出発日>_<出張先>/ に置く（research_data.ensure_trip_dir）。出したかどうかは、そのフォルダにファイルがあるか（NASを正とする）。
流れ：出発前に出張を登録（業績フォームか /trips/new）→ 帰ってから、出張の画面でファイルを出す。

発表した出張は、業績フォームの「この発表で出張しましたか？」で作る・選ぶ（reports.py の _save_trip_part）。
1つの出張に同じ人の業績を何件でもつなげられる（reports.trip_id）。一人一つの報告（同行者はまとめない）。
  出張の欄を変えたいとき → fields.py の TRIP_FIELDS・TRIP_ONLY_FIELDS
  「どの出張を候補に出すか」を変えたいとき → candidates
"""
import json
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from core import db
from features import documents
from rules import fields
from core import i18n
from core import nas
from features import notify
from core import once
from features import filename_check
from rules import filename_rule
from features import research_data
from core import upload
from rules import validate
from core.web_templates import templates

router = APIRouter()
NOT_FOUND = i18n.msg("この出張は見つかりません。", "This trip was not found.")

# 業績フォームで「この出張に加える」の候補に出す出張：出発日がこの日数より前のものは出さない


# ---------------------------------------------------------------------------
# 読む
# ---------------------------------------------------------------------------

def get(trip_id, include_deleted=False):
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM trips WHERE id = ?" + ("" if include_deleted else " AND deleted_at IS NULL"),
            (trip_id,)).fetchone()


def data_of(trip):
    return json.loads(trip["data"]) if trip else {}


def reports_of(trip_id):
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM reports WHERE trip_id = ? AND deleted_at IS NULL ORDER BY event_date, id",
            (trip_id,)).fetchall()


def view(trip, reports=None):
    """画面・PDF・書き出しで使う、出張1件の形。title は一覧に出す用件（発表の題目か用件）。"""
    d = data_of(trip)
    reports = reports_of(trip["id"]) if reports is None else reports
    return {
        "id": trip["id"], "member_name": trip["member_name"], "d": d, "reports": reports,
        "presented": bool(reports),
        "title": "／".join(r["title"] for r in reports if r["title"]) or d.get("purpose", ""),
        "start": d.get("trip_start", ""), "end": d.get("trip_end", ""),
        "cancelled": bool(trip["cancelled_at"]), "data_dir": trip["data_dir"] if "data_dir" in trip.keys() else "",
        "created_at": trip["created_at"], "updated_at": trip["updated_at"],
        "no_remind": bool(trip["no_remind"]) if "no_remind" in trip.keys() else False,
    }


def trip_words(trip):
    """この出張につながった業績の、学会の語（区分Aの語）。出張報告のファイル名の確認に使う。つながっていなければ空（語は問わない）。"""
    return {c for c in (db.report_code(r) for r in view(trip)["reports"]) if c and c != fields.NO_CODE}


def all_views(member_name=None, include_cancelled=False):
    """出張の一覧（新しい順）。中止したものは、ふつうは出さない。"""
    with db.connect() as conn:
        trips = conn.execute(
            "SELECT * FROM trips WHERE deleted_at IS NULL" + ("" if include_cancelled else " AND cancelled_at IS NULL")
            + (" AND member_name = ?" if member_name else ""), (member_name,) if member_name else ()).fetchall()
        linked = {}
        for r in conn.execute("SELECT * FROM reports WHERE trip_id IS NOT NULL AND deleted_at IS NULL "
                              "ORDER BY event_date, id"):
            linked.setdefault(r["trip_id"], []).append(r)
    views = [view(t, linked.get(t["id"], [])) for t in trips]
    views.sort(key=lambda v: v["start"] or "", reverse=True)
    return views


def trip_choices():
    """業績フォームの「この出張に加える」の候補（人ごと）。JSで、選んだ人・発表日に重なるものだけを出す。"""
    result = {}
    for v in all_views():
        result.setdefault(v["member_name"], []).append(
            {"id": v["id"], "place": v["d"].get("trip_place", ""), "start": v["start"], "end": v["end"]})
    return result


def label(v):
    """候補・業績の画面に出す、出張の短い名前。"""
    period = v["start"] if v["start"] == v["end"] or not v["end"] else f"{v['start']}〜{v['end']}"
    return f"{v['d'].get('trip_place', '')}（{period}）"


# ---------------------------------------------------------------------------
# 書く（業績フォームからも使う）
# ---------------------------------------------------------------------------

def read_form(values, presented):
    """フォームの値から、出張の data と、必須の欄が空のときのエラーを作る。"""
    data, errors = {}, []
    for f in fields.trip_fields(presented):
        value = values.get(f["key"], "").strip()
        data[f["key"]] = value
        if fields.is_required(f, presented) and not value:
            errors.append(i18n.msg(f"「{f['label']}」は必須です。", f"“{i18n.label_en(f['label'])}” is required."))
    return data, errors


def edit_values(trip):
    """「直す」の画面に入れる出張の値。"""
    return dict(data_of(trip))


def duplicate_message(member_name, data):
    """新しい出張を作る前の二重登録の確認：同じ人・同じ出張先・同じ日程の出張が既にあれば（中止したものも含む）、その案内文。無ければ ""。
    （業績フォームの「新しい出張」と /trips/new の両方が使う。取り込みは importer._trip_for が同じ条件でつなぐ）"""
    with db.connect() as conn:
        same = conn.execute(
            """SELECT id, cancelled_at FROM trips WHERE member_name=? AND deleted_at IS NULL
               AND json_extract(data, '$.trip_place')=? AND json_extract(data, '$.trip_start')=?
               AND json_extract(data, '$.trip_end')=?""",
            (member_name, data.get("trip_place", ""), data.get("trip_start", ""), data.get("trip_end", ""))).fetchone()
    if not same:
        return ""
    cancelled = bool(same["cancelled_at"])
    place, start, end = data.get("trip_place", ""), data.get("trip_start", ""), data.get("trip_end", "")
    return i18n.msg(f"同じ出張{'（中止にした出張です。その画面の「中止を取り消す」で戻せます）' if cancelled else ''}"
                    f"（{place}、{start}〜{end}）がすでに登録されています（/trips/{same['id']}）。"
                    "二重にならないよう、業績フォームなら「この出張に加える」を選ぶか、その出張の画面で直してください。",
                    f"The same trip{' (cancelled; use “Undo cancel” on its page to restore it)' if cancelled else ''}"
                    f" ({place}, {start} to {end}) is already registered (/trips/{same['id']})."
                    " To avoid a duplicate, choose “Add to this trip” in the achievement form, or edit it on the trip's page.")


def save(conn, existing, member_name, data, reason=""):
    """出張を作る（existing=None）か直す。直す前の内容は履歴に残す。番号を返す。"""
    now = db.now()
    if existing:
        merged = {**data_of(existing), **data}
        db.save_trip_revision(conn, existing, reason)
        conn.execute("UPDATE trips SET member_name=?, data=?, updated_at=? WHERE id=?",
                     (member_name, json.dumps(merged, ensure_ascii=False), now, existing["id"]))
        return existing["id"]
    return conn.execute(
        "INSERT INTO trips (member_name, data, created_at, updated_at) VALUES (?, ?, ?, ?)",
        (member_name, json.dumps(data, ensure_ascii=False), now, now)).lastrowid


def link_report(conn, report_id, trip_id):
    """業績を出張につなぐ（trip_id=None なら外す）。went_on_trip は trip_id があるかの写し。"""
    conn.execute("UPDATE reports SET trip_id=?, went_on_trip=? WHERE id=?",
                 (trip_id, 1 if trip_id else 0, report_id))


# ---------------------------------------------------------------------------
# 画面
# ---------------------------------------------------------------------------

@router.get("/trips", response_class=HTMLResponse)
def trip_list(request: Request):
    rows = all_views()
    years = sorted({db.fy_of(v["start"]) for v in rows if db.fy_of(v["start"])}, reverse=True)
    fy_param = request.query_params.get("fy", "")
    fy = int(fy_param) if fy_param.isdigit() else None
    shown = [v for v in rows if fy is None or db.fy_of(v["start"]) == fy]
    return templates.TemplateResponse(request, "trips.html", {
        "rows": shown, "years": years, "fy": fy, "member_ids": {m["name"]: m["id"] for m in db.members()},
        "category_names": fields.CATEGORY_NAMES,
    })


def _trip_form_context(values, errors, trip=None, presented=False, reports=()):
    return {
        "values": values, "errors": errors, "trip": trip, "presented": presented, "reports": reports,
        "fields_list": fields.trip_fields(presented),
        "members": db.members(active_only=True) + [
            m for m in db.members(inactive_only=True) if trip and m["name"] == trip["member_name"]],
        "choices": {}, "warnings": [], "warnings_key": "",
    }


@router.get("/trips/new", response_class=HTMLResponse)
def trip_new(request: Request):
    """発表の無い出張（聴講・打合せなど）。発表した出張は業績フォームから出す。"""
    values = {}
    member_id = request.query_params.get("member", "")
    m = db.member(int(member_id)) if member_id.isdigit() else None
    if m:
        values["member_name"] = m["name"]
    return templates.TemplateResponse(request, "trip_form.html", _trip_form_context(values, []))


@router.post("/trips/new", response_class=HTMLResponse)
async def trip_create(request: Request):
    return await _save_trip(request, None)


@router.get("/trips/template.docx")
def trip_template_docx():
    """前の版の雛形のリンク。雛形は資料のページ（NASの資料フォルダ）に置くので、そこへ移す。"""
    return RedirectResponse(documents.LINK, status_code=303)


@router.get("/trips/{trip_id}", response_class=HTMLResponse)
def trip_detail(request: Request, trip_id: int):
    trip = get(trip_id)
    if not trip:
        return HTMLResponse(i18n.loc(i18n.msg("この出張は見つかりません（削除されたか、番号が違います）。",
                                              "This trip was not found (deleted, or the number is wrong)."), request), status_code=404)
    v = view(trip)
    return templates.TemplateResponse(request, "trip_detail.html", {
        "t": v, "trip": trip, "shown": fields.trip_fields(v["presented"]),
        "remind_from": notify.trip_body_remind_from(data_of(trip)),
        "folder": research_data.check_trip_folder(trip["data_dir"]) if trip["data_dir"] else None,
        "can_upload": bool(research_data.root()), "msg": request.query_params.get("msg", ""),
        "name_words": ",".join(sorted(trip_words(trip))),
        "uploaded": request.query_params.get("uploaded", ""),
        "category_names": fields.CATEGORY_NAMES, "revisions": len(db.trip_revisions_of(trip_id)),
        "member_id": next((m["id"] for m in db.members() if m["name"] == trip["member_name"]), None),
    })


@router.get("/trips/{trip_id}/edit", response_class=HTMLResponse)
def trip_edit(request: Request, trip_id: int):
    trip = get(trip_id)
    if not trip:
        return HTMLResponse(i18n.loc(NOT_FOUND, request), status_code=404)
    reports = reports_of(trip_id)
    values = {**edit_values(trip), "member_name": trip["member_name"]}
    return templates.TemplateResponse(request, "trip_form.html", _trip_form_context(values, [], trip, bool(reports), reports))


@router.post("/trips/{trip_id}/edit", response_class=HTMLResponse)
async def trip_update(request: Request, trip_id: int):
    trip = get(trip_id)
    if not trip:
        return HTMLResponse(i18n.loc(NOT_FOUND, request), status_code=404)
    return await _save_trip(request, trip)


async def _save_trip(request, existing, render=None):
    """出張の画面（と、業績フォームの「G：出張のみ」）から保存する。
    render(values, errors, warnings, warnings_key, status) を渡すと、エラーのときはその画面を出す（業績フォーム）。"""
    form = await request.form()
    values = {k: v.replace("\r\n", "\n") for k, v in form.items() if isinstance(v, str)}
    reports = reports_of(existing["id"]) if existing else []
    presented = bool(reports)
    # 発表のある出張の報告者は、発表の報告者と同じ（ここでは変えない）
    member_name = existing["member_name"] if presented else values.get("member_name", "").strip()
    data, errors = read_form(values, presented)
    if not member_name:
        errors.insert(0, i18n.msg("氏名を選んでください。", "Choose your name."))
    if not existing and member_name and not errors and (dup := duplicate_message(member_name, data)):
        errors.append(dup)
    report_data = db.report_data(reports[0]) if reports else {}
    if not errors:
        errors += validate.report_errors(reports[0]["category"] if reports else "", {**report_data, **data}, True)
    context = lambda errs: _trip_form_context(values, errs, existing, presented, reports)
    if errors:
        if render:
            return render(values, errors, [], "", 400)
        return templates.TemplateResponse(request, "trip_form.html", context(errors), status_code=400)
    warnings = validate.report_warnings("", {**report_data, **data}, True)
    if warnings and values.get("confirm_warnings") != validate.warnings_key(warnings):
        if render:
            return render(values, [], warnings, validate.warnings_key(warnings), 400)
        ctx = context([])
        ctx.update(warnings=warnings, warnings_key=validate.warnings_key(warnings))
        return templates.TemplateResponse(request, "trip_form.html", ctx, status_code=400)
    # 開いた後にほかの人が保存していたら一度止める（報告と同じ。もう一度押せば上書き）
    if existing and values.get("loaded_updated_at") and values["loaded_updated_at"] != existing["updated_at"]:
        ctx = context([once.saved_after_open(existing, "この出張報告", "This trip report", input_kept=True)])
        ctx["values"] = {**values, "loaded_updated_at": existing["updated_at"]}
        return templates.TemplateResponse(request, "trip_form.html", ctx, status_code=409)

    token = values.get("form_token", "")
    if not once.claim(token):
        return once.twice_response(request, templates, token, i18n.msg("修正", "edit") if existing else i18n.msg("報告", "report"))
    with db.connect() as conn:
        trip_id = save(conn, existing, member_name, data)
    once.finish(token, f"/trips/{trip_id}")
    if existing:
        db.log("出張報告（ログインなし）", "出張報告を修正", f"出張{trip_id} {member_name}")
    notify.trip_saved(trip_id)
    return RedirectResponse(f"/trips/{trip_id}?saved=1", status_code=303)


@router.post("/trips/{trip_id}/files")
async def trip_files(request: Request, trip_id: int):
    """出張報告のファイル（Word・PDFなど。形式は問わない）を、出張のフォルダに置く。
    同じ名前があれば _2 を付ける（上書きしない）。最初に出したとき、Teamsに「出張報告」を1回送る。"""
    trip = get(trip_id)
    if not trip:
        return HTMLResponse(i18n.loc(NOT_FOUND, request), status_code=404)
    form = await request.form()
    items = [u for u in form.getlist("files") if getattr(u, "filename", "")]

    def back(text="", saved=0):
        text = i18n.loc(text, request)
        query = "&".join(([f"uploaded={saved}"] if saved else []) + ([f"msg={quote(text)}"] if text else []))
        return RedirectResponse(f"/trips/{trip_id}" + (f"?{query}" if query else ""), status_code=303)

    if not items:
        return back(i18n.msg("ファイルを選んでください。", "Choose the files."))
    member = next((m for m in db.members() if m["name"] == trip["member_name"]), None)
    problems = [i18n.msg(f"「{u.filename}」：{r}", f"“{u.filename}”: {i18n.en_of(r)}") for u in items
                if (r := filename_rule.check_file(u.filename, member, filename_check.words(), "trip", words_ok=trip_words(trip)))]
    if problems:
        joined = i18n.msg("；".join(problems), "; ".join(i18n.en_of(p) for p in problems))
        return back(i18n.msg("ファイル名がルールと違うので置きませんでした。", "Not saved because the file names do not follow the rule. ") + joined)
    try:
        data_dir = research_data.ensure_trip_dir(trip, data_of(trip), member)
        if not data_dir:
            return back(i18n.msg("この人の研究データのフォルダがありません（管理画面で保存先を選び、メンバー表に入れてください）。",
                                 "This person has no research data folder (the administrator sets it in the admin pages and the member list)."))
        staged = upload.stage(items)
    except (nas.NasError, upload.UploadError) as err:
        return back(i18n.from_error(err))
    except Exception as err:  # NASにつながらないときも画面は出す
        print(f"出張のフォルダを作れません: {err!r}", flush=True)
        return back(i18n.msg("出張のフォルダを作れませんでした: ", "Could not create the trip folder: ") + i18n.from_error(err))
    folder, rel = research_data.split(data_dir)
    errors, saved = [], 0
    for item in staged:
        try:
            with open(item.path, "rb") as source:
                saved_path = nas.save_file(folder, nas.split_rel(rel), item.original_name, source)
            db.add_stored_file(folder, saved_path, item.original_name, item.size_bytes, "trip_report",
                               uploader_member_id=member["id"] if member else None,
                               target_type="trip", target_id=trip_id, role="report")
            saved += 1
        except Exception as err:  # 1つ失敗しても、ほかのファイルは続ける
            print(f"出張報告のファイルを保存できません: {err!r}", flush=True)
            errors.append(i18n.msg(f"{item.original_name}: ", f"{item.original_name}: ") + i18n.from_error(err))
    upload.cleanup(staged)
    if saved:
        db.log("出張報告（ログインなし）", "出張報告のファイルを出す", f"出張{trip_id} {trip['member_name']} {saved}件")
        notify.trip_saved(trip_id, submitted=True)
    return back(i18n.msg("；".join(errors), "; ".join(i18n.en_of(e) for e in errors)), saved)


@router.post("/trips/{trip_id}/cancel")
async def trip_cancel(request: Request, trip_id: int):
    """中止になった／中止を取り消す。誰でもできる（本人が取り消せるように）。記録と履歴に残る。"""
    trip = get(trip_id)
    if not trip:
        return HTMLResponse(i18n.loc(NOT_FOUND, request), status_code=404)
    undo = (await request.form()).get("undo") == "1"
    with db.connect() as conn:
        db.save_trip_revision(conn, trip, "中止を取り消す前" if undo else "中止にする前")
        conn.execute("UPDATE trips SET cancelled_at=?, updated_at=? WHERE id=?",
                     (None if undo else db.now(), db.now(), trip_id))
    db.log("出張報告（ログインなし）", "出張の中止を取り消す" if undo else "出張を中止にする",
           f"出張{trip_id} {trip['member_name']}")
    return RedirectResponse(f"/trips/{trip_id}", status_code=303)


@router.get("/trips/{trip_id}/history", response_class=HTMLResponse)
def trip_history(request: Request, trip_id: int):
    trip = get(trip_id)
    if not trip:
        return HTMLResponse(i18n.loc(NOT_FOUND, request), status_code=404)
    presented = bool(reports_of(trip_id))
    labels = {f["key"]: f["label"] for f in fields.trip_fields(False)}
    labels.update(member_name="氏名", cancelled="中止")
    content = lambda t: {"member_name": t["member_name"], "cancelled": "中止" if t["cancelled_at"] else "",
                         **data_of(t)}
    newer, entries = content(trip), []
    for rev in db.trip_revisions_of(trip_id):
        old = content(rev)
        keys = [k for k in labels if str(old.get(k) or "") != str(newer.get(k) or "")]
        entries.append({"rev": rev, "changes": [(labels[k], old.get(k) or "", newer.get(k) or "") for k in keys]})
        newer = old
    return templates.TemplateResponse(request, "report_history.html", {
        "heading": f"{data_of(trip).get('trip_place', '')}（{trip['member_name']}）",
        "back_url": f"/trips/{trip_id}", "restore_base": f"/admin/trips/{trip_id}/restore",
        "updated_at": trip["updated_at"], "entries": entries, "presented": presented,
    })
