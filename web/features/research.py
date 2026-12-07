"""研究データベースとしての画面（ログインなし）。

    /reports           … 報告の一覧。キーワード・人・種類・年度・出張ありで絞り込める
    /reports.csv       … 上と同じ絞り込みで、全部の設問をCSVに出す（Excelで開ける UTF-8 BOM付き）
    /members/{番号}     … その人の活動の時系列（進捗資料・発表・論文・出張・行事）、研究データのフォルダ（NASを読む）、
                         業績リスト・年度ごとの件数・出張報告
    （出張報告の一覧 /trips は trips.py）
    /stats             … 年度×種類の件数と、年度ごとの人×種類の件数

「その人の業績」は、報告者がその人のものと、著者・発明者・受賞者の欄でその人が選ばれているもの（共著）。
"""
import csv
import io
import json
from collections import Counter, OrderedDict

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from rules import authors
from rules import citation
from rules import csv_schema
from core import db
from features import notify
from rules import fields
from core import i18n
from features import members as members_page
from core import nas
from features import progress as progress_page
from features import research_data
from features import trips as trips_page
from core import version
from core.web_templates import templates

router = APIRouter()
CSV_FORMAT_VERSION = "3"  # 2: 著者などの行（JSON）の列を追加 / 3: 「発表の場のメモ」の列を追加（I の発表の場は選択肢。古い形式のCSVの互換は持たない）

# 研究室誌・HPに載る業績（業績リストに引用文で出す）
CITED = ("A", "B", "C", "D", "E", "F")


# ---------------------------------------------------------------------------
# 共通：報告の読み込み・人の照合・絞り込み
# ---------------------------------------------------------------------------

fiscal_year = db.fy_of  # '2025-09-08' や '2026-02' → 2025（4月始まり）。読めなければ None


def load_reports():
    return [(r, json.loads(r["data"])) for r in db.active_reports()]


def role_of(member, row, d):
    """その報告にその人が関わっているか：'報告者'・'共著者'・None。
    共著者は、著者・発明者・受賞者の欄でメンバー表から選ばれた人（authors.py）。"""
    if row["member_name"] == member["name"]:
        return "報告者"
    if member["id"] in authors.member_ids(d):
        return "共著者"
    return None


def member_by_name(name):
    """氏名からメンバー（今日の所属付き。db.member と同じ形）。"""
    with db.connect() as conn:
        row = conn.execute("SELECT id FROM members WHERE name = ?", (name,)).fetchone()
    return db.member(row["id"]) if row else None


def _text_of(row, d):
    """キーワード検索の対象：報告者と、全部の設問の値。"""
    parts = [row["member_name"], row["title"]]
    for value in d.values():
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):  # 所属の注記
            parts += [f"{v.get('mark', '')}{v.get('aff', '')}" for v in value if isinstance(v, dict)]
    return " ".join(parts).lower()


def _filters(request):
    p = request.query_params
    fy = p.get("fy", "")
    return {
        "q": p.get("q", "").strip(),
        "member": p.get("member", "").strip(),
        "category": p.get("category", "") if p.get("category", "") in fields.CATEGORY_NAMES else "",
        "fy": int(fy) if fy.isdigit() else None,
        "trip": p.get("trip") == "1",
    }


def apply_filters(items, f):
    member = member_by_name(f["member"]) if f["member"] else None
    words = f["q"].lower().split()
    result = []
    for r, d in items:
        if f["category"] and r["category"] != f["category"]:
            continue
        if f["fy"] is not None and fiscal_year(r["event_date"]) != f["fy"]:
            continue
        if f["trip"] and not r["went_on_trip"]:
            continue
        role = None
        if f["member"]:
            role = role_of(member, r, d) if member else ("報告者" if r["member_name"] == f["member"] else None)
            if not role:
                continue
        if words:
            text = _text_of(r, d)
            if not all(w in text for w in words):
                continue
        result.append((r, d, role))
    return result


def _years(items):
    years = {fiscal_year(r["event_date"]) for r, _ in items}
    return sorted((y for y in years if y), reverse=True)


def cite_text(row, d):
    return citation.cite(row["category"], d) if row["category"] in CITED else (row["title"] or "")


# ---------------------------------------------------------------------------
# 報告の一覧（検索）と CSV
# ---------------------------------------------------------------------------

@router.get("/reports", response_class=HTMLResponse)
def reports_page(request: Request):
    items = load_reports()
    f = _filters(request)
    found = apply_filters(items, f)
    show_cite = request.query_params.get("cite") == "1"
    member_ids = {m["name"]: m["id"] for m in db.members()}
    return templates.TemplateResponse(request, "reports.html", {
        "rows": [{"r": r, "role": role, "cite": cite_text(r, d) if show_cite and r["category"] in CITED else ""} for r, d, role in found],
        "total": len(items), "f": f, "show_cite": show_cite,
        "years": _years(items), "members": db.members(), "active_status": db.active_status(), "member_ids": member_ids,
        "categories": fields.CATEGORIES, "category_names": fields.CATEGORY_NAMES,
        "query": request.url.query,
    })


def _csv_columns():
    return csv_schema.columns()


def csv_text(header, rows):
    """Excel で文字化けしないように BOM を付けたCSVの文字列。"""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return "\ufeff" + buf.getvalue()


def _csv_response(header, rows, filename):
    return Response(csv_text(header, rows), media_type="text/csv; charset=utf-8",
                    headers={
                        "Content-Disposition": f'attachment; filename="{filename}"',
                        "X-Output-Format-Version": CSV_FORMAT_VERSION,
                        "X-App-Version": version.APP_VERSION,
                    })


def reports_table(found, base):
    """業績・出張報告のCSVの (見出し, 行)。found は apply_filters の結果。記録の書き出し（records.py）でも使う。"""
    columns = _csv_columns()
    with db.connect() as conn:
        files = {}
        for a in conn.execute(
            """SELECT fl.target_id AS report_id, sf.storage_root, sf.rel_path
               FROM file_links fl JOIN stored_files sf ON sf.id = fl.file_id
               WHERE fl.target_type='report' AND fl.role='attachment'
                 AND sf.deleted_at IS NULL ORDER BY fl.id"""
        ):
            files.setdefault(a["report_id"], []).append(nas.unc_of(a["storage_root"], a["rel_path"]))
    names = {m["id"]: m["name"] for m in db.members()}
    # 出張の列（出張先・日程・本文）は、つながった出張から埋める（取り込むと出張を作ってつなぐ。importer.py）
    with db.connect() as conn:
        trip_data = {t["id"]: json.loads(t["data"]) for t in conn.execute(
            "SELECT id, data FROM trips WHERE deleted_at IS NULL AND cancelled_at IS NULL")}
    header = ["番号", "年度", "日付", "種類", "報告者", "関わり", "題目・用件", "引用文", "出張",
              "研究室のメンバー（著者・発明者・受賞者）",
              *[label for _, label, _ in columns], "NASのフォルダ", "NASに保存したファイル", "提出日時", "更新日時", "URL"]
    rows = []
    for r, d, role in found:
        trip_id = r["trip_id"] if "trip_id" in r.keys() else None
        d = {**trip_data.get(trip_id, {}), **d}
        values = []
        for key, _, type_ in columns:
            value = d.get(key, "")
            if type_ == "affiliations":
                value = citation.affiliation_note(value)
            elif type_ == "authors_list":
                value = csv_schema.authors_cell(value, d.get(key[:-len("_list")] + "_lang"), names)
            values.append(value)
        rows.append([
            r["id"], fiscal_year(r["event_date"]) or "", r["event_date"],
            fields.CATEGORY_NAMES.get(r["category"], r["category"]), r["member_name"], role or "",
            r["title"], cite_text(r, d) if r["category"] in CITED else "",
            "あり" if trip_id in trip_data else "",
            "、".join(names.get(i, f"番号{i}") for i in sorted(authors.member_ids(d))),
            *values, research_data.unc(r["data_dir"]) if r["data_dir"] else "",
            "\n".join(files.get(r["id"], [])), r["created_at"], r["updated_at"],
            f"{base}/reports/{r['id']}",
        ])
    return header, rows


@router.get("/reports.csv")
def reports_csv(request: Request):
    f = _filters(request)
    header, rows = reports_table(apply_filters(load_reports(), f), str(request.base_url).rstrip("/"))
    name = "reports" + (f"_{f['fy']}" if f["fy"] else "") + (f"_{f['category']}" if f["category"] else "")
    return _csv_response(header, rows, name + ".csv")


# ---------------------------------------------------------------------------
# 人のページ
# ---------------------------------------------------------------------------

MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def _timeline(member, mine, progress_items, events, trip_views=()):
    """その人の活動を、年度→月の順に1本に並べる（新しい順）。"""
    entries = []
    for p in progress_items:
        entries.append({"date": p["meeting_date"], "kind": i18n.msg("進捗資料", "Progress"), "cls": "progress", "url": f"/progress/{p['id']}",
                        "title": p["title"], "note": progress_page.code(p)
                        + (i18n.msg("（共著）", " (co-author)") if p["member_id"] != member["id"] else "")})
    for r, d, role in mine:
        kind = i18n.msg(fields.CATEGORY_NAMES.get(r["category"], r["category"]).split("（")[0],
                        i18n.category_en(r["category"]).split(" (")[0])
        entries.append({"date": r["event_date"], "kind": kind, "cls": f"cat-{r['category']}", "url": f"/reports/{r['id']}",
                        "title": r["title"], "trip": bool(r["went_on_trip"]),
                        "note": i18n.msg("共著", "co-author") if role == "共著者" else ""})
    for t in trip_views:  # 発表の無い出張（発表した出張は、発表の行に「＋出張」と出る）
        if not t["presented"]:
            entries.append({"date": t["start"], "kind": i18n.msg("出張", "Trip"), "cls": "trip", "url": f"/trips/{t['id']}",
                            "title": t["d"].get("purpose", ""), "note": t["d"].get("trip_place", "")})
    for e in events:
        entries.append({"date": e["start_date"], "kind": i18n.msg("行事", "Event"), "cls": "event", "url": f"/photos/events/{e['id']}",
                        "title": e["name"], "note": e["place"]})
    entries.sort(key=lambda x: x["date"] or "", reverse=True)
    years = OrderedDict()
    for x in entries:
        fy = fiscal_year(x["date"])
        month = (i18n.msg(f"{int(x['date'][5:7])}月", MONTHS_EN[int(x['date'][5:7]) - 1]) if fy
                 else i18n.msg("日付なし", "No date"))
        years.setdefault(fy, OrderedDict()).setdefault(month, []).append(x)
    return years


@router.get("/members/{member_id}", response_class=HTMLResponse)
def member_detail(request: Request, member_id: int):
    member = db.member(member_id)
    with db.connect() as conn:
        if not member:
            return HTMLResponse("このメンバーは見つかりません。", status_code=404)
        events = conn.execute(
            """SELECT e.* FROM photos p JOIN events e ON e.id = p.event_id
               WHERE p.uploader = ? GROUP BY e.id ORDER BY e.start_date DESC""", (member["name"],),
        ).fetchall()

    items = load_reports()
    mine = [(r, d, role_of(member, r, d)) for r, d in items]
    mine = [x for x in mine if x[2]]
    progress_items = progress_page.of_member(member["id"])

    # 業績リスト：年度ごと、新しい順。研究室誌・HPに載る種類（A〜F）だけ
    works = OrderedDict()
    for r, d, role in mine:
        if r["category"] in CITED:
            works.setdefault(fiscal_year(r["event_date"]), []).append({
                "r": r, "role": role, "cite": cite_text(r, d),
                "category": fields.CATEGORY_NAMES.get(r["category"], r["category"]),
            })

    # 年度×種類の件数（進捗資料も数える）
    counts = Counter((fiscal_year(r["event_date"]), r["category"]) for r, _, _ in mine)
    counts.update((p["fiscal_year"], "P") for p in progress_items)
    years = sorted({y for y, _ in counts if y}, reverse=True)

    trip_views = trips_page.all_views(member["name"])

    # 研究データ：人のフォルダ（NASを読む）と、業績ごとのフォルダ
    overview = research_data.member_overview(member) if member["data_dir"] else None
    report_folders = []
    for r, d, role in mine:
        if role == "報告者" and r["data_dir"]:
            report_folders.append({"r": r, "c": research_data.check_folder(r["data_dir"])})
    progress_checks = [{"p": p, "c": research_data.check_progress(p)}
                       for p in progress_items if p["member_id"] == member["id"]]

    return templates.TemplateResponse(request, "member_detail.html", {
        "due": notify.due_for_member(member["name"]),
        "m": member, "works": works, "counts": counts, "years": years,
        "categories": [("P", i18n.msg("進捗資料", "Progress"))] + fields.CATEGORIES, "trips": trip_views, "events": events,
        "total": len(mine), "timeline": _timeline(member, mine, progress_items, events, trip_views),
        "overview": overview, "report_folders": report_folders, "progress_checks": progress_checks,
        "code": progress_page.code, "research_ready": bool(research_data.root()),
        # 年度ごとの所属（経歴と、活動の流れの年度の見出しに出す）
        # 在籍していた年度だけ（修了した次の年度からは出さない）
        "career": {fy: members_page.fy_label(rows, fy) for fy, rows in db.terms_by_fy(member["id"]).items()
                   if any(r["status"] == db.active_status() for r in rows)},
    })


# ---------------------------------------------------------------------------
# 集計
# ---------------------------------------------------------------------------

@router.get("/stats", response_class=HTMLResponse)
def stats(request: Request, fy: int = 0):
    items = load_reports()
    by_year = Counter((fiscal_year(r["event_date"]), r["category"]) for r, _ in items)
    years = _years(items)
    fy = fy or (years[0] if years else 0)

    # その年度の人×種類（共著も数える。1件の報告が何人にも数えられる）
    in_year = [(r, d) for r, d in items if fiscal_year(r["event_date"]) == fy]
    people = []
    for m in db.members():
        c = Counter(r["category"] for r, d in in_year if role_of(m, r, d))
        if c:
            people.append({"m": m, "c": c, "total": sum(c.values())})

    return templates.TemplateResponse(request, "stats.html", {
        "years": years, "by_year": by_year, "fy": fy, "people": people,
        "categories": fields.CATEGORIES,
    })
