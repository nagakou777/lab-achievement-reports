"""卒論・修論・博論の原稿と元データを、名前を選んで上げる。

    GET  /thesis[?member=ID] … 人・論文を選ぶ・ファイルを選ぶ。人を選ぶと、その人が出した稿の一覧も出す
    POST /thesis             … 原稿（1本。任意）と元データ（任意。フォルダごとでもよい）の、少なくとも一方を置く
                               置けたら GET /thesis?member=ID&placed=名前&data=件数 へ飛ばす（再読み込みで同じファイルが
                               もう一度送られないように）

論文（卒論・修論・博論）は画面で選ぶ（1人が卒論と修論の両方を出すときに、どちらに置くかを明らかにするため）。
置き場所は人のフォルダの「特別研究報告書」「修士論文」「博士論文」（filename_rule.THESIS）。元データはその中の data/ に、
フォルダの形のまま置く（進捗資料の元データと同じ）。
原稿のファイル名は 年_名前-苗字_BThesis（MThesis・DThesis）_vX-Y.拡張子（X＝第何稿、Y＝稿内の修正回数）で、区分Aは選んだ論文と同じ。
元データのファイル名は問わない。区分Bの付く発表資料はここでは受けない（Zip取り込みで I の業績に足す）。
原稿の置き方は zip_attach.attach_thesis（同じ名前は置かない・上書きしない）。
元データを置けなかったときは、同じ送信で置いた原稿も取り消す（半端に残さない）。
    ファイル名の確認を変えたいとき … _check
    置き方・取り消し方を変えたいとき … _place
"""
import os

from fastapi import APIRouter, Request
from urllib.parse import urlencode

from fastapi.responses import HTMLResponse, RedirectResponse

from core import db
from core import files as file_types
from rules import filename_rule
from core import nas
from core.i18n import msg, en_of, from_error
from features import progress
from features import research_data
from core import upload
from features import zip_attach
from core.web_templates import templates

router = APIRouter()

EXTS = {".pdf", ".docx", ".doc"}   # 原稿の形式
KINDS = list(filename_rule.THESIS)  # BThesis・MThesis・DThesis（画面の選択肢の順）
KIND_LABELS = {"BThesis": "thesis_kind_BThesis", "MThesis": "thesis_kind_MThesis", "DThesis": "thesis_kind_DThesis"}   # 画面の語（i18n）


def default_kind(member, done_list):
    """論文の初期値：最後に出した論文、無ければ職位・学年から（B4→卒論、M→修論、D→博論）。"""
    if done_list:
        return next((k for k, f in filename_rule.THESIS.items() if f == done_list[0]["folder"]), KINDS[0])
    folder = research_data.thesis_dir((member["position"] if member and "position" in member.keys() else "") or "")
    return next((k for k, f in filename_rule.THESIS.items() if f == folder), KINDS[0])


def _check_name(member, name, kind):
    """原稿のファイル名の確認。問題があれば利用者に見せる理由、よければ ""（規則は filename_rule.check_file）。"""
    reason = filename_rule.check_file(name, member, {}, "thesis")
    if reason:
        return reason
    if os.path.splitext(name)[1].lower() not in EXTS:
        return msg("原稿の形式は PDF・Word（.pdf .docx .doc）です。", "The manuscript must be PDF or Word (.pdf .docx .doc).")
    if filename_rule.parse_name(name, {}).get("a") != kind:
        return msg(f"選んだ論文（{kind}）と、ファイル名の区分Aが違います。", f"The category A in the file name differs from the chosen thesis ({kind}).")
    return ""


def _place(member, kind, manuscript, data, data_paths):
    """原稿（staged か None）と元データ（staged の列）を置く。(置いた原稿の名前 or "", 元データの件数, エラー)。
    元データを置けなかったら、この送信で置いた原稿と元データを消す。"""
    folder_name = filename_rule.THESIS[kind]
    placed = ""
    if manuscript:
        res = zip_attach.attach_thesis(member, folder_name, [{"path": manuscript.path, "name": manuscript.original_name,
                                                               "size": manuscript.size_bytes, "role": "manuscript"}])
        if not res["ok"]:
            return "", 0, res["error"] or msg("同じ名前の原稿がもうあります。", "A manuscript with the same name already exists.")
        placed = res["placed"][0]
    if not data:
        return placed, 0, ""
    folder, member_rel = research_data.split(research_data.ensure_member(member))
    rel = f"{member_rel}/{folder_name}"
    saved = [f"{rel}/{placed}"] if placed else []
    try:
        nas.make_dirs(folder, f"{rel}/{research_data.DATA_DIR}")
        sub = nas.split_rel(f"{rel}/{research_data.DATA_DIR}")
        for item, path in zip(data, data_paths):
            with open(item.path, "rb") as src:
                stored = nas.save_file(folder, sub + research_data.source_sub_dirs(path), item.original_name, src)
            saved.append(stored)
            db.add_stored_file(folder, stored, item.original_name, item.size_bytes, "thesis_data", uploader_member_id=member["id"])
    except Exception as err:
        print(f"卒論の元データを保存できません: {err!r}", flush=True)
        zip_attach._undo(folder, saved)
        return "", 0, msg("元データをNASに保存できませんでした（原稿も置いていません）: ", "Could not save the source data to the NAS (the manuscript was not placed either): ") + str(err)
    db.log(member["name"], "卒論・修論・博論の元データを置いた", f"{folder_name} {len(data)}件")
    return placed, len(data), ""


def data_counts(member):
    """この人が置いた元データの件数 {フォルダ: 件数}。"""
    with db.connect() as conn:
        rows = conn.execute("""SELECT rel_path FROM stored_files WHERE purpose = 'thesis_data'
                               AND uploader_member_id = ? AND deleted_at IS NULL""", (member["id"],)).fetchall()
    out = {}
    for r in rows:
        folder = next((f for f in filename_rule.THESIS.values() if f"/{f}/" in r["rel_path"]), "")
        out[folder] = out.get(folder, 0) + 1
    return out


def submitted(member):
    """この人が出した卒論・修論・博論の稿。[{folder, name（NASに置いた名前）, original（送ったときの名前）, created_at}]（新しい順）。"""
    with db.connect() as conn:
        rows = conn.execute(
            """SELECT original_name, created_at, rel_path FROM stored_files WHERE purpose = 'thesis'
               AND uploader_member_id = ? AND deleted_at IS NULL ORDER BY created_at DESC, id DESC""", (member["id"],)).fetchall()
    out = []
    for r in rows:
        folder = next((f for f in filename_rule.THESIS.values() if f"/{f}/" in r["rel_path"]), "")
        out.append({"folder": folder, "name": file_types.base_name(r["rel_path"]), "original": r["original_name"],
                    "created_at": (r["created_at"] or "")[:16].replace("T", " ")})
    return out


def _thesis_page(request, member, errors, done=None, status=200, kind=""):
    members = db.members(active_only=True)
    done_list = submitted(member) if member else []
    return templates.TemplateResponse(request, "thesis_submit.html", {
        "members": members, "member": member, "member_id": member["id"] if member else 0, "errors": errors, "done": done,
        "list": done_list, "data_counts": data_counts(member) if member else {}, "ready": bool(research_data.root()),
        "kinds": [(k, KIND_LABELS[k]) for k in KINDS], "kind": kind or default_kind(member, done_list),
        "upload_limits": upload.limits()}, status_code=status)


@router.get("/thesis", response_class=HTMLResponse)
def thesis_form(request: Request, member: int = 0, placed: str = "", data: int = 0, kind: str = ""):
    m = db.member(member) if member else None
    done = None
    if m and (placed or data):
        # 置けた知らせ：原稿は、その人の稿の一覧に本当にある名前だけ出す
        hit = next((r for r in submitted(m) if r["name"] == placed), None) if placed else None
        folder = filename_rule.THESIS.get(kind, "")
        if hit or (data > 0 and folder):
            done = {"name": placed if hit else "", "original": hit["original"] if hit else "",
                    "folder": hit["folder"] if hit else folder, "data": max(0, data)}
    return _thesis_page(request, m, [], done=done, kind=kind if kind in filename_rule.THESIS else "")


@router.post("/thesis", response_class=HTMLResponse)
async def thesis_submit(request: Request):
    form = await request.form()
    raw = str(form.get("member_id") or "")
    member = db.member(int(raw)) if raw.isdigit() else None
    kind = str(form.get("kind") or "")
    files = [x for x in form.getlist("file") if not isinstance(x, str) and x.filename]
    data = [x for x in form.getlist("source_data") if not isinstance(x, str) and x.filename]
    errors = []
    if not research_data.root():
        errors.append(msg("研究データのフォルダがまだ決まっていません。管理者に連絡してください。",
                          "The research data folder is not set yet. Please contact the administrator."))
    if not member:
        errors.append(msg("人を選んでください。", "Choose the person."))
    if kind not in filename_rule.THESIS:
        errors.append(msg("論文（卒論・修論・博論）を選んでください。", "Choose the thesis (bachelor's, master's or doctoral)."))
    if len(files) > 1:
        errors.append(msg("原稿は1つずつ選んでください。", "Choose one manuscript at a time."))
    if not files and not data:
        errors.append(msg("原稿か元データを選んでください。", "Choose a manuscript or source data."))
    if not errors and files:
        name = os.path.basename(files[0].filename)
        problem = _check_name(member, name, kind)
        if problem:
            errors.append(msg(f"{name}：{problem}", f"{name}: {en_of(problem)}"))
    if errors:
        return _thesis_page(request, member, errors, status=400, kind=kind)
    paths = research_data.source_paths(form, len(data))
    try:
        staged = upload.stage(files + data)   # 上限（個数・1ファイル・合計）は原稿と元データを合わせて見る
    except upload.UploadError as err:
        return _thesis_page(request, member, [from_error(err)], status=400, kind=kind)
    try:
        manuscript = staged[0] if files else None
        placed, count, error = _place(member, kind, manuscript, staged[1:] if files else staged, paths)
    finally:
        upload.cleanup(staged)
    if error:
        return _thesis_page(request, member, [error], status=400, kind=kind)
    return RedirectResponse("/thesis?" + urlencode({"member": member["id"], "placed": placed, "data": count, "kind": kind}), status_code=303)
