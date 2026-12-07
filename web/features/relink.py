"""フォルダの場所の付け直し（ログインなし）。人がNASでフォルダを移したり名前を変えたりした後に使う。

    /members/{番号}/relink    … 人の研究データのフォルダ（中の進捗資料・業績・添付ファイルの記録もまとめて書き換える）
    /progress/{番号}/relink   … 進捗資料のフォルダ
    /reports/{番号}/relink    … 業績のフォルダ（添付ファイルの記録も書き換える）
    /trips/{番号}/relink      … 出張のフォルダ

NASには何もしない（DBの記録だけを書き換える）。付け直す先は、今NASにあるフォルダだけ選べる。
"""
import json
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from core import db
from core import nas
from features import research_data
from core.web_templates import templates

router = APIRouter()


def _target(kind, item_id):
    """(DBの行, 今のパス, 戻り先URL, 見出し, ほかの記録が使っているパス)。"""
    with db.connect() as conn:
        if kind == "members":
            row = conn.execute("SELECT * FROM members WHERE id = ?", (item_id,)).fetchone()
            if row:
                used = {r["data_dir"] for r in conn.execute("SELECT data_dir FROM members WHERE id != ?", (item_id,))}
                return row, row["data_dir"], f"/members/{item_id}", f"{row['name']} の研究データのフォルダ", used
        elif kind == "trips":
            row = conn.execute("SELECT * FROM trips WHERE id = ?", (item_id,)).fetchone()
            if row:
                used = {r["data_dir"] for r in conn.execute("SELECT data_dir FROM trips WHERE id != ?", (item_id,))}
                place = json.loads(row["data"] or "{}").get("trip_place", "")
                return row, row["data_dir"], f"/trips/{item_id}", f"出張「{place}」のフォルダ", used
        elif kind == "progress":
            row = conn.execute("SELECT * FROM progress WHERE id = ?", (item_id,)).fetchone()
            if row:
                used = {r["folder"] for r in conn.execute("SELECT folder FROM progress WHERE id != ?", (item_id,))}
                return row, row["folder"], f"/progress/{item_id}", f"進捗資料「{row['title']}」のフォルダ", used
        else:
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (item_id,)).fetchone()
            if row:
                used = {r["data_dir"] for r in conn.execute("SELECT data_dir FROM reports WHERE id != ?", (item_id,))}
                return row, row["data_dir"], f"/reports/{item_id}", f"業績「{row['title']}」のフォルダ", used
    return None, "", "/", "", set()


def _member_candidates(member, used):
    """人のフォルダの候補：研究データのフォルダの直下のフォルダ（在籍生・○年度卒業生など）の中で、同じ名前のもの。"""
    folder = research_data.root()
    name = research_data.dir_name(member)
    found = []
    _, tops = nas.list_files(folder, "")
    for top in tops:
        _, dirs = nas.list_files(folder, top)
        found += [f"{top}/{d}" for d in dirs if name in d and f"{folder}|{top}/{d}" not in used]
    return "", found


@router.get("/{kind}/{item_id}/relink", response_class=HTMLResponse)
def relink_form(request: Request, kind: str, item_id: int):
    if kind not in ("members", "progress", "reports", "trips"):
        return HTMLResponse("見つかりません。", status_code=404)
    row, path, back, label, used = _target(kind, item_id)
    if not row or not path:
        return HTMLResponse("付け直すフォルダがありません。", status_code=404)
    folder, rel = research_data.split(path)
    error = ""
    try:
        parent, found = _member_candidates(row, used) if kind == "members" else research_data.relink_candidates(path, used)
    except Exception as err:
        parent, found, error = "", [], str(err)
    return templates.TemplateResponse(request, "relink.html", {
        "kind": kind, "item_id": item_id, "label": label, "back": back, "rel": rel,
        "unc": research_data.unc(path), "exists": not error and nas.exists(folder, rel),
        "parent": parent, "found": found, "error": error, "msg": request.query_params.get("msg", ""),
        "unc_of": lambda r: nas.unc_of(folder, r),
    })


@router.post("/{kind}/{item_id}/relink")
async def relink_save(request: Request, kind: str, item_id: int):
    if kind not in ("members", "progress", "reports", "trips"):
        return HTMLResponse("見つかりません。", status_code=404)
    row, path, back, label, _ = _target(kind, item_id)
    if not row or not path:
        return HTMLResponse("付け直すフォルダがありません。", status_code=404)
    form = await request.form()
    new_rel = (form.get("other") or "").strip().replace("\\", "/") or (form.get("choice") or "")
    try:
        new = research_data.relink(path, new_rel)
    except Exception as err:
        return RedirectResponse(f"/{kind}/{item_id}/relink?msg=" + quote(f"付け直せません：{err}"),
                                status_code=303)
    db.log("フォルダの付け直し（ログインなし）", "フォルダの場所を付け直した", f"{label}: {path} → {new}")
    return RedirectResponse(back, status_code=303)


# ---------------------------------------------------------------------------
# NASとの食い違いの一覧（見るだけ）
# ---------------------------------------------------------------------------

@router.get("/nas-check", response_class=HTMLResponse)
def nas_check(request: Request):
    """記録はあるのにNASに無いフォルダ・ファイルと、NASにはあるのに記録が無いフォルダ。"""
    missing, lost_pptx, unlinked, errors = [], [], [], []
    with db.connect() as conn:
        members = db.sort_members(conn.execute("SELECT * FROM members WHERE data_dir != ''").fetchall())
        progress_rows = conn.execute("SELECT * FROM progress WHERE deleted_at IS NULL").fetchall()
        reports = conn.execute("SELECT * FROM reports WHERE deleted_at IS NULL AND data_dir != ''").fetchall()
        trip_rows = conn.execute("SELECT * FROM trips WHERE deleted_at IS NULL AND data_dir != ''").fetchall()
    known = {p["folder"] for p in progress_rows} | {r["data_dir"] for r in reports}
    try:
        for m in members:
            folder, rel = research_data.split(m["data_dir"])
            if not nas.exists(folder, rel):
                missing.append({"label": f"{m['name']} の研究データのフォルダ", "unc": research_data.unc(m["data_dir"]),
                                "url": f"/members/{m['id']}/relink"})
                continue
            # 記録の無いフォルダ：weekly progress/<年度>/ の中と、conference/・paper/ の中
            _, years = nas.list_files(folder, f"{rel}/{research_data.WEEKLY}")
            places = [f"{research_data.WEEKLY}/{y}" for y in years] + [research_data.CONFERENCE, research_data.PAPER]
            for place in places:
                _, dirs = nas.list_files(folder, f"{rel}/{place}")
                for d in dirs:
                    if f"{folder}|{rel}/{place}/{d}" not in known:
                        unlinked.append({"member": m, "unc": nas.unc_of(folder, f"{rel}/{place}/{d}"), "place": place, "name": d})
        for p in progress_rows:
            folder, rel = research_data.split(p["folder"])
            if not nas.exists(folder, rel):
                missing.append({"label": f"進捗資料 {p['fiscal_year']}_{p['number']:03d}「{p['title']}」",
                                "unc": research_data.unc(p["folder"]), "url": f"/progress/{p['id']}/relink"})
            elif p["pptx"] and not nas.exists(folder, f"{rel}/{p['pptx']}"):
                lost_pptx.append(p)
        for r in reports:
            folder, rel = research_data.split(r["data_dir"])
            if not nas.exists(folder, rel):
                missing.append({"label": f"業績「{r['title']}」", "unc": research_data.unc(r["data_dir"]),
                                "url": f"/reports/{r['id']}/relink"})
        for t in trip_rows:
            folder, rel = research_data.split(t["data_dir"])
            if not nas.exists(folder, rel):
                missing.append({"label": f"出張「{json.loads(t['data'] or '{}').get('trip_place', '')}」（{t['member_name']}）",
                                "unc": research_data.unc(t["data_dir"]), "url": f"/trips/{t['id']}/relink"})
    except Exception as err:
        errors.append(str(err))
    return templates.TemplateResponse(request, "nas_check.html", {
        "missing": missing, "lost_pptx": lost_pptx, "unlinked": unlinked, "errors": errors,
    })
