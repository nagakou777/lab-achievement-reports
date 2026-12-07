"""登録した学会・雑誌の名前が正しいか（誤字・書き方の違いがないか）を、OpenAlex（学術情報の無料API）で確かめる。

    管理画面「プルダウンの一覧」の学会・雑誌の一覧にある「名前を確かめる」→ /admin/choices/check?list=<一覧>

- 送るのは学会・雑誌の**名前だけ**（[西暦]・[回数]・[都市名] の印は外す）。人の名前・業績の中身は送らない。
- 一覧を自動で直さない。結果を見て、管理者が一覧を直す。
- 結果：一致（名前が同じ）／近い名前あり（誤字・書き方の違いかも。候補を出す）／見つからない（国内の研究会・ワークショップなどは載っていないことが多い。誤りとは限らない）／確認できず（つながらない）。
一致とみなす近さを変えたいときは CLOSE、聞き方・候補の数は search、名前の整え方は clean。
"""
import difflib
import json
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.openalex.org/sources"
TIMEOUT = 8
CLOSE = 0.80      # この近さ以上なら「近い名前あり」
MAX_NAMES = 80    # 1回に確かめる名前の数（時間がかかりすぎないように）
TYPES = {"journals": {"journal"}, "intl_conferences": {"conference", "journal"}, "domestic_conferences": {"conference", "journal"}}


def clean(name):
    """名前の [西暦] などの印と、その前後の言葉（第[回数]回 など）の飾りを外して、検索に使う形にする。"""
    text = re.sub(r"第?\[[^\]]+\]回?|\[[^\]]+\]年度?", " ", name)
    text = re.sub(r"[\[\]]", " ", text)
    return re.sub(r"\s+", " ", text).strip(" ,/・")


def norm(text):
    """比べるための形：全角半角・大文字小文字・記号と空白を無視する。"""
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\W_]+", "", text)


def search(query):
    """OpenAlex の候補 [{display_name, type, ...}]。つながらないときは OSError。"""
    url = API + "?" + urllib.parse.urlencode({"search": query, "per-page": 8,
                                              "select": "display_name,abbreviated_title,type,issn_l,works_count"})
    req = urllib.request.Request(url, headers={"User-Agent": "gyoseki-report/1.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
        return json.load(response).get("results", [])


def judge(name, candidates, kinds):
    """(状態, 候補の名前)。状態：match／close／none。"""
    target = norm(clean(name))
    best, best_ratio = "", 0.0
    for c in candidates:
        if c.get("type") not in kinds:
            continue
        for label in (c.get("display_name") or "", c.get("abbreviated_title") or ""):
            if not label:
                continue
            other = norm(label)
            if other == target:
                return "match", label
            ratio = difflib.SequenceMatcher(None, target, other).ratio()
            if ratio > best_ratio:
                best, best_ratio = label, ratio
    return ("close", best) if best_ratio >= CLOSE else ("none", "")


def check_venues(list_name, names, fetch=None):
    """[(名前, 状態, 候補)]。状態：match／close／none／error。fetch は試験で差し替える。
    既定値に search を直接書かない（定義した時点の search に固定され、試験で venue_check.search を差し替えても効かず、本物に問い合わせてしまう）。"""
    fetch = fetch or search
    kinds = TYPES.get(list_name, {"journal", "conference"})
    out = []
    for name in names[:MAX_NAMES]:
        query = clean(name)
        if not query:
            out.append((name, "none", ""))
            continue
        try:
            state, label = judge(name, fetch(query), kinds)
        except (OSError, ValueError):
            state, label = "error", ""
        out.append((name, state, label))
    return out
