// Regression: trend loading must not depend on the day's stock list or its filters.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('web/app.js', 'utf8');
const elements = new Map();
const element = id => {
  if (!elements.has(id)) elements.set(id, {value: '', classList: {toggle() {}},
    setAttribute(key, value) {this[key] = value;}, querySelectorAll: () => [], querySelector: () => null});
  return elements.get(id);
};
const pending = [];
const state = {tab: 'date', dateDetail: 'flow', grouping: 'industry'};
const context = vm.createContext({state, $: element, document: {querySelectorAll: () => []},
  getDateQuery: () => '', updateIndustryNavigation() {},
  request: url => new Promise((resolve, reject) => pending.push({url, resolve, reject})),
  emptyHTML: title => title, loadingHTML: () => 'loading'});
vm.runInContext(source.slice(source.indexOf('function escapeHTML'), source.indexOf('function debounce')), context);
vm.runInContext(source.slice(source.indexOf('function currentDateDown()'), source.indexOf('function updateIndustryNavigation()')), context);
vm.runInContext(source.slice(source.indexOf('function stockTags('), source.indexOf('function renderTagEditor(')), context);
const area = element('date-table-area');
const sample = date => ({date, days: [date], regions: [{name: '上海', counts: [3], heights: [2], hot: [[]]}], archive_complete: true});
(async () => {
  element('trade-date').value = '2026-12-04';
  context.renderDateDetails();
  assert.match(area.innerHTML, /regional-flow/, 'funds tab works before any stock-list data exists');
  assert.equal(element('date-layout-picker').hidden, true, 'stock layouts do not apply to funds trends');
  assert.equal(area['aria-busy'], 'true');
  context.renderDateDetails();
  assert.equal(pending.length, 1, 'repeated renders reuse an in-flight insights request');
  pending[0].resolve(sample('2026-12-04'));
  await new Promise(resolve => setImmediate(resolve));
  assert.match(area.innerHTML, /覆盖 1 个省级地区/);
  assert.match(area.innerHTML, /地域最高连板数/);
  assert.equal(area['aria-busy'], 'false');
  assert.doesNotMatch(area.innerHTML, /daily-ladder-filters|industry-stock/);

  element('trade-date').value = '2026-12-07';
  context.renderDateDetails();
  assert.doesNotMatch(area.innerHTML, /上海/, 'changing dates never displays the previous date’s chart');
  pending[1].reject(new Error('offline'));
  await new Promise(resolve => setImmediate(resolve));
  assert.match(area.innerHTML, /暂时无法读取/);
  assert.match(area.innerHTML, /data-flow-retry/, 'failed trends offer an explicit retry');
  assert.equal(area['aria-busy'], 'false');

  element('trade-date').value = '';
  context.renderDateDetails();
  assert.match(area.innerHTML, /请选择查询日期/);
  assert.equal(pending.length, 2, 'an empty date does not start a request');

  element('trade-date').value = '2026-12-08';
  context.renderDateDetails();
  element('trade-date').value = '2026-12-09';
  context.renderDateDetails();
  pending[3].resolve(sample('2026-12-09'));
  await new Promise(resolve => setImmediate(resolve));
  pending[2].resolve(sample('2026-12-08'));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(state.limitUpInsights.date, '2026-12-09', 'late responses cannot replace the selected day');
  assert.match(area.innerHTML, /12-09/);
  console.log('Independent funds tab: loading, date changes, deduplication, failures and stale responses passed.');
})().catch(error => {console.error(error); process.exitCode = 1;});
