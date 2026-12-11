"""Synthetic inputs only. Never add the full reference manuals to this repo."""
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from pypdf import PdfReader

import lifeos_revision as rev
from lifeos_brochure import image_names, read_asset, render_brochure
from lifeos_s4_pdf import _ASSET, _ASSET_SHA, build_pdf


def test_s4_single_insert_and_links(tmp_path):
    body = rev.revise_markdown(
        '---\nversion: "4.0"\nstatus: needs-review\n---\n\n'
        '## 2. От рецептора к пластичности\n\n## Мои мысли\n\nCustom note'
    )
    assert body.index(rev.HEADING) < body.index("От рецептора к пластичности")
    assert body.count(rev.HEADING) == body.count(rev.REFS) == 1
    assert "status: needs-review" in body and body.endswith("Custom note")
    with pytest.raises(ValueError):
        rev.revise_markdown(body)
    path = tmp_path / "private.zip"
    with ZipFile(path, "w") as z:
        for name in rev.IMAGES:
            z.writestr("illustrations/" + name, (rev.RESOURCE / name).read_bytes())
    html = str(render_brochure(body, lambda n: "/private/" + n, path))
    assert html.count('id="section-2-3"') == 1
    assert '10.1038/s41467-026-79777-y' in html
    assert len(image_names(body)) == 2
    for name in image_names(body):
        assert "/private/" + name in html
        assert read_asset(path, name)[1] == "image/png"


def test_allowed_supplement_and_rejected_original():
    resource = _ASSET.read_bytes()
    assert sha256(resource).hexdigest() == _ASSET_SHA
    pages = PdfReader(BytesIO(resource)).pages
    assert len(pages) == 7
    assert "S4" in pages[0].extract_text()
    for chapter in [True, False]:
        with pytest.raises(ValueError):
            build_pdf(b"incorrect", chapter)


def test_conflicting_material_or_file_stays_intact(tmp_path):
    path = tmp_path / "archive.zip"
    rev.store_once(path, b"original")
    rev.store_once(path, b"original")
    with pytest.raises(ValueError):
        rev.store_once(path, b"conflict")
    assert path.read_bytes() == b"original"
    row = SimpleNamespace(id=1492, published_date="2026-12-07",
                          title="edited", summary="user edit", body="old",
                          evidence="Требует врачебной проверки")
    with pytest.raises(ValueError):
        rev.check_predecessor(row)


def test_restore_old_fields_if_check_fails(tmp_path, monkeypatch):
    row = SimpleNamespace(title="old", summary="old notes", body="old body")
    old = rev.fields(row)
    def compare_and_swap(item, expected, new):
        assert rev.fields(item) == expected
        vars(item).update(new)
    def fail_check(item):
        assert item.body == "next body"
        raise RuntimeError("check failed")
    monkeypatch.setattr(rev, "check_predecessor", lambda _: None)
    monkeypatch.setattr(rev, "stage", lambda *_: "next body")
    monkeypatch.setattr(rev, "swap", compare_and_swap)
    with pytest.raises(RuntimeError, match="check failed"):
        rev.upgrade(row, b"", tmp_path / "next.zip", fail_check)
    assert rev.fields(row) == old
