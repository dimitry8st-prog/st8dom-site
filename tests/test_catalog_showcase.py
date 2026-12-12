from html.parser import HTMLParser
from urllib.parse import urlsplit

from portfolio_showcase import catalog_with_showcases

SEVEN = {"kpi-pulse", "life-os", "meeting-360", "medbot-ai", "lingua-360", "sar-gpt-analyzer", "onboardflow-ai"}


class CatalogHTML(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.cards = []
        self.card = None
        self.feed(html)

    def handle_starttag(self, tag, pairs):
        a = dict(pairs)
        if tag == "article" and "portal-project-card" in a.get("class", ""):
            self.card = []
            self.cards.append(self.card)
        if self.card is not None:
            self.card.append((tag, a))

    def handle_endtag(self, tag):
        if tag == "article":
            self.card = None


def test_catalog_has_18_complete_public_cards(client):
    page = client.get("/projects/")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "github.com" not in html.lower()
    assert "репозитор" not in html.lower()
    parsed = CatalogHTML(html)
    cards = catalog_with_showcases()
    assert len(parsed.cards) == len(cards) == 18
    assert SEVEN <= {c["case_slug"] for c in cards}
    for tags, card in zip(parsed.cards, cards, strict=True):
        assert card["tech"]
        images = [a["src"] for tag, a in tags if tag == "img"]
        assert len(images) == 1
        buttons = [a for tag, a in tags if tag == "button" and a.get("data-video-src")]
        assert len(buttons) == 1, card["case_slug"]
        assert buttons[0].get("data-video-caption-src"), card["case_slug"]
        assert buttons[0].get("data-video-poster")
        urls = [
            images[0], buttons[0]["data-video-src"], buttons[0]["data-video-poster"],
            buttons[0]["data-video-caption-src"],
        ]
        for url in urls:
            assert client.head(urlsplit(url).path).status_code == 200
        details = f"/cases/{card['case_slug']}/"
        demo = urlsplit(card["demo_url"]).path
        links = [urlsplit(a["href"]).path for tag, a in tags if tag == "a"]
        assert details in links and demo in links
        for url in (details, demo):
            answer = client.get(url)
            assert answer.status_code == 200, url
            assert b"github.com" not in answer.data, url
