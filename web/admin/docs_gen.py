"""文書に載せる設問の表を、fields.py の定義から作る。

手で書くと、設問を直したときに文書が古くなる。表は、このファイルが作った文字を文書の目印の間に入れる：
    docs/使い方.md の <!-- fields-table:start --> … <!-- fields-table:end -->
設問を直したら、`python dev/update_docs.py`（文書を書き直す）と `python dev/update_fields_snapshot.py`（設問の記録を直す）を実行する。
どちらも忘れると dev/tests/test_fields_docs.py が落ちる。
"""
from rules import fields

START, END = "<!-- fields-table:start（fields.py から自動で作る。直すときは dev/update_docs.py） -->", "<!-- fields-table:end -->"


def groups():
    """[(名前, 設問の一覧)]：業績の種類ごと、出張、出張だけの記録、全部の最後の欄。画面（readme_fields.html）と同じ範囲。"""
    out = [(f"{code} {fields.CATEGORY_NAMES[code]}", fields.FIELDS[code]) for code in fields.FIELDS]
    return out + [("出張（共通）", fields.TRIP_FIELDS), ("出張だけの記録（G）", fields.TRIP_ONLY_FIELDS), ("全部の最後の欄", fields.COMMON_END_FIELDS)]


def _code_of(name):
    return name[0] if name[:1] in fields.FIELDS and name[1:2] == " " else ""


def one(field, code):
    mark = "※" if fields.is_required(field, code) else ""
    options = f"（{'／'.join(field['options'])}）" if field.get("options") else ""
    return f"{mark}{field['label']}{options}"


def table():
    lines = ["| 種類・場面 | 設問（※は必須） |", "|---|---|"]
    for name, items in groups():
        code = _code_of(name) or ("B" if name.startswith("出張（") else "")
        cells = "、".join(one(f, code) for f in items if f["type"] != "hidden")
        lines.append(f"| {name} | {cells} |")
    return "\n".join(lines)


def replace_in(text):
    """文書の目印の間を、今の表に置き換えた文字を返す（目印がなければ ValueError）。"""
    a, b = text.find(START), text.find(END)
    if a < 0 or b < a:
        raise ValueError("文書に fields-table の目印がありません。")
    return text[:a] + START + "\n" + table() + "\n" + text[b:]
