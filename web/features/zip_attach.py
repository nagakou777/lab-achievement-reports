"""Zipの資料を、既存の業績・出張・卒論修論のフォルダに追加する。

進捗資料の登録は zip_import._register。ここは進捗以外：
    業績（学会・研究会・論文誌）… 同じ人・同じ年・同じ学会の既存の業績を見つけて、その業績のフォルダにファイルを足す
    出張報告（区分B＝report）   … 同じ人・同じ年・同じ学会の既存の出張のフォルダに足す
    卒論・修論・博論           … 人のフォルダの「特別研究報告書」「修士論文」「博士論文」に足す（_vX-Y は複数あれば全部置く）
見つからないときは取り込まない（新しい業績・出張は、それぞれのメイン画面で先に登録してもらう）。

見つけ方を変えたいときは find_reports・find_trips（業績は保存した結び付け <欄>_code で探す。文字では探さない）。置き方を変えたいときは attach_report・attach_trip・attach_thesis。
置いたファイルは nas.save_file（上書きしない）→ db.add_stored_file。失敗したら、その1件で置いたファイルを戻す。
同じ名前のファイルがその業績・出張・フォルダにもうあれば、同じ版とみなして置かない（_drop_same_name。同じZipを2回入れても増えない。通知も再送しない）。
"""
from core import db
from core import i18n
from core.i18n import msg
from rules import fields
from core import nas
from features import research_data
from features import trips


NO_FOLDER = msg("この人の研究データのフォルダがありません（管理画面で保存先を選び、メンバー表に入れてください）。",
                "This person has no research data folder (the administrator sets the storage and adds them in the member list).")


def find_reports(member, year, word):
    """同じ人・同じ年（論文誌は前後1年）・同じ学会（区分Aの語）の既存の業績。[{id, title, date, conference}]（発表日の順）。
    学会は、会議名の文字でなく、業績に保存した結び付け（<欄>_code。フォームで一覧から選んだ行・移行・管理画面で決めたもの）で探す。"""
    found = []
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM reports WHERE deleted_at IS NULL AND member_name = ? ORDER BY event_date, id",
                            (member["name"],)).fetchall()
    for r in rows:
        if not _year_fits(r, year) or db.report_code(r) != word:
            continue
        key = "journal" if r["category"] == "A" else "conference"
        found.append({"id": r["id"], "title": r["title"], "date": r["event_date"], "conference": db.report_data(r).get(key, "")})
    return found


def _year_fits(report, year):
    """ファイル名の年と、業績の日付の年が合うか。論文誌（A）は書いた年と発行日の年がずれやすいので、前後1年まで。"""
    day_year = (report["event_date"] or "")[:4]
    if not day_year.isdigit():
        return False
    return abs(int(day_year) - int(year)) <= (1 if report["category"] == "A" else 0)


def talk_event_of(word):
    """区分Aの語に当たる「発表の場」：LabSeminar＝研究室の発表、BThesis・MThesis・DThesis＝卒論・修論・博論の発表。"""
    return fields.TALK_EVENTS[0] if word == "LabSeminar" else fields.TALK_EVENTS[1]


def find_talks(member, year, word):
    """同じ人・同じ年で、区分Aの語に合う発表の場の「I：学内発表」の業績。[{id, title, date, conference}]（発表日の順。中間・最終は発表日で見分ける）。"""
    found = []
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM reports WHERE deleted_at IS NULL AND category = 'I' AND member_name = ? ORDER BY event_date, id",
                            (member["name"],)).fetchall()
    for r in rows:
        d = db.report_data(r)
        if (r["event_date"] or "")[:4] == str(year) and d.get("event") == talk_event_of(word):
            found.append({"id": r["id"], "title": r["title"], "date": r["event_date"], "conference": d.get("event", "")})
    return found


def find_trips(member, year, word):
    """同じ人・同じ年・同じ学会の既存の出張。出張につながった業績の会議名か、出張の用件に学会が入っているもの。"""
    found = []
    for v in trips.all_views(member["name"]):
        if (v["start"] or "")[:4] != str(year):
            continue
        # 発表のある出張：つながった業績の結び付け。発表の無い出張：用件の文字（自由記述なので、一覧の名前に当たるものだけ）
        if any(db.report_code(r) == word for r in v["reports"]) or db.category_a_word_for(v["d"].get("purpose", ""), loose=True) == word:
            found.append({"id": v["id"], "title": trips.label(v), "date": v["start"], "conference": v["title"]})
    return found


def file_key(category, role):
    """業績の設問のうち、この資料を入れる欄（file 型）。原稿＝論文ファイル（最終稿）、slide・poster＝発表PPT・関連ファイル。"""
    keys = [f["key"] for f in fields.all_fields(category) if f["type"] == "file"]
    want = "file_final" if role == "manuscript" else "file_slides"
    if want in keys:
        return want
    return keys[0] if keys else ""


def _put_file(folder, rel, f):
    with open(f["path"], "rb") as src:
        return nas.save_file(folder, nas.split_rel(rel), f["name"], src)


def _undo(folder, saved):
    for path in saved:
        try:
            db.remove_stored_file(folder, path)
            nas.delete_file(folder, path)
        except Exception as err:
            print(f"Zipの追加の後始末に失敗しました: {err!r}", flush=True)


def _placed_names(target_type, target_id):
    """この業績・出張に、もう置いてあるファイルの名前（元の名前）。"""
    with db.connect() as conn:
        rows = conn.execute(
            """SELECT sf.original_name FROM file_links fl JOIN stored_files sf ON sf.id = fl.file_id
               WHERE fl.target_type = ? AND fl.target_id = ? AND sf.deleted_at IS NULL""", (target_type, target_id)).fetchall()
    return {r["original_name"] for r in rows}


def _thesis_names(member, folder_name):
    """この人の「特別研究報告書」「修士論文」「博士論文」のフォルダに、Zipで置いたファイルの名前。"""
    with db.connect() as conn:
        rows = conn.execute(
            """SELECT original_name FROM stored_files WHERE purpose = 'thesis' AND uploader_member_id = ?
               AND rel_path LIKE ? AND deleted_at IS NULL""", (member["id"], f"%/{folder_name}/%")).fetchall()
    return {r["original_name"] for r in rows}


def _drop_same_name(files, names, result):
    """同じ名前のファイルは、同じ版をもう置いたとみなして置かない（NASは上書きしない）。新しい版は、版の数字を上げた名前で入れる。
    置くファイルの一覧を返す。全部同じ名前なら空にして、result に理由を書く。一部なら、result["note"] に置かなかった数を書く。"""
    todo = [f for f in files if f["name"] not in names]
    skipped = len(files) - len(todo)
    if not todo:
        result["error"] = msg("同じ名前のファイルが、もうあります（置きません）。直した版は、版の数字を上げた名前（(1)、(2) …）で入れてください。",
                              "A file with the same name is already there (not placed). Put a revised version with a higher version number ((1), (2), ...).")
    elif skipped:
        result["note"] = msg(f"{skipped}件は、同じ名前がもうあるので置きませんでした。", f"{skipped} file(s) were not placed because the same name is already there.")
    return todo


def attach_report(member, report_id, files):
    """既存の業績のフォルダにファイルを足す。結果 {"ok", "title", "error", "url"}。"""
    result = {"ok": False, "title": "", "error": "", "url": f"/reports/{report_id}"}
    report = db.report(report_id)
    if not report:
        result["error"] = msg("この業績は見つかりません。", "This report was not found.")
        return result
    result["title"] = report["title"] or "（題目なし）"
    saved, folder = [], None
    try:
        data_dir = research_data.ensure_report_dir(report, db.report_data(report), member)
        if not data_dir:
            raise nas.NasError(NO_FOLDER)
        folder, rel = research_data.split(data_dir)
        files = _drop_same_name(files, _placed_names("report", report_id), result)
        if not files:
            return result
        for f in files:
            path = _put_file(folder, rel, f)
            saved.append(path)
            db.add_stored_file(folder, path, f["name"], f["size"], "report_attachment", uploader_member_id=member["id"],
                               target_type="report", target_id=report_id, role="attachment",
                               field_key=file_key(report["category"], f["role"]))
        db.log(member["name"], "業績にファイルをZipで足した", f"業績{report_id} {len(files)}件")
        result["ok"] = True
    except Exception as err:
        print(f"業績へのファイル追加（Zip）に失敗: {err!r}", flush=True)
        if folder:
            _undo(folder, saved)
        result["error"] = msg("保存できませんでした: ", "Could not save: ") + i18n.from_error(err)
    return result


def attach_trip(member, trip_id, files):
    """既存の出張のフォルダに出張報告のファイルを足す（/trips/<id>/files と同じ置き方）。"""
    result = {"ok": False, "title": "", "error": "", "url": f"/trips/{trip_id}"}
    trip = trips.get(trip_id)
    if not trip:
        result["error"] = msg("この出張は見つかりません。", "This trip was not found.")
        return result
    result["title"] = trips.label(trips.view(trip))
    saved, folder = [], None
    try:
        data_dir = research_data.ensure_trip_dir(trip, trips.data_of(trip), member)
        if not data_dir:
            raise nas.NasError(NO_FOLDER)
        folder, rel = research_data.split(data_dir)
        files = _drop_same_name(files, _placed_names("trip", trip_id), result)
        if not files:
            return result
        for f in files:
            path = _put_file(folder, rel, f)
            saved.append(path)
            db.add_stored_file(folder, path, f["name"], f["size"], "trip_report", uploader_member_id=member["id"],
                               target_type="trip", target_id=trip_id, role="report")
        db.log(member["name"], "出張報告のファイルをZipで出す", f"出張{trip_id} {len(files)}件")
        try:
            from features import notify
            notify.trip_saved(trip_id, submitted=True)
        except Exception as err:
            print(f"出張の通知に失敗: {err!r}", flush=True)
        result["ok"] = True
    except Exception as err:
        print(f"出張へのファイル追加（Zip）に失敗: {err!r}", flush=True)
        if folder:
            _undo(folder, saved)
        result["error"] = msg("保存できませんでした: ", "Could not save: ") + i18n.from_error(err)
    return result


def attach_thesis(member, folder_name, files):
    """人のフォルダの「特別研究報告書」「修士論文」にファイルを足す。複数の稿（_vX-Y）は全部置く。"""
    result = {"ok": False, "title": folder_name, "error": "", "url": "", "placed": []}   # placed：NASに置いた名前（同じ名前がNASにあれば _2 が付く）
    saved, folder = [], None
    try:
        member_path = research_data.ensure_member(member)
        if not member_path:
            raise nas.NasError(NO_FOLDER)
        folder, member_rel = research_data.split(member_path)
        rel = f"{member_rel}/{folder_name}"
        nas.make_dirs(folder, rel)
        files = _drop_same_name(files, _thesis_names(member, folder_name), result)
        if not files:
            return result
        for f in files:
            path = _put_file(folder, rel, f)
            saved.append(path)
            db.add_stored_file(folder, path, f["name"], f["size"], "thesis", uploader_member_id=member["id"])
            result["placed"].append(path.rsplit("/", 1)[-1])
        db.log(member["name"], "卒論・修論のファイルをZipで置いた", f"{folder_name} {len(files)}件")
        result["ok"] = True
    except Exception as err:
        print(f"卒論・修論のファイル追加（Zip）に失敗: {err!r}", flush=True)
        if folder:
            _undo(folder, saved)
        result["error"] = msg("保存できませんでした: ", "Could not save: ") + i18n.from_error(err)
    return result
