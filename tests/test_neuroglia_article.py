from app import app
from editorial import ensure_editorial_seed
from models import Article

SLUG = "mielin-amiloid-i-tayny-neyrodegeneratsii"
URL = f"/materials/{SLUG}/"

def test_neuroglia_article(client):
    with app.app_context():
        ensure_editorial_seed()
        ensure_editorial_seed()
        article = Article.query.filter_by(slug=SLUG).one()
        assert article.is_public and article.is_medical
        assert not article.publication_errors()
        assert len(article.sources) == 2
    response = client.get(URL)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    for value in ("10.1038/s41586-026-11415-5", "10.1038/s41586-026-11362-1", "доклинических", "dis-myelin-fgf.svg", "dis-microglia-sting.svg"):
        assert value in html
    for name in ("dis-myelin-fgf.svg", "dis-microglia-sting.svg"):
        assert client.get("/static/images/" + name).status_code == 200
    for name in ("dis-neuroglia-cover.webp", "dis-neuroglia-myelin.webp"):
        assert name in html
        img = client.get("/static/images/" + name)
        assert img.status_code == 200 and img.mimetype == "image/webp"
        assert img.data[:4] == b"RIFF" and img.data[8:12] == b"WEBP"
    assert "художественная 3D-визуализация" in html
    assert URL.encode() in client.get("/sitemap.xml").data
