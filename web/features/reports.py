"""業績の登録・詳細・修正・修正の履歴（/report、/reports/<番号>、/reports/<番号>/edit・history、/report/cite）。

報告の保存の流れは _save_report（新規と修正の共通）に1画面で読める形で書き、各段は下の関数に分けてある。
業績の一覧・CSV・人のページは research.py、出張は trips.py。公開の準備で main.py から分けた（2026-12-06）。
"""
import json

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from rules import authors
from rules import citation
from core import db
from exchange import doi
from rules import fields
from core import files as file_open   # 提出したファイルを開く（開ける種類は files.TYPES。変数の files と分ける）
from rules import filename_rule
from features import filename_check
from core import i18n
from core import nas
from features import notify
from core import once
from features import research
from features import research_data
from features import trips
from core import upload
from rules import validate
from core.i18n import msg, en_of, from_error, label_en
from core.web_templates import templates

router = APIRouter()


# ---------------------------------------------------------------------------
# 業績・出張報告フォーム
# ---------------------------------------------------------------------------

def _author_rows(values):
    """著者などの欄の行：直すときは保存済みのリスト、差し戻しのときは送られてきた欄から。"""
    rows = {}
    for key in ("authors", "inventors", "recipients"):
        saved = values.get(f"{key}_list")
        rows[key] = saved if isinstance(saved, list) else authors.parse_rows(values, key)
    return rows


def _report_form_context(values, errors, report=None, attachments=()):
    author_members, aff_choices = authors.picker_data()
    return {
        "categories": fields.CATEGORIES,
        "fields_by_cat": fields.FIELDS,
        "trip_fields": fields.TRIP_FIELDS,
        "trip_only_code": fields.TRIP_ONLY_CODE,
        "trip_only_fields": fields.TRIP_ONLY_FIELDS + [fields.TRIP_NOTE_FIELD],
        # 「この出張に加える」の候補（人ごとの出張）。JSで、選んだ人・発表日に重なるものだけを出す
        "trip_candidates": trips.trip_choices(),
        "current_trip_id": report["trip_id"] if report and report["trip_id"] else "",
        "common_end_fields": [f for f in fields.COMMON_END_FIELDS if not f.get("cited")],
        "citation_field": next(f for f in fields.COMMON_END_FIELDS if f.get("cited")),
        "cited": fields.CITED,
        "doi_cats": tuple(doi.FILL_KEYS),
        "trip_asked": sorted(fields.TRIP_ASKED),
        "choices": {name: db.choice_values(name) for name in fields.CHOICE_LISTS},
        # 一覧の名前 → 区分Aの語（学会・雑誌の欄。選んだ行の語をフォームが業績に結び付けて送る）
        "choice_code_of": {name: dict(db.choice_codes(name)) for name in fields.CHOICE_CODES},
        # 氏名の選択肢は在籍中の人。修正のときは、報告者が修了・卒業していても選べるように足す
        # （足さないと、修了した人の報告は氏名が空になって直せない。2025年度の試験データで分かった）
        "members": db.members(active_only=True) + [
            m for m in db.members(inactive_only=True) if report and m["name"] == report["member_name"]],
        "values": values,
        "errors": errors,
        "report": report,
        "attachments": attachments,
        "author_rows": _author_rows(values),
        "author_members": author_members,
        "aff_choices": aff_choices,
        "warnings": [],
        "warnings_key": "",
        "reupload_keys": [],
        "trip_end_after": fields.TRIP_END_AFTER_DAYS,
        "auto_cite": "",
        "award_source": _award_source(values.get("award_for", "")) if values.get("category") == "E" else None,
        # 論文・発表のフォームの中の受賞の欄（出張と同じ形）
        "award_inline_fields": fields.AWARD_INLINE_FIELDS,
        "award_cats": sorted(fields.AWARD_SOURCES),
        "awards_linked": db.awards_of(report["id"]) if report and report["category"] in fields.AWARD_SOURCES else [],
    }


def _drop_ja_paper_fields(category, data):
    """英語版HP用の欄（fields.py の ja_paper）は、日本語で書いた論文誌の論文のときだけ保存する。"""
    if citation.needs_english(category, data):
        return
    for f in fields.FIELDS.get(category, []):
        if f.get("ja_paper"):
            data.pop(f["key"], None)


@router.get("/report", response_class=HTMLResponse)
def report_new(request: Request):
    # /report?category=B のように、種類を選んだ状態で開ける（発表の無い出張は /trips/new）
    # ?member=<番号> で報告者を選んだ状態で開ける（Teamsのリマインドのリンク）
    category = request.query_params.get("category", "")
    values = {"category": category} if category in fields.CATEGORY_NAMES or category == fields.TRIP_ONLY_CODE else {}
    values["got_award"] = "no"
    member_id = request.query_params.get("member", "")
    m = db.member(int(member_id)) if member_id.isdigit() else None
    if m:
        values["member_name"] = m["name"]
    # ?award_for=<報告の番号>：その論文・発表の受賞として、元の報告の内容を入れた受賞（E）のフォームを開く
    source = _award_source(request.query_params.get("award_for", ""))
    if source:
        existing_url = _existing_award_url(source["id"])
        if existing_url:  # すでに受賞がつながっている発表は、新しく作らず、登録済みの受賞へ案内する（2026-11-19）
            return RedirectResponse(existing_url, status_code=303)
        values.update(_award_prefill(source))
    return templates.TemplateResponse(request, "report_form.html", _report_form_context(values, []))


# ---------------------------------------------------------------------------
# 受賞を元の論文・発表につなぐ（2026-10-30 試した人の意見）
#   受賞は別の記録（E）のまま、data の award_for に元の報告の番号を持つ。研究室誌・HPの受賞の一覧は今までどおりEから作る。
#   元の報告の画面に「この発表の受賞を登録」と、つながった受賞の一覧を出す（report_detail）。
#   受賞のフォームに入れる中身を変えたいときは _award_prefill
# ---------------------------------------------------------------------------

def _award_source(report_id):
    """受賞の対象にできる報告（論文・発表）。番号が違う・消した・種類が違うときは None。"""
    row = _report_row(int(report_id)) if str(report_id).isdigit() else None
    return row if row and row["category"] in fields.AWARD_SOURCES else None


def _award_prefill(source):
    d = db.report_data(source)
    return {
        "category": "E", "award_for": str(source["id"]), "member_name": source["member_name"],
        # 著者をそのまま受賞者に（所属は受賞者の欄に無いので外す）
        "recipients_list": [{"member": a.get("member"), "name": a.get("name", ""), "aff": ""}
                            for a in d.get("authors_list") or []],
        "recipients_lang": d.get("authors_lang", "ja"),
        "award_title": source["title"] or "",
        "award_org": d.get("conference") or d.get("event") or d.get("journal") or "",
    }


def _inline_award_values(row):
    """直すときの受賞の欄：つながった受賞が1つだけなら、その中身。無ければ「受賞していない」。
    2つ以上なら欄を出さない（それぞれの受賞の画面で直す。report_form.html）。"""
    awards = db.awards_of(row["id"]) if row["category"] in fields.AWARD_SOURCES else []
    if len(awards) != 1:
        return {"got_award": "no"} if not awards else {}
    d = db.report_data(awards[0])
    return {"got_award": "yes", "award_name": d.get("award_name", ""), "awarded_on": d.get("awarded_on", ""),
            "award_comment": d.get("award_comment", ""),
            # 受賞の画面で受賞者を直したもの（award_who が無い）は、ここでは受賞者を変えない
            "award_who": d.get("award_who", ""), "award_who_custom": "" if d.get("award_who") else "1"}


def _read_inline_award(values, category, existing):
    """フォームの受賞の欄を読む。(受賞の値 or None（受賞していない・欄が無い）, エラー)"""
    if category not in fields.AWARD_SOURCES or values.get("got_award") != "yes":
        return None, []
    if existing and len(db.awards_of(existing["id"])) > 1:
        return None, []
    part, errors = {}, []
    custom = values.get("award_who_custom") == "1"
    for f in fields.AWARD_INLINE_FIELDS:
        part[f["key"]] = values.get(f["key"], "").strip()
        if f["required"] and not part[f["key"]] and not (custom and f["key"] == "award_who"):
            errors.append(msg(f"受賞の「{f['label']}」は必須です。", f"Award: “{label_en(f['label'])}” is required."))
    if part["award_who"] and part["award_who"] not in fields.AWARD_WHO:
        errors.append(msg("受賞の「受賞者」を選び直してください。", "Choose the award recipients again."))
    return part, errors


def _award_recipients(who, member_name, data):
    """受賞者の行：著者全員（所属は外す）か、報告者だけ。"""
    if who == "報告者だけ":
        m = research.member_by_name(member_name)
        return [{"member": m["id"] if m else None, "name": member_name, "aff": ""}], "ja"
    return ([{"member": a.get("member"), "name": a.get("name", ""), "aff": ""} for a in data.get("authors_list") or []],
            data.get("authors_lang", "ja"))


def _save_inline_award(conn, report_id, member_name, data, part):
    """フォームの中で入れた受賞を、受賞（E）の記録として作る・直す。画面に出すお知らせ（なければ空）を返す。"""
    awards = db.awards_of(report_id, conn)
    if part is None:
        if len(awards) == 1:  # 「受賞していない」にしても、受賞の記録は消さない（消すのは管理画面）
            return msg("つながった受賞の記録は残しています。間違いなら、受賞の画面から管理者に削除を頼んでください"
                       f"（/reports/{awards[0]['id']}）。",
                       "The linked award record is kept. If it is wrong, ask the administrator to delete it from the award page"
                       f" (/reports/{awards[0]['id']}).")
        return ""
    old = db.report_data(awards[0]) if awards else {}
    award = {**old, "award_title": data.get("title") or old.get("award_title", ""),
             "award_org": data.get("conference") or data.get("event") or data.get("journal") or old.get("award_org", ""),
             "award_name": part["award_name"], "awarded_on": part["awarded_on"],
             "award_comment": part["award_comment"], "award_for": str(report_id)}
    if part["award_who"]:  # 受賞の画面で受賞者を直したものは、選び直したときだけ作り直す
        rows, lang = _award_recipients(part["award_who"], member_name, data)
        award["recipients"], _ = authors.build_line(rows, lang, False)
        award["recipients_list"], award["recipients_lang"], award["award_who"] = authors.to_saved(rows), lang, part["award_who"]
    now = db.now()
    if awards:
        db.save_revision(conn, awards[0])
        conn.execute("UPDATE reports SET member_name=?, title=?, event_date=?, data=?, updated_at=? WHERE id=?",
                     (member_name, award["award_title"], award["awarded_on"], _json(award), now, awards[0]["id"]))
    else:
        conn.execute(
            """INSERT INTO reports (member_name, category, went_on_trip, title, event_date, data, created_at, updated_at)
               VALUES (?, 'E', 0, ?, ?, ?, ?, ?)""",
            (member_name, award["award_title"], award["awarded_on"], _json(award), now, now))
    return ""


def _existing_award_url(source_id):
    """この発表につながった受賞が既にあるとき、案内する先：1件ならその編集画面、2件以上なら発表の画面（受賞の一覧がある）。無ければ ""。
    受賞を「新しく登録」する入口（報告の画面のボタン・/report?award_for=・POST）は、すべてこれで二重登録を防ぐ。"""
    awards = db.awards_of(source_id)
    if not awards:
        return ""
    return f"/reports/{awards[0]['id']}/edit" if len(awards) == 1 else f"/reports/{source_id}"


@router.post("/report", response_class=HTMLResponse)
async def report_submit(request: Request):
    # 種類「G：出張のみ」は、業績ではなく発表の無い出張として保存する（入口だけ業績フォームと同じ。2026-10-26）
    if (await request.form()).get("category") == fields.TRIP_ONLY_CODE:
        def render(values, errors, warnings, warnings_key, status):
            context = _report_form_context(values, errors)
            context.update(warnings=warnings, warnings_key=warnings_key)
            return templates.TemplateResponse(request, "report_form.html", context, status_code=status)
        return await trips._save_trip(request, None, render)
    return await _save_report(request, None)


# ---------------------------------------------------------------------------
# 報告の閲覧・修正（ログインなし。削除だけは管理画面）
# ---------------------------------------------------------------------------

def _report_row(report_id):
    return db.report(report_id)


@router.get("/reports/{report_id}", response_class=HTMLResponse)
def report_detail(request: Request, report_id: int):
    row = _report_row(report_id)
    if not row:
        return HTMLResponse(i18n.loc(REPORT_NOT_FOUND, request), status_code=404)
    files = []
    for a in db.attachments_of(report_id):
        folder, _, rel = a["rel_path"].partition("|")
        files.append({"label": a["field_key"], "name": file_open.base_name(rel), "original": a["original_name"],
                      "unc": nas.unc_of(folder, rel), "stored": rel,
                      **file_open.file_urls({"id": a["file_id"], "rel_path": rel}, request)})
    return templates.TemplateResponse(request, "report_detail.html", {
        "folder": research_data.check_folder(row["data_dir"]) if row["data_dir"] else None,
        "row": row, "data": db.report_data(row), "files": files,
        "shown": fields.all_fields(row["category"]),
        "category_name": fields.CATEGORY_NAMES.get(row["category"], row["category"]),
        "affil": citation.affiliation_note,
        "reporter": research.member_by_name(row["member_name"]),
        "member_links": {m["id"]: m["name"] for m in db.members()},
        "trip": trips.view(trips.get(row["trip_id"])) if row["trip_id"] and trips.get(row["trip_id"]) else None,
        "cite": research.cite_text(row, db.report_data(row)) if row["category"] in research.CITED else "",
        "cite_overridden": bool((db.report_data(row).get("citation_override") or "").strip()),
        "cite_en": _cite_en(row) if citation.needs_english(row["category"], db.report_data(row)) else "",
        "needs_english": citation.needs_english(row["category"], db.report_data(row)),
        "revisions": len(db.revisions_of(report_id)),
        "pages_missing": fields.pages_missing(row["category"], db.report_data(row)),
        "remind_from": _pages_remind_from(row),
        "can_add_award": row["category"] in fields.AWARD_SOURCES,
        "awards": db.awards_of(report_id) if row["category"] in fields.AWARD_SOURCES else [],
        "award_url": _existing_award_url(report_id) if row["category"] in fields.AWARD_SOURCES else "",
        "award_source": _award_source(db.report_data(row).get("award_for", "")) if row["category"] == "E" else None,
    })


def _pages_remind_from(row):
    """ページ未記入をリマインドに載せ始める日（報告の画面に出す）。A・B 以外は ""。
    取り込んだ過去の業績・修了した人の分は、リマインドに載らないので "-"。"""
    if row["category"] not in fields.PAGES_LATER_KEYS:
        return ""
    with db.connect() as conn:
        imported = conn.execute("SELECT 1 FROM import_rows WHERE report_id = ?", (row["id"],)).fetchone()
        if imported or row["member_name"] not in {m["name"] for m in db.members(active_only=True)}:
            return "-"
        return notify.pages_remind_from(conn, row, db.report_data(row))


@router.get("/reports/{report_id}/history", response_class=HTMLResponse)
def report_history(request: Request, report_id: int):
    """修正の履歴：直す前の内容を新しい順に。それぞれ、次の内容で何が変わったか（前→後）を出す。
    戻すのは管理画面（/admin/reports/{番号}/restore/{履歴の番号}、管理者のログインが要る）。"""
    row = _report_row(report_id)
    if not row:
        return HTMLResponse(i18n.loc(REPORT_NOT_FOUND, request), status_code=404)
    newer = _content(row)
    entries = []
    for rev in db.revisions_of(report_id):
        old = _content(rev)
        keys = _changed_keys(old, newer, row["category"])
        entries.append({"rev": rev, "changes": [(label, _shown(old.get(k)), _shown(newer.get(k))) for k, label in keys]})
        newer = old
    return templates.TemplateResponse(request, "report_history.html", {
        "heading": f"{row['title'] or '（題目なし）'}（{row['member_name']}）", "back_url": f"/reports/{report_id}",
        "restore_base": f"/admin/reports/{report_id}/restore", "updated_at": row["updated_at"], "entries": entries})


def _content(r):
    """reports・report_revisions の行を、比べやすい1つの辞書にする。"""
    return {"member_name": r["member_name"], "category": fields.CATEGORY_NAMES.get(r["category"], r["category"]),
            "went_on_trip": "はい" if r["went_on_trip"] else "いいえ", **db.report_data(r)}


def _shown(value):
    if isinstance(value, list):
        return "、".join(a.get("name", "") if isinstance(a, dict) else str(a) for a in value)
    return "" if value is None else str(value)


def _cite_en(row):
    d = db.report_data(row)
    return citation.cite_en(row["category"], d, authors.english_line(d)[0]) or ""


@router.get("/reports/{report_id}/edit", response_class=HTMLResponse)
def report_edit(request: Request, report_id: int):
    row = _report_row(report_id)
    if not row:
        return HTMLResponse(i18n.loc(REPORT_NOT_FOUND, request), status_code=404)
    values = db.report_data(row)
    trip = trips.get(row["trip_id"]) if row["trip_id"] else None
    if trip:  # つながった出張の欄（出張先・日程・本文）は、この画面でも直せる
        values.update({k: v for k, v in trips.edit_values(trip).items() if k in fields.TRIP_KEYS})
    values.update(member_name=row["member_name"], category=row["category"],
                  went_on_trip="yes" if trip else "no", trip_choice=str(trip["id"]) if trip else "new")
    values.update(_inline_award_values(row))
    context = _report_form_context(values, [], row, db.attachments_of(row["id"]))
    if row["category"] in fields.CITED:
        context["auto_cite"] = citation.auto_cite(row["category"], db.report_data(row), annual=True)
    return templates.TemplateResponse(request, "report_form.html", context)


@router.post("/reports/{report_id}/edit", response_class=HTMLResponse)
async def report_update(request: Request, report_id: int):
    row = _report_row(report_id)
    if not row:
        return HTMLResponse(i18n.loc(REPORT_NOT_FOUND, request), status_code=404)
    return await _save_report(request, row)


def _put_authors(values, f, data):
    """著者などの欄を読み、引用文用の1行・行・言語（・所属の注記）を data に入れる。読んだ行を返す。"""
    key = f["key"]
    rows = authors.parse_rows(values, key)
    if f.get("affil") is not True:
        for r in rows:
            r["aff"] = ""
    if not f.get("corr"):
        for r in rows:
            r.pop("corr", None)
    lang = values.get(f"{key}_lang") if values.get(f"{key}_lang") in ("ja", "en") else f.get("lang", "ja")
    data[key], note = authors.build_line(rows, lang, f.get("affil"))
    data[f"{key}_list"], data[f"{key}_lang"] = authors.to_saved(rows), lang
    if f.get("affil"):
        data["authors_note"] = note
    return rows


def _value_of(values, f):
    """ファイル・著者以外の欄の値。一覧から選ぶ欄で「一覧にない」なら、下に書いた名前。"""
    value = values.get(f["key"], "").strip()
    if f["type"] == "select" and value == "__other__":
        value = values.get(f"{f['key']}_other", "").strip()
    if f["type"] != "textarea":  # 1行の欄（題目など）。貼り付けで入った改行は空白にする
        value = fields.one_line(value)
    return value


def _put_code(values, f, data, value):
    """一覧から選ぶ欄（会議名・雑誌名）に、一覧の行の区分Aの語を <欄>_code として結び付ける。
    フォームが送ってくる <欄>_code（一覧から選んだ行の語。JSが入れる）が、一覧にある語のときだけ採る。
    送ってこなかった・一覧にない語のときは、名前が一覧の行に当たるか調べる。当たらなければ結び付けない（空。あとで管理画面で選ぶ）。
    古い結び付けが残らないよう、決まらなければ消す。"""
    list_name = f.get("choices")
    if f["type"] != "select" or list_name not in fields.CHOICE_CODES:
        return
    key = f"{f['key']}_code"
    posted = (values.get(key) or "").strip()
    words = {w["word"] for w in db.category_a_words()}
    # 「一覧にない」（-）と決めた業績は、直しても決定を保つ（隠し欄に - が入って届く。一覧から選び直せば JS が語に替える）
    code = posted if posted in words or posted == fields.NO_CODE else db.category_a_word_for(value, fields.CHOICE_CODES[list_name][1])
    if code:
        data[key] = code
    else:
        data.pop(key, None)


_NO_ROOT_ERROR = msg("研究データのフォルダがまだ決まっていないため、ファイルをアップロードできません。リンクを貼るか、管理者に連絡してください。",
                     "Files cannot be uploaded because the research data folder is not set yet. Paste a link, or contact the administrator.")
REPORT_NOT_FOUND = msg("この報告は見つかりません（削除されたか、番号が違います）。", "This report was not found (deleted, or the number is wrong).")



def _precheck_response(request, values, errors, warnings, existing):
    """提出前の確認（static/precheck.js が、送る前に同じ内容を precheck=1 で送ってくる）。保存はしない。
    エラー・警告・「開いた後に保存されていた」を JSON で返す。画面を作り直さないので、選んだファイルが消えない。
    ファイルの中身は送ってこない（precheck_files=1 は、ファイルを選んでいるという印だけ）。"""
    errors = list(errors)
    if values.get("precheck_files") == "1" and not research_data.root():
        errors.append(_NO_ROOT_ERROR)
    out = {"errors": i18n.loc_all(errors, request), "warnings": [] if errors else i18n.loc_all(warnings, request),
           "warnings_key": "" if errors else validate.warnings_key(warnings)}
    if not errors and existing and values.get("loaded_updated_at") and values["loaded_updated_at"] != existing["updated_at"]:
        out["errors"] = [i18n.loc(once.saved_after_open(existing), request)]
        out["loaded_updated_at"] = existing["updated_at"]
    return JSONResponse(out)


@router.post("/report/cite")
async def report_cite(request: Request):
    """フォームの「引用文」の箱：入力中の内容から、研究室誌・HPに載る引用文を作って返す（保存はしない）。"""
    form = await request.form()
    values = {k: v for k, v in form.items() if isinstance(v, str)}
    category = values.get("category", "")
    if category not in fields.CITED:
        return {"cite": "", "cite_en": "", "needs_english": False}
    data = {}
    for f in fields.FIELDS.get(category, []):
        if f["type"] == "authors":
            _put_authors(values, f, data)
        elif f["type"] != "file":
            data[f["key"]] = _value_of(values, f)
    validate.fill_year(data)
    needs_english = citation.needs_english(category, data)
    cite_en = citation.cite_en(category, data, authors.english_line(data)[0]) if needs_english else ""
    return {"cite": citation.auto_cite(category, data, annual=True), "cite_en": cite_en or "",
            "needs_english": needs_english}


# ---------------------------------------------------------------------------
# 業績の報告を保存する（新規と修正の共通）。流れは _save_report に1画面で読める形で書き、各段は下の関数。
#   種類・氏名の確かめ … _basic_errors　　設問ごとの読み取り … _read_fields　　中身の確かめ … validate.py
#   DBへの書き方 … _write_report　　NASのフォルダと添付 … _place_attachments
#   保存した後の画面の知らせ … _done_notices　　入力を残してフォームを出し直す … _form_again
# ---------------------------------------------------------------------------

async def _save_report(request, existing):
    form = await request.form()
    # ブラウザは複数行の欄の改行を \r\n で送るので \n にそろえる（何も直さずに出し直しても中身が変わらないように）
    values = {k: v.replace("\r\n", "\n") for k, v in form.items() if isinstance(v, str)}
    member_name = values.get("member_name", "").strip()
    category = values.get("category", "")
    went_on_trip = category in fields.TRIP_ASKED and values.get("went_on_trip") == "yes"
    if category == "E" and not existing:  # 同じ発表の受賞が既にあれば、新しく作らず登録済みの受賞へ（サーバー側の二重登録防止）
        source = _award_source(values.get("award_for", ""))
        existing_url = _existing_award_url(source["id"]) if source else ""
        if existing_url:
            return RedirectResponse(existing_url, status_code=303)

    errors = _basic_errors(values, member_name, category, existing)
    data, uploads = {}, []  # uploads は (設問のキー, UploadFile)
    if not errors:
        data, uploads, errors = _read_fields(form, values, category)
    errors += _check_upload_names(category, member_name, data, uploads)
    _drop_ja_paper_fields(category, data)
    if category == "E" and not _award_source(data.get("award_for", "")):
        data.pop("award_for", None)
    trip_part, trip_errors = _read_trip_part(values, went_on_trip, member_name, existing) if not errors else ({}, [])
    errors += trip_errors
    award_part, award_errors = _read_inline_award(values, category, existing) if not errors else (None, [])
    errors += award_errors

    warnings = []
    if not errors:
        validate.fill_year(data)  # 講演会名などの「[西暦]」を、会期・発表日の年で埋めてから保存する
        checked = {**data, **trip_part.get("check", {})}  # 出張の日程は、発表日・会期と合わせて確かめる（選んだ既存の出張も）
        errors += validate.report_errors(category, checked, went_on_trip)
        # 警告：まちがいとは限らないもの。内容を確かめたことにチェックを入れれば出せる。
        # 警告の中身が変わったら（内容を直したら）、もう一度確かめてもらう。
        if not errors:
            warnings = validate.report_warnings(category, checked, went_on_trip, existing["id"] if existing else None, member_name)
    if values.get("precheck") == "1":
        return _precheck_response(request, values, errors, warnings, existing)
    if warnings and values.get("confirm_warnings") != validate.warnings_key(warnings):
        return _form_again(request, values, [], existing, uploads, 400,
                           warnings=warnings, warnings_key=validate.warnings_key(warnings))
    if uploads and not research_data.root():
        errors.append(_NO_ROOT_ERROR)
    if errors:
        return _form_again(request, values, errors, existing, uploads, 400)

    # 開いた後に、ほかの人（別のタブ）が同じ報告を保存していたら、黙って上書きせずに一度止める。
    # 入力はそのまま残し、開いた時刻を今の内容に合わせるので、もう一度「保存」を押せば上書きできる（前の内容は履歴に残る）
    if existing and values.get("loaded_updated_at") and values["loaded_updated_at"] != existing["updated_at"]:
        return _form_again(request, {**values, "loaded_updated_at": existing["updated_at"]},
                           [once.saved_after_open(existing, input_kept=True)], existing, uploads, 409)

    token = values.get("form_token", "")
    if not once.claim(token):  # ボタンを続けて押した2回目
        return once.twice_response(request, templates, token, msg("修正", "edit") if existing else msg("報告", "report"))
    report_id, award_notice = _write_report(existing, member_name, category, went_on_trip, data, trip_part, award_part)
    once.finish(token, f"/reports/{report_id}")
    if existing:
        changed = _changed_labels(existing, member_name, category, went_on_trip, data)
        db.log("報告フォーム（ログインなし）", "報告を修正",
               f"id={report_id} {member_name}「{data.get(fields.TITLE_KEY[category], '')}」 "
               f"変えた欄: {'、'.join(changed) or 'なし'}")

    data_dir, upload_errors = _place_attachments(report_id, data, member_name, uploads)
    notify.report_saved(report_id)
    trip = trips.get(_report_row(report_id)["trip_id"]) if went_on_trip else None
    return templates.TemplateResponse(request, "report_done.html", {
        "detail_url": str(request.url_for("report_detail", report_id=report_id)),
        "folder_unc": research_data.unc(data_dir) if data_dir else "",
        "trip": trips.view(trip) if trip else None, "report_id": report_id,
        "notices": _done_notices(existing, member_name, award_notice),
        "updated": bool(existing),
        "can_add_award": category in fields.AWARD_SOURCES,
        "award_url": _existing_award_url(report_id) if category in fields.AWARD_SOURCES else "",
        "upload_errors": upload_errors,
    })


def _basic_errors(values, member_name, category, existing):
    """氏名・種類・出張したか。ここで止まったら、設問は読まない。"""
    errors = []
    if not member_name:
        errors.append(msg("氏名を選んでください。", "Choose your name."))
    if category not in fields.CATEGORY_NAMES:
        errors.append(msg("業績の種類を選んでください。", "Choose the type of achievement."))
    elif existing and (research_data.report_storage_group(existing["category"])
                       != research_data.report_storage_group(category)):
        errors.append(msg("保存先のフォルダが変わる種類変更はできません。"
                          "新しい報告として登録するか、管理者に相談してください。",
                          "The type cannot be changed to one stored in a different folder."
                          " Submit it as a new report, or ask the administrator."))
    if category in fields.TRIP_ASKED and values.get("went_on_trip") not in ("yes", "no"):
        errors.append(msg("この発表で出張したかどうかを選んでください。", "Choose whether you travelled for this presentation."))
    return errors


def _read_fields(form, values, category):
    """種類ごとの設問を読む。(data, 上げたファイル [(設問のキー, UploadFile)], エラー)"""
    data, uploads, errors = {}, [], []
    for f in fields.all_fields(category):
        key = f["key"]
        if f["type"] == "file":
            data[f"{key}_link"] = values.get(f"{key}_link", "").strip()
            item = form.get(f"{key}_file")
            if item is not None and not isinstance(item, str) and item.filename:
                uploads.append((key, item))
            continue
        if f["type"] == "authors":
            rows = _put_authors(values, f, data)
            errors += authors.row_errors(rows, f["label"])
            continue
        value = data[key] = _value_of(values, f)
        _put_code(values, f, data, value)
        if f["required"] and not value:
            errors.append(msg(f"「{f['label']}」は必須です。", f"“{label_en(f['label'])}” is required."))
    return data, uploads, errors


def _form_again(request, values, errors, existing, uploads, status, **extra):
    """入力を残したまま、報告フォームをもう一度出す（ファイルはブラウザに残らないので、選び直してもらう）。"""
    context = _report_form_context(values, errors, existing, db.attachments_of(existing["id"]) if existing else ())
    context.update(reupload=bool(uploads), reupload_keys=[k for k, _ in uploads], **extra)
    return templates.TemplateResponse(request, "report_form.html", context, status_code=status)


def _write_report(existing, member_name, category, went_on_trip, data, trip_part, award_part):
    """報告をDBに書く（出張・受賞も同じ取引で）。(report_id, 受賞の知らせ)"""
    title = data.get(fields.TITLE_KEY[category], "")
    event_date = data.get(fields.DATE_KEY[category], "")
    now = db.now()
    with db.connect() as conn:
        if existing:
            report_id = existing["id"]
            db.save_revision(conn, existing)  # 直す前の内容を残す（誰でも直せるので、戻せるように）
            conn.execute(
                """UPDATE reports SET member_name=?, category=?, went_on_trip=?, title=?, event_date=?,
                   data=?, updated_at=? WHERE id=?""",
                (member_name, category, int(went_on_trip), title, event_date, _json(data), now, report_id),
            )
        else:
            report_id = conn.execute(
                """INSERT INTO reports (member_name, category, went_on_trip, title, event_date,
                   data, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (member_name, category, int(went_on_trip), title, event_date, _json(data), now, now),
            ).lastrowid
        trips.link_report(conn, report_id, _save_trip_part(conn, trip_part, member_name))
        award_notice = _save_inline_award(conn, report_id, member_name, data, award_part)
    return report_id, award_notice


def _place_attachments(report_id, data, member_name, uploads):
    """業績のデータを置くフォルダ（報告者の研究データのフォルダの中）を作り、上げたファイルを置く。
    報告はもう保存してあるので、NASの失敗は画面をエラーにせず知らせるだけ。(フォルダ, 知らせ)"""
    data_dir, errors = "", []
    if research_data.root():
        try:
            data_dir = research_data.ensure_report_dir(_report_row(report_id), data, research.member_by_name(member_name))
        except Exception as err:
            print(f"業績のフォルダを作れません: {err!r}", flush=True)
            errors.append(msg("データを置くフォルダを作れませんでした: ", "Could not create the data folder: ") + from_error(err))
    if data_dir:
        errors += _save_attachments(report_id, data_dir, uploads)
    elif uploads:
        if not errors:
            errors.append(msg("この種類の報告・この人には、データを置くフォルダがありません。",
                              "There is no data folder for this type of report or this person."))
        errors += [msg(f"{u.filename}: 保存先がありません", f"{u.filename}: no place to save") for _, u in uploads]
    return data_dir, errors


def _done_notices(existing, member_name, award_notice):
    """保存した後の画面に出す知らせ。"""
    notices = [award_notice] if award_notice else []
    # 業績のフォルダは一度作ると動かさない（NASの移動は人が行う）。報告者を直したら、移し方を知らせる
    if existing and existing["member_name"] != member_name and existing["data_dir"]:
        old_dir = research_data.unc(existing["data_dir"])
        notices.append(msg(f"業績のフォルダは、前の報告者（{existing['member_name']}）の研究データの中のままです"
                           f"（{old_dir}）。{member_name} のフォルダへ移すときは、"
                           "エクスプローラーで移してから、報告の画面の「今の場所を選ぶ」で付け直してください"
                           "（移すまでは、上げたファイルも前のフォルダに入ります）。",
                           f"The achievement folder stays in the previous reporter's ({existing['member_name']}) research data ({old_dir})."
                           f" To move it to {member_name}'s folder, move it in Explorer, then relink it with “Choose the current location”"
                           " on the report page (until then, uploaded files also go to the old folder)."))
    return notices


# ---------------------------------------------------------------------------
# 業績フォームの出張の部分（出張は trips の別の記録）
#   trip_choice = "new"     … 新しい出張（フォームの出張の欄から作る）
#   trip_choice = <番号>    … その出張につなぐ。今つながっている出張なら、フォームの出張の欄で直す
#   出張しなかった         … つながりを外す（出張の記録は残る）
# 候補の出し方を変えたいときは trips.trip_choices と static/report.js の trip 候補の部分
# ---------------------------------------------------------------------------

def _read_trip_part(values, went_on_trip, member_name, existing):
    """フォームの出張の部分を読む。({"trip": 既存の出張, "data": 出張の欄の値 or None, "check": 確かめる値}, エラー)"""
    if not went_on_trip:
        return {}, []
    choice = values.get("trip_choice") or "new"
    if choice == "new":
        data, errors = trips.read_form(values, presented=True)
        if not errors and (dup := trips.duplicate_message(member_name, data)):  # 同じ出張を二重に作らない
            errors.append(dup)
        return {"trip": None, "data": data, "check": data}, errors
    trip = trips.get(int(choice)) if choice.isdigit() else None
    if not trip or trip["cancelled_at"] or trip["member_name"] != member_name:
        return {}, [msg("選んだ出張が見つかりません（中止にした・報告者が違う、など）。「新しい出張」を選ぶか、選び直してください。",
                        "The chosen trip was not found (cancelled, a different reporter, etc.). Choose “New trip” or choose again.")]
    if existing and existing["trip_id"] == trip["id"]:  # 今つながっている出張は、ここで直せる
        data, errors = trips.read_form(values, presented=True)
        return {"trip": trip, "data": data, "check": data}, errors
    return {"trip": trip, "data": None, "check": trips.data_of(trip)}, []


def _save_trip_part(conn, part, member_name):
    """出張を作る・直す（必要なら）。つなぐ出張の番号を返す（出張しなかったら None）。"""
    if not part:
        return None
    if part["data"] is None:
        return part["trip"]["id"]
    return trips.save(conn, part["trip"], member_name, part["data"])


def _changed_labels(old_row, member_name, category, went_on_trip, data):
    """直したときに、値が変わった欄の名前（記録に残す・修正の履歴に出す）。"""
    return diff_labels(
        {"member_name": old_row["member_name"], "category": old_row["category"],
         "went_on_trip": bool(old_row["went_on_trip"]), **db.report_data(old_row)},
        {"member_name": member_name, "category": category, "went_on_trip": went_on_trip, **data},
        category)


def diff_labels(old, new, category):
    """2つの内容（基本の欄＋設問の値）で、値が違う欄の名前。"""
    return [label for _, label in _changed_keys(old, new, category)]


def _changed_keys(old, new, category):
    """値が違う欄の (キー, 欄の名前)。フォームの並び順。著者などは表示用の1行（authors など）で比べる。"""
    labels = {"member_name": "氏名", "category": "種類", "went_on_trip": "出張したか",
              }
    for f in fields.all_fields(category) + fields.TRIP_FIELDS:
        labels.setdefault(f["key"], f["label"])
        if f["type"] == "file":
            labels.setdefault(f"{f['key']}_link", f["label"] + "（リンク）")
        if f["type"] == "select" and f.get("choices") in fields.CHOICE_CODES:
            labels.setdefault(f"{f['key']}_code", f["label"] + "（区分Aの語）")
    order = list(labels)
    keys = [k for k in set(old) | set(new)
            if not k.endswith(("_list", "_lang")) and k != "authors_note"
            and _shown(old.get(k)) != _shown(new.get(k))]
    keys.sort(key=lambda k: order.index(k) if k in order else len(order))
    return [(k, labels.get(k, k)) for k in keys]


def _check_upload_names(category, member_name, data, uploads):
    """業績に添付するファイルの名前を、ファイル名規則で確かめる（種類 A・B・C・I のみ。2026-12-04）。
    学会・雑誌を一覧から選んでいれば、その語に合うか（「一覧にない」「未決定」なら語は問わない）。"""
    if not uploads:
        return []
    code = data.get("journal_code" if category == "A" else "conference_code", "")
    member, words = research.member_by_name(member_name), filename_check.words()
    errors = []
    for key, item in uploads:
        reason = filename_rule.check_file(item.filename, member, words, "report", word="" if code == fields.NO_CODE else code,
                                          field=key, category=category)
        if reason:
            errors.append(msg(f"ファイル名「{item.filename}」：{reason}", f"File name “{item.filename}”: {en_of(reason)}"))
    return errors


def _save_attachments(report_id, data_dir, uploads):
    folder, rel = research_data.split(data_dir)
    try:
        staged = upload.stage([item for _, item in uploads])
    except upload.UploadError as err:
        return [from_error(err)]

    errors = []
    for (key, _), item in zip(uploads, staged):
        try:
            with open(item.path, "rb") as source:
                saved = nas.save_file(folder, nas.split_rel(rel), item.original_name, source)
        except Exception as err:  # 報告はもう保存してあるので、ファイルの失敗で画面にエラーにしない
            print(f"添付ファイルを保存できません: {err!r}", flush=True)
            errors.append(msg(f"{item.original_name}: ", f"{item.original_name}: ") + from_error(err))
            continue
        saved_path = saved  # save_file は folder の中での相対パス（rel を含む）を返す
        member = research.member_by_name(_report_row(report_id)["member_name"])
        try:
            db.add_stored_file(
                folder, saved_path, item.original_name, item.size_bytes, "report_attachment",
                uploader_member_id=member["id"] if member else None,
                target_type="report", target_id=report_id, role="attachment", field_key=key,
            )
        except Exception as err:
            print(f"保存済みファイルの記録に失敗しました: {err!r}", flush=True)
            try:
                nas.delete_file(folder, saved_path)
            except Exception as cleanup_err:
                print(f"保存済み業績添付の後始末に失敗しました: {cleanup_err!r}", flush=True)
            errors.append(msg(f"{item.original_name}: 保存済みファイルの記録に失敗しました",
                              f"{item.original_name}: could not record the saved file"))
    upload.cleanup(staged)
    return errors


def _json(data):
    return json.dumps(data, ensure_ascii=False)
