"""業績CSVの解析、重複判定、確定取り込み。学会・雑誌（A・B・C）は、一覧の行（区分Aの語）に結び付いていないと取り込めない（_judge・set_venue）。"""
import csv
import hashlib
import io
import json

from rules import authors
from rules import csv_schema
from core import db
from rules import fields
from features import trips
from rules import validate


def _text(value):
    return (value or "").strip()


def parse_csv(raw):
    text = raw.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSVにヘッダー行がありません。")
    aliases = csv_schema.input_columns()
    types = csv_schema.column_types()
    unknown = [name for name in reader.fieldnames
               if name and name not in aliases and name not in csv_schema.EXPORT_ONLY]
    rows = []
    for number, source in enumerate(reader, 2):
        values, author_cells = {}, {}
        for header, value in source.items():
            key = aliases.get(header)
            if not key or key in ("source_record_key", "category", "member_name", "event_date", "title",
                                  "went_on_trip", "fiscal_year"):
                continue
            if types.get(key) == "affiliations":
                continue  # 所属の注記は、著者の行から作り直す
            if types.get(key) == "authors_list":
                if _text(value):
                    author_cells[key[:-len("_list")]] = _text(value)
                continue
            values[key] = _text(value)
        category = csv_schema.category_code(_text(source.get("種類")))
        member_name = _text(source.get("報告者"))
        event_date = _text(source.get("日付"))
        title = _text(source.get("題目・用件"))
        record_key = _text(source.get("番号")) or str(number)
        # フォームと同じく、出張したかを持つのは B・C・F だけ（発表の無い出張は reports.csv には無い）
        went_on_trip = 1 if category in fields.TRIP_ASKED and _text(source.get("出張")) in ("あり", "1", "yes", "Yes") else 0
        if category:
            values[fields.TITLE_KEY[category]] = title
            values[fields.DATE_KEY[category]] = event_date
        rows.append({
            "row_number": number, "source_record_key": record_key,
            "member_name": member_name, "category": category,
            "event_date": event_date, "title": title,
            "went_on_trip": went_on_trip, "data": values, "author_cells": author_cells,
        })
    return rows, unknown


def _apply_authors(row, member_ids):
    """著者などの行（JSON）を、フォームから出したときと同じ形（<key>_list・<key>・authors_note）にする。
    戻り値は要確認の理由のリスト。"""
    problems = []
    by_key = {f["key"]: f for f in fields.FIELDS.get(row["category"], []) if f["type"] == "authors"}
    for key, cell in row.pop("author_cells", {}).items():
        f = by_key.get(key)
        if not f:
            continue
        try:
            parsed = json.loads(cell)
            source_rows, lang = parsed["rows"], parsed.get("lang") or f.get("lang", "ja")
        except (ValueError, KeyError, TypeError):
            problems.append(f"「{f['label']}（行）」を読めません")
            continue
        rows = []
        for r in source_rows:
            name = (r.get("member") or "").strip()
            if name and name not in member_ids:
                problems.append(f"「{f['label']}」の {name} がメンバー表にありません")
            rows.append({"member": member_ids.get(name) if name else authors.OTHER,
                         "name": r.get("name", ""), "aff": "" if not f.get("affil") else r.get("aff", "")})
        row["data"][key], note = authors.build_line(rows, lang, f.get("affil"))
        row["data"][f"{key}_list"], row["data"][f"{key}_lang"] = authors.to_saved(rows), lang
        if f.get("affil"):
            row["data"]["authors_note"] = note
    return problems


def natural_key(row):
    raw = "\x1f".join([
        row["member_name"], row["category"], row["event_date"],
        row["title"], json.dumps(row["data"], ensure_ascii=False, sort_keys=True),
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _judge(conn, row, member_ids):
    """1行の状態と理由（取り込める＝pending、要確認＝needs_review、会議・雑誌を選んでもらう＝needs_venue、重複、失敗）。
    学会・雑誌（A・B・C）は、一覧の行（区分Aの語）に結び付いていないと取り込めない：
    名前が一覧に当たれば自動で結び付け、当たらなければ needs_venue にして、画面で一覧から選んでもらう
    （「一覧にない」も選べる。そのときは結び付けない印 - を付けて取り込む）。"""
    problems = _apply_authors(row, member_ids) if row["category"] in fields.CATEGORY_NAMES else []
    if not row["member_name"] or row["member_name"] not in member_ids:
        return "needs_review", ["報告者がメンバー表にありません"]
    if row["category"] not in fields.CATEGORY_NAMES:
        return "failed", ["種類が不正です"]
    if not row["event_date"] or not row["title"]:
        return "needs_review", ["日付または題目・用件が空です"]
    if problems:
        return "needs_review", problems
    if errors := validate.report_errors(row["category"], row["data"], bool(row["went_on_trip"])):
        return "needs_review", errors
    key = fields.code_key(row["category"])
    if key and not row["data"].get(key):
        name_key = fields.CODE_KEYS[row["category"]]
        code = db.category_a_word_for(row["data"].get(name_key, ""), "journal" if row["category"] == "A" else "conf")
        if code:
            row["data"][key] = code
        else:
            return "needs_venue", [f"{'雑誌' if row['category'] == 'A' else '会議'}「{row['data'].get(name_key, '')}」が一覧にありません。"
                                   "どれかを選んでください（一覧にないときは「一覧にない」）。"]
    old = conn.execute(
        """SELECT id FROM reports WHERE source_type = 'csv' AND source_record_key = ?
           AND deleted_at IS NULL""",
        (row["source_record_key"],),
    ).fetchone()
    same = db.find_same_report(conn, row["member_name"], row["category"], row["event_date"], row["title"])
    if old or same:
        return "duplicate", [f"既存の報告 id={old['id'] if old else same['id']}"]
    return "pending", []


def preview(raw):
    rows, unknown = parse_csv(raw)
    with db.connect() as conn:
        member_ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM members")}
        result = []
        for row in rows:
            status, message = _judge(conn, row, member_ids)
            result.append({**row, "natural_key": natural_key(row), "status": status, "message": "、".join(message)})
    return result, unknown


def batch_rows(batch_id):
    """保存してある取り込みバッチの行（確認画面の表示用。選んだ会議・判定し直した状態が入っている）。なければ None。"""
    with db.connect() as conn:
        batch = conn.execute("SELECT * FROM import_batches WHERE id = ?", (batch_id,)).fetchone()
        if not batch:
            return None
        items = conn.execute("SELECT * FROM import_rows WHERE batch_id = ? ORDER BY row_number", (batch_id,)).fetchall()
    rows = []
    for item in items:
        row = json.loads(item["raw_data"])
        row["status"], row["message"] = item["status"], item["message"]
        rows.append(row)
    return {"batch": batch, "rows": rows}


def set_venue(batch_id, row_number, code, who):
    """取り込み前の確認画面で、needs_venue の行に、一覧の会議・雑誌（区分Aの語）を選ぶ。選んだら、状態を判定し直す（重複なども）。
    code は一覧にある語か、「一覧にない」の fields.NO_CODE。"""
    with db.connect() as conn:
        batch = conn.execute("SELECT status FROM import_batches WHERE id = ?", (batch_id,)).fetchone()
        item = conn.execute("SELECT * FROM import_rows WHERE batch_id = ? AND row_number = ?", (batch_id, row_number)).fetchone()
        if not batch or batch["status"] != "preview" or not item or item["status"] != "needs_venue":
            raise ValueError("選べる行がありません（取り込み済み・確定済みの行は変えられません）。")
        if code != fields.NO_CODE and code not in {w["word"] for w in db.category_a_words()}:
            raise ValueError("一覧にない語です。")
        row = json.loads(item["raw_data"])
        row["data"][fields.code_key(row["category"])] = code
        member_ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM members")}
        status, message = _judge(conn, row, member_ids)
        row["status"], row["message"] = status, "、".join(message)
        conn.execute("UPDATE import_rows SET status = ?, message = ?, raw_data = ? WHERE id = ?",
                     (status, row["message"], json.dumps(row, ensure_ascii=False), item["id"]))
    db.log(who, "CSV取り込みの会議を選ぶ", f"batch_id={batch_id}, 行{row_number}: {code}")


def create_batch(raw, source_name, created_by):
    rows, unknown = preview(raw)
    with db.connect() as conn:
        cur = conn.execute(
            """INSERT INTO import_batches
               (source_type, source_name, source_format, source_data, created_by, created_at, total_rows)
               VALUES ('csv', ?, 'reports.csv', ?, ?, ?, ?)""",
            (source_name, raw.decode("utf-8-sig"), created_by, db.now(), len(rows)),
        )
        batch_id = cur.lastrowid
        conn.executemany(
            """INSERT INTO import_rows
               (batch_id, row_number, source_record_key, natural_key, status, raw_data, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [(batch_id, r["row_number"], r["source_record_key"], r["natural_key"], r["status"],
              json.dumps(r, ensure_ascii=False), r["message"], db.now()) for r in rows],
        )
    return batch_id, rows, unknown


def confirm(batch_id, who):
    with db.connect() as conn:
        batch = conn.execute("SELECT * FROM import_batches WHERE id = ?", (batch_id,)).fetchone()
        if not batch or batch["status"] != "preview":
            raise ValueError("確定できる取り込みバッチがありません。")
        rows = conn.execute(
            "SELECT * FROM import_rows WHERE batch_id = ? AND status = 'pending' ORDER BY row_number",
            (batch_id,),
        ).fetchall()
        imported = 0
        for item in rows:
            row = json.loads(item["raw_data"])
            now = db.now()
            # 出張の列は出張の記録に入れる（業績の data には残さない）
            trip_values = {k: row["data"].pop(k) for k in list(row["data"]) if k in fields.TRIP_KEYS}
            cur = conn.execute(
                """INSERT INTO reports
                   (member_name, category, went_on_trip, title, event_date, data,
                    created_at, updated_at, source_type, source_batch_id, source_record_key)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'csv', ?, ?)""",
                (row["member_name"], row["category"], row["went_on_trip"], row["title"],
                 row["event_date"], json.dumps(row["data"], ensure_ascii=False),
                 now, now, batch_id, row["source_record_key"]),
            )
            if row["went_on_trip"] and any(trip_values.values()):
                trips.link_report(conn, cur.lastrowid, _trip_for(conn, row["member_name"], trip_values))
            else:
                trips.link_report(conn, cur.lastrowid, None)
            conn.execute(
                "UPDATE import_rows SET status='imported', report_id=?, message='' WHERE id=?",
                (cur.lastrowid, item["id"]),
            )
            imported += 1
        counts = {
            status: conn.execute(
                "SELECT COUNT(*) FROM import_rows WHERE batch_id=? AND status=?", (batch_id, status)
            ).fetchone()[0]
            for status in ("imported", "duplicate", "needs_review", "needs_venue", "failed")
        }
        conn.execute(
            """UPDATE import_batches SET status='completed', completed_at=?,
               imported_rows=?, duplicate_rows=?, review_rows=?, failed_rows=? WHERE id=?""",
            (db.now(), counts["imported"], counts["duplicate"], counts["needs_review"] + counts["needs_venue"],
             counts["failed"], batch_id),
        )
    db.log(who, "CSV取り込みを確定", f"batch_id={batch_id}, imported={imported}")
    return counts


def _trip_for(conn, member_name, values):
    """取り込む業績の出張：同じ人・同じ出張先・同じ日程の出張がもうあれば、それにつなぐ（同じ出張の2件目の発表）。"""
    same = conn.execute(
        """SELECT id FROM trips WHERE member_name=? AND deleted_at IS NULL AND cancelled_at IS NULL
           AND json_extract(data, '$.trip_place')=? AND json_extract(data, '$.trip_start')=?
           AND json_extract(data, '$.trip_end')=?""",
        (member_name, values.get("trip_place", ""), values.get("trip_start", ""), values.get("trip_end", ""))).fetchone()
    return same["id"] if same else trips.save(conn, None, member_name, {k: v for k, v in values.items() if v})
