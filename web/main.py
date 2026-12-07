"""業績報告システムの画面（FastAPI）。

一般の画面（ログインなし。学内・学内VPNからだけ開ける前提）:
    /                 … トップ
    /report、/reports/{番号}(/edit・/history) … 業績の登録・詳細・修正（reports.py。誰でも直せる。変更は記録に残る）
    /reports（検索）・CSV・人のページ・集計 … research.py
    /photos           … 活動写真のアップロード（photos.py）
    /progress         … 進捗報告資料（progress.py）。研究データのNASのフォルダは research_data.py
    /members          … メンバー表（members.py）
    /sitemap          … 全機能のサイトマップ
    /readme           … 一般メンバー向けの使い方（/readme/naming はファイル名のルール）
管理画面（/admin、.env の ADMIN_USER / ADMIN_PASSWORD で /admin/login からログイン）は admin/pages.py・admin/auth.py。
"""
import threading
from contextlib import asynccontextmanager
from datetime import date
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from admin import pages as admin
from admin import auth as admin_auth
from features import backup
from core import db
from rules import fields
from core import i18n
from core import lab
from features import members
from features import notify
from features import outputs
from features import photos
from features import progress
from features import zip_import
from features import thesis_submit
from exchange import doi
from core import error_log
from exchange import researchmap_export
from features import documents
from core import files as file_open   # 提出したファイルを開く（開ける種類は files.TYPES。main の変数 files と分ける）
from features import filename_check
from features import readme_topics
from features import records
from features import relink
from features import reports
from features import research
from features import trips
from core import version
from core.i18n import msg
from core.web_templates import templates

@asynccontextmanager
async def lifespan(app):
    """起動したとき：DBを用意し、毎日のバックアップとリマインドの見回りを始める。
    （Starlette 1.0 で @app.on_event("startup") が使えなくなったので lifespan にした。2026-10-25）"""
    db.init()
    threading.Thread(target=backup.backup_loop, daemon=True).start()
    threading.Thread(target=notify.reminder_loop, daemon=True).start()
    yield


app = FastAPI(lifespan=lifespan)
app.add_exception_handler(Exception, error_log.handler)   # 思いがけない失敗：共通のエラー画面と記録（error_log.py）
app.mount("/static", StaticFiles(directory="static"), name="static")
app.include_router(admin_auth.router)   # 管理画面のログイン・ログアウト（ログインなしで開ける）
app.include_router(admin.router)
templates.env.globals["admin_user"] = admin_auth.admin_user   # ログインしている間だけ「ログアウト」を出す（base.html）
templates.env.globals["documents_link"] = documents.LINK   # ファイル（雛形など）を配るときは、資料のページへのリンクにする（documents.py）
app.include_router(outputs.router)
app.include_router(members.router)
app.include_router(photos.router)
app.include_router(filename_check.router)  # ファイル名の確認（提出画面から呼ぶ）
app.include_router(documents.router)  # 配る資料・雛形の一覧と表示（NASの資料フォルダ）
app.include_router(researchmap_export.router)  # researchmap向けCSV（メンバーごと）
app.include_router(file_open.router)  # 提出したファイルを開く（開ける種類は files.TYPES）
app.include_router(doi.router)  # DOIからの書誌の自動入力（登録画面から呼ぶ）
app.include_router(thesis_submit.router)  # 卒論・修論・博論の原稿を1本ずつ出す
app.include_router(zip_import.router)  # 資料のZip一括登録（進捗資料だけの機能ではない）
app.include_router(progress.router)
app.include_router(relink.router)
app.include_router(records.router)
app.include_router(research.router)
app.include_router(trips.router)
app.include_router(reports.router)  # 業績の登録・詳細・修正（reports.py）


@app.middleware("http")
async def language_cookie(request: Request, call_next):
    request.state.language = i18n.language(request)
    response = await call_next(request)
    requested = request.query_params.get("lang")
    if requested in i18n.TEXT:
        response.set_cookie("lang", requested, samesite="lax")
    return response


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {"members": db.members(active_only=True)})


@app.get("/me")
def me(id: int = 0):
    """トップの「自分のページを開く」。"""
    return RedirectResponse(f"/members/{id}" if id else "/", status_code=303)


@app.get("/sitemap", response_class=HTMLResponse)
def sitemap(request: Request):
    return templates.TemplateResponse(request, "sitemap.html")


@app.get("/readme", response_class=HTMLResponse)
def readme(request: Request):
    return templates.TemplateResponse(request, "readme.html")


@app.get("/readme/fields", response_class=HTMLResponse)
def readme_fields(request: Request):
    """業績・出張報告の設問の説明。fields.py の定義から作るので、設問を直せばここも変わる。"""
    return templates.TemplateResponse(request, "readme_fields.html", {
        "categories": fields.CATEGORIES, "fields_by_cat": fields.FIELDS,
        "trip_fields": fields.TRIP_FIELDS, "trip_only_fields": fields.TRIP_ONLY_FIELDS,
        "common_end_fields": fields.COMMON_END_FIELDS,
        "trip_asked": fields.TRIP_ASKED, "is_required": fields.is_required,
    })


@app.get("/readme/naming", response_class=HTMLResponse)
def readme_naming(request: Request):
    """ファイル名のルール（進捗資料・学会の資料・出張報告・卒論修論に共通。規則は filename_rule.py、PDFは規則PDF）。区分Aの語は管理画面の一覧から"""
    return templates.TemplateResponse(request, "readme_naming.html", {
        "words": db.category_a_words(), "lang": i18n.language(request), "venue_label": db.venue_list_label})


@app.get("/readme/naming.pdf")
def readme_naming_pdf(request: Request):
    """配布用のファイル名の規則のPDF。画面と同じ本文（_naming_rules.html）と、今の区分Aの一覧から作る。
    一覧や規則を変えたら、管理者がこれを落として Teams・NAS の古いPDFと差し替える（docs/管理者の運用.md）。"""
    from weasyprint import HTML
    en = request.query_params.get("lang") == "en"
    today = date.today().isoformat()
    html = templates.get_template("naming_pdf.html").render(
        en=en, words=db.category_a_words(), venue_label=db.venue_list_label,
        header_left=(f"{lab.lab_name('en')}   File naming rules" if en else f"{lab.lab_name('ja')}　ファイル名規則"),
        edition=(f"As of {date.today():%B %Y}" if en else f"{date.today().year}年{date.today().month}月版"),
        footer=(f"Made by the system on {today}. The latest is in the system." if en
                else f"業績報告システムから作成（{today}）"))
    name = f"file-naming-rules_{today}.pdf" if en else f"ファイル名規則_{today}.pdf"
    return Response(HTML(string=html).write_pdf(), media_type="application/pdf",
                    headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(name)}"})


@app.get("/readme/naming/wizard", response_class=HTMLResponse)
def readme_naming_wizard(request: Request):
    """設定するファイル名を、質問に答えて作る画面。規則の組み立ては templates/naming_wizard.html の script（filename_rule.py と同じ規則）。"""
    members = [{"id": m["id"], "name": m["name"], "name_en": m["name_en"] or ""} for m in db.members(active_only=True)]
    return templates.TemplateResponse(request, "naming_wizard.html", {
        "words": db.category_a_words(), "members": members, "lang": i18n.language(request),
        "embed": request.query_params.get("embed") == "1"})


@app.get("/readme/{topic}", response_class=HTMLResponse)
def readme_topic(request: Request, topic: str):
    if topic not in {"progress", "reports", "photos", "other"}:
        return RedirectResponse("/readme", status_code=303)
    lang = "en" if i18n.language(request) == "en" else "ja"
    return templates.TemplateResponse(request, "readme_topic.html", {"topic": topic, "c": lab.fill_all(readme_topics.TOPICS[topic][lang], lang),
                                                                      "actions": readme_topics.ACTIONS[topic],
                                                                      "links": readme_topics.LINKS[topic]})


# 項目ごとの「リマインドに載せない」（ログインなし。誰でも付け外しでき、変更の記録に残る。2026-10-30）
REMIND_BACK = {"reports": "/reports/{}", "progress": "/progress/{}", "trips": "/trips/{}"}


@app.post("/remind/{table}/{row_id}")
async def remind_toggle(request: Request, table: str, row_id: int):
    if table not in REMIND_BACK:
        return HTMLResponse(i18n.loc(msg("見つかりません。", "Not found."), request), status_code=404)
    form = await request.form()
    db.set_no_remind(table, row_id, form.get("no_remind") == "1", "ログインなしの画面")
    return RedirectResponse(REMIND_BACK[table].format(row_id), status_code=303)


@app.get("/healthz")
def healthz():
    return {"ok": True, "version": version.APP_VERSION}
