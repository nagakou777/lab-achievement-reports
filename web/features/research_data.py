"""研究データのフォルダ（NAS）。研究データはすべてNASの人ごとのフォルダに集める。

形は、研究室の卒業時の研究データの保存の決まりに合わせる。
在籍中から同じ形で作っておけば、研究室を出るときは人のフォルダを1つ移すだけで済む。

    <研究データのフォルダ>/                  … 管理画面で選ぶ（settings の folder_research）
        在籍生/<氏名>/                        … メンバー表に入れたときに作る
            README.txt                        … このフォルダの説明（最初に1回だけ置く）
            weekly progress/<年度>年度/<番号>/   … 進捗資料を上げたときに作る（progress.py）
                <最終版>.pptx、README.txt、data/（元データ。提出時にアップロード、追加分は本人がコピー）。上げ直した版も同じフォルダに置く
            conference/<発表日>_<会議>/   … 業績（B・C・F）を出したときに作る。フォームで上げた論文・PPTもここ
            paper/<発行年月>_<雑誌>/      … 業績（A）を出したときに作る
            出張/<出発日>_<出張先>/        … 出張報告のWordなど。出張の画面で提出したときに作る（trip_subdir）
            特別研究報告書/・修士論文/・博士論文/ … 職位・学年に合わせて作る（上がったら足す。消さない）
            その他/学内発表/<日付>[_thesis]/ … 学内発表（I。卒論・修論・博論の発表だけ _thesis を付ける）
        <年度>年度卒業生/<氏名>/              … 研究室を出るときに、本人・担当者がエクスプローラーで移す

■ システムがNASにすること・しないこと
    する   … フォルダを作る、新しいファイルを置く（同じ名前があれば _2 を付ける。上書きしない）
    しない … ファイル・フォルダの移動、名前の変更、削除。これらは人がエクスプローラーで行う
             （システムで「削除」するのはDBの記録だけ）

■ NASとシステムを並行して触ってよい
    中身はDBに持たず、画面を開くたびにNASを読む（NASを正とする）。フォルダの場所だけはDBに持つので、
    人がフォルダを移したり名前を変えたりすると、システムからは「見つからない」になる。そのときは
    画面の「今の場所を選ぶ」（relink_*）で付け直す。見つからないフォルダを、システムが元の名前で
    作り直すことはしない（人が付けた名前とずれた二重のフォルダができるため）。
    食い違いの一覧は /nas-check。
DBに持つパスは、ほかと同じ '<研究データのフォルダ>|<その中の相対パス>' の形。
"""
import json
import os
import re
import unicodedata

from core import lab
from datetime import date

from core import db
from core import files as file_types
from rules import fields
from core import nas
from core.i18n import msg

# NASのフォルダの名前は、管理画面の「研究室の設定」で直す（lab.folder_names）。このファイルの中は _dir('キー') で読む。
# ほかのファイルからは research_data.ACTIVE_DIR などで読める（下の __getattr__。読むたびに今の設定の名前）
_CONSTANTS = {"ACTIVE_DIR": "active", "WEEKLY": "weekly", "DATA_DIR": "data", "CONFERENCE": "conference",
              "PAPER": "paper", "OTHER": "other", "TRIP": "trip"}


def _dir(key):
    return lab.folder(key)


def __getattr__(name):
    if name in _CONSTANTS:
        return _dir(_CONSTANTS[name])
    raise AttributeError(name)


MAX_SOURCE_DEPTH = 8  # 元データをフォルダごと上げたときの、data/ の下のフォルダの深さの上限


def source_sub_dirs(path):
    """元データのフォルダの中での位置（例：'測定/0925/a.csv'）から、data/ の下に作るフォルダ（['測定', '0925']）。
    ブラウザから送られた値なので、空・. ・.. の要素は捨てる（名前は nas.save_file が安全な形にする）。"""
    parts = [p.strip() for p in re.split(r"[\\/]+", path or "")][:-1]
    return [p for p in parts if p and p not in (".", "..")][:MAX_SOURCE_DEPTH]


def source_paths(form, count):
    """フォームの source_data_paths（JSONの配列）。数が合わなければ使わない（全部 data/ の直下に置く）。"""
    try:
        paths = json.loads(form.get("source_data_paths") or "[]")
    except (TypeError, ValueError):
        return [""] * count
    if not isinstance(paths, list) or len(paths) != count or not all(isinstance(p, str) for p in paths):
        return [""] * count
    return paths  # 進捗資料の元データを置くサブフォルダ
# 進捗資料の最終版として扱うファイル
SLIDE_EXTS = file_types.SLIDE_EXTS   # 種類の表は core/files.py
README = "README.txt"
# README のひな形にある、本人に書いてもらう行。これが残っていれば「READMEはまだ書かれていない」
README_TODO = "（ここに、このフォルダの中身を書いてください）"

def thesis_dir(position):
    """職位・学年 → 論文のフォルダの名前（学年が上がったら足す。前のフォルダは消さない）。どの論文かは「研究室の設定」の職位・学年の決まり、
    フォルダの名前は同じ画面のフォルダの名前。論文を書かない職位は ""。"""
    kind = lab.position_rule(position)["thesis"]
    return lab.folder(kind) if kind else ""


def thesis_dirs():
    """論文のフォルダの名前（卒論・修論・博論）の集まり。"""
    return {lab.folder(kind) for kind in lab.THESIS_KINDS}

# 編集できる形（卒業時の連絡の「最終版のPDFだけでなく、修正が可能な形式も」）
EDITABLE = {".docx", ".doc", ".tex", ".pptx", ".ppt", ".zip", ".xlsx", ".xls", ".vsdx", ".vsd"}


def root():
    return db.get_setting("folder_research")


def split(path):
    """'<フォルダ>|<相対パス>' → (フォルダ, 相対パス)。"""
    folder, _, rel = (path or "").partition("|")
    return folder, rel


def unc(path, *sub):
    folder, rel = split(path)
    return nas.unc_of(folder, "/".join([rel, *sub])) if folder else ""


def shorten(text, n=30):
    """フォルダ名に使う短い名前。空白をまとめ、使えない文字を置き換え、長ければ切る。"""
    text = " ".join(unicodedata.normalize("NFKC", text or "").split())
    return nas.safe_name(text, "")[:n].strip(" ._") or "無題"


def short_event(name):
    """「… (ISAP)」→「ISAP」、「2025年電子情報通信学会ソサイエティ大会」→「ソサイエティ大会」など（略し方は管理画面の「研究室の設定」）。"""
    m = re.search(r"\(([^()]+)\)\s*$", name or "")
    if m:
        return m.group(1)
    for key, short in lab.short_event_names().items():   # 略し方は管理画面の「研究室の設定」（lab.py）
        if key in (name or ""):
            return short
    return name or ""


# ---------------------------------------------------------------------------
# 人のフォルダ
# ---------------------------------------------------------------------------

def dir_name(member):
    return nas.safe_name(re.sub(r"\s+", "", member["name"]), "名前なし")


def ensure_member(member):
    """人のフォルダを作る。作ったフォルダのパスを返す。研究データのフォルダが未設定なら ''。
    すでにある人は、学年が上がったときの論文のフォルダだけ足す（ほかの決まったフォルダは、人が消したり
    名前を変えたりしていても作り直さない）。人のフォルダが見つからなければ NasError（付け直してもらう）。"""
    folder = root()
    if not folder:
        return member["data_dir"] or ""
    thesis = thesis_dir(member["position"])
    if member["data_dir"]:
        f, rel = split(member["data_dir"])
        if not nas.exists(f, rel):
            raise nas.NasError(f"{member['name']} の研究データのフォルダが見つかりません（{unc(member['data_dir'])}）。"
                               "NASで移したり名前を変えたりした場合は、人のページの「今の場所を選ぶ」で付け直してください。")
        if thesis:
            nas.make_dirs(f, f"{rel}/{thesis}")
        return member["data_dir"]
    path = f"{folder}|{_dir('active')}/{dir_name(member)}"
    f, rel = split(path)
    for sub in [_dir('weekly'), _dir('conference'), _dir('paper'), _dir('trip'), _dir('other')] + ([thesis] if thesis else []):
        nas.make_dirs(f, f"{rel}/{sub}")
    nas.write_text_once(f, f"{rel}/{README}", _member_readme(member))
    with db.connect() as conn:
        conn.execute("UPDATE members SET data_dir = ? WHERE id = ?", (path, member["id"]))
    return path


def _member_readme(member):
    return "\n".join([
        f"{member['name']} の研究データ",
        "",
        f"このフォルダは業績報告システムが作りました（{date.today().isoformat()}）。",
        "",
        f"{_dir('weekly')}/  進捗報告資料。<年度>年度/<資料番号>/ に最終版のPPTX、data/ に元データ",
        f"{_dir('conference')}/  学会発表。<発表日>_<会議>/ に論文・PPT・編集用データ",
        f"{_dir('paper')}/  ジャーナル論文。<発行年月>_<雑誌>/ に論文・編集用データ（Word・TeX一式）",
        "・".join(f"{lab.folder(k)}/" for k in lab.THESIS_KINDS) + "  提出版PDFと編集用データ",
        f"{_dir('trip')}/  出張報告。<出発日>_<出張先>/ に出張報告のWord（またはPDFなど）",
        f"{_dir('other')}/  プログラム、実験データ、図表など（中もサブフォルダとREADMEで整理する）",
        "",
        "■ 後輩へのメモ（自由に書いてください）",
        README_TODO,
        "",
    ])


def graduate_rel(member, fiscal_year):
    """研究室を出た人のフォルダの置き場所（人がエクスプローラーで移す先）。"""
    return f"{lab.folder('graduated', fiscal_year)}/{dir_name(member)}"


def relink(old, new_rel):
    """フォルダの場所を付け直す（人がNASで移した・名前を変えた後）。NASには何もしない。
    new_rel は研究データのフォルダの中の相対パス。old の中のパス（人のフォルダなら、その中の
    進捗資料・業績・添付ファイルの記録）も、まとめて new の中に書き換える。"""
    folder, _ = split(old)
    if not nas.exists(folder, new_rel):
        raise nas.NasError(f"{nas.unc_of(folder, new_rel)} が見つかりません。先にエクスプローラーで移してください。")
    new = f"{folder}|{'/'.join(nas.split_rel(new_rel))}"
    _replace_prefix(old, new)
    return new


def relink_candidates(path, used=()):
    """付け直すときの候補：見つからなくなったフォルダの親フォルダの中のフォルダ（ほかの記録が使っていないもの）。
    親フォルダも無ければ、さらに上を見る。"""
    folder, rel = split(path)
    parts = nas.split_rel(rel)
    for depth in range(len(parts) - 1, 0, -1):
        parent = "/".join(parts[:depth])
        if nas.exists(folder, parent):
            _, dirs = nas.list_files(folder, parent)
            return parent, [f"{parent}/{d}" for d in dirs if f"{folder}|{parent}/{d}" not in used]
    return "", []


def _replace_prefix(old, new):
    """DBに持っているパスのうち、old の中のものを new の中に書き換える。"""
    def moved(path):
        if path == old:
            return new
        if path and path.startswith(old + "/"):
            return new + path[len(old):]
        return path
    with db.connect() as conn:
        for table, column in (("members", "data_dir"), ("reports", "data_dir"), ("trips", "data_dir"),
                              ("progress", "folder")):
            for row in conn.execute(f"SELECT id, {column} AS p FROM {table}").fetchall():
                if moved(row["p"]) != row["p"]:
                    conn.execute(f"UPDATE {table} SET {column} = ? WHERE id = ?", (moved(row["p"]), row["id"]))


# ---------------------------------------------------------------------------
# 業績のフォルダ
# ---------------------------------------------------------------------------

def report_subdir(category, d, event_date):
    """業績のデータを置く、人のフォルダの中の相対パス。置かない種類は None。
    フォルダ名は日付と会議名・雑誌名だけ（題目は付けない。題目は README とシステムに残る）。
    同じ人が同じ日・同じ会議で2件出したとき（先生が2件まとめて出すなど）は、ensure_report_dir が _2 を付ける。"""
    if category == "A":
        journal = d.get("journal") or ""
        m = re.search(r"\(([^()]+)\)\s*$", journal)
        return f"{_dir('paper')}/{event_date[:7]}_{shorten(m.group(1) if m else journal, 20)}"
    if category in ("B", "C", "F"):
        event = short_event(d.get("conference") or d.get("event"))
        return f"{_dir('conference')}/{event_date}_{shorten(event, 20)}"
    if category == "I":
        # 研究室の発表は日付だけ。卒論・修論・博論の発表は _thesis を付ける（どの論文かはフォームで聞かないので、語は1つ）
        return f"{_dir('other')}/{_dir('internal_talk')}/{event_date}" + ("_thesis" if d.get("event") == fields.TALK_EVENTS[1] else "")
    return None


def trip_subdir(d):
    """出張報告のファイルを置く、人のフォルダの中の相対パス：出張/<出発日>_<出張先>。
    一度作ったフォルダは、日程や出張先を直しても変えない（ensure_trip_dir）。"""
    return f"{_dir('trip')}/{d.get('trip_start') or date.today().isoformat()}_{shorten(d.get('trip_place'), 20)}"


def ensure_trip_dir(trip, d, member):
    """出張のフォルダを作る（まだなら）。戻り値は '<フォルダ>|<相対パス>'、人のフォルダが無いときは ''。
    見つからないとき（人がNASで移した）は NasError（付け直してもらう。作り直さない）。"""
    if trip["data_dir"]:
        folder, rel = split(trip["data_dir"])
        if not nas.exists(folder, rel):
            raise nas.NasError(f"この出張のフォルダが見つかりません（{unc(trip['data_dir'])}）。"
                               "NASで移したり名前を変えたりした場合は、出張の画面の「今の場所を選ぶ」で付け直してください。")
        return trip["data_dir"]
    if not member:
        return ""
    member_path = ensure_member(member)
    if not member_path:
        return ""
    folder, member_rel = split(member_path)
    sub = base = trip_subdir(d)
    for i in range(2, 100):  # 同じ出発日・同じ出張先がもうあれば _2, _3 …
        if not nas.exists(folder, f"{member_rel}/{sub}"):
            break
        sub = f"{base}_{i}"
    nas.make_dirs(folder, f"{member_rel}/{sub}")
    path = f"{folder}|{member_rel}/{sub}"
    with db.connect() as conn:
        conn.execute("UPDATE trips SET data_dir = ? WHERE id = ?", (path, trip["id"]))
    return path


def check_trip_folder(path):
    """出張のフォルダの中身（NASを読む）。出した資料があるか（READMEは数えない）。"""
    try:
        folder, rel = split(path)
        if not nas.exists(folder, rel):
            return {"unc": unc(path), "error": "", "missing": True, "files": [], "submitted": False}
        files, error = walk(folder, rel)
        return {"unc": unc(path), "error": error, "missing": False, "files": files,
                "submitted": any(f != README for f in files)}
    except Exception as err:
        return _unreadable(path, err, files=[], submitted=False)


def report_storage_group(category):
    """業績のカテゴリが使う保存先のグループ。"""
    if category == "A":
        return _dir('paper')
    if category in ("B", "C", "F"):
        return _dir('conference')
    if category == "I":
        return _dir('other')
    return None


def ensure_report_dir(report, d, member):
    """業績のフォルダを作る（まだなら）。一度決めたフォルダは、直しても変えない。
    戻り値は '<フォルダ>|<相対パス>'、置かない種類・人のフォルダが無いときは ''。"""
    if report["data_dir"]:
        folder, rel = split(report["data_dir"])
        if not nas.exists(folder, rel):
            raise nas.NasError(f"この業績のフォルダが見つかりません（{unc(report['data_dir'])}）。"
                               "NASで移したり名前を変えたりした場合は、報告の画面の「今の場所を選ぶ」で付け直してください。")
        return report["data_dir"]
    sub = report_subdir(report["category"], d, report["event_date"] or date.today().isoformat())
    if not sub or not member:
        return ""
    member_path = ensure_member(member)
    if not member_path:
        return ""
    folder, member_rel = split(member_path)
    # 同じ名前のフォルダ（同じ日・同じ会議の別の業績）がもうあれば、_2, _3 … を付けて別のフォルダにする
    base = sub
    for i in range(2, 100):
        if not nas.exists(folder, f"{member_rel}/{sub}"):
            break
        sub = f"{base}_{i}"
    path = f"{folder}|{member_rel}/{sub}"
    nas.make_dirs(folder, f"{member_rel}/{sub}")
    nas.write_text_once(folder, f"{member_rel}/{sub}/{README}", report_readme(report, d))
    with db.connect() as conn:
        conn.execute("UPDATE reports SET data_dir = ? WHERE id = ?", (path, report["id"]))
    return path


def report_readme(report, d):
    return "\n".join([
        report["title"] or "（題目なし）",
        "（題目はフォルダを作ったときのもの。後から直したときは、システムの報告の画面が最新）",
        "",
        f"種類: {fields.CATEGORY_NAMES.get(report['category'], report['category'])}",
        f"報告者: {report['member_name']}",
        f"著者: {d.get('authors', '')}" if d.get("authors") else "",
        f"会議・雑誌: {d.get('conference') or d.get('journal') or d.get('event') or ''}",
        f"日付: {report['event_date']}",
        f"システムの報告の番号: {report['id']}",
        "",
        "最終版のPDFだけでなく、編集できる形（Word・TeX一式・PPTX・図の元ファイル）もここに置いてください。",
        "",
        "■ このフォルダの中身",
        README_TODO,
        "",
    ])


# ---------------------------------------------------------------------------
# 進捗資料のフォルダ
# ---------------------------------------------------------------------------

def progress_subdir(fiscal_year, number):
    """進捗資料のフォルダ：weekly progress/<年度>年度/<番号>。
    フォルダ名は番号だけ（タイトルは付けない。タイトルは後から直せて、READMEとシステムに出る）。
    それより前に作ったフォルダ（001_タイトル）はそのまま使う（DBに保存したときのパスを持っている）。"""
    return f"{_dir('weekly')}/{fiscal_year}年度/{number:03d}"


def progress_readme(p, member, coauthors):
    return "\n".join([
        f"資料番号: {p['fiscal_year']}_{p['number']:03d}",
        f"タイトル: {p['title']}（フォルダを作ったときのもの。後から直したときは、システムの資料の画面が最新）",
        f"作成者: {member['name']}" + (f"（共著: {'、'.join(coauthors)}）" if coauthors else ""),
        f"報告会の日付: {p['meeting_date']}",
        f"システムの資料の番号: {p['id']}",
        "",
        "最終版のPPTXはシステムから置いています。上げ直した版も、このフォルダに置かれます（前の版は残ります。要らなければ消してください）。",
        f"図やグラフの元ファイル（Visio、Excel、データファイル、プログラムなど）は {_dir('data')} フォルダに入れてください（提出時に選んだものはシステムが置いています）。",
        f"後から足すデータも {_dir('data')} にコピーし、何が入っているかを下に書いてください。",
        "",
        "■ このフォルダの中身",
        README_TODO,
        "",
    ])


# ---------------------------------------------------------------------------
# NASの今の中身
# ---------------------------------------------------------------------------

def walk(folder, rel, depth=2, limit=300):
    """フォルダの中のファイル（サブフォルダは depth 段まで）。(相対パスのリスト, 読めなかった理由)。"""
    found, error = [], ""

    def visit(sub, level):
        nonlocal error
        if len(found) >= limit:
            return
        try:
            files, dirs = nas.list_files(folder, f"{rel}/{sub}" if sub else rel)
        except Exception as err:  # NASが読めなくても画面は出す
            error = str(err)
            return
        found.extend(f"{sub}/{f}" if sub else f for f in files)
        if level < depth:
            for d in dirs:
                visit(f"{sub}/{d}" if sub else d, level + 1)
    visit("", 0)
    return found[:limit], error


def _ext(name):
    return file_types.ext(name)


def _unreadable(path, err, **empty):
    """NASにつながらない（止まっている・設定の誤り）ときの結果。画面は出して「NASを読めません」と表示する。
    「見つからない」とは区別する（見つからないと出すと、付け直しに進んでしまうため）。"""
    print(f"NASを読めません: {err!r}", flush=True)
    return {"unc": unc(path), "error": str(err) or err.__class__.__name__, "missing": False, **empty}


def check_folder(path):
    """業績・論文のフォルダの中身：PDF・編集できる形・READMEが書かれているか。"""
    try:
        return _check_folder(path)
    except Exception as err:
        return _unreadable(path, err, files=[], pdf=False, editable=False, readme=None, readme_written=False)


def _check_folder(path):
    folder, rel = split(path)
    missing = not nas.exists(folder, rel)
    files, error = ([], "") if missing else walk(folder, rel)
    readme = nas.read_text(folder, f"{rel}/{README}") if not (error or missing) else None
    return {
        "files": files, "error": error, "unc": unc(path), "missing": missing,
        "pdf": any(_ext(f) == ".pdf" for f in files),
        "editable": any(_ext(f) in EDITABLE for f in files),
        "readme": readme,
        "readme_written": readme is not None and README_TODO not in readme,
    }


def check_progress(p):
    """進捗資料のフォルダ：最終版・前の版・元データ・README。"""
    try:
        return _check_progress(p)
    except Exception as err:
        return _unreadable(p["folder"], err, data_unc=unc(p["folder"], _dir('data')), top=[], dirs=[], old=[], data=[], readme=None,
                           readme_written=False, pptx_ok=False)


def _check_progress(p):
    folder, rel = split(p["folder"])
    result = {"unc": unc(p["folder"]), "data_unc": unc(p["folder"], _dir('data')), "error": "", "missing": False,
              "top": [], "dirs": [], "old": [],
              "data": [], "readme": None, "readme_written": False, "pptx_ok": False}
    if not nas.exists(folder, rel):
        result["missing"] = True
        return result
    try:
        result["top"], result["dirs"] = nas.list_files(folder, rel)
    except Exception as err:
        result["error"] = str(err)
        return result
    files, _ = walk(folder, rel)
    # 直下のスライド（PPTX・PDF）のうち、最後に上げたもの以外は「前の版など」
    result["old"] = [f for f in result["top"] if _ext(f) in SLIDE_EXTS and f != p["pptx"]]
    result["data"] = [f for f in files if f not in (README, p["pptx"]) and f not in result["old"]]
    result["pptx_ok"] = bool(p["pptx"]) and p["pptx"] in result["top"]
    result["readme"] = nas.read_text(folder, f"{rel}/{README}")
    result["readme_written"] = result["readme"] is not None and README_TODO not in result["readme"]
    return result


def member_overview(member):
    """人のページの「研究データ」：決まったフォルダごとの中身（NASを読む）。"""
    if not member["data_dir"]:
        return None
    try:
        return _member_overview(member["data_dir"])
    except Exception as err:
        return _unreadable(member["data_dir"], err, sections=[], unknown=[])


def _member_overview(path):
    folder, rel = split(path)
    result = {"unc": unc(path), "error": "", "missing": False, "sections": [], "unknown": []}
    try:
        top_files, top_dirs = nas.list_files(folder, rel)
    except Exception as err:
        result["error"] = str(err)
        return result
    if not top_dirs and not top_files and not nas.exists(folder, rel):
        result["missing"] = True
        return result
    theses = thesis_dirs()
    known = {_dir('weekly'), _dir('conference'), _dir('paper'), _dir('trip'), _dir('other'), *theses}
    for name in [_dir('weekly'), _dir('conference'), _dir('paper'), _dir('trip'), *sorted(theses & set(top_dirs)), _dir('other')]:
        if name not in top_dirs:
            continue
        sub_files, sub_dirs = nas.list_files(folder, f"{rel}/{name}")
        entry = {"name": name, "unc": unc(path, name), "files": sub_files, "dirs": sub_dirs, "checks": []}
        if name in theses:
            files, _ = walk(folder, f"{rel}/{name}")
            entry["checks"] = [(msg("提出版のPDF", "Submitted PDF"), any(_ext(f) == ".pdf" for f in files)),
                               (msg("編集用データ（Word・TeX一式）", "Editable data (Word, full TeX)"), any(_ext(f) in EDITABLE for f in files))]
        result["sections"].append(entry)
    result["unknown"] = [d for d in top_dirs if d not in known]
    return result


def coauthor_ids(p):
    try:
        return [int(i) for i in json.loads(p["coauthor_ids"] or "[]")]
    except (TypeError, ValueError):
        return []
