"""researchmap の「CSVによる業績の一括登録」向けに、1人分の業績を書き出す。

    GET /researchmap/{メンバーの番号}.zip[?fy=年度]  … その人が報告者か共著者の業績を、researchmap の種別ごとのCSV（Zip）にする

researchmap は本人ごとのアカウントで取り込む（機関の権限がないとき）ので、**メンバーごと**に出す。
researchmap の項目定義書（researchmap の CSV 項目定義書、2026/3/6 改訂。https://researchmap.jp/outline/files/v2CSV_OA.pdf ）の形：
    1行目＝種別、2行目＝見出し、3行目以降＝データ。UTF-8（BOMなし）。何も無い項目は文字列 null。
    複数入力の項目は [a,b]（項目の中の「,」は \\, ）。改行は \\n。年月は yyyy-mm、年月日は yyyy-mm-dd。

**researchmap の仕様が変わったら、直すのはこのファイルの「列の定義」と「値の対応」だけ**（業績CSV・取り込み・画面は変えない）：
    - 見出しの名前・並びを変えたいとき → PAPERS・PRESENTATIONS・AWARDS・PATENTS の列の一覧
    - 値の対応（種類・言語・発表形式・担当区分など）を変えたいとき → _paper・_presentation・_award・_patent と、PRESENTATION_KIND など
    - 取り込みの動き（類似の業績の扱い、公開の有無）を変えたいとき → ACTION・PUBLIC
業績CSV（research.reports_table。システムの正の形式）とは別物で、取り込みの往復はしない。

対応する種類：A（論文）→ published_papers、B・C・F（発表）→ presentations、E（受賞）→ awards、D（特許）→ industrial_property_rights。
I（学内発表）・G（出張のみ）は researchmap の業績にしない。
"""
import csv
import io
import re
import zipfile
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from rules import authors
from core import db
from features import research

router = APIRouter()

# ---- 取り込みの動き（変えたいときはここ） ----
ACTION = ("insert", "merge", "null")   # アクション名・アクションタイプ・類似業績マージ優先度。merge は、researchmap に類似の業績がすでにあるとその行だけエラーにする（上書きしない）
PUBLIC = "disclosed"                   # 公開の有無。disclosed 公開／closed 非公開／researchers_only 研究者のみ
NULL = "null"

HEAD = ["アクション名", "アクションタイプ", "類似業績マージ優先度", "ID"]
TAIL = ["公開の有無", "主要な業績かどうか"]

# ---- 列の定義（researchmap の項目定義書の並び） ----
PAPERS = ["タイトル(日本語)", "タイトル(英語)", "著者(日本語)", "著者(英語)", "担当区分", "概要(日本語)", "概要(英語)",
          "出版者・発行元(日本語)", "出版者・発行元(英語)", "出版年月", "誌名(日本語)", "誌名(英語)", "巻", "号", "開始ページ", "終了ページ",
          "記述言語", "査読の有無", "招待の有無", "掲載種別", "国際・国内誌", "国際共著", "ISSN", "eISSN",
          "DOI", "DOI ランディング先", "DOI 無償アクセス可否", "DOI 公開開始(予定)日",
          "DOI2", "DOI2 ランディング先", "DOI2 無償アクセス可否", "DOI2 公開開始(予定)日",
          "URL", "URL 無償アクセス可否", "URL 公開開始(予定)日", "URL2", "URL2 無償アクセス可否", "URL2 公開開始(予定)日",
          "関連情報 URL", "関連情報 URL2"]
PRESENTATIONS = ["タイトル(日本語)", "タイトル(英語)", "講演者(日本語)", "講演者(英語)", "会議名(日本語)", "会議名(英語)",
                 "発表年月日", "開催年月日(From)", "開催年月日(To)", "招待の有無", "記述言語", "会議種別",
                 "主催者(日本語)", "主催者(英語)", "開催地(日本語)", "開催地(英語)", "国・地域", "概要(日本語)", "概要(英語)",
                 "国際・国内会議", "国際共著", "URL", "URL2"]
AWARDS = ["賞名(日本語)", "賞名(英語)", "受賞者・グループ(日本語)", "受賞者・グループ(英語)", "タイトル(日本語)", "タイトル(英語)",
          "授与機関(日本語)", "授与機関(英語)", "概要(日本語)", "概要(英語)", "受賞年月", "受賞区分", "受賞国・地域", "URL"]
PATENTS = ["産業財産権の種類", "産業財産権名(日本語)", "産業財産権名(英語)", "発明者/考案者/創作者(日本語)", "発明者/考案者/創作者(英語)",
           "出願番号", "出願日", "出願人(機関)(日本語)", "出願人(機関)(英語)", "公開番号", "公開日", "公表番号", "公表日",
           "特許番号/登録番号", "登録日", "発行日", "権利者(日本語)", "権利者(英語)", "出願国", "取得国",
           "概要(日本語)", "概要(英語)", "URL"]

# ---- 値の対応（変えたいときはここ） ----
PRESENTATION_KIND = {   # B の発表形式（fields.PRESENTATION_TYPES）→ 会議種別
    "口頭（一般）": "oral_presentation", "ポスター": "poster_presentation",
    "口頭（招待）": "invited_oral_presentation", "口頭（基調）": "keynote_oral_presentation"}
FORM_KIND = {           # F の形式 → 会議種別
    "口頭講演": "oral_presentation", "ポスター": "poster_presentation", "デモ展示": "others",
    "招待講演": "invited_oral_presentation", "その他": "others"}
INVITED = {"invited_oral_presentation", "keynote_oral_presentation"}
PATENT_COUNTRY = {"日本": "domestic", "PCT国際出願": "pct"}   # それ以外は foreign


# ---- 部品 ----
def _clean(value):
    return " ".join(str(value).split()) if value not in (None, "") else ""


def _cell(value):
    """1つの値（文字列）。空は null。改行は \\n。"""
    text = "" if value is None else str(value).strip()
    return text.replace("\r\n", "\n").replace("\n", "\\n") if text else NULL


def _list_cell(values):
    """複数入力の項目：[a,b]。項目の中の「,」は \\, にする。空は null。"""
    items = [_clean(v) for v in values if _clean(v)]
    return "[" + ",".join(v.replace(",", "\\,") for v in items) + "]" if items else NULL


def _author_names(d, key):
    """著者・発明者・受賞者の名前（論文での表記）の並び。行がなければ、引用文用の1行を「,」で分ける。"""
    rows = d.get(f"{key}_list")
    if isinstance(rows, list) and rows:
        return [_clean(r.get("name", "")) for r in rows if isinstance(r, dict)]
    return [p.strip().rstrip("*").strip() for p in (d.get(key) or "").split(",") if p.strip()]


def _is_ja(d, key):
    return (d.get(f"{key}_lang") or "ja") == "ja"


def _pair(ja_mode, main, other=""):
    """日本語の欄・英語の欄の値。名前を日本語で書いた業績は、本体が日本語・もう1つの表記（英語）があれば英語の欄へ。
    英語で書いた業績は、本体を英語の欄へ。"""
    return (main, other) if ja_mode else ("", main)


def _lang(ja_mode):
    return "jpn" if ja_mode else "eng"


def _year_month(value):
    m = re.match(r"\d{4}-\d{2}", value or "")
    return m.group(0) if m else ""


def _venue(name, year=""):
    return db.venue_label(name or "", year)


def _pack(columns, values, public):
    """見出しの並びに値を並べた1行（HEAD・TAIL つき）。values にない項目は null。"""
    row = [ACTION[0], ACTION[1], ACTION[2], NULL] + [values.get(c, NULL) for c in columns] + [public, "FALSE"]
    return [_cell(v) if v != NULL else NULL for v in row]


# ---- 種類ごとの対応 ----
def _paper(member, r, d):
    ja = _is_ja(d, "authors")
    title_ja, title_en = _pair(ja, d.get("title", ""), d.get("title_en", ""))
    journal_ja, journal_en = _pair(ja, d.get("journal", ""), d.get("journal_en", ""))
    names = _author_names(d, "authors")
    en_names = [p.strip().rstrip("*").strip() for p in (d.get("authors_en") or "").split(",") if p.strip()]
    ja_names, en_list = _pair(ja, names, en_names)
    rows = d.get("authors_list") or []
    role = []
    if rows and rows[0].get("member") == member["id"]:
        role.append("lead")
    if any(x.get("member") == member["id"] and x.get("corr") for x in rows):
        role.append("corresponding")
    doi = _clean(d.get("doi"))
    return PAPERS, {
        "タイトル(日本語)": _cell(title_ja), "タイトル(英語)": _cell(title_en),
        "著者(日本語)": _list_cell(ja_names) if ja_names else NULL, "著者(英語)": _list_cell(en_list) if en_list else NULL,
        "担当区分": ",".join(role) if role else NULL,
        "出版年月": _cell(_year_month(d.get("published"))),
        "誌名(日本語)": _cell(journal_ja), "誌名(英語)": _cell(journal_en),
        "巻": _cell(d.get("volume")), "号": _cell(d.get("number")),
        "開始ページ": _cell(d.get("page_start")), "終了ページ": _cell(d.get("page_end")),
        "記述言語": _lang(ja), "査読の有無": "TRUE", "掲載種別": "scientific_journal",
        "DOI": _cell(doi),
    }, PUBLIC


def _presentation(member, r, d):
    cat = r["category"]
    ja = _is_ja(d, "authors")
    title_ja, title_en = _pair(ja, d.get("title", ""))
    speakers_ja, speakers_en = _pair(ja, _author_names(d, "authors"))
    year = (r["event_date"] or "")[:4]
    if cat == "F":
        kind = FORM_KIND.get(d.get("form", ""), "others")
        venue = _venue(d.get("event"), year)
    else:
        kind = PRESENTATION_KIND.get(d.get("presentation_type", ""), "oral_presentation") if cat == "B" else "oral_presentation"
        venue = _venue(d.get("conference"), year)
    venue_ja, venue_en = _pair(ja, venue)
    city_ja, city_en = _pair(ja, d.get("city", ""))
    doi = _clean(d.get("doi"))
    return PRESENTATIONS, {
        "タイトル(日本語)": _cell(title_ja), "タイトル(英語)": _cell(title_en),
        "講演者(日本語)": _list_cell(speakers_ja) if speakers_ja else NULL,
        "講演者(英語)": _list_cell(speakers_en) if speakers_en else NULL,
        "会議名(日本語)": _cell(venue_ja), "会議名(英語)": _cell(venue_en),
        "発表年月日": _cell(d.get("presented_on") or r["event_date"]),
        "開催年月日(From)": _cell(d.get("period_start")), "開催年月日(To)": _cell(d.get("period_end")),
        "招待の有無": "TRUE" if kind in INVITED else "FALSE", "記述言語": _lang(ja), "会議種別": kind,
        "開催地(日本語)": _cell(city_ja), "開催地(英語)": _cell(city_en),
        "国・地域": "JPN" if d.get("held_in") == "国内" else NULL,
        "国際・国内会議": {"B": "TRUE", "C": "FALSE"}.get(cat, NULL),
        "URL": f"https://doi.org/{doi}" if doi else NULL,
    }, PUBLIC


def _award(member, r, d):
    ja = _is_ja(d, "recipients")
    name_ja, name_en = _pair(ja, d.get("award_name", ""))
    who_ja, who_en = _pair(ja, _author_names(d, "recipients"))
    title_ja, title_en = _pair(ja, d.get("award_title", ""))
    org_ja, org_en = _pair(ja, d.get("award_org", ""))
    return AWARDS, {
        "賞名(日本語)": _cell(name_ja), "賞名(英語)": _cell(name_en),
        "受賞者・グループ(日本語)": _list_cell(who_ja) if who_ja else NULL, "受賞者・グループ(英語)": _list_cell(who_en) if who_en else NULL,
        "タイトル(日本語)": _cell(title_ja), "タイトル(英語)": _cell(title_en),
        "授与機関(日本語)": _cell(org_ja), "授与機関(英語)": _cell(org_en),
        "受賞年月": _cell(_year_month(d.get("awarded_on"))),
    }, PUBLIC


def _patent(member, r, d):
    ja = _is_ja(d, "inventors")
    name_ja, name_en = _pair(ja, d.get("invention", ""))
    who_ja, who_en = _pair(ja, _author_names(d, "inventors"))
    registered = d.get("status") == "登録済"
    number, day = _clean(d.get("patent_number")), d.get("registered_on")
    values = {
        "産業財産権の種類": "patent_right",
        "産業財産権名(日本語)": _cell(name_ja), "産業財産権名(英語)": _cell(name_en),
        "発明者/考案者/創作者(日本語)": _list_cell(who_ja) if who_ja else NULL,
        "発明者/考案者/創作者(英語)": _list_cell(who_en) if who_en else NULL,
        "出願国": PATENT_COUNTRY.get(d.get("region", ""), "foreign"),
        "URL": _cell(d.get("patent_link")),
    }
    if registered:
        values.update({"特許番号/登録番号": _cell(number), "登録日": _cell(day)})
    else:
        values.update({"出願番号": _cell(number), "公開日": _cell(day)})
    return PATENTS, values, PUBLIC if registered else "closed"   # 出願中は、公開してよいかを本人が決めるまで非公開にする


# 業績の種類 → (researchmap の種別, 取り出す関数)
KINDS = {"A": ("published_papers", _paper), "B": ("presentations", _presentation), "C": ("presentations", _presentation),
         "F": ("presentations", _presentation), "E": ("awards", _award), "D": ("industrial_property_rights", _patent)}
FILE_NAMES = {"published_papers": "論文", "presentations": "講演・口頭発表等", "awards": "受賞", "industrial_property_rights": "産業財産権"}
COLUMNS = {"published_papers": PAPERS, "presentations": PRESENTATIONS, "awards": AWARDS, "industrial_property_rights": PATENTS}


def collect(member, fy=None):
    """その人が報告者か共著者の業績（researchmap に出す種類だけ）を、種別ごとの行にして返す。{種別: [行]}"""
    found = {kind: [] for kind in COLUMNS}
    for r, d in research.load_reports():
        if r["category"] not in KINDS or (fy is not None and research.fiscal_year(r["event_date"]) != fy):
            continue
        if not research.role_of(member, r, d):
            continue
        kind, build = KINDS[r["category"]]
        columns, values, public = build(member, r, d)
        found[kind].append((r["event_date"], _pack(columns, values, public)))
    return {k: [row for _, row in sorted(v, key=lambda x: x[0] or "", reverse=True)] for k, v in found.items()}


def csv_bytes(kind, rows):
    """1行目＝種別、2行目＝見出し、3行目以降＝データ。UTF-8（BOMなし。BOMがあると1行目の種別を読めない）。"""
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([kind])
    writer.writerow(HEAD + COLUMNS[kind] + TAIL)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def _readme(member, found, scope, now):
    lines = [
        f"{member['name']} の業績（researchmap の「CSVによる一括登録」用）", f"書き出した日時：{now}　範囲：{scope}", "",
        "■ 使い方（researchmap のあなたのアカウントで）",
        "1. researchmap にログインし、メニューの「インポート」（CSV・JSONの取り込み）を開く。",
        "2. 取り込むCSVを選び、まず「整合性チェック」を押す（エラーの行と理由が出る）。",
        "3. 問題がなければ取り込む。種別ごとにファイルが分かれているので、1ファイルずつ取り込む。",
        "※ 画面の名前は researchmap の更新で変わることがあります。", "",
        "■ 中身",
    ]
    for kind, rows in found.items():
        lines.append(f"・{FILE_NAMES[kind]}.csv（{kind}）：{len(rows)}件")
    lines += [
        "", "■ 気をつけること",
        "・類似の業績が researchmap にすでにあると、その行はエラーになります（上書きしません）。エラーの行は取り込まず、researchmap の画面で直してください。",
        "・出願中の特許は「非公開」で出しています。公開してよいときは researchmap の画面で公開に変えてください。そのほかは「公開」で出しています。",
        "・著者・講演者は、論文での表記（日本語の業績は日本語、英語の業績は英語）です。日本語の論文の英語の著者名は、「英語の著者名」の欄にあるときだけ入ります。",
        "・担当区分（論文）：著者の1人目が本人なら「筆頭著者」、著者の行で「責任著者」に印が付いていれば「責任著者」。",
        "・発表の種類は、国際会議の「発表形式」（口頭・ポスター・招待・基調）から決めています。学会・研究会は口頭発表（一般）、その他の発表は「形式」から決めています。",
        "・査読の有無は、論文（査読有）だけ「あり」。ISSN・国際共著・要旨などは出していません（researchmap で足してください）。",
        "・学内発表・出張のみの記録は出しません。",
        "・項目の定義：researchmap.V2 CSV 項目定義書（https://researchmap.jp/outline/files/v2CSV_OA.pdf）。",
    ]
    return "\n".join(lines) + "\n"


def build_zip(member, fy=None):
    """（Zipのバイト列, ファイル名）。件数が0の種別はファイルを作らない。"""
    now = datetime.now().replace(microsecond=0)
    found = collect(member, fy)
    scope = f"{fy}年度" if fy else "全期間"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", "﻿" + _readme(member, found, scope, now.isoformat(sep=" ")).replace("\n", "\r\n"))
        for kind, rows in found.items():
            if rows:
                z.writestr(f"{FILE_NAMES[kind]}.csv", csv_bytes(kind, rows))
    who = re.sub(r"[^A-Za-z0-9-]+", "", (member["name_en"] or "").replace(" ", "-")) or f"member{member['id']}"
    return buf.getvalue(), f"researchmap_{who}_{now.strftime('%Y%m%d-%H%M')}.zip"


@router.get("/researchmap/{member_id}.zip")
def researchmap_zip(member_id: int, fy: int = 0):
    member = db.member(member_id)
    if not member:
        raise HTTPException(404, "メンバーが見つかりません。")
    content, filename = build_zip(member, fy or None)
    db.log("ログインなし", "researchmap向けCSVを書き出し", f"{member['name']}（{fy or '全期間'}）")
    return Response(content, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{filename}"'})
