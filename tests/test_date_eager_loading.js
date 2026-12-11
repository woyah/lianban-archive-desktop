const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const start = source.indexOf("function loadSelectedDateDetail()");
const end = source.indexOf("async function loadDateAuctionOnePrice", start);
const requests = [];
const context = vm.createContext({
  state: {dateDetail: "up"},
  $(id) {
    assert.equal(id, "trade-date");
    return {value: "2026-12-11"};
  },
  getDateQuery: () => new URLSearchParams({date: "2026-12-11", exclude_st: "0"}),
  loadRegionalLeaders: () => requests.push("regional"),
  loadDateBroken: query => requests.push(`broken:${query}`),
  loadDateAuctionOnePrice: day => requests.push(`auction:${day}`),
});

vm.runInContext(source.slice(start, end), context);
context.loadSelectedDateDetail();

assert.deepEqual(requests, [
  "regional",
  "broken:date=2026-12-11&exclude_st=0",
  "auction:2026-12-11",
], "selecting a date starts every date-detail data request regardless of the active tab");

async function keepsIndependentAuctionDataWhenTheMainDateRequestFails() {
  const elements = new Map();
  const element = id => {
    if (!elements.has(id)) elements.set(id, {
      value: id === "trade-date" ? "2026-12-11" : "",
      hidden: false,
      innerHTML: "",
      textContent: "",
      title: "",
      classList: {toggle() {}},
      setAttribute() {},
      querySelector() { return null; },
      querySelectorAll() { return []; },
    });
    return elements.get(id);
  };
  const state = {tab: "date", dateDetail: "auction-one-price", requests: {}, meta: {}};
  let detailLoads = 0;
  const view = vm.createContext({
    state,
    URLSearchParams,
    $: element,
    window: {scrollX: 0, scrollY: 0},
    setView() {}, loadShareholderAlerts() {}, clearError() {}, setStats() {},
    renderHistoricalSimilarity() {}, renderDateLeaders() {}, updateDateNavigation() {}, updateURL() {},
    preloadDateStockCharts() {},
    loadSelectedDateDetail() { detailLoads++; element("date-table-area").innerHTML = "竞价一字板记录"; },
    getDateQuery: () => new URLSearchParams({date: "2026-12-11"}),
    loadingHTML: () => "正在加载",
    emptyHTML: title => title,
    showError() {},
    request: async () => { throw new Error("涨停数据暂不可用"); },
  });
  const loadDateStart = source.indexOf("async function loadDate(");
  const loadDateEnd = source.indexOf("function renderHistoricalSimilarity", loadDateStart);
  vm.runInContext(source.slice(loadDateStart, loadDateEnd), view);

  await view.loadDate();
  assert.equal(detailLoads, 1, "selecting a date starts the independent detail requests");
  assert.equal(element("date-table-area").innerHTML, "竞价一字板记录",
    "a failed main date request must leave independently loaded auction data visible");
}

async function preloadsHiddenDetailsWithoutRedrawingTheActivePanel() {
  const selectedDay = "2026-12-11";
  const preloaded = [];
  let renders = 0;
  const brokenData = {date: selectedDay, rows: [{code: "000001", stock_type: "broken"}]};
  const auctionData = {date: selectedDay, status: "complete", rows: [{code: "000002"}]};
  const detailStart = source.indexOf("async function loadDateBroken(");
  const detailEnd = source.indexOf("function localISODate", detailStart);
  const view = vm.createContext({
    state: {tab: "date", dateDetail: "up", dateBroken: null, dateAuctionOnePrice: null},
    $: id => ({value: id === "trade-date" ? selectedDay : ""}),
    numberValue: value => value == null ? "—" : String(value),
    dateAuctionOnePriceCount: data => data?.rows?.length ?? "—",
    getDateQuery: () => new URLSearchParams({date: selectedDay}),
    renderDateDetails() { renders++; },
    preloadDateStockCharts(day, rows) { preloaded.push({day, rows}); },
    loadRegionalLeaders: async () => {},
    request: async url => url.startsWith("/api/date/auction-one-price") ? auctionData : brokenData,
  });
  vm.runInContext(source.slice(detailStart, detailEnd), view);

  await view.loadSelectedDateDetail();
  assert.equal(view.state.dateBroken.data, brokenData);
  assert.equal(view.state.dateAuctionOnePrice.data, auctionData);
  assert.equal(preloaded.length, 2, "hidden broken and auction records both preload their stock charts");
  assert.equal(renders, 0, "loading hidden detail tabs must not replace the active panel");
}

Promise.all([
  keepsIndependentAuctionDataWhenTheMainDateRequestFails(),
  preloadsHiddenDetailsWithoutRedrawingTheActivePanel(),
]).then(() => {
  console.log("Date detail data starts together without redrawing the active panel: passed.");
}).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
