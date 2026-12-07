"""メンバーの名前の形を整える・確かめる。

名前は、日本語の氏名（members.name。報告・出張の member_name に同じ文字で入るので、直すと結び付きが切れる＝members.save が一緒に直す）と、
英語の表記（members.name_en。「Taro Tanaka」。「／」「/」で複数書けて、1つ目がファイル名の 名前-苗字・英語の引用文の著者名になる）。

方針：直せるものは保存時に自動で整える（前後の空白・全角空白・連続空白・見えない文字、英語は全角英字→半角）、
直せないもの（英語の表記に英字・空白以外が入る、名と姓が分かれていない 等）はエラーにして保存しない。
英語の名前の「1つ目の名と姓」の取り出しは primary_words の1か所（ファイル名の照合・例・ウィザード・英語の引用文が使う）。
ルールを変えたいときは check_en。既存の人で、今のルールに合わない名前は problems で見つける（管理画面「名前の確認」）。
"""
import re
import unicodedata

_INVISIBLE = re.compile("[​‌‍⁠﻿]")
_WORD = re.compile(r"[A-Za-z]+")


def clean_spaces(text):
    """前後の空白を取り、全角空白・タブ・改行・連続する空白を半角空白1つにし、見えない文字（ゼロ幅など）を消す。"""
    return re.sub(r"\s+", " ", _INVISIBLE.sub("", text or "")).strip()


def normalize_ja(text):
    """日本語の氏名：空白だけ整える（NFKC はかけない。「﨑」「髙」などの字を別の字にしないため）。(整えた値, 警告の一覧)。"""
    value = clean_spaces(text)
    warnings = []
    if value and " " not in value and re.search(r"[぀-ヿ一-鿿]", value):
        warnings.append("姓と名の間に空白がありません（「田中 太郎」のように、姓と名を空白で分けると、ほかの画面と並びがそろいます）。")
    return value, warnings


def check_en(text):
    """英語の表記：(整えた値, エラーの一覧)。空は許す（英語の表記が無い人もいる）。
    整える：全角英字→半角（NFKC）、空白をそろえる、複数の表記は「 / 」でつなぐ。エラー：英字・空白以外、名と姓が分かれていない。"""
    value = clean_spaces(unicodedata.normalize("NFKC", text or ""))
    if not value:
        return "", []
    variants = [clean_spaces(v) for v in re.split(r"\s*[/／]\s*", value) if clean_spaces(v)]
    errors = []
    for v in variants:
        bad = sorted({c for c in v if not (c == " " or "A" <= c <= "Z" or "a" <= c <= "z")})
        if bad:
            errors.append(f"英語の表記「{v}」に使えない文字があります（{'・'.join(bad)}）。英字と空白だけにしてください"
                          "（ファイル名の 名前-苗字 になるため、ハイフン・ピリオド・アクセント記号も使えません）。")
        elif len(v.split(" ")) < 2:
            errors.append(f"英語の表記「{v}」は、名と姓を空白で分けて書いてください（例：Taro Tanaka）。")
    return " / ".join(variants), errors


def primary_words(name_en):
    """英語の表記の1つ目の、英字の語の並び（["Taro", "Tanaka"]）。名・姓は先頭と末尾。表記が無い・読めないときは []。"""
    first = re.split(r"[/／]", unicodedata.normalize("NFKC", name_en or ""))[0]
    return _WORD.findall(first)


def primary_name(name_en):
    """英語の引用文などに使う、1つ目の表記そのまま（空白だけ整える。ハイフン等は残す）。無ければ ""。"""
    return clean_spaces(re.split(r"[/／]", unicodedata.normalize("NFKC", name_en or ""))[0])


def problems(member):
    """今のルールに合わない名前の一覧（既存のメンバーの点検用）。[文]。直すところが無ければ []。"""
    out = []
    name = member["name"] or ""
    value, warnings = normalize_ja(name)
    if value != name:
        out.append(f"氏名に、直せる空白の乱れがあります（前後・全角・連続の空白）。「{value}」に整えられます。")
    out += warnings
    en = member["name_en"] or ""
    if en:
        value, errors = check_en(en)
        if errors:
            out += errors
        elif value != en:
            out.append(f"英語の表記に、直せる乱れがあります（空白・全角英字・「／」）。「{value}」に整えられます。")
    return out
