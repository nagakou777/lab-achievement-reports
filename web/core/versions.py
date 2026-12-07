"""同じファイルの版をまとめて、最新だけを見せる。

画面の見せ方だけを変える。NASのファイルは消さない・動かさない。業績の詳細（欄ごと）・出張の詳細・進捗資料の詳細が使う。

- 同じファイルの版：ファイル名から版（末尾の (N)・_vX-Y）と、同じ名前のとき保存で付く _2・_3（nas.save_file）を除いた名前が同じもの。
- 最新：版の番号が一番大きいもの。版が同じなら _N の大きいもの。それも同じ（版が読めない）なら、後に上げたもの（並びの後ろ）。
版の読み方を変えたいときは _parts、まとめ方は group。
"""
import re

from core import files

_VERSION = re.compile(r"^(?P<stem>.*?)(?:\((?P<rev>\d+)\)|_v(?P<x>\d+)-(?P<y>\d+))(?:_(?P<dup>\d+))?(?P<ext>\.[A-Za-z0-9]+)?$")
_DUP = re.compile(r"^(?P<stem>.*)_(?P<dup>\d+)(?P<ext>\.[A-Za-z0-9]+)?$")


def _parts(name, siblings):
    """(まとめる名前, 版の大きさ)。版の大きさは (版, _N) の組。版が読めなければ (-1, _N)。
    版の無い名前の末尾の _N は、_N を除いた名前が siblings にあるときだけ、保存で付いた印とみなす。"""
    base = files.base_name(name)
    m = _VERSION.match(base)
    if m:
        rev = (int(m["rev"]),) if m["rev"] is not None else (int(m["x"]), int(m["y"]))
        return (m["stem"] + "#" + (m["ext"] or "").lower()).lower(), (rev, int(m["dup"] or 1))
    d = _DUP.match(base)
    if d and int(d["dup"]) >= 2 and f"{d['stem']}{d['ext'] or ''}".lower() in siblings:
        return (d["stem"] + (d["ext"] or "")).lower(), ((-1,), int(d["dup"]))
    return base.lower(), ((-1,), 1)


def group(items, name_of=lambda x: x):
    """items（上げた順）を、同じファイルの版ごとにまとめる。
    戻り値：[{"latest": 最新, "older": [古い版（新しい順）]}]。並びは、各まとまりの最新が最初に出てきた順（上げた順）。"""
    siblings = {files.base_name(name_of(x)).lower() for x in items}
    groups = {}
    for order, item in enumerate(items):
        key, size = _parts(name_of(item), siblings)
        groups.setdefault(key, []).append((size, order, item))
    out = []
    for members in groups.values():
        members.sort(key=lambda m: (m[0], m[1]), reverse=True)
        out.append((min(m[1] for m in members), {"latest": members[0][2], "older": [m[2] for m in members[1:]]}))
    return [g for _, g in sorted(out, key=lambda x: x[0])]


def newest_first(names):
    """名前の並びを、版の大きい順（読めないものは後ろ。同じなら後に上げたもの・後ろのものが先）に並べ替える。"""
    siblings = {files.base_name(n).lower() for n in names}
    ranked = [(_parts(n, siblings)[1], i, n) for i, n in enumerate(names)]
    return [n for _, _, n in sorted(ranked, reverse=True)]


def groups_for(items, key=None):
    """テンプレートから使う形（key は dict の名前の項目。文字列の並びなら None）。"""
    return group(items, (lambda x: x[key]) if key else (lambda x: x))
