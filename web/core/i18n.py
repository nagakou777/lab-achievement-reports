"""画面固定文言の翻訳基盤。入力値・DB値は翻訳しない（題目・氏名・学会名などはそのまま出す）。

    画面の決まった文言（見出し・ボタン・説明）… lang/ja.py と lang/en.py に同じキーで書き、テンプレートで tr("キー", request)
    設問の名前・説明・選択肢の英語 … lang/fields_en.py（日本語は fields.py の定義）
    エラー・警告・知らせの文（コードの中で作る文）… その場で msg("日本語", "English") と書き、画面では loc(文, request)
英語にする画面・日本語のままの画面の分け方は dev/tests/test_i18n.py の EN_SCREENS・JA_ONLY_SCREENS。
"""

import lang.en
import lang.fields_en
import lang.ja

from core import lab

# 文言は lang/ja.py・lang/en.py。{lab_name}・{home} は、出すときに研究室の設定（DB。lab.py）で埋める
TEXT = {"ja": lang.ja.TEXT, "en": lang.en.TEXT}
_FILL = {"ja": lab.fill, "en": lab.fill_en}



class Msg(str):
    """日本語と英語を持つ文（エラー・警告・知らせ）。文字列としては日本語なので、今までどおり比べたり記録したりできる。
    + でつないでも英語を保つ。f文字列に埋め込むと英語は消えるので、埋め込むときは en_of() で英語の側を作る。"""

    def __new__(cls, ja, en=None):
        obj = super().__new__(cls, ja)
        obj.en = str(ja) if en is None else str(en)
        return obj

    def __add__(self, other):
        return Msg(str(self) + str(other), self.en + en_of(other))

    def __radd__(self, other):
        return Msg(str(other) + str(self), en_of(other) + self.en)


def msg(ja, en):
    """エラー・警告・知らせの文を、日本語と英語で作る（訳は文のすぐ隣に書く。キーで引くと直し忘れやすいため）。"""
    return Msg(ja, en)


def en_of(text):
    """文の英語の側。Msg でない文字列（入力値や、訳していない文）はそのまま。"""
    return text.en if isinstance(text, Msg) else str(text)


def from_error(err):
    """例外の文を Msg にする（msg で作って投げた例外なら英語も持つ。ほかの例外は日本語の側だけ）。"""
    first = err.args[0] if err.args else ""
    return first if isinstance(first, Msg) else Msg(str(err))


def loc(text, request):
    """画面に出す1つの文を、画面の言語で。テンプレートでは {{ loc(e, request) }}。"""
    return en_of(text) if language(request) == "en" else str(text)


def loc_all(texts, request):
    """文の一覧を、画面の言語で（JSONで返すときなど）。"""
    return [loc(t, request) for t in texts]


def language(request):
    """画面の言語："?lang=en" か、覚えた cookie。分からなければ日本語（request の無い呼び出し・試験の偽物も）。"""
    requested = getattr(request, "query_params", {}).get("lang")
    if requested in TEXT:
        return requested
    remembered = getattr(request, "cookies", {}).get("lang")
    return remembered if remembered in TEXT else "ja"


def tr(key, request, **values):
    lang_now = language(request)
    value = _FILL[lang_now](TEXT[lang_now].get(key, TEXT["ja"].get(key, key)))
    return value.format(**values) if values else value


FIELD_TEXT = lang.fields_en.FIELD_TEXT


LABEL_SUFFIX = {"（リンク）": " (link)", "（区分Aの語）": " (category A word)"}   # 修正の履歴で、設問の名前の後に付ける語


def label_en(label):
    """設問の名前の英語（エラー文・修正の履歴に出すとき）。表に無ければそのまま。"""
    for ja, en in LABEL_SUFFIX.items():
        if label.endswith(ja):
            return label_en(label[: -len(ja)]) + en
    return FIELD_TEXT.get(label, label)


def label_text(label, request):
    """設問の名前（文字列）を画面の言語で（修正の履歴など、設問の定義を持たないところ）。"""
    return label_en(label) if language(request) == "en" else label


def field_label(field, request):
    if language(request) == "en":
        return FIELD_TEXT.get(field.get("label"), field.get("label", ""))
    return field.get("label", "")


HELP_TEXT = lang.fields_en.HELP_TEXT


def field_help(field, request):
    if language(request) != "en":
        return lab.fill(field.get("help", ""))
    return lab.fill_en(HELP_TEXT.get(field.get("help"), field.get("help", "")))


def field_detail(field, request):
    """設問の説明のページ（/readme/fields）だけに出す詳しい説明。英語の画面では出さない（未訳）。"""
    return "" if language(request) == "en" else lab.fill(field.get("detail", ""))


OPTION_TEXT = lang.fields_en.OPTION_TEXT


def option_en(option):
    """決まった選択肢（国内・海外など）の英語。"""
    return OPTION_TEXT.get(option, option)


def field_option(option, request):
    return option_en(option) if language(request) == "en" else option


def category_en(code):
    """業績の種類の名前の英語（fields.CATEGORY_NAMES_EN）。"""
    from rules import fields
    return fields.CATEGORY_NAMES_EN.get(code, fields.CATEGORY_NAMES.get(code, code))


def category_name(code, request):
    """業績の種類の名前（画面の言語で）。"""
    from rules import fields
    return category_en(code) if language(request) == "en" else fields.CATEGORY_NAMES.get(code, code)


def category_short(code, request):
    """種類のバッジの短い名前（画面の言語で）。"""
    from rules import fields
    table = fields.CATEGORY_SHORT_EN if language(request) == "en" else fields.CATEGORY_SHORT
    return table.get(code, code)

