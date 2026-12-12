from app import app
from models import Article
from editorial import ensure_editorial_seed

SLUG = "gpt-6-3-astra-kogda-ii-dolzhen-ostanovitsya"
URL = f"/materials/{SLUG}/"

def test_astra_stop_article(client):
    with app.app_context():
        ensure_editorial_seed()
        ensure_editorial_seed()
        a = Article.query.filter_by(slug=SLUG).one()
        assert a.is_public and not a.publication_errors()
        assert a.rubric.slug == "innovations-models"
        assert len(a.sources) == 4
    response = client.get(URL)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "17,41%" in html and "29,28%" in html
    assert "исследовательские гипотезы" in html
    assert "dis-stop-control.svg" in html
    assert "dis-brain-inhibitory-control.svg" in html
    assert client.get("/static/images/dis-brain-inhibitory-control.svg").status_code == 200
    assert client.get("/static/images/dis-stop-control.svg").status_code == 200
    assert URL.encode() in client.get("/sitemap.xml").data
