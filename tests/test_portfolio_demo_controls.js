const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class Element {
  constructor() { this.handlers = {}; this.hidden = false; this.value = '0'; this.dataset = {}; }
  addEventListener(event, callback) { this.handlers[event] = callback; }
  dispatch(event) { this.handlers[event](); }
}
const names = ['select','input','result','output','placeholder','status','reset','run','trail','source','source-title','source-quote','fixture','doc-input','doc-result','doc-status','doc-answer','doc-title','doc-quote','doc-run'];
const controls = Object.fromEntries(names.map(name => [name, new Element()]));
const root = { querySelector: sel => controls[sel.slice(11, -1)] };
const data = { textContent: JSON.stringify([
  { label: 'Readable', input: 'PDF', result: 'Draft', trail: 'Extract → check', source: ['Clause 3', '<img>'], fixture: true },
  { label: 'Unreadable', input: 'Scan', result: 'Unable to draft', trail: 'Extract → stop' },
]) };
const period = new Element();
period.options = [{ text: 'Jan' }, { text: 'Mar' }];
period.selectedIndex = 0;
const panels = ['0', '1'].map(id => Object.assign(new Element(), { dataset: { kpiPanel: id } }));
const periodStatus = new Element();
const dashboard = { querySelector: () => periodStatus, querySelectorAll: () => panels };
const docs = { textContent: JSON.stringify([{ label: '§ 2', quote: 'Local quote', terms: ['верну'], answer: 'Sample return' }]) };
const document = {
  querySelector: selector => selector === '[data-project-demo]' ? root : dashboard,
  getElementById: name => name === 'demo-examples' ? data : name === 'demo-documents' ? docs : period,
};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../static/js/project-demos.js'), 'utf8'), { document });
controls.run.dispatch('click');
assert.equal(controls.trail.textContent, 'Extract → check');
assert.equal(controls['source-title'].textContent, 'Clause 3');
assert.equal(controls['source-quote'].textContent, '<img>');
assert.equal(controls.fixture.hidden, false);
controls.select.value = '1';
controls.select.dispatch('change');
controls.run.dispatch('click');
assert.equal(controls.source.hidden, true);
assert.equal(controls.fixture.hidden, true);
assert.equal(panels[0].hidden, false);
assert.equal(panels[1].hidden, true);
period.value = '1';
period.selectedIndex = 1;
period.dispatch('change');
assert.equal(panels[0].hidden, true);
assert.equal(panels[1].hidden, false);
assert.equal(periodStatus.textContent, 'Период: Mar');
controls['doc-input'].value = 'Как вернуть товар?';
controls['doc-run'].dispatch('click');
assert.equal(controls['doc-result'].hidden, false);
assert.equal(controls['doc-answer'].textContent, 'Sample return');
assert.equal(controls['doc-title'].textContent, '§ 2');
assert.equal(controls['doc-quote'].textContent, 'Local quote');
controls['doc-run'].dispatch('click');
assert.match(controls['doc-status'].textContent, /кеше/);
controls['doc-input'].value = 'Неизвестный вопрос';
controls['doc-run'].dispatch('click');
assert.equal(controls['doc-result'].hidden, true);
assert.match(controls['doc-status'].textContent, /нет/);
console.log('Portfolio demo controls: sources escaped, file condition, scenario reset, KPI filters verified.');
