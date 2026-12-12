"""Public portfolio demos must be reachable and clearly separated from working services."""
from io import BytesIO
from zipfile import ZipFile

import pytest
from pypdf import PdfReader

from project_demos import get_demo

PORTFOLIO = (
    "legalbot", "faq-assistant", "telegram-bot", "autosfera-ai", "kpi-pulse",
    "rag-chromadb-cache", "multimodal-ai-assistant", "telegram-rag-bot",
)


@pytest.mark.parametrize("slug", PORTFOLIO)
def test_safe_demo_reachable(client, slug):
    demo = get_demo(slug)
    response = client.get(demo["url"])
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Рабочие сервисы не вызываются" in html
    assert "data-demo-run" in html and "data-demo-reset" in html
    assert "id=\"example\"" in html
    assert "type=\"file\"" not in html
    assert "Смотреть репозиторий" not in html
    assert "github.com/dimitry8st-prog/" not in html


def test_kpi_has_accessible_period_table_and_chart(client):
    html = client.get("/demos/kpi-pulse/").get_data(as_text=True)
    assert "синтетические данные" in html
    assert html.count("<meter ") == 3
    assert html.count("data-kpi-panel=") == 3
    assert "8,0 %" in html
    assert "<caption>Сводка" in html


def test_legal_fixtures_are_synthetic_and_downloadable(client):
    pdf = client.get("/static/demos/legalbot/sample-decision.pdf")
    assert pdf.status_code == 200
    text = PdfReader(BytesIO(pdf.data)).pages[0].extract_text()
    assert "СИНТЕТИЧЕСКИЙ ДОКУМЕНТ" in text
    assert "50 000 ₽" in text

    docx = client.get("/static/demos/legalbot/sample-draft.docx")
    assert docx.status_code == 200
    with ZipFile(BytesIO(docx.data)) as archive:
        xml = archive.read("word/document.xml").decode()
    assert "НЕ ДЛЯ ПОДАЧИ В СУД" in xml
    assert get_demo("legalbot")["examples"][0]["fixture"] is True
    assert not get_demo("legalbot")["examples"][1].get("fixture")
