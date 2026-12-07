"""SQLite のDB。ファイルは /data/gyoseki.sqlite3（docker-compose.yml で ./data にマウント）。

テーブル:
    members      … メンバー表（氏名・英語表記・研究分野・配属年度・修了年度など、年度で変わらない記録）
    member_terms … 所属の履歴（この日から、この職位・学年・班・在籍状況）。年度の途中の変化も1行ずつ持つ。
                   ある日の所属は「その日までに始まった行のうち、いちばん新しい行」（members() など）
    reports      … 業績の回答。設問ごとの値は data 列に JSON で入る（設問の定義は fields.py）。
                   出張した発表は trip_id で trips につながる（went_on_trip は trip_id があるかの写し）
    trips        … 出張（出張先・日程・出張報告の本文）。1つの出張に同じ人の業績を何件でもつなげる。
                   発表の無い出張は、業績につながらず、用件を持つ（trips.py）。trip_revisions は直す前の内容
    events       … 行事（写真をまとめる単位。同じ行事の写真は、誰が上げても同じ行事・同じフォルダに入る）
    progress     … 進捗報告資料（年度×人×資料番号で1件）。最終版のPPTXと、元データを置くNASのフォルダ
                   （research_data.py）。フォルダの中身はDBに持たず、毎回NASを読む
    photos       … 活動写真を上げた記録（誰がいつ何を上げたか）。今あるか・載せてよいかは記録せず、
                   NASの行事のフォルダ（「載せてよい」「載せない」）を毎回見る（photos.py）
    choices      … プルダウンの一覧（雑誌名一覧など。管理画面で編集）
    settings     … 管理画面で決める設定（NASのどのフォルダを使うか など）
    audit_log    … 管理画面での変更の記録
    report_revisions … 報告を直す前の内容（直すたびに1行。誰でもログインなしで直せるので、戻せるように残す）
    submissions  … 送信済みのフォーム（ボタンを続けて押したときに2回保存しないため。once.py）
"""
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime

from core import lab
from rules import fields

DB_PATH = os.environ.get("DB_PATH", "/data/gyoseki.sqlite3")

# ---------------------------------------------------------------------------
# スキーマ（2026-12-04：それまでの移行1〜22を、今の形の初期スキーマ1つにまとめた）
# ---------------------------------------------------------------------------
# 新しい（空の）DBは BASELINE を1回流して作り、schema_migrations に BASELINE_VERSION を記録する。
# すでにあるDB（本番・試験環境）は、移行21まで適用済みのものだけを受け付け、そのまま使う（中身もIDも変えない）。
# これから表・列を変えるときは、MIGRATIONS に次の番号で書き足し、同じ変更を BASELINE にも書いて、BASELINE_VERSION をその番号にする
# （新しいDBは BASELINE だけで今の形になり、MIGRATIONS は既存のDBにだけ効く。同じ形になることは dev/tests/test_db_migrations.py が確かめる）。
BASELINE_VERSION = 24   # BASELINE が含んでいる移行の最後の番号（MIGRATIONS を足したら、BASELINE に同じ変更を書いてここも上げる）
MIN_EXISTING_VERSION = 21   # これ未満のDBは、先に旧版（移行1〜21を持つ版）で起動して更新してもらう

BASELINE = """
CREATE TABLE members (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    name_en TEXT DEFAULT '',          -- 英語の論文の著者欄での書き方（例: Taro Tanaka）。「／」で複数。報告フォームで著者に選んだときに入る表記
    graduation_year TEXT DEFAULT '',  -- 修了年度（例: 2025年度）
    research_fields TEXT DEFAULT '',
    data_dir TEXT DEFAULT ''          -- 研究データのフォルダ '<研究データのフォルダ>|在籍生/<氏名>'（research_data.py）
, joined_year TEXT DEFAULT '');

CREATE TABLE reports (
    id INTEGER PRIMARY KEY,
    member_name TEXT NOT NULL,
    category TEXT NOT NULL,           -- fields.CATEGORIES の A〜I
    went_on_trip INTEGER DEFAULT 0,
    title TEXT DEFAULT '',            -- 一覧表示用（fields.TITLE_KEY の設問の値）
    event_date TEXT DEFAULT '',       -- 年度・年で並べる日付（fields.DATE_KEY の設問の値）
    data TEXT NOT NULL,               -- {設問のkey: 値} のJSON
    data_dir TEXT DEFAULT '',         -- この業績のデータを置くNASのフォルダ（人の conference/・paper/ の中）
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT                   -- 管理画面で削除したら日時が入る（行は消さない）
, source_type TEXT DEFAULT 'web', source_batch_id INTEGER, source_record_key TEXT DEFAULT '', trip_id INTEGER REFERENCES trips(id), no_remind INTEGER NOT NULL DEFAULT 0);

CREATE TABLE progress (
    id INTEGER PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES members(id),
    fiscal_year INTEGER NOT NULL,     -- 資料番号は年度でリセットする
    number INTEGER NOT NULL,          -- 資料番号（001 → 1）
    title TEXT NOT NULL,
    meeting_date TEXT NOT NULL,       -- 報告会の日付
    folder TEXT NOT NULL,             -- '<研究データのフォルダ>|<人のフォルダ>/weekly progress/<年度>/<番号>'（以前は <番号>_<タイトル>）
    pptx TEXT DEFAULT '',             -- 最後に上げた最終版のファイル名（フォルダの直下）
    prev_id INTEGER,                  -- 前の資料（この資料が続きになっている資料）
    coauthor_ids TEXT DEFAULT '[]',   -- 共著者のメンバーの番号（JSON）
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
, source_later INTEGER NOT NULL DEFAULT 0, no_remind INTEGER NOT NULL DEFAULT 0);

CREATE TABLE photos (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id),
    uploader TEXT NOT NULL,
    rel_path TEXT NOT NULL,           -- attachments と同じ形（上げたときの場所）
    original_name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE events (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,               -- 行事・出張の名前（例: ソサイエティ大会）
    start_date TEXT NOT NULL,
    end_date TEXT DEFAULT '',
    place TEXT DEFAULT '',
    folder TEXT NOT NULL,             -- 写真の保存先 '<保存したときのフォルダ>|<その中の相対パス>'。行事を作ったときに決め、以後の写真は全部ここに入る
    created_by TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE choices (
    id INTEGER PRIMARY KEY,
    list_name TEXT NOT NULL,
    value TEXT NOT NULL,
    sort_order INTEGER DEFAULT 0, code TEXT NOT NULL DEFAULT '',
    UNIQUE(list_name, value)
);

CREATE TABLE settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE submissions (
    token TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    result_url TEXT DEFAULT ''
);

CREATE TABLE audit_log (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    who TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT DEFAULT ''
);

CREATE TABLE schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE stored_files (
        id INTEGER PRIMARY KEY,
        storage_root TEXT NOT NULL,
        rel_path TEXT NOT NULL,
        original_name TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        media_type TEXT DEFAULT '',
        purpose TEXT NOT NULL,
        uploader_member_id INTEGER REFERENCES members(id),
        status TEXT NOT NULL DEFAULT 'stored',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        deleted_at TEXT
    );

CREATE TABLE file_links (
        id INTEGER PRIMARY KEY,
        file_id INTEGER NOT NULL REFERENCES stored_files(id),
        target_type TEXT NOT NULL,
        target_id INTEGER NOT NULL,
        role TEXT NOT NULL,
        field_key TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        UNIQUE(file_id, target_type, target_id, role, field_key)
    );

CREATE TABLE import_batches (
        id INTEGER PRIMARY KEY,
        source_type TEXT NOT NULL,
        source_name TEXT NOT NULL,
        source_format TEXT NOT NULL,
        source_data TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'preview',
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        completed_at TEXT,
        total_rows INTEGER NOT NULL DEFAULT 0,
        imported_rows INTEGER NOT NULL DEFAULT 0,
        duplicate_rows INTEGER NOT NULL DEFAULT 0,
        review_rows INTEGER NOT NULL DEFAULT 0,
        failed_rows INTEGER NOT NULL DEFAULT 0
    );

CREATE TABLE import_rows (
        id INTEGER PRIMARY KEY,
        batch_id INTEGER NOT NULL REFERENCES import_batches(id),
        row_number INTEGER NOT NULL,
        source_record_key TEXT NOT NULL,
        natural_key TEXT NOT NULL,
        status TEXT NOT NULL,
        report_id INTEGER REFERENCES reports(id),
        raw_data TEXT NOT NULL,
        message TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        UNIQUE(batch_id, row_number)
    );

CREATE TABLE notification_events (
        id INTEGER PRIMARY KEY,
        target_type TEXT NOT NULL,
        target_id INTEGER NOT NULL,
        channel TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        last_error TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        sent_at TEXT,
        UNIQUE(target_type, target_id, channel)
    );

CREATE TABLE notification_targets (
        member_id INTEGER NOT NULL REFERENCES members(id),
        target_type TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY(member_id, target_type)
    );

CREATE TABLE member_terms (
        id INTEGER PRIMARY KEY,
        member_id INTEGER NOT NULL REFERENCES members(id),
        start_date TEXT NOT NULL,          -- この日から（'2026-04-01'）
        position TEXT DEFAULT '',          -- 職位・学年
        team TEXT DEFAULT '',              -- 班
        status TEXT NOT NULL,              -- 在籍状況（choices の member_statuses。1行目＝在籍中）
        created_at TEXT NOT NULL,
        UNIQUE(member_id, start_date)
    );

CREATE TABLE report_revisions (
        id INTEGER PRIMARY KEY,
        report_id INTEGER NOT NULL REFERENCES reports(id),
        member_name TEXT NOT NULL,
        category TEXT NOT NULL,
        went_on_trip INTEGER NOT NULL DEFAULT 0,
        title TEXT DEFAULT '',
        event_date TEXT DEFAULT '',
        data TEXT NOT NULL,
        saved_at TEXT NOT NULL,
        replaced_at TEXT NOT NULL,
        reason TEXT DEFAULT ''
    );

CREATE TABLE trips (
        id INTEGER PRIMARY KEY,
        member_name TEXT NOT NULL,
        data TEXT NOT NULL,             -- 出張先・日程・本文（fields.TRIP_FIELDS）、発表の無い出張は用件も
        cancelled_at TEXT,              -- 中止になった日時。一覧・PDF・リマインドから外す
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        deleted_at TEXT
    , no_remind INTEGER NOT NULL DEFAULT 0, data_dir TEXT DEFAULT '');

CREATE TABLE trip_revisions (
        id INTEGER PRIMARY KEY,
        trip_id INTEGER NOT NULL REFERENCES trips(id),
        member_name TEXT NOT NULL,
        data TEXT NOT NULL,
        cancelled_at TEXT,
        saved_at TEXT NOT NULL,
        replaced_at TEXT NOT NULL,
        reason TEXT DEFAULT ''
    );

CREATE TABLE nas_leftovers (
        id INTEGER PRIMARY KEY,
        unc TEXT NOT NULL,           -- 途中まで書いたかもしれないファイル（利用者に見せる形のパス）
        error TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        resolved_at TEXT,            -- 管理画面で「片付けた」を押した日時
        resolved_by TEXT DEFAULT ''
    );

CREATE UNIQUE INDEX stored_files_path_uq
        ON stored_files(storage_root, rel_path);

CREATE INDEX stored_files_status_idx
        ON stored_files(status, created_at);

CREATE INDEX file_links_target_idx
        ON file_links(target_type, target_id, created_at);

CREATE INDEX file_links_file_idx
        ON file_links(file_id, created_at);

CREATE INDEX import_rows_batch_idx ON import_rows(batch_id, status);

CREATE INDEX reports_source_idx ON reports(source_type, source_record_key);

CREATE INDEX notification_events_status_idx
        ON notification_events(status, created_at);

CREATE INDEX member_terms_member_idx ON member_terms(member_id, start_date);

CREATE INDEX report_revisions_report_idx ON report_revisions(report_id, replaced_at);

CREATE INDEX trip_revisions_trip_idx ON trip_revisions(trip_id, replaced_at);

CREATE INDEX reports_trip_idx ON reports(trip_id);

CREATE UNIQUE INDEX progress_number_uq
        ON progress(member_id, fiscal_year, number) WHERE deleted_at IS NULL;

"""

MIGRATIONS = {
    # 23：使っていない列・古いキーを1回だけ掃除する（まとめた形に合わせる。新しいDBには最初から無い）
    23: "_cleanup_unused",
    # 24：メンバーの並び順（手で入れる数字）をやめた。並びは member_sort_key で自動に決める
    24: "ALTER TABLE members DROP COLUMN sort_order",
}


def _cleanup_unused(conn):
    """notification_targets の attempts・last_sent_at と progress.summary の列、reports（と履歴）の古いキー venue_type を消す。"""
    for table, column in (("notification_targets", "attempts"), ("notification_targets", "last_sent_at"), ("progress", "summary")):
        if column in [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]:
            conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    for table in ("reports", "report_revisions"):
        conn.execute(f"UPDATE {table} SET data = json_remove(data, '$.venue_type') WHERE json_extract(data, '$.venue_type') IS NOT NULL")

def fy_of(day):
    """'2026-03-12' → 2025（4月始まり）。読めなければ None。"""
    try:
        y, m = int(day[:4]), int(day[5:7])
    except (TypeError, ValueError):
        return None
    return y if m >= 4 else y - 1


def current_fy():
    return fy_of(date.today().isoformat())


def fy_start(fy):
    return f"{fy}-04-01"


def fy_end(fy):
    return f"{fy + 1}-03-31"


def fy_view_day(fy):
    """その年度を表示するときに使う日：今の年度なら今日、過去の年度なら年度の最後の日。"""
    return date.today().isoformat() if fy >= current_fy() else fy_end(fy)


def fiscal_year(day):
    """'2026-03-12' → '2025年度'（4月始まり）。NASのフォルダ名に使う。"""
    fy = fy_of(day)
    return "年度不明" if fy is None else f"{fy}年度"


def now():
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    with connect() as conn:
        fresh = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'reports'").fetchone() is None
        if fresh:   # 新しいDB：今の形を一度に作る（BASELINE）
            conn.executescript(BASELINE)
            conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)", (BASELINE_VERSION, now()))
        applied = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
        if not fresh and max(applied, default=0) < MIN_EXISTING_VERSION:
            raise RuntimeError(f"このDBは古すぎます（移行{max(applied, default=0)}まで）。先に、移行{MIN_EXISTING_VERSION}まで持つ旧版で起動して更新してください。")
        for version in sorted(MIGRATIONS):
            if version <= max(applied, default=0):   # 移行は番号の順に進む（新しいDBは BASELINE_VERSION までを含んでいる）
                continue
            migration = MIGRATIONS[version]
            if migration.startswith("_"):  # SQLだけでは書けないもの（この上の関数）
                globals()[migration](conn)
            else:
                conn.executescript(migration)
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (version, now()),
            )
        # プルダウンの一覧が空なら、fields.py の初期値を入れる
        for list_name, (_label, values) in fields.CHOICE_LISTS.items():
            exists = conn.execute("SELECT 1 FROM choices WHERE list_name = ?", (list_name,)).fetchone()
            if not exists:
                conn.executemany(
                    "INSERT INTO choices (list_name, value, sort_order, code) VALUES (?, ?, ?, ?)",
                    [(list_name, v, i, fields.DEFAULT_CODES.get(v, "") if list_name in fields.CHOICE_CODES else "")
                     for i, v in enumerate(values)],
                )
        # 研究室の名前・大学の名前・略し方が無ければ、lab.json の初期値を入れる（あとは管理画面 /admin/lab が正。lab.py）
        have = {r["key"] for r in conn.execute("SELECT key FROM settings")}
        missing = set(lab.KEYS) - have
        if missing:
            conn.executemany("INSERT INTO settings (key, value) VALUES (?, ?)",
                             [(k, v) for k, v in lab.initial_values(missing).items() if k in missing])


# ---- 設定 ----

def get_setting(key, default=""):
    with connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key, value):
    with connect() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def save_revision(conn, report, reason=""):
    """直す前の報告（reports の行）を report_revisions に残す。直す UPDATE と同じ接続・同じ処理の中で呼ぶ。"""
    conn.execute(
        """INSERT INTO report_revisions (report_id, member_name, category, went_on_trip, title, event_date,
           data, saved_at, replaced_at, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (report["id"], report["member_name"], report["category"], report["went_on_trip"], report["title"],
         report["event_date"], report["data"], report["updated_at"], now(), reason))


def save_trip_revision(conn, trip, reason=""):
    """直す前の出張（trips の行）を trip_revisions に残す。"""
    conn.execute(
        """INSERT INTO trip_revisions (trip_id, member_name, data, cancelled_at, saved_at, replaced_at, reason)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (trip["id"], trip["member_name"], trip["data"], trip["cancelled_at"], trip["updated_at"], now(), reason))


def trip_revisions_of(trip_id):
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM trip_revisions WHERE trip_id = ? ORDER BY id DESC", (trip_id,)).fetchall()


def revisions_of(report_id):
    """その報告の直す前の内容。新しい順。"""
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM report_revisions WHERE report_id = ? ORDER BY id DESC", (report_id,)).fetchall()


def log(who, action, detail=""):
    with connect() as conn:
        conn.execute("INSERT INTO audit_log (at, who, action, detail) VALUES (?, ?, ?, ?)", (now(), who, action, detail))


# ---- メンバー・一覧 ----

def active_status():
    """在籍中を表す状態（管理画面の「在籍状況」の一覧の1行目）。"""
    statuses = choice_values("member_statuses")
    return statuses[0] if statuses else "在籍中"


# メンバーに、ある日の所属（position・team・status・term_start）を付けて読む
_WITH_TERM = """SELECT m.*, t.position AS position, t.team AS team, t.status AS status, t.start_date AS term_start
    FROM members m LEFT JOIN member_terms t ON t.id = (
        SELECT id FROM member_terms WHERE member_id = m.id AND start_date <= ?
        ORDER BY start_date DESC, id DESC LIMIT 1)"""


# メンバーの並び（全部の画面で同じ）。並びを変えたいときはこの関数
def member_sort_key(m, positions=None):
    """職位・学年の一覧（管理画面「プルダウンの一覧」）の順 → 英語表記の姓・名 → 氏名。一覧に無い・所属の無い人は後ろ。"""
    positions = positions if positions is not None else choice_values("positions")
    pos = m["position"] if "position" in m.keys() else None
    rank = positions.index(pos) if pos in positions else len(positions)
    words = (m["name_en"] or "").split("/")[0].split()
    family, given = (words[-1], " ".join(words[:-1])) if words else ("", "")
    return (rank, not words, family.lower(), given.lower(), m["name"], m["id"])


def sort_members(rows):
    positions = choice_values("positions")
    return sorted(rows, key=lambda m: member_sort_key(m, positions))


def member_rank():
    """{メンバーの番号: 今日の並びの順位}（メンバー以外の表を、メンバーの並びで並べるときに使う）。"""
    return {m["id"]: i for i, m in enumerate(members())}


def members(active_only=False, inactive_only=False, day=None):
    """メンバーと、day（既定は今日）の所属。まだ所属の始まっていない人の position・status は None。"""
    sql, params = _WITH_TERM, [day or date.today().isoformat()]
    if active_only:
        sql, params = sql + " WHERE t.status = ?", params + [active_status()]
    elif inactive_only:
        sql, params = sql + " WHERE COALESCE(t.status, '') != ?", params + [active_status()]
    with connect() as conn:
        return sort_members(conn.execute(sql, params).fetchall())


def members_in_fy(fy):
    """その年度に一度でも在籍していた人（年度の表示用）。所属はその年度を表示する日（fy_view_day）のもの。"""
    active = active_status()
    with connect() as conn:
        ids = {r["member_id"] for r in conn.execute(
            """SELECT DISTINCT member_id FROM member_terms t WHERE status = ? AND start_date <= ? AND NOT EXISTS (
                   SELECT 1 FROM member_terms u WHERE u.member_id = t.member_id AND u.start_date > t.start_date
                   AND u.start_date <= ?)
               UNION SELECT member_id FROM member_terms WHERE status = ? AND start_date BETWEEN ? AND ?""",
            (active, fy_start(fy), fy_start(fy), active, fy_start(fy), fy_end(fy)))}
    return [m for m in members(day=fy_view_day(fy)) if m["id"] in ids]


def terms(member_id):
    """所属の履歴（古い順）。"""
    with connect() as conn:
        return conn.execute("SELECT * FROM member_terms WHERE member_id = ? ORDER BY start_date, id",
                            (member_id,)).fetchall()


def terms_by_fy(member_id):
    """{年度: [その年度の所属の行（年度のはじめに続いていた行を含む）]}。人のページの経歴に使う。"""
    rows = terms(member_id)
    result = {}
    if not rows:
        return result
    for fy in range(fy_of(rows[0]["start_date"]), current_fy() + 1):
        in_fy = [r for r in rows if r["start_date"] <= fy_end(fy)]
        carried = [r for r in in_fy if r["start_date"] <= fy_start(fy)][-1:]
        within = [r for r in in_fy if fy_start(fy) < r["start_date"]]
        result[fy] = carried + within
    return result


def add_term(member_id, start_date, position, team, status):
    """所属の変化を記録する。同じ日の行があれば置き換える。"""
    with connect() as conn:
        conn.execute(
            """INSERT INTO member_terms (member_id, start_date, position, team, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(member_id, start_date) DO UPDATE SET
               position = excluded.position, team = excluded.team, status = excluded.status""",
            (member_id, start_date, position, team, status, now()))


def choice_values(list_name):
    with connect() as conn:
        rows = conn.execute(
            "SELECT value FROM choices WHERE list_name = ? ORDER BY sort_order, id", (list_name,)
        ).fetchall()
    return [r["value"] for r in rows]


def choice_codes(list_name, conn=None):
    """[(名前, 区分Aの語)]（fields.CHOICE_CODES の一覧用。語が無ければ空）。移行の中では、その接続（conn）で読む。"""
    sql = "SELECT value, code FROM choices WHERE list_name = ? ORDER BY sort_order, id"
    if conn is None:
        with connect() as own:
            rows = own.execute(sql, (list_name,)).fetchall()
    else:
        rows = conn.execute(sql, (list_name,)).fetchall()
    return [(r["value"], r["code"]) for r in rows]


def category_a_words():
    """区分Aに使える語の一覧（ファイル名規則の読み取り・Zipの取り込み・規則PDFの一覧の元）。語ごとに最初の行を採る。
    [{word, name（一覧の名前）, group（国内・国際・論文誌）, kind（conf・journal）}]。順は 国内・国際・論文誌 の一覧の順。"""
    words, seen = [], set()
    for list_name, (group, kind) in fields.CHOICE_CODES.items():
        for name, code in choice_codes(list_name):
            if code and code not in seen:
                seen.add(code)
                words.append({"word": code, "name": name, "group": group, "kind": kind})
    return words


def venue_label(name, year=""):
    """一覧の名前（「[西暦]年電子情報通信学会ソサイエティ大会」など）を、画面に出す形にする。[西暦] は year で埋める（無ければ外す）、
    [回数]・[都市名] など人が書き換える所は「…」にする。画面に一覧の名前を出すときは、ここを通す（印をそのまま出さない）。"""
    text = name.replace("[西暦]", str(year) if year else "")
    return re.sub(r"\[[^\]]+\]", "…", text).strip()


def venue_list_label(name):
    """一覧の名前を、年を決めずに見せる形にする（ファイル名のルールの一覧・規則のPDF）。「[西暦]年」「[西暦]年度」「[西暦] 」は消し、
    ほかの [回数]・[都市名] などは「…」（venue_label）。"""
    text = re.sub(r"\[西暦\](年度|年)?\s*", "", name)
    return re.sub(r"\s+([,、])", r"\1", venue_label(text))


def _name_regex(name):
    """一覧の名前を照合の形にする：[西暦] は4桁、ほかの [回数]・[都市名] などは任意の文字。"""
    pattern = re.escape(name)
    pattern = pattern.replace(re.escape("[西暦]"), r"\d{4}")
    return re.sub(r"\\\[[^\]]+\\\]", ".+", pattern)


def category_a_word_for(text, kind=None, conn=None, loose=False):
    """業績の会議名・雑誌名・出張の用件の文字が、一覧のどの行の学会か。その行の区分Aの語を返す（当たらなければ ""）。
    保存した名前は [西暦] などが埋まっているので、一覧の名前の [ ] は読み替えて照らす（名前が一覧の行と同じ形のものだけ当たる）。
    loose=True のときだけ、固定の文字（4字以上）が全部入っている、または名前の最後の（略称。4字以上）が入っているものも当てる
    （発表の無い出張の用件のように、自由に短く書いたもの用。あいまいなので、業績の結び付けには使わない）。語を持たない行は当たらない。"""
    text = " ".join((text or "").split())
    if not text:
        return ""
    for list_name, (_group, k) in fields.CHOICE_CODES.items():
        if kind and k != kind:
            continue
        for name, code in choice_codes(list_name, conn):
            if not code:
                continue
            if text == name or re.fullmatch(_name_regex(name), text):
                return code
    if not loose:
        return ""
    for list_name, (_group, k) in fields.CHOICE_CODES.items():
        if kind and k != kind:
            continue
        for name, code in choice_codes(list_name, conn):
            parts = [x.strip() for x in re.split(r"\[[^\]]+\]", name) if len(x.strip()) >= 4]
            if code and parts and all(x in text for x in parts):
                return code
    for list_name, (_group, k) in fields.CHOICE_CODES.items():   # 名前の最後の（略称）が入っていれば同じ学会（出張の用件など、短く書いたもの）
        if kind and k != kind:
            continue
        for name, code in choice_codes(list_name, conn):
            m = re.search(r"\(([^()]{4,})\)\s*$", name)
            if code and m and m.group(1).lower() in text.lower():
                return code
    return ""


# ---- 業績・出張報告 ----

def find_same_report(conn, member_name, category, event_date, title, exclude_id=None):
    """同じ人・種類・日付・題目の業績（削除したものは除く）。二重登録の判定はここ1か所
    （CSV取り込み importer._judge と、Webの登録画面の警告 validate.report_warnings が使う）。無ければ None。"""
    return conn.execute(
        """SELECT id FROM reports WHERE member_name=? AND category=? AND event_date=? AND title=?
           AND deleted_at IS NULL AND id IS NOT ? ORDER BY id LIMIT 1""",
        (member_name, category, event_date, title, exclude_id)).fetchone()


def report_code(row):
    """この業績が結び付いている区分Aの語。"" はまだ決めていない、NO_CODE（-）は「一覧にない」と決めた、種類が対象外なら None。"""
    key = fields.code_key(row["category"])
    return report_data(row).get(key, "") if key else None


def unlinked_reports():
    """管理画面「会議名の結び付け」に出す業績（A・B・C）。新しい順。
    [(行, 理由)]：理由は "empty"（まだ決めていない）か "orphan"（結び付いた語が、今の一覧に無い。語を書き換えた・行を消した）。"""
    words = {w["word"] for w in category_a_words()}
    with connect() as conn:
        rows = conn.execute("SELECT * FROM reports WHERE deleted_at IS NULL AND category IN ('A', 'B', 'C') "
                            "ORDER BY event_date DESC, id DESC").fetchall()
    out = []
    for r in rows:
        code = report_code(r)
        if not code:
            out.append((r, "empty"))
        elif code != fields.NO_CODE and code not in words:
            out.append((r, "orphan"))
    return out


def reports_using_codes(codes):
    """この区分Aの語で結び付いている業績の件数（一覧の語を書き換える・消すときの警告用）。"""
    codes = set(codes)
    n = 0
    with connect() as conn:
        for r in conn.execute("SELECT category, data FROM reports WHERE deleted_at IS NULL AND category IN ('A', 'B', 'C')"):
            key = fields.code_key(r["category"])
            if json.loads(r["data"]).get(key) in codes:
                n += 1
    return n


def code_renames(old_pairs, new_pairs, words_now):
    """一覧の保存で、同じ名前の行の語だけが変わったもの {前の語: 新しい語}。
    前の語が保存の後も一覧のどこかに残っている（別名の行など）・空・NO_CODE・付け替え先が2つに割れるものは入れない（付け替えない）。"""
    new = {name: code for name, code in new_pairs}
    found = {}
    for name, old in old_pairs:
        code = new.get(name, "")
        if old and code and old != code and old != fields.NO_CODE and old not in words_now:
            found.setdefault(old, set()).add(code)
    return {old: codes.pop() for old, codes in found.items() if len(codes) == 1}


def rename_report_codes(renames, who):
    """区分Aの語を書き換えたとき、前の語で結び付いていた業績を新しい語に付け替える（結び付けを切らないため）。
    直す前の内容は report_revisions に残す。付け替えた件数を返す。語の書き換えはここ1か所（管理画面の一覧の保存が呼ぶ）。"""
    if not renames:
        return 0
    n = 0
    with connect() as conn:
        for r in conn.execute("SELECT * FROM reports WHERE deleted_at IS NULL AND category IN ('A', 'B', 'C')").fetchall():
            key = fields.code_key(r["category"])
            d = report_data(r)
            if d.get(key) in renames:
                save_revision(conn, r, "区分Aの語を書き換える前")
                d[key] = renames[d[key]]
                conn.execute("UPDATE reports SET data = ?, updated_at = ? WHERE id = ?",
                             (json.dumps(d, ensure_ascii=False), now(), r["id"]))
                n += 1
    log(who, "区分Aの語の付け替え", "、".join(f"{a}→{b}" for a, b in sorted(renames.items())) + f"（業績{n}件）")
    return n


def set_report_code(report_id, code, who):
    """業績に、区分Aの語（または NO_CODE）を結び付ける。語は一覧にあるものだけ。直す前の内容は report_revisions に残す。"""
    with connect() as conn:
        row = report(report_id, conn)
        key = fields.code_key(row["category"]) if row else ""
        if not key:
            raise ValueError("この業績は結び付けの対象ではありません。")
        if code != fields.NO_CODE and code not in {w["word"] for w in category_a_words()}:
            raise ValueError("一覧にない語です。")
        save_revision(conn, row, "会議名の結び付けを決める前")
        d = report_data(row)
        d[key] = code
        conn.execute("UPDATE reports SET data = ?, updated_at = ? WHERE id = ?",
                     (json.dumps(d, ensure_ascii=False), now(), report_id))
    log(who, "会議名の結び付け", f"業績{report_id}: {code}")


def report_data(row):
    return json.loads(row["data"]) if row else {}


def active_reports():
    """削除していない業績の全部（日付の新しい順）。一覧・管理画面の削除の画面が使う。"""
    with connect() as conn:
        return conn.execute("SELECT * FROM reports WHERE deleted_at IS NULL ORDER BY event_date DESC, id DESC").fetchall()


def events():
    """行事（写真のまとまり）の全部（初日の新しい順）。行事の一覧・管理画面の行事の修正が使う。"""
    with connect() as conn:
        return conn.execute("SELECT * FROM events ORDER BY start_date DESC, id DESC").fetchall()


def report(report_id, conn=None):
    """削除していない業績1件（無ければ None）。業績を番号で引くときは、どこからでもここを使う。"""
    sql = "SELECT * FROM reports WHERE id = ? AND deleted_at IS NULL"
    if conn is not None:
        return conn.execute(sql, (report_id,)).fetchone()
    with connect() as c:
        return c.execute(sql, (report_id,)).fetchone()


def awards_of(report_id, conn=None):
    """その論文・発表につながった受賞（E。値の award_for が元の業績の番号）。日付の古い順。
    業績の画面・通知・受賞の二重登録の確認が、すべてここを使う（2026-12-06 まで3か所に同じ問い合わせがあった）。"""
    sql = ("SELECT * FROM reports WHERE deleted_at IS NULL AND category = 'E' "
           "AND json_extract(data, '$.award_for') = ? ORDER BY event_date, id")
    if conn is not None:
        return conn.execute(sql, (str(report_id),)).fetchall()
    with connect() as c:
        return c.execute(sql, (str(report_id),)).fetchall()


def attachments_of(report_id):
    with connect() as conn:
        return conn.execute(
            """SELECT sf.id AS file_id, sf.original_name, fl.field_key, sf.storage_root || '|' || sf.rel_path AS rel_path
               FROM file_links fl JOIN stored_files sf ON sf.id = fl.file_id
               WHERE fl.target_type = 'report' AND fl.target_id = ? AND fl.role = 'attachment'
                 AND sf.deleted_at IS NULL
               ORDER BY fl.id""", (report_id,)
        ).fetchall()


def add_stored_file(storage_root, rel_path, original_name, size_bytes, purpose,
                    uploader_member_id=None, target_type=None, target_id=None,
                    role="", field_key=""):
    """保存済みファイルを記録し、必要なら汎用リンクを作る。

    NAS上のファイル保存は呼び出し側で完了している前提。
    """
    timestamp = now()
    with connect() as conn:
        row = conn.execute(
            """SELECT id FROM stored_files
               WHERE storage_root = ? AND rel_path = ?""",
            (storage_root, rel_path),
        ).fetchone()
        if row:
            file_id = row["id"]
            conn.execute(
                """UPDATE stored_files
                   SET original_name = ?, size_bytes = ?, purpose = ?,
                       uploader_member_id = ?, status = 'stored',
                       updated_at = ?, deleted_at = NULL
                   WHERE id = ?""",
                (original_name, size_bytes, purpose, uploader_member_id, timestamp, file_id),
            )
        else:
            cur = conn.execute(
                """INSERT INTO stored_files
                   (storage_root, rel_path, original_name, size_bytes, purpose,
                    uploader_member_id, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'stored', ?, ?)""",
                (storage_root, rel_path, original_name, size_bytes, purpose,
                 uploader_member_id, timestamp, timestamp),
            )
            file_id = cur.lastrowid
        if target_type and target_id is not None:
            conn.execute(
                """INSERT OR IGNORE INTO file_links
                   (file_id, target_type, target_id, role, field_key, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (file_id, target_type, target_id, role, field_key, timestamp),
            )
    return file_id


def file_links_for(target_type, target_id):
    with connect() as conn:
        return conn.execute(
            """SELECT sf.*, fl.target_type, fl.target_id, fl.role, fl.field_key
               FROM file_links fl JOIN stored_files sf ON sf.id = fl.file_id
               WHERE fl.target_type = ? AND fl.target_id = ?
               ORDER BY fl.created_at, fl.id""",
            (target_type, target_id),
        ).fetchall()


def remove_stored_file(storage_root, rel_path):
    """NAS側の削除に合わせ、共通ファイル記録と関連付けを消す。"""
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM stored_files WHERE storage_root=? AND rel_path=?",
            (storage_root, rel_path),
        ).fetchone()
        if not row:
            return
        conn.execute("DELETE FROM file_links WHERE file_id=?", (row["id"],))
        conn.execute("DELETE FROM stored_files WHERE id=?", (row["id"],))


def member(member_id, day=None):
    with connect() as conn:
        return conn.execute(_WITH_TERM + " WHERE m.id = ?",
                            (day or date.today().isoformat(), member_id)).fetchone()


# 「リマインドに載せない」を付け外しできる記録（表の名前 → 記録に残すときの名前）
NO_REMIND_TABLES = {"reports": "報告", "progress": "進捗資料", "trips": "出張"}


def set_no_remind(table, row_id, value, who):
    """項目ごとの「リマインドに載せない」を付け外しする。変更の記録（/admin/log）に残す。"""
    if table not in NO_REMIND_TABLES:
        raise ValueError(table)
    with connect() as conn:
        conn.execute(f"UPDATE {table} SET no_remind = ? WHERE id = ?", (1 if value else 0, row_id))
    log(who, "リマインドに載せない" if value else "リマインドに戻す", f"{NO_REMIND_TABLES[table]} id={row_id}")
