"""表示・出力に使うアプリケーションバージョン。

版の読み方は1か所：
- 番号（BASE_VERSION）は、機能の区切りで手で上げる（上げ方は docs/開発と試験.md の3.「版」）。
- ビルド（BUILD）は、プログラム・画面・JS/CSS の中身から自動で決まる（手で触らない）。直すたびに必ず変わる。
  日付は最後に直したファイルの更新日、記号は中身のハッシュ。コンテナの中に .git は無いので、git の commit ID は使わない。
画面・/healthz・CSV/PDF/HTMLの出力は APP_VERSION（= 番号＋ビルド）を使う。画面や出力に版を手書きしない。
"""
import hashlib
import pathlib
from datetime import datetime

BASE_VERSION = "V1.0"

_ROOT = pathlib.Path(__file__).resolve().parent.parent   # web/（このファイルは web/core/）
_SUFFIXES = {".py", ".html", ".js", ".css", ".txt"}


def _build_id() -> str:
    """プログラム・テンプレート・静的ファイルの中身から、日付とハッシュを作る"""
    files = sorted(
        p for p in _ROOT.rglob("*")
        if p.is_file() and p.suffix in _SUFFIXES and "__pycache__" not in p.parts and "dev" not in p.relative_to(_ROOT).parts
    )
    digest = hashlib.md5()
    newest = 0.0
    for p in files:
        digest.update(str(p.relative_to(_ROOT)).encode() + p.read_bytes())
        newest = max(newest, p.stat().st_mtime)
    day = datetime.fromtimestamp(newest).strftime("%Y-%m-%d") if newest else "unknown"
    return f"{day} {digest.hexdigest()[:7]}"


BUILD = _build_id()
APP_VERSION = f"{BASE_VERSION} ({BUILD})"
