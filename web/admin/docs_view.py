"""管理画面の「仕様の文書」（/admin/docs）：README.md と docs/ の Markdown を、読むだけで表示する。

文書はコンテナに読むだけで渡す（docker-compose.yml の ./README.md・./docs → DOCS_ROOT）。
並び順と題は ORDER。ORDER に無い docs/*.md は、後ろに名前の順で出す。
表示できるのは、この一覧にある名前だけ（任意のパスは開かない）。
"""
import os

import markdown

DOCS_ROOT = os.environ.get("DOCS_ROOT", "/srv")
# (名前（URLに使う）, DOCS_ROOT からの場所, 題)
ORDER = [
    ("README", "README.md", "システムの説明（考え方・データの正の置き場・画面の一覧・設定）"),
    ("使い方", "docs/使い方.md", "使い方（詳しい版）"),
    ("管理者の運用", "docs/管理者の運用.md", "管理者の運用"),
    ("機能の仕様", "docs/機能の仕様.md", "機能の仕様"),
    ("データの仕様", "docs/データの仕様.md", "データの仕様（DB・NAS・CSV・JSON）"),
    ("開発と試験", "docs/開発と試験.md", "開発と試験"),
]


def listing():
    """[(名前, 場所, 題)]：今ある文書だけ。"""
    out = [d for d in ORDER if os.path.isfile(os.path.join(DOCS_ROOT, d[1]))]
    known = {d[1] for d in ORDER}
    folder = os.path.join(DOCS_ROOT, "docs")
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            rel = f"docs/{name}"
            if name.endswith(".md") and rel not in known and os.path.isfile(os.path.join(DOCS_ROOT, rel)):
                out.append((name[:-3], rel, name[:-3]))
    return out


def render(name):
    """(題, HTML)。一覧に無い名前は None。"""
    found = next((d for d in listing() if d[0] == name), None)
    if not found:
        return None
    with open(os.path.join(DOCS_ROOT, found[1]), encoding="utf-8") as fh:
        text = fh.read()
    html = markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists"])
    return found[2], html
