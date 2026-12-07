"""研究室ごとに違う値（研究室の名前・大学の名前・研究室誌の名前・プルダウンの初期値・区分Aの語・フォルダ名の略し方・
職位・学年ごとの決まり・NASのフォルダの名前）。コードには研究室ごとの名前で動きを決める所を置かない。

正は DB。lab.json は「DBを新しく作るときの初期値」だけ：
    db.init() が、DBにまだ無い値を lab.json から入れる（研究室の名前・大学の名前・略し方は settings、一覧と区分Aの語は choices）。
    その後は管理画面（/admin/lab と /admin/choices）で直す。DBがあれば lab.json が無くても起動する。
lab.json の見本は app/lab.example.json（架空の研究室）。試験は dev/tests/lab.test.json を LAB_SETTINGS で渡す。
読む場所は、環境変数 LAB_SETTINGS → /srv/lab.json → web/ の隣の lab.json の順。
初期値の項目を足すときは、lab.json・lab.example.json・lab.test.json に足し、ここに読み出しを書く（dev/tests/test_code_rules.py が確かめる）。
"""
import json
import os
import pathlib
import re

_WEB = pathlib.Path(__file__).resolve().parent.parent   # web/（このファイルは web/core/）
CANDIDATES = [os.environ.get("LAB_SETTINGS", ""), "/srv/lab.json", str(_WEB.parent / "lab.json")]
REQUIRED = ("lab_name", "home_affiliation", "choice_lists", "category_a_words", "short_event_names")
# 後から足した項目は、無ければこの値で読む（前からある lab.json のままでも起動できるように）
THESIS_KINDS = ("BThesis", "MThesis", "DThesis")   # 論文の種類（ファイル名の区分Aの語。filename_rule.THESIS_WORDS と同じ）
# 職位・学年ごとの決まり（管理画面の「研究室の設定」で直す）。progress＝進捗資料を出す、thesis＝論文の種類（論文のフォルダを作る・
# Zipで論文の学年を確かめる）、next＝年度更新での次の学年（空ならそのまま）、finish＝年度更新で修了・卒業にする、ask＝年度更新で確かめる
DEFAULT_POSITION_RULES = {
    "B3": {"progress": True, "next": "B4"},
    "B4": {"progress": True, "thesis": "BThesis", "next": "M1", "ask": True},
    "M1": {"progress": True, "thesis": "MThesis", "next": "M2"},
    "M2": {"progress": True, "thesis": "MThesis", "finish": True, "ask": True},
    "D": {"progress": True, "thesis": "DThesis", "ask": True},
    "D1": {"progress": True, "thesis": "DThesis", "next": "D2"},
    "D2": {"progress": True, "thesis": "DThesis", "next": "D3"},
    "D3": {"progress": True, "thesis": "DThesis", "ask": True},
    "社会人ドクター": {"thesis": "DThesis"},
}
RULE_KEYS = ("progress", "thesis", "next", "finish", "ask")
# NASのフォルダの名前（キー → 名前）。graduated の {year} は年度。名前を変えても、今あるフォルダは移らない
DEFAULT_FOLDER_NAMES = {
    "active": "在籍生", "graduated": "{year}年度卒業生",
    "weekly": "weekly progress", "data": "data", "conference": "conference", "paper": "paper", "trip": "出張",
    "other": "その他", "internal_talk": "学内発表",
    "BThesis": "特別研究報告書", "MThesis": "修士論文", "DThesis": "博士論文",
    "member_records": "システムの記録", "lab_records": "研究室の記録",
}
OPTIONAL = {
    "newsletter": {"ja": "研究室誌", "en": "lab newsletter"},   # 研究室誌（年度ごとの冊子。発表・受賞・写真を載せる）の名前
    "position_rules": DEFAULT_POSITION_RULES,
    "graduated_status": "",            # 年度更新で修了・卒業にするときの在籍状況（空なら一覧の2行目）
    "folder_names": DEFAULT_FOLDER_NAMES,
}


def find():
    """初期値のファイルの場所（無ければ ""）。docker compose はファイルが無いと同じ名前のフォルダを作るので、ファイルだけを見る。"""
    return next((p for p in CANDIDATES if p and os.path.isfile(p)), "")


def load(path):
    """初期値を読む。足りない項目があれば、どの項目かを書いて止める。"""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    missing = [k for k in REQUIRED if k not in data]
    if missing:
        raise RuntimeError(f"{path} に {', '.join(missing)} がありません（見本は lab.example.json）")
    return {**OPTIONAL, **data}


SOURCE = find()   # どのファイルを読んだか（試験が lab.test.json を読んでいるかの確認に使う）
SETTINGS = load(SOURCE) if SOURCE else None   # 初期値（無ければ None。DBを新しく作るときだけ要る）

# 一覧の初期値（DBの一覧が空のときだけ入れる。あとは管理画面が正）
CHOICE_LISTS = (SETTINGS or {}).get("choice_lists", {})          # 一覧の名前 → 初期値
CATEGORY_A_WORDS = (SETTINGS or {}).get("category_a_words", {})  # 一覧の行の名前 → 区分Aの語


# ---- DB に持つ値（settings の行）。研究室の名前などを読むときは、必ずこの節の関数を通す ----
KEYS = {   # settings のキー → lab.json での場所
    "lab_name_ja": ("lab_name", "ja"), "lab_name_en": ("lab_name", "en"),
    "home_ja": ("home_affiliation", "ja"), "home_en": ("home_affiliation", "en"),
    "newsletter_ja": ("newsletter", "ja"), "newsletter_en": ("newsletter", "en"),
    "short_event_names": ("short_event_names", None),   # JSON の文字列（会議名に含まれる語 → 短い名前）
    "position_rules": ("position_rules", None),         # JSON（職位・学年 → 決まり）
    "graduated_status": ("graduated_status", None),     # JSON の文字列
    "folder_names": ("folder_names", None),             # JSON（キー → フォルダの名前）
}


def initial_values(missing=None):
    """DBの settings に入れる初期値（キー → 文字列）。missing（足りないキー）のうち、入れられないものがあれば止める。
    lab.json が無いときは、後から足した項目（OPTIONAL）だけ既定の値で入れられる。"""
    data = SETTINGS if SETTINGS is not None else dict(OPTIONAL)
    out = {}
    for key, (top, sub) in KEYS.items():
        if top in data:
            out[key] = json.dumps(data[top], ensure_ascii=False) if sub is None else data[top][sub]
    lacking = sorted(set(missing or ()) - set(out))
    if lacking:
        raise RuntimeError(f"DBに研究室の設定（{', '.join(lacking)}）がまだ無く、初期値の lab.json もありません："
                           + "、".join(p for p in CANDIDATES if p) + "（初めは cp lab.example.json lab.json）")
    return out


def _db_values():
    """DBの研究室の設定。DBがまだ無い・値が無いとき（作る前・試験の一部）は lab.json の初期値。"""
    from core import db   # db は fields 経由でこのファイルを読むので、使うときに読む
    try:
        with db.connect() as conn:
            rows = {r["key"]: r["value"] for r in conn.execute(
                f"SELECT key, value FROM settings WHERE key IN ({','.join('?' * len(KEYS))})", list(KEYS))}
    except Exception:   # DBのファイル・表がまだ無い
        rows = {}
    if len(rows) < len(KEYS):
        rows = {**initial_values(), **rows}
    return rows


def value(key):
    """settings の1つの値（KEYS のキー）。"""
    return _db_values().get(key, "")


def lab_name(lang="ja"):
    return _db_values().get(f"lab_name_{lang}", "")


def home_name(lang="ja"):
    """所属が空欄の人の所属（自分の大学。著者の所属の注記を付けない）。"""
    return _db_values().get(f"home_{lang}", "")


def newsletter_name(lang="ja"):
    """研究室誌の名前（画面の文言の {newsletter}）。"""
    return _db_values().get(f"newsletter_{lang}", "")


def short_event_names():
    """会議名に含まれる語 → フォルダ名に使う短い名前。"""
    return json.loads(_db_values().get("short_event_names") or "{}")


def position_rules():
    """職位・学年 → 決まり（RULE_KEYS）。一覧にあっても決まりの無い職位は、どれも「しない」。"""
    return json.loads(_db_values().get("position_rules") or "{}")


def position_rule(position):
    """1つの職位・学年の決まり。{progress, thesis, next, finish, ask}。"""
    got = position_rules().get(position or "", {})
    return {"progress": bool(got.get("progress")), "thesis": got.get("thesis") or "", "next": got.get("next") or "",
            "finish": bool(got.get("finish")), "ask": bool(got.get("ask"))}


def graduated_status():
    return json.loads(_db_values().get("graduated_status") or '""')


def folder_names():
    """NASのフォルダの名前（キー → 名前）。設定に無いキーは既定の名前。"""
    return {**DEFAULT_FOLDER_NAMES, **json.loads(_db_values().get("folder_names") or "{}")}


def folder(key, year=None):
    """NASのフォルダの名前1つ。graduated は year（年度）を入れる。"""
    name = folder_names()[key]
    return name.replace("{year}", str(year)) if year is not None else name


def home_keys():
    """所属の欄の値が「自分の大学」かを見るための形（空白を除いて小文字）。Python と JS（report.js）で同じものを使う。"""
    return sorted({re.sub(r"\s", "", home_name(lang)).lower() for lang in ("ja", "en")} - {""})


def fill(text):
    """文言の中の {lab_name}・{home}・{newsletter}・{dir_<フォルダのキー>} を、日本語の設定で埋める（英語は fill_en）。"""
    return _fill(text, "ja")


def _fill(text, lang):
    if "{" not in text:
        return text
    values = _db_values()
    for mark, key in (("{lab_name}", "lab_name"), ("{home}", "home"), ("{newsletter}", "newsletter")):
        text = text.replace(mark, values.get(f"{key}_{lang}", ""))
    if "{dir_" in text:   # {dir_<キー>}：NASのフォルダの名前（folder_names）
        names = {**DEFAULT_FOLDER_NAMES, **json.loads(values.get("folder_names") or "{}")}
        text = re.sub(r"\{dir_(\w+)\}", lambda m: names.get(m.group(1), m.group(0)), text)
    return text


def fill_en(text):
    return _fill(text, "en")


def fill_all(obj, lang="ja"):
    """入れ子の文（案内の手順など。dict・list・tuple）の中の文字を全部埋める。"""
    if isinstance(obj, str):
        return _fill(obj, lang)
    if isinstance(obj, dict):
        return {k: fill_all(v, lang) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(fill_all(v, lang) for v in obj)
    return obj
