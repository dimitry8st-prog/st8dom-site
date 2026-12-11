"""Public feature on monoamine transporters. The guide stays private."""

from app import app
from editorial import ensure_editorial_seed
from models import Article


SLUG = "antidepressanty-pod-mikroskopom"
PAGE = f"/materials/{SLUG}/"
IMAGE = "/static/images/dis-sert-transport.png"
MANUAL = "/directions/life-os/dis/material/1492/"


def test_sert_article_publication(client):
    with app.app_context():
        ensure_editorial_seed()
        article = Article.query.filter_by(slug=SLUG).one()
        assert article.is_public and article.is_medical
        assert not article.publication_errors()
        assert article.rubric.slug == "mental-health-depression"
        assert len(article.sources) == 6
        assert len({item.url for item in article.sources}) == 6
        assert article.published_at.date().isoformat() == "2026-12-12"
    response = client.get(PAGE)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert html.count("<h1>Антидепрессанты под микроскопом</h1>") == 1
    assert html.count("<table>") == 2
    assert all(f"<h2>{n}. " in html for n in range(1, 9))
    assert "Зачитался." in html and "— А что вы читали?" in html
    assert "69 раз" in html and "535 пациентам" in html
    assert "10.1038/s41467-026-79777-y" in html
    assert "Принятая рукопись (PDF)" in html
    assert "доступа к пособию требуется вход в Life-OS" in html
    assert MANUAL + "#section-2-3" in html and MANUAL + "assets/" not in html
    assert html.count(f'src="{IMAGE}"') == 1
    assert "sandbox:" not in html and "**" not in html
    assert client.get(IMAGE).mimetype == "image/png"
    assert client.get(MANUAL).status_code == 401
    for path in ("/directions/medicine/mental-health/",
                 "/materials/?section=medicine&rubric=mental-health-depression", "/sitemap.xml"):
        result = client.get(path)
        assert result.status_code == 200
        assert PAGE.encode() in result.data
