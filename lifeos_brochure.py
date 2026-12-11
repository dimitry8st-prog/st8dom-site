"""Render and serve the verified private Life-OS antidepressant brochure only."""
from __future__ import annotations

import hashlib
import io
import os
import re
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

from markdown_it import MarkdownIt
from markupsafe import Markup

import lifeos_revision as revision

SOURCE = "https://st8dom.ru/materials/antidepressanty-ustoychivaya-remissiya-profilaktika-retsidivov/?lifeos_version=4.0"
ARCHIVE_SHA = "dda43a645f4edfddd53a954b8a8a1e496c6fc29ab38b6e1ccb39c7981900647e"
BODY_SHA = "ff8b1d4efd6eae2f2514cbacbd649e249cbafe6093333b5be05764df82eea12d"
MAX_ARCHIVE = 12 * 1024 * 1024
MAX_ENTRY = 8 * 1024 * 1024
PDFS = {"antidepressant_brochure_v4.pdf", "neurobiology_chapter.pdf"}
IMAGE = re.compile(r"illustrations/[a-z0-9_]+\.(?:png|jpg)")
MARKDOWN_IMAGE = re.compile(r"illustrations/[a-z0-9_]+\.(?:svg|png|jpg)")


def is_brochure(item):
    return item.stream == "science-neuro" and item.source_url == SOURCE


def archive_path(app):
    return Path(app.instance_path) / "lifeos-private" / "antidepressants-v4.zip"


def is_v41(item):
    return is_brochure(item) and revision.digest(item.body or "") == revision.BODY_41


def edition_path(base, item):
    return base.with_name("antidepressants-v4-1.zip") if is_v41(item) else base


def allowed_asset(name):
    return name in PDFS or IMAGE.fullmatch(name) is not None


def image_name(src):
    if not MARKDOWN_IMAGE.fullmatch(src or ""):
        return None
    return src[:-4] + ".png" if src.endswith(".svg") else src


def parser():
    return MarkdownIt("commonmark", {"html": False, "linkify": False}).enable("table")


def strip_frontmatter(body):
    if body.startswith("---\n"):
        return body.split("---\n", 2)[-1]
    return body


def image_tokens(tokens):
    for token in tokens:
        if token.type == "image":
            yield token
        if token.children:
            yield from image_tokens(token.children)


def image_names(body):
    return {name for token in image_tokens(parser().parse(strip_frontmatter(body)))
            if (name := image_name(token.attrGet("src")))}


def render_brochure(body, asset_url, path):
    """HTML is disabled; only local, allowlisted raster images are rendered."""
    md = parser()
    tokens = md.parse(strip_frontmatter(body))
    for i, token in enumerate(tokens[:-1]):
        if token.type == "heading_open" and tokens[i+1].content == revision.HEADING[3:]:
            token.attrSet("id", "section-2-3")
    available = set()
    if path.is_file():
        with ZipFile(path) as archive:
            available = set(archive.namelist())
    for token in image_tokens(tokens):
        name = image_name(token.attrGet("src"))
        if name and name in available:
            token.attrSet("src", asset_url(name))
            token.attrSet("loading", "lazy")
            token.attrSet("decoding", "async")
        else:
            token.type = "text"
            token.content = "[Иллюстрация недоступна: " + token.content + "]"
            token.children = None
    return Markup(md.renderer.render(tokens, md.options, {}))


def read_asset(path, name):
    if not allowed_asset(name):
        raise KeyError(name)
    with ZipFile(path) as archive:
        info = archive.getinfo(name)
        if info.file_size > MAX_ENTRY:
            raise ValueError("Oversized asset")
        data = archive.read(info)
    if name.endswith(".png") and data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data, "image/png"
    if name.endswith(".jpg") and data.startswith(b"\xff\xd8"):
        return data, "image/jpeg"
    if name in PDFS and data.startswith(b"%PDF-"):
        return data, "application/pdf"
    raise ValueError("Unexpected asset format")


def verify_archive(data, body):
    if hashlib.sha256(data).hexdigest() != ARCHIVE_SHA:
        raise ValueError("Life-OS archive checksum mismatch")
    if hashlib.sha256(body.encode("utf-8")).hexdigest() != BODY_SHA:
        raise ValueError("Life-OS record body differs from verified v4")
    with ZipFile(io.BytesIO(data)) as archive:
        if len(archive.namelist()) != 75 or archive.testzip() is not None:
            raise ValueError("Invalid Life-OS archive")
        if archive.read("antidepressant_brochure_v4.md").decode("utf-8") != body:
            raise ValueError("Archive Markdown differs from stored record")
        required = image_names(body) | PDFS
        if len(required) != 35:
            raise ValueError("Unexpected count of required assets")
        for name in required:
            info = archive.getinfo(name)
            if info.file_size > MAX_ENTRY or not allowed_asset(name):
                raise ValueError("Invalid required asset")


def install_archive(path, data, body):
    verify_archive(data, body)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.exists():
        if hashlib.sha256(path.read_bytes()).hexdigest() != ARCHIVE_SHA:
            raise ValueError("Conflicting private archive; no overwrite")
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        temp = Path(temporary.name)
        try:
            temporary.write(data)
            temporary.flush()
            os.fsync(temporary.fileno())
            os.fchmod(temporary.fileno(), 0o600)
            os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def verify_live(app, item):
    path = edition_path(archive_path(app), item)
    if not is_v41(item) or item.id != 1492 or item.evidence != "Требует врачебной проверки":
        raise RuntimeError("Unexpected record, status or revision")
    revision.validate_package(path, item.body)
    route = f"/directions/life-os/dis/material/{item.id}/"
    auth = (app.config["LIFEOS_USERNAME"], app.config["LIFEOS_PASSWORD"])
    images = image_names(item.body)
    if len(images) != 35:
        raise RuntimeError("Unexpected illustration count")
    with app.test_client() as client:
        if client.get(route).status_code != 401:
            raise RuntimeError("Private page access control failed")
        page = client.get(route, auth=auth)
        if (page.status_code != 200 or "no-store" not in page.headers.get("Cache-Control", "")
                or page.data.count(b'src="' + route.encode() + b'assets/illustrations/') != 37
                or page.data.count(b'id="section-2-3"') != 1
                or not all(x.encode() in page.data for x in ("45 страниц", "27 страниц", "Версия 4.1"))):
            raise RuntimeError("Invalid private material, navigation or page counts")
        listing = client.get("/directions/life-os/dis/science-neuro/?q=антидепрессивная", auth=auth)
        if (listing.status_code != 200 or route.encode() not in listing.data
                or "45 страниц".encode() not in listing.data or b"lifeos-neuro.css" not in listing.data):
            raise RuntimeError("Private card check failed")
        with ZipFile(path) as archive:
            for name in sorted(images | PDFS):
                url = route + "assets/" + name
                if client.get(url).status_code != 401:
                    raise RuntimeError("Private asset access control failed")
                response = client.get(url, auth=auth)
                if (response.status_code != 200 or response.data != archive.read(name)
                        or "no-store" not in response.headers.get("Cache-Control", "")
                        or response.mimetype != read_asset(path, name)[1]):
                    raise RuntimeError("Private asset verification failed")
        if client.get(route + "assets/README.md", auth=auth).status_code != 404:
            raise RuntimeError("Unexpected archive entry access")
    print("LIFEOS_41_RENDER_OK: 45/27 pages; 35 unique images, 37 placements; section, card, PDFs and privacy verified")


def main():
    from app import app
    from models import LifeOSMaterial
    action = sys.argv[1]
    with app.app_context():
        item = LifeOSMaterial.query.filter_by(stream="science-neuro", source_url=SOURCE).first()
        if item is None:
            return 3
        if action == "status":
            print("LIFEOS_BROCHURE_FOUND")
            return 0
        if action == "verify":
            if not is_v41(item):
                # The existing deployment process delivers the pinned original
                # to the install command only when the target is not ready.
                print("LIFEOS_41_INSTALL_PENDING")
                return 4
            verify_live(app, item)
            return 0
        if action != "install":
            raise ValueError("Unknown action")
        raw = sys.stdin.buffer.read(MAX_ARCHIVE + 1)
        if revision.digest(raw) != ARCHIVE_SHA:
            raise ValueError("Original checksum mismatch")
        with ZipFile(io.BytesIO(raw)) as z:
            original_body = z.read(revision.FULL + ".md").decode()
        base = archive_path(app)
        install_archive(base, raw, original_body)
        dest = base.with_name("antidepressants-v4-1.zip")
        if is_v41(item):
            if not dest.exists():
                revision.stage(raw, dest)
            verify_live(app, item)
            return 0
        revision.upgrade(item, raw, dest, lambda row: verify_live(app, row))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
