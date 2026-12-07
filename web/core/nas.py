"""NAS（SMB）への読み書き。

NASのフォルダはサーバーにマウントせず、アプリから直接SMBでつなぐ（アーカイブ管理アプリと同じやり方。
研究室サーバー側でマウントの設定をしなくてよい）。

このシステムがNASにするのは、フォルダを作ることと、新しいファイルを置くこと（上書きしない）だけ。
ファイル・フォルダの移動・名前の変更・削除はしない（人がエクスプローラーで行う。試し書きの小さなファイルだけは消す）。

書き込める範囲は2段階で制限する:
    1. NASのアカウントの権限と、.env の NAS_SMB_BASE_PATH（このシステムが触ってよい一番外側のフォルダ）
    2. 管理画面で用途ごとに選んだフォルダ（settings の folder_photos・folder_research など）
このモジュールの関数に渡すパスは、すべて「BASE_PATH の中での相対パス」。
_to_unc() で、相対パスが BASE_PATH の外に出ないことを必ず確かめてから使う。
"""
import errno
import os
import re
import uuid
from datetime import datetime

import smbclient
import smbclient.path
from smbprotocol.exceptions import SMBAuthenticationError, SMBConnectionClosed

HOST = os.environ.get("NAS_SMB_HOST", "")
DISPLAY_HOST = os.environ.get("NAS_DISPLAY_HOST", "").strip() or HOST
SHARE = os.environ.get("NAS_SMB_SHARE", "")
BASE_PATH = os.environ.get("NAS_SMB_BASE_PATH", "").strip("\\/")
USER = os.environ.get("NAS_SMB_USER", "")
PASSWORD = os.environ.get("NAS_SMB_PASSWORD", "")
DOMAIN = os.environ.get("NAS_SMB_DOMAIN", "")

# DBのバックアップの2つ目の置き先。ファイルの本体（上のNAS）とは別のNASにする（NASが1台壊れても
# DBのバックアップが残るように）。パスワードを含むので管理画面ではなく .env で決める。
BACKUP2 = {key: os.environ.get(f"DB_BACKUP2_{key.upper()}", "").strip()
           for key in ("host", "display_host", "share", "path", "user", "password", "domain")}

# 用途ごとの保存先。キーは settings の folder_<キー>
PURPOSES = {
    "photos": "活動写真",
    "research": "研究データ（人ごとのフォルダ。進捗資料・学会・論文のファイルもここ）",
    "backups": "DBのバックアップ",
    "documents": "資料（配る資料・雛形。/documents に出す）",
}

# Windowsのファイル名に使えない文字
_FORBIDDEN = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class NasError(Exception):
    pass


def smb_configured():
    return bool(HOST and SHARE)


def root_label():
    path = rf"\\{DISPLAY_HOST}\{SHARE}"
    return rf"{path}\{BASE_PATH}" if BASE_PATH else path


def _auth():
    """smbclient の各関数に毎回渡す認証情報。
    smbclient は、つないでいたセッションが（時間切れなどで）切れると、渡された認証情報で自動的に
    つなぎ直す。渡していないと、ユーザー名なしでつなごうとして認証エラーになる
    （2026-10-20 研究室サーバーで発生：SpnegoError「No username or password was specified」）。"""
    username = f"{DOMAIN}\\{USER}" if DOMAIN else USER
    return {"username": username, "password": PASSWORD}


def _call(operation):
    """NASへの操作を1回やり直し付きで行う。失敗したら NasError（画面に理由を出す）にする。"""
    if not (USER and PASSWORD):
        raise NasError("NASのユーザー名・パスワードが .env に書かれていません（NAS_SMB_USER / NAS_SMB_PASSWORD）。")
    try:
        return operation()
    except (SMBConnectionClosed, SMBAuthenticationError):
        # 古いセッションが残っていると認証し直せないことがあるので、捨ててからやり直す
        smbclient.reset_connection_cache()
        try:
            return operation()
        except SMBAuthenticationError as err:
            raise NasError(f"NASにログインできません。.env のユーザー名・パスワード・ドメインを確かめてください（{err}）") from err
    except OSError as err:
        if "0xc000006d" in str(err).lower():  # STATUS_LOGON_FAILURE（ユーザー名かパスワードが違う）
            raise NasError("NASにログインできません。.env のユーザー名・パスワード・ドメインを確かめてください。") from err
        raise


def safe_name(name, fallback="file"):
    """ファイル名・フォルダ名1つ分を、NASに置いても安全な形にする。
    区切り文字や .. を含めない（ここでフォルダの外に出ることはできない）。"""
    name = _FORBIDDEN.sub("_", name or "").strip().strip(".")
    return name[:120] or fallback


def split_rel(rel):
    """相対パスを要素に分ける。.. や空の要素があれば拒否する。"""
    parts = [p for p in re.split(r"[\\/]+", rel or "") if p != ""]
    for p in parts:
        if p in (".", "..") or _FORBIDDEN.search(p):
            raise NasError(f"使えないフォルダ名が含まれています: {p}")
    return parts


def _to_unc(rel):
    parts = ([BASE_PATH] if BASE_PATH else []) + split_rel(rel)
    return "\\".join([rf"\\{HOST}\{SHARE}"] + parts)


def list_dirs(rel=""):
    """rel の直下のフォルダ名の一覧（管理画面のフォルダ選択用）。"""
    unc = _to_unc(rel)
    try:
        entries = _call(lambda: list(smbclient.scandir(unc, **_auth())))
    except OSError as err:
        raise NasError(f"{unc} を読めません: {err}") from err
    return sorted(e.name for e in entries if e.is_dir())


# エクスプローラーなどが勝手に作るファイル（写真として数えない）
_IGNORED = {"thumbs.db", "desktop.ini", ".ds_store"}


def list_files(folder_rel, rel_in_folder):
    """フォルダの直下のファイル名とフォルダ名。フォルダがまだ無ければ空。"""
    unc = _to_unc("/".join(split_rel(folder_rel) + split_rel(rel_in_folder)))
    try:
        entries = _call(lambda: list(smbclient.scandir(unc, **_auth())))
    except OSError as err:
        if err.errno == errno.ENOENT or "0xc0000034" in str(err).lower() or "0xc000003a" in str(err).lower():
            return [], []
        raise NasError(f"{unc} を読めません: {err}") from err
    files = sorted(e.name for e in entries
                   if not e.is_dir() and e.name.lower() not in _IGNORED and not e.name.startswith("."))
    dirs = sorted(e.name for e in entries if e.is_dir())
    return files, dirs


def list_files_info(folder_rel, rel_in_folder=""):
    """フォルダの直下のファイルの [(名前, バイト数, 更新日時（文字）)]。フォルダが無ければ空。"""
    unc = _to_unc("/".join(split_rel(folder_rel) + split_rel(rel_in_folder)))
    try:
        entries = _call(lambda: list(smbclient.scandir(unc, **_auth())))
    except OSError as err:
        if err.errno == errno.ENOENT or "0xc0000034" in str(err).lower() or "0xc000003a" in str(err).lower():
            return []
        raise NasError(f"{unc} を読めません: {err}") from err
    out = []
    for e in sorted(entries, key=lambda e: e.name):
        if e.is_dir() or e.name.lower() in _IGNORED or e.name.startswith("."):
            continue
        st = e.stat()
        out.append((e.name, st.st_size, datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")))
    return out


def read_file(folder_rel, rel_in_folder, limit):
    """ファイルの中身（バイト列）。limit バイトを超えるときは NasError（配る資料用。大きすぎるものは読まない）。"""
    unc = _to_unc(_join_path(folder_rel, rel_in_folder))
    try:
        with _call(lambda: smbclient.open_file(unc, mode="rb", **_auth())) as f:
            data = f.read(limit + 1)
    except OSError as err:
        raise NasError(f"{unc} を読めません: {err}") from err
    if len(data) > limit:
        raise NasError("ファイルが大きすぎます。")
    return data


def open_read(folder_rel, rel_in_folder):
    """ファイルを読むために開く（少しずつ read(n) で読む。使い終わったら close）。開けなければ NasError。
    smbclient のファイルは、read(n) のたびにNASから n バイトずつ取るので、大きいファイルでもメモリに全部は載らない。"""
    unc = _to_unc(_join_path(folder_rel, rel_in_folder))
    try:
        return _call(lambda: smbclient.open_file(unc, mode="rb", **_auth()))
    except OSError as err:
        raise NasError(f"{unc} を読めません: {err}") from err


def is_inside(folder_rel, rel):
    """rel が folder_rel（管理画面で選んだフォルダ）の中かどうか。"""
    folder = split_rel(folder_rel)
    target = split_rel(rel)
    return target[: len(folder)] == folder


def _makedirs(rel):
    unc = _to_unc(rel)
    _call(lambda: smbclient.makedirs(unc, exist_ok=True, **_auth()))


def save_dir(rel):
    """BASE_PATH の中にフォルダを作る（管理画面で新しい保存先を作るとき）。"""
    try:
        _makedirs("/".join(split_rel(rel)))
    except OSError as err:
        raise NasError(f"フォルダを作れません: {err}") from err


def save_file(folder_rel, sub_dirs, filename, fileobj):
    """管理画面で選んだフォルダ folder_rel の下の sub_dirs に、ファイルを保存する。
    同じ名前があれば _2, _3 … を付ける。戻り値は folder_rel の中での相対パス。"""
    if not folder_rel:
        raise NasError("保存先のフォルダが管理画面で選ばれていません。")
    subs = [safe_name(d, "_") for d in sub_dirs]
    name = safe_name(filename)
    stem, ext = os.path.splitext(name)
    dir_rel = "/".join(split_rel(folder_rel) + subs)
    if not is_inside(folder_rel, dir_rel):  # 念のため（safe_name で外には出られないはず）
        raise NasError("保存先がフォルダの外になっています。")
    try:
        _makedirs(dir_rel)
        for i in range(1, 1000):
            candidate = name if i == 1 else f"{stem}_{i}{ext}"
            unc = _to_unc(f"{dir_rel}/{candidate}")
            try:
                # mode "xb": 既にあれば失敗する（上書きしない）
                out = _call(lambda: smbclient.open_file(unc, mode="xb", **_auth()))
            except OSError as err:
                if err.errno == errno.EEXIST:
                    continue
                raise
            try:
                with out:
                    while chunk := fileobj.read(1024 * 1024):
                        out.write(chunk)
            except Exception as err:  # 書いている途中で失敗した：途中までのファイルを消す
                _remove_partial(unc, f"{dir_rel}/{candidate}", err)
                raise
            return "/".join(subs + [candidate])
    except OSError as err:
        raise NasError(f"NASに保存できませんでした: {err}") from err
    raise NasError("同じ名前のファイルが多すぎます。")


def _remove_partial(unc, rel, err):
    """途中まで書いたファイルを消す。NASとの接続が切れていて消せなければ、管理画面に出す（nas_leftovers）。
    この処理が作ったファイルだけを消す（mode "xb" で新しく作ったもの）。"""
    try:
        smbclient.reset_connection_cache()
        smbclient.remove(unc, **_auth())
        return
    except Exception as cleanup_err:
        print(f"途中まで書いたファイルを消せません: {cleanup_err!r}", flush=True)
    from core import db  # db は nas を読まないので循環しないが、使うときだけ読む
    with db.connect() as conn:
        conn.execute("INSERT INTO nas_leftovers (unc, error, created_at) VALUES (?, ?, ?)",
                     (_display_unc(rel), str(err)[:300], db.now()))


def _display_unc(rel):
    """NASの中の相対パス（共有フォルダから）を、利用者に見せる \\NAS\共有\… の形にする。"""
    return "\\".join([rf"\\{DISPLAY_HOST}\{SHARE}"] + ([BASE_PATH] if BASE_PATH else []) + split_rel(rel))


def backup2_configured():
    return bool(BACKUP2["host"] and BACKUP2["share"] and BACKUP2["path"])


def backup2_label():
    if not backup2_configured():
        return ""
    return "\\".join([rf"\\{BACKUP2['display_host'] or BACKUP2['host']}\{BACKUP2['share']}"]
                     + split_rel(BACKUP2["path"]))


def save_backup2(filename, fileobj):
    """2つ目の置き先（.env の DB_BACKUP2_*）に新しいファイルを置く（上書きしない）。戻り値は表示用のパス。"""
    if not backup2_configured():
        raise NasError("2つ目のバックアップ先が .env に書かれていません（DB_BACKUP2_HOST など）。")
    if not (BACKUP2["user"] and BACKUP2["password"]):
        raise NasError("2つ目のバックアップ先のユーザー名・パスワードが .env に書かれていません。")
    t = BACKUP2
    auth = {"username": f"{t['domain']}\\{t['user']}" if t["domain"] else t["user"], "password": t["password"]}
    dir_unc = "\\".join([rf"\\{t['host']}\{t['share']}"] + split_rel(t["path"]))
    name = safe_name(filename)

    def write():
        smbclient.makedirs(dir_unc, exist_ok=True, **auth)
        with smbclient.open_file(rf"{dir_unc}\{name}", mode="xb", **auth) as out:
            while chunk := fileobj.read(1024 * 1024):
                out.write(chunk)
    try:
        try:
            write()
        except (SMBConnectionClosed, SMBAuthenticationError):
            smbclient.reset_connection_cache()
            fileobj.seek(0)
            write()
    except (OSError, SMBAuthenticationError) as err:
        raise NasError(f"2つ目のバックアップ先に保存できませんでした: {err}") from err
    return rf"{backup2_label()}\{name}"


def delete_file(folder_rel, rel_path):
    """この保存処理で作成したファイルを削除する。"""
    if not folder_rel or not rel_path:
        raise NasError("削除するファイルの場所が不正です。")
    target_rel = _join_path(folder_rel, rel_path)
    if not is_inside(folder_rel, target_rel):
        raise NasError("削除先が保存先フォルダの外になっています。")
    try:
        _call(lambda: smbclient.remove(_to_unc(target_rel), **_auth()))
    except OSError as err:
        raise NasError(f"NASのファイルを削除できませんでした: {err}") from err


def test_write(folder_rel):
    """選んだフォルダに書き込めるか、小さなファイルを書いて消して確かめる。"""
    rel = "/".join(split_rel(folder_rel) + [f".write_test_{uuid.uuid4().hex[:8]}.tmp"])
    unc = _to_unc(rel)
    try:
        with _call(lambda: smbclient.open_file(unc, mode="xb", **_auth())) as out:
            out.write(b"test")
        _call(lambda: smbclient.remove(unc, **_auth()))
    except OSError as err:
        raise NasError(f"書き込めません: {err}") from err


def unc_of(folder_rel, rel_in_folder):
    """エクスプローラーで開くためのパス（表示用）。"""
    parts = ([BASE_PATH] if BASE_PATH else []) + split_rel(folder_rel) + split_rel(rel_in_folder)
    path = "\\".join([rf"\\{DISPLAY_HOST}\{SHARE}"] + parts)
    return path



def _join_path(folder_rel, rel_in_folder):
    return "/".join(split_rel(folder_rel) + split_rel(rel_in_folder))


def make_dirs(folder_rel, rel_in_folder):
    """管理画面で選んだフォルダの中にフォルダを作る（あればそのまま）。"""
    if not folder_rel:
        raise NasError("保存先のフォルダが管理画面で選ばれていません。")
    try:
        _makedirs(_join_path(folder_rel, rel_in_folder))
    except OSError as err:
        raise NasError(f"フォルダを作れません: {err}") from err


def exists(folder_rel, rel_in_folder):
    unc = _to_unc(_join_path(folder_rel, rel_in_folder))
    try:
        return _call(lambda: smbclient.path.exists(unc, **_auth()))
    except OSError:
        return False


def write_text_once(folder_rel, rel_in_folder, text):
    """テキストファイルを作る。もうあれば何もしない（人が書き足したものを上書きしない）。"""
    unc = _to_unc(_join_path(folder_rel, rel_in_folder))
    try:
        with _call(lambda: smbclient.open_file(unc, mode="xb", **_auth())) as out:
            out.write(text.replace("\n", "\r\n").encode("utf-8-sig"))  # Windows のメモ帳でも読めるように
        return True
    except OSError as err:
        if err.errno == errno.EEXIST:
            return False
        raise NasError(f"{unc} を作れません: {err}") from err


def read_text(folder_rel, rel_in_folder, limit=20000):
    """テキストファイルを読む（UTF-8、だめなら Shift_JIS）。無ければ None。"""
    unc = _to_unc(_join_path(folder_rel, rel_in_folder))
    try:
        with _call(lambda: smbclient.open_file(unc, mode="rb", **_auth())) as f:
            raw = f.read(limit)
    except OSError:
        return None
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc).replace("\r\n", "\n")
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")
