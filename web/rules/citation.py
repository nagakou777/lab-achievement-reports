"""業績1件を、決まった書式の1行（引用文）にする。

書式の元:
    Notion「発表論文記載ルール」（研究室誌の書式）と、ホームページ archive.html の実際の書き方。
    ページ範囲・会期はENダッシュ（–）でつなぐ（発表論文記載ルール）。

日付の書き方は、題目が日本語か英語かで変える:
    日本語 … 2025.9.8–12 ／ 2025.4.25
    英語   … Aug. 18–22, 2025 ／ Sep. 8, 2025 ／ Aug. 30–Sep. 2, 2025
"""
import html
import re

MONTHS_EN = ["Jan.", "Feb.", "Mar.", "Apr.", "May", "Jun.", "Jul.", "Aug.", "Sep.", "Oct.", "Nov.", "Dec."]
_JA = re.compile(r"[぀-ヿ一-鿿]")


def is_japanese(text):
    return bool(_JA.search(text or ""))


def _ymd(day):
    try:
        return int(day[:4]), int(day[5:7]), int(day[8:10])
    except (TypeError, ValueError):
        return None


def date_range(start, end="", japanese=True):
    """会期・日付の表記。end が空か start と同じなら1日だけ。"""
    s, e = _ymd(start), _ymd(end) if end and end != start else None
    if not s:
        return start or ""
    if japanese:
        text = f"{s[0]}.{s[1]}.{s[2]}"
        if e:
            if e[0] != s[0]:
                text += f"–{e[0]}.{e[1]}.{e[2]}"
            elif e[1] != s[1]:
                text += f"–{e[1]}.{e[2]}"
            else:
                text += f"–{e[2]}"
        return text
    text = f"{MONTHS_EN[s[1] - 1]} {s[2]}"
    if e:
        text += f"–{e[2]}" if e[1] == s[1] and e[0] == s[0] else f"–{MONTHS_EN[e[1] - 1]} {e[2]}"
    return f"{text}, {(e or s)[0]}"


def month_year(month, japanese=True):
    """'2025-09' → 'Sep. 2025' ／ '2025.9'。"""
    try:
        y, m = int(month[:4]), int(month[5:7])
    except (TypeError, ValueError):
        return month or ""
    return f"{y}.{m}" if japanese else f"{MONTHS_EN[m - 1]} {y}"


def _value(text):
    """「-」だけの欄は空とみなす（取り込んだデータで、無いことを「-」と書いたもの）。"""
    text = " ".join((text or "").split())
    return "" if text.strip("-－–ー ") == "" else text


def _numbered(prefix, text):
    """「vol. 12」のように前に付ける。数字の無い書き方（Early Access Article、3 pages）はそのまま出す。"""
    text = _value(text)
    if not text:
        return ""
    return f"{prefix} {text}" if re.search(r"\d", text) and not re.search(r"[A-Za-z]{3,}", text) else text


def pages(start, end):
    start, end = _value(start), _value(end)
    if not start:
        return ""
    if re.search(r"[A-Za-z]{3,}", start):  # 「3 pages」など
        return start
    if end and end != start:
        return f"pp. {start}–{end}"
    return f"p. {start}"


def _join_parts(*parts):
    return ", ".join(p for p in parts if p)


def affiliation_note(value):
    """所属の注記（authors.build_line が作る）を「*アイシン, **石川高専」の形にする。
    所属が2つ以上ある例は研究室誌の2025年度版・HPにまだ無いので、区切りは「, 」に仮決めした（変えるならここ）。"""
    return ", ".join(f"{row['mark']}{row['aff']}" for row in (value or []) if row.get("mark") and row.get("aff"))


def _sentence(authors, title, rest, quotes=("“", "”")):
    """「著者, “題目,” 残り.」の形の1文。空の部分は、前後の「,」「“ ”」ごと飛ばす（全部空なら ""）。
    残りが無ければ題目の後は「.」（“題目.”）。フォームで書きかけのときに「, “,” .」と出ていた。"""
    if not (authors or title or rest):
        return ""
    if not title:
        return _join_parts(authors, rest) + "."
    quoted = f"{quotes[0]}{title}{',' if rest else '.'}{quotes[1]}"
    text = f"{authors}, {quoted}" if authors else quoted
    return f"{text} {rest}." if rest else text


def _authors_with_note(d, annual):
    """所属の注記を、研究室誌は「著者（*石川高専）」、HPは「著者 (*石川高専)」の形で付ける（それぞれ今の書き方に合わせた）。"""
    authors = " ".join((d.get("authors") or "").replace("＊", "*").split())
    note = affiliation_note(d.get("authors_note"))
    if note:
        authors += f"（{note}）" if annual else f" ({note})"
    return authors


def _override(d, annual):
    """手で直した引用文（citation_override）。引用符だけ、研究室誌は曲がった引用符、HPは直線の引用符にそろえる。"""
    text = " ".join((d.get("citation_override") or "").split())
    if not text:
        return ""
    if annual:
        return re.sub(r'"([^"]*)"', "“\\1”", text)
    return text.replace("“", '"').replace("”", '"')


def cite(category, d, annual=False):
    """引用文（プレーンテキスト）。annual=True は研究室誌用、False はHP用。手で直した引用文があればそれを使う。"""
    overridden = _override(d, annual)
    if overridden:
        return overridden
    return auto_cite(category, d, annual)


def auto_cite(category, d, annual=False):
    """自動で作る引用文（手で直した引用文を使わない）。"""
    title = " ".join((d.get("title") or "").split())
    ja = is_japanese(title) or is_japanese(d.get("authors", ""))
    quotes = ("“", "”") if annual else ('"', '"')  # 研究室誌は曲がった引用符、HPは今のHPどおり直線の引用符
    s = lambda rest, authors=None, title_=title: _sentence(
        _authors_with_note(d, annual) if authors is None else authors, title_, rest, quotes)

    if category == "A":
        vol_no = _join_parts(_numbered("vol.", d.get("volume")), _numbered("no.", d.get("number")))
        return s(_join_parts(d.get("journal"), vol_no, pages(d.get("page_start"), d.get("page_end")),
                       month_year(d.get("published", ""), japanese=False)))
    if category == "B":
        return s(_join_parts(d.get("conference"), pages(d.get("page_start"), d.get("page_end")), d.get("city"),
                       date_range(d.get("period_start"), d.get("period_end"), japanese=False)))
    if category == "C":
        return s(_join_parts(d.get("conference"), d.get("session"), d.get("pages"), d.get("city"),
                       date_range(d.get("period_start"), d.get("period_end"), ja)))
    if category == "F":
        return s(_join_parts(d.get("event"), d.get("session"), d.get("city"), date_range(d.get("presented_on"), "", ja)))
    if category == "D":
        text = _join_parts(" ".join((d.get("inventors") or "").split()), d.get("invention"), d.get("patent_number"),
                     date_range(d.get("registered_on"), "", True))
        return text + "." if text else ""
    if category == "E":
        return s(_join_parts(d.get("award_name"), date_range(d.get("awarded_on"), "", True)),
                 authors=" ".join((d.get("recipients") or "").split()),
                 title_=" ".join((d.get("award_title") or "").split()))
    return title


def needs_english(category, d):
    """英語版HPに載せるのに、英語の欄が要る業績か（日本語で書いた論文誌の論文）。"""
    return category == "A" and is_japanese(d.get("title"))


def cite_en(category, d, fallback_authors=""):
    """英語版HP（archive_en.html）用の引用文。
    日本語の論文誌の論文は、英語の欄（title_en・journal_en・authors_en）から作り「[in Japanese]」を付ける
    （今の英語版HPの書き方）。英語の題目がまだ無ければ None。それ以外は日本語版HPと同じ文。
    authors_en が空なら fallback_authors（メンバー表の英語名で作ったもの。outputs.py）を使う。"""
    if not needs_english(category, d):
        return cite(category, d, annual=False)
    title = " ".join((d.get("title_en") or "").split())
    if not title:
        return None
    authors = " ".join((d.get("authors_en") or fallback_authors).split())
    vol_no = _join_parts(_numbered("vol.", d.get("volume")), _numbered("no.", d.get("number")))
    return _sentence(authors, title, _join_parts(
        " ".join((d.get("journal_en") or d.get("journal") or "").split()), vol_no,
        pages(d.get("page_start"), d.get("page_end")), month_year(d.get("published", ""), japanese=False)),
        ('"', '"')) + " [in Japanese]"


def cite_html(category, d, text=None):
    """HP（archive.html・archive_en.html）の <li> の中身。DOI・特許の公開情報はリンクにする。
    text を渡せばその文を使う（英語版）。渡さなければ日本語版HPの引用文。"""
    text = html.escape(cite(category, d, annual=False) if text is None else text, quote=False)
    if category == "D" and d.get("patent_link") and d.get("patent_number"):
        number = html.escape(d["patent_number"], quote=False)
        link = f'<a href="{html.escape(d["patent_link"])}">{number}</a>'
        text = text.replace(number, link, 1)
    doi = (d.get("doi") or "").strip()
    if doi:
        url = doi if doi.startswith("http") else f"https://doi.org/{doi}"
        text += f'<a href="{html.escape(url)}">DOI</a>'
    return text
