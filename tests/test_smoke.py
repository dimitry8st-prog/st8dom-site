"""Дымовые проверки маршрутов, формы и админки."""

from app import app
from extensions import db
from models import Inquiry


def test_home_ok(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Обсудить задачу".encode("utf-8") in response.data
    assert "Выбрать направление".encode("utf-8") in response.data
    assert "Медицина, AI и будущее человека".encode("utf-8") in response.data
    assert "Дмитрий Степанов".encode("utf-8") in response.data
    assert b'id="about"' not in response.data
    assert b'class="about-block author-profile' not in response.data
    assert b'class="author-details"' not in response.data
    assert b'href="/about/"' in response.data
    assert 'Об авторе</a>'.encode("utf-8") in response.data
    assert "Начинал профессиональную деятельность в нейрохирургии".encode("utf-8") not in response.data
    assert "от 15 000".encode("utf-8") in response.data
    assert "от 180 000".encode("utf-8") in response.data
    assert b"dis-mascot-orange.jpg" in response.data
    assert b"t.me/Dmitryprompt" not in response.data
    assert b"/telegram/" in response.data
    assert "Telegram-бот готовится".encode("utf-8") in response.data
    assert b'id="chat-launcher"' in response.data


def test_author_has_dedicated_page(client):
    page = client.get("/about/")
    assert page.status_code == 200
    assert '<h1 id="author-title">Дмитрий Степанов</h1>'.encode("utf-8") in page.data
    assert b'class="hero author-hero"' in page.data
    assert b'class="direction-hero__visual author-hero__visual"' in page.data
    assert b'class="author-photo"' not in page.data
    assert page.data.count(b'/static/images/avatar.jpg') == 1
    assert page.data.index(b'class="author-hero__copy"') < page.data.index(b'class="direction-hero__visual author-hero__visual"')
    assert b'/static/css/about-author.css' in page.data
    assert client.get("/static/css/about-author.css").status_code == 200
    assert "Начинал профессиональную деятельность в нейрохирургии".encode("utf-8") in page.data
    assert "юридическое и экономическое образование".encode("utf-8") in page.data
    assert "29 лет клинического опыта".encode("utf-8") in page.data
    assert "Действующая аккредитация по специальности «Неврология»".encode("utf-8") in page.data
    assert "21 июля 2030 года".encode("utf-8") in page.data
    assert "В настоящее время продолжаю профессиональную деятельность в качестве врача-невролога".encode("utf-8") in page.data
    assert "Врач-невролог · AI-разработчик · промпт-инженер · автор портала".encode("utf-8") in page.data
    assert "Избранные проекты".encode("utf-8") in page.data
    assert b'/static/images/avatar.jpg' in page.data
    assert b'href="/about/" aria-current="page"' in page.data
    assert "12 месяцев".encode("utf-8") not in page.data
    assert "бесплатного исправления ошибок".encode("utf-8") not in page.data
    assert client.get("/static/images/avatar.jpg").status_code == 200
    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert b"/about/</loc>" in sitemap.data


def test_public_contact_emails(client):
    addresses = (
        "stepanovda@bk.ru",
        "dimitry8st@gmail.com",
        "dimitry.analytix@gmail.com",
    )
    for route in ("/", "/contact/", "/about/"):
        page = client.get(route)
        assert page.status_code == 200
        for address in addresses:
            assert f'href="mailto:{address}"'.encode() in page.data
            assert address.encode() in page.data


def test_security_headers_are_present(client):
    response = client.get("/")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert "camera=()" in response.headers["Permissions-Policy"]

    admin = client.get("/admin/login/")
    assert admin.headers["Cache-Control"] == "no-store"


def test_cases_and_details(client):
    listing = client.get("/cases/")
    assert listing.status_code == 200
    slugs = [
        "knightcat-content-factory",
        "autosfera-ai",
        "vitalis-medical-ai",
        "healthy-store",
        "dis-reputatsiya-360",
        "legalbot",
        "docpulse",
        "ai-nastavnik-360",
        "dis-analyst-360",
        "faq-assistant",
        "telegram-bot",
        "online-store-ops",
        "crm-automation",
        "elan",
        "corporate-site",
        "ai-support",
        "redcat-ai",
        "meeting-360",
        "lingua-360",
        "onboardflow-ai",
    ]
    for slug in slugs:
        page = client.get(f"/cases/{slug}/")
        assert page.status_code == 200, slug
        if slug != "knightcat-content-factory":
            assert "Открыть репозиторий".encode("utf-8") not in page.data
            assert b'data-track="github_click"' not in page.data

    knightcat = client.get("/cases/knightcat-content-factory/")
    assert b"knightcat-content-factory-16x9.mp4" in knightcat.data
    assert b"knightcat-content-factory-poster.jpg" in knightcat.data
    assert b"knightcat-content-factory-ru.vtt" in knightcat.data
    assert "демо / прототип".encode("utf-8") in knightcat.data
    assert "решение человеку".encode("utf-8") in knightcat.data

    autosfera = client.get("/cases/autosfera-ai/")
    assert b"github.com" not in autosfera.data
    assert "18 зарегистрированных skills".encode("utf-8") in autosfera.data
    assert "контролируемая beta".encode("utf-8") in autosfera.data

    vitalis = client.get("/cases/vitalis-medical-ai/")
    assert b"Vitalis-Medical-AI" in vitalis.data
    assert b"vitalis-medical-ai.mp4" in vitalis.data
    assert b"Vitalis-Medical-AI-FL.png" in vitalis.data
    assert "не медицинское изделие".encode("utf-8") in vitalis.data

    healthy_store = client.get("/cases/healthy-store/")
    assert b"github.com" not in healthy_store.data
    assert "концепция / техническое задание".encode("utf-8") in healthy_store.data
    assert b"case-healthy-store.webp" in healthy_store.data
    assert b"biobalance-promo-16x9.mp4" in healthy_store.data
    assert b"biobalance-promo-poster.webp" in healthy_store.data
    assert b"biobalance-promo-ru.vtt" in healthy_store.data
    assert b'preload="metadata"' in healthy_store.data
    assert b"portfolio/autosfera-ai/cover.webp" in autosfera.data
    assert b"autosfera-ai-showcase-v2.mp4" in autosfera.data
    assert b"autosfera-ai-showcase-v2-poster.jpg" in autosfera.data

    reputatsiya = client.get("/cases/dis-reputatsiya-360/")
    assert b"github.com" not in reputatsiya.data
    assert b"dis-reputatsiya-360-16x9.mp4" in reputatsiya.data
    assert "не служба репутации".encode("utf-8") in reputatsiya.data

    legalbot = client.get("/cases/legalbot/")
    assert b"github.com" not in legalbot.data
    assert b"legalbot-demo.mp4" in legalbot.data
    assert "не замена юриста".encode("utf-8") in legalbot.data

    docpulse = client.get("/cases/docpulse/")
    assert b"DocPulse" in docpulse.data
    assert b"docpulse-demo.mp4" in docpulse.data
    assert "не замена врача".encode("utf-8") in docpulse.data

    mentor = client.get("/cases/ai-nastavnik-360/")
    assert b"github.com" not in mentor.data
    assert b"ai-nastavnik-360-16x9.mp4" in mentor.data
    assert b"ai-nastavnik-360-ru.vtt" in mentor.data
    assert "кадровые решения".encode("utf-8") in mentor.data

    analyst = client.get("/cases/dis-analyst-360/")
    assert b"github.com" not in analyst.data
    assert b"dis-analyst-360-16x9.mp4" in analyst.data
    assert b"dis-analyst-360-ru.vtt" in analyst.data
    assert "не облачная BI".encode("utf-8") in analyst.data

    faq = client.get("/cases/faq-assistant/")
    assert faq.status_code == 200
    assert b"github.com" not in faq.data
    assert "Обсудить проект".encode("utf-8") in faq.data
    assert b"faq-assistant-concept-ru.mp4" in faq.data
    assert "Текстовая расшифровка ролика".encode("utf-8") in faq.data
    assert b"faq-assistant-poster.webp" in faq.data
    assert b"faq-assistant-ru.vtt" in faq.data
    assert b"faq-assistant-vo.mp3" in faq.data
    assert 'aria-label="Воспроизвести ролик"'.encode("utf-8") in faq.data
    assert b'preload="none"' in faq.data
    assert b"faq-assistant-demo.mp4" not in faq.data
    assert b"autoplay" not in faq.data.lower()


def test_portal_directions(client, monkeypatch):
    monkeypatch.setitem(app.config, "LIFEOS_USERNAME", "lifeos-test")
    monkeypatch.setitem(app.config, "LIFEOS_PASSWORD", "test-only-password")
    expected = {
        "medicine": "Медицина",
        "ai": "AI на практике",
        "longevity": "Долголетие и будущее человека",
        "life-os": "Life-OS",
    }
    for slug, title in expected.items():
        auth = ("lifeos-test", "test-only-password") if slug == "life-os" else None
        page = client.get(f"/directions/{slug}/", auth=auth)
        assert page.status_code == 200, slug
        assert title.encode("utf-8") in page.data
        assert "Как проверяются материалы".encode("utf-8") in page.data

    assert client.get("/directions/unknown/").status_code == 404


def test_library_catalog_is_online_only(client):
    page = client.get("/library/")
    assert page.status_code == 200
    assert "Библиотека ДИС".encode("utf-8") in page.data
    assert "19 уникальных материалов".encode("utf-8") in page.data
    for title in [
        "Медицина",
        "AI и архитектура",
        "Бизнес и продажи",
        "Право и безопасность",
        "Бренд и контент",
        "Командная работа",
    ]:
        assert title.encode("utf-8") in page.data
    assert page.data.count(b'class="library-card"') == 19
    assert b"/static/downloads/ai-law-brand-protection.docx" not in page.data
    assert "Скачать DOCX".encode("utf-8") not in page.data
    assert b"/library/ai-law-brand-protection/" in page.data
    assert "Читать онлайн".encode("utf-8") in page.data
    assert b"/library/ai-audit-pilot/" in page.data
    assert b"/editorial-workshop/" in page.data
    assert "Редакционная мастерская".encode("utf-8") in page.data

    filtered = client.get("/library/?category=law-safety")
    assert filtered.status_code == 200
    assert filtered.data.count(b'class="library-card"') == 1
    assert "Искусственный интеллект в правовом поле".encode("utf-8") in filtered.data

    download = client.get("/static/downloads/ai-law-brand-protection.docx")
    assert download.status_code == 404

    reader = client.get("/library/ai-law-brand-protection/")
    assert reader.status_code == 200
    assert "Искусственный интеллект в правовом поле".encode("utf-8") in reader.data
    assert "Как пользоваться брошюрой".encode("utf-8") in reader.data
    assert "Скачать DOCX".encode("utf-8") not in reader.data

    audit_reader = client.get("/library/ai-audit-pilot/")
    assert audit_reader.status_code == 200
    assert "Дорожная карта пилота".encode("utf-8") in audit_reader.data
    assert "Экономическая модель".encode("utf-8") in audit_reader.data
    assert client.get("/static/downloads/ai-audit-pilot.docx").status_code == 404
    assert client.get("/library/not-found/").status_code == 404


def test_library_downloads_can_only_be_enabled_explicitly(client):
    original = app.config["LIBRARY_DOWNLOADS_ENABLED"]
    try:
        app.config["LIBRARY_DOWNLOADS_ENABLED"] = True
        page = client.get("/library/")
        assert "Скачать DOCX".encode("utf-8") in page.data
        download = client.get("/static/downloads/ai-law-brand-protection.docx")
        assert download.status_code == 200
        assert download.data.startswith(b"PK")
    finally:
        app.config["LIBRARY_DOWNLOADS_ENABLED"] = original


def test_editorial_workshop_is_public_and_source_grounded(client):
    page = client.get("/editorial-workshop/")
    assert page.status_code == 200
    assert "Редакционная мастерская".encode("utf-8") in page.data
    assert "Ботулинический токсин при орофациальной боли".encode("utf-8") in page.data
    assert b"10.1080/08869634.2026.2669199" in page.data
    assert "Антидепрессанты в общей клинической практике".encode("utf-8") in page.data
    assert b"https://school-headachedr.ru/kniga" in page.data
    assert "Источник на разборе".encode("utf-8") in page.data
    assert "Опубликовано".encode("utf-8") in page.data
    assert b"/materials/botulinoterapiya-pri-litsevoy-boli/" in page.data
    assert b"dis-mascot-orange.jpg" in page.data

    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert b"/editorial-workshop/" in sitemap.data


def test_life_os_and_library_use_distinct_names(client, monkeypatch):
    monkeypatch.setitem(app.config, "LIFEOS_USERNAME", "lifeos-test")
    monkeypatch.setitem(app.config, "LIFEOS_PASSWORD", "test-only-password")
    life_os = client.get("/directions/life-os/", auth=("lifeos-test", "test-only-password"))
    assert life_os.status_code == 200
    assert "База знаний Life-OS".encode("utf-8") in life_os.data
    assert "Библиотека знаний".encode("utf-8") not in life_os.data
    assert "Один материал".encode("utf-8") not in life_os.data
    assert "Методички по теме".encode("utf-8") not in life_os.data
    library = client.get("/library/")
    for slug in ("digital-solutions-sales-n8n-websites", "ai-solution-architecture", "ai-model-evaluation", "ai-learning-tool"):
        assert f'/library/{slug}/'.encode() in library.data
        assert client.get(f'/library/{slug}/').status_code == 200

    home = client.get("/")
    assert b'id="library"' in home.data
    assert "Все 17 материалов".encode("utf-8") in home.data


def test_life_os_requires_correct_password(client, monkeypatch):
    monkeypatch.setitem(app.config, "LIFEOS_USERNAME", "lifeos-test")
    monkeypatch.setitem(app.config, "LIFEOS_PASSWORD", "test-only-password")
    for path in ("/directions/life-os/", "/directions/life-os/knowledge-base/"):
        assert client.get(path).status_code == 401
        denied = client.get(path, auth=("lifeos-test", "wrong-password"))
        assert denied.status_code == 401
        assert denied.headers["Cache-Control"] == "no-store"
    assert client.get("/directions/life-os/", auth=("lifeos-test", "test-only-password")).status_code == 200


def test_selected_projects_catalog(client):
    page = client.get("/projects/")
    assert page.status_code == 200
    assert "18 проектов".encode("utf-8") in page.data
    assert page.data.count(b'class="portal-project-card') == 18
    assert b"st8dom-site" not in page.data
    for name in [
        "AutoSfera-AI",
        "Vitalis Medical AI",
        "Life-OS",
        "DIS-Meeting-360",
        "MedBot-AI",
        "SAR-GPT-Analyzer",
        "OnboardFlow-AI",
    ]:
        assert name.encode("utf-8") in page.data
    assert page.data.count(b"project-video-trigger") == 18
    assert b"knightcat-content-factory-16x9.mp4" in page.data
    assert b"autosfera-ai-showcase-v2.mp4" in page.data
    assert b"dis-reputatsiya-360-16x9.mp4" in page.data
    assert b"ai-nastavnik-360-16x9.mp4" in page.data
    assert b"dis-analyst-360-16x9.mp4" in page.data
    assert b"docpulse-demo.mp4" in page.data
    assert b"legalbot-demo.mp4" in page.data
    assert b"biobalance-promo-16x9.mp4" in page.data
    assert b"vitalis-medical-ai.mp4" in page.data
    assert b"elan-promo-16x9.mp4" in page.data
    assert b"Vitalis-Medical-AI-FL.png" in page.data
    html = page.data.decode("utf-8")
    vitalis_start = html.index("<h2>Vitalis Medical AI</h2>")
    vitalis_end = html.index("</article>", vitalis_start)
    vitalis_card = html[vitalis_start:vitalis_end]
    assert vitalis_card.count('class="btn ') == 3
    assert '/demos/vitalis-medical-ai/' in vitalis_card
    assert "Смотреть видео" in vitalis_card
    assert "Подробнее" in vitalis_card
    assert "GitHub" not in vitalis_card
    assert b'id="project-video-modal"' in page.data
    assert b"portfolio_repo_open" not in page.data
    assert "Репозиторий готовится к публикации".encode("utf-8") not in page.data


def test_legal_and_seo(client):
    assert client.get("/offer/").status_code == 200
    assert client.get("/payment-and-refunds/").status_code == 200
    assert client.get("/privacy/").status_code == 200
    assert client.get("/consent/").status_code == 200
    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert b"Sitemap" in robots.data
    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert b"/cases/faq-assistant/" in sitemap.data
    assert b"/cases/ai-nastavnik-360/" in sitemap.data
    assert b"/cases/dis-analyst-360/" in sitemap.data
    assert b"/cases/dis-reputatsiya-360/" in sitemap.data
    assert b"/cases/autosfera-ai/" in sitemap.data
    assert b"/cases/vitalis-medical-ai/" in sitemap.data
    assert b"/cases/healthy-store/" in sitemap.data
    assert b"/projects/" in sitemap.data
    assert b"/directions/medicine/" in sitemap.data
    assert b"/directions/ai/" in sitemap.data
    assert b"/directions/longevity/" in sitemap.data
    assert b"/directions/life-os/" in sitemap.data
    assert b"/offer/" in sitemap.data
    assert b"/payment-and-refunds/" in sitemap.data
    assert client.get("/no-such-page/").status_code == 404


def test_contact_prefills_faq_topic(client):
    page = client.get("/contact/?topic=faq")
    assert page.status_code == 200
    assert 'value="faq" selected'.encode("utf-8") in page.data or b'value="faq"' in page.data


def test_contact_prefills_express_topic(client):
    page = client.get("/contact/?topic=express")
    assert page.status_code == 200
    assert b'value="express"' in page.data


def test_contact_validation_and_save(client):
    from uuid import uuid4

    email = f"ivan-{uuid4().hex}@example.com"
    bad = client.post("/contact/", data={"name": "А"}, follow_redirects=True)
    assert bad.status_code == 200

    ok = client.post(
        "/contact/",
        data={
            "name": "Иван Петров",
            "email": email,
            "phone": "+7 900 000-00-00",
            "topic": "audit",
            "message": "Нужно разобрать процесс поддержки и собрать MVP.",
            "consent": "y",
        },
        follow_redirects=True,
    )
    assert ok.status_code == 200
    assert (
        "Заявка отправлена".encode("utf-8") in ok.data
        or "Заявка сохранена".encode("utf-8") in ok.data
    )
    with app.app_context():
        saved = Inquiry.query.filter_by(email=email).first()
        assert saved is not None
        db.session.delete(saved)
        db.session.commit()


def test_admin_requires_login(client):
    response = client.get("/admin/", follow_redirects=True)
    assert response.status_code == 200
    assert "Панель заявок".encode("utf-8") in response.data
