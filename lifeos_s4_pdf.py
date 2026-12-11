"""Assemble the private Life-OS revision in memory from its pinned originals.

The public asset contains four new pages and small transparent navigation,
date and reference overlays. The full document never goes to disk here.
"""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re

from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Link
from pypdf.generic import NameObject, TextStringObject


_SOURCES = (
    "c95c940015a6caa4b59f01e5f8189b9b0fe3540f6ccc9d7b6067c942d8141f1e",
    "8c3eca8efadf09ea9f0abac2abd40dd758b08fa5f52549d681bc2cbe1e8e93b2",
)
_ASSET = Path(__file__).parent / "data" / "lifeos" / "s4-pages.pdf"
_ASSET_SHA = "b4755c272317129d6f1cfa3e9a3e6d6fe47bd11404b32c3b35c67f4fae03aa98"
_DOI = "https://doi.org/10.1038/s41467-026-79777-y"
_CITATIONS = (
    ((501, 205, 522, 216), (364, 296, 405, 306), (400, 530, 417, 538), (263, 615, 284, 625), (381, 699, 401, 709)),
    ((358, 194, 438, 204), (480, 372, 497, 380), (480, 458, 501, 469), (87, 549, 108, 559), (312, 639, 352, 649)),
    ((356, 164, 435, 174), (375, 344, 393, 352), (451, 401, 472, 411), (417, 569, 466, 577)),
    ((315, 179, 388, 189), (328, 512, 408, 523), (237, 563, 258, 573)),
)
_REF_LINKS = (
    (75, 515, 266, 528, _DOI),
    (275, 515, 373, 528, "https://www.nature.com/articles/s41467-026-79777-y_reference.pdf"),
    (75, 561, 250, 574, "https://doi.org/10.1126/sciadv.abl3857"),
    (75, 607, 307, 620, "https://doi.org/10.1016/j.euroneuro.2024.06.008"),
    (75, 653, 210, 666, "https://www.accessdata.fda.gov/drugsatfda_docs/label/2025/209500s016lbl.pdf"),
)


def _renumber(page, number, total):
    """These two exact WeasyPrint builds use the same font encoding and coordinates."""
    digits = "".join(f"<{ord(c) - 29:04x}>0" for c in f"{number} / {total}").encode()
    revision = b"<03a7>0<03ca>0<03d5>0<03d6>0<03cd>0<03e4>0<0003>0<0017>0<0011>0<0014>"

    def adjust(match):
        block = match[0]
        matrix = re.search(rb"1 0 0 -1 ([\d.]+) ([\d.]+) Tm", block)
        if not matrix:
            return block
        x, y = map(float, matrix.groups())
        if 1093.5 < y < 1094:
            return re.sub(rb"\[.*?<0003>0<0b05>", b"[" + revision + b"0<0003>0<0b05>", block)
        if 1094 < y < 1094.2:
            return re.sub(rb"\[.*?\] TJ", b"[" + digits + b"] TJ", block, flags=re.S)
        if number == 1 and total == 45:
            if 358 < y < 359:
                return block.replace(b"<0017>0<0011>0<0013>", b"<0017>0<0011>0<0014>")
            if 925 < y < 927:
                return b""
        if number == total - 1 and 454 < y < 456 and 492 < x < 494:
            # The original printer split the DOI at the closing parenthesis.
            return b""
        return block

    stream = page["/Contents"]
    data = re.sub(rb"BT\n.*?ET\n", adjust, stream.get_data(), flags=re.S)
    if digits not in data or revision not in data:
        raise ValueError("Unexpected Life-OS footer")
    stream.set_data(data)


def _navigation(writer, start, total):
    def link(n, rect, dest):
        x0, y0, x1, y1 = rect
        h = float(writer.pages[n - 1].mediabox.height)
        args = {"target_page_index": dest - 1} if isinstance(dest, int) else {"url": dest}
        writer.add_annotation(n - 1, Link(rect=(x0, h - y1, x1, h - y0), **args))

    home = 1 if total == 27 else 2
    if total == 45:
        link(1, (48, 752, 547, 775), start)
        link(1, (48, 80, 520, 220), 2)
        for i, dest in enumerate((3, 4, 27, 29, 30, 32, 35, 36, 37, 39, 41, 42)):
            y = 169 + i * 22.223
            link(2, (48, y, 547, y + 21), dest)
    for n in range(home + 1, total + 1):
        link(n, (43, 10, 132, 37), home)
    for n in {home, start - 15}:
        link(n, (48, 692, 547, 714), start)
    for i, target in enumerate((total, total, _DOI, start + 4)):
        link(start + i, (48, 773, 547, 796), target)
    for offset, boxes in enumerate(_CITATIONS):
        for rect in boxes:
            link(start + offset, rect, total)
    for *rect, url in _REF_LINKS:
        link(total, rect, url)
    link(total, (48, 767, 547, 790), start)
    writer.add_outline_item("2.3   Молекулярная архитектура действия антидепрессантов", start - 1)
    writer.add_outline_item("Источники раздела 2.3", total - 1)


def build_pdf(original: bytes, chapter: bool = False) -> bytes:
    """Apply the 4.1 supplement only to the matching, authentic 4.0 PDF."""
    if sha256(original).hexdigest() != _SOURCES[int(chapter)]:
        raise ValueError("Unsupported Life-OS original")
    data = _ASSET.read_bytes()
    if sha256(data).hexdigest() != _ASSET_SHA:
        raise ValueError("Life-OS supplement checksum mismatch")
    insert = PdfReader(BytesIO(data), strict=True)
    start, total = (16, 27) if chapter else (19, 45)
    if chapter:
        for i, page in enumerate(insert.pages):
            s = page["/Contents"]
            raw = s.get_data()
            if i < 4:
                raw = raw.replace(f"({19+i} / 45)".encode(), f"({16+i} / 27)".encode())
            raw = raw.replace(b". 45   ", b". 27   ").replace(b". 19   ", b". 16   ")
            raw = raw.replace(rb"19\23022", rb"16\23019")
            page.replace_contents(_stream(raw))
    writer = PdfWriter(clone_from=BytesIO(original))
    for i, page in enumerate(writer.pages, 1):
        _renumber(page, i if i < start else i + 4, total)
    old = "https://doi.org/10.1016/S2215-0366(17"
    for ref in writer.pages[-2].get("/Annots", []):
        action = ref.get_object()["/A"]
        if action.get("/URI") == old:
            action[NameObject("/URI")] = TextStringObject(old + ")30015-9")
    for i in range(4):
        writer.insert_page(insert.pages[i], index=start - 1 + i)
    writer.pages[-1].merge_page(insert.pages[4])
    if not chapter:
        writer.pages[0].merge_page(insert.pages[5])
        writer.pages[1].merge_page(insert.pages[6])
    writer.pages[start - 16].merge_page(insert.pages[6])
    _navigation(writer, start, total)
    writer.add_metadata({"/Subject": "ДИС / Life-OS · Версия 4.1 · 12.12.2026"})
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _stream(data):
    from pypdf.generic import DecodedStreamObject
    stream = DecodedStreamObject()
    stream.set_data(data)
    return stream
