"""フォームの設問の定義。

設問を足す・直すときは、このファイルだけを書き換えればよい（画面もDBへの保存も、ここを見て動く）。
回答は reports テーブルの data 列に、{設問のkey: 値} の形（JSON）でそのまま保存される。
出張（TRIP_FIELDS・TRIP_ONLY_FIELDS）は業績とは別の trips テーブルの data 列に入り、業績は trip_id でつながる（trips.py）。

設問1つは次の形の dict:
    key       … 保存するときの名前（英数字）。一度運用を始めたら変えない
    label     … 画面に出す設問文
    type      … text / textarea / date / month / select / radio / file / authors
                authors は「1行に1人」の欄（著者・発明者・受賞者）。メンバー表から選ぶか「その他」。
                affil=True なら行ごとに所属も書き、印（*、**）と所属の注記は自動で作る（authors.py）
                file は「リンクを貼る欄」と「NASに保存するアップロード欄」の両方を出す
    required  … 必須なら True
    help      … 設問の下に出す説明（任意）
    choices   … type が select のとき、管理画面で編集できる一覧の名前（CHOICE_LISTS のキー）
    options   … type が radio のとき、選択肢のリスト
    other     … select で「一覧にない場合」の自由記述欄も出すなら True
"""
import re

from core import lab
from rules import filename_rule


# 業績の種類。セクション0で選ぶと、その種類の設問だけが出る。
CATEGORIES = [
    ("A", "ジャーナル論文（査読有）"),
    ("B", "国際会議発表（査読有）"),
    ("C", "学会・研究会発表（査読無）"),  # 国内・海外は「開催地」で選ぶ（REGION_HELP）
    ("D", "特許"),
    ("E", "受賞"),
    ("F", "その他（講演・ポスター発表など）"),
    # G（出張のみ）は 2026-10-26 に外した。発表の無い出張は、出張の画面（/trips/new）から出す（TRIP_ONLY_FIELDS）
    ("I", "学内発表（ゼミ・中間発表など。研究室誌・HPには載せない）"),
]
CATEGORY_NAMES = dict(CATEGORIES)
# 画面のバッジに出す短い名前（全角4字まで。画面のルール docs/開発と試験.md の4.）。長い説明は CATEGORIES の名前（title 属性・注釈）
CATEGORY_SHORT = {"A": "論文", "B": "国際", "C": "学会", "D": "特許", "E": "受賞", "F": "その他", "G": "出張のみ", "I": "学内"}
# 英語の画面の名前（上の2つと同じ並び。種類を足すときは英語も足す。dev/tests/test_i18n.py が抜けを確かめる）
CATEGORY_NAMES_EN = {"A": "Journal paper (peer-reviewed)", "B": "International conference (peer-reviewed)",
                     "C": "Domestic conference or workshop (not peer-reviewed)", "D": "Patent", "E": "Award",
                     "F": "Other (talks, posters, etc.)", "I": "Internal talk (lab seminar, etc.; not in the lab newsletter or website)"}
CATEGORY_SHORT_EN = {"A": "Paper", "B": "Intl", "C": "Conf", "D": "Patent", "E": "Award", "F": "Other", "G": "Trip only", "I": "Internal"}

# 発表を伴い、「この発表で出張しましたか？」を聞く種類
TRIP_ASKED = {"B", "C", "F"}

# 年度・年で並べるときに使う日付の設問（種類ごと）
DATE_KEY = {
    "A": "published",
    "B": "presented_on",
    "C": "presented_on",
    "D": "registered_on",
    "E": "awarded_on",
    "F": "presented_on",
    "I": "presented_on",
}

# 一覧の題目として表示する設問（種類ごと）
TITLE_KEY = {
    "A": "title", "B": "title", "C": "title", "D": "invention",
    "E": "award_title", "F": "title", "I": "title",
}

# 管理画面で編集できるプルダウンの一覧。
# member_statuses は1行目を「在籍中」として扱う（フォームの氏名の選択肢に出る人）。
CHOICE_LISTS = {   # 一覧の名前 → (管理画面での名前, 初期値)。初期値は研究室ごとに違うので lab.json の choice_lists
    name: (label, list(lab.CHOICE_LISTS.get(name, [])))
    for name, label in [
        ("positions", "メンバー表：職位・学年"),
        ("member_statuses", "メンバー表：在籍状況（1行目＝在籍中）"),
        ("teams", "メンバー表：班（進捗報告会の班。この順で進捗資料の「班ごと」に並ぶ）"),
        ("journals", "雑誌名一覧"),
        ("intl_conferences", "国際会議名一覧"),
        ("affiliations", "共著者の所属の候補"),   # 共著者の所属の書き方をそろえる（フォームの所属の欄で候補に出る。過去に書かれた所属も出る）
        ("domestic_conferences", "学会・研究会一覧"),
    ]
}

# ファイル名規則の「区分A」に書く語（学会・研究会・論文誌）。
# 語は、管理画面（/admin/choices）の「学会・研究会一覧」「国際会議名一覧」「雑誌名一覧」の各行の列に持たせる（DBの choices.code）。
# 画面で学会を足したら、その行に区分Aの語を書く（語が空の行の学会は、Zipの取り込みで取り込めない）。
# 同じ語を複数の行で使ってよい（年違い・別の書き方の名前を同じ学会として扱う）。
CHOICE_CODES = {   # 区分Aの語の列を持つ一覧 → 一覧の分類（ファイル名規則のPDFの2枚目の分類。会議か論文誌かも決まる）
    "domestic_conferences": ("国内", "conf"),
    "intl_conferences": ("国際", "conf"),
    "journals": ("論文誌", "journal"),
}
# 初期値の語（一覧の名前 → 語。lab.json の category_a_words）。ここは初期値だけで、あとは管理画面の列が正
DEFAULT_CODES = dict(lab.CATEGORY_A_WORDS)
# 業績に保存する「どの学会・雑誌か」の結び付け：一覧から選んだ行の区分Aの語を、業績の data に <欄>_code として持つ。
# 会議名・雑誌名の文字は、回・開催地などの細部を人が書き換えてよい（文字は表示用）。Zipの取り込みなどは、文字でなくこの語で探す。
CODE_KEYS = {"A": "journal", "B": "conference", "C": "conference"}   # 業績の種類 → 結び付ける欄（F の「会議・イベント名」は自由記述で、結び付けない）
NO_CODE = "-"   # 管理者・CSV取り込みで「一覧にない会議（結び付けない）」と決めた印（まだ決めていない空とは区別する）


def code_key(category):
    """この種類の業績で、区分Aの語を持つ設問の名前（<欄>_code）。持たない種類は ""。"""
    key = CODE_KEYS.get(category)
    return f"{key}_code" if key else ""


# 区分Bの語・卒論修論の語・研究室内の発表の語と紛れるので、区分Aの語にしない語（語の正は filename_rule の1か所）
RESERVED_CODES = (*filename_rule.CATEGORY_B, *(k.lower() for k in filename_rule.THESIS), filename_rule.LAB.lower())


def check_code(code):
    """区分Aの語の形の検査。問題があれば理由（日本語）、よければ ""。空の語は許す（その学会はZipで取り込めないだけ）。"""
    if not code:
        return ""
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", code):
        return "区分Aの語は、小文字の半角英数字と - だけで書きます（先頭・末尾・続けての - は不可）。"
    if re.fullmatch(r"\d{3}", code):
        return "3桁の数字だけの語は、進捗資料の番号と紛れるので使えません。"
    if code in RESERVED_CODES:
        return f"「{code}」は区分B・卒論修論の語と紛れるので使えません。"
    return ""


# 国内か海外か・出張の用件は、提出する人が選ぶ（会議名や都市から推測しない）。
# 研究室誌の「一年間の軌跡」（海外発表／国内発表）、出張報告の一覧・PDF、集計に使う。
REGIONS = ["国内", "海外", "オンライン"]
# 設問の説明は2段：help はフォームに出す短い一言（毎回迷うことだけ）、detail は設問の説明（/readme/fields）に
# だけ出す詳しい説明。迷ったら説明のページを見てもらう
REGION_HELP = "開かれた場所で選ぶ（日本で開かれた国際会議は国内）。"
REGION_DETAIL = "国際会議でも日本で開かれたら国内、査読無の発表でも海外で開かれたら海外。オンラインだけの開催はオンライン。"
# I（学内発表）の「発表の場」の選択肢。ファイル名の LabSeminar と BThesis 等の発表資料に対応する（zip_attach.find_talks）
TALK_EVENTS = ["研究室の発表", "卒論・修論・博論の発表"]


# 国際会議（B）の発表形式。researchmap の講演種別：口頭発表（一般）・ポスター発表・口頭発表（招待・特別）・口頭発表（基調）
PRESENTATION_TYPES = ["口頭（一般）", "ポスター", "口頭（招待）", "口頭（基調）"]

TRIP_KINDS = ["学会・研究会の聴講", "打合せ・共同研究", "見学・調査", "展示会", "その他"]

AUTHORS_HELP = ("投稿した順に1行1人。メンバー表にいない人は「その他」。所属は{home}以外の人だけ書く。")
AUTHORS_DETAIL = ("研究室の人はメンバー表から選ぶ（修了した人も選べる）。他大学・企業など、メンバー表にいない人は"
                  "「その他」を選んで名前を書く。{home}以外の所属の人は所属を書く（印 *、** と所属の注記は自動で付く）。"
                  "「論文の名前の表記」は、論文に載っている名前が日本語か英語か。研究室の人を選ぶと、その言語の名前が入る"
                  "（手で直せる）。引用文の名前の区切り（「,」や「and」）も、これに合わせる。")
AUTHORS_DETAIL_PAPER = AUTHORS_DETAIL + ("責任著者（Corresponding author）の人の行にチェックを入れる（複数人でもよい）。"
                                         "筆頭著者は、1人目の人として扱う（researchmap に出すときに使う）。")
DOI_DETAIL = "あれば、フォームのいちばん上の「DOIから入れる」で、題目・誌名・巻号・ページ・著者を論文の書誌から入れられる（空の欄にだけ入る。所属は自分で確かめる）。"
# 説明（help・detail）を書かなくてよい設問の名前。名前と選択肢だけで分かるもの（2026-12-05）。
# 設問を足したら、help か detail を書く。書かないなら、ここに名前を足す（dev/tests/test_fields_docs.py が見つける）。
SELF_EXPLANATORY = {
    "title", "invention", "award_title", "award_org", "award_comment", "awarded_on", "published", "city", "held_in", "event", "form",
    "period_start", "period_end", "presented_on", "data_folder", "region", "status", "patent_number", "patent_link", "registered_on",
    "purpose", "trip_kind", "trip_start", "trip_end", "note",
}
PEOPLE_HELP = "1行に1人。メンバー表にいない人は「その他」。"
# 題目などの1行の欄：入力欄は1行で、貼り付けた改行は保存するとき空白にする（one_line。PDFから貼ると改行が入るため）
def one_line(text):
    return re.sub(r"\s*[\r\n]+\s*", " ", text or "").strip()


# 出張の帰着日は、会期の最終日（会期の無い発表は発表日）の何日後まで選べるか。画面 report.js とサーバー validate.py で同じ値を使う。
# 出発日の側には上限・下限を付けていない（発表日と会期に重なること、帰着日以前であることだけ。validate.py）ので、前泊は自由に選べる。
# 発表の無い出張（G）は基準になる日が無いので、帰着日が出発日以降で、今日より先なら「本文は帰ってから書く」を要る（今まで通り）。
TRIP_END_AFTER_DAYS = 3
# 日本語で書いた論文誌の論文（A で題目に日本語が入っているとき）だけに出す、英語版HP（archive_en.html）用の欄。
# 英語版HPは、日本語の論文を英語の題目・誌名にして「[in Japanese]」を付けて載せている。
# ja_paper=True の欄は、題目に日本語が無ければフォームに出さず、保存もしない（reports.py の _drop_ja_paper_fields）。
# フォームでは、雑誌名のすぐ下に「英語版HP用」の箱にまとめて出す
JA_PAPER_AUTHORS_HELP = "空なら、研究室の人はメンバー表の英語名で作る。その他の人がいれば、全員を英語で書く。"
# 巻・号・ページは、採録・発表の前には決まっていないことが多い。空で出して、決まったら直す（2026-10-30）
PAGES_LATER_HELP = "決まっていなければ空欄（決まったら「直す」で足す）。"
# 書いていなければ「ページ未記入」の印を出す欄（pages_missing）
PAGES_LATER_KEYS = {"A": ("volume", "number", "page_start"), "B": ("page_start",)}
# 受賞を登録できる、元になる報告の種類（報告の画面の「この発表の受賞を登録」）
AWARD_SOURCES = {"A", "B", "C", "F"}
# 引用文を出す種類（研究室誌・HPに載る種類）。この種類だけ「引用文を手で直す」を出す
CITED = {"A", "B", "C", "D", "E", "F"}


def _f(key, label, type="text", required=False, help="", detail="", **extra):
    return dict(key=key, label=label, type=type, required=required, help=help, detail=detail, **extra)


FIELDS = {
    "A": [
        _f("authors", "著者（Author）", "authors", True, AUTHORS_HELP, AUTHORS_DETAIL_PAPER, affil=True, lang="en", corr=True),
        _f("title", "題目（Title）", "text", True),
        _f("journal", "雑誌名", "select", True, "なければ「一覧にない」を選んで下に書く。", choices="journals", other=True),
        # 上の3つ（著者・題目・雑誌名）と同じ順に、すぐ下にまとめて出す（report_form.html の「英語版HP用」の箱）
        _f("authors_en", "英語の著者名", help=JA_PAPER_AUTHORS_HELP, ja_paper=True),
        _f("title_en", "英語の題目", "text", help="論文に載っている英語の題目。後から「直す」で足してもよい。", ja_paper=True),
        _f("journal_en", "英語の誌名", help="例: IEICE Transactions on Communications", ja_paper=True),
        _f("volume", "巻（Vol.）", help=PAGES_LATER_HELP),
        _f("number", "号（No.）", help=PAGES_LATER_HELP),
        _f("page_start", "開始ページ", help=PAGES_LATER_HELP),
        _f("page_end", "終了ページ", help="1ページだけの場合は空欄。"),
        _f("published", "発行年月", "month", True),
        _f("doi", "DOI（あれば）", detail=DOI_DETAIL),
        _f("file_review", "論文ファイル（査読用）", "file"),
        _f("file_review_comment", "査読コメントファイル", "file"),
        _f("file_final", "論文ファイル（最終稿）", "file"),
    ],
    "B": [
        _f("authors", "著者（Author）", "authors", True, AUTHORS_HELP, AUTHORS_DETAIL_PAPER, affil=True, lang="en", corr=True),
        _f("title", "題目（Title）", "text", True),
        _f("conference", "講演会名（Conference）", "select", True, "[西暦] は会期の年で自動で埋まる。", choices="intl_conferences", other=True),
        _f("held_in", "開催地", "radio", True, REGION_HELP, REGION_DETAIL, options=REGIONS),
        _f("city", "開催都市名", required=True, help="例: Raleigh, North Carolina／Paris, France"),
        _f("period_start", "会期（初日）", "date", True),
        _f("period_end", "会期（最終日）", "date", True),
        _f("presented_on", "発表日", "date", True),
        _f("session", "講演番号（セッション名・論文番号）", help="例: session TH-B1"),
        # researchmap の講演種別に合わせた4つ。値が無い（前に登録した業績・列の無いCSV）は「口頭（一般）」とみなす。
        # 必須にしない（CSV取り込みで、この列の無い行を要確認にしないため）。フォームでは最初から「口頭（一般）」を選んでおく
        _f("presentation_type", "発表形式", "radio", help="迷ったら口頭（一般）。",
           detail="researchmap の講演の種類（口頭発表（一般）・ポスター発表・口頭発表（招待・特別）・口頭発表（基調））に対応する。選ばなければ口頭（一般）として扱う。",
           options=PRESENTATION_TYPES, default=PRESENTATION_TYPES[0]),
        _f("page_start", "開始ページ", help=PAGES_LATER_HELP),
        _f("page_end", "終了ページ", help="1ページだけの場合は空欄。"),
        _f("doi", "DOI（あれば）", detail=DOI_DETAIL),
        _f("file_review", "論文ファイル（査読用）", "file"),
        _f("file_review_comment", "査読コメントファイル", "file"),
        _f("file_final", "論文ファイル（最終稿）", "file"),
        _f("file_slides", "発表PPTファイル", "file"),
        _f("data_folder", "データフォルダ（リンク）"),
    ],
    "C": [
        _f("authors", "著者（Author）", "authors", True, AUTHORS_HELP, AUTHORS_DETAIL, affil=True, lang="ja"),
        _f("title", "題目（Title）", "text", True),
        _f("conference", "講演会名（Conference）", "select", True, choices="domestic_conferences", other=True),
        _f("held_in", "開催地", "radio", True, REGION_HELP, REGION_DETAIL, options=REGIONS),
        _f("session", "講演番号", required=True, help="例: B-4-29、1A-03（予稿集・プログラムの番号）"),
        _f("pages", "ページ（分かる範囲で）", help="信学技報の Vol./No./pp. など"),
        _f("city", "開催都市名", required=True),
        _f("period_start", "会期（初日）", "date", True),
        _f("period_end", "会期（最終日）", "date", True),
        _f("presented_on", "発表日", "date", True),
        _f("file_final", "論文ファイル（最終稿）", "file"),
        _f("file_slides", "発表PPTファイル", "file"),
        _f("data_folder", "データフォルダ（リンク）"),
    ],
    "D": [
        _f("inventors", "発明者（連名の順）", "authors", True, PEOPLE_HELP, lang="ja"),
        _f("invention", "発明の名称", "text", True),
        _f("region", "出願区分", "radio", True, options=["日本", "PCT国際出願", "中国（ZL）", "韓国（KR）", "米国", "その他"]),
        _f("status", "状態", "radio", True, options=["出願中", "登録済"]),
        _f("patent_number", "特許番号（登録済み）／出願番号（出願中）", required=True),
        _f("registered_on", "登録日／公開日", "date", True),
        _f("patent_link", "公開・登録情報のリンク（あれば）"),
    ],
    "E": [
        _f("recipients", "受賞者（連名なら全員）", "authors", True, PEOPLE_HELP, lang="ja"),
        _f("award_title", "対象となる研究・発表のタイトル", "text", True),
        _f("award_name", "賞の正式名称", required=True, help="例: ○○学会 若手研究者奨励賞（賞状に書かれた名前）"),
        _f("award_org", "主催団体・対象のイベント（あれば）"),
        _f("awarded_on", "授与日", "date", True),
        _f("award_comment", "受賞コメント（研究室誌に載せる）", "textarea"),
        _f("award_for", "受賞の対象の報告", "hidden"),
    ],
    "F": [
        _f("form", "発表形式", "radio", True, options=["口頭講演", "ポスター", "デモ展示", "招待講演", "その他"]),
        _f("authors", "著者", "authors", True, AUTHORS_HELP, AUTHORS_DETAIL, affil=True, lang="ja"),
        _f("title", "題目", "text", True),
        _f("event", "会議・イベント名", required=True),
        _f("held_in", "開催地", "radio", True, REGION_HELP, REGION_DETAIL, options=REGIONS),
        _f("session", "講演番号（あれば）", help="例: No. 4"),
        _f("city", "開催都市名", required=True),
        _f("presented_on", "発表日", "date", True),
        _f("file_slides", "関連ファイル（ポスター・PPTなど）", "file"),
    ],
    "I": [
        _f("title", "題目", "text", True),
        _f("event", "発表の場", "radio", True, "卒論・修論・博論の中間・最終発表は下、ゼミなどの研究室内の発表は上。", options=TALK_EVENTS),
        _f("event_memo", "発表の場のメモ（任意）", help="例: 後期ゼミ、中間発表。ファイル名の区分Cと同じく、自由に書いてよい。"),
        _f("presented_on", "発表日", "date", True),
        _f("file_slides", "発表PPTファイル", "file"),
    ],
}

# 出張報告（B・C・Fで「出張した」を選んで新しい出張にしたとき、または発表の無い出張）。保存先は trips の data 列
# 要約・質疑応答は「発表した場合だけ必須」（発表の無い出張では任意）
TRIP_FIELDS = [
    _f("trip_place", "出張先（会場・機関名）", required=True, help="例: 北海道大学。住所は書かない。"),
    _f("trip_start", "出発日", "date", True),
    _f("trip_end", "帰着日", "date", True),
]
# 出張報告の本文（要約・質疑応答・感想）は、システムの欄ではなく Word などのファイルで出す。
# ファイルは各人のフォルダの 出張\<出発日>_<出張先>\ に置く（research_data.trip_subdir）。
# 発表の無い出張（聴講・打合せなど）だけに聞く欄。発表のある出張では、業績の会議名・開催地を使う
TRIP_ONLY_FIELDS = [
    _f("trip_kind", "用件の種類", "radio", True, options=TRIP_KINDS),
    _f("purpose", "用件（学会名・打合せ先など）", required=True),
    _f("held_in", "国内・海外", "radio", True, options=["国内", "海外"]),
]
TRIP_NOTE_FIELD = _f("note", "その他の備考", "textarea")
# 業績フォームの種類に並べる「出張のみ」の入口。
# 選ぶと、業績ではなく出張（発表の無い出張）として保存する（reports.py の report_submit → trips._save_trip）
TRIP_ONLY_CODE = "G"
# 画面の名前は i18n の trip_only_name（日本語・英語）
# 出張の data 列に入るキー（業績の data には入れない）
TRIP_KEYS = {f["key"] for f in TRIP_FIELDS}

# 全員共通・末尾
COMMON_END_FIELDS = [
    _f("hp_note", "ホームページ・研究室誌への掲載についての特記事項", "textarea", help="共著者の所属表記、リンクの可否など。"),
    # 自動で作る引用文が論文の載り方と合わないとき（著者の表記が違うなど）だけ書く。研究室誌・HPにはこの文が出る。
    # フォームでは、ここ（最後）ではなく、種類ごとの欄のいちばん上の「引用文」の箱の中に出す（report_form.html）
    _f("citation_override", "引用文を手で直す", "textarea", help="自動の引用文が論文と合わないときだけ書く。空なら自動。", cited=True),
    _f("note", "その他の備考", "textarea"),
]


def all_fields(category):
    """その種類の業績で表示・保存の対象になる設問のリスト（出張の欄は含まない。trip_fields を見る）。"""
    fields = list(FIELDS.get(category, []))
    return fields + [f for f in COMMON_END_FIELDS if not f.get("cited") or category in CITED]


def trip_fields(presented):
    """出張の設問。presented=False（発表の無い出張）なら、用件の欄と備考を足す。"""
    return TRIP_FIELDS if presented else TRIP_ONLY_FIELDS + TRIP_FIELDS + [TRIP_NOTE_FIELD]


def is_required(field, presented=True):
    return field["required"]


# 論文・発表のフォームの中で入れる受賞（出張と同じ形）。
# 保存すると、受賞（E）の記録を作り（直し）、元の報告につなぐ（reports.py の _save_inline_award）。
# 受賞者は「著者全員」か「報告者だけ」から作る。それ以外の人（指導教員だけ など）は、受賞の画面で直す
AWARD_WHO = ["著者全員", "報告者だけ"]
AWARD_INLINE_FIELDS = [
    _f("award_name", "賞の正式名称", required=True, help="例: ○○学会 若手研究者奨励賞（賞状に書かれた名前）"),
    _f("awarded_on", "授与日", "date", True),
    _f("award_who", "受賞者", "radio", True, help="ほかの人の組み合わせは、保存した後に受賞の画面で直す。", options=AWARD_WHO),
    _f("award_comment", "受賞コメント（研究室誌に載せる）", "textarea"),
]
AWARD_INLINE_KEYS = {f["key"] for f in AWARD_INLINE_FIELDS}


def pages_missing(category, data):
    """巻・号・ページのうち、まだ書いていない欄の名前（論文誌・国際会議だけ）。空なら書き終わっている。"""
    keys = PAGES_LATER_KEYS.get(category, ())
    labels = {f["key"]: f["label"] for f in FIELDS.get(category, [])}
    return [labels[k] for k in keys if not (data.get(k) or "").strip(" -－–ー")]
