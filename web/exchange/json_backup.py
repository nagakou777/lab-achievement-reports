"""全データのJSON（もしもの復旧用の書き出しと取り込み）。本番の正はDB、JSONは完全なバックアップ用。

本番はDBそのもの（毎日のDBファイルのコピーが第一の備え）。これは、その次の備え：DBの中身を、DBに詳しくない人でも読める1つのJSONにする。
取り込み（restore）は、**空のDB（メンバー・業績・進捗資料・出張が1件もない）に、同じDBの形（schema_version）のJSONだけ**。形が違うときは取り込まない（互換の処理は持たない）。
ファイルの本体（NAS）は含まない。表を足したときは TABLES に説明を足す（足し忘れは dev/tests/test_json_backup.py が見つける）。
"""
import json
from datetime import datetime

from core import db
from core import version

FORMAT = "gyoseki-backup"
FORMAT_VERSION = 1
SKIP = {"schema_migrations", "submissions"}   # 形の番号は schema_version に書く。送信済みの印は一時的なもの

# 表 → (何の表か, {列: 意味} 要点だけ)
TABLES = {
    "members": ("メンバー表。氏名・英語表記・研究分野・配属/修了年度・研究データの人のフォルダ。", {
        "name_en": "英語の論文での名前の書き方", "data_dir": "研究データの人のフォルダ（<保存先の名前>|<NASの中の場所>）"}),
    "member_terms": ("所属の履歴。この日から、この職位・学年・班・在籍状況。", {
        "member_id": "members.id", "start_date": "この日から（この行の所属が始まる日）", "status": "在籍状況（在籍中・修了・卒業など）"}),
    "reports": ("業績（論文・学会発表・特許・受賞・学内発表など）。設問ごとの値は data 列にJSONで入る。", {
        "category": "種類（A 論文 B 国際会議 C 学会・研究会 D 特許 E 受賞 F その他 I 学内発表）", "data": "設問の値（JSON。キーは設問ごと）",
        "data_dir": "この業績のNASのフォルダ", "trip_id": "つながった出張（trips.id）", "deleted_at": "管理画面で削除した日時（行は残る）"}),
    "report_revisions": ("業績を直す前の内容（直すたびに1行）。", {"report_id": "reports.id", "saved_at": "その内容を保存した日時", "replaced_at": "直された日時"}),
    "trips": ("出張。1つの出張に同じ人の業績を何件でもつなげる。発表のない出張は用件を持つ。", {
        "data": "出張先・日程・用件など（JSON）", "cancelled_at": "中止にした日時", "data_dir": "出張報告を置くNASのフォルダ"}),
    "trip_revisions": ("出張を直す前の内容。", {"trip_id": "trips.id"}),
    "progress": ("進捗資料（年度×人×資料番号で1件）。", {
        "member_id": "members.id", "number": "資料番号", "folder": "NASのフォルダ（<保存先の名前>|<場所>）", "pptx": "最終版のPPTXのファイル名",
        "source_later": "1＝元データを後で足す", "prev_id": "上げ直したときの前の版（progress.id）", "coauthor_ids": "共著の人（members.id のJSON）"}),
    "stored_files": ("システムがNASに置いたファイルの記録（本体はNAS）。", {
        "storage_root": "保存先の種類", "rel_path": "NASの中の場所", "purpose": "何のファイルか", "uploader_member_id": "上げた人（members.id）"}),
    "file_links": ("ファイルの記録と、業績・進捗・出張などとの結び付け。", {
        "file_id": "stored_files.id", "target_type": "結び付け先の種類（report・progress・trip）", "target_id": "結び付け先の番号", "field_key": "業績の設問の名前"}),
    "events": ("行事（写真をまとめる単位）。", {"folder": "NASのフォルダ"}),
    "photos": ("活動写真を上げた記録。", {"event_id": "events.id", "rel_path": "NASの中の場所"}),
    "choices": ("プルダウンの一覧（雑誌名・学会名・職位・班など）。", {
        "list_name": "どの一覧か", "value": "選択肢の名前", "sort_order": "並び順", "code": "ファイル名規則の区分Aの語（学会・雑誌のみ）"}),
    "settings": ("管理画面で決めた設定（NASのどのフォルダを使うか、最後のバックアップの日時など）。", {"key": "設定名", "value": "値"}),
    "audit_log": ("管理画面などでの変更の記録。", {"at": "日時", "who": "誰が", "action": "何をしたか"}),
    "notification_events": ("Teams通知の記録（1通ごと）。同じ通知を二度送らないための印にもなる。", {
        "target_type": "何の通知か（report・trip・digest）", "target_id": "対象の番号", "channel": "通知の種類", "status": "sent 送信済み／failed 失敗／merged 出張の通知にまとめた"}),
    "notification_targets": ("Teamsのリマインドの対象者。", {"member_id": "members.id", "target_type": "リマインドの種類", "enabled": "1＝対象"}),
    "import_batches": ("CSV取り込みの記録（1回ごと）。", {}),
    "import_rows": ("CSV取り込みの行ごとの結果。", {}),
    "nas_leftovers": ("保存の途中でNASとの接続が切れ、消せなかった途中のファイル（管理画面で人が消す）。", {}),
    "submissions": ("送信済みのフォーム（ボタンを続けて押したときに2回保存しないための印。一時的なもの）。", {}),
    "schema_migrations": ("DBの形のバージョンの記録（システムが使う）。", {}),
}


def _tables(conn):
    return [r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def _schema_version(conn):
    return conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]


def build_json():
    """（JSONのバイト列, ファイル名）。表ごとに 説明・列・行。"""
    now = datetime.now().replace(microsecond=0)
    out = {}
    with db.connect() as conn:
        for t in _tables(conn):
            if t in SKIP:
                continue
            cur = conn.execute(f'SELECT * FROM "{t}"')
            cols = [d[0] for d in cur.description]
            desc, notes = TABLES.get(t, ("", {}))
            out[t] = {"description": desc, "column_notes": {c: m for c, m in notes.items() if c in cols},
                      "columns": cols, "rows": [dict(r) for r in cur.fetchall()]}
        header = {"format": FORMAT, "format_version": FORMAT_VERSION, "schema_version": _schema_version(conn),
                  "app_version": version.APP_VERSION, "exported_at": now.isoformat(sep=" "),
                  "note": "業績報告システムの全データ（DBの中身）。ファイルの本体（NAS）は含まない。個人情報を含むので、保管・共有に気をつけること。"}
    data = json.dumps({**header, "tables": out}, ensure_ascii=False, indent=1).encode("utf-8")
    return data, f"gyoseki-backup_{now.strftime('%Y%m%d-%H%M')}.json"


def _check_doc(doc, conn):
    """取り込める形かを確かめる（だめなら ValueError に理由）。(取り込む表の一覧) を返す。"""
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise ValueError("このシステムの全データのJSONではありません。")
    if doc.get("format_version") != FORMAT_VERSION:
        raise ValueError(f"JSONの書き方の版が違います（JSON {doc.get('format_version')}、このシステム {FORMAT_VERSION}）。")
    here = _schema_version(conn)
    if doc.get("schema_version") != here:
        raise ValueError(f"DBの形が違います（JSON {doc.get('schema_version')}、このシステム {here}）。書き出したときと同じ版のシステムで取り込んでください。")
    tables = doc.get("tables")
    if not isinstance(tables, dict):
        raise ValueError("表の内容がありません。")
    mine = [t for t in _tables(conn) if t not in SKIP]
    if set(tables) != set(mine):
        raise ValueError(f"表の一覧が違います（足りない：{sorted(set(mine) - set(tables))}、余分：{sorted(set(tables) - set(mine))}）。")
    for t in mine:
        have = [r["name"] for r in conn.execute(f'PRAGMA table_info("{t}")')]
        if set(tables[t].get("columns", [])) != set(have):
            raise ValueError(f"表 {t} の列が違います。")
    return mine


def restore(raw):
    """空のDBに、JSONの全部の表を取り込む（途中で失敗したら全部やめる）。{表: 行数} を返す。"""
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise ValueError(f"JSONとして読めません：{err}")
    conn = db.sqlite3.connect(db.DB_PATH)
    conn.row_factory = db.sqlite3.Row
    try:
        tables = _check_doc(doc, conn)
        used = {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in ("members", "reports", "progress", "trips")}
        if any(used.values()):
            raise ValueError("今のDBにデータが残っています（" + "、".join(f"{t} {n}件" for t, n in used.items() if n)
                             + "）。取り込めるのは、空のDB（新しく作り直したDB）だけです。")
        conn.execute("PRAGMA foreign_keys = OFF")   # 表の順番に関係なく入れ、最後にまとめて確かめる
        conn.execute("BEGIN")
        counts = {}
        for t in tables:
            conn.execute(f'DELETE FROM "{t}"')   # 起動時に入る初期値（プルダウンの一覧など）は、バックアップの内容で置き換える
            cols = doc["tables"][t]["columns"]
            rows = doc["tables"][t]["rows"]
            conn.executemany(f'INSERT INTO "{t}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) VALUES ({", ".join("?" * len(cols))})',
                             [[r.get(c) for c in cols] for r in rows])
            counts[t] = len(rows)
        bad = conn.execute("PRAGMA foreign_key_check").fetchall()
        if bad:
            raise ValueError(f"表どうしのつながりが合いません（{len(bad)}件。例：{bad[0][0]} の行 {bad[0][1]}）。")
        conn.commit()
        return counts
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
