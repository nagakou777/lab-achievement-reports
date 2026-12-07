"""メンバー表（/members、ログインなし）。

フォームの氏名・写真のアップロードする人の選択肢になる。人は消さず、所属の変化を記録する。
    members      … 氏名・英語表記・研究分野・配属年度・修了年度など、年度で変わらない記録
    member_terms … 所属の履歴（この日から、この職位・学年・班・在籍状況）。年度の途中の変化も記録できる

    /members?fy=<年度>      … その年度に在籍していた人と、その年度の所属（既定は今の年度）。
                              修了・転出した人は、次の年度からは一覧に出ない（人のページ・業績には残る）
    /members/{番号}/terms   … 所属の変化を記録する（この日から）。間違えた行は取り消せる
    /members/rollover?fy=   … 年度更新：前の年度の在籍者の、新しい年度の所属を一度に記録する

職位・学年・在籍状況・班の選択肢は、管理画面の「プルダウンの一覧」で決める。
変更は管理画面の「変更の記録」に残る（ログインなしで誰でも直せるため）。
在籍中の人を保存すると、研究データのNASのフォルダ（在籍生/<氏名>/）を作る（research_data.py）。
"""
import re
from datetime import date, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from core import db
from core import lab
from rules import names
from features import research_data
from core.web_templates import templates

router = APIRouter()
# 年度で変わらない項目（members テーブル）
COLUMNS = [
    ("name", "氏名"), ("name_en", "英語表記"), ("joined_year", "配属年度"), ("graduation_year", "修了年度"),
    ("research_fields", "研究分野"),
]
# 所属（member_terms）。CSV・画面ではある日の値を出す
TERM_COLUMNS = [("position", "職位・学年"), ("team", "班"), ("status", "在籍状況")]
# 年度更新の案（次の学年・修了・確かめる学年）は、管理画面の「研究室の設定」の職位・学年の決まり（lab.position_rule）
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _back_to_list(msg, anchor="", fy=None):
    """一覧へ戻る。anchor が「#m<番号>」なら、その人の行を目立たせてそこへ移る。"""
    hl = anchor[2:] if anchor.startswith("#m") else ""
    query = "&".join(x for x in [f"fy={fy}" if fy else "", f"hl={hl}" if hl else "", f"msg={quote(msg)}" if msg else ""] if x)
    return RedirectResponse(f"/members{'?' + query if query else ''}{anchor}", status_code=303)


def _edit_back(member_id, msg):
    """直す画面へ戻る（入力の誤り・履歴の取り消しのとき）。"""
    return RedirectResponse(f"/members/{member_id}/edit?msg={quote(msg)}", status_code=303)


def _choices():
    return {"positions": db.choice_values("positions"), "statuses": db.choice_values("member_statuses"),
            "active_status": db.active_status(), "teams": db.choice_values("teams"), "today": date.today().isoformat()}


def term_text(row):
    """所属の1行の表示：「B4・A班」「修了・卒業」。"""
    if row["status"] != db.active_status():
        return row["status"]
    return "・".join(x for x in [row["position"], row["team"]] if x) or row["status"]


def fy_label(rows, fy):
    """その年度の所属の表示：「B4・A班」、途中で変わったら「B4 → M1（10/1から）」。"""
    parts = []
    for i, r in enumerate(rows):
        text = term_text(r)
        if i and r["start_date"] > db.fy_start(fy):
            text += f"（{int(r['start_date'][5:7])}/{int(r['start_date'][8:])}から）"
        parts.append(text)
    return " → ".join(parts)


def _ensure_folder(member_id):
    """今日の時点で在籍中なら、研究データのフォルダを作る（学年が上がったら論文のフォルダも足す）。"""
    m = db.member(member_id)
    if not research_data.root() or not m:
        return ""
    if m["status"] == db.active_status():
        try:
            research_data.ensure_member(m)
            return "（研究データのフォルダも確かめました）"
        except Exception as err:
            print(f"研究データのフォルダを作れません: {err!r}", flush=True)
            return f"。研究データのフォルダを作れませんでした：{err}"
    if m["data_dir"] and research_data.split(m["data_dir"])[1].startswith(research_data.ACTIVE_DIR + "/"):
        return "。研究データのフォルダは、管理画面の「研究データ」で卒業生のフォルダに移してください"
    return ""


def _groups(roster):
    """一覧の区切り：職位・学年ごと（並びは db.member_sort_key のまま）。[(職位・学年, [人])]。"""
    groups = []
    for m in roster:
        if groups and groups[-1][0] == m["position"]:
            groups[-1][1].append(m)
        else:
            groups.append((m["position"], [m]))
    return groups


@router.get("/members/{member_id}/edit", response_class=HTMLResponse)
def member_edit(request: Request, member_id: int):
    """1人を直す画面：所属の変化（履歴つき）と基本情報。"""
    m = db.member(member_id)
    if not m:
        return _back_to_list("この人は見つかりません")
    return templates.TemplateResponse(request, "member_edit.html", {
        "m": m, "terms": {m["id"]: db.terms(m["id"])}, "msg": request.query_params.get("msg", ""), **_choices()})


@router.get("/members", response_class=HTMLResponse)
def members_page(request: Request, fy: int = 0, hl: int = 0):
    current = db.current_fy()
    fy = fy or current
    with db.connect() as conn:
        first = conn.execute("SELECT MIN(start_date) AS d FROM member_terms").fetchone()["d"]
    years = list(range(current, (db.fy_of(first) if first else current) - 1, -1))
    roster = db.members_in_fy(fy)
    labels = {m["id"]: fy_label(db.terms_by_fy(m["id"]).get(fy, []), fy) for m in roster}
    # 今の年度：まだ所属が始まっていない人（4月から来る人を先に入れたとき）と、どの年度にもいない人（所属が未記録）
    upcoming, no_terms = [], []
    if fy == current:
        in_roster = {m["id"] for m in roster}
        for m in db.members():
            rows = db.terms(m["id"])
            if not rows:
                no_terms.append(m)
            elif m["id"] not in in_roster and rows[-1]["start_date"] > date.today().isoformat():
                upcoming.append((m, rows[-1]))
    return templates.TemplateResponse(request, "members.html", {
        "fy": fy, "years": years, "current_fy": current, "roster": roster, "groups": _groups(roster), "labels": labels,
        "upcoming": upcoming, "no_terms": no_terms, "hl": hl,
        "msg": request.query_params.get("msg", ""), **_choices(),
    })


@router.post("/members")
async def members_save(request: Request):
    """年度で変わらない項目を保存する。新しい人のときは、最初の所属も記録する。"""
    form = await request.form()
    member_id = (form.get("id") or "").strip()
    values = {k: (form.get(k) or "").strip() for k, _ in COLUMNS}

    def fail(text):   # 直す画面から来たときは直す画面へ、足すときは一覧へ
        return _edit_back(int(member_id), text) if member_id.isdigit() else _back_to_list(text)
    if not values["name"]:
        return fail("氏名は必須です")
    # 名前の形を整える・確かめる（names.py）。直せる乱れは自動で整え、直せないものはエラーで保存しない。
    # すでにある人の、今回変えていない名前は、前から合わない形でも止めない（点検は管理画面「名前の確認」）
    old = db.member(int(member_id)) if member_id.isdigit() else None
    values["name"], ja_warnings = names.normalize_ja(values["name"])
    values["name_en"], en_errors = names.check_en(values["name_en"])
    if not values["name"]:
        return fail("氏名は必須です")
    if en_errors:
        if not (old and (old["name_en"] or "") == (form.get("name_en") or "").strip()):
            return fail(" ".join(en_errors))
        values["name_en"] = old["name_en"] or ""   # 前から合わない形のまま、変えていないなら、そのまま保存する
    notes = [f"{label}を「{values[k]}」に整えました" for k, label in (("name", "氏名"), ("name_en", "英語表記"))
             if values[k] != (form.get(k) or "").strip()]
    start = (form.get("start_date") or "").strip()
    if not member_id and not DATE.fullmatch(start):
        return _back_to_list("所属が始まる日を選んでください")
    with db.connect() as conn:
        same = conn.execute("SELECT id FROM members WHERE name = ?", (values["name"],)).fetchone()
        if same and str(same["id"]) != member_id:
            return fail("同じ氏名の人がすでにいます")
        if member_id:
            sets = ", ".join(f"{k} = ?" for k, _ in COLUMNS)
            conn.execute(f"UPDATE members SET {sets} WHERE id = ?", (*values.values(), int(member_id)))
            saved_id = int(member_id)
            if old and old["name"] != values["name"]:   # 氏名で結び付けている記録（報告・出張とその履歴）も、新しい氏名にする
                for table in ("reports", "report_revisions", "trips", "trip_revisions"):
                    conn.execute(f"UPDATE {table} SET member_name = ? WHERE member_name = ?", (values["name"], old["name"]))
        else:
            cols = ", ".join(k for k, _ in COLUMNS)
            saved_id = conn.execute(f"INSERT INTO members ({cols}) VALUES ({', '.join('?' * len(COLUMNS))})",
                                    tuple(values.values())).lastrowid
    if not member_id:
        db.add_term(saved_id, start, (form.get("position") or "").strip(), (form.get("team") or "").strip(),
                    db.active_status())
    db.log("メンバー表（ログインなし）", "メンバーを保存" if member_id else "メンバーを追加",
           values["name"] + ("" if member_id else f"（{start}から {form.get('position') or ''}）"))
    extra = "（" + "、".join(notes + ja_warnings) + "）" if notes or ja_warnings else ""
    return _back_to_list(values["name"] + " を保存しました" + extra + _ensure_folder(saved_id), f"#m{saved_id}")


@router.post("/members/{member_id}/terms")
async def term_add(request: Request, member_id: int):
    """所属の変化を記録する（この日から）。"""
    form = await request.form()
    m = db.member(member_id)
    if not m:
        return _back_to_list("この人は見つかりません")
    start = (form.get("start_date") or "").strip()
    status = (form.get("status") or "").strip()
    if not DATE.fullmatch(start):
        return _edit_back(member_id, "変わる日を選んでください")
    if status not in db.choice_values("member_statuses"):
        return _edit_back(member_id, "在籍状況を選んでください")
    position, team = (form.get("position") or "").strip(), (form.get("team") or "").strip()
    db.add_term(member_id, start, position, team, status)
    if status != db.active_status() and not m["graduation_year"]:
        # 研究室を出た日の前の日の年度（4/1から修了なら、前の年度の修了）
        fy = db.fy_of((date.fromisoformat(start) - timedelta(days=1)).isoformat())
        with db.connect() as conn:
            conn.execute("UPDATE members SET graduation_year = ? WHERE id = ?", (f"{fy}年度", member_id))
    text = term_text({"position": position, "team": team, "status": status})
    db.log("メンバー表（ログインなし）", "所属の変化を記録", f"{m['name']}：{start}から {text}")
    return _back_to_list(f"{m['name']}：{start}から「{text}」を記録しました" + _ensure_folder(member_id),
                 f"#m{member_id}", db.fy_of(start))


@router.post("/members/{member_id}/terms/{term_id}/delete")
def term_delete(member_id: int, term_id: int):
    """間違えて記録した所属の行を取り消す（最後の1行は消せない）。"""
    m = db.member(member_id)
    rows = db.terms(member_id) if m else []
    row = next((r for r in rows if r["id"] == term_id), None)
    if not row:
        return _back_to_list("取り消す行が見つかりません")
    if len(rows) == 1:
        return _edit_back(member_id, f"{m['name']} の所属はこの1行だけなので、取り消せません。変わったときは新しく記録してください")
    with db.connect() as conn:
        conn.execute("DELETE FROM member_terms WHERE id = ?", (term_id,))
    db.log("メンバー表（ログインなし）", "所属の記録を取り消し",
           f"{m['name']}：{row['start_date']}から {term_text(row)}")
    return _edit_back(member_id, f"{m['name']}：{row['start_date']}からの「{term_text(row)}」を取り消しました")


# ---------------------------------------------------------------------------
# 年度更新
# ---------------------------------------------------------------------------

def rollover_graduated_status(statuses, active):
    """年度更新で修了・卒業にするときの在籍状況：「研究室の設定」で選んだもの（無ければ一覧の2行目）。"""
    chosen = lab.graduated_status()
    if chosen in statuses:
        return chosen
    return statuses[1] if len(statuses) > 1 else active


def _rollover_rows(fy):
    """前の年度の最後の日に在籍していた人と、新しい年度の所属の案。"""
    start = db.fy_start(fy)
    active = db.active_status()
    statuses = db.choice_values("member_statuses")
    graduated = rollover_graduated_status(statuses, active)
    rows = []
    for m in db.members(active_only=True, day=db.fy_end(fy - 1)):
        recorded = next((r for r in db.terms(m["id"]) if r["start_date"] == start), None)
        position = m["position"] or ""
        rule = lab.position_rule(position)
        rows.append({
            "m": m, "recorded": recorded,
            "position": rule["next"] or position, "team": m["team"] or "",
            "status": graduated if rule["finish"] else active,
            "ask": rule["ask"],
        })
    return rows


@router.get("/members/rollover", response_class=HTMLResponse)
def rollover(request: Request, fy: int = 0):
    fy = fy or (db.current_fy() + (1 if date.today().month in (1, 2, 3) else 0))
    return templates.TemplateResponse(request, "members_rollover.html", {
        "fy": fy, "rows": _rollover_rows(fy), "start": db.fy_start(fy),
        "positions": db.choice_values("positions"), "statuses": db.choice_values("member_statuses"),
        "teams": db.choice_values("teams"), "active_status": db.active_status(),
        "term_text": term_text, "msg": request.query_params.get("msg", ""),
    })


@router.post("/members/rollover")
async def rollover_save(request: Request):
    form = await request.form()
    fy = int(form.get("fy") or 0)
    if not fy:
        return _back_to_list("年度が分かりません")
    if form.get("confirm") != "yes":
        return RedirectResponse(f"/members/rollover?fy={fy}&msg={quote('「内容を確かめました」にチェックを入れてください')}",
                                status_code=303)
    start = db.fy_start(fy)
    statuses = db.choice_values("member_statuses")
    changed, same, notes, leaving = [], 0, [], 0
    for row in _rollover_rows(fy):
        m = row["m"]
        if row["recorded"]:
            continue  # もう記録してある（2回押したときなど）。直すときは人ごとに直す
        key = str(m["id"])
        position = (form.get(f"position_{key}") or "").strip()
        team = (form.get(f"team_{key}") or "").strip()
        status = (form.get(f"status_{key}") or "").strip()
        if status not in statuses:
            continue
        if (position, team, status) == (m["position"] or "", m["team"] or "", m["status"]):
            same += 1  # 変わらない人は記録しない（前の行が続く）
            continue
        db.add_term(m["id"], start, position, team, status)
        if status != db.active_status():
            leaving += 1
            if not m["graduation_year"]:
                with db.connect() as conn:
                    conn.execute("UPDATE members SET graduation_year = ? WHERE id = ?", (f"{fy - 1}年度", m["id"]))
        changed.append(f"{m['name']}（{term_text(m)} → {term_text({'position': position, 'team': team, 'status': status})}）")
        if start <= date.today().isoformat():
            note = _ensure_folder(m["id"])
            if "作れませんでした" in note:
                notes.append(m["name"] + note)
    db.log("メンバー表（ログインなし）", f"{fy}年度の年度更新", "、".join(changed) or "変更なし")
    msg = f"{fy}年度の所属を記録しました：変わった人 {len(changed)}人、変わらない人 {same}人"
    if leaving:
        msg += "。研究室を出る人の研究データのフォルダは、管理画面の「研究データ」で卒業生のフォルダに移してください"
    return _back_to_list(msg + "".join(notes), fy=fy)
