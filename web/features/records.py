"""システムの記録（DB）をNASに書き出す（ログインなし）。

    /records                     … 書き出す画面（研究室全体の年度／人の年度・全期間）
    POST /records/lab            … 研究室全体の1年度分 → <研究データ>/研究室の記録/<年度>年度/書き出し_<日時>/
    POST /records/member/{番号}   … 人の1年度分か全期間 → <人のフォルダ>/システムの記録/書き出し_<範囲>_<日時>/

書き出すもの（どれも新しいフォルダに置く。前の書き出しは上書きしない）:
    記録.pdf        … 人が読む形：件数、業績リスト（引用文）、進捗資料、出張報告、行事
    業績.csv        … 業績・出張報告の全部の設問（/reports.csv と同じ列。Excelで集計できる。取り込める）
    README.txt      … 何がいつ書き出されたか
CSVは Excel で開ける UTF-8（BOM付き）。進捗資料・出張・行事・メンバー表は、記録.pdf で読む（CSVにはしない）。全部のデータは全データのJSON（json_backup.py）、DBそのもののバックアップは backup.py（毎日）。

人の全期間は、研究室にいた間（B4〜M2 の3年間など）の全部。卒業前に人のフォルダに残しておくと、
研究データと一緒に後輩に引き継げる。
"""
import io
from collections import Counter
from datetime import date, datetime
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from core import db
from core import lab
from core import once
from core.i18n import msg
from rules import fields
from core import nas
from features import progress as progress_page
from features import research
from features import research_data
from features import trips as trips_page
from core.web_templates import templates
from core import version
from features.photos import event_photos

router = APIRouter()
EXPORT_FORMAT_VERSION = "1"

# 書き出し先のフォルダの名前は「研究室の設定」のフォルダの名前（lab.folder の lab_records・member_records）


def _collect(member=None, fy=None):
    """書き出す範囲の記録。member が None なら研究室全体、fy が None なら全期間。"""
    in_fy = lambda day: fy is None or research.fiscal_year(day) == fy
    reports = []
    for r, d in research.load_reports():
        role = research.role_of(member, r, d) if member else None
        if (member is None or role) and in_fy(r["event_date"]):
            reports.append((r, d, role))
    progress_items = [p for p in progress_page.items()
                      if (fy is None or p["fiscal_year"] == fy)
                      and (member is None or p["member_id"] == member["id"]
                           or member["id"] in research_data.coauthor_ids(p))]
    # 出張は、その人が行ったもの（中止したものは除く）。(出張, 出張の値) の形（record_pdf.html）
    trips = [(t, t["d"]) for t in reversed(trips_page.all_views(member["name"] if member else None))
             if in_fy(t["start"])]
    with db.connect() as conn:
        if member:
            events = conn.execute(
                """SELECT e.* FROM photos p JOIN events e ON e.id = p.event_id WHERE p.uploader = ?
                   GROUP BY e.id ORDER BY e.start_date""", (member["name"],)).fetchall()
        else:
            events = conn.execute("SELECT * FROM events ORDER BY start_date").fetchall()
    events = [e for e in events if in_fy(e["start_date"])]
    return reports, progress_items, trips, events


def _pdf(title, scope, member, reports, progress_items, trips, events):
    from weasyprint import HTML

    works = []
    for code_, name in fields.CATEGORIES:
        if code_ in research.CITED:
            entries = [research.cite_text(r, d) for r, d, _ in sorted(reports, key=lambda x: x[0]["event_date"])
                       if r["category"] == code_]
            if entries:
                works.append((name, entries))
    internal = [r for r, d, _ in reports if r["category"] == "I"]
    people = []
    if member is None:
        for m in db.members():
            c = Counter(r["category"] for r, d, _ in reports if research.role_of(m, r, d))
            c["P"] = sum(1 for p in progress_items if p["member_id"] == m["id"])
            if sum(c.values()):
                people.append((m["name"], c))
    html = templates.get_template("record_pdf.html").render(
        title=title, scope=scope, member=member, works=works, internal=internal,
        progress=sorted(progress_items, key=lambda p: (p["meeting_date"], p["number"])),
        trips=trips, events=events, people=people, categories=fields.CATEGORIES, code=progress_page.code,
        now=datetime.now().strftime("%Y-%m-%d %H:%M"),
        counts={"works": sum(len(e) for _, e in works), "internal": len(internal), "progress": len(progress_items),
                "trips": len(trips), "events": len(events)},
    )
    return HTML(string=html).write_pdf()


def export(base, member=None, fy=None):
    """書き出して、(書き出したフォルダのUNC, ファイルの一覧, 失敗の一覧) を返す。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    scope = f"{fy}年度" if fy else "全期間"
    if member:
        if not member["data_dir"]:
            raise nas.NasError("この人の研究データのフォルダがありません。")
        folder, rel = research_data.split(member["data_dir"])
        if not nas.exists(folder, rel):
            raise nas.NasError("この人の研究データのフォルダが見つかりません（人のページで今の場所を選んでください）。")
        out = f"{rel}/{lab.folder('member_records')}/書き出し_{scope}_{stamp}"
        title = f"{member['name']} の記録（{scope}）"
    else:
        folder = research_data.root()
        if not folder:
            raise nas.NasError("研究データのフォルダが管理画面でまだ決まっていません。")
        out = f"{lab.folder('lab_records')}/{scope}/書き出し_{stamp}"
        title = f"{lab.lab_name('ja')}の記録（{scope}）"

    reports, progress_items, trips, events = _collect(member, fy)
    files = [
        ("業績.csv", research.csv_text(*research.reports_table(reports, base))),
    ]

    saved, failed = [], []

    def put(sub, name, data):
        try:
            nas.save_file(folder, nas.split_rel(out) + sub, name, io.BytesIO(data))
            saved.append("/".join(sub + [name]))
        except Exception as err:
            failed.append(f"{name}: {err}")

    try:
        put([], "記録.pdf", _pdf(title, scope, member, reports, progress_items, trips, events))
    except Exception as err:
        failed.append(f"記録.pdf: {err}")
    for name, text in files:
        put([], name, text.encode("utf-8"))
    readme = "\n".join([
        title, "",
        f"業績報告システムから書き出しました（{datetime.now().strftime('%Y-%m-%d %H:%M')}）。",
        f"システム: {base}",
        f"アプリバージョン: {version.APP_VERSION}",
        f"出力形式バージョン: {EXPORT_FORMAT_VERSION}", "",
        "記録.pdf      人が読む形（件数、業績リスト、進捗資料、出張報告、行事）",
        "業績.csv      業績・出張報告の全部の設問（Excelで開ける）",
        "",
        "書き出した時点の記録です。システムで後から直した内容は反映されません（もう一度書き出してください）。",
        "このフォルダはシステムが新しく作ったもので、前の書き出しは残っています。要らなければ消してかまいません。", "",
    ])
    put([], "README.txt", readme.replace("\n", "\r\n").encode("utf-8-sig"))
    db.log("記録の書き出し（ログインなし）", "記録をNASに書き出した", f"{title} → {out}（{len(saved)}個）")
    return nas.unc_of(folder, out), saved, failed


def _site_url(request):
    return str(request.base_url).rstrip("/")


@router.get("/records", response_class=HTMLResponse)
def records(request: Request):
    years = sorted({research.fiscal_year(r["event_date"]) for r, _ in research.load_reports()}
                   | {p["fiscal_year"] for p in progress_page.items()}
                   | {research.fiscal_year(date.today().isoformat())}, reverse=True)
    # 選べるのは今の在籍者だけ（修了生まで並ぶと長いため）。?member= で指された人は、修了していても選べる
    member_id = request.query_params.get("member", "")
    members = db.members(active_only=True) + [m for m in db.members(inactive_only=True) if str(m["id"]) == member_id]
    return templates.TemplateResponse(request, "records.html", {
        "years": [y for y in years if y], "members": members, "ready": bool(research_data.root()),
        "member_id": member_id, "msg": request.query_params.get("msg", ""),
    })


@router.post("/records/lab", response_class=HTMLResponse)
async def records_lab(request: Request):
    form = await request.form()
    fy = int(form.get("fy") or 0) or None
    return _done(request, None, fy, form.get("form_token") or "")


@router.post("/records/member/{member_id}", response_class=HTMLResponse)
async def records_member(request: Request, member_id: int):
    form = await request.form()
    member = db.member(member_id)
    if not member:
        return HTMLResponse("このメンバーは見つかりません。", status_code=404)
    scope = form.get("fy") or ""
    return _done(request, member, int(scope) if scope.isdigit() else None, form.get("form_token") or "")


def _done(request, member, fy, token=""):
    """書き出して完了画面を出す。同じ送信（ボタンを続けて押した・完了画面を再読み込みした）は2回書き出さない（once.py）。"""
    if not once.claim(token):
        return once.twice_response(request, templates, token, msg("書き出し", "export"))
    try:
        unc, saved, failed = export(_site_url(request), member, fy)
    except Exception as err:
        print(f"記録を書き出せません: {err!r}", flush=True)
        once.release(token)  # 直してもう一度送れるように
        return RedirectResponse("/records?msg=" + quote(f"書き出せません：{err}"), status_code=303)
    once.finish(token, f"/members/{member['id']}" if member else "/records")
    return templates.TemplateResponse(request, "records_done.html", {
        "unc": unc, "saved": saved, "failed": failed, "member": member, "scope": f"{fy}年度" if fy else "全期間",
    })
