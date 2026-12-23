const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../web/app.js'), 'utf8');
const elements = new Map();
const element = id => {
  if (!elements.has(id)) elements.set(id, {
    value: '2026-12-11', innerHTML: '', textContent: '',
    setAttribute() {}, querySelector: () => null, querySelectorAll: () => [],
  });
  return elements.get(id);
};

let releaseSupplement;
let supplementStarted = false;
const supplement = new Promise(resolve => { releaseSupplement = resolve; });
const context = vm.createContext({
  URLSearchParams,
  Date,
  setTimeout(callback) { return setTimeout(callback, 0); },
  clearTimeout,
  state: {tab: 'date', grouping: 'industry', requests: {}, meta: {capabilities: {edit_tags: true}}},
  setView() {}, clearError() {}, loadingHTML() { return 'loading'; }, setStats() {},
  updateDateNavigation() {}, updateURL() {}, loadShareholderAlerts() {},
  preloadDateStockCharts() {}, loadSelectedDateDetail() {}, renderDate() {},
  renderDateLeaders() {}, renderDateDetails() {}, updateIndustryNavigation() {},
  getDateQuery: () => new URLSearchParams({date: element('trade-date').value}),
  window: {scrollX: 0, scrollY: 0, scrollTo() {}},
  showError(error) { throw error; },
  request: async (url, channel) => {
    if (channel === 'date') {
      return {
        date: '2026-12-11', data_status: 'ok', rows: [],
        time_coverage: {cached: false, missing: 61},
        daily_leaders: {needs_collection: true},
      };
    }
    if (channel === 'date-times') {
      supplementStarted = true;
      await supplement;
      return {date: '2026-12-11', cached: false};
    }
    return {};
  },
});

context.$ = element;
vm.runInContext(source.slice(source.indexOf('async function loadDate'), source.indexOf('function renderDate')), context);

(async () => {
  const load = context.loadDate();
  const completed = await Promise.race([
    load.then(() => true),
    new Promise(resolve => setTimeout(() => resolve(false), 100)),
  ]);
  assert.equal(completed, true, 'the main date list must not wait for supplemental historical data');
  assert.equal(supplementStarted, true, 'supplemental collection starts in the background');
  releaseSupplement();
  await load;
  console.log('Date list remains responsive while historical supplements load: passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });
