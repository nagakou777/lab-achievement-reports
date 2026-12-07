"""資料をZipでまとめて登録する（仕様は docs/使い方.md の2.1と docs/機能の仕様.md）。

    /zip            … 人を選び、ファイル名規則（filename_rule.py）の資料をまとめたZipを選ぶ（学生が自分の分を出す）
    POST /zip/preview … Zipを安全に読み、資料の種類ごとの一覧を出す。まだ保存しない
    POST /zip/commit  … 一覧で確かめた内容で、1件ずつ登録する

登録先（読み取った区分で決まる。見つからない・規則外は取り込まない。手で登録先を選ぶ道は無い）：
    進捗資料（区分A＝3桁の番号）… 進捗資料として新しく登録（日付・タイトル・番号を確かめる）
    学会・研究会・論文誌の資料   … 同じ人・同じ年・同じ学会の既存の業績のフォルダに足す（zip_attach.py）
    出張報告（区分B＝report）    … 既存の出張のフォルダに足す
    研究室内の発表（LabSeminar）・卒論修論博論の発表資料（BThesis_slide など）… 「I：学内発表」の同じ年の業績に足す（複数あれば回を選ぶ）
    卒論・修論・博論の原稿（BThesis・MThesis・DThesis の _vX-Y）… 人のフォルダの「特別研究報告書」「修士論文」「博士論文」に足す
    区分B＝data／規則外／表にない学会の語 … 取り込まない（一覧に理由と直し方を出す）

流れ：Zipを読む → 同じ資料番号のファイルを1件にまとめる（修正回数が最大のものが最終版、ほかは前の版として同じフォルダに残す）
→ 一覧でタイトル・日付・番号を本人が確かめる（**日付は必須で、行ごとに入力**。初期値はPPTXの更新日）→ 登録。
元データはZipに無いので「後で足す」で登録する（一覧に「元データ未」と出る）。登録のしかた（フォルダ・DB・README）は
progress.progress_upload と同じ（progress._register_one の代わりに、ここの _register を使う）。

Zipの安全：Zipの中のフォルダ・`..`・絶対パスは捨ててファイル名だけ使う／取り出す形式（core/files.py の MEDIA：PPTX・PPT・PDF・Word・Excel）以外、`__MACOSX`、Zipの中のZipは
取り出さず「無視したもの」に出す／件数・1ファイル・合計の大きさに上限（実際に読んだ量で数える。ヘッダーの嘘に頼らない）／
Windowsの日本語名（文字コードの印が無いZip）は cp932 として読む。
上限や読み方を変えたいときは MAX_ENTRIES・_read_zip。登録の中身を変えたいときは _register。
"""
import json
import os
import re
import secrets
import shutil
import tempfile
import time
import zipfile

from fastapi import APIRouter, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from core import db
from core import lab
from core import files as file_types
from core import i18n
from core.i18n import Msg, msg
from core import nas
from core import once
from features import pptx_title
from features import filename_check
from rules import filename_rule
from features import progress
from features import research_data
from core import upload
from features import zip_attach
from core.web_templates import templates

router = APIRouter()

MAX_ENTRIES = 300          # Zipの中の項目の数（フォルダ・無視するものも含む）
MAX_SLIDES = 100           # 取り出す資料ファイルの数
KEEP_SECONDS = 24 * 3600   # 確かめている途中の一時フォルダを残す時間
TOKEN = re.compile(r"^[A-Za-z0-9_-]{10,}$")
IGNORED_DIRS = ("__MACOSX/",)
ALLOWED_EXTS = set(file_types.MEDIA)   # 取り出す資料の形式（それ以外は使わない）。種類の表は core/files.py の1か所（開ける種類と同じ）
TALK_NAMES = {"LabSeminar": msg("研究室内の発表", "Lab seminar"), "BThesis": msg("卒論の発表", "Bachelor's thesis talk"),
              "MThesis": msg("修論の発表", "Master's thesis talk"), "DThesis": msg("博論の発表", "Doctoral thesis talk")}
KIND_ORDER = ["progress", "conf", "talk", "trip", "thesis", "skip", "reject"]   # 一覧に出す順
NAME_DIFFERS = msg("ファイル名の名前が、選んだ人と違います。", "The name in the file name differs from the selected person.")


class ZipError(Exception):
    """利用者にそのまま見せるZipのエラー。"""


def _tmp_root():
    return tempfile.gettempdir()


def _work_dir(token):
    return os.path.join(_tmp_root(), f"gyoseki-zip-{token}")


def _clean_old():
    for name in os.listdir(_tmp_root()):
        path = os.path.join(_tmp_root(), name)
        if name.startswith("gyoseki-zip-") and os.path.isdir(path) and time.time() - os.path.getmtime(path) > KEEP_SECONDS:
            shutil.rmtree(path, ignore_errors=True)


def _entry_name(info):
    """Zipの項目名。文字コードの印が無いZip（Windows標準の圧縮）は cp932 として読み直す。"""
    name = info.filename
    if not info.flag_bits & 0x800:
        try:
            name = name.encode("cp437").decode("cp932")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return name


def _modified_day(path):
    """PPTXの更新日（docProps/core.xml）。読めなければ ""。一覧の日付の初期値にだけ使う。"""
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("docProps/core.xml").decode("utf-8", "ignore")
    except Exception:
        return ""
    m = re.search(r"<dcterms:modified[^>]*>(\d{4}-\d{2}-\d{2})", xml)
    return m.group(1) if m else ""


def _read_zip(zip_path, out_dir):
    """Zipを安全に読み、資料ファイルを out_dir に取り出す。(ファイルの一覧, 無視したものの一覧) を返す。"""
    limits = upload.limits()
    files, ignored, total = [], [], 0
    try:
        z = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as err:
        raise ZipError(msg("Zipファイルとして読めません。", "This file cannot be read as a Zip file.")) from err
    with z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ZipError(msg(f"Zipの中の項目が多すぎます（{MAX_ENTRIES}まで）。", f"The Zip has too many entries (up to {MAX_ENTRIES})."))
        taken = set()
        for info in infos:
            name = _entry_name(info).replace("\\", "/")
            if info.is_dir() or name.endswith("/"):
                continue
            if any(name.startswith(d) or f"/{d}" in name for d in IGNORED_DIRS):
                continue
            base = name.rsplit("/", 1)[-1]
            if not base or base.startswith("._") or base in (".DS_Store", "Thumbs.db") or base.startswith("~$"):
                continue
            ext = os.path.splitext(base)[1].lower()
            if ext not in ALLOWED_EXTS:
                ignored.append(msg(f"{base}（{'Zipの中のZip' if ext == '.zip' else '資料の形式ではない'}）",
                                   f"{base} ({'a Zip inside the Zip' if ext == '.zip' else 'not a document format'})"))
                continue
            if base in taken:
                ignored.append(msg(f"{base}（同じ名前が2つあり、後のものは使わない）", f"{base} (the same name appears twice; the later one is not used)"))
                continue
            if len(files) >= MAX_SLIDES:
                raise ZipError(msg(f"資料のファイルが多すぎます（{MAX_SLIDES}まで）。", f"Too many document files (up to {MAX_SLIDES})."))
            if info.file_size > limits["max_file_bytes"]:
                raise ZipError(msg(f"{base}: 1ファイルの容量上限（{limits['max_file_bytes']}バイト）を超えています。",
                                   f"{base}: larger than the limit for one file ({limits['max_file_bytes']} bytes)."))
            path = os.path.join(out_dir, f"{len(files):03d}{ext}")  # 取り出す名前はこちらで決める（Zipの中の名前は使わない）
            size = 0
            with z.open(info) as src, open(path, "wb") as dst:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    total += len(chunk)
                    if size > limits["max_file_bytes"] or total > limits["max_total_bytes"]:
                        raise ZipError(msg("解凍後の大きさが上限を超えています。", "The unzipped size is over the limit."))
                    dst.write(chunk)
            taken.add(base)
            files.append({"name": base, "path": path, "size": size})
    if not files:
        raise ZipError(msg("Zipの中に資料（PPTX・PPT・PDF・Word・Excel）がありません。", "The Zip has no documents (PPTX, PPT, PDF, Word, Excel)."))
    return files, ignored


# ---------------------------------------------------------------------------
# 読み取り：ファイル名を読んで、登録先ごとの行にまとめる（規則の読み取りは filename_rule.parse_name）
# ---------------------------------------------------------------------------

def _progress_rows(items):
    """進捗資料：同じ資料番号は1件にまとめ、修正回数が最大のものが最終版（前の版も同じフォルダに残す）。"""
    groups, info_year = {}, {}
    for f, info in items:
        f["number"], f["rev"] = info["number"], info["rev"]
        info_year[info["number"]] = info["year"]
        groups.setdefault(info["number"], []).append(f)
    rows = []
    for number, g in sorted(groups.items()):
        g = sorted(g, key=lambda x: x["rev"])
        final = g[-1]
        title = ""
        if final["name"].lower().endswith(".pptx"):
            with open(final["path"], "rb") as fh:
                title = pptx_title.read_title(fh)
        year = info_year.get(number)
        day = _modified_day(final["path"]) if final["name"].lower().endswith(".pptx") else ""
        notes = []
        fy = progress.fiscal_year(day) if day else None
        if year and fy and year != fy:   # 日付の初期値はPPTXの更新日。直して保存したPPTXだと、別の年度の資料として登録されてしまう
            notes.append(msg(f"ファイル名の年（{year}）と、初めの日付（{day}）の年度（{fy}）が違います。報告会の日付を確かめてください（年度と資料番号は、この日付で決まります）。",
                             f"The year in the file name ({year}) and the fiscal year ({fy}) of the initial date ({day}) differ. Check the meeting date (it decides the fiscal year and number)."))
        rows.append({"kind": "progress", "files": g, "final": final["name"], "number": number, "title": title,
                     "date": day, "include": True, "notes": notes})
    return rows


def _attach_rows(items, kind, key_of, label_of):
    """学会の資料（業績に足す）・出張報告（出張に足す）・卒論修論：同じ（学会・年）の資料を1行にまとめる。"""
    groups = {}
    for f, info in items:
        groups.setdefault(key_of(info), []).append((f, info))
    rows = []
    for key, g in groups.items():
        files = [f for f, _ in g]
        info = g[0][1]
        rows.append({"kind": kind, "files": files, "label": label_of(info), "word": info.get("word", ""),
                     "year": info["year"], "folder": info.get("folder", ""), "final": files[0]["name"],
                     "candidates": [], "target": 0, "include": True, "notes": []})
    return rows


def _tags(info):
    """読み取れた区分を、一覧に出すタグにする（['区分A 003', '区分B slide', '区分C memo', '版 (1)']）。区分Cは読み取りに使わない。"""
    if info["kind"] == "reject":
        return []
    tags = [msg(f"区分A {info['a']}", f"Cat. A {info['a']}")]
    if info["b"]:
        tags.append(msg(f"区分B {info['b']}", f"Cat. B {info['b']}"))
    if info["c"]:
        tags.append(msg(f"区分C {info['c']}", f"Cat. C {info['c']}"))
    version = f"_v{info['draft'][0]}-{info['draft'][1]}" if info["draft"] else f"({info['rev']})"
    tags.append(msg(f"版 {version}", f"Ver. {version}"))
    return tags


def _classify(files, member, words=None):
    """ファイルを読み、登録先ごとの行にする。規則外・data は取り込まない行（skip・reject）。行の番号 i は一覧のフォームの名前に使う。"""
    words = {w["word"]: w["name"] for w in db.category_a_words()} if words is None else words
    parsed = {k: [] for k in KIND_ORDER}
    rows_skip = []
    for f in files:
        info = filename_rule.parse_name(f["name"], words)
        f.pop("note", None)   # 名前を直したあとの読み直しで、前の判定の注意が残らないように
        f["role"] = info.get("role", "")
        f["tags"] = _tags(info)
        kind = info["kind"]
        if kind == "reject":
            rows_skip.append({"kind": "reject", "files": [f], "final": f["name"], "reason": info["reason"],
                              "example": info["example"], "include": False, "notes": [],
                              "fixable": True, "file_id": os.path.basename(f["path"])})   # 取り込める形式の資料なので、その場でファイル名を直せる
        elif kind == "data":
            rows_skip.append({"kind": "skip", "files": [f], "final": f["name"], "include": False, "notes": [],
                              "reason": msg("区分B＝data（データ）は、ここでは取り込みません。元データは、その資料（進捗資料・業績・卒論修論）の画面から足してください。",
                                            "Category B = data is not imported here. Add source data from the page of that item (progress, report or thesis).")})
        else:
            if not progress.name_matches(info["given"], info["family"], member["name_en"]):
                f["note"] = NAME_DIFFERS
            parsed[kind].append((f, info))
    rows = _progress_rows(parsed["progress"])
    conf = [(f, i) for f, i in parsed["conf"] if i["role"] != "report"]
    trip = [(f, i) for f, i in parsed["conf"] if i["role"] == "report"]
    rows += _attach_rows(conf, "conf", lambda i: (i["word"], i["year"]),
                         lambda i: _venue_title(words[i['word']], i['year']))
    rows += _attach_rows(parsed["talk"], "talk", lambda i: (i["word"], i["year"]),
                         lambda i: msg(f"{i['year']}年 ", f"{i['year']} ") + TALK_NAMES.get(i["word"], i["word"]))
    rows += _attach_rows(trip, "trip", lambda i: (i["word"], i["year"]),
                         lambda i: _venue_title(words[i['word']], i['year']))
    rows += _attach_rows(parsed["thesis"], "thesis", lambda i: i["folder"], lambda i: i["folder"])
    rows += rows_skip
    rows.sort(key=lambda r: KIND_ORDER.index(r["kind"]))
    for i, r in enumerate(rows):
        r["i"] = i
        r["notes"] = list(dict.fromkeys(r["notes"] + [f["note"] for f in r["files"] if f.get("note")]))
        if r["kind"] in ("conf", "trip", "talk"):
            _set_candidates(member, r)
        _uncheck_doubtful(member, r)
    return rows


def _uncheck_doubtful(member, r):
    """ほかの人の資料・学年と合わない論文かもしれない行は、初めチェックを外す（本人が確かめて入れる）。"""
    if any(f.get("note") for f in r["files"]):   # ファイル名の名前が、選んだ人と違う
        r["include"] = False
    if r["kind"] == "thesis":
        word = next((w for w, folder in filename_rule.THESIS.items() if folder == r["folder"]), "")
        position = dict(member).get("position") or ""
        # 合うはずの論文は「研究室の設定」の職位・学年の決まり（thesis）。合わない行は初めチェックを外す
        if position and word and lab.position_rule(position)["thesis"] != word:
            r["notes"].append(msg(f"選んだ人の職位・学年（{position}）と、{r['folder']}が合っていません。",
                                  f"The selected person's position ({position}) does not match {r['folder']} ({word})."))
            r["include"] = False


def _venue_title(name, year):
    """確認画面の見出し：一覧の名前の [西暦] を年で埋める（名前に年が無ければ先頭に「<年>年」）。[回数] などは「…」。"""
    label = db.venue_label(name, year)
    return label if "[西暦]" in name else msg(f"{year}年 {label}", f"{year} {label}")


def _find(member, r):
    """行の種類に合わせて、足す先の候補を探す。"""
    if r["kind"] == "talk":
        return zip_attach.find_talks(member, r["year"], r["word"])
    if r["kind"] == "conf":
        return zip_attach.find_reports(member, r["year"], r["word"])
    return zip_attach.find_trips(member, r["year"], r["word"])


def _set_candidates(member, r):
    """既存の業績（出張）の候補を調べる。1件なら自動で選ぶ。0件・複数件なら、チェックは外して本人に選んでもらう。"""
    r["candidates"] = _find(member, r)
    if len(r["candidates"]) == 1:
        r["target"] = r["candidates"][0]["id"]
    else:
        r["include"] = False


def _manifest(token):
    path = os.path.join(_work_dir(token), "manifest.json")
    if not TOKEN.match(token or "") or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return _bilingual_from_json(json.load(fh))


def _bilingual_to_json(obj):
    """日英の文（Msg）を、JSONに書ける形 {"_msg": [日本語, 英語]} にする（確認画面を開き直しても英語が残るように）。"""
    if isinstance(obj, Msg):
        return {"_msg": [str(obj), obj.en]}
    if isinstance(obj, dict):
        return {k: _bilingual_to_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_bilingual_to_json(v) for v in obj]
    return obj


def _bilingual_from_json(obj):
    if isinstance(obj, dict):
        if set(obj) == {"_msg"}:
            return Msg(*obj["_msg"])
        return {k: _bilingual_from_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_bilingual_from_json(v) for v in obj]
    return obj


def _save_manifest(token, member_id, rows, ignored):
    with open(os.path.join(_work_dir(token), "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(_bilingual_to_json({"member_id": member_id, "rows": rows, "ignored": ignored}), fh, ensure_ascii=False)


def _page_response(request, name, ctx, status=200):
    return templates.TemplateResponse(request, name, ctx, status_code=status)


@router.get("/zip", response_class=HTMLResponse)
def zip_form(request: Request, member: int = 0):
    members = [m for m in db.members(active_only=True)]
    return _page_response(request, "zip_import.html", {"members": members, "member_id": member, "errors": [],
                                                "ready": bool(research_data.root()), "upload_limits": upload.limits()})


@router.post("/zip/preview", response_class=HTMLResponse)
async def zip_preview(request: Request):
    form = await request.form()
    member = db.member(int(form.get("member_id") or 0)) if str(form.get("member_id") or "").isdigit() else None
    zips = [x for x in form.getlist("zipfile") if not isinstance(x, str) and x.filename]
    errors = []
    if not research_data.root():
        errors.append(msg("研究データのフォルダがまだ決まっていません。管理者に連絡してください。",
                          "The research data folder has not been set yet. Contact the administrator."))
    if not member:
        errors.append(msg("人を選んでください。", "Choose a person."))
    if len(zips) != 1 or not zips[0].filename.lower().endswith(".zip"):
        errors.append(msg("Zipファイルを1つ選んでください。", "Choose one Zip file."))
    if not errors:
        _clean_old()
        token = secrets.token_urlsafe(16)
        work = _work_dir(token)
        os.makedirs(work)
        try:
            zip_path = os.path.join(work, "upload.zip")
            size, max_total = 0, upload.limits()["max_total_bytes"]
            with open(zip_path, "wb") as out:
                while True:
                    chunk = zips[0].file.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_total:
                        raise ZipError(msg(f"Zipの大きさが上限（{max_total}バイト）を超えています。", f"The Zip is larger than the limit ({max_total} bytes)."))
                    out.write(chunk)
            files, ignored = _read_zip(zip_path, work)
            os.unlink(zip_path)
            rows = _classify(files, member)
            _save_manifest(token, member["id"], rows, ignored)
        except ZipError as err:
            shutil.rmtree(work, ignore_errors=True)
            errors.append(i18n.from_error(err))
        except Exception:
            shutil.rmtree(work, ignore_errors=True)
            raise
    if errors:
        members = [m for m in db.members(active_only=True)]
        return _page_response(request, "zip_import.html", {
            "members": members, "member_id": member["id"] if member else 0, "errors": errors,
            "ready": bool(research_data.root()), "upload_limits": upload.limits()}, 400)
    return _preview(request, token, member, rows, ignored, [])


@router.get("/zip/preview/{token}", response_class=HTMLResponse)
def zip_preview_again(request: Request, token: str):
    """確認画面を、取り込みの途中の状態（名前を直したあと）から開き直す。"""
    manifest = _manifest(token)
    member = db.member(manifest["member_id"]) if manifest else None
    if not member:
        return RedirectResponse("/zip", status_code=303)
    return _preview(request, token, member, manifest["rows"], manifest["ignored"], [])


def rename_problem(member, target, new_name, all_files, words):
    """直した名前の確認。問題があれば利用者に見せる理由、よければ ""。
    拡張子は変えない（形式は同じ）／ファイル名規則に合う／取り込む資料（区分B＝data でない）／選んだ人の名前／同じZipの中の他のファイルと同じ名前にならない。
    NASにもう同じ名前があるときは、ここでは断らず、登録のときに今までどおり「置かない」と知らせる（上書きしない）。"""
    if os.path.splitext(new_name)[1].lower() != os.path.splitext(target["name"])[1].lower():
        return msg("拡張子（ファイルの形式）は変えられません。", "The extension (file format) cannot be changed.")
    info = filename_rule.parse_name(new_name, words)
    if info["kind"] == "reject":
        return info["reason"]
    if info["kind"] == "data":
        return msg("区分B＝data（データ）の名前にはできません。ここでは取り込まない形です。", "The name cannot use category B = data; such files are not imported here.")
    if not progress.name_matches(info["given"], info["family"], member["name_en"]):
        return NAME_DIFFERS
    if any(f is not target and f["name"].lower() == new_name.lower() for f in all_files):
        return msg("同じZipの中に、同じ名前のファイルがあります。別の名前にしてください。", "Another file in the same Zip has this name. Use a different name.")
    return ""


def _carry(old_rows, new_rows):
    """名前を直して読み直したあとも、本人が一覧に入れた値（日付・タイトル・足す先・チェック）を引き継ぐ。"""
    for new in new_rows:
        for old in old_rows:
            if new["kind"] != old["kind"] or new["kind"] in ("skip", "reject"):
                continue
            if new["kind"] == "progress":
                same = new["number"] == old["number"]
            else:
                same = (new.get("word"), new["year"], new.get("folder")) == (old.get("word"), old["year"], old.get("folder"))
            if not same:
                continue
            if new["kind"] == "progress":
                new["title"], new["date"] = old["title"] or new["title"], old["date"] or new["date"]
            elif old.get("target") in [c["id"] for c in new["candidates"]]:
                new["target"] = old["target"]
            new["include"] = old["include"] and (new["kind"] in ("progress", "thesis") or bool(new.get("target")))
            break


@router.post("/zip/rename")
async def zip_rename(request: Request):
    """規則外の行のファイルの名前を、その場で直す（ウィザードのポップアップで作った名前。本人が行ごとに選ぶ）。
    名前は、Zipの登録が確定するまで仮（一時フォルダの記録だけ。ファイルの中身は動かさない）。直したあと、全部の行を読み直す。"""
    form = await request.form()
    token = form.get("token") or ""
    manifest = _manifest(token)
    member = db.member(manifest["member_id"]) if manifest else None
    if not member:
        return JSONResponse({"ok": False, "reason": i18n.loc(msg("この取り込みは見つかりません（時間が経ちました）。最初からやり直してください。",
                                                                  "This import was not found (it expired). Start again."), request)}, status_code=404)
    rows = _read_rows(form, manifest["rows"])
    all_files = [f for r in rows for f in r["files"]]
    target = next((f for r in rows if r["kind"] == "reject" for f in r["files"]
                   if os.path.basename(f["path"]) == form.get("file_id")), None)   # 直せるのは、規則外の行の資料だけ
    new_name = os.path.basename((form.get("new_name") or "").strip())
    if not target or not new_name:
        return JSONResponse({"ok": False, "reason": i18n.loc(msg("直せるファイルが見つかりません。", "No file to fix was found."), request)}, status_code=400)
    words = {w["word"]: w["name"] for w in db.category_a_words()}
    reason = rename_problem(member, target, new_name, all_files, words)
    if reason:
        return JSONResponse({"ok": False, "reason": i18n.loc(reason, request)}, status_code=400)
    target.setdefault("renamed_from", target["name"])
    target["name"] = new_name
    new_rows = _classify(all_files, member, words)
    _carry(rows, new_rows)
    _save_manifest(token, member["id"], new_rows, manifest["ignored"])
    return JSONResponse({"ok": True, "url": f"/zip/preview/{token}"})


def _preview(request, token, member, rows, ignored, errors, status=200):
    for r in rows:
        if r["kind"] == "progress":
            fy = progress.fiscal_year(r["date"]) if r["date"] else None
            r["used"] = bool(r["number"]) and fy is not None and r["number"] in progress.used_numbers(member["id"], fy)
    groups = [(k, [r for r in rows if r["kind"] == k]) for k in KIND_ORDER]
    counts = {"ok": sum(1 for r in rows if r["kind"] in ("progress", "thesis") or (r["kind"] in ("conf", "trip", "talk") and r["target"])),
              "warn": sum(1 for r in rows if r["kind"] in ("conf", "trip", "talk") and not r["target"]),
              "ng": sum(1 for r in rows if r["kind"] in ("skip", "reject"))}
    return _page_response(request, "zip_import_preview.html", {
        "token": token, "member": member, "rows": rows, "groups": [(k, g) for k, g in groups if g], "ignored": ignored,
        "errors": errors, "counts": counts, "nfiles": sum(len(r["files"]) for r in rows),
        "suggested": progress.suggested_filename(member, progress.fiscal_year(db.now()[:10]) or 0, 1),
        "name_en": filename_check.name_en_of(member)}, status)


def _read_rows(form, rows):
    """一覧で本人が確かめた値を読む。含めない行は include=False。取り込まない行（skip・reject）は常に含めない。"""
    for r in rows:
        i = r["i"]
        r["include"] = r["kind"] not in ("skip", "reject") and form.get(f"include_{i}") == "1"
        if r["kind"] == "progress":
            r["title"] = " ".join((form.get(f"title_{i}") or "").split())
            r["date"] = (form.get(f"date_{i}") or "").strip()
            n = str(form.get(f"number_{i}") or "").strip()
            r["number"] = int(n) if n.isdigit() else 0
        elif r["kind"] in ("conf", "trip", "talk"):
            t = str(form.get(f"target_{i}") or "").strip()
            r["target"] = int(t) if t.isdigit() else 0
    return rows


def _validate(member, rows):
    """含める行の確認。エラーの一覧を返す。"""
    errors, seen = [], {}
    for r in rows:
        if not r["include"]:
            continue
        label = msg(f"{r['i'] + 1}行目（{r['final']}）：", f"Row {r['i'] + 1} ({r['final']}): ")
        if r["kind"] in ("conf", "trip", "talk"):
            _set_candidates_keep(member, r)
            if r["target"] not in [c["id"] for c in r["candidates"]]:
                errors.append(label + msg(f"足す先の{'出張' if r['kind'] == 'trip' else '業績'}を選んでください。",
                                          f"Choose the {'trip' if r['kind'] == 'trip' else 'report'} to add to."))
            continue
        if r["kind"] != "progress":
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["date"]) or progress.fiscal_year(r["date"]) is None:
            errors.append(label + msg("報告会の日付を入れてください。", "Enter the meeting date."))
            continue
        fy = progress.fiscal_year(r["date"])
        if not 1 <= r["number"] <= progress.MAX_NUMBER:
            errors.append(label + msg("資料番号を入れてください。", "Enter the number."))
        elif r["number"] in progress.used_numbers(member["id"], fy):
            errors.append(label + msg(f"資料番号 {fy}_{r['number']:03d} はもう使っています。番号を変えるか、この行を外してください"
                                      "（直した版は、その資料の画面の「直した版を上げ直す」から）。",
                                      f"Number {fy}_{r['number']:03d} is already used. Change the number or uncheck this row"
                                      " (upload a revised version from that item's page)."))
        elif (fy, r["number"]) in seen:
            errors.append(label + msg(f"資料番号 {fy}_{r['number']:03d} が{seen[(fy, r['number'])]}行目と重なっています。",
                                      f"Number {fy}_{r['number']:03d} is the same as row {seen[(fy, r['number'])]}."))
        else:
            seen[(fy, r["number"])] = r["i"] + 1
        if not r["title"]:
            errors.append(label + msg("タイトルを入れてください。", "Enter the title."))
    if not any(r["include"] for r in rows):
        errors.append(msg("登録する行がありません。", "No rows are selected."))
    return errors


def _set_candidates_keep(member, r):
    """登録の直前に、足す先の候補を調べ直す（選んでいる間に消された・増えたものに備える）。選んだ先は変えない。"""
    target = r["target"]
    r["candidates"] = _find(member, r)
    r["target"] = target


@router.post("/zip/commit", response_class=HTMLResponse)
async def zip_commit(request: Request):
    form = await request.form()
    token = form.get("token") or ""
    manifest = _manifest(token)
    member = db.member(manifest["member_id"]) if manifest else None
    if not member:
        return RedirectResponse("/zip", status_code=303)
    rows = _read_rows(form, manifest["rows"])
    errors = _validate(member, rows)
    if errors:
        return _preview(request, token, member, rows, manifest["ignored"], errors, 400)
    if not once.claim("zip-" + token):  # ボタンを続けて押した2回目
        return RedirectResponse("/zip", status_code=303)
    results = []
    for r in rows:
        if r["include"]:
            results.append(_register_row(member, r))
    shutil.rmtree(_work_dir(token), ignore_errors=True)
    once.finish("zip-" + token, f"/members/{member['id']}")   # 2回目の送信は、登録した資料が並ぶ人のページへ
    return _page_response(request, "zip_import_done.html", {"member": member, "results": results})


def _register_row(member, r):
    """行の種類に合わせて登録する。結果 {"ok", "kind", "label", "url", "error", "n"}。"""
    if r["kind"] == "progress":
        res = _register(member, r)
        return {"ok": res["ok"], "kind": "progress", "label": f"{res['code']}「{res['title']}」",
                "url": f"/progress/{res['id']}" if res["ok"] else "", "error": res["error"], "n": len(r["files"])}
    if r["kind"] in ("conf", "talk"):
        res = zip_attach.attach_report(member, r["target"], r["files"])
    elif r["kind"] == "trip":
        res = zip_attach.attach_trip(member, r["target"], r["files"])
    else:
        res = zip_attach.attach_thesis(member, r["folder"], r["files"])
    return {"ok": res["ok"], "kind": r["kind"], "label": res["title"] or r["label"], "url": res["url"],
            "error": res["error"] or res.get("note", ""), "n": len(r["files"])}


def _register(member, r):
    """1件を登録する（progress.progress_upload の新規登録と同じ：DBの行 → フォルダ → ファイル → 記録 → README）。
    結果 {"ok", "title", "code", "id", "error"} を返す。失敗したら、置いたファイルとDBの行を戻す。"""
    fy = progress.fiscal_year(r["date"])
    number = r["number"]
    result = {"ok": False, "title": r["title"], "code": f"{fy}_{number:03d}", "id": None, "error": ""}
    saved, folder, progress_id = [], None, None
    try:
        progress_id, folder, rel = progress.create(member, fy, number, r["title"], r["date"], db.now())   # 画面からの提出と同じ
        for f in r["files"]:  # 前の版も最終版も、同じフォルダの直下に置く（前の版は残す）
            with open(f["path"], "rb") as src:
                saved.append(nas.save_file(folder, nas.split_rel(rel), f["name"], src))
        final = next(f for f in r["files"] if f["name"] == r["final"])
        with db.connect() as conn:
            conn.execute("UPDATE progress SET pptx = ?, source_later = 1, updated_at = ? WHERE id = ?",
                         (final["name"], db.now(), progress_id))
        for f, path in zip(r["files"], saved):
            db.add_stored_file(folder, path, f["name"], f["size"], "progress_slide", uploader_member_id=member["id"],
                               target_type="progress", target_id=progress_id, role="slide")
        p = progress._row(progress_id)
        try:
            nas.write_text_once(folder, f"{rel}/{research_data.README}", research_data.progress_readme(p, member, []))
        except Exception as err:
            result["error"] = msg("README のひな形を置けませんでした: ", "Could not place the README template: ") + i18n.from_error(err)
        db.log(member["name"], "進捗資料をZipで上げた", f"{progress.code(p)}「{r['title']}」{final['name']}")
        result.update(ok=True, id=progress_id)
    except Exception as err:
        print(f"進捗資料（Zip）を保存できません: {err!r}", flush=True)
        for path in saved:
            try:
                db.remove_stored_file(folder, path)
                nas.delete_file(folder, path)
            except Exception as cleanup_err:
                print(f"失敗したZipの資料の後始末に失敗しました: {cleanup_err!r}", flush=True)
        if progress_id:
            progress.delete_row(progress_id)
        result["error"] = msg("保存できませんでした: ", "Could not save: ") + i18n.from_error(err)
    return result
