(function () {
  'use strict';
  const root = document.querySelector('[data-project-demo]');
  const data = document.getElementById('demo-examples');
  if (!root || !data) return;
  const examples = JSON.parse(data.textContent);
  const select = root.querySelector('[data-demo-select]');
  const input = root.querySelector('[data-demo-input]');
  const result = root.querySelector('[data-demo-result]');
  const output = root.querySelector('[data-demo-output]');
  const placeholder = root.querySelector('[data-demo-placeholder]');
  const status = root.querySelector('[data-demo-status]');
  const trail = root.querySelector('[data-demo-trail]');
  const source = root.querySelector('[data-demo-source]');
  const sourceTitle = root.querySelector('[data-demo-source-title]');
  const sourceQuote = root.querySelector('[data-demo-source-quote]');
  const fixture = root.querySelector('[data-demo-fixture]');

  function updateDetails(example) {
    if (trail) {
      trail.textContent = example?.trail || '';
      trail.hidden = !example?.trail;
    }
    if (source && sourceTitle && sourceQuote) {
      source.open = false;
      source.hidden = !example?.source;
      sourceTitle.textContent = example?.source?.[0] || '';
      sourceQuote.textContent = example?.source?.[1] || '';
    }
    if (fixture) fixture.hidden = !example?.fixture;
  }
  function current() { return examples[Number(select.value)] || examples[0]; }
  function reset() {
    input.textContent = current().input;
    output.textContent = '';
    result.hidden = true;
    updateDetails(null);
    placeholder.hidden = false;
    status.textContent = 'Выбран пример: ' + current().label;
  }
  select.addEventListener('change', reset);
  root.querySelector('[data-demo-reset]').addEventListener('click', reset);
  root.querySelector('[data-demo-run]').addEventListener('click', function () {
    output.textContent = current().result;
    updateDetails(current());
    result.hidden = false;
    placeholder.hidden = true;
    status.textContent = 'Учебный результат показан. Рабочие сервисы не вызывались.';
  });
  const queryInput = root.querySelector('[data-demo-doc-input]');
  if (queryInput) {
    const documents = JSON.parse(document.getElementById('demo-documents').textContent);
    const cached = new Map();
    const found = root.querySelector('[data-demo-doc-result]');
    const searchStatus = root.querySelector('[data-demo-doc-status]');
    const answer = root.querySelector('[data-demo-doc-answer]');
    const title = root.querySelector('[data-demo-doc-title]');
    const quote = root.querySelector('[data-demo-doc-quote]');
    function findDocument() {
      const normalized = queryInput.value.toLowerCase().replace(/ё/g, 'е').replace(/[^а-яa-z0-9]+/g, ' ').trim();
      found.hidden = true;
      if (!normalized) {
        searchStatus.textContent = 'Введите вопрос.';
        return;
      }
      const searchWords = normalized.split(' ');
      const matchedTerm = term => searchWords.some(word => word.startsWith(term));
      // Cache synthetic corpus term IDs only, never the entered question.
      const key = documents.flatMap(item => item.terms).filter(matchedTerm).join('|');
      const repeated = cached.has(key);
      const hits = item => item.terms.filter(matchedTerm).length;
      const ranked = repeated ? cached.get(key) : documents.map(item => [hits(item), item]).filter(pair => pair[0] > 0).sort((a, b) => b[0] - a[0]);
      const match = ranked[0]?.[1];
      if (!repeated) {
        if (cached.size >= 12) cached.delete(cached.keys().next().value);
        cached.set(key, ranked);
      }
      if (!match) {
        searchStatus.textContent = 'Совпадений нет. Без источника ответ не составляется.';
        return;
      }
      if (ranked[1]?.[0] === ranked[0][0]) {
        searchStatus.textContent = 'Уточните один вопрос: о возврате или о графике выдачи.';
        return;
      }
      answer.textContent = match.answer;
      title.textContent = match.label;
      quote.textContent = match.quote;
      searchStatus.textContent = repeated ? 'Найдено в кеше этой вкладки.' : 'Найден подходящий учебный фрагмент.';
      found.hidden = false;
    }
    root.querySelector('[data-demo-doc-run]').addEventListener('click', findDocument);
    queryInput.addEventListener('keydown', function (event) {
      if (event.key === 'Enter') { event.preventDefault(); findDocument(); }
    });
  }
  const periodSelect = document.getElementById('kpi-period');
  if (periodSelect && typeof periodSelect.addEventListener === 'function') {
    const dashboard = document.querySelector('[data-kpi-dashboard]');
    const panels = dashboard.querySelectorAll('[data-kpi-panel]');
    const periodStatus = dashboard.querySelector('[data-kpi-status]');
    function renderPeriod() {
      panels.forEach(panel => { panel.hidden = panel.dataset.kpiPanel !== periodSelect.value; });
      periodStatus.textContent = 'Период: ' + periodSelect.options[periodSelect.selectedIndex].text;
    }
    periodSelect.addEventListener('change', renderPeriod);
    renderPeriod();
  }
})();
