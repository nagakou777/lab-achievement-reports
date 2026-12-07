"""PPTXの1枚目のタイトルを読む（進捗資料の題目の候補。/progress/title）。

読んだタイトルは、画面のポップアップで本人に確かめてから題目の欄に入れる（勝手には入れない。
1枚目の読み取りは間違えることがあるため）。
PPTXはZIPの中のXML。1枚目は ppt/presentation.xml のスライドの並び（sldIdLst）の先頭で、
ファイル名の slide1.xml が1枚目とは限らない。その中の「タイトル」「タイトル（中央）」の枠の文字をつなぐ。
読めないとき（PPT・PDF、壊れたファイル、タイトルの枠が無い）は空文字を返す。
"""
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}
MAX_XML_BYTES = 5 * 1024 * 1024  # 1枚のXMLがこれより大きければ読まない（壊れた・細工したファイルの備え）
MAX_TITLE = 200


def _xml(zf, name):
    info = zf.getinfo(name)
    if info.file_size > MAX_XML_BYTES:
        raise ValueError("too large")
    return ET.fromstring(zf.read(name))


def _first_slide(zf):
    pres = _xml(zf, "ppt/presentation.xml")
    first = pres.find("p:sldIdLst/p:sldId", NS)
    if first is None:
        return None
    rid = first.get(f"{{{NS['r']}}}id")
    for rel in _xml(zf, "ppt/_rels/presentation.xml.rels").findall("rel:Relationship", NS):
        if rel.get("Id") == rid:
            return posixpath.normpath(posixpath.join("ppt", rel.get("Target", "")))
    return None


def read_title(fileobj):
    try:
        with zipfile.ZipFile(fileobj) as zf:
            slide = _first_slide(zf)
            if not slide:
                return ""
            root = _xml(zf, slide)
    except (zipfile.BadZipFile, KeyError, ValueError, ET.ParseError, OSError):
        return ""
    for sp in root.iter(f"{{{NS['p']}}}sp"):
        ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
        if ph is None or ph.get("type") not in ("title", "ctrTitle"):
            continue
        lines = ["".join(t.text or "" for t in para.iter(f"{{{NS['a']}}}t"))
                 for para in sp.iter(f"{{{NS['a']}}}p")]
        title = re.sub(r"\s+", " ", " ".join(x for x in lines if x.strip())).strip()
        if title:
            return title[:MAX_TITLE]
    return ""
