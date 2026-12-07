"""管理画面（/admin）。.env の ADMIN_USER / ADMIN_PASSWORD で、ログインの画面（/admin/login。admin/auth.py）から入る（未設定なら開けない）。

    /admin            … やることごとのカード（トップページと同じ形）と、気をつけることの警告
    /admin/guide      … 管理画面の使い方（やることごとの手順。admin/guide.py）
    /admin/backup     … DBのバックアップ（2か所）と今すぐバックアップ
    /admin/notifications(/history) … Teamsリマインドの対象、通知の履歴
    /admin/environment … バージョン・NASの接続先・アップロードの上限
    /admin/reports    … 報告の削除（閲覧・修正はログインなしの /reports でできる）
    /admin/choices    … プルダウンの一覧（雑誌名一覧、メンバー表の職位・在籍状況など）
    /admin/storage    … このシステムが触るNASのフォルダを用途ごとに選ぶ
    /admin/events     … 行事（写真のまとまり）の名前・日付・場所を直す
    /admin/progress   … 進捗資料の削除（DBの行だけ。NASのフォルダは消さない）
    /admin/research   … 研究データの人のフォルダ：作る、研究室を出た人の移し先の案内と、移した後の反映
                        （移すのは人がエクスプローラーで行う。システムはDBの記録だけを書き換える）
    /admin/log        … 管理画面での変更の記録
    /admin/errors     … 思いがけないエラーの記録（error_log.py）
"""
import csv
import io
import json
import os
import re
from datetime import datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from admin import auth as admin_auth
from admin import guide as admin_guide
from admin import docs_view
from features import backup
from exchange import json_backup
from exchange import venue_check
from core import db
from core import files as file_types
from core import error_log
from rules import fields
from core import i18n
from core import lab
from core import nas
from features import progress
from features import research_data
from core import upload
from exchange import importer
from rules import names
from features import notify
from core import version
from core.web_templates import templates

require_admin = admin_auth.require_admin   # ログインしていなければ、ログインの画面へ（admin/auth.py）


router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])


def _render_admin(request, name, context):
    return templates.TemplateResponse(request, f"admin/{name}", context)


def _redirect_with_msg(url, msg=""):
    sep = "&" if "?" in url else "?"
    return RedirectResponse(f"{url}{sep}msg={quote(msg)}" if msg else url, status_code=303)


def _fy_choice(request, dates):
    """一覧の年度の絞り込み：(選んだ年度, 選べる年度)。既定は今の年度。"""
    current = db.current_fy()
    years = sorted({y for y in (db.fy_of(d) for d in dates) if y} | {current}, reverse=True)
    fy = request.query_params.get("fy", "")
    return (int(fy) if fy.isdigit() else current), years


# トップ（/admin）：トップページ・サイトマップと同じく、やることごとのカードを並べるだけにする。
# 中身は項目ごとに別の画面（スクロールしても別の項目が出てこないように）。
# (URL, 日本語の名前, 日本語の説明, 英語の名前, 英語の説明, 状態を出すキー)
CARD_GROUPS = [
    ("日々の確認", "Daily checks", [
        ("/reports", "報告の一覧", "最近の提出を見る・直す（ログインなしの画面）", "Reports", "See and edit recent submissions", ""),
        ("/trips", "出張の一覧", "出張の予定・報告、本文がまだの人（ログインなしの画面）", "Trips", "Trips and reports still to be written", ""),
        ("/admin/log", "変更の記録", "誰が・いつ・何を変えたか（直近200件）", "Change log", "Who changed what, and when", ""),
        ("/admin/errors", "エラーの記録", "思いがけないエラー（利用者が伝えてきた番号で探す）", "Error log", "Unexpected errors (find the number a user reports)", "errors"),
        ("/admin/notifications/history", "通知の履歴", "Teamsに送れたか、失敗の理由", "Notification history", "Whether Teams messages were sent", "failed"),
        ("/admin/leftovers", "途中までのファイル", "保存の途中でNASとの接続が切れて残ったファイル", "Leftover files", "Partial files left when the NAS connection dropped", "leftovers"),
    ]),
    ("報告・資料", "Reports and materials", [
        ("/admin/reports", "報告の削除", "間違えて出した報告を消す", "Delete reports", "Remove reports submitted by mistake", ""),
        ("/admin/progress", "進捗資料の削除", "間違えて上げた資料の記録を消す", "Delete progress materials", "Remove progress records", ""),
        ("/admin/files", "提出したファイル", "間違えて出したファイルの記録を外す", "Submitted files", "Remove records of files submitted by mistake", ""),
        ("/admin/events", "行事（写真）", "行事の名前・日付・場所を直す", "Photo events", "Fix event names, dates, places", ""),
        ("/admin/import", "過去データの取り込み", "過去の業績をCSVで入れる", "Historical import", "Import past achievements from CSV", ""),
    ]),
    ("人と研究データ", "People and research data", [
        ("/members", "メンバー表・年度更新", "所属の変化、年度はじめの切り替え（ログインなし）", "Members and rollover", "Affiliation changes and new-year rollover", ""),
        ("/admin/names", "名前の確認", "氏名・英語表記に、空白の乱れや英字以外が入っていないか", "Name check", "Members whose names have stray spaces or non-letters", "names"),
        ("/admin/research", "研究データ", "人のフォルダ、研究室を出た人のフォルダの移動", "Research data", "Member folders and moving leavers' folders", "to_move"),
        ("/nas-check", "NASとの食い違い", "記録とNASのフォルダが合っているか", "NAS differences", "Records that do not match the NAS", ""),
    ]),
    ("通知", "Notifications", [
        ("/admin/notifications", "Teamsのリマインド", "週1回のリマインドに載るもの、進捗資料の対象者", "Teams reminders", "This week's reminder and who it covers", "targets"),
    ]),
    ("設定", "Settings", [
        ("/admin/storage", "NASのフォルダ", "写真・研究データ・バックアップの保存先", "NAS folders", "Where photos, research data and backups go", "unset"),
        ("/admin/backup", "バックアップ", "DBのバックアップ（2か所）と今すぐバックアップ", "Backup", "DB backups in two places", "backup"),
        ("/admin/lab", "研究室の設定", "研究室・大学・研究室誌の名前、フォルダ名の略し方", "Lab settings", "Lab, university and newsletter names, short event names", ""),
        ("/admin/choices", "プルダウンの一覧", "職位・在籍状況・班・会議名などの選択肢", "Choice lists", "Options for positions, teams, venues", ""),
        ("/admin/venues", "会議名の結び付け", "学会・雑誌の一覧の行に結び付いていない業績（Zip取り込みで探せない）", "Venue links", "Reports not linked to a conference or journal in the list", ""),
        ("/admin/docs", "仕様の文書", "システムの説明・運用・仕様（README と docs/）", "Specification documents", "System description, operation and specifications", ""),
        ("/admin/environment", "環境", "バージョン、NASの接続先、アップロードの上限", "Environment", "Version, NAS connection, upload limits", ""),
    ]),
]

BACKUP_STALE_HOURS = 26


def _backup_age_hours(value):
    """settings の last_backup（"<日時> <場所>"）から、何時間前か。無ければ None。"""
    try:
        at = datetime.fromisoformat((value or "").split(" ", 1)[0])
    except ValueError:
        return None
    return (datetime.now() - at).total_seconds() / 3600


def _status():
    """トップのカードに出す状態と、上に出す警告。"""
    folders = {p: db.get_setting(f"folder_{p}") for p in nas.PURPOSES}
    unset = [nas.PURPOSES[p] for p, v in folders.items() if not v]
    active = db.active_status()
    to_move = [m for m in db.members() if m["status"] != active and m["data_dir"]
               and research_data.split(m["data_dir"])[1].startswith(research_data.ACTIVE_DIR + "/")]
    week_ago = (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")
    with db.connect() as conn:
        failed = conn.execute("SELECT COUNT(*) FROM notification_events WHERE status='failed' AND created_at >= ?",
                              (week_ago,)).fetchone()[0]
        targets = conn.execute("SELECT COUNT(DISTINCT member_id) FROM notification_targets WHERE enabled=1").fetchone()[0]
        leftovers = conn.execute("SELECT COUNT(*) FROM nas_leftovers WHERE resolved_at IS NULL").fetchone()[0]
    backups = [("同じNAS", db.get_setting("last_backup"), db.get_setting("last_backup_error"), bool(folders["backups"]))]
    if nas.backup2_configured():
        backups.append(("別のNAS", db.get_setting("last_backup2"), db.get_setting("last_backup2_error"), True))

    alerts = []
    if not nas.smb_configured():
        alerts.append(("NASの接続先が .env に書かれていません。", "/admin/guide/setup"))
    if unset:
        alerts.append((f"保存先がまだ決まっていません：{'、'.join(unset)}", "/admin/storage"))
    if not nas.backup2_configured():
        alerts.append(("DBのバックアップがファイルと同じNASにしかありません（.env の DB_BACKUP2_*）。", "/admin/backup"))
    for label, last, error, on in backups:
        age = _backup_age_hours(last)
        if on and (age is None or age > BACKUP_STALE_HOURS):
            alerts.append((f"バックアップ（{label}）が{BACKUP_STALE_HOURS}時間以上できていません。", "/admin/backup"))
        if on and error:
            alerts.append((f"バックアップ（{label}）の最後の失敗：{error}", "/admin/backup"))
    if failed:
        alerts.append((f"この7日間に送れなかったTeams通知が{failed}件あります。", "/admin/notifications/history"))
    if leftovers:
        alerts.append((f"保存の途中でNASとの接続が切れ、途中までのファイルが残っているかもしれません（{leftovers}件）。",
                       "/admin/leftovers"))
    bad_names = name_problems()
    if bad_names:
        alerts.append((f"名前の形を確かめたいメンバーが{len(bad_names)}人います（空白の乱れ・英字以外など）。", "/admin/names"))
    error_count = error_log.count_since(7)
    if error_count:
        alerts.append((f"この7日間に思いがけないエラーが{error_count}件ありました。", "/admin/errors"))
    if to_move:
        alerts.append((f"研究室を出た人のフォルダが、{lab.folder('active')}のまま{len(to_move)}人分あります。", "/admin/research"))

    last = (db.get_setting("last_backup") or "").split(" ", 1)[0].replace("T", " ")[:16]
    badges = {
        "failed": f"失敗 {failed}件（7日間）" if failed else "",
        "errors": f"{error_count}件（7日間）" if error_count else "",
        "leftovers": f"未片付け {leftovers}件" if leftovers else "",
        "to_move": f"移す人 {len(to_move)}人" if to_move else "",
        "names": f"要確認 {len(bad_names)}人" if bad_names else "",
        "targets": f"対象 {targets}人",
        "unset": f"未設定 {len(unset)}" if unset else "設定済み",
        "backup": f"最後 {last}" if last else "まだ無し",
    }
    return alerts, badges


@router.get("", response_class=HTMLResponse)
def home(request: Request):
    alerts, badges = _status()
    en = i18n.language(request) == "en"
    groups = [(g_en if en else g_ja,
               [{"url": url, "title": t_en if en else t_ja, "note": n_en if en else n_ja, "badge": badges.get(key, "")}
                for url, t_ja, n_ja, t_en, n_en, key in cards])
              for g_ja, g_en, cards in CARD_GROUPS]
    return _render_admin(request, "home.html", {"alerts": alerts, "groups": groups,
                                          "msg": request.query_params.get("msg", "")})


@router.get("/environment", response_class=HTMLResponse)
def environment(request: Request):
    return _render_admin(request, "environment.html", {
        "version": version.APP_VERSION,
        "connection_root": nas._to_unc("") if nas.smb_configured() else "",
        "display_root": nas.root_label() if nas.smb_configured() else "",
        "backup2": nas.backup2_label(),
        "upload_limits": upload.limits(),
        "admin_login": admin_auth.login_configured(),
        "teams": bool(os.environ.get("TEAMS_WEBHOOK_URL")),
        "base_url": os.environ.get("APP_BASE_URL", ""),
        "backup_hour": backup.BACKUP_HOUR,
    })


@router.get("/backup", response_class=HTMLResponse)
def backup_page(request: Request):
    return _render_admin(request, "backup.html", {
        "folder": db.get_setting("folder_backups"),
        "last_backup": db.get_setting("last_backup"),
        "last_backup_error": db.get_setting("last_backup_error"),
        "backup2": {"label": nas.backup2_label(), "last": db.get_setting("last_backup2"),
                    "error": db.get_setting("last_backup2_error")},
        "backup_hour": backup.BACKUP_HOUR,
        "msg": request.query_params.get("msg", ""),
    })


@router.get("/backup/json")
def backup_json(who: str = Depends(require_admin)):
    """全部の表を1つのJSONでダウンロードする。もしもの復旧用（取り込みは下の restore。json_backup.py）。"""
    content, filename = json_backup.build_json()
    db.log(who, "全データをJSONで書き出し", filename)
    return Response(content, media_type="application/json", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/backup/json/restore")
async def backup_json_restore(request: Request, who: str = Depends(require_admin)):
    """全データのJSONを、空のDBに取り込む（データが残っているDB・形が違うJSONは取り込まない）。"""
    form = await request.form()
    upload_file = form.get("file")
    if not upload_file or not getattr(upload_file, "filename", ""):
        return _redirect_with_msg("/admin/backup", "JSONファイルを選んでください。")
    if not form.get("confirm"):
        return _redirect_with_msg("/admin/backup", "「空のDBに取り込む」の確認にチェックしてください。")
    try:
        counts = json_backup.restore(await upload_file.read())
    except ValueError as err:
        return _redirect_with_msg("/admin/backup", f"取り込めません：{err}")
    db.log(who, "全データをJSONから取り込み", f"{upload_file.filename}（{sum(counts.values())}行）")
    return _redirect_with_msg("/admin/backup", f"取り込みました（{len(counts)}の表・{sum(counts.values())}行）。")


def name_problems():
    """名前の形が今のルールに合わないメンバー。[(メンバー, [理由])]。（names.problems。管理画面「名前の確認」と、トップの警告）"""
    return [(m, p) for m in db.members() if (p := names.problems(m))]


@router.get("/names", response_class=HTMLResponse)
def names_page(request: Request):
    return _render_admin(request, "names.html", {"rows": name_problems(), "msg": request.query_params.get("msg", "")})


@router.get("/notifications", response_class=HTMLResponse)
def notifications(request: Request):
    members = [m for m in db.members() if m["status"] == db.active_status()]
    with db.connect() as conn:
        configured_targets = {
            (r["member_id"], r["target_type"])
            for r in conn.execute(
                "SELECT member_id, target_type FROM notification_targets WHERE enabled=1"
            ).fetchall()
        }
    return _render_admin(request, "notifications.html", {
        "members": members, "notification_targets": configured_targets,
        "teams": bool(os.environ.get("TEAMS_WEBHOOK_URL")),
        "weekly": notify.weekly_items(),  # 今送ると載るもの（確かめる用）
        "msg": request.query_params.get("msg", ""),
    })


@router.get("/notifications/history", response_class=HTMLResponse)
def notification_history(request: Request):
    with db.connect() as conn:
        rows = conn.execute(
            """SELECT target_type, target_id, channel, status, attempts, last_error, created_at, sent_at
               FROM notification_events ORDER BY created_at DESC LIMIT 100"""
        ).fetchall()
    names = {m["id"]: m["name"] for m in db.members()}
    return _render_admin(request, "notification_history.html", {"notifications": rows, "names": names})


@router.get("/guide", response_class=HTMLResponse)
def guide(request: Request):
    return _render_admin(request, "guide.html", {"topics": admin_guide.TOPICS})


@router.get("/guide/{topic}", response_class=HTMLResponse)
def guide_topic(request: Request, topic: str):
    if topic not in admin_guide.TOPICS:
        return RedirectResponse("/admin/guide", status_code=303)
    title, when, steps, links, notes = lab.fill_all(admin_guide.TOPICS[topic])
    return _render_admin(request, "guide_topic.html", {
        "topic": topic, "title": title, "when": when, "steps": steps, "links": links, "notes": notes})


@router.post("/notifications/targets")
async def notification_targets(request: Request, who: str = Depends(require_admin)):
    form = await request.form()
    # 対象は進捗資料だけ（出張報告は、本文がまだの報告に自動で送るので、対象者の設定は要らない。2026-10-26）
    configured = {"progress": {int(v) for v in form.getlist("target_progress") if str(v).isdigit()}}
    notify.configure_targets(configured)
    db.log(who, "Teamsリマインド対象を設定", f"進捗資料={len(configured['progress'])}人")
    return _redirect_with_msg("/admin/notifications", "Teamsリマインド対象を保存しました。7日間進捗資料が出ていなければ、週1回（月曜の朝）のまとめたリマインドに載ります。")


@router.get("/import", response_class=HTMLResponse)
def import_page(request: Request):
    return _render_admin(request, "import.html", {"msg": request.query_params.get("msg", "")})


@router.post("/import", response_class=HTMLResponse)
async def import_preview(request: Request, who: str = Depends(require_admin)):
    form = await request.form()
    upload_file = form.get("file")
    if not upload_file or not getattr(upload_file, "filename", ""):
        return _render_admin(request, "import.html", {"msg": "CSVファイルを選んでください。"})
    try:
        batch_id, rows, unknown = importer.create_batch(await upload_file.read(), upload_file.filename, who)
    except (UnicodeDecodeError, csv.Error, ValueError) as err:
        return _render_admin(request, "import.html", {"msg": f"解析できません：{err}"})
    return _render_admin(request, "import.html", {
        "batch_id": batch_id, "rows": rows, "unknown": unknown, "msg": "",
        "can_confirm": any(r["status"] == "pending" for r in rows),
        "venue_words": db.category_a_words(), "no_code": fields.NO_CODE,
    })


def _import_context(batch_id, msg=""):
    found = importer.batch_rows(batch_id)
    rows = found["rows"] if found else []
    return {"batch_id": batch_id, "rows": rows, "unknown": [], "msg": msg,
            "can_confirm": bool(found) and found["batch"]["status"] == "preview" and any(r["status"] == "pending" for r in rows),
            "venue_words": db.category_a_words(), "no_code": fields.NO_CODE}


@router.get("/import/{batch_id}", response_class=HTMLResponse)
def import_batch(request: Request, batch_id: int):
    if not importer.batch_rows(batch_id):
        return _redirect_with_msg("/admin/import", "取り込みバッチが見つかりません。")
    return _render_admin(request, "import.html", _import_context(batch_id, request.query_params.get("msg", "")))


@router.post("/import/{batch_id}/venue")
async def import_venue(request: Request, batch_id: int, who: str = Depends(require_admin)):
    """確認画面で、一覧と合わない会議・雑誌の行に、一覧の行（区分Aの語）を選ぶ。選ぶと、その行が取り込める状態に変わる。"""
    form = await request.form()
    row_number = str(form.get("row_number") or "")
    try:
        importer.set_venue(batch_id, int(row_number) if row_number.isdigit() else 0, form.get("code") or "", who)
    except ValueError as err:
        return _redirect_with_msg(f"/admin/import/{batch_id}", str(err))
    return _redirect_with_msg(f"/admin/import/{batch_id}", f"{row_number}行目の会議を選びました")


@router.post("/import/{batch_id}/confirm")
def import_confirm(request: Request, batch_id: int, who: str = Depends(require_admin)):
    try:
        counts = importer.confirm(batch_id, who)
    except ValueError as err:
        return _redirect_with_msg("/admin/import", str(err))
    return _redirect_with_msg("/admin/import", f"取り込み完了：追加 {counts['imported']}件、重複 {counts['duplicate']}件、要確認 {counts['needs_review']}件、失敗 {counts['failed']}件")


@router.get("/import/{batch_id}.csv")
def import_result_csv(batch_id: int):
    with db.connect() as conn:
        rows = conn.execute(
            """SELECT row_number, source_record_key, status, report_id, message
               FROM import_rows WHERE batch_id=? ORDER BY row_number""", (batch_id,)
        ).fetchall()
    if not rows:
        raise HTTPException(404, "取り込み結果が見つかりません。")
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["入力行", "入力元番号", "状態", "作成した報告番号", "メッセージ"])
    writer.writerows([[r["row_number"], r["source_record_key"], r["status"], r["report_id"] or "", r["message"]]
                     for r in rows])
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="import_{batch_id}_result.csv"'})


# ---- 業績・出張報告 ----

@router.get("/reports", response_class=HTMLResponse)
def reports_delete_page(request: Request):
    rows = db.active_reports()
    fy, years = _fy_choice(request, [r["event_date"] for r in rows])
    return _render_admin(request, "reports.html", {
        "rows": [r for r in rows if db.fy_of(r["event_date"]) == fy], "fy": fy, "years": years,
        "category_names": fields.CATEGORY_NAMES, "msg": request.query_params.get("msg", "")})


@router.post("/reports/{report_id}/delete")
def report_delete(report_id: int, who: str = Depends(require_admin)):
    with db.connect() as conn:
        conn.execute("UPDATE reports SET deleted_at = ? WHERE id = ?", (db.now(), report_id))
    db.log(who, "報告を削除", f"id={report_id}")
    return _redirect_with_msg("/admin/reports", "削除しました（システムの記録だけです。NASのフォルダとファイルは残っているので、要らなければ本人がエクスプローラーで消してください）")


@router.post("/reports/{report_id}/restore/{revision_id}")
def report_restore(report_id: int, revision_id: int, who: str = Depends(require_admin)):
    """修正の履歴の「この内容に戻す」。今の内容も履歴に残してから戻すので、戻したこと自体も取り消せる。
    添付ファイル（NAS）は戻さない。"""
    with db.connect() as conn:
        current = db.report(report_id, conn)
        rev = conn.execute("SELECT * FROM report_revisions WHERE id = ? AND report_id = ?",
                           (revision_id, report_id)).fetchone()
        if not current or not rev:
            return RedirectResponse(f"/reports/{report_id}/history", status_code=303)
        db.save_revision(conn, current, reason=f"履歴{revision_id}の内容に戻す前")
        # 出張とのつながり（trip_id・went_on_trip）は戻さない。出張は出張の履歴で戻す
        conn.execute(
            """UPDATE reports SET member_name=?, category=?, title=?, event_date=?, data=?, updated_at=?
               WHERE id=?""",
            (rev["member_name"], rev["category"], rev["title"], rev["event_date"], rev["data"],
             db.now(), report_id))
    db.log(who, "報告を前の内容に戻す", f"id={report_id} 履歴{revision_id}（{rev['saved_at']}に保存された内容）")
    return RedirectResponse(f"/reports/{report_id}/history?restored={revision_id}", status_code=303)


@router.post("/trips/{trip_id}/restore/{revision_id}")
def trip_restore(trip_id: int, revision_id: int, who: str = Depends(require_admin)):
    """出張の修正の履歴の「この内容に戻す」。今の内容も履歴に残す。"""
    with db.connect() as conn:
        current = conn.execute("SELECT * FROM trips WHERE id = ? AND deleted_at IS NULL", (trip_id,)).fetchone()
        rev = conn.execute("SELECT * FROM trip_revisions WHERE id = ? AND trip_id = ?",
                           (revision_id, trip_id)).fetchone()
        if not current or not rev:
            return RedirectResponse(f"/trips/{trip_id}/history", status_code=303)
        db.save_trip_revision(conn, current, reason=f"履歴{revision_id}の内容に戻す前")
        conn.execute("UPDATE trips SET member_name=?, data=?, cancelled_at=?, updated_at=? WHERE id=?",
                     (rev["member_name"], rev["data"], rev["cancelled_at"], db.now(), trip_id))
    db.log(who, "出張を前の内容に戻す", f"出張{trip_id} 履歴{revision_id}（{rev['saved_at']}に保存された内容）")
    return RedirectResponse(f"/trips/{trip_id}/history?restored={revision_id}", status_code=303)


# ---- NASに残ったかもしれない、途中までのファイル（nas._remove_partial） ----

@router.get("/leftovers", response_class=HTMLResponse)
def leftovers(request: Request):
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM nas_leftovers ORDER BY resolved_at IS NOT NULL, id DESC LIMIT 200").fetchall()
    return _render_admin(request, "leftovers.html", {"rows": rows, "msg": request.query_params.get("msg", "")})


@router.post("/leftovers/{leftover_id}/resolve")
def leftover_resolve(leftover_id: int, who: str = Depends(require_admin)):
    with db.connect() as conn:
        conn.execute("UPDATE nas_leftovers SET resolved_at=?, resolved_by=? WHERE id=? AND resolved_at IS NULL",
                     (db.now(), who, leftover_id))
    db.log(who, "途中までのファイルを片付けた", f"番号{leftover_id}")
    return _redirect_with_msg("/admin/leftovers", "片付けたことにしました。")


# ---- 進捗資料 ----

@router.get("/progress", response_class=HTMLResponse)
def progress_rows(request: Request):
    rows = progress.items()
    fy, years = _fy_choice(request, [db.fy_start(p["fiscal_year"]) for p in rows])
    return _render_admin(request, "progress.html", {"rows": [p for p in rows if p["fiscal_year"] == fy],
                                              "fy": fy, "years": years, "code": progress.code,
                                              "msg": request.query_params.get("msg", "")})


@router.post("/progress/{progress_id}/delete")
def progress_delete(progress_id: int, who: str = Depends(require_admin)):
    with db.connect() as conn:
        conn.execute("UPDATE progress SET deleted_at = ? WHERE id = ?", (db.now(), progress_id))
    db.log(who, "進捗資料を削除", f"id={progress_id}（NASのフォルダは残す）")
    return _redirect_with_msg("/admin/progress", "削除しました（NASのフォルダは残っています。要らなければNAS側で消してください）")


# ---- 仕様の文書（README.md と docs/。読むだけ。docs_view.py） ----

@router.get("/docs", response_class=HTMLResponse)
def docs_list(request: Request):
    return _render_admin(request, "docs.html", {"docs": docs_view.listing()})


@router.get("/docs/{name}", response_class=HTMLResponse)
def docs_page(request: Request, name: str):
    found = docs_view.render(name)
    if not found:
        raise HTTPException(404, "この文書はありません。")
    title, html = found
    return _render_admin(request, "doc.html", {"title": title, "html": html, "docs": docs_view.listing(), "name": name})


# ---- 提出したファイル（stored_files） ----
# 間違えて出したファイルの記録を外す。外すと、業績の詳細・提出直後・直す画面・卒論の一覧・開くボタン・
# Zip/卒論の「同じ名前は置かない」から外れる（どこも deleted_at IS NULL で読む）。出張・進捗資料の詳細はNASのフォルダの中身を出すので、NASにある限り出る。
FILE_PURPOSES = {"report_attachment": "業績の添付", "trip_report": "出張報告", "progress_slide": "進捗資料（最終版）",
                 "progress_source": "進捗資料（元データ）", "thesis": "卒論・修論・博論の原稿",
                 "thesis_data": "卒論・修論・博論の元データ"}


@router.get("/files", response_class=HTMLResponse)
def files_rows(request: Request):
    with db.connect() as conn:
        rows = conn.execute(
            """SELECT sf.id, sf.rel_path, sf.original_name, sf.purpose, sf.created_at, m.name AS member_name,
                      (SELECT fl.target_type || ':' || fl.target_id FROM file_links fl WHERE fl.file_id = sf.id ORDER BY fl.id LIMIT 1) AS target
               FROM stored_files sf LEFT JOIN members m ON m.id = sf.uploader_member_id
               WHERE sf.deleted_at IS NULL ORDER BY sf.created_at DESC, sf.id DESC""").fetchall()
    fy, years = _fy_choice(request, [r["created_at"][:10] for r in rows])
    urls = {"report": "/reports/{}", "trip": "/trips/{}", "progress": "/progress/{}"}
    shown = []
    for r in rows:
        if db.fy_of(r["created_at"][:10]) != fy:
            continue
        kind, _, tid = (r["target"] or "").partition(":")
        shown.append({"id": r["id"], "name": file_types.base_name(r["rel_path"]), "original": r["original_name"],
                      "purpose": FILE_PURPOSES.get(r["purpose"], r["purpose"]), "member": r["member_name"] or "",
                      "at": r["created_at"][:16].replace("T", " "), "url": urls[kind].format(tid) if kind in urls else ""})
    return _render_admin(request, "files.html", {"rows": shown, "fy": fy, "years": years, "msg": request.query_params.get("msg", "")})


@router.post("/files/{file_id}/remove")
def file_remove(file_id: int, who: str = Depends(require_admin)):
    with db.connect() as conn:
        row = conn.execute("SELECT rel_path, original_name FROM stored_files WHERE id = ? AND deleted_at IS NULL", (file_id,)).fetchone()
        if not row:
            return _redirect_with_msg("/admin/files", "このファイルの記録は見つかりません（もう外したかもしれません）。")
        conn.execute("UPDATE stored_files SET deleted_at = ?, updated_at = ? WHERE id = ?", (db.now(), db.now(), file_id))
    db.log(who, "提出したファイルの記録を外す", f"id={file_id} {row['rel_path']}（NASのファイルは残す）")
    return _redirect_with_msg("/admin/files", "外しました（システムの記録だけです。NASのファイルは残っているので、要らなければ本人がエクスプローラーで消してください）")


# ---- 研究データ（人のフォルダ） ----

@router.get("/research", response_class=HTMLResponse)
def research(request: Request):
    # 出すのは、今在籍している人と、研究室を出たのにフォルダを在籍生/に置いたままの人だけ。
    # 移し終えた人は修了年度ごとにまとめて折りたたむ（年度が溜まっても見やすいように）
    active = db.active_status()
    rows = []
    for m in db.members():
        rel = research_data.split(m["data_dir"])[1] if m["data_dir"] else ""
        to_move = m["status"] != active and rel.startswith(research_data.ACTIVE_DIR + "/")
        fy = _graduation_fy(m)
        rows.append({"m": m, "rel": rel, "active": m["status"] == active, "to_move": to_move, "fy": fy,
                     "from_unc": research_data.unc(m["data_dir"]) if to_move else "",
                     "to_unc": nas.unc_of(research_data.root(), research_data.graduate_rel(m, fy)) if to_move else ""})
    moved = {}
    for x in rows:
        if not x["active"] and not x["to_move"]:
            moved.setdefault(x["m"]["graduation_year"] or "修了年度なし", []).append(x)
    return _render_admin(request, "research.html", {
        "rows": [x for x in rows if x["active"] or x["to_move"]],
        "moved": sorted(moved.items(), reverse=True),
        "root": research_data.root(), "msg": request.query_params.get("msg", ""),
        "active_dir": research_data.ACTIVE_DIR})


def _graduation_fy(member):
    """移す先の年度：メンバー表の修了年度（「2025年度」など）から。なければ今の年度。"""
    m = re.search(r"\d{4}", member["graduation_year"] or "")
    if m:
        return int(m.group(0))
    return db.current_fy()


@router.post("/research/{member_id}/create")
def research_create(member_id: int, who: str = Depends(require_admin)):
    member = db.member(member_id)
    try:
        path = research_data.ensure_member(member)
    except Exception as err:
        return _redirect_with_msg("/admin/research", f"作れません：{err}")
    db.log(who, "研究データのフォルダを作成", f"{member['name']}: {path}")
    return _redirect_with_msg("/admin/research", f"{member['name']} のフォルダを作りました")


@router.post("/research/{member_id}/moved")
async def research_moved(request: Request, member_id: int, who: str = Depends(require_admin)):
    """エクスプローラーで <年度>年度卒業生/ に移した後に、DBの記録を移した先に合わせる。"""
    form = await request.form()
    member = db.member(member_id)
    fy = (form.get("fy") or "").strip()
    if not fy.isdigit():
        return _redirect_with_msg("/admin/research", "年度を数字で入れてください")
    try:
        path = research_data.relink(member["data_dir"], research_data.graduate_rel(member, int(fy)))
    except Exception as err:
        return _redirect_with_msg("/admin/research", f"反映できません：{err}")
    db.log(who, "研究データのフォルダの移動を反映", f"{member['name']}: {member['data_dir']} → {path}")
    return _redirect_with_msg("/admin/research", f"{member['name']} のフォルダを {lab.folder('graduated', fy)} に付け直しました")


# ---- プルダウンの一覧 ----

def _choices_page(request, current, status=200, msg="", pairs=None, errors=()):
    """プルダウンの一覧の画面。pairs は、保存に失敗して戻すときの、入力途中の (名前, 語)。"""
    names = list(fields.CHOICE_LISTS)
    current = current if current in fields.CHOICE_LISTS else names[0]
    coded = current in fields.CHOICE_CODES
    response = _render_admin(request, "choices.html", {
        "lists": [(name, fields.CHOICE_LISTS[name][0]) for name in names],
        "current": current, "label": fields.CHOICE_LISTS[current][0], "values": db.choice_values(current),
        "codes": (pairs if pairs is not None else db.choice_codes(current)) if coded else None,
        "errors": list(errors), "msg": msg})
    response.status_code = status
    return response


@router.get("/choices", response_class=HTMLResponse)
def choices(request: Request):
    # 一覧は1つずつ出す（全部を縦に並べると、スクロールで別の一覧が出てくるため）
    return _choices_page(request, request.query_params.get("list", ""), msg=request.query_params.get("msg", ""))


@router.post("/choices")
async def choices_save(request: Request, who: str = Depends(require_admin)):
    form = await request.form()
    list_name = form.get("list_name", "")
    if list_name not in fields.CHOICE_LISTS:
        raise HTTPException(400)
    if list_name in fields.CHOICE_CODES:  # 学会・雑誌ごとに区分Aの語（ファイル名規則）を持つ一覧：名前と語が同じ順に届く
        pairs = [(v.strip(), (c or "").strip())
                 for v, c in zip(form.getlist("values"), form.getlist("codes")) if v.strip()]
        errors = [f"「{v}」：{why}" for v, c in pairs if (why := fields.check_code(c))]
        if errors:  # 1つでも形が違えば、保存せず、入力を残したまま戻す
            return _choices_page(request, list_name, 400, pairs=pairs, errors=errors)
    else:
        pairs = [(v.strip(), "") for v in (form.get("values") or "").splitlines() if v.strip()]
    old_codes = {w["word"] for w in db.category_a_words()}
    old_pairs = db.choice_codes(list_name)
    with db.connect() as conn:
        conn.execute("DELETE FROM choices WHERE list_name = ?", (list_name,))
        conn.executemany("INSERT OR IGNORE INTO choices (list_name, value, sort_order, code) VALUES (?, ?, ?, ?)",
                         [(list_name, v, i, c) for i, (v, c) in enumerate(pairs)])
    db.log(who, "一覧を保存", f"{list_name}（{len(pairs)}件）")
    msg = "保存しました"
    if list_name == "positions":
        msg += _position_rules_notice([v for v, _ in old_pairs], [v for v, _ in pairs])
    if list_name in fields.CHOICE_CODES:
        # 同じ行の語を書き換えたときは、その語で結び付いていた業績も新しい語に付け替える（db.rename_report_codes）
        renames = db.code_renames(old_pairs, pairs, {w["word"] for w in db.category_a_words()})
        moved = db.rename_report_codes(renames, who)
        if moved:
            msg += f"。区分Aの語を書き換えたので、結び付いていた業績 {moved}件を新しい語に付け替えました"
        if old_pairs != pairs:   # 配布しているファイル名の規則のPDF（/readme/naming.pdf）は、システムの一覧から作り直す
            msg += "。学会・雑誌の一覧が変わったので、「ファイル名のルール」からPDFを落として、Teams・NAS の規則のPDFを差し替えてください"
        # 行を消した・語を消したときは、その語で結び付いていた業績の結び付けが切れる
        gone = old_codes - {w["word"] for w in db.category_a_words()}
        affected = db.reports_using_codes(gone) if gone else 0
        if affected:
            msg += (f"。区分Aの語（{'、'.join(sorted(gone))}）が一覧からなくなったため、その語で結び付いていた業績 {affected}件の"
                    "結び付けが切れました。「会議名の結び付け」で選び直してください")
    return _redirect_with_msg(f"/admin/choices?list={quote(list_name)}", msg)


def _position_rules_notice(old, new):
    """職位・学年の一覧を変えたとき：決まり（研究室の設定）の無い新しい行・消えた行があれば、確かめるように出す。"""
    rules = lab.position_rules()
    added = [p for p in new if p not in old]
    lost = [p for p in old if p not in new and p in rules]
    if not added and not lost:
        return ""
    parts = ([f"足した行（{'、'.join(added)}）" ] if added else []) + ([f"消した・名前を変えた行（{'、'.join(lost)}）"] if lost else [])
    return f"。{'と'.join(parts)}の、進捗資料・論文・年度更新の決まりを「研究室の設定」で確かめてください"


@router.get("/choices/check", response_class=HTMLResponse)
def choices_check(request: Request, who: str = Depends(require_admin)):
    """学会・雑誌の一覧の名前を、OpenAlex で確かめる（誤字などの発見用。一覧は直さない。venue_check.py）。"""
    list_name = request.query_params.get("list", "")
    if list_name not in fields.CHOICE_CODES:
        raise HTTPException(400)
    results = venue_check.check_venues(list_name, db.choice_values(list_name))
    db.log(who, "学会・雑誌の名前を確認", f"{list_name}（{len(results)}件）")
    return _render_admin(request, "choices_check.html", {
        "list_name": list_name, "label": fields.CHOICE_LISTS[list_name][0], "results": results,
        "states": {"match": "一致", "close": "近い名前あり", "none": "見つからない", "error": "確認できず"}})


# ---- 会議名の結び付け（学会・雑誌の一覧の行と業績の結び付け） ----

@router.get("/venues", response_class=HTMLResponse)
def venues(request: Request):
    """学会・雑誌の結び付け（区分Aの語）が、まだ空の業績。管理者が一覧の行を選ぶ（フォームで一覧から選んだ業績・移行で照合できた業績は、もう結び付いている）。"""
    return _render_admin(request, "venues.html", {
        "reports": [{"row": r, "data": db.report_data(r), "reason": why, "code": db.report_code(r)} for r, why in db.unlinked_reports()],
        "words": db.category_a_words(), "no_code": fields.NO_CODE, "code_keys": fields.CODE_KEYS,
        "msg": request.query_params.get("msg", "")})


@router.post("/venues")
async def venues_set(request: Request, who: str = Depends(require_admin)):
    form = await request.form()
    report_id = str(form.get("report_id") or "")
    try:
        db.set_report_code(int(report_id) if report_id.isdigit() else 0, form.get("code") or "", who)
    except ValueError as err:
        return _redirect_with_msg("/admin/venues", str(err))
    return _redirect_with_msg("/admin/venues", f"業績{report_id}を結び付けました")


# ---- 研究室の設定（研究室の名前・大学の名前・フォルダ名の略し方。正はDB、初期値は lab.json。lab.py） ----

LAB_NAME_FIELDS = [   # (settings のキー, 画面の名前)
    ("lab_name_ja", "研究室の名前（日本語）"), ("lab_name_en", "研究室の名前（英語）"),
    ("home_ja", "大学の名前（日本語）"), ("home_en", "大学の名前（英語）"),
    ("newsletter_ja", "研究室誌の名前（日本語）"), ("newsletter_en", "研究室誌の名前（英語）"),
]


# NASのフォルダの名前の欄（キー, 画面の名前）。キーは lab.DEFAULT_FOLDER_NAMES
FOLDER_FIELDS = [
    ("active", "在籍中の人のフォルダを置くフォルダ"), ("graduated", "研究室を出た人のフォルダを置くフォルダ（{year} が年度）"),
    ("weekly", "人のフォルダ：進捗資料"), ("conference", "人のフォルダ：学会発表"), ("paper", "人のフォルダ：論文誌"),
    ("trip", "人のフォルダ：出張報告"), ("other", "人のフォルダ：その他"), ("internal_talk", "その他の中：学内発表"),
    ("BThesis", "人のフォルダ：卒論"), ("MThesis", "人のフォルダ：修論"), ("DThesis", "人のフォルダ：博論"),
    ("member_records", "人のフォルダ：記録の書き出し先"), ("data", "資料のフォルダの中：元データ"),
    ("lab_records", "研究データのフォルダ：研究室の記録の書き出し先"),
]
# 人のフォルダの直下に並ぶフォルダ（名前が重なってはいけない）
MEMBER_SUBFOLDERS = ("weekly", "conference", "paper", "trip", "other", "BThesis", "MThesis", "DThesis", "member_records")
THESIS_LABELS = {"": "なし", "BThesis": "卒論", "MThesis": "修論", "DThesis": "博論"}


def _lab_page(request, status=200, msg="", values=None, shorts=None, rules=None, graduated=None, folders=None, errors=()):
    """研究室の設定の画面。values・shorts・rules・graduated・folders は、保存に失敗して戻すときの入力途中の値。"""
    positions = db.choice_values("positions")
    response = _render_admin(request, "lab.html", {
        "fields": LAB_NAME_FIELDS,
        "values": values if values is not None else {k: lab.value(k) for k, _ in LAB_NAME_FIELDS},
        "shorts": shorts if shorts is not None else list(lab.short_event_names().items()),
        "positions": positions, "statuses": db.choice_values("member_statuses"), "thesis_labels": THESIS_LABELS,
        "rules": rules if rules is not None else {p: lab.position_rule(p) for p in positions},
        "graduated": graduated if graduated is not None else lab.graduated_status(),
        "folder_fields": FOLDER_FIELDS,
        "folders": folders if folders is not None else lab.folder_names(),
        "errors": list(errors), "msg": msg})
    response.status_code = status
    return response


@router.get("/lab", response_class=HTMLResponse)
def lab_settings(request: Request):
    return _lab_page(request, msg=request.query_params.get("msg", ""))


@router.post("/lab")
async def lab_settings_save(request: Request, who: str = Depends(require_admin)):
    form = await request.form()
    values = {k: (form.get(k) or "").strip() for k, _ in LAB_NAME_FIELDS}
    shorts = [(k.strip(), (v or "").strip()) for k, v in zip(form.getlist("short_keys"), form.getlist("short_values"))
              if k.strip() or (v or "").strip()]
    positions = db.choice_values("positions")
    # 表の無いフォーム（名前だけを送ったときなど）は、今の値のまま。rules_shown は職位の表があることの印（チェックの無い欄は送られないため）
    rules = (_rules_from_form(form, positions) if form.get("rules_shown")
             else {p: lab.position_rule(p) for p in positions})
    graduated = (form.get("graduated_status") if "graduated_status" in form else lab.graduated_status()).strip()
    folders = {k: (form.get(f"folder_{k}") if f"folder_{k}" in form else lab.folder(k)).strip() for k, _ in FOLDER_FIELDS}
    errors = ([f"{label}が空です。" for k, label in LAB_NAME_FIELDS if not values[k]] + _short_errors(shorts)
              + _rule_errors(rules, positions) + _folder_errors(folders))
    if errors:   # 1つでも足りなければ保存せず、入力を残したまま戻す
        return _lab_page(request, 400, values=values, shorts=shorts, rules=rules, graduated=graduated, folders=folders,
                         errors=errors)
    before = {k: db.get_setting(k) for k in lab.KEYS}
    after = {**values, "short_event_names": json.dumps(dict(shorts), ensure_ascii=False),
             "position_rules": json.dumps(_stored_rules(rules) if form.get("rules_shown") else lab.position_rules(),
                                          ensure_ascii=False),
             "graduated_status": json.dumps(graduated, ensure_ascii=False),
             "folder_names": json.dumps(folders, ensure_ascii=False)}
    for k, v in after.items():
        db.set_setting(k, v)
    changed = [k for k in after if before.get(k) != after[k]]
    if changed:
        db.log(who, "研究室の設定を保存", "、".join(f"{k}: {before.get(k) or '（なし）'} → {after[k]}" for k in changed))
    return _redirect_with_msg("/admin/lab", "保存しました" if changed else "変わったところはありません")


# 研究室の設定の入力の読み取りと検査。欄を足したいときは、ここと FOLDER_FIELDS・lab.html

def _rules_from_form(form, positions):
    """職位・学年の決まりの表（行 i が positions[i]）。"""
    rules = {}
    for i, position in enumerate(positions):
        rules[position] = {"progress": bool(form.get(f"rule_progress_{i}")), "thesis": (form.get(f"rule_thesis_{i}") or ""),
                           "next": (form.get(f"rule_next_{i}") or ""), "finish": bool(form.get(f"rule_finish_{i}")),
                           "ask": bool(form.get(f"rule_ask_{i}"))}
    return rules


def _stored_rules(rules):
    """DBに入れる形：「しない」だけの職位は書かない、値の無い項目も書かない。"""
    out = {}
    for position, rule in rules.items():
        kept = {k: v for k, v in rule.items() if v}
        if kept:
            out[position] = kept
    return out


def _short_errors(shorts):
    errors = [f"略し方の「{k or v}」：会議名に含まれる語と短い名前の両方を書いてください。" for k, v in shorts if not (k and v)]
    keys = [k for k, _ in shorts]
    return errors + [f"略し方の「{k}」が2回あります。" for k in sorted({k for k in keys if k and keys.count(k) > 1})]


def _rule_errors(rules, positions):
    errors = []
    for position, rule in rules.items():
        if rule["thesis"] not in THESIS_LABELS:
            errors.append(f"職位・学年「{position}」の論文の種類が正しくありません。")
        if rule["next"] and rule["next"] not in positions:
            errors.append(f"職位・学年「{position}」の次の学年「{rule['next']}」が、職位・学年の一覧にありません。")
        if rule["next"] and rule["finish"]:
            errors.append(f"職位・学年「{position}」：次の学年と「修了・卒業にする」は、どちらか1つにします。")
    return errors


def _folder_errors(folders):
    labels = dict(FOLDER_FIELDS)
    errors = []
    for key, name in folders.items():
        plain = name.replace("{year}", "2026")
        if not name:
            errors.append(f"フォルダの名前「{labels[key]}」が空です。")
        elif nas.safe_name(plain, "") != plain or "/" in plain or "\\" in plain:
            errors.append(f"フォルダの名前「{name}」に、使えない文字（\\ / : * ? \" < > | や先頭・末尾の . ）が入っています。")
    if folders.get("graduated") and "{year}" not in folders["graduated"]:
        errors.append("研究室を出た人のフォルダの名前には、年度の印 {year} を入れます（例：{year}年度卒業生）。")
    names = [folders[k] for k in MEMBER_SUBFOLDERS if folders.get(k)]
    errors += [f"人のフォルダの中のフォルダの名前「{n}」が2回あります。" for n in sorted({n for n in names if names.count(n) > 1})]
    return errors


# ---- NASのフォルダ ----

@router.get("/storage", response_class=HTMLResponse)
def storage(request: Request):
    path = request.query_params.get("path", "")
    purpose = request.query_params.get("purpose", "")
    dirs, error = [], ""
    if nas.smb_configured():
        try:
            dirs = nas.list_dirs(path)
        except nas.NasError as err:
            error = str(err)
    else:
        error = "NASの接続先が .env に書かれていません（NAS_SMB_HOST / NAS_SMB_SHARE）。"
    parts = nas.split_rel(path) if path else []
    crumbs = [("/".join(parts[: i + 1]), p) for i, p in enumerate(parts)]
    return _render_admin(request, "storage.html", {
        "purposes": nas.PURPOSES, "purpose": purpose,
        "folders": {p: db.get_setting(f"folder_{p}") for p in nas.PURPOSES},
        "root": nas.root_label(), "path": path, "crumbs": crumbs, "dirs": dirs, "error": error,
        "msg": request.query_params.get("msg", ""),
        "last_backup": db.get_setting("last_backup"),
    })


@router.post("/storage")
async def storage_save(request: Request, who: str = Depends(require_admin)):
    form = await request.form()
    purpose = form.get("purpose", "")
    path = (form.get("path") or "").strip()
    if purpose not in nas.PURPOSES:
        raise HTTPException(400)
    try:
        nas.split_rel(path)
        new_dir = (form.get("new_dir") or "").strip()
        if new_dir:  # 選んだ場所に新しいフォルダを作って、そこを保存先にする
            if nas.safe_name(new_dir, "") != new_dir:
                raise nas.NasError("新しいフォルダの名前に、使えない文字（\\ / : * ? \" < > | や先頭・末尾の . ）が入っています。")
            path = "/".join(nas.split_rel(path) + [new_dir])
            nas.save_dir(path)
        if not path:
            raise nas.NasError("一番上（BASE_PATH そのもの）ではなく、その中のフォルダを選んでください。")
        nas.test_write(path)
    except nas.NasError as err:
        return _redirect_with_msg("/admin/storage", f"保存できません：{err}")
    old = db.get_setting(f"folder_{purpose}")
    db.set_setting(f"folder_{purpose}", path)
    db.log(who, "保存先を変更", f"{nas.PURPOSES[purpose]}: {old or '（なし）'} → {path}")
    return _redirect_with_msg("/admin/storage", f"{nas.PURPOSES[purpose]}の保存先を「{path}」にしました（試し書きOK）")


@router.post("/storage/test")
async def storage_test(request: Request):
    form = await request.form()
    purpose = form.get("purpose", "")
    path = db.get_setting(f"folder_{purpose}")
    try:
        nas.test_write(path)
    except nas.NasError as err:
        return _redirect_with_msg("/admin/storage", f"{nas.PURPOSES.get(purpose, purpose)}：{err}")
    return _redirect_with_msg("/admin/storage", f"{nas.PURPOSES.get(purpose, purpose)}：書き込めます")


@router.post("/backup")
def backup_now(who: str = Depends(require_admin)):
    try:
        saved, errors = backup.run(who)
    except Exception as err:
        return _redirect_with_msg("/admin/backup", f"バックアップできません：{err}")
    return _redirect_with_msg("/admin/backup", "　".join([f"バックアップしました：{'、'.join(saved)}" if saved else "バックアップできません。"]
                                     + [f"失敗：{e}" for e in errors]))


# ---- 行事（写真のまとまり） ----

@router.get("/events", response_class=HTMLResponse)
def events_page(request: Request):
    rows = db.events()
    fy, years = _fy_choice(request, [e["start_date"] for e in rows])
    return _render_admin(request, "events.html", {"rows": [e for e in rows if db.fy_of(e["start_date"]) == fy],
                                            "fy": fy, "years": years, "msg": request.query_params.get("msg", "")})


@router.post("/events/{event_id}/edit")
async def event_edit(request: Request, event_id: int, who: str = Depends(require_admin)):
    """行事の名前・日付・場所を直す（NASのフォルダ名は変えない）。"""
    form = await request.form()
    name = (form.get("name") or "").strip()
    start = (form.get("start_date") or "").strip()
    if not name or not start:
        return _redirect_with_msg("/admin/events", "名前と初日は必須です")
    with db.connect() as conn:
        conn.execute("UPDATE events SET name = ?, start_date = ?, end_date = ?, place = ? WHERE id = ?",
                     (name, start, (form.get("end_date") or "").strip(), (form.get("place") or "").strip(), event_id))
    db.log(who, "行事を修正", f"id={event_id} {start} {name}")
    return _redirect_with_msg("/admin/events", f"「{name}」を保存しました")


@router.get("/log", response_class=HTMLResponse)
def log_page(request: Request):
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT 200").fetchall()
    return _render_admin(request, "log.html", {"rows": rows})


@router.get("/errors", response_class=HTMLResponse)
def errors_page(request: Request):
    return _render_admin(request, "errors.html", {"rows": error_log.recent()})
