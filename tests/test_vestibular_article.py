"""Нейрореабилитация: публикация одобренной статьи, первоисточники и каталог."""
from app import app
from editorial import ensure_editorial_seed
from models import Article

SLUG="mozg-zanovo-uchitsya-derzhat-ravnovesie"
URL=f"/materials/{SLUG}/"

def test_vestibular_article_publication(client):
    with app.app_context():
        ensure_editorial_seed()
        ensure_editorial_seed()
        article=Article.query.filter_by(slug=SLUG).one()
        assert article.is_public and article.is_medical
        assert article.rubric.slug == "neurology-neurosurgery-neurology-rehabilitation"
        assert not article.publication_errors()
        assert len(article.sources)==6
        assert len(set(s.url for s in article.sources))==6
        assert article.published_at.date().isoformat()=="2026-12-12"
    response=client.get(URL)
    assert response.status_code==200
    html=response.get_data(as_text=True)
    assert "<h1>Мозг заново учится держать равновесие</h1>" in html
    assert "12 человек" in html and "контрольной группы не было" in html
    assert "10.1038/s41598-026-83326-4" in html
    assert "На этот раз — чтобы поболтать." in html
    assert "sandbox:" not in html
    for path in ("/materials/?section=medicine&rubric=neurology-neurosurgery-neurology-rehabilitation", "/sitemap.xml"):
        resp=client.get(path)
        assert resp.status_code==200
        assert URL.encode() in resp.data
