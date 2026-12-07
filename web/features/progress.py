"""進捗報告資料（ログインなし）。

    /progress                 … 一覧。年度ごとに「人ごと」か「週ごと」（報告会は班ごとで曜日が違うため週でまとめる）
    /progress/new             … 最終版のPPTXを上げる（人を選んでから）。?redo=<番号> で同じ資料番号に上げ直す
    /progress/{番号}           … 資料の詳細：NASのフォルダの今の中身、README、前後の資料
    /progress/{番号}/edit      … タイトル・報告会の日付・前の資料・共著者を直す
    /progress/{番号}/data      … 元データを後から足す（POST）
    /progress/title           … 選んだPPTXの1枚目のタイトルを返す（POST。題目の確認のポップアップ用）

1件＝年度×人×資料番号（001から。年度でリセット。Notion「進捗報告資料」のルール）。
システムに上げるのは最終版のPPTXだけ（報告会の前でも後でもよい）。上げると、
<人のフォルダ>/weekly progress/<年度>年度/<番号>/ を作ってPPTXと README のひな形を置く。
タイトルは本人が決める。PPTXを選ぶと1枚目のタイトルを読み、ポップアップで「題目をこれにしますか」と
確かめてから入れる（勝手には入れない。1枚目の読み取りは間違えることがあるため。pptx_title.py）。
元データは提出時にその中の data/ へアップロードする（フォルダごと落とせば、data/ の下に同じ形で置く）。「元データは後で足す」を選べば資料だけ先に上げられ、
資料の画面から足すか、本人が data/ へコピーする（data/ にファイルがあれば「元データ未」の印は消える）。
上げ直すと、新しい版を同じフォルダに置く（前の版は動かさない）。
システムがNASにするのは、フォルダを作ることと新しいファイルを置くことだけ（research_data.py）。
"""
import json
import re
import sqlite3
from collections import OrderedDict
from urllib.parse import urlencode
from datetime import date, timedelta

from fastapi import APIRouter, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from core import db
from core import lab
from core import files as file_types
from core import nas
from core import once
from features import pptx_title
from features import filename_check
from rules import names
from rules import filename_rule
from features import research_data
from core import upload
from core.i18n import msg, en_of, loc, from_error
from core.web_templates import templates

router = APIRouter()
once.install(templates)

# 進捗報告会で資料を出す職位・学年は、管理画面の「研究室の設定」の職位・学年の決まり（lab.position_rule の progress）。
# 出さない職位（教員・研究生など）は、提出者の候補・「上げていない人」に出さない
NOT_FOUND = msg("この資料は見つかりません。", "This material was not found.")


def presents(member):
    return lab.position_rule(member["position"])["progress"]


SLIDE_EXTS = file_types.SLIDE_EXTS   # 種類の表は core/files.py
MAX_NUMBER = 999  # 資料番号は3桁
# 研究室のファイル名のルール [年]_[名前]-[苗字]_[資料番号]([修正回数])（Notion「進捗報告資料」）
FILENAME = re.compile(r"^(\d{4})_([A-Za-z]+)-([A-Za-z]+)_(\d{3})\((\d+)\)")


fiscal_year = db.fy_of  # 会議の日 → 年度（4月始まり）。読めなければ None


def _row(progress_id):
    with db.connect() as conn:
        return conn.execute("SELECT * FROM progress WHERE id = ? AND deleted_at IS NULL", (progress_id,)).fetchone()


def items(where="1=1", params=()):
    with db.connect() as conn:
        return conn.execute(
            f"""SELECT p.*, m.name AS member_name FROM progress p JOIN members m ON m.id = p.member_id
                WHERE p.deleted_at IS NULL AND {where}
                ORDER BY p.fiscal_year DESC, p.number DESC, p.id DESC""", params).fetchall()


def of_member(member_id):
    """その人が作成者か共著者の資料（新しい順）。"""
    return [p for p in items() if p["member_id"] == member_id or member_id in research_data.coauthor_ids(p)]


def used_numbers(member_id, fy):
    """その人・その年度で使っている資料番号（削除した資料の番号は、もう一度使える）。"""
    with db.connect() as conn:
        rows = conn.execute("SELECT number FROM progress WHERE member_id = ? AND fiscal_year = ? AND deleted_at IS NULL",
                            (member_id, fy)).fetchall()
    return {r["number"] for r in rows}


def next_number(member_id, fy):
    """基本の資料番号：使っている番号の次（連番）。"""
    return max(used_numbers(member_id, fy), default=0) + 1


def number_choices(member_id, fy):
    """資料番号の選択肢：まだ使っていない番号。飛ばした番号と、次の番号から先の数件。
    基本は連番だが、番号を飛ばしたとき・Notionなどで先に番号を付けていたときに選べるように。"""
    used = used_numbers(member_id, fy)
    last = max(used, default=0)
    return [n for n in range(1, min(last + 10, MAX_NUMBER) + 1) if n not in used]


def code(p):
    """資料番号の表示：2026_003。"""
    return f"{p['fiscal_year']}_{p['number']:03d}"


def suggested_filename(member, fy, number):
    """ルールどおりのファイル名の例（英語表記があるとき）。修正回数は本人が付ける。
    名前・苗字とも先頭だけ大文字（例 2026_Taro-Tanaka_003(n).pptx。研究室の公式のルール・周知PDFと同じ）。
    名前が合うかの照合は小文字にそろえて比べる（progress.js の checkName）ので、大文字・小文字の違いでは知らせない。"""
    parts = names.primary_words(member["name_en"])
    if len(parts) < 2:
        return ""
    return f"{fy}_{_title_case(parts[0])}-{_title_case(parts[-1])}_{number:03d}(n).pptx"


def name_matches(given, family, name_en):
    """ファイル名の「名前-苗字」が、その人の英語名と合うか（大文字・小文字は区別しない）。
    名前と苗字が逆でもOK。英語名が無い人は照合できないので合う扱い。
    画面の照合（static/progress.js の checkName）も同じ規則。"""
    words = [w.lower() for w in names.primary_words(name_en)]
    if len(words) < 2:
        return True
    pair = (given.lower(), family.lower())
    return pair in ((words[0], words[-1]), (words[-1], words[0]))


def _title_case(word):
    """先頭だけ大文字、残りは小文字（"TANAKA"・"tanaka" → "Tanaka"）。"""
    return word[:1].upper() + word[1:].lower()


# ---------------------------------------------------------------------------
# 一覧
# ---------------------------------------------------------------------------

def _week_start(day):
    """その日を含む週の月曜日（'2026-02-23' の形）。日付が読めなければそのまま。"""
    try:
        d = date.fromisoformat(day)
    except (TypeError, ValueError):
        return day or ""
    return (d - timedelta(days=d.weekday())).isoformat()


def _week_end(start):
    try:
        return (date.fromisoformat(start) + timedelta(days=6)).isoformat()
    except (TypeError, ValueError):
        return ""


@router.get("/progress", response_class=HTMLResponse)
def progress_list(request: Request, fy: int = 0, view: str = "member"):
    all_items = items()
    years = sorted({p["fiscal_year"] for p in all_items} | {fiscal_year(date.today().isoformat())}, reverse=True)
    fy = fy or years[0]
    chosen = [p for p in all_items if p["fiscal_year"] == fy]
    # 職位・学年・班は、その年度の所属で出す（今の年度は今日、過去の年度は年度の最後の日）
    members = {m["id"]: m for m in db.members(day=db.fy_view_day(fy))}

    # 今の年度は、在籍中で報告する人（B・M・D）を0件でも出す（まだ上げていない人が分かるように）。
    # 過去の年度は、その年度に資料がある人だけ
    current = fy == fiscal_year(date.today().isoformat())
    presenters = [m for m in db.members(active_only=True) if presents(m)] if current else []
    by_member = OrderedDict((m["id"], []) for m in presenters)
    rank = {mid: i for i, mid in enumerate(members)}   # members は db.members の並び（db.member_sort_key）
    for p in sorted(chosen, key=lambda p: rank.get(p["member_id"], len(rank))):
        by_member.setdefault(p["member_id"], [])
    for p in chosen:
        by_member[p["member_id"]].append({"p": p, "role": "own"})
        for cid in research_data.coauthor_ids(p):
            by_member.setdefault(cid, []).append({"p": p, "role": "coauthor"})

    # 報告会は研究班ごとで、人によって曜日が違う（2025年度の記録でも、同じ日に上げた人はほとんどいない）。
    # そのため日付ではなく週（月曜から）でまとめる
    by_week = OrderedDict()
    for p in sorted(chosen, key=lambda p: (p["meeting_date"], p["member_id"]), reverse=True):
        by_week.setdefault(_week_start(p["meeting_date"]), []).append(p)
    # 班ごと：メンバー表の今の班でまとめる（班を変えた人・修了した人は、最後の班に入る）
    by_team = OrderedDict()
    for mid, rows in by_member.items():
        m = members.get(mid)
        if m:
            by_team.setdefault(m["team"] or "", []).append((m, rows))
    # 管理画面の班の一覧の順。一覧にない班（後から一覧から外したもの）はその後、決まっていない人は最後
    order = {t: i for i, t in enumerate(db.choice_values("teams"))}
    teams = sorted(by_team.items(), key=lambda kv: (kv[0] == "", order.get(kv[0], len(order)), kv[0]))

    meetings = [{"date": w, "end": _week_end(w), "rows": ps,
                 "missing": [m["name"] for m in presenters if m["id"] not in {p["member_id"] for p in ps}]}
                for w, ps in by_week.items()]

    return templates.TemplateResponse(request, "progress_list.html", {
        "fy": fy, "years": years, "view": view if view in ("meeting", "team") else "member", "teams": teams,
        "by_member": [(members.get(mid), rows) for mid, rows in by_member.items() if members.get(mid)],
        "meetings": meetings, "count": len(chosen), "code": code,
    })


# ---------------------------------------------------------------------------
# 上げる
# ---------------------------------------------------------------------------

def _form(request, member, values, errors, redo=None, status=200):
    fy = fiscal_year(values.get("meeting_date") or date.today().isoformat())
    choices = [] if redo else number_choices(member["id"], fy)
    chosen = int(values["number"]) if str(values.get("number", "")).isdigit() else 0
    number = redo["number"] if redo else (chosen if chosen in choices else next_number(member["id"], fy))
    return templates.TemplateResponse(request, "progress_form.html", {
        "member": member, "values": values, "errors": errors, "redo": redo,
        "fy": redo["fiscal_year"] if redo else fy, "number": number, "number_choices": choices,
        "used_numbers": sorted(used_numbers(member["id"], fy)) if not redo else [],
        "next_number": None if redo else next_number(member["id"], fy),
        "suggested": suggested_filename(member, redo["fiscal_year"] if redo else fy, number),
        "previous": of_member(member["id"]),
        "others": [m for m in db.members(active_only=True) if m["id"] != member["id"]],
        "ready": bool(research_data.root()), "code": code,
        "upload_limits": upload.limits(),
        "data_dir_unc": research_data.unc(member["data_dir"]) if member["data_dir"] else "",
    }, status_code=status)


@router.get("/progress/new", response_class=HTMLResponse)
def progress_new(request: Request, member: int = 0, redo: int = 0, all_members: int = 0):
    redo_row = _row(redo) if redo else None
    if redo_row:
        member = redo_row["member_id"]
    m = db.member(member) if member else None
    if not m:
        members = db.members(active_only=True)
        if not all_members:
            members = [x for x in members if presents(x)]
        return templates.TemplateResponse(request, "progress_choose.html", {
            "members": members, "all_members": bool(all_members)})
    # 前の資料：新しく上げるときは、その人が最後に上げた資料にしておく（続きの資料がふつうなので）
    own = [p for p in items() if p["member_id"] == m["id"]]
    values = {"meeting_date": redo_row["meeting_date"] if redo_row else date.today().isoformat(),
              "title": redo_row["title"] if redo_row else "",
              "prev_id": str(redo_row["prev_id"] or "") if redo_row else (str(own[0]["id"]) if own else ""),
              "coauthors": research_data.coauthor_ids(redo_row) if redo_row else []}
    return _form(request, m, values, [], redo_row)


# ---------------------------------------------------------------------------
# 進捗資料を上げる（POST /progress/new）。流れは progress_upload に1画面で読める形で書き、各段は下の関数。
#   確かめる項目を変えたいとき … _upload_errors
#   保存先（DBの行・フォルダ）を変えたいとき … _prepare_target
#   NASのどこに置くかを変えたいとき … _put_files
#   失敗したときの後始末 … _remove_saved（ファイル）、_record_files（DBのファイルの記録）
# ---------------------------------------------------------------------------

@router.post("/progress/new", response_class=HTMLResponse)
async def progress_upload(request: Request):
    form = await request.form()
    member = db.member(int(form.get("member_id") or 0))
    if not member:
        return RedirectResponse("/progress/new", status_code=303)
    redo = _row(int(form.get("redo_id") or 0)) if form.get("redo_id") else None
    values, uploads, source_uploads, source_paths = _read_upload(form)
    errors = _upload_errors(member, redo, values, uploads, source_uploads)
    if errors:
        return _form(request, member, values, errors, redo, status=400)

    try:
        staged = upload.stage(uploads + source_uploads)
    except upload.UploadError as err:
        return _form(
            request, member, values,
            [from_error(err) + msg(" 大容量の元データは、提出後に表示されるNASフォルダへ直接コピーしてください。",
                       " Copy large source data directly into the NAS folder shown after submitting.")],
            redo, status=400,
        )
    token = values["form_token"]
    if not once.claim(token):  # ボタンを続けて押した2回目（資料番号・フォルダが2つできないように）
        upload.cleanup(staged)
        return once.twice_response(request, templates, token, msg("進捗資料", "progress material"))

    title = values["title"]
    now = db.now()
    fy = redo["fiscal_year"] if redo else fiscal_year(values["meeting_date"])
    progress_id = None
    try:
        progress_id, folder, rel = _prepare_target(member, redo, values, fy, now)
        saved_names = _put_files(folder, rel, staged, len(uploads), source_paths)
    except _NumberTaken as err:
        once.release(token)
        upload.cleanup(staged)
        return _form(request, member, values, [from_error(err)], redo, status=409)
    except Exception as err:
        print(f"進捗資料を保存できません: {err!r}", flush=True)
        if progress_id and not redo:  # DBにだけ残らないように
            delete_row(progress_id)
        once.release(token)  # 直してもう一度送れるように
        upload.cleanup(staged)
        return _form(request, member, values, [msg("NASに保存できませんでした: ", "Could not save to the NAS: ") + from_error(err)], redo, status=500)
    upload.cleanup(staged)

    pptx_name = saved_names[0].split("/")[-1]
    with db.connect() as conn:
        conn.execute(
            """UPDATE progress SET title = ?, meeting_date = ?, pptx = ?, prev_id = ?,
               coauthor_ids = ?, source_later = ?, updated_at = ? WHERE id = ?""",
            (title, values["meeting_date"], pptx_name,
             int(values["prev_id"]) if values["prev_id"].isdigit() else None,
             json.dumps(values["coauthors"]),
             0 if source_uploads else (redo["source_later"] if redo else 1), now, progress_id))
    notices = []
    if not _record_files(folder, saved_names, staged, len(uploads), member["id"], progress_id):
        with db.connect() as conn:
            conn.execute("UPDATE progress SET pptx='', updated_at=? WHERE id=?", (db.now(), progress_id))
        notices += [msg("保存したファイルの記録をDBに登録できませんでした。管理者に確認してください。",
                        "The saved files could not be recorded in the database. Please ask the administrator."),
                    msg("ファイル記録に失敗したため、進捗資料は未提出として扱います。",
                        "Because recording failed, this progress material is treated as not submitted.")]
    once.finish(token, f"/progress/{progress_id}")
    p = _row(progress_id)
    coauthors = [db.member(i)["name"] for i in values["coauthors"] if db.member(i)]
    try:
        nas.write_text_once(folder, f"{rel}/{research_data.README}", research_data.progress_readme(p, member, coauthors))
    except Exception as err:  # 資料はもう置いたので、README だけの失敗で画面をエラーにしない
        notices.append(msg("README のひな形を置けませんでした: ", "Could not place the README template: ") + from_error(err))

    db.log(member["name"], "進捗資料を上げ直し" if redo else "進捗資料を上げた", f"{code(p)}「{title}」{pptx_name}")
    return templates.TemplateResponse(request, "progress_done.html", {
        "p": p, "member": member, "redo": bool(redo), "notices": notices, "code": code,
        "unc": research_data.unc(p["folder"]), "data_unc": research_data.unc(p["folder"], research_data.DATA_DIR),
    })


def _read_upload(form):
    """フォームの値を読む。(values, 最終版のファイル, 元データのファイル, 元データのフォルダの中の位置)"""
    values = {
        "meeting_date": (form.get("meeting_date") or "").strip(),
        "title": " ".join((form.get("title") or "").split()),
        "prev_id": form.get("prev_id") or "",
        "coauthors": [int(x) for x in form.getlist("coauthors") if str(x).isdigit()],
        "form_token": form.get("form_token") or "",
        "number": (form.get("number") or "").strip(),
        "source_later": form.get("source_later") == "1",
    }
    uploads = [x for x in form.getlist("pptx") if not isinstance(x, str) and x.filename]
    source_uploads = [x for x in form.getlist("source_data") if not isinstance(x, str) and x.filename]
    source_paths = research_data.source_paths(form, len(source_uploads))  # フォルダごと上げたときの位置
    return values, uploads, source_uploads, source_paths


def _upload_errors(member, redo, values, uploads, source_uploads):
    """送る前に直してもらうことの一覧（空なら保存してよい）。"""
    errors = []
    if not research_data.root():
        errors.append(msg("研究データのフォルダがまだ決まっていません。管理者に連絡してください。",
                          "The research data folder is not set yet. Please contact the administrator."))
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", values["meeting_date"]):
        errors.append(msg("報告会の日付を選んでください。", "Choose the meeting date."))
    if redo and not errors and fiscal_year(values["meeting_date"]) != redo["fiscal_year"]:
        errors.append(msg(f"上げ直しでは、報告会の日付を{redo['fiscal_year']}年度の中で選んでください"
                          "（資料番号とフォルダは年度ごとのため）。",
                          f"When re-uploading, choose a meeting date in fiscal year {redo['fiscal_year']}"
                          " (numbers and folders are per fiscal year)."))
    if not redo and not errors:
        fy = fiscal_year(values["meeting_date"])
        n = int(values["number"]) if values["number"].isdigit() else 0
        if not 1 <= n <= MAX_NUMBER:
            errors.append(msg("資料番号を選んでください。", "Choose the material number."))
        elif n in used_numbers(member["id"], fy):
            errors.append(msg(f"資料番号 {fy}_{n:03d} はもう使っています。別の番号を選ぶか、"
                              "その資料の画面の「直した版を上げ直す」から上げてください。",
                              f"Number {fy}_{n:03d} is already used. Choose another number, or use"
                              " “Re-upload a fixed version” on that material's page."))
    if not values["title"]:
        errors.append(msg("タイトルを書いてください。", "Enter the title."))
    errors += _slide_file_errors(member, redo, values, uploads)
    if not source_uploads and not values["source_later"] and not redo:  # 上げ直しは、前の元データがあるので要らない
        errors.append(msg("図・グラフの元ファイル、データ、プログラムなどの元データも選んでください"
                          "（まだそろっていなければ「元データは後で足す」にチェック）。",
                          "Also choose the source data (figure files, data, programs)."
                          " If not ready yet, tick “Add source data later”."))
    return errors


def _slide_file_errors(member, redo, values, uploads):
    """最終版のファイル：1つだけ・PPTX（PPT・PDF）・ファイル名がルールどおり（資料番号は選んだものと同じ）。"""
    if not uploads:
        return [msg("最終版のファイル（PPTX）を選んでください。", "Choose the final file (PPTX).")]
    if len(uploads) > 1:
        return [msg("最終版は1つだけ選んでください（前の版や図のファイルは元データの欄へ）。",
                    "Choose only one final file (put earlier versions and figures in the source data field).")]
    name = uploads[0].filename
    if file_types.ext(name) not in SLIDE_EXTS:
        return [msg("最終版はPPTX（またはPPT・PDF）を選んでください。", "The final file must be PPTX (or PPT/PDF).")]
    n = redo["number"] if redo else (int(values["number"]) if values["number"].isdigit() else 0)
    reason = filename_rule.check_file(name, member, filename_check.words(), "progress", number=n or None)
    return [msg(f"ファイル名「{name}」：{reason}", f"File name “{name}”: {en_of(reason)}")] if reason else []


class _NumberTaken(Exception):
    """確かめた後に、同じ資料番号がほかの画面から先に保存された（DBの一意の制約）。"""


def _prepare_target(member, redo, values, fy, now):
    """保存先を用意して (progress_id, folder, rel) を返す。
    上げ直しは前と同じフォルダ（前の版は動かさない。要らなければ本人が消す）。新規はDBの行とフォルダを作る。"""
    if redo:
        folder, rel = research_data.split(redo["folder"])
        if not nas.exists(folder, rel):
            raise nas.NasError(msg(f"この資料のフォルダが見つかりません（{research_data.unc(redo['folder'])}）。"
                                   "NASで移したり名前を変えたりした場合は、資料の画面の「今の場所を選ぶ」で付け直してください。",
                                   f"This material's folder was not found ({research_data.unc(redo['folder'])})."
                                   " If it was moved or renamed on the NAS, relink it with “Choose the current location” on the material's page."))
        return redo["id"], folder, rel
    number = int(values["number"])  # 選んだ番号（使っていないことは _upload_errors で確かめた）
    return create(member, fy, number, values["title"], values["meeting_date"], now)


def create(member, fy, number, title, meeting_date, now):
    """新しい進捗資料の DBの行と資料のフォルダ（と data/）を作り、(progress_id, folder, rel) を返す。
    画面からの提出と Zip の取り込み（zip_import）の両方がここを使う（2026-12-06 まで2か所に同じ処理があった）。
    同じ番号が先に使われていたら _NumberTaken。フォルダを作れなければ、作った行を消してから失敗を伝える。"""
    folder, member_rel = research_data.split(research_data.ensure_member(member))
    rel = f"{member_rel}/{research_data.progress_subdir(fy, number)}"
    try:
        with db.connect() as conn:
            progress_id = conn.execute(
                """INSERT INTO progress (member_id, fiscal_year, number, title, meeting_date, folder,
                   created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (member["id"], fy, number, title, meeting_date, f"{folder}|{rel}", now, now),
            ).lastrowid
    except sqlite3.IntegrityError as err:
        raise _NumberTaken(msg(f"資料番号 {fy}_{number:03d} は、たった今ほかの画面で使われました。"
                               "別の番号を選んで、もう一度送ってください。",
                               f"Number {fy}_{number:03d} was just used from another screen. Choose another number and submit again.")) from err
    try:
        nas.make_dirs(folder, f"{rel}/{research_data.DATA_DIR}")
    except Exception:
        delete_row(progress_id)
        raise
    return progress_id, folder, rel


def delete_row(progress_id):
    with db.connect() as conn:
        conn.execute("DELETE FROM progress WHERE id = ?", (progress_id,))


def _put_files(folder, rel, staged, slide_count, source_paths):
    """上げたファイルをNASに置き、置いた先（folder の中の相対パス）を返す。
    最終版は資料のフォルダの直下、元データは data/ の下（フォルダごと上げたら、その中の位置のまま）。
    途中で失敗したら、置いた分を消してから失敗を伝える。"""
    saved_names = []
    try:
        for index, item in enumerate(staged):
            if index < slide_count:
                sub = nas.split_rel(rel)
            else:
                sub = (nas.split_rel(f"{rel}/{research_data.DATA_DIR}")
                       + research_data.source_sub_dirs(source_paths[index - slide_count]))
            with open(item.path, "rb") as source:
                saved_names.append(nas.save_file(folder, sub, item.original_name, source))
    except Exception:
        _remove_saved(folder, saved_names)
        raise
    return saved_names


def _record_files(folder, saved_names, staged, slide_count, member_id, progress_id):
    """置いたファイルをDBに記録する。1つでも失敗したら、全部の記録とファイルを消して False を返す（未提出の扱い）。"""
    try:
        for index, (item, saved) in enumerate(zip(staged, saved_names)):
            slide = index < slide_count
            db.add_stored_file(
                folder, saved, item.original_name, item.size_bytes,
                "progress_slide" if slide else "progress_source",
                uploader_member_id=member_id, target_type="progress",
                target_id=progress_id, role="slide" if slide else "source",
            )
        return True
    except Exception as err:
        print(f"保存済みファイルの記録に失敗しました: {err!r}", flush=True)
        _remove_saved(folder, saved_names, forget_record=True)
        return False


def _remove_saved(folder, saved_names, forget_record=False):
    """失敗の後始末：置いたファイルを消す（forget_record なら、DBのファイルの記録も）。消せない物があっても続ける。"""
    for saved in saved_names:
        try:
            if forget_record:
                db.remove_stored_file(folder, saved)
            nas.delete_file(folder, saved)
        except Exception as err:
            print(f"進捗資料の後始末に失敗しました（{saved}）: {err!r}", flush=True)


# ---------------------------------------------------------------------------
# 詳細・修正
# ---------------------------------------------------------------------------

@router.get("/progress/zip")
def old_zip_url():
    """前のZip取り込みのURL（進捗資料から独立させる前。12/4）。番号の画面に当たってエラーにならないように、今の画面へ移す。"""
    return RedirectResponse("/zip", status_code=308)


@router.get("/progress/{progress_id}", response_class=HTMLResponse)
def progress_detail(request: Request, progress_id: int):
    p = _row(progress_id)
    if not p:
        return HTMLResponse(loc(NOT_FOUND, request), status_code=404)
    member = db.member(p["member_id"])
    with db.connect() as conn:
        prev = conn.execute("SELECT * FROM progress WHERE id = ? AND deleted_at IS NULL", (p["prev_id"] or 0,)).fetchone()
        nexts = conn.execute("SELECT * FROM progress WHERE prev_id = ? AND deleted_at IS NULL ORDER BY id", (p["id"],)).fetchall()
    check = research_data.check_progress(p)
    if p["source_later"] and check["data"]:  # 本人が data/ へ直接コピーした
        _source_done(p["id"])
        p = _row(progress_id)
    return templates.TemplateResponse(request, "progress_detail.html", {
        "p": p, "member": member, "prev": prev, "nexts": nexts, "code": code,
        "coauthors": [db.member(i) for i in research_data.coauthor_ids(p) if db.member(i)],
        "nas": check, "upload_limits": upload.limits(),
        "added": request.query_params.get("added", ""), "add_error": request.query_params.get("add_error", ""),
    })


def _source_done(progress_id):
    with db.connect() as conn:
        conn.execute("UPDATE progress SET source_later = 0, updated_at = ? WHERE id = ?", (db.now(), progress_id))


@router.post("/progress/{progress_id}/data")
async def progress_add_data(request: Request, progress_id: int):
    """元データを後から足す（資料のフォルダの data/ に置く。同じ名前があれば別の名前で置く）。"""
    p = _row(progress_id)
    if not p:
        return HTMLResponse(loc(NOT_FOUND, request), status_code=404)
    form = await request.form()
    files = [x for x in form.getlist("source_data") if not isinstance(x, str) and x.filename]
    paths = research_data.source_paths(form, len(files))

    def back(**query):
        return RedirectResponse(f"/progress/{p['id']}?{urlencode(query)}#data", status_code=303)

    if not files:
        return back(add_error=loc(msg("元データのファイルを選んでください。", "Choose the source data files."), request))
    try:
        staged = upload.stage(files)
    except upload.UploadError as err:
        return back(add_error=loc(from_error(err), request))
    folder, rel = research_data.split(p["folder"])
    saved_count = 0
    try:
        # 資料のフォルダが無い（NASで移した）ときに、元の場所へ作り直さないように確かめる
        if not nas.exists(folder, rel):
            raise nas.NasError(msg("この資料のフォルダが見つかりません。「今の場所を選ぶ」で付け直してください。",
                                   "This material's folder was not found. Relink it with “Choose the current location”."))
        nas.make_dirs(folder, f"{rel}/{research_data.DATA_DIR}")  # 前の版の資料には data/ が無いことがある
        sub = nas.split_rel(f"{rel}/{research_data.DATA_DIR}")
        for item, path in zip(staged, paths):
            with open(item.path, "rb") as source:
                saved = nas.save_file(folder, sub + research_data.source_sub_dirs(path), item.original_name, source)
            saved_count += 1
            try:
                db.add_stored_file(folder, saved, item.original_name, item.size_bytes, "progress_source",
                                   uploader_member_id=p["member_id"], target_type="progress",
                                   target_id=p["id"], role="source")
            except Exception as err:  # NASには置けたので、記録だけの失敗は画面をエラーにしない
                print(f"元データの記録に失敗しました: {err!r}", flush=True)
    except Exception as err:
        print(f"元データを保存できません: {err!r}", flush=True)
        upload.cleanup(staged)
        return back(added=saved_count, add_error=loc(msg("NASに保存できませんでした: ", "Could not save to the NAS: ") + from_error(err), request))
    upload.cleanup(staged)
    _source_done(p["id"])
    db.log(db.member(p["member_id"])["name"], "進捗資料に元データを足した", f"{code(p)} {saved_count}個")
    return back(added=saved_count)


@router.post("/progress/title")
async def progress_title(pptx: UploadFile):
    """選んだPPTXの1枚目のタイトル（読めなければ空）。保存はしない。"""
    name = (pptx.filename or "").lower()
    if not name.endswith(".pptx"):
        return JSONResponse({"title": ""})
    return JSONResponse({"title": pptx_title.read_title(pptx.file)})


@router.get("/progress/{progress_id}/edit", response_class=HTMLResponse)
def progress_edit(request: Request, progress_id: int):
    p = _row(progress_id)
    if not p:
        return HTMLResponse(loc(NOT_FOUND, request), status_code=404)
    member = db.member(p["member_id"])
    return templates.TemplateResponse(request, "progress_edit.html", {
        "p": p, "member": member, "code": code,
        "previous": [x for x in of_member(member["id"]) if x["id"] != p["id"]],
        # 共著者の候補は、今の在籍者と、すでに共著者になっている人（修了生まで並べない）
        "others": [m for m in db.members() if m["id"] != member["id"] and (m["status"] == db.active_status() or m["id"] in research_data.coauthor_ids(p))],
        "coauthors": research_data.coauthor_ids(p),
    })


@router.post("/progress/{progress_id}/edit")
async def progress_save(request: Request, progress_id: int):
    """タイトル・報告会の日付・前の資料・共著者を直す。資料番号（＝NASのフォルダ名）は変えない。"""
    p = _row(progress_id)
    if not p:
        return HTMLResponse(loc(NOT_FOUND, request), status_code=404)
    form = await request.form()
    title = " ".join((form.get("title") or "").split()) or p["title"]
    meeting = (form.get("meeting_date") or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", meeting):
        meeting = p["meeting_date"]
    if fiscal_year(meeting) != p["fiscal_year"]:
        # 資料番号・NASのフォルダは年度ごと。別の年度の日付にすると番号とフォルダが合わなくなる
        fy = p["fiscal_year"]
        text = loc(msg(f"報告会の日付は{fy}年度（{fy}-04-01〜{fy + 1}-03-31）の中で選んでください。",
                       f"Choose a meeting date within fiscal year {fy} ({fy}-04-01 to {fy + 1}-03-31)."), request)
        back_label = loc(msg("戻る", "Back"), request)
        return HTMLResponse(f'{text}<a href="/progress/{p["id"]}/edit">{back_label}</a>', status_code=400)
    prev = form.get("prev_id") or ""
    coauthors = [int(x) for x in form.getlist("coauthors") if str(x).isdigit()]
    with db.connect() as conn:
        conn.execute("UPDATE progress SET title = ?, meeting_date = ?, prev_id = ?, coauthor_ids = ?, updated_at = ? WHERE id = ?",
                     (title, meeting, int(prev) if prev.isdigit() and int(prev) != p["id"] else None,
                      json.dumps(coauthors), db.now(), p["id"]))
    db.log("進捗資料（ログインなし）", "進捗資料を修正", f"{code(p)}「{title}」")
    return RedirectResponse(f"/progress/{p['id']}", status_code=303)
