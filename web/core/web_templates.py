"""全画面で共有するJinjaテンプレート環境。"""
import hashlib
import pathlib
from datetime import date

from fastapi.templating import Jinja2Templates

from core import db
from core import files
from core import versions
from rules import fields
from core import i18n
from core import lab
from core import once
from rules import validate
from rules import filename_rule
from core import version


templates = Jinja2Templates(directory="templates")


def asset(name: str) -> str:
    """静的ファイルのURL。中身が変わると ?v= が変わるので、ブラウザに残った古いJSが新しい画面と組み合わさらない。
    （2026-11-19：report.js を直したのに ?v=10 のままで、古いJSが新しい画面で止まり、種類を選んでも欄が出なかった）"""
    path = pathlib.Path("static") / name
    try:
        version = hashlib.md5(path.read_bytes()).hexdigest()[:8]
    except OSError:
        version = "0"
    return f"/static/{name}?v={version}"


templates.env.globals["category_short"] = fields.CATEGORY_SHORT
templates.env.globals["category_full"] = fields.CATEGORY_NAMES
templates.env.globals["category_label"] = i18n.category_name   # 名前を category_name にしない（画面の値と重なる）
templates.env.globals["category_short_of"] = i18n.category_short
templates.env.globals["asset"] = asset
templates.env.globals["newsletter_name"] = lab.newsletter_name   # 研究室誌の名前（研究室の設定。lab.py）
templates.env.globals["folder_name"] = lab.folder   # NASのフォルダの名前（研究室の設定。lab.py）
templates.env.globals["example_word"] = filename_rule.example_word   # ファイル名の例に使う学会の語（区分Aの一覧から）
templates.env.globals["home_keys"] = lab.home_keys   # 自分の大学の所属（report.js が所属の注記の見本に使う）
templates.env.globals["version_groups"] = versions.groups_for   # 同じファイルの版をまとめる（最新だけ見せ、古い版はたたむ）
templates.env.globals["newest_first"] = versions.newest_first
templates.env.globals["file_links"] = files.links_for   # 提出したファイルを開くボタン（templates/_open.html。開ける種類は files.TYPES）
templates.env.globals["choice_for"] = validate.choice_for
templates.env.globals["tr"] = i18n.tr
templates.env.globals["loc"] = i18n.loc
templates.env.globals["field_label"] = i18n.field_label
templates.env.globals["label_text"] = i18n.label_text
templates.env.globals["field_help"] = i18n.field_help
templates.env.globals["field_detail"] = i18n.field_detail
templates.env.globals["field_option"] = i18n.field_option
templates.env.globals["app_version"] = version.APP_VERSION
templates.env.globals["today_iso"] = lambda: date.today().isoformat()
# 一覧・本人のページで「ページ未記入」の印を出す（reports の行を渡す）
templates.env.globals["pages_missing"] = lambda row: fields.pages_missing(row["category"], db.report_data(row))
once.install(templates)
