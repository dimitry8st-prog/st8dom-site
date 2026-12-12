"""One isolated synthetic workbench per project, without new server-side action paths."""

import pytest

from project_demos import get_demo

WORKBENCHES = {
    "life-os": ("Собрать заметку", "Найти связанные", "Хранилище Obsidian не подключено"),
    "meeting-360": ("Прочитать расшифровку", "Сверить задачи и сроки", "Ничего не отправлено"),
    "medbot-ai": ("Сверить источник", "Клинический вывод не формируется", "Доказательство: фрагмент"),
    "lingua-360": ("Проверить перевод", "Пройдено: 0 из 2", "Повторить правило"),
    "sar-gpt-analyzer": ("EPSG:32637", "Интенсивность (мощность)", "AI-интерпретация запланирована"),
    "onboardflow-ai": ("День 1", "Неделя 1", "Месяц 1", "Запрос оператору не создаётся"),
}


@pytest.mark.parametrize("slug,markers", WORKBENCHES.items())
def test_workbenches_are_available_with_labeled_limits(client, slug, markers):
    demo = get_demo(slug)
    response = client.get(demo["url"])
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'id="workbench" data-demo-lab' in html
    assert "Практикум · учебный режим" in html
    assert "data-lab-picker" in html
    assert html.count("data-lab-panel=") == len(demo["lab"]["views"])
    assert all(marker in html for marker in markers)
    assert 'type="file"' not in html


def test_kpi_has_two_comparison_inputs_and_no_external_data_requirements(client):
    response = client.get("/demos/kpi-pulse/")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert all(marker in html for marker in (
        "data-kpi-select", "data-kpi-compare", "data-kpi-digest",
        "Базовый период", "Сравнить периоды и получить дайджест",
        "Причины изменений по этой таблице не определяются",
    ))
