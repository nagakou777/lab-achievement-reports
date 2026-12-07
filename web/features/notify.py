"""Teams への通知（任意）。.env の TEAMS_WEBHOOK_URL が空なら何もしない。

送信形式は、研究室の「週間予定の自動化」（GAS の sendLabScheduleToWebhook）に合わせる:
    POST <TEAMS_WEBHOOK_URL>
    Content-Type: application/json
    {"text": "<HTMLの文字列>"}

受け取る側は Teams の「ワークフロー」（Power Automate）で、
「Webhook を受け取る → text をチャネルに投稿する」流れになっている。
本文は HTML として表示されるので、改行は <br>、太字は <b>、文字の大きさは
<span style="font-size:20px;"> で書く（週間予定と同じ書き方）。
フォームに入力された文字は html.escape してから入れる（<script> などをそのまま流さない）。

TEAMS_WEBHOOK_FORMAT=adaptive にすると、Microsoft 標準テンプレート
「Webhook 要求を受信したらチャネルに投稿する」向けのアダプティブカードで送る。
"""
import html
from collections import namedtuple
import json
import os
import threading
import time
import urllib.request
import uuid
from datetime import datetime, timedelta

from rules import citation
from core import db
from rules import fields
from features import research_data

WEBHOOK_URL = os.environ.get("TEAMS_WEBHOOK_URL", "")
WEBHOOK_FORMAT = os.environ.get("TEAMS_WEBHOOK_FORMAT", "text")
# 通知に報告の画面へのリンクを付けるなら、ブラウザから開くときのURL（例: http://172.28.x.x:8020）
APP_BASE_URL = os.environ.get("APP_BASE_URL", "").rstrip("/")


def _size(text, px):
    return f'<span style="font-size:{px}px;">{text}</span>'


# 種類 I（学内発表）は業績ではないので、業績の通知は送らない（NO_NOTICE_CATEGORIES）。
# 業績・出張の通知は、それぞれ1回だけ送る（notification_events の target_type・channel で見分ける）。
#   業績                    … ('report', 業績の番号, 'teams')        「業績報告」
#   出張を登録した          … ('trip', 出張の番号, 'teams-trip-plan') 「出張の予定」。出発前に出張を登録したとき
#   出張報告のファイルを出した … ('trip', 出張の番号, 'teams-trip')      「出張報告」。Word などを最初に出したときに1回送る（2026-11-18）
# 業績と出張の通知を同じ保存で送るときは、出張の通知に発表を載せ、業績の通知は送らない（status='merged'）。
# 中止にした出張には送らない。送れなかった（failed）ものは、その報告・出張を直して保存したときに送り直す。
# 送っている途中（pending）のものも済みとみなす（続けて保存したときに2通送らないように）。
# 通知の分け方を変えたいときは _trip_channel、文面は build_report_html・build_trip_html を直す。
# I（学内発表）は業績ではないので、「業績報告」もリマインドも送らない。I の発表で出張したときの出張の通知は、ほかと同じ
NO_NOTICE_CATEGORIES = ("I",)
DONE = ("sent", "merged", "pending")


def _done_channels(conn, target_type, target_id):
    return {r["channel"] for r in conn.execute(
        f"SELECT channel FROM notification_events WHERE target_type=? AND target_id=? AND status IN {DONE}",
        (target_type, target_id))}


def _event(conn, target_type, target_id, channel, status="pending"):
    conn.execute(
        """INSERT INTO notification_events (target_type, target_id, channel, status, created_at)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(target_type, target_id, channel) DO UPDATE SET status=excluded.status""",
        (target_type, target_id, channel, status, db.now()))
    return conn.execute("SELECT id FROM notification_events WHERE target_type=? AND target_id=? AND channel=?",
                        (target_type, target_id, channel)).fetchone()["id"]


def _trip_channel(conn, trip, submitted=False):
    """今送るべき出張の通知の channel。送らない（送り済み・中止）なら None。submitted は報告のファイルを出したとき。"""
    if trip is None or trip["cancelled_at"] or trip["deleted_at"]:
        return None
    channel = "teams-trip" if submitted else "teams-trip-plan"
    done = _done_channels(conn, "trip", trip["id"])
    # 報告の通知まで送った出張は、予定の通知はもう送らない
    if channel in done or (channel == "teams-trip-plan" and "teams-trip" in done):
        return None
    return channel


def _send_trip(conn, trip, sends, submitted=False):
    """出張の通知を送る分に足す（必要なら）。足したら True。"""
    channel = _trip_channel(conn, trip, submitted)
    if not channel:
        return False
    reports = conn.execute("SELECT * FROM reports WHERE trip_id=? AND deleted_at IS NULL ORDER BY event_date, id",
                           (trip["id"],)).fetchall()
    awards = {r["id"]: db.awards_of(r["id"], conn) for r in reports}
    event_id = _event(conn, "trip", trip["id"], channel)
    sends.append((build_trip_html(trip, reports, plan=channel == "teams-trip-plan", awards=awards), event_id))
    _merge_awards(conn, [a for rows in awards.values() for a in rows])
    return True


def _merge_awards(conn, awards):
    """発表・出張の通知に載せた受賞は、受賞だけの通知を送らない（status='merged'）。"""
    for a in awards:
        if "teams" not in _done_channels(conn, "report", a["id"]):
            _event(conn, "report", a["id"], "teams", "merged")


def _flush(sends):
    """送るのは記録を commit してから（送信側のスレッドが同じ行を更新するため）。"""
    for args in sends:
        threading.Thread(target=_post, args=args, daemon=True).start()


def report_saved(report_id):
    """業績を出した・直したとき。
    出張につながっていれば出張の通知に、そうでなければ業績報告に、発表（引用文）と受賞を載せて送る。
    発表の通知を送った後に受賞を足したときは、受賞だけの業績報告を送る（受賞の対象を載せる）。"""
    if not WEBHOOK_URL:
        return
    sends = []
    with db.connect() as conn:
        report = conn.execute("SELECT * FROM reports WHERE id=?", (report_id,)).fetchone()
        trip = conn.execute("SELECT * FROM trips WHERE id=?", (report["trip_id"],)).fetchone() \
            if report["trip_id"] else None
        report_done = "teams" in _done_channels(conn, "report", report_id)
        awards = db.awards_of(report_id, conn) if report["category"] in fields.AWARD_SOURCES else []
        if _send_trip(conn, trip, sends):
            if not report_done:
                _event(conn, "report", report_id, "teams", "merged")
        elif not report_done and report["category"] not in NO_NOTICE_CATEGORIES:
            event_id = _event(conn, "report", report_id, "teams")
            sends.append((build_report_html(
                member_name=report["member_name"], category_name=fields.CATEGORY_NAMES.get(report["category"], ""),
                title=report["title"], report_id=report_id, award_for=_award_source_title(conn, report),
                cite=_cite(report), awards=awards), event_id))
            _merge_awards(conn, awards)
        for a in awards:  # 発表の通知はもう送ってあり、後から足した受賞
            if "teams" not in _done_channels(conn, "report", a["id"]):
                event_id = _event(conn, "report", a["id"], "teams")
                sends.append((build_report_html(
                    member_name=a["member_name"], category_name=fields.CATEGORY_NAMES.get("E", ""),
                    title=a["title"], report_id=a["id"], award_for=_award_source_title(conn, a),
                    awards=[a]), event_id))
    _flush(sends)


def _cite(report):
    """通知に載せる発表の文（研究室誌・HPの引用文。引用文の無い種類は題目）。"""
    d = db.report_data(report)
    return citation.cite(report["category"], d) if report["category"] in fields.CITED else (report["title"] or "")


def _award_line(award):
    d = db.report_data(award)
    return f"受賞 / Award: {_esc(d.get('award_name', ''))}（{_esc(d.get('awarded_on', ''))}）<br>"


def _award_source_title(conn, report):
    """受賞（E）がつながった元の論文・発表の題目と場（なければ空）。"""
    source_id = db.report_data(report).get("award_for", "") if report["category"] == "E" else ""
    source = db.report(int(source_id), conn) if str(source_id).isdigit() else None
    if not source:
        return ""
    d = db.report_data(source)
    venue = d.get("conference") or d.get("event") or d.get("journal") or ""
    return f"{source['title']}（{venue}）" if venue else source["title"]


def trip_saved(trip_id, submitted=False):
    """出張の画面で出した・直したとき（発表の無い出張）と、報告のファイルを出したとき（submitted=True）。"""
    if not WEBHOOK_URL:
        return
    sends = []
    with db.connect() as conn:
        _send_trip(conn, conn.execute("SELECT * FROM trips WHERE id=?", (trip_id,)).fetchone(), sends, submitted)
    _flush(sends)


def configure_targets(member_ids_by_type):
    with db.connect() as conn:
        conn.execute("DELETE FROM notification_targets")
        for target_type, member_ids in member_ids_by_type.items():
            for member_id in member_ids:
                conn.execute(
                    """INSERT INTO notification_targets (member_id, target_type)
                       VALUES (?, ?)""", (member_id, target_type))


def _link(path, label):
    """画面へのリンク（.env の APP_BASE_URL があるときだけ）。"""
    if not APP_BASE_URL:
        return ""
    url = html.escape(APP_BASE_URL + path)
    return f'<br><a href="{url}">{label}</a><br>'


def _inline_link(path, label):
    """一覧の行の終わりに付けるリンク（APP_BASE_URL が無ければ付けない）。"""
    if not APP_BASE_URL:
        return ""
    return f' → <a href="{html.escape(APP_BASE_URL + path)}">{label}</a>'


# ---------------------------------------------------------------------------
# 週1回のまとめたリマインド
#   その週の最初の判定（平日の9〜18時。普段は月曜の9時台）に1通だけ送る。載せるものが無ければ送らない。
#   直されるまで毎週載る（回数の上限は無い）。項目ごとの「リマインドに載せない」（no_remind）が付いたものは外す。
#   ページ・出張報告の本文は、まだ書けない時期にはリマインドに載せない。載せ始める日は、登録されたデータ（発行月・
#   発表日・帰着日）から決める（*_remind_from）。フォームで「載せない」を選ばせると皆が付けるので、フォームには置かない。
#   分かりきっていない例外（ページ番号の無い会議など）は、報告の画面の「載せない」で外す。
#   修了・転出した人の分、取り込んだ過去の業績は載せない。
#   載せるものを変えたいときは weekly_items の中の、その項目の関数（_due_progress など）。
#   送った週は notification_events の ('digest', 年×100＋週, 'teams-digest') で見分ける（送れなかったら次の判定で送り直す）。
# ---------------------------------------------------------------------------

REMIND_HOURS = range(9, 18)     # リマインドを送ってよい時間：平日の 9時〜18時（判定は1時間ごと）。祝日は見ていない
REMIND_WEEKDAYS = range(0, 5)  # 月〜金
PROGRESS_GAP_DAYS = 7          # 進捗資料：この日数、新しく出ていなければ載せる（管理画面で選んだ人だけ）
TRIP_BODY_AFTER_DAYS = 3       # 出張報告のファイルが無いとき：帰着日のこの日数後から載せる（期限ではなくリマインドの開始。2026-11-18）
PAGES_AFTER_DAYS = 14          # 国際会議のページ未記入：会が終わって（会期の終わり）この日数後から載せる（論文誌は発行月から）


def in_remind_hours(now=None):
    now = now or datetime.now()
    return now.weekday() in REMIND_WEEKDAYS and now.hour in REMIND_HOURS


def _week_key(now):
    year, week, _ = now.isocalendar()
    return year * 100 + week


def _active_names():
    return {m["name"]: m for m in db.members(active_only=True)}


def _short_date(iso):
    """2026-10-20 → 10/20"""
    try:
        d = datetime.fromisoformat(iso[:10])
    except (TypeError, ValueError):
        return iso or ""
    return f"{d.month}/{d.day}"


def _days_after(iso, days):
    try:
        return (datetime.fromisoformat(iso[:10]) + timedelta(days=days)).date().isoformat()
    except (TypeError, ValueError):
        return ""


def pages_remind_from(conn, report, data):
    """ページ未記入をリマインドに載せ始める日（2026-11-01 の形）。日付が無くて決められなければ ""（載せない）。
    論文誌：発行月の1日。国際会議：会が終わった日（会期の終わり・発表日・つながった出張の帰着日のうち遅い日）の
    PAGES_AFTER_DAYS 日後。"""
    if report["category"] == "A":
        month = (data.get("published") or "")[:7]
        return f"{month}-01" if len(month) == 7 else ""
    end = max(data.get("presented_on") or "", data.get("period_end") or "")
    if report["trip_id"]:
        trip = conn.execute("SELECT data FROM trips WHERE id = ? AND deleted_at IS NULL", (report["trip_id"],)).fetchone()
        trip_end = json.loads(trip["data"] or "{}").get("trip_end", "") if trip else ""
        end = max(end, trip_end or "")
    return _days_after(end, PAGES_AFTER_DAYS) if end else ""


def trip_body_remind_from(data):
    """出張報告が出ていないとき、リマインドに載せ始める日：帰着日の TRIP_BODY_AFTER_DAYS 日後。"""
    return _days_after(data.get("trip_end") or "", TRIP_BODY_AFTER_DAYS)


class Due(namedtuple("Due", "name text path label")):
    """出ていないもの1件：誰の・何が・どの画面（path）で・リンクの文字。Teams（_html）と人のページ（due_for_member）が同じ判定を使う。"""

    def html(self):
        return f"{_esc(self.name)}：{_esc(self.text)}" + _inline_link(self.path, self.label)


def _html_of(fn):
    """Due の一覧を返す関数を、Teams用のHTMLの行を返す関数にする（試験や管理画面が使う形）。"""
    def wrapped(conn, now):
        return [d.html() for d in fn(conn, now)]
    wrapped.__name__, wrapped.__doc__ = fn.__name__.replace("_items", "_due"), fn.__doc__
    return wrapped


def _items_progress(conn, now, only=None):
    """進捗資料が PROGRESS_GAP_DAYS 日以上出ていない人（管理画面の「リマインドを送る人」で選んだ、在籍中の人）。"""
    since = (now - timedelta(days=PROGRESS_GAP_DAYS)).isoformat(timespec="seconds")
    active_ids = {m["id"] for m in db.members(active_only=True)}
    items = []
    rank = db.member_rank()   # メンバーの並び（db.member_sort_key）
    targets = conn.execute("""SELECT t.member_id, m.name FROM notification_targets t JOIN members m ON m.id = t.member_id
                              WHERE t.enabled = 1 AND t.target_type = 'progress'""").fetchall()
    for t in sorted(targets, key=lambda r: rank.get(r["member_id"], len(rank))):
        if t["member_id"] not in active_ids or (only and t["name"] != only):
            continue
        last = conn.execute("""SELECT number, meeting_date, created_at FROM progress
                               WHERE member_id = ? AND deleted_at IS NULL ORDER BY created_at DESC LIMIT 1""",
                            (t["member_id"],)).fetchone()
        if last and last["created_at"] >= since:
            continue
        what = f"最後は {_short_date(last['meeting_date'])}（{last['number']:03d}）" if last else "まだ1つも出ていません"
        items.append(Due(t["name"], what, f"/progress/new?member={t['member_id']}", "提出する"))
    return items


def _items_progress_data(conn, now, only=None):
    """「元データは後で足す」で上げて、まだ元データの無い進捗資料。"""
    active_ids = {m["id"] for m in db.members(active_only=True)}
    items = []
    for p in conn.execute("""SELECT p.*, m.name FROM progress p JOIN members m ON m.id = p.member_id
                             WHERE p.deleted_at IS NULL AND p.source_later = 1 AND p.no_remind = 0
                             ORDER BY p.meeting_date, p.id"""):
        if p["member_id"] in active_ids and not (only and p["name"] != only):
            items.append(Due(p["name"], f"{p['number']:03d}（{_short_date(p['meeting_date'])}）", f"/progress/{p['id']}", "元データを足す"))
    return items


def _items_trip_body(conn, now, only=None):
    """帰着日の TRIP_BODY_AFTER_DAYS 日後になっても、出張報告のファイルが出ていない出張（中止は除く）。
    出したかどうかは、NASの出張フォルダにファイルがあるか（README以外）で決める（NASを正とする）。
    NASを読めない間は、その出張は載せない。"""
    today = now.date().isoformat()
    active = _active_names()
    items = []
    for trip in conn.execute(
            """SELECT * FROM trips
               WHERE deleted_at IS NULL AND cancelled_at IS NULL AND no_remind = 0
               ORDER BY json_extract(data, '$.trip_end'), id"""):
        d = json.loads(trip["data"] or "{}")
        start = trip_body_remind_from(d)
        if trip["member_name"] not in active or not start or start > today or (only and trip["member_name"] != only):
            continue
        if trip["data_dir"]:
            check = research_data.check_trip_folder(trip["data_dir"])
            if check.get("error") or check["submitted"]:
                continue
        items.append(Due(trip["member_name"], f"{d.get('trip_place', '')}（帰着 {_short_date(d.get('trip_end', ''))}）",
                         f"/trips/{trip['id']}", "報告を出す"))
    return items


def _items_pages(conn, now, only=None):
    """業績のページ未記入（載せ始める日は pages_remind_from）。取り込んだものは除く。"""
    today = now.date().isoformat()
    active = _active_names()
    imported = {r["report_id"] for r in conn.execute("SELECT report_id FROM import_rows WHERE report_id IS NOT NULL")}
    items = []
    for r in conn.execute("""SELECT * FROM reports WHERE deleted_at IS NULL AND no_remind = 0
                             AND category IN ('A', 'B') ORDER BY event_date, id"""):
        if r["id"] in imported or r["member_name"] not in active or (only and r["member_name"] != only):
            continue
        d = db.report_data(r)
        missing = fields.pages_missing(r["category"], d)
        if not missing:
            continue
        start = pages_remind_from(conn, r, d)
        if not start or start > today:
            continue
        venue = d.get("journal") or d.get("conference") or ""
        items.append(Due(r["member_name"], f"「{r['title']}」{venue}（{'、'.join(missing)}）", f"/reports/{r['id']}/edit", "直す"))
    return items


_due_progress = _html_of(_items_progress)
_due_progress_data = _html_of(_items_progress_data)
_due_trip_body = _html_of(_items_trip_body)
_due_pages = _html_of(_items_pages)


# まとめたリマインドの項目（見出し, 関数）。この順に並べる
WEEKLY_SECTIONS = [
    ("進捗資料（7日以上出ていない）", _due_progress),
    ("進捗資料の元データがまだ", _due_progress_data),
    ("出張報告がまだ（Wordなどを出す）", _due_trip_body),
    ("業績のページ未記入", _due_pages),
]
# 人ごとの「出ていないもの」の項目（見出し, 英語の見出し, Due を返す関数）。判定は上の WEEKLY_SECTIONS と同じ関数（_items_*）を使う
PERSONAL_SECTIONS = [
    ("進捗資料（7日以上出ていない）", "Progress material (none for 7+ days)", _items_progress),
    ("進捗資料の元データがまだ", "Source data still missing", _items_progress_data),
    ("出張報告がまだ", "Trip report not yet submitted", _items_trip_body),
    ("業績のページ未記入", "Pages not yet filled in", _items_pages),
]


def due_for_member(member_name, now=None):
    """その人の「出ていないもの」：[(見出し, 英語の見出し, [Due, …]), …]（空の項目は除く）。Teamsのリマインドと同じ判定。
    人のページ（/members/<番号>）が使う。載せない印（リマインドに載せない）が付いたものと、修了した人の分は出ない。"""
    now = now or datetime.now()
    with db.connect() as conn:
        sections = [(ja, en, fn(conn, now, only=member_name)) for ja, en, fn in PERSONAL_SECTIONS]
    return [(ja, en, items) for ja, en, items in sections if items]


def weekly_items(now=None):
    """まとめたリマインドに載せるもの：[(見出し, [行のHTML, …]), …]（空の項目は除く）。"""
    now = now or datetime.now()
    with db.connect() as conn:
        sections = [(title, fn(conn, now)) for title, fn in WEEKLY_SECTIONS]
    return [(title, rows) for title, rows in sections if rows]


def weekly_html(sections, now):
    monday = (now - timedelta(days=now.weekday())).date().isoformat()
    text = f"<b>{_size('今週のリマインド / Weekly Reminder', 20)}</b>（{_short_date(monday)}〜）<br>"
    for title, rows in sections:
        text += "<br>" + _size(f"■ {title}", 15) + "<br>" + "".join(f"・{row}<br>" for row in rows)
    text += "<br>直したものは、次の週から載りません。載せなくてよいものは、その画面の「リマインドに載せない」にチェックしてください。"
    return text


def run_reminders(now=None):
    """1時間ごとに呼ぶ。その週にまだ送っていなければ、まとめたリマインドを1通送る。"""
    now = now or datetime.now()
    if not WEBHOOK_URL or not in_remind_hours(now):
        return
    key = _week_key(now)
    with db.connect() as conn:
        done = conn.execute("""SELECT status FROM notification_events
                               WHERE target_type = 'digest' AND target_id = ? AND channel = 'teams-digest'""",
                            (key,)).fetchone()
    if done and done["status"] != "failed":
        return
    sections = weekly_items(now)
    if not sections:
        return
    with db.connect() as conn:
        if done:  # 送れなかった週は、次の判定で送り直す
            conn.execute("""UPDATE notification_events SET status = 'pending', created_at = ?
                            WHERE target_type = 'digest' AND target_id = ? AND channel = 'teams-digest'""",
                         (db.now(), key))
            event_id = conn.execute("""SELECT id FROM notification_events WHERE target_type = 'digest'
                                       AND target_id = ? AND channel = 'teams-digest'""", (key,)).fetchone()["id"]
        else:
            event_id = _event(conn, "digest", key, "teams-digest")
    # 送るのは記録をcommitしてから（送信側のスレッドが同じ行を更新するため）
    threading.Thread(target=_post, args=(weekly_html(sections, now), event_id), daemon=True).start()


def reminder_loop():
    while True:
        try:
            run_reminders()
        except Exception as err:
            print(f"提出リマインドの確認に失敗: {err}", flush=True)
        time.sleep(3600)


def _esc(text):
    """入力された文字を HTML として安全にし、改行を <br> にする。"""
    return html.escape(text or "").replace("\n", "<br>")


def build_report_html(member_name, category_name, title, report_id=None, award_for="", cite="", awards=()):
    """業績の通知の本文（HTML）。週間予定と同じく日本語／英語を併記する。
    cite：発表・論文の引用文（あれば題目の代わりに載せる）。awards：つながった受賞（E の行）。"""
    text = "<b>" + _size("業績報告 / Achievement Report", 20) + "</b><br>"
    text += f"報告者 / Reporter: {_esc(member_name)}<br>"
    text += f"種類 / Type: {_esc(category_name)}<br>"
    if cite:
        text += f"{_esc(cite)}<br>"
    elif title:
        text += f"題目 / Title: {_esc(title)}<br>"
    if award_for:  # 受賞（E）を元の論文・発表につないだとき
        text += f"受賞の対象 / Awarded for: {_esc(award_for)}<br>"
    for a in awards:
        text += _award_line(a)
    if report_id:
        text += _link(f"/reports/{report_id}", "報告を見る / Open")
    return text


def build_trip_html(trip, reports, plan=False, awards=None):
    """出張の通知の本文（HTML）。plan=True は、出張を登録したときの最初の通知（出張の予定）。
    つながった発表は、種類と引用文（研究室誌・HPに載る文）で載せ、その発表の受賞も載せる。"""
    d = json.loads(trip["data"] or "{}")
    heading = "出張の予定 / Business Trip Plan" if plan else "出張報告 / Business Trip Report"
    text = "<b>" + _size(heading, 20) + "</b><br>"
    text += f"報告者 / Reporter: {_esc(trip['member_name'])}<br>"
    start, end = d.get("trip_start", ""), d.get("trip_end", "")
    period = start if start == end or not end else f"{start} 〜 {end}"
    text += f"出張先 / Destination: {_esc(d.get('trip_place', ''))}（{_esc(period)}）<br>"
    for r in reports:
        text += f"<br>発表 / Presentation（{_esc(fields.CATEGORY_NAMES.get(r['category'], ''))}）<br>{_esc(_cite(r))}<br>"
        for a in (awards or {}).get(r["id"], []):
            text += _award_line(a)
    if not reports and d.get("purpose"):
        text += f"用件 / Purpose: {_esc(d.get('purpose'))}<br>"
    if plan:
        text += "<br>出張報告（Wordなど）は、帰ってから出張の画面で提出されます（提出されたら、もう一度お知らせします）。<br>"
    # 要約は載せない
    text += _link(f"/trips/{trip['id']}", "出張報告を見る / Open")
    return text


def _payload(text_html):
    if WEBHOOK_FORMAT == "adaptive":
        plain = text_html.replace("<br>", "\n")
        return {
            "type": "message",
            "attachments": [{
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": {
                    "type": "AdaptiveCard", "version": "1.4",
                    "body": [{"type": "TextBlock", "text": plain, "wrap": True}],
                },
            }],
        }
    return {"text": text_html}


def _post(text_html, event_id=None):
    req = urllib.request.Request(
        WEBHOOK_URL, data=json.dumps(_payload(text_html), ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            if response.status >= 400:
                raise OSError(f"HTTP {response.status}")
    except OSError as err:
        if event_id:
            with db.connect() as conn:
                conn.execute("UPDATE notification_events SET status='failed', attempts=attempts+1, last_error=? WHERE id=?",
                             (str(err), event_id))
        print(f"Teamsへの通知に失敗: {err}", flush=True)
    else:
        if event_id:
            with db.connect() as conn:
                conn.execute("UPDATE notification_events SET status='sent', attempts=attempts+1, sent_at=? WHERE id=?",
                             (db.now(), event_id))
