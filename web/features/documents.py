"""配る資料・雛形を、システムの画面から見る・ダウンロードする（PDF・Office の本体はGitにもコンテナにも置かない）。

    /documents              … 資料の一覧（NASの「資料」の保存先の直下。管理画面「NASのフォルダ」の用途「資料」で決める）
    /documents/file?name=   … その1つを開く（PDFはブラウザで表示、ほかはダウンロード）

置き方：管理者が、NASの資料のフォルダにファイルを置く／差し替える（エクスプローラー）。システムは読むだけで、書かない。
ほかの画面からファイル（雛形など）を配るときは、ファイルへ直接つながず、このページ（LINK）へのリンクにする。
名前に「/」などが入っていても、一覧にある名前と一致したものしか読まない（一覧の外のファイルは読めない）。
"""
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from core import db
from core import files as file_types
from core import nas
from core.web_templates import templates

router = APIRouter()
LINK = "/documents"
TYPES = {e: file_types.MEDIA[e] for e in (".pdf", ".pptx", ".docx", ".xlsx")}   # 出す種類（種類の表は core/files.py の1か所）
MAX_BYTES = 50 * 1024 * 1024


def _folder():
    return db.get_setting("folder_documents")


def _listing():
    """[(名前, バイト数, 更新日)]（PDF・Office だけ。新しい日付の名前が上）。フォルダが未設定なら None。"""
    folder = _folder()
    if not folder:
        return None
    files = [f for f in nas.list_files_info(folder) if f[0].lower().endswith(tuple(TYPES))]
    return sorted(files, key=lambda f: f[0], reverse=True)


def size_label(n):
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, round(n / 1024))} KB"


@router.get("/documents", response_class=HTMLResponse)
def documents(request: Request):
    error = ""
    try:
        listed = _listing()
    except nas.NasError as err:
        listed, error = [], str(err)
    return templates.TemplateResponse(request, "documents.html", {
        "files": listed or [], "unset": listed is None, "error": error, "size_label": size_label})


@router.get("/documents/file")
def document_file(name: str = ""):
    try:
        listed = _listing()
    except nas.NasError as err:
        raise HTTPException(503, str(err))
    if not listed or name not in {f[0] for f in listed}:
        raise HTTPException(404, "資料が見つかりません。")
    try:
        data = nas.read_file(_folder(), name, MAX_BYTES)
    except nas.NasError as err:
        raise HTTPException(503, str(err))
    ext = file_types.ext(name)
    disposition = "inline" if ext == ".pdf" else "attachment"
    return Response(data, media_type=TYPES[ext],
                    headers={"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(name)}"})
