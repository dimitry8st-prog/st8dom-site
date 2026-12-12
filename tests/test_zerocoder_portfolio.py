"""Публичные страницы одиннадцати карточек Zerocoder не показывают источник кода."""

from pathlib import Path

from cases import ZEROCODER_CASE_SLUGS, get_all_cases, get_case

ROOT = Path(__file__).resolve().parents[1]
MEDIA = {
    "legalbot": ("video/legalbot-demo.mp4", "video/legalbot-demo-poster.png", "subtitles/legalbot-demo-ru.vtt", "audio/legalbot-demo-voice-only.mp3"),
    "elan": ("video/elan-promo-16x9.mp4", "video/elan-promo-poster.jpg", "subtitles/elan-promo-16x9-ru.vtt", "audio/elan-promo-16x9-voice-only.mp3"),
    "faq-assistant": ("video/faq-assistant-poster.webp", "subtitles/faq-assistant-ru.vtt", "audio/faq-assistant-vo.mp3"),
    "autosfera-ai": ("video/autosfera-ai-showcase-v2.mp4", "video/autosfera-ai-showcase-v2-poster.jpg", "subtitles/autosfera-ai-showcase-v2-ru.vtt", "audio/autosfera-ai-showcase-v2-voice-only.mp3"),
    "corporate-site": ("video/force-team-showcase-v2.mp4", "video/force-team-showcase-v2-poster.jpg", "subtitles/force-team-showcase-v2-ru.vtt", "audio/force-team-showcase-v2-voice-only.mp3"),
    "rag-chromadb-cache": ("images/portfolio/rag-chromadb-cache/cover.webp",),
    "multimodal-ai-assistant": ("images/portfolio/multimodal-ai-assistant/cover.webp",),
    "telegram-rag-bot": ("images/portfolio/telegram-rag-bot/cover.webp",),
    "kpi-pulse": ("images/portfolio/kpi-pulse/cover.webp",),
}
ABSENT = {
    "faq-assistant": ("video/faq-assistant-demo.mp4", "video/faq-assistant-demo-vertical.mp4"),
}


def test_eleven_unique_zerocoder_cases():
    assert len(ZEROCODER_CASE_SLUGS) == 11
    assert len(set(ZEROCODER_CASE_SLUGS)) == 11
    slugs = [case["slug"] for case in get_all_cases()]
    assert len(slugs) == len(set(slugs))
    for slug in ZEROCODER_CASE_SLUGS:
        case = get_case(slug)
        assert case is not None
        assert case["hide_public_sources"] is True
        assert case["repo_url"]
        assert "github.com" not in case["card_summary"]
        assert "репозитор" not in case["verification"].lower()
        assert "github.com" not in case["verification"]


def test_public_case_pages_hide_source_links(client):
    for slug in ZEROCODER_CASE_SLUGS:
        page = client.get(f"/cases/{slug}/")
        assert page.status_code == 200, slug
        html = page.get_data(as_text=True)
        assert "github.com" not in html
        assert "Связанные репозитории" not in html
        assert "репозитор" not in html.lower()
        assert "Обсудить проект" in html
        for relative in MEDIA.get(slug, ()):
            assert (ROOT / "static" / relative).is_file(), relative
            assert relative.split("/", 1)[1] in html or relative.endswith(".mp3")
        for relative in ABSENT.get(slug, ()):
            assert not (ROOT / "static" / relative).is_file()


def test_catalog_hides_repository_line_for_linked_cards(client):
    page = client.get("/projects/")
    html = page.get_data(as_text=True)
    assert "Репозиторий готовится к публикации" not in html
    for name in ("AutoSfera-AI", "KPI-Pulse", "LegalBot-AI", "ÉLAN", "Сайт частного психолога"):
        card = html.split(f"<h2>{name}</h2>", 1)[1].split("</article>", 1)[0]
        assert "Репозиторий готовится к публикации" not in card
        assert "github.com" not in card


def test_kpi_demo_has_no_public_source_link(client):
    page = client.get("/demos/kpi-pulse/")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "github.com" not in html
    assert "репозитор" not in html.lower()
