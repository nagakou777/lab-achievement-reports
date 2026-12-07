"""提出したファイルを画面からすぐ開く。

    GET /files/<番号>/<ファイル名>          … TYPES にある種類だけを返す。how が "tab" ならブラウザのタブで開く（inline）
    GET /files/<番号>/<ファイル名>?dl=1     … ダウンロード（attachment）
- 送り方：丸ごとメモリに読まず、先頭（HEAD）で種類を確かめてから、CHUNK ずつ読んで送る（ストリーミング）。

- Office（pptx・docx・xlsx など）は、画面の「アプリで開く」が Office の URI スキーム（ms-powerpoint:ofv|u|<この道のURL>）で
  アプリを起動し、アプリがこの道から読み取り専用で読む。横に「ダウンロード」。上書き保存（WebDAV）はしない。
- 開けるのは、システムが記録したファイル（stored_files。業績の添付・出張報告・Zipで足したものなど）のうち、TYPES にある種類だけ。
  番号で選び、NASの任意のパスは開かない。削除の印のあるもの・名前が合わないものは 404。
- 種類は、拡張子と中身の先頭（TYPES の head）の両方で確かめる。TYPES に無い種類は返さない（パスのコピーで開く）。
- 見える範囲：NASのアカウントが無い人でも、この画面に来られれば、TYPES の種類の中身を見られる（ログインなしのため。承知のうえ）。
**開ける種類を足す・外すときは TYPES だけを直す**（画面のボタンは links が TYPES から作る。ボタンの形は templates/_open.html）。
"""
import os
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from core import db
from core import i18n
from core import nas

router = APIRouter()
CHUNK = 1024 * 1024   # 少しずつ送る1回分。メモリに載るのはこの大きさだけなので、大きさの上限は置かない
HEAD = 1024           # 種類の確かめに読む先頭の大きさ
# ファイルの種類の共通の表（ここ1か所。2026-12-06 まで資料のページ・進捗資料・研究データに同じ表があった）
MEDIA = {   # 拡張子 → 返す種類。このシステムが扱う資料の種類の1か所（開く・資料のダウンロード・Zipで取り出す）
    ".pdf": "application/pdf",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ppt": "application/vnd.ms-powerpoint",
    ".doc": "application/msword",
    ".xls": "application/vnd.ms-excel",
}
SLIDE_EXTS = {".pptx", ".ppt", ".pdf"}   # 発表資料（進捗資料・研究データの確認）


def ext(name):
    """拡張子（小文字、点つき）。"""
    return os.path.splitext(name or "")[1].lower()


def base_name(path):
    """パス（NASの相対パス。\\ でも / でもよい）の最後のファイル名。"""
    return (path or "").replace("\\", "/").rsplit("/", 1)[-1]


# 開ける種類の一覧（ここ1か所）。拡張子 → media（返す種類）・head（中身の先頭1KBに含むはずの印のどれか）・how（tab＝ブラウザのタブで開く）
TYPES = {
    ".pdf": {"media": MEDIA[".pdf"], "head": (b"%PDF-",), "how": "tab"},
    # Office：アプリで開く（読み取り専用）＋ダウンロード。scheme は Office の URI スキーム
    **{e: {"media": MEDIA[e], "head": head, "how": "app", "scheme": scheme} for e, head, scheme in (
        (".pptx", (b"PK\x03\x04",), "ms-powerpoint"),
        (".docx", (b"PK\x03\x04",), "ms-word"),
        (".xlsx", (b"PK\x03\x04",), "ms-excel"),
        (".ppt", (b"\xd0\xcf\x11\xe0",), "ms-powerpoint"),
        (".doc", (b"\xd0\xcf\x11\xe0",), "ms-word"),
        (".xls", (b"\xd0\xcf\x11\xe0",), "ms-excel"),
    )},
}
NOT_FOUND = i18n.msg("ファイルが見つかりません（削除されたか、記録がないか、ここでは開けない種類です）。",
                     "File not found (deleted, not recorded, or a type that cannot be opened here).")


def _name(row):
    """URL の最後に付ける名前（NASに置いた名前）。"""
    return base_name(row["rel_path"])


def kind_of(name):
    """TYPES の行（開けない種類なら None）。"""
    return TYPES.get(ext(name))


def stored(file_id):
    with db.connect() as conn:
        return conn.execute("SELECT * FROM stored_files WHERE id=? AND deleted_at IS NULL", (file_id,)).fetchone()


def file_urls(row, request=None):
    """画面のボタンに使う道 {"view"（タブで開く）, "app"（アプリで開く）, "download"}。開けない種類なら全部 ""。
    row は stored_files の行（id・rel_path があればよい）。"""
    name = _name(row)
    kind = kind_of(name)
    out = {"view": "", "app": "", "download": ""}
    if not kind:
        return out
    path = f"/files/{row['id']}/{quote(name)}"
    if kind["how"] == "tab":
        out["view"] = path
    if kind["how"] == "app":
        # Office のアプリが、この道から読み取り専用で読む（ofv＝見るだけ。上書き保存はしない。直すときはパスのコピーから）
        if request is not None:
            out["app"] = f"{kind['scheme']}:ofv|u|{str(request.base_url).rstrip('/')}{path}"
        out["download"] = path + "?dl=1"
    return out


def links_for(target_type, target_id, role=None, request=None):
    """その業績・出張・進捗資料に記録された、開ける種類のファイルの一覧（記録の順）。"""
    return [{"name": _name(r), "original_name": r["original_name"], "field_key": r["field_key"], **file_urls(r, request)}
            for r in db.file_links_for(target_type, target_id)
            if r["deleted_at"] is None and (role is None or r["role"] == role) and kind_of(_name(r))]


@router.get("/files/{file_id}/{name}")
def open_file(request: Request, file_id: int, name: str, dl: str = ""):
    row = stored(file_id)
    kind = kind_of(name)
    if not row or name != _name(row) or not kind:
        raise HTTPException(404, i18n.loc(NOT_FOUND, request))
    try:
        source = nas.open_read(row["storage_root"], row["rel_path"])
    except nas.NasError as err:
        raise HTTPException(503, str(err))
    try:
        first = source.read(HEAD)   # 先頭だけ読んで種類を確かめてから送り始める
    except OSError as err:
        source.close()
        raise HTTPException(503, str(err))
    if not any(head in first for head in kind["head"]):  # 名前だけ合わせた別の中身は返さない
        source.close()
        raise HTTPException(404, i18n.loc(NOT_FOUND, request))
    disposition = "inline" if kind["how"] == "tab" and not dl else "attachment"
    return StreamingResponse(_chunks(source, first), media_type=kind["media"],
                             headers={"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(name)}",
                                      "X-Content-Type-Options": "nosniff"})


def _chunks(source, first):
    """確かめに読んだ先頭から、CHUNK ずつ送る。送り終わったら（途中で切れても）閉じる。"""
    try:
        yield first
        while chunk := source.read(CHUNK):
            yield chunk
    finally:
        source.close()
