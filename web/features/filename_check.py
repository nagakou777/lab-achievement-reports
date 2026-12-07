"""ファイル名の確認の窓口。提出画面（static/filename-check.js）が、ファイルを選んだ時点で呼ぶ。

    POST /filename/check … name・scope（progress・thesis・report・trip）・member_id か member_name・number・word・field・category・words
                            ・target（置き場が決まっているとき：report:<番号>・trip:<番号>・progress:<番号>）
                            → {"ok": 真偽, "reason": 理由, "name_en": その人の「Taro-Tanaka」, "existing": 同じ名前があるときの案内（無ければ ""）}

同じ名前のファイルが置き場にすでにあるとき：止めずに existing で案内する。
保存の動き（同じ名前なら _2 を付けて置く。nas.save_file）は変えない。置き場が分かるのは、直す業績・出張・上げ直す進捗資料だけ
（新しい業績・新しい進捗資料は、置き場がまだ無いか空なので確かめない。卒論の原稿は同じ名前を置かない別の仕組み）。

確認の規則は filename_rule.check_file の1か所（画面にコピーを持たない）。サーバー側の提出でも同じ関数で止める。
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core import db
from rules import filename_rule
from core import i18n
from rules import names
from core import nas
from features import research
from features import research_data

router = APIRouter()


def member_of(form):
    raw = str(form.get("member_id") or "")
    if raw.isdigit():
        return db.member(int(raw))
    return research.member_by_name(form.get("member_name") or "") if form.get("member_name") else None


def name_en_of(member):
    """「Taro Tanaka」→「Taro-Tanaka」（ウィザードの名前の初期値）。英語名が無ければ ""。"""
    parts = names.primary_words(member["name_en"] if member else "")
    return f"{parts[0][:1].upper()}{parts[0][1:].lower()}-{parts[-1][:1].upper()}{parts[-1][1:].lower()}" if len(parts) >= 2 else ""


def _target_dir(target):
    """target（report:<番号>・trip:<番号>・progress:<番号>）の置き場（research_data のパス）。分からなければ ""。
    置き場を足したいときは TABLES に足す。"""
    kind, _, raw = (target or "").partition(":")
    table = TABLES.get(kind)
    if not table or not raw.isdigit():
        return ""
    with db.connect() as conn:
        row = conn.execute(f"SELECT {table[1]} AS dir FROM {table[0]} WHERE id=? AND deleted_at IS NULL", (int(raw),)).fetchone()
    return (row["dir"] or "") if row else ""


TABLES = {"report": ("reports", "data_dir"), "trip": ("trips", "data_dir"), "progress": ("progress", "folder")}


def existing_message(name, target):
    """置き場に同じ名前のファイルがあれば、版を上げるよう案内する文（i18n.msg）。無い・読めないときは ""（止めない）。"""
    path = _target_dir(target)
    if not path or not name:
        return ""
    try:
        folder, rel = research_data.split(path)
        files, _ = nas.list_files(folder, rel)
    except Exception:  # NASが読めなくても、確認は止めない
        return ""
    if name.lower() not in {f.lower() for f in files}:
        return ""
    nxt = filename_rule.next_version(name, files)
    return i18n.msg(f"同じ名前のファイルがもう置いてあります。版の番号を上げた名前にしてください" + (f"（例：{nxt}）。" if nxt else "。")
                    + "このまま出すと、名前の後ろに _2 を付けて別に置きます。",
                    "A file with the same name is already there. Please raise the version number in the name"
                    + (f" (e.g. {nxt})." if nxt else ".") + " If you submit it as is, it is saved separately with _2 added to the name.")


def words():
    return {w["word"]: w["name"] for w in db.category_a_words()}


@router.post("/filename/check")
async def filename_check(request: Request):
    form = await request.form()
    member = member_of(form)
    code = (form.get("word") or "").strip()
    reason = filename_rule.check_file(
        form.get("name") or "", member, words(), form.get("scope") or "", number=form.get("number") or None,
        word="" if code in ("", "-") else code, field=form.get("field") or "", category=form.get("category") or "",
        words_ok={w for w in (form.get("words") or "").split(",") if w})
    existing = existing_message(form.get("name") or "", form.get("target") or "")
    return JSONResponse({"ok": not reason, "reason": i18n.loc(reason, request), "name_en": name_en_of(member),
                         "existing": i18n.loc(existing, request) if existing else ""})
