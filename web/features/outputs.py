"""DBの業績から、研究室誌担当・HP担当に渡すものを作る（ログインなし）。

    /annual?fy=2025      … 研究室誌担当向け：年度（4月〜翌3月）の一覧
                           発表論文／学会・研究会発表等／その他／受賞／一年間の軌跡／想い出の写真
    /export/html?year=2026 … HP担当向け：archive.html に貼る HTML（暦年で区切る）

研究室誌は年度、HPは暦年で区切る（2025年度版とHPを照らして決めた）。
"""
import json
import re
from collections import OrderedDict
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from rules import authors
from rules import citation
from core import db
from rules import fields
from features import research_data
from core import version
from features.photos import event_photos
from core.web_templates import templates

router = APIRouter()
HTML_FORMAT_VERSION = "1"

# 研究室誌の「発表論文」の中の分け方（研究室誌の2025年度版の目次・本文に合わせた）
ANNUAL_SECTIONS = [
    ("ジャーナル論文・国際会議発表（海外）", ("A", "B")),
    ("学会・研究会発表等", ("C",)),
    ("その他", ("F",)),
]

# HPの archive.html の分け方（id は archive.html の見出しの id）
HP_SECTIONS = [
    ("list01", "投稿論文・国際会議", ("A", "B"), "ol"),
    ("list02", "研究会・セミナー", ("C", "F"), "ol"),
    ("list03", "特許", ("D",), "ul"),
    ("list04", "受賞", ("E",), "ul"),
]


def _reports(where, params):
    with db.connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM reports WHERE deleted_at IS NULL AND event_date != '' AND {where}", params
        ).fetchall()
    return [(r, json.loads(r["data"])) for r in rows]


def _session_key(text):
    """講演番号で並べるためのキー（B-4-23 → 数字の並びで比べる）。"""
    return [int(n) for n in re.findall(r"\d+", text or "")]


def _short_name(name):
    """「田中 太郎」→「田中」。空白がなければそのまま。"""
    return (name or "").split()[0] if (name or "").split() else name


# ---------------------------------------------------------------------------
# 研究室誌担当向け
# ---------------------------------------------------------------------------

@router.get("/annual", response_class=HTMLResponse)
def annual(request: Request, fy: int = 0):
    today = date.today()
    fy = fy or db.current_fy()
    # 発行年月（A）は「2025-04」の形なので、日付まで含めず年月で区切る
    start, end = f"{fy}-04", f"{fy + 1}-03~"
    items = _reports("event_date BETWEEN ? AND ?", (start, end))

    # 発表論文：月ごとの見出し、通し番号 [n]、同じ月の中は日付→講演番号の順
    sections = []
    for label, cats in ANNUAL_SECTIONS:
        chosen = sorted(
            [(r, d) for r, d in items if r["category"] in cats],
            key=lambda x: (x[0]["event_date"], _session_key(x[1].get("session"))),
        )
        months = OrderedDict()
        for i, (r, d) in enumerate(chosen, 1):
            m = int(r["event_date"][5:7])
            months.setdefault(f"{m}月", []).append({
                "n": i, "text": citation.cite(r["category"], d, annual=True), "id": r["id"],
            })
        sections.append({"label": label, "months": months, "count": len(chosen)})

    awards = [
        {"name": d.get("award_name", ""), "recipients": d.get("recipients", ""),
         "title": d.get("award_title", ""), "comment": d.get("award_comment", ""), "date": r["event_date"]}
        for r, d in sorted((x for x in items if x[0]["category"] == "E"), key=lambda x: x[0]["event_date"])
    ]

    # 一年間の軌跡：発表（海外・国内）と、写真を上げた行事を月ごとに並べる
    trajectory = OrderedDict()
    for k in range(12):
        y, m = (fy, 4 + k) if k < 9 else (fy + 1, k - 8)
        trajectory[(y, m)] = OrderedDict()
    for r, d in sorted(items, key=lambda x: x[0]["event_date"]):
        if r["category"] not in ("B", "C", "F"):
            continue  # ジャーナル論文・特許・受賞などは「発表」ではないので軌跡に入れない
        # 国内・海外は提出する人が選んだもの（fields.py の held_in）
        kind = {"海外": "海外発表", "オンライン": "オンライン発表"}.get(d.get("held_in"), "国内発表")
        event = research_data.short_event(d.get("conference") or d.get("event"))
        key = (int(r["event_date"][:4]), int(r["event_date"][5:7]))
        line = trajectory.setdefault(key, OrderedDict()).setdefault((kind, event), [])
        name = _short_name(r["member_name"])
        if name not in line:
            line.append(name)
    # 行事（写真をまとめる単位）は、初日の月に1回だけ出す
    with db.connect() as conn:
        event_rows = conn.execute(
            "SELECT * FROM events WHERE start_date BETWEEN ? AND ? ORDER BY start_date, id",
            (start, end),
        ).fetchall()
    for e in event_rows:
        key = (int(e["start_date"][:4]), int(e["start_date"][5:7]))
        trajectory.setdefault(key, OrderedDict()).setdefault(("行事", e["name"]), None)

    trajectory_lines = []
    for (y, m), entries in trajectory.items():
        lines = []
        for (kind, event), names in entries.items():
            if kind == "行事":
                lines.append(event)
            else:
                lines.append(f"{kind}（{'・'.join(names)}、{event}）")
        trajectory_lines.append({"ym": f"{y}.{m}", "lines": lines})

    # 想い出の写真：NASの今の中身を読む。研究室誌は外に出さないので、HPに載せないものも含めて全部数える（photos.py の先頭）
    photos = []
    for e in event_rows:
        p = event_photos(e)
        photos.append({
            "id": e["id"], "event": e["name"], "place": e["place"],
            "date": e["start_date"] + (f"〜{e['end_date']}" if e["end_date"] and e["end_date"] != e["start_date"] else ""),
            "count": len(p["ok"]) + len(p["ng"]) + len(p["unsorted"]), "folder": p["folder"], "error": p["error"],
        })

    return templates.TemplateResponse(request, "annual.html", {
        "fy": fy, "sections": sections, "awards": awards,
        "trajectory": trajectory_lines, "photos": photos,
        "years": list(range(today.year, 2015, -1)),
    })


# ---------------------------------------------------------------------------
# HP担当向け
# ---------------------------------------------------------------------------

# 英語版HP（archive_en.html）にあるのは、この2つの見出しだけ（研究会・特許は無い）。
# 受賞は英語で書かれたものだけ載っている（日本語の賞は載せていない）。2026-10-25 に archive_en.html で確かめた
HP_SECTIONS_EN = [
    ("list01", "Journal and International Conference", ("A", "B"), "ol"),
    ("list04", "Awards", ("E",), "ul"),
]


def _hp_block(year, texts, list_tag, is_open, en=False):
    """archive.html・archive_en.html の1年分（<details class="year">…</details>）。texts は <li> の中身。"""
    count = f"{len(texts)}" if en else f"{len(texts)} 件"
    lines = [f'\t<details class="year"{" open" if is_open else ""}>',
             f'\t\t<summary><h4>{year}<span class="year_count">{count}</span></h4></summary>',
             f"\t\t<{list_tag}>"]
    lines += [f"\t\t<li>{t}</li>" for t in texts]
    lines += [f"\t\t</{list_tag}>", "\t</details>"]
    return "\n".join(lines)


def _hp_items(items, cats, en):
    """その見出しに載せる業績と <li> の中身。英語版で英語の欄が足りないもの（英語の題目が無い、英語名の無い著者が
    いる）は missing に (報告, data, 足りないもの) で分ける。"""
    shown, missing = [], []
    for r, d in items:
        if r["category"] not in cats:
            continue
        if not en:
            shown.append((r, d, citation.cite_html(r["category"], d)))
            continue
        fallback, no_name = authors.english_line(d) if citation.needs_english(r["category"], d) else ("", [])
        text = citation.cite_en(r["category"], d, fallback)
        if text is None:
            missing.append((r, d, "英語版HP用の「英語の題目」"))
        elif no_name and not (d.get("authors_en") or "").strip():
            missing.append((r, d, f"英語版HP用の「英語の著者名」：{'・'.join(no_name)} の英語名"))
        elif r["category"] != "E" or not citation.is_japanese(text):
            shown.append((r, d, citation.cite_html(r["category"], d, text)))
    return shown, missing


@router.get("/export/html", response_class=HTMLResponse)
def export_html(request: Request, year: int = 0, site: str = "ja"):
    year = year or date.today().year
    en = site == "en"  # 画面の言語（?lang=）とは別。どちらのHPのページ用か
    everything = _reports("1 = 1", ())
    items = [(r, d) for r, d in everything if r["event_date"][:4] == str(year)]
    blocks, missing = [], []
    for list_id, label, cats, tag in (HP_SECTIONS_EN if en else HP_SECTIONS):
        # HPは新しい順。同じ日は講演番号の逆順にしておく（HPの既存の並びに近い）
        shown, lacking = _hp_items(items, cats, en)
        shown.sort(key=lambda x: (x[0]["event_date"], _session_key(x[1].get("session"))), reverse=True)
        missing += lacking
        blocks.append({
            "id": list_id, "label": label, "count": len(shown), "total": len(_hp_items(everything, cats, en)[0]),
            "html": _hp_block(year, [t for _, _, t in shown], tag, is_open=(year == date.today().year), en=en),
            "rows": shown,
        })
    response = templates.TemplateResponse(request, "export_html.html", {
        "year": year, "blocks": blocks, "years": list(range(date.today().year, 2015, -1)),
        "en": en, "missing": missing,
        "category_names": fields.CATEGORY_NAMES,
    })
    response.headers["X-Output-Format-Version"] = HTML_FORMAT_VERSION
    response.headers["X-App-Version"] = version.APP_VERSION
    return response
