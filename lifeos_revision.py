"""Build the private Life-OS edition from its verified predecessor on the host.

The repository contains only the approved new section and its artwork.
The old package stays immutable. Edition selection follows the row, so
publishing a PDF and its matching body only needs a single database change.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from markdown_it import MarkdownIt

RESOURCE = Path(__file__).resolve().parent / "data" / "lifeos"
FULL = "antidepressant_brochure_v4"
CHAPTER = "neurobiology_chapter"
TITLE = "Современная антидепрессивная терапия"
SUMMARY = (
    "От первых улучшений к устойчивой ремиссии и профилактике рецидивов. "
    "В разделе 2.3 показано, как препараты связываются с переносчиками "
    "моноаминов и какие выводы можно сделать о лечении."
)
PREVIOUS = (
    "60066825988863b11ef4914e0d0ddf458bd066263eaa7bfa05be76e2995cbe24",
    "23e5d5d812db237686b81a406763ce9ba7a30c5b0d3361d4bd0ad9cbcf8fee36",
    "ff8b1d4efd6eae2f2514cbacbd649e249cbafe6093333b5be05764df82eea12d",
)
BODY_41 = "9326de3774bfdbeba4bab7c764f141f19d67d7bb08efd83af3c462b493af9f99"
HEADING = "## 2.3. Молекулярная архитектура действия антидепрессантов"
REFS = "### Источники к разделу 2.3"
IMAGES = ("s4_transport.png", "s4_pocket.png")


def digest(value):
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def fields(row):
    return {k: getattr(row, k) for k in ("title", "summary", "body")}


def check_predecessor(row):
    if (row.id != 1492 or row.evidence != "Требует врачебной проверки"
            or row.published_date != "2026-12-07"
            or tuple(map(digest, fields(row).values())) != PREVIOUS):
        raise ValueError("Brochure metadata or contents changed. Manual review required.")


def replace_once(value, marker, replacement):
    if value.count(marker) != 1:
        raise ValueError("Ambiguous section boundary in source")
    return value.replace(marker, replacement, 1)


def section():
    text = (RESOURCE / "s4.md").read_text(encoding="utf-8")
    content, sources = text.split(REFS)
    return content.strip(), REFS + sources


def revise_markdown(old):
    content, sources = section()
    body = replace_once(old, 'version: "4.0"', 'version: "4.1"\nupdated: 2026-12-12')
    anchor = "## 2. От рецептора к пластичности"
    body = replace_once(body, anchor, content + "\n\n" + anchor)
    body = replace_once(body, "## Мои мысли", sources.strip() + "\n\n## Мои мысли")
    body = body.replace("Версия 4.0", "Версия 4.1").replace(
        "Редакция 7 декабря 2026 года", "Редакция 12 декабря 2026 года")
    if (body.count(HEADING) != 1 or len(body) > 100000
            or "status: needs-review" not in body[:900]):
        raise ValueError("Review state, section count or size invalid")
    return body


def revise_html(old):
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    content, sources = section()
    pos = old.rindex("<section ", 0, old.index("<h1>От рецептора к пластичности"))
    blocks = content.split("\n### ")
    pages = "".join(
        '<section class="sheet neuro">' + md.render(("### " if n else "") + part) + "</section>"
        for n, part in enumerate(blocks))
    body = old[:pos] + pages + old[pos:]
    body = replace_once(body, "</body>", '<section class="sheet ref">' + md.render(sources) + "</section></body>")
    return (body.replace("Версия 4.0", "Версия 4.1").replace("Редакция 7 декабря", "Редакция 12 декабря")
            .replace('0366(17">Источник</a>30015-9)', '0366(17)30015-9">Источник</a>'))


def create_package(verified_v4):
    from lifeos_s4_pdf import build_pdf

    with ZipFile(io.BytesIO(verified_v4)) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    for name in (FULL, CHAPTER):
        entries[name + ".md"] = revise_markdown(entries[name + ".md"].decode()).encode()
        entries[name + ".pdf"] = build_pdf(entries[name + ".pdf"], chapter=(name == CHAPTER))
    for name in ("brochure.html", "neurobiology_chapter.html"):
        entries[name] = revise_html(entries[name].decode()).encode()
    for name in IMAGES:
        entries["illustrations/" + name] = (RESOURCE / name).read_bytes()
    entries["README.md"] = entries["README.md"].replace(b"4.0", b"4.1", 1)
    if digest(entries[FULL + ".md"]) != BODY_41:
        raise ValueError("New body differs from tested revision")
    output = io.BytesIO()
    with ZipFile(output, "w") as z:
        for name, blob in sorted(entries.items()):
            z.writestr(ZipInfo(name, (2026, 12, 12, 0, 0, 0)), blob)
    return output.getvalue(), entries[FULL + ".md"].decode()


def store_once(path, data):
    """Create a private file atomically. Never replace a different file."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not os.path.lexists(path):
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
            name = Path(out.name)
            try:
                os.fchmod(out.fileno(), 0o600)
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
                try:
                    os.link(name, path)
                except FileExistsError:
                    pass
            finally:
                name.unlink(missing_ok=True)
    if (path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077
            or digest(path.read_bytes()) != digest(data)):
        raise ValueError("Private file conflicts with expected revision")


def validate_package(path, body):
    from pypdf import PdfReader
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 12 * 1024 * 1024:
        raise ValueError("Missing or oversized private package")
    if digest(body) != BODY_41:
        raise ValueError("Incorrect stored body")
    signature = path.with_suffix(".sha256").read_text(encoding="ascii").strip()
    if digest(path.read_bytes()) != signature:
        raise ValueError("Private edition checksum failed")
    with ZipFile(path) as z:
        if len(z.namelist()) != 77 or z.testzip() or z.read(FULL + ".md").decode() != body:
            raise ValueError("Private edition verification failed")
        for base, total, first in ((FULL, 45, 19), (CHAPTER, 27, 16)):
            md = z.read(base + ".md").decode()
            if md.count(HEADING) != 1 or md.count(REFS) != 1 or "status: needs-review" not in md[:900]:
                raise ValueError("Invalid Markdown revision")
            pdf = PdfReader(io.BytesIO(z.read(base + ".pdf")))
            if len(pdf.pages) != total or "S4" not in pdf.pages[first - 1].extract_text():
                raise ValueError("PDF page count or inserted section invalid")
        for name in IMAGES:
            if z.read("illustrations/" + name) != (RESOURCE / name).read_bytes():
                raise ValueError("Unexpected illustration")


def swap(row, expected, replacement):
    """Compare-and-swap guards against a concurrent editor. No new row."""
    from extensions import db
    from models import LifeOSMaterial
    try:
        updated = LifeOSMaterial.query.filter_by(
            id=row.id, stream=row.stream, source_url=row.source_url, evidence=row.evidence,
            published_date=row.published_date, **expected
        ).update(replacement, synchronize_session=False)
        if updated != 1:
            raise ValueError("Material changed concurrently")
        db.session.commit()
        db.session.expire_all()
    except Exception:
        db.session.rollback()
        raise


def upgrade(row, original, dest, verify):
    """Called only by the protected package installer after v4 verification."""
    check_predecessor(row)
    old = fields(row)
    store_once(dest.with_suffix(".previous.json"), json.dumps(old, ensure_ascii=False, sort_keys=True).encode())
    body = stage(original, dest)
    new = dict(title=TITLE, summary=SUMMARY, body=body)
    swap(row, old, new)
    try:
        if fields(row) != new:
            raise RuntimeError("Revision read-back failed")
        verify(row)
    except Exception:
        swap(row, new, old)
        print("LIFEOS_41_ROLLED_BACK")
        raise
    print("LIFEOS_41_INSTALLED: existing row updated; previous version retained")

def stage(original, dest):
    data, body = create_package(original)
    store_once(dest, data)
    store_once(dest.with_suffix(".sha256"), digest(data).encode("ascii"))
    validate_package(dest, body)
    return body
