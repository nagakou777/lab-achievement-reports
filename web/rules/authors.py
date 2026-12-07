"""著者・発明者・受賞者の欄（fields.py の type "authors"）。

1行に1人。研究室の人はメンバー表から選び、それ以外の人（他大学・企業の共同研究者、
メンバー表にいない人）は「その他」を選んで名前を書く。保存するもの（data の中）:
    <key>_list … [{"member": メンバーの番号 または None（その他）, "name": 論文での表記, "aff": 所属}]
                 責任著者の行だけ "corr": True が付く（A・Bの著者。fields の corr=True の欄）。
                 筆頭著者は欄を持たず、1人目とする
    <key>_lang … 名前の書き方 "ja"／"en"
    <key>      … 引用文に使う1行（自動で作る）。例: 田中太郎, 鈴木花子*, 佐藤次郎
    authors_note … 所属の注記（affil=True の欄だけ）。[{"mark": "*", "aff": "石川高専"}]

他所属の扱い:
    - 所属が空欄の人は自分の大学（lab.json の home_affiliation）。その名前（日英）が書かれていても空欄として扱う。
    - 自分の大学以外の所属には、出てきた順に * 、** 、*** … を振る。同じ所属の人は同じ印。
    - 修了・転出した人は、研究室誌・HPでは今の所属（就職先など）を注記に書いている（研究室誌の2025年度版）ので、
      所属が空欄なら警告する。その他の人で所属が空欄のときも警告する（自分の大学として扱う）。
    - 1人に所属が2つあるときは、所属の欄に「アイシン／石川高専」のように1つの所属として書く。
"""
import re

from core import db
from core import lab
from rules import names
from core.i18n import msg, label_en

OTHER = "other"
# 所属の印。所属が2つ以上ある例は研究室誌の2025年度版・HPにまだ無いので、*、**、*** と増やす形に仮決めした（変えるならここ）
MARKS = ["*", "**", "***", "****", "*****"]
HOME = set(lab.home_keys())   # 自分の大学（lab.json の home_affiliation）。report.js も同じものを使う


def _is_home(aff):
    return re.sub(r"\s", "", aff).lower() in HOME


def parse_rows(values, key):
    """フォームの <key>_member_<i>・<key>_name_<i>・<key>_aff_<i> を、行の順に読む。空の行は飛ばす。"""
    indexes = sorted({int(m.group(1)) for k in values for m in [re.fullmatch(rf"{key}_member_(\d+)", k)] if m})
    rows = []
    for i in indexes:
        member = (values.get(f"{key}_member_{i}") or "").strip()
        name = " ".join((values.get(f"{key}_name_{i}") or "").split())
        aff = " ".join((values.get(f"{key}_aff_{i}") or "").split())
        if not member and not name and not aff:
            continue
        row = {
            # メンバーの番号（int）、"other"（その他）、""（まだ選んでいない）
            "member": int(member) if member.isdigit() else (OTHER if member == OTHER else ""),
            "name": name, "aff": "" if _is_home(aff) else aff,
        }
        if values.get(f"{key}_corr_{i}"):
            row["corr"] = True
        rows.append(row)
    return rows


def row_errors(rows, label):
    """エラー（提出させない）。parse の結果のうち、メンバーの番号は保存用に int か None にそろえる。"""
    errors = []
    known = {m["id"] for m in db.members()}
    if not rows:
        return [msg(f"「{label}」を1人以上入れてください。", f"Enter at least one person in “{label_en(label)}”.")]
    seen = set()
    for n, row in enumerate(rows, 1):
        if row["member"] == "":
            errors.append(msg(f"「{label}」の{n}人目：メンバー表の人か「その他」を選んでください。",
                              f"“{label_en(label)}”, person {n}: choose someone from the member list or “Other”."))
        elif row["member"] != OTHER and row["member"] not in known:
            errors.append(msg(f"「{label}」の{n}人目：選んだ人がメンバー表にいません。選び直してください。",
                              f"“{label_en(label)}”, person {n}: the chosen person is not in the member list. Choose again."))
        if not row["name"]:
            errors.append(msg(f"「{label}」の{n}人目：論文での表記（名前）を書いてください。",
                              f"“{label_en(label)}”, person {n}: enter the name as written in the paper."))
        if isinstance(row["member"], int):
            if row["member"] in seen:
                errors.append(msg(f"「{label}」に同じ人（{row['name']}）が2回入っています。",
                                  f"“{label_en(label)}” has the same person ({row['name']}) twice."))
            seen.add(row["member"])
    return errors


def to_saved(rows):
    """保存する形：その他は member を None にする。責任著者の行だけ "corr": True。"""
    return [{"member": r["member"] if isinstance(r["member"], int) else None,
             "name": r["name"], "aff": r["aff"], **({"corr": True} if r.get("corr") else {})} for r in rows]


def build_line(rows, lang, affil):
    """引用文に使う1行と、所属の注記。"""
    marks = {}
    if affil:
        for r in rows:
            if r["aff"] and r["aff"] not in marks:
                marks[r["aff"]] = MARKS[min(len(marks), len(MARKS) - 1)]
    names = [r["name"] + (marks.get(r["aff"], "") if affil else "") for r in rows]
    if lang == "en" and len(names) == 2:
        text = f"{names[0]} and {names[1]}"
    elif lang == "en" and len(names) > 2:
        text = ", ".join(names[:-1]) + ", and " + names[-1]  # HP（archive.html）の英語の書き方
    else:
        text = ", ".join(names)
    return text, [{"mark": m, "aff": a} for a, m in marks.items()]


def row_warnings(rows, label, affil):
    """警告（確かめれば出せる）：他所属の書き忘れ。"""
    if not affil:
        return []
    result = []
    members = {m["id"]: m for m in db.members()}
    active = db.active_status()
    for r in rows:
        if r["aff"]:
            continue
        m = members.get(r["member"]) if r["member"] else None
        if m is None:
            result.append(msg(f"「{label}」の {r['name']}（その他）の所属が空欄なので、{lab.home_name('ja')}の人として扱います。"
                              "他大学・企業の人なら所属を書いてください。",
                              f"In “{label_en(label)}”, {r['name']} (Other) has no affiliation, so they are treated as {lab.home_name('en')}."
                              " If they are from another university or company, enter the affiliation."))
        elif m["status"] != active:
            result.append(msg(f"「{label}」の {r['name']} はメンバー表で「{m['status']}」になっています。"
                              f"{lab.newsletter_name('ja')}・HPでは今の所属（就職先など）を注記に書いているので、所属を書いてください"
                              f"（この発表のときに{lab.home_name('ja')}の所属で、注記が要らないなら、このままでかまいません）。",
                              f"In “{label_en(label)}”, {r['name']} is “{m['status']}” in the member list."
                              f" {lab.newsletter_name('en')} and the website note their current affiliation (employer, etc.), so enter it"
                              f" (if they were at {lab.home_name('en')} for this presentation and no note is needed, leave it as is)."))
    return result


def english_name(member):
    """メンバー表の英語名（「Taro Tanaka／Tanaka Taro」のように2つ書いてあれば1つ目）。"""
    return names.primary_name(member["name_en"] if member else "")


def english_line(d, key="authors"):
    """英語版HP用の著者の1行：研究室の人はメンバー表の英語名、その他の人は書いてある表記のまま。
    英語名が無い人がいれば、その名前も返す（英語の著者名を書いてもらうため）。"""
    members = {m["id"]: m for m in db.members()}
    names, missing = [], []
    for r in d.get(f"{key}_list") or []:
        name = english_name(members.get(r.get("member"))) or r.get("name", "")
        if re.search(r"[぀-ヿ一-鿿]", name):
            missing.append(name)
        names.append({"name": name, "aff": ""})
    return build_line(names, "en", False)[0], missing


def member_ids(d):
    """その報告の著者・発明者・受賞者のうち、メンバー表の人の番号。"""
    ids = set()
    for key, value in d.items():
        if key.endswith("_list") and isinstance(value, list):
            ids |= {r.get("member") for r in value if isinstance(r, dict) and r.get("member")}
    return ids


def picker_data():
    """フォームの JavaScript に渡すメンバーの情報と、所属の候補。"""
    last_aff = {}
    affs = list(db.choice_values("affiliations"))
    with db.connect() as conn:
        for row in conn.execute("SELECT data FROM reports WHERE deleted_at IS NULL ORDER BY event_date DESC, id DESC"):
            for key, value in db.report_data(row).items():
                if key.endswith("_list") and isinstance(value, list):
                    for r in value:
                        if r.get("aff"):
                            if r.get("member"):
                                last_aff.setdefault(r["member"], r["aff"])
                            if r["aff"] not in affs:
                                affs.append(r["aff"])
    active = db.active_status()
    members = [{
        "id": m["id"], "name": m["name"], "name_ja": re.sub(r"\s+", "", m["name"]),
        "name_en": english_name(m),
        "active": m["status"] == active, "status": m["status"], "last_aff": last_aff.get(m["id"], ""),
    } for m in db.members()]
    return members, affs
