"""Contract checks for the 11 case and demo pages shipped together."""

from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from cases import ZEROCODER_CASE_SLUGS, get_case

ROOT = Path(__file__).resolve().parents[1]
ASSET_TYPES = {"img": "src", "source": "src", "track": "src"}


class CaseDocument(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.assets = set()
        self.links = []
        self.ids = set()
        self.feed(html)

    def handle_starttag(self, tag, pairs):
        attrs = dict(pairs)
        if "id" in attrs:
            self.ids.add(attrs["id"])
        if tag in ASSET_TYPES and attrs.get(ASSET_TYPES[tag]):
            self.assets.add(urlsplit(attrs[ASSET_TYPES[tag]]).path)
        if tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])


@pytest.mark.parametrize("slug", ZEROCODER_CASE_SLUGS)
def test_showcase_links_video_subtitles_and_gallery(
    client, slug,
):
    case = get_case(slug)
    result = client.get(f"/cases/{slug}/")
    assert result.status_code == 200
    html = result.get_data(as_text=True)
    parsed = CaseDocument(html)
    assert "Открыть демо" in html
    assert "Смотреть видео" in html
    assert "Обсудить проект" in html
    assert "#portfolio-video" in parsed.links
    assert "portfolio-video" in parsed.ids
    assert "github.com" not in html
    demo_link, = [
        link for link in parsed.links[:20] if urlsplit(link).path.startswith("/demos/")
    ][:1]
    result = client.get(urlsplit(demo_link).path)
    assert result.status_code == 200
    assert b"github.com" not in result.data

    assert len(case["gallery"]) == 3
    images = [f"/static/images/{case['image']}"]
    images.extend(f"/static/images/{name}" for name, _ in case["gallery"])
    assets = [
        *images,
        f"/static/video/{case['showcase_video']}",
        f"/static/subtitles/{case['showcase_captions']}",
    ]
    for asset in assets:
        assert asset in parsed.assets
        assert (ROOT / asset.removeprefix("/")).stat().st_size > 100
        assert client.head(asset).status_code == 200
    assert (ROOT / assets[-1].removeprefix("/")).read_text().startswith("WEBVTT")


@pytest.mark.parametrize("path", ["/demos/elan-landing/", "/demos/force-team/"])
def test_booking_demo_has_no_submission_form(client, path):
    result = client.get(path)
    assert result.status_code == 200
    html = result.get_data(as_text=True)
    assert "data-portfolio-booking" in html and "data-demo-confirm" in html
    assert "Без отправки, записи и сохранения данных." in html
    assert "<form" not in html
