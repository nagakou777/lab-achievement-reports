"""研究室のファイル名規則の読み取り。

    年_名前-苗字_区分A[_区分B][_区分C](版).拡張子

- 区分A（必須）：進捗資料は資料番号3桁／卒論・修論・博論は BThesis・MThesis・DThesis／研究室内の発表は LabSeminar／学会・研究会・論文誌は管理画面の一覧に書いた語（db.category_a_words）
- 区分B：原稿（論文・予稿・卒論の原稿）では書かない。原稿以外は slide・poster・report・data のどれかを必ず付ける
- 区分C：自由なメモ（任意）。システムの判定には使わない（読み捨て）。進捗資料には付けない
- 版：末尾の (数字)。例外は卒論・修論の原稿だけ _vX-Y（X＝第何稿、Y＝稿内の修正）
- 使える文字：半角英数字と - _。「(」は版の印にだけ使う

parse() が結果を返す。規則に合わないものは kind="reject" と、利用者に見せる reason・example を返す
（取り込まない。手で登録先を選ぶ道も無い）。表にない区分Aの語も同じ扱い（管理者が管理画面の一覧の「区分Aの語」の列に足す。語は DB の choices.code。db.category_a_words）。
規則を変えたいときはここだけ（進捗資料の読み取り progress.FILENAME もここを使う）。
"""
import os
import re
from collections.abc import Mapping

from core import lab
from core.i18n import msg


CATEGORY_B = ("slide", "poster", "report", "data")
LAB = "LabSeminar"   # 研究室内の発表（学会の一覧には入れない特別な語。業績は I：学内発表）


class _ThesisFolders(Mapping):
    """区分Aの語（BThesis・MThesis・DThesis）→ 人のフォルダの中の論文のフォルダの名前。名前は「研究室の設定」のフォルダの名前（読むたびに今の値）。"""
    def __getitem__(self, word):
        if word not in lab.THESIS_KINDS:
            raise KeyError(word)
        return lab.folder(word)

    def __iter__(self):
        return iter(lab.THESIS_KINDS)

    def __len__(self):
        return len(lab.THESIS_KINDS)


THESIS = _ThesisFolders()

# 年_名前-苗字_ 中身 (版) .拡張子。中身は半角英数字と - _ だけ。版は (数字) か _vX-Y
_RULE = re.compile(r"^(\d{4})_([A-Za-z]+)-([A-Za-z]+)_([A-Za-z0-9][A-Za-z0-9_-]*?)(?:\((\d+)\)|_v(\d+)-(\d+))\.([A-Za-z0-9]+)$")
PROGRESS = re.compile(r"^\d{3}$")


def example_word():
    """ファイル名の例に使う学会の語：区分Aの一覧（管理画面）の国内の学会の最初の語。一覧が空なら conference。"""
    from core import db   # db は fields 経由でこのファイルを読むので、使うときに読む
    try:
        words = db.category_a_words()
    except Exception:   # DBがまだ無い（ファイル名だけを調べる試験など）
        words = []
    return next((w["word"] for w in words if w["kind"] == "conf"), words[0]["word"] if words else "conference")


def _example(year="2026"):
    word = example_word()
    return msg(f"{year}_Taro-Tanaka_003(0).pptx（進捗資料）、{year}_Taro-Tanaka_{word}_slide(0).pptx（学会の発表スライド）",
               f"{year}_Taro-Tanaka_003(0).pptx (progress material), {year}_Taro-Tanaka_{word}_slide(0).pptx (conference slides)")


def _reject(reason, name):
    m = re.match(r"^(\d{4})", name or "")
    return {"kind": "reject", "reason": reason, "example": _example(m.group(1) if m else "2026")}


_REV_AT_END = re.compile(r"(?:\((\d+)\)|_v(\d+)-(\d+))(\.[A-Za-z0-9]+)$")


def next_version(name, taken=()):
    """版を1つ上げた名前（(0)→(1)、_v1-1→_v1-2）。taken にある名前は飛ばす。版が読めなければ ""。
    同じ名前のファイルが置き場にあるときの案内に使う（files_check の existing）。"""
    m = _REV_AT_END.search(name or "")
    if not m:
        return ""
    rev, x, y, ext = m.groups()
    head = name[:m.start()]
    taken = {t.lower() for t in taken}
    for step in range(1, 1000):
        candidate = f"{head}({int(rev) + step}){ext}" if rev is not None else f"{head}_v{x}-{int(y) + step}{ext}"
        if candidate.lower() not in taken:
            return candidate
    return ""


def parse_name(name, words):
    """ファイル名を読む。words は区分Aに使える学会の語（db.category_a_words() の語。dict か set か list）。戻り値の kind：
    progress（進捗資料）／conf（学会・研究会・論文誌の資料）／thesis（卒論・修論）／data（区分B＝data。取り込まない）／reject（規則外）。
    共通の項目：year・given・family・a・b・c・role（manuscript／slide／poster／report／data）・rev・draft・ext。"""
    m = _RULE.match(name or "")
    if not m:
        return _reject(_why_not(name), name)
    year, given, family, core, rev, x, y, ext = m.groups()
    tokens = core.split("_")
    a, rest = tokens[0], tokens[1:]
    b = rest[0] if rest and rest[0] in CATEGORY_B else ""
    c = "_".join(rest[1:] if b else rest)
    out = {"year": int(year), "given": given, "family": family, "a": a, "b": b, "c": c,
           "role": b or "manuscript", "rev": int(rev) if rev is not None else None,
           "draft": (int(x), int(y)) if x is not None else None, "ext": ext.lower()}
    proper = {w.lower(): w for w in [*THESIS, LAB]}.get(a.lower())
    if proper and proper != a:   # 前の卒論の規則（…_bthesis_v1-1.pdf）など、大文字・小文字だけが違う
        return _reject(msg(f"区分Aの「{a}」は「{proper}」と書きます（大文字・小文字も合わせます）。",
                           f"Write category A “{a}” as “{proper}” (match upper and lower case)."), name)
    if PROGRESS.match(a):
        if b or c or out["draft"]:
            return {**_reject(msg("進捗資料は、区分Aの番号だけにして、区分B・Cは付けません（例：2026_Taro-Tanaka_003(0).pptx）。",
                                    "For progress materials, use only the number as category A, without categories B and C (e.g. 2026_Taro-Tanaka_003(0).pptx)."), name)}
        return {**out, "kind": "progress", "number": int(a)}
    if a in THESIS:
        if b == "" and out["draft"] is None:
            return _reject(msg("卒論・修論・博論の原稿は、版を _vX-Y（Xは第何稿、Yは稿内の修正回数）にします（例：2026_Taro-Tanaka_BThesis_v2-1.pdf）。",
                               "Thesis manuscripts use the version _vX-Y (X = draft number, Y = revision within the draft) (e.g. 2026_Taro-Tanaka_BThesis_v2-1.pdf)."), name)
        if b and out["draft"] is not None:
            return _reject(msg("_vX-Y は卒論・修論・博論の原稿だけです。発表資料などは (0) の形の版にします（例：2026_Taro-Tanaka_BThesis_slide(0).pptx）。",
                               "_vX-Y is only for thesis manuscripts. Slides and other files use a version like (0) (e.g. 2026_Taro-Tanaka_BThesis_slide(0).pptx)."), name)
        if b and b != "data":   # 卒論・修論・博論の発表資料は、人のフォルダでなく I（学内発表）の業績に足す
            return {**out, "kind": "talk", "word": a, "folder": THESIS[a]}
        return {**out, "kind": "data" if b == "data" else "thesis", "folder": THESIS[a]}
    if a == LAB:
        if out["draft"] is not None:
            return _reject(msg("_vX-Y の版は卒論・修論・博論の原稿だけです。研究室内の発表は (0) の形の版にします（例：2026_Taro-Tanaka_LabSeminar_slide(0).pptx）。",
                               "_vX-Y is only for thesis manuscripts. Lab seminar files use a version like (0) (e.g. 2026_Taro-Tanaka_LabSeminar_slide(0).pptx)."), name)
        return {**out, "kind": "data" if b == "data" else "talk", "word": a}
    if out["draft"] is not None:
        return _reject(msg("_vX-Y の版は卒論・修論・博論の原稿だけです。ほかの資料は (0) の形の版にします。",
                           "_vX-Y is only for thesis manuscripts. Other files use a version like (0)."), name)
    if a not in words:
        return _reject(msg(f"区分Aの「{a}」は、学会・研究会・論文誌の一覧にありません。管理者に、管理画面の一覧への追加（区分Aの語）を頼んでください"
                           "（学会名の語は、公式の略称を小文字の半角英数字と - で書いたものです）。",
                           f"Category A “{a}” is not in the list of conferences and journals. Ask the administrator to add it"
                           " (the word is the official abbreviation in lowercase letters, digits and -)."), name)
    return {**out, "kind": "data" if b == "data" else "conf", "word": a}


# 各フォームのファイル欄の確認（進捗・卒論修論博論・業績・出張報告の提出画面で、同じ規則で確かめる。違えばエラーにして、
# 画面（static/filename-check.js）が「ファイル名を直す」＝ウィザードのポップアップを出す）。区分Aの対象外の種類の業績（D 特許・E 受賞・F その他）は確かめない。
# 確かめる範囲を変えたいときは check_file。
CHECKED_CATEGORIES = ("A", "B", "C", "I")     # 区分Aに当たる語がある業績の種類
FIELD_ROLE = {"file_final": ("",), "file_slides": ("slide", "poster")}   # 業績の欄 → 使える区分B（"" ＝原稿）。ほかの欄（査読用など）は区分Bを問わない


def check_file(name, member, words, scope, number=None, word=None, field="", category="", words_ok=None):
    """提出するファイルの名前を確かめる。問題があれば利用者に見せる理由、よければ ""（確かめない場合も ""）。
    scope：progress（進捗資料。number＝選んだ資料番号）／thesis（卒論・修論・博論の原稿）／report（業績。category・field・word＝その業績の学会の語）／
    trip（出張報告。words_ok＝その出張の学会の語の集まり。空なら語は問わない）。member は members の行（名前の照合に使う。None なら照合しない）。"""
    if scope == "report" and category not in CHECKED_CATEGORIES:
        return ""
    info = parse_name(name, words)
    if info["kind"] == "reject":
        if "例" in info["reason"]:
            return info["reason"]
        return info["reason"] + msg("（例：", " (e.g. ") + info["example"] + msg("）", ")")
    if member is not None:
        from features import progress   # 名前の照合は進捗資料と同じ規則（名前と苗字が逆でもよい）
        if not progress.name_matches(info["given"], info["family"], member["name_en"] if "name_en" in member.keys() else ""):
            return msg("ファイル名の名前が、この人と違います。", "The name in the file name does not match this person.")
    kind = info["kind"]
    if scope == "progress":
        if kind != "progress":
            return msg("進捗資料のファイル名にしてください（例：2026_Taro-Tanaka_003(0).pptx）。",
                       "Use a progress material file name (e.g. 2026_Taro-Tanaka_003(0).pptx).")
        if number and info["number"] != int(number):
            return msg(f"ファイル名の資料番号（{info['number']:03d}）が、選んだ資料番号（{int(number):03d}）と違います。",
                       f"The number in the file name ({info['number']:03d}) differs from the chosen number ({int(number):03d}).")
    elif scope == "thesis":
        if kind != "thesis":
            return msg("ここで上げられるのは、卒論・修論・博論の原稿（BThesis・MThesis・DThesis の _vX-Y）だけです。"
                       "発表資料などは「資料をZipでまとめて登録」から入れてください。",
                       "Only thesis manuscripts (BThesis, MThesis, DThesis with _vX-Y) can be uploaded here."
                       " Upload slides and other files with “Register files as a Zip”.")
    elif scope == "trip":
        if kind != "conf" or info["b"] != "report":
            word = example_word()
            return msg(f"出張報告のファイル名は、区分Aが学会の語、区分Bが report です（例：2026_Taro-Tanaka_{word}_report(0).docx）。",
                       f"A trip report file name has the conference word as category A and report as category B (e.g. 2026_Taro-Tanaka_{word}_report(0).docx).")
        if words_ok and info["word"] not in words_ok:
            return msg(f"区分Aの「{info['word']}」は、この出張の学会と合いません（この出張の語：{'、'.join(sorted(words_ok))}）。",
                       f"Category A “{info['word']}” does not match this trip's conference (words for this trip: {', '.join(sorted(words_ok))}).")
    elif scope == "report":
        if category == "I":
            if kind != "talk":
                return msg("学内発表の資料は、区分Aが LabSeminar（研究室内の発表）か BThesis・MThesis・DThesis（卒論・修論・博論の発表）で、区分Bが slide などです。",
                           "For internal talks, category A is LabSeminar (lab seminar) or BThesis/MThesis/DThesis (thesis presentation), and category B is slide or similar.")
        else:
            if kind not in ("conf", "data"):
                return msg("業績の資料は、区分Aが学会・論文誌の語のファイル名にしてください。",
                           "For achievements, use a file name whose category A is a conference or journal word.")
            if kind == "conf" and word and info["word"] != word:
                return msg(f"区分Aの「{info['word']}」は、選んだ学会・雑誌の語（{word}）と違います。",
                           f"Category A “{info['word']}” differs from the chosen conference or journal ({word}).")
            roles = FIELD_ROLE.get(field)
            if roles is not None and info["b"] not in roles and kind == "conf":
                if roles == ("",):
                    return msg("この欄には区分Bが なし（原稿） のファイルを入れます。",
                               "This field takes a file without category B (manuscript).")
                return msg(f"この欄には区分Bが {'・'.join(roles)} のファイルを入れます。",
                           f"This field takes a file with category B {' or '.join(roles)}.")
    return ""


def _why_not(name):
    """規則の形に合わない理由を、利用者に分かる言葉で1つ返す。"""
    base = os.path.basename(name or "")
    stem, dot, ext = base.rpartition(".")
    if not dot:
        return msg("ファイルの拡張子がありません。", "The file has no extension.")
    if re.search(r"[^\x21-\x7e]", stem) or " " in stem:
        return msg("日本語・空白・全角の文字は使えません（半角英数字と - _ だけ）。",
                   "Japanese, spaces and full-width characters cannot be used (only letters, digits, - and _).")
    if not re.match(r"^\d{4}_", stem):
        return msg("先頭は年（西暦4桁）と _ にします（例：2026_…）。", "Start with the year (4 digits) and _ (e.g. 2026_…).")
    if not re.match(r"^\d{4}_[A-Za-z]+-[A-Za-z]+_", stem):
        return msg("年の次は「名前-苗字」（英字。例：Taro-Tanaka）と _ にします。",
                   "After the year, write Given-Family name in letters (e.g. Taro-Tanaka) and _.")
    if not re.search(r"(\(\d+\)|_v\d+-\d+)$", stem):
        return msg("末尾に版（(0)、(1) …）が必要です。", "A version ((0), (1) …) is needed at the end.")
    return msg("区分A・B・Cの書き方がルールと合いません（使える文字は半角英数字と - _。「(」は版の印にだけ使います）。",
               "Categories A, B and C do not follow the rule (use letters, digits, - and _; “(” is only for the version).")
