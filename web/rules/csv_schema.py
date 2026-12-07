"""業績CSVの出力・取り込みで共有する列定義。"""
import json
from collections import OrderedDict

from core import lab
from rules import fields


def columns():
    labels = OrderedDict()
    for cat_fields in list(fields.FIELDS.values()) + [fields.TRIP_FIELDS, fields.COMMON_END_FIELDS]:
        for fld in cat_fields:
            key = fld["key"] + ("_link" if fld["type"] == "file" else "")
            label = fld["label"] + ("（リンク）" if fld["type"] == "file" else "")
            entry = labels.setdefault(key, {"type": fld["type"], "labels": []})
            if label not in entry["labels"]:
                entry["labels"].append(label)
            if fld["type"] == "authors":
                # 行（メンバー・表記・所属）。取り込むと、引用文用の1行と所属の注記をここから作り直す
                rows = labels.setdefault(f"{fld['key']}_list", {"type": "authors_list", "labels": []})
                if f"{fld['label']}（行）" not in rows["labels"]:
                    rows["labels"].append(f"{fld['label']}（行）")
            if fld.get("affil"):
                labels.setdefault("authors_note", {"type": "affiliations", "labels": ["所属の注記"]})
    return [(key, "／".join(v["labels"]), v["type"]) for key, v in labels.items()]


# reports.csv にあるが、取り込みでは読まない列（システムが作る値）
EXPORT_ONLY = {"関わり", "引用文", "研究室のメンバー（著者・発明者・受賞者）", "NASのフォルダ",
               "NASに保存したファイル", "提出日時", "更新日時", "URL"}


def column_types():
    return {key: type_ for key, _, type_ in columns()}


def authors_cell(rows, lang, member_names):
    """著者などの行をCSVの1セルにする。メンバーは番号ではなく氏名で書く（別のDBへ取り込めるように）。"""
    if not isinstance(rows, list):
        return ""
    return json.dumps({"lang": lang or "", "rows": [
        {"member": member_names.get(r.get("member")) if r.get("member") else None,
         "name": r.get("name", ""), "aff": r.get("aff", "")} for r in rows if isinstance(r, dict)]},
        ensure_ascii=False)


def input_columns():
    """CSVヘッダーを保存キーへ変換する別名表。"""
    result = {label: key for key, label, _ in columns()}
    result.update({
        "番号": "source_record_key",
        "年度": "fiscal_year",
        "報告者": "member_name",
        "日付": "event_date",
        "題目・用件": "title",
        "出張": "went_on_trip",
        "種類": "category",
    })
    # 列名の「研究室誌」を研究室誌の名前で書いた列（前の版の書き出し。研究室の設定 lab.py）も読む
    name = lab.newsletter_name("ja")
    if name and name != "研究室誌":
        result.update({label.replace("研究室誌", name): key for label, key in list(result.items()) if "研究室誌" in label})
    return result


def category_code(label):
    for code, name in fields.CATEGORIES:
        if label == name or label.startswith(name.split("（")[0]):
            return code
    return label if label in fields.CATEGORY_NAMES else ""
