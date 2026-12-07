"""DOIからの書誌の自動入力。登録画面の DOI の欄の「DOIから入れる」（static/report.js）が呼ぶ。

    POST /doi/lookup … doi・category（A か B）
        → {"ok": 真偽, "message": 失敗の理由, "values": {欄のキー: 値}, "authors": [{"member": id か null, "name": 表記}]}

- 書誌は CrossRef（https://api.crossref.org/works/<DOI>）から取る。送るのは DOI だけ（名前などは送らない）。
- 入れる欄は FILL_KEYS（種類ごと）。B の会議名は CrossRef では予稿集の名前になり、一覧の会議名と合わないので入れない。
- 画面は、空の欄にだけ入れる（書いてある欄は上書きしない）。著者は、著者の欄が空（報告者だけ）のときだけ入れる。
- 著者は、メンバー表の英語名（名・姓）と同じ人を研究室の人にし、ほかは「その他」として論文の表記のまま。
入れる欄を変えたいときは FILL_KEYS と _values、DOI の書き方の許し方は normalize。
"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from rules import authors
from core import db
from core import i18n
from rules import names

router = APIRouter()

API = "https://api.crossref.org/works/"
TIMEOUT = 10
FILL_KEYS = {
    "A": ("title", "journal", "volume", "number", "page_start", "page_end", "published"),
    "B": ("title", "page_start", "page_end"),
}


def normalize(text):
    """「https://doi.org/10.1/x」「doi:10.1/x」なども「10.1/x」に。DOI の形でなければ ""。"""
    text = (text or "").strip()
    text = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", text, flags=re.I)
    return text if re.fullmatch(r"10\.\d{4,9}/\S+", text) else ""


def fetch(doi):
    """CrossRef の message 部分。見つからない・つながらないときは例外（LookupError・OSError）。"""
    req = urllib.request.Request(API + urllib.parse.quote(doi, safe="/:;()"),
                                 headers={"User-Agent": "gyoseki-report/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
            return json.load(response)["message"]
    except urllib.error.HTTPError as err:
        if err.code == 404:
            raise LookupError(doi) from err
        raise


def _first(items):
    return re.sub(r"\s+", " ", items[0]).strip() if items else ""


def _published_month(message):
    """発行年月（YYYY-MM）。印刷版の日付、なければ出版の日付。"""
    for key in ("published-print", "published", "issued", "published-online"):
        parts = (message.get(key) or {}).get("date-parts") or [[]]
        if len(parts[0]) >= 2 and parts[0][0]:
            return f"{parts[0][0]:04d}-{parts[0][1]:02d}"
    return ""


def _values(message, category):
    pages = (message.get("page") or "").replace("–", "-").split("-", 1)
    found = {
        "title": _first(message.get("title")),
        "journal": _first(message.get("container-title")),
        "volume": message.get("volume", ""),
        "number": message.get("issue", ""),
        "page_start": pages[0].strip(),
        "page_end": pages[1].strip() if len(pages) > 1 else "",
        "published": _published_month(message),
    }
    return {k: str(found[k]) for k in FILL_KEYS[category] if found.get(k)}


def _name_key(words):
    return tuple(sorted(w.lower() for w in words))


def _crossref_authors(message, members):
    """論文の著者の並び。メンバー表の英語名（名・姓の語の組）と同じ人は、その人の番号を付ける。"""
    by_name = {}
    for m in members:
        words = names.primary_words(m["name_en"])
        if len(words) >= 2:
            by_name.setdefault(_name_key((words[0], words[-1])), m["id"])
    rows = []
    for a in message.get("author") or []:
        given, family = (a.get("given") or "").strip(), (a.get("family") or "").strip()
        name = " ".join(x for x in (given, family) if x) or (a.get("name") or "").strip()
        if not name:
            continue
        words = names.primary_words(f"{given} {family}")
        member = by_name.get(_name_key((words[0], words[-1]))) if len(words) >= 2 else None
        rows.append({"member": member, "name": name})
    return rows


def lookup(doi_text, category):
    """{"ok", "message", "values", "authors"}。message は失敗の理由（i18n.msg）。"""
    if category not in FILL_KEYS:
        return {"ok": False, "message": i18n.msg("DOIから入れられるのは、論文と国際会議だけです。",
                                                  "Filling from a DOI works only for journal papers and international conferences.")}
    doi = normalize(doi_text)
    if not doi:
        return {"ok": False, "message": i18n.msg("DOIの形ではありません（例：10.1000/abc.2025.123）。",
                                                  "This is not a DOI (e.g. 10.1000/abc.2025.123).")}
    try:
        message = fetch(doi)
    except LookupError:
        return {"ok": False, "message": i18n.msg(f"DOI「{doi}」の書誌が見つかりません（まだ登録されていないかもしれません）。手で入れてください。",
                                                  f"No record was found for DOI “{doi}” (it may not be registered yet). Please fill in by hand.")}
    except (OSError, ValueError, KeyError):
        return {"ok": False, "message": i18n.msg("書誌を取りに行けませんでした（CrossRefにつながらない）。手で入れてください。",
                                                  "Could not fetch the record (CrossRef did not respond). Please fill in by hand.")}
    members = [{"id": m["id"], "name_en": authors.english_name(m)} for m in db.members()]
    return {"ok": True, "message": "", "doi": doi, "values": _values(message, category),
            "authors": _crossref_authors(message, members)}


@router.post("/doi/lookup")
async def doi_lookup(request: Request):
    form = await request.form()
    result = lookup(form.get("doi") or "", form.get("category") or "")
    result["message"] = i18n.loc(result["message"], request) if result["message"] else ""
    return JSONResponse(result)
