"""入力内容の矛盾のチェック（必須の確認は reports.py、著者などの欄は authors.py）。

ここでは「どう考えてもおかしい」ものだけをエラーにして、提出させない。
エラーの文は、どの欄をどう直せばよいかが分かるように書く。
"""
import hashlib
import re
from datetime import date, timedelta

from rules import authors
from core import db
from rules import fields
from core.i18n import msg, label_en, option_en, category_en

LABELS = {f["key"]: f["label"] for cat in fields.FIELDS.values() for f in cat}
LABELS.update({f["key"]: f["label"] for f in fields.TRIP_FIELDS + fields.TRIP_ONLY_FIELDS})

# 出張がこの日数以上なら警告する
LONG_TRIP_DAYS = 10

# これより前・後の日付は打ち間違いとみなす
OLDEST_YEAR = 2000
FUTURE_YEARS = 2


def _date(value):
    """'2026-10-12' か '2026-10'（年月）を date にする。読めなければ None。"""
    if not value:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}", value):
            return date(int(value[:4]), int(value[5:7]), 1)
        return date.fromisoformat(value)
    except ValueError:
        return None


# 一覧（プルダウン）の名前に入っている書き換え用の印。[西暦] は fill_year で埋める。
PLACEHOLDER = re.compile(r"\[[^\]]+\]")
NAME_KEYS = ("journal", "conference", "event")


def choice_for(value, options):
    """保存した名前（年を埋めたもの）が、一覧のどの名前から作られたか。修正の画面で一覧の名前を選んだ状態にする。
    書き換える所が [西暦] だけの名前に限る（[回数] などは人が書いたものなので、「一覧にない」の欄に出す）。
    例：'2025年電子情報通信学会ソサイエティ大会' → '[西暦]年電子情報通信学会ソサイエティ大会'"""
    if not value or value in options:
        return value if value in (options or []) else ""
    for o in options or []:
        if PLACEHOLDER.sub("", o.replace("[西暦]", "")) != o.replace("[西暦]", ""):
            continue  # [西暦] 以外の書き換える所がある
        if "[西暦]" in o:
            pattern = re.escape(o).replace(re.escape("[西暦]"), r"\d{4}")
            if re.fullmatch(pattern, value):
                return o
    return ""


def fill_year(data):
    """「[西暦]」を、会期の初日（なければ発表日）の年で埋める。年が分からなければそのまま（check で差し戻す）。"""
    day = data.get("period_start") or data.get("presented_on") or ""
    if not re.match(r"\d{4}-", day):
        return
    year = int(day[:4])
    fiscal = db.fy_of(day)  # 「[西暦]年度」は4月始まりの年度で埋める（1〜3月なら前の年）
    for key in NAME_KEYS:
        if data.get(key):
            data[key] = data[key].replace("[西暦]年度", f"{fiscal}年度").replace("[西暦]", str(year))


def trip_end_limit(last_day):
    """帰着日に入れられる最後の日：会期の最終日（会期が無ければ発表日）の TRIP_END_AFTER_DAYS 日後。基準の日が無ければ None。
    画面側は report.js が同じ日数（form の data-trip-end-after）で選べる範囲を付ける。"""
    return last_day + timedelta(days=fields.TRIP_END_AFTER_DAYS) if last_day else None


def report_errors(category, data, went_on_trip, today=None):
    """data は業績の値。出張した（went_on_trip）なら、出張の値（出張先・日程…）も合わせた dict を渡す。
    発表の無い出張は category="" で、出張の値だけを渡す。"""
    today = today or date.today()
    errors = []
    # 同じ key でも種類によって設問文が違う（event は F では「会議・イベント名」、I では「発表の場」）
    labels = {**LABELS, **{f["key"]: f["label"] for f in fields.all_fields(category)}}
    d = {k: _date(v) for k, v in data.items() if _is_date_field(k)}

    # 一覧の名前の「[回数]」「[都市名]」などが書き換えられずに残っていないか
    for key in NAME_KEYS:
        left = PLACEHOLDER.findall(data.get(key) or "")
        if left:
            label = labels.get(key, key)
            errors.append(msg(f"「{label}」の {'、'.join(left)} を実際の値に書き換えてください"
                              f"（例：第[回数]回 → 第2回）。いまの値：{data[key]}",
                              f"Replace {', '.join(left)} in “{label_en(label)}” with the actual value"
                              f" (e.g. 第[回数]回 → 第2回). Current value: {data[key]}"))

    # 日付として読めるか、ありえない年でないか
    for key, value in data.items():
        if key in LABELS and isinstance(value, str) and value and _is_date_field(key):
            parsed = _date(value)
            if not parsed:
                errors.append(msg(f"「{LABELS[key]}」が日付として読めません（{value}）。",
                                  f"“{label_en(LABELS[key])}” is not a valid date ({value})."))
            elif parsed.year < OLDEST_YEAR or parsed.year > today.year + FUTURE_YEARS:
                errors.append(msg(f"「{LABELS[key]}」の年（{parsed.year}年）を確かめてください。",
                                  f"Check the year in “{label_en(LABELS[key])}” ({parsed.year})."))

    # 会期：初日 ≦ 最終日、発表日は会期の中
    ps, pe, pr = d.get("period_start"), d.get("period_end"), d.get("presented_on")
    if ps and pe and ps > pe:
        errors.append(msg(f"会期の初日（{ps}）が最終日（{pe}）より後になっています。",
                          f"The conference start date ({ps}) is after the end date ({pe})."))
    elif ps and pe and pr and not (ps <= pr <= pe):
        errors.append(msg(f"発表日（{pr}）が会期（{ps}〜{pe}）の中に入っていません。",
                          f"The presentation date ({pr}) is not within the conference ({ps} to {pe})."))

    # 出張：出発日 ≦ 帰着日 ≦ 会期の最終日の数日後、発表日・会期と重なる
    shows_trip = bool(went_on_trip)
    ts, te = d.get("trip_start"), d.get("trip_end")
    if shows_trip and ts and te:
        if ts > te:
            errors.append(msg(f"出張の出発日（{ts}）が帰着日（{te}）より後になっています。",
                              f"The departure date ({ts}) is after the return date ({te})."))
        else:
            limit = trip_end_limit(pe or pr)
            if limit and te > limit:
                errors.append(msg(f"帰着日（{te}）が、会期の最終日（{pe or pr}）から{fields.TRIP_END_AFTER_DAYS}日より後になっています。",
                                  f"The return date ({te}) is more than {fields.TRIP_END_AFTER_DAYS} days after the conference end ({pe or pr})."))
            if pr and not (ts <= pr <= te):
                errors.append(msg(f"発表日（{pr}）が出張の期間（{ts}〜{te}）の中に入っていません。",
                                  f"The presentation date ({pr}) is not within the trip ({ts} to {te})."))
            elif ps and pe and (te < ps or ts > pe):
                errors.append(msg(f"出張の期間（{ts}〜{te}）が会期（{ps}〜{pe}）と1日も重なっていません。",
                                  f"The trip ({ts} to {te}) does not overlap the conference ({ps} to {pe}) at all."))

    # ページ：数字なら 開始 ≦ 終了、終了だけはだめ
    p1, p2 = (data.get("page_start") or "").strip(), (data.get("page_end") or "").strip()
    if p2 and not p1:
        errors.append(msg("終了ページだけが書かれています。開始ページも書いてください。",
                          "Only the last page is filled in. Also enter the first page."))
    if p1.isdigit() and p2.isdigit() and int(p1) > int(p2):
        errors.append(msg(f"開始ページ（{p1}）が終了ページ（{p2}）より大きくなっています。",
                          f"The first page ({p1}) is larger than the last page ({p2})."))

    # DOI：10.xxxx/… か https://doi.org/10.xxxx/…
    doi = (data.get("doi") or "").strip()
    if doi and not re.fullmatch(r"(https?://(dx\.)?doi\.org/)?10\.\d{4,9}/\S+", doi):
        errors.append(msg(f"DOI の形が違います（{doi}）。「10.1109/…」の形か、https://doi.org/10.… のリンクで書いてください。",
                          f"The DOI format is wrong ({doi}). Write it as “10.1109/…” or as a https://doi.org/10.… link."))

    # リンクの欄は http(s) で始まる
    for key, value in data.items():
        if (key.endswith("_link") or key == "data_folder") and value and not re.match(r"https?://", value.strip()):
            label = LABELS.get(key[:-5], LABELS.get(key, key))
            errors.append(msg(f"「{label}」のリンクは http:// か https:// で始まるURLにしてください。",
                              f"The link in “{label_en(label)}” must be a URL starting with http:// or https://."))

    return errors


def _is_date_field(key):
    return any(f["key"] == key and f["type"] in ("date", "month")
               for f in fields.TRIP_FIELDS + fields.TRIP_ONLY_FIELDS + [f for cat in fields.FIELDS.values() for f in cat])


def _normalize_title(title):
    return re.sub(r"\s+", "", (title or "")).lower()


def report_warnings(category, data, went_on_trip, report_id=None, member_name=""):
    """警告（確かめれば出せるもの）。"""
    result = []

    title = data.get(fields.TITLE_KEY.get(category, ""), "")
    if _normalize_title(title):
        with db.connect() as conn:
            # 同じ人・種類・日付・題目（CSV取り込みで「重複」にするのと同じ判定。db.find_same_report）は、ほぼ二重登録
            same = db.find_same_report(conn, member_name, category, data.get(fields.DATE_KEY.get(category, ""), ""),
                                       title, report_id) if member_name else None
            rows = conn.execute(
                "SELECT id, member_name, category, event_date, title FROM reports WHERE deleted_at IS NULL"
            ).fetchall()
        if same:
            result.append(msg(
                f"あなたの同じ業績（種類・日付・題目が同じ）がすでに登録されています（/reports/{same['id']}）。"
                "二重登録になるので、直すならその画面の「直す」を使ってください。別の業績なら、そのまま出してかまいません。",
                f"You have already registered the same achievement (same type, date and title) (/reports/{same['id']})."
                " Submitting it again would register it twice; to change it, use “Edit” on its page."
                " If it is a different achievement, you may submit it as is."))
        for r in rows:
            if same and r["id"] == same["id"]:
                continue
            # 受賞（E）の題目は、受賞した論文・発表と同じになるのが普通なので、受賞どうし・業績どうしだけ比べる
            if (r["category"] == "E") != (category == "E"):
                continue
            if r["id"] != report_id and _normalize_title(r["title"]) == _normalize_title(title):
                result.append(msg(
                    f"同じ題目の報告がすでにあります（{r['member_name']}、{fields.CATEGORY_NAMES.get(r['category'], r['category'])}、"
                    f"{r['event_date']}）。二重に出していないか確かめてください。別の発表なら、そのまま出してかまいません。",
                    f"A report with the same title already exists ({r['member_name']}, {category_en(r['category'])}, {r['event_date']})."
                    " Check that you are not submitting it twice. If it is a different presentation, you may submit it as is."))

    # 他所属の書き忘れ（その他の人・修了した人の所属が空欄）
    for f in fields.FIELDS.get(category, []):
        if f["type"] == "authors":
            result += authors.row_warnings(data.get(f"{f['key']}_list", []), f["label"], f.get("affil"))

    # 開催地（国内・海外）は人が選ぶ。開催都市の書き方と合わなさそうなら確かめてもらう
    held_in, city = data.get("held_in"), data.get("city") or ""
    looks = _looks_overseas(city)
    if held_in in ("国内", "海外") and looks is not None and (held_in == "海外") != looks:
        result.append(msg(f"開催地に「{held_in}」を選びましたが、開催都市が「{city}」です。どちらかが違っていないか確かめてください"
                          "（国際会議でも日本で開かれたら国内です）。",
                          f"You chose “{option_en(held_in)}” as the region, but the city is “{city}”. Check that neither is wrong"
                          " (an international conference held in Japan is domestic)."))

    shows_trip = bool(went_on_trip)
    if shows_trip and held_in == "オンライン":
        result.append(msg("開催地が「オンライン」ですが、出張したことになっています。どちらかが違っていないか確かめてください。",
                          "The region is “Online”, but a trip is recorded. Check that neither is wrong."))
    ts, te = _date(data.get("trip_start", "")), _date(data.get("trip_end", ""))
    if shows_trip and ts and te and (te - ts).days + 1 >= LONG_TRIP_DAYS:
        result.append(msg(f"出張が{(te - ts).days + 1}日間になっています（{ts}〜{te}）。日付の打ち間違いがないか確かめてください。",
                          f"The trip is {(te - ts).days + 1} days long ({ts} to {te}). Check the dates for typos."))
    return result


def _looks_overseas(city):
    """開催都市の書き方から海外らしいか（警告だけに使う。決めるのは提出する人）。
    日本語の都市（札幌市など）や「…, Japan」なら False、英語の都市なら True、空なら None。"""
    city = (city or "").strip()
    if not city:
        return None
    if re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", city) or re.search(r"\bjapan\b", city, re.I):
        return False
    return True


def warnings_key(items):
    """警告の中身から作る印。中身が変わったら、確かめ直してもらうために使う。"""
    return hashlib.sha256("\n".join(items).encode("utf-8")).hexdigest()[:16]
