const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const charts = require("../web/stock-card-charts.js");

const detail = {
  date: "2025-12-26", stock: {code: "600001", name: "测试股票"}, previous_close: 10,
  auction: {
    points: [{time: "09:25", price: 10.8, volume: 100}],
    history: {points: [
      {time: "09:24:00", price: 10.5, kind: "indicative"},
      {time: "09:25:00", price: 10.7, kind: "indicative"},
      {time: "09:25:00", price: 10.8, kind: "actual"},
    ]},
  },
  points: [{slot: 0, time: "09:30", price: 11, volume: 200}],
};

assert.equal(typeof charts.auctionChangeRate, "function", "chart module exposes auction change calculation");
assert.ok(Math.abs(charts.auctionChangeRate(detail) - 8) < 1e-9, "formal 09:25 matching price takes precedence");
assert.ok(Math.abs(charts.auctionChangeRate({...detail, auction: {points: [], history: {points: [
  {time: "09:24:00", price: 10.5, kind: "indicative"},
  {time: "09:25:00", price: 10.7, kind: "indicative"},
]}}}) - 7) < 1e-9, "last valid indicative quote is a fallback when no formal match exists");
assert.equal(charts.auctionChangeRate({...detail, auction: {points: [], history: {points: []}}}), null,
  "missing auction records are not treated as zero change");
const auctionHTML = charts.chartHTML(detail, {auctionOnly: true});
assert.match(auctionHTML, /竞价/);
assert.match(auctionHTML, /viewBox="0 0 400 190"/, "auction-only thumbnail keeps the compact card height");
assert.deepEqual(charts.chartModes(true), ["auction"], "practice chart dialog has no 全天分时 tab");
assert.deepEqual(charts.chartModes(false), ["auction", "day"], "other pages keep their existing chart tabs");
assert.doesNotMatch(auctionHTML, /09:30|15:00|card-chart-price|card-chart-average/,
  "practice chart preview never plots or labels the full-session minute data");
assert.match(auctionHTML, /09:25/);
assert.doesNotMatch(auctionHTML, /undefined/);

const loaderOptions = [];
const rateLoader = charts.createLoader(async (day, code, current, retry, options) => {
  loaderOptions.push(options);
  return {...detail, date: day, stock: {...detail.stock, code}, needs_collection: true};
});
rateLoader.select(detail.date);
const cachedAuctionRates = charts.auctionRates(detail.date,
  [{code: "600001"}, {code: "600002"}, {code: "600003", suspended: true}],
  (code, day) => rateLoader.get(code, false, day, {allowCollection: false}));

const appSource = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const markup = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
const auctionTab = markup.indexOf('data-date-detail="auction-one-price"');
const practiceTab = markup.indexOf('data-date-detail="auction-practice"');
assert.ok(auctionTab >= 0 && practiceTab > auctionTab, "竞价练习 follows 竞价一字板");
assert.equal(markup.slice(auctionTab, practiceTab).match(/data-date-detail=/g).length, 1,
  "竞价练习 is immediately adjacent to 竞价一字板");
assert.match(markup.slice(practiceTab, markup.indexOf("</button>", practiceTab)), /竞价练习/);

const helperStart = appSource.indexOf("function previousTradingDate");
const helperEnd = appSource.indexOf("function renderDateDetails", helperStart);
assert.ok(helperStart >= 0 && helperEnd > helperStart, "date-scoped auction practice functions exist");

const state = {tab: "date", dateDetail: "auction-practice", meta: {
  query_dates: ["2025-12-25", "2025-12-26", "2025-12-29"],
  minute_dates: ["2025-12-26"],
}};
const selectedDate = {value: "2025-12-29"};
const requests = [], chartLoads = [], renders = [], mountedCharts = [], cardOptions = [];
const elements = new Map();
const element = id => {
  if (id === "trade-date") return selectedDate;
  if (!elements.has(id)) elements.set(id, {
    value: "", textContent: "", innerHTML: "", title: "", hidden: false,
    classList: {toggle() {}}, setAttribute() {},
  });
  return elements.get(id);
};
const rates = {"600001": 8.1, "600002": 3.25};
const context = vm.createContext({
  URLSearchParams, state,
  $: element,
  getDateQuery: () => new URLSearchParams({date: selectedDate.value, exclude_st: "0", exclude_gem: "0"}),
  requestDateWithNotes: async (url, channel, options) => {
    requests.push({url, channel, options});
    return {date: "2025-12-26", rows: [{code: "600001", date: "2025-12-26", boards: 2}, {code: "600002", date: "2025-12-26", boards: 1}],
      suspended_rows: [{code: "600003", suspended: true}, {code: "600001", suspended: true, boards: 1}]};
  },
  StockCardCharts: {
    loadAuctionRates: async (day, rows, loader, dates) => {
      assert.ok(rows.every(row => row.date === day), "row dates must match the selected auction date");
      chartLoads.push({day, codes: rows.map(row => row.code), hasLoader: typeof loader === "function", dates});
      return rates;
    },
    mount(...args) {mountedCharts.push(args);},
  },
  requestMinuteData() {}, loadDailyLadderIndustries() {}, updateIndustryNavigation() {},
  renderDateDetails() {renders.push("render");},
  loadingHTML: () => "loading", emptyHTML: (title, note) => `${title}: ${note}`,
  escapeHTML: value => String(value),
  renderStockCard: (row, options) => {
    cardOptions.push({row, options});
    return `<li data-code="${row.code}">${options.leaderDetail}</li>`;
  },
  numberValue: value => String(value),
});
vm.runInContext(appSource.slice(helperStart, helperEnd), context);

assert.equal(context.previousTradingDate(selectedDate.value), "2025-12-26",
  "the previous session skips the weekend and uses archived trading dates");
assert.equal(context.previousTradingDate("2025-12-25"), "",
  "no earlier trading date is reported as unavailable");
const ordered = context.sortAuctionPracticeRows([
  {code: "600001"}, {code: "600002"}, {code: "600003"}, {code: "600004"},
], {"600001": 3.25, "600002": 8.1, "600003": null});
assert.deepEqual([...ordered.map(row => row.code)], ["600002", "600001", "600003", "600004"],
  "sorts by unrounded auction rate descending with missing rates last and stable ties");
const cards = context.renderAuctionPracticeRows([
  {code: "600001", boards: 2}, {code: "600002", boards: 1}, {code: "600003", boards: 4},
  {code: "600004", boards: 1}, {code: "600005", boards: 0},
], "2025-12-26", {...rates, "600004": 9.2, "600005": 6.4}, "2025-12-29");
assert.deepEqual([...cards.matchAll(/data-code="(\d+)"/g)].map(match => match[1]), ["600003", "600001", "600004", "600002", "600005"],
  "practice cards are grouped by board height descending and ranked by auction rate within each group");
assert.match(cards, /aria-label="四板，1只"[\s\S]*aria-label="二板，1只"[\s\S]*aria-label="首板，2只"[\s\S]*aria-label="板数待核实，1只"/,
  "practice renders distinct first-board, second-board and unverified-board sections");
assert.match(cards, /二板/);
assert.match(cards, /竞价涨幅/);
assert.match(cards, /2025-12-26 · 上一交易日涨停明细/);
assert.match(cards, /2025-12-29 · 竞价数据/,
  "practice summary distinguishes the source list date from the auction date");
const practiceStyles = fs.readFileSync(path.join(__dirname, "../web/styles.css"), "utf8");
assert.match(practiceStyles, /#date-table-area \.auction-practice-tier>\.daily-ladder-tier-heading\{position:sticky;align-self:start;top:calc\(var\(--query-sticky-bottom,0px\) \+ var\(--date-heading-height,0px\)\)\}/,
  "every practice tier keeps its own full-height left label instead of sticking over the others");

(async () => {
  const loadedRates = await cachedAuctionRates;
  assert.ok(Math.abs(loadedRates["600001"] - 8) < 1e-9);
  assert.equal(loadedRates["600003"], undefined, "suspended cards do not request a live auction quote");
  assert.ok(loaderOptions.every(options => options.allowCollection === false),
    "ranking reads cached data without automatically collecting missing records");

  const minuteRequests = [];
  const minuteContext = vm.createContext({
    state: {meta: {capabilities: {edit_tags: true}}},
    request: async (url, channel) => { minuteRequests.push({url, channel}); return {needs_collection: true}; },
    encodeURIComponent,
  });
  vm.runInContext(appSource.slice(appSource.indexOf("async function requestMinuteData"), appSource.indexOf("async function refreshMinuteBrokenPool")), minuteContext);
  await minuteContext.requestMinuteData("2025-12-29", "600001", "practice", () => true, {force: true, allowCollection: false});
  assert.equal(minuteRequests.length, 1, "practice ranking does not start a collection request for missing cache rows");
  assert.match(minuteRequests[0].url, /^\/api\/intraday\/stock\?/);
  assert.equal(new URL(minuteRequests[0].url, "http://local").searchParams.get("date"), "2025-12-29");

  await context.loadDateAuctionPractice();
  assert.equal(requests.length, 1);
  assert.equal(new URL(requests[0].url, "http://local").searchParams.get("date"), "2025-12-26",
    "fetches the previous trading day's limit-up details");
  assert.deepEqual([...chartLoads[0].codes], ["600001", "600002", "600003"],
    "auction ranking includes active and suspended limit-up rows");
  assert.equal(chartLoads[0].day, "2025-12-29",
    "a query for 2025-12-29 ranks the previous session's stocks by the selected date's auction rates");
  assert.equal(state.dateAuctionPractice.selectedDay, selectedDate.value, "request state remains keyed by the selected query date");
  assert.equal(state.dateAuctionPractice.previousDay, "2025-12-26");
  assert.deepEqual(state.dateAuctionPractice.auctionRates, rates);
  assert.ok(renders.length >= 2, "loading and completed states request a re-render");
  cardOptions.length = 0;
  context.renderDateAuctionPractice();
  const rendered = element("date-table-area").innerHTML;
  assert.deepEqual([...rendered.matchAll(/data-code="(\d+)"/g)].map(match => match[1]), ["600001", "600002", "600003"],
    "rendered rows are separated by board height descending and ordered by auction change within each group");
  assert.equal(element("date-result-count-auction-practice").textContent, "3");
  assert.equal(cardOptions.length, 3);
  assert.ok(cardOptions.every(({options}) => options.detailDate === "2025-12-26" && options.chartDate === "2025-12-29"),
    "cards keep the previous trading date for details and the selected query date for auction charts");
  assert.equal(mountedCharts[0][1], "2025-12-29", "auction charts use the selected query date");
  assert.ok(mountedCharts[0][2].every(row => row.date === "2025-12-29"),
    "chart lookup rows override source record dates with the selected query date");
  assert.equal(mountedCharts[0][6].auctionOnly, true, "practice cards mount in auction-only mode");
  assert.match(element("date-coverage-note").textContent, /2025-12-26.*涨停明细.*2025-12-29.*竞价数据/,
    "coverage note shows both dates rather than labeling the auction as the previous session");
  state.dateAuctionPractice.pending = true;
  context.renderDateAuctionPractice();
  assert.match(element("date-coverage-note").textContent, /2025-12-26.*涨停明细.*2025-12-29.*竞价数据/,
    "loading note also distinguishes the two dates");
  state.dateAuctionPractice.pending = false;

  const realCardContext = vm.createContext({URLSearchParams, state});
  vm.runInContext(appSource.slice(appSource.indexOf("function escapeHTML"), appSource.indexOf("function debounce")), realCardContext);
  vm.runInContext(appSource.slice(appSource.indexOf("function stockDetailHref"), appSource.indexOf("function sharedStockFilterEnabled")), realCardContext);
  vm.runInContext(appSource.slice(appSource.indexOf("function stockTags("), appSource.indexOf("function renderTagEditor(")), realCardContext);
  context.renderStockCard = realCardContext.renderStockCard;
  context.renderDateAuctionPractice();
  const realRendered = element("date-table-area").innerHTML;
  assert.deepEqual([...realRendered.matchAll(/data-card-date="([^"]+)"/g)].map(match => match[1]),
    ["2025-12-29", "2025-12-29", "2025-12-29"],
    "real practice card markup carries the selected query date for every auction chart");
  const detailLinks = [...realRendered.matchAll(/data-stock-detail-link href="([^"]+)"/g)]
    .map(match => new URL(match[1].replaceAll("&amp;", "&"), "http://local"));
  assert.equal(detailLinks.length, 3, "every real practice card has a stock detail link");
  assert.ok(detailLinks.every(url => url.searchParams.get("date") === "2025-12-26"),
    "real stockDetailHref links open details for the previous trading date");
  console.log("Auction practice: previous-session list and details, query-date ranking and auction-only chart passed.");
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
