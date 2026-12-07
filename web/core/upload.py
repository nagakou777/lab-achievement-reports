"""共通アップロード受信処理。

受信したファイルを一時領域へチャンク単位で保存し、サイズと件数を検査する。
NASへの保存は呼び出し側が検査成功後に行う。
"""
import os
import tempfile
from dataclasses import dataclass

from core.i18n import msg


class UploadError(Exception):
    """利用者へそのまま表示できるアップロードエラー。"""


def _limit(name, default):
    value = os.environ.get(name, "").strip()
    if not value:
        return default
    try:
        parsed = int(value)
    except ValueError as err:
        raise UploadError(f"{name} は整数で設定してください。") from err
    if parsed <= 0:
        raise UploadError(f"{name} は1以上で設定してください。")
    return parsed


def photo_limits():
    """写真のアップロードの上限：1回20枚、1枚の大きさは業績・進捗資料と同じ。"""
    return {
        "max_files": _limit("PHOTO_MAX_FILES", 20),
        "max_file_bytes": _limit("UPLOAD_MAX_FILE_BYTES", 100 * 1024 * 1024),
    }


def limits():
    return {
        "max_files": _limit("UPLOAD_MAX_FILES", 20),
        "max_file_bytes": _limit("UPLOAD_MAX_FILE_BYTES", 100 * 1024 * 1024),
        "max_total_bytes": _limit("UPLOAD_MAX_TOTAL_BYTES", 500 * 1024 * 1024),
    }
CHUNK_SIZE = 1024 * 1024


@dataclass
class StagedUpload:
    original_name: str
    path: str
    size_bytes: int


def stage(uploads):
    """UploadFile相当の列挙を一時ファイルへ保存して検査する。

    途中で失敗した場合は、同じ呼び出しで作成した一時ファイルをすべて削除する。
    """
    uploads = list(uploads)
    configured_limits = limits()
    if len(uploads) > configured_limits["max_files"]:
        raise UploadError(msg(f"一度に選べるファイルは{configured_limits['max_files']}個までです。",
                              f"Up to {configured_limits['max_files']} files can be chosen at once."))

    staged = []
    total = 0
    try:
        for upload in uploads:
            name = (getattr(upload, "filename", "") or "").strip()
            if not name:
                raise UploadError(msg("ファイル名を取得できないファイルがあります。", "Some files have no file name."))
            fd, path = tempfile.mkstemp(prefix="gyoseki-upload-")
            os.close(fd)
            size = 0
            try:
                with open(path, "wb") as out:
                    while True:
                        chunk = upload.file.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        size += len(chunk)
                        total += len(chunk)
                        if size > configured_limits["max_file_bytes"]:
                            raise UploadError(msg(
                                f"{name}: 1ファイルの容量上限（{configured_limits['max_file_bytes']}バイト）を超えています。",
                                f"{name}: exceeds the per-file size limit ({configured_limits['max_file_bytes']} bytes)."))
                        if total > configured_limits["max_total_bytes"]:
                            raise UploadError(msg(
                                f"合計容量上限（{configured_limits['max_total_bytes']}バイト）を超えています。",
                                f"The total exceeds the size limit ({configured_limits['max_total_bytes']} bytes)."))
                        out.write(chunk)
            except Exception:
                os.unlink(path)
                raise
            staged.append(StagedUpload(name, path, size))
    except Exception:
        cleanup(staged)
        raise
    return staged


def cleanup(staged):
    for item in staged:
        try:
            os.unlink(item.path)
        except FileNotFoundError:
            pass
