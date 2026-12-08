from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from app import app
from extensions import db
from lifeos_brochure import SOURCE, image_names, render_brochure, read_asset, verify_archive
from models import LifeOSMaterial

PNG = b"\x89PNG\r\n\x1a\n" + b"test-image"
BODY = "---\ntitle: test\n---\n\n## Нейробиология\n\n**Текст**\n\n![Схема](illustrations/n4\\_reward.svg)\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n<script>alert(1)</script>\n\n![external](https://example.com/image.png)\n"


def make_archive(path):
    with ZipFile(path, "w") as archive:
        archive.writestr("illustrations/n4_reward.png", PNG)
        archive.writestr("neurobiology_chapter.pdf", b"%PDF-1.7\n")
        archive.writestr("README.md", "private")


def test_markdown_and_asset_mapping(tmp_path):
    path = tmp_path / "archive.zip"
    make_archive(path)
    assert image_names(BODY) == {"illustrations/n4_reward.png"}
    html = str(render_brochure(BODY, lambda name: "/private/" + name, path))
    assert '<h2>Нейробиология</h2>' in html
    assert '<strong>Текст</strong>' in html
    assert '<table>' in html
    assert 'src="/private/illustrations/n4_reward.png"' in html
    assert '<script>' not in html
    assert 'src="https://example.com' not in html
    assert read_asset(path, "illustrations/n4_reward.png") == (PNG, "image/png")
    for name in ("README.md", "../secret.png", "illustrations/../../secret.png", "illustrations/n4_reward.svg"):
        with pytest.raises(KeyError):
            read_asset(path, name)
    with pytest.raises(ValueError):
        verify_archive(b"wrong archive", BODY)


def test_lifeos_brochure_access(client, monkeypatch, tmp_path):
    from app import app as portal
    import app as app_module
    path = tmp_path / "archive.zip"
    make_archive(path)
    monkeypatch.setattr(app_module, "archive_path", lambda _: path)
    monkeypatch.setitem(portal.config, "LIFEOS_USERNAME", "lifeos-test")
    monkeypatch.setitem(portal.config, "LIFEOS_PASSWORD", "test-only-password")
    with portal.app_context():
        old = LifeOSMaterial.query.filter_by(source_url=SOURCE).first()
        assert old is None, "test must run against isolated test database"
        item = LifeOSMaterial(stream="science-neuro", title="Test brochure", source_url=SOURCE, body=BODY)
        db.session.add(item)
        db.session.commit()
        item_id = item.id
    try:
        route = f"/directions/life-os/dis/material/{item_id}/"
        auth = ("lifeos-test", "test-only-password")
        assert client.get(route).status_code == 401
        assert client.get(route+"assets/illustrations/n4_reward.png").status_code == 401
        assert client.get(route+"assets/neurobiology_chapter.pdf").status_code == 401
        page = client.get(route, auth=auth)
        assert page.status_code == 200
        assert b"<table>" in page.data and b"illustrations/n4_reward.png" in page.data
        assert b"&lt;script&gt;" in page.data
        assert "no-store" in page.headers["Cache-Control"]
        response = client.get(route+"assets/illustrations/n4_reward.png", auth=auth)
        assert response.status_code == 200 and response.data == PNG
        assert response.mimetype == "image/png"
        assert "no-store" in response.headers["Cache-Control"]
        pdf = client.get(route+"assets/neurobiology_chapter.pdf", auth=auth)
        assert pdf.status_code == 200 and pdf.mimetype == "application/pdf"
        assert client.get(route+"assets/README.md", auth=auth).status_code == 404
        assert client.get(route+"assets/illustrations/n4_reward.svg", auth=auth).status_code == 404
    finally:
        with portal.app_context():
            db.session.delete(db.session.get(LifeOSMaterial, item_id))
            db.session.commit()
