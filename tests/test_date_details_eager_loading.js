const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const requests = [];
const elements = new Map();
const element = id => {
  if (!elements.has(id)) elements.set(id, {
    value: id === "trade-date" ? "2026-12-11" : "",
    textContent: "", innerHTML: "", title: "", hidden: false,
    disabled: false, classList: {toggle() {}},
    setAttribute() {}, querySelector() { return null; },
  });
  return elements.get(id);
};
const context = vm.createContext({
  state: {tab: "date", dateDetail: "up", requests: {}, meta: {dates: [], capabilities: {limit_down: true}}},
  $: element,
  URLSearchParams,
  setView() {}, loadShareholderAlerts() {}, clearError() {}, setStats() {},
  updateDateNavigation() {}, updateURL() {},
  preloadDateStockCharts(day, rows) { requests.push(`charts:${day}:${rows.length}`); },
  loadDateDown(query) { requests.push("down"); },
  loadRegionalLeaders() { requests.push("region"); },
  loadDateBroken(query) { requests.push(`broken:${query}`); },
  loadDateAuctionOnePrice(day) { requests.push(`auction:${day}`); },
  renderDateDetails() {},
  requestDateWithNotes() { requests.push("up"); return Promise.resolve(null); },
  getDateQuery: () => "date=2026-12-11",
  loadingHTML: () => "正在加载",
  renderHistoricalSimilarity() {}, renderDateLeaders() {},
});

const detailStart = source.indexOf("function loadSelectedDateDetail()");
const detailEnd = source.indexOf("async function loadDateAuctionOnePrice", detailStart);
vm.runInContext(source.slice(detailStart, detailEnd), context);
const dateStart = source.indexOf("async function loadDate(");
const dateEnd = source.indexOf("function applySavedTierNote", dateStart);
vm.runInContext(source.slice(dateStart, dateEnd), context);

(async () => {
  for (const detail of ["up", "down", "region", "flow", "broken", "auction-one-price"]) {
    requests.length = 0;
    context.state.dateDetail = detail;
    await context.loadDate();
    assert.deepEqual(requests, [
      "charts:2026-12-11:0", "down", "region", "broken:date=2026-12-11", "auction:2026-12-11", "up",
    ], `selecting a date loads every data group when ${detail} is active`);
  }
  console.log("Selecting a date starts all five daily data requests regardless of the active detail tab.");
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
