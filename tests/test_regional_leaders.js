const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const start = source.indexOf("function escapeHTML");
const end = source.indexOf("async function loadRegionalLeaders");
const context = vm.createContext({
  state: {regionalLeadersError: ""},
  URLSearchParams,
});
vm.runInContext(source.slice(start, end), context);
vm.runInContext(source.slice(source.indexOf("function regionLabel"), source.indexOf("function nameInitials")), context);

const data = {
  start_date: "2026-11-01",
  end_date: "2026-12-05",
  current_date: "2026-12-05",
  trading_days: 30,
  history: [
    {province: "福建省", boards: 6, rows: [{date: "2026-11-28", code: "002578", name: "闽发铝业", boards: 6}]},
    {province: "广东省", boards: 5, rows: [
      {date: "2026-11-28", code: "000833", name: "粤桂股份", boards: 5},
      {date: "2026-11-29", code: "002187", name: "广百股份", boards: 5},
    ]},
  ],
  current: [
    {province: "福建省", boards: 4, rows: [{date: "2026-12-05", code: "000536", name: "华映科技", boards: 4}]},
    {province: "广东省", boards: 3, rows: [{date: "2026-12-05", code: "002218", name: "拓日新能", boards: 3}]},
  ],
};

const original = JSON.stringify(data);
const html = context.renderRegionalLeaders(data);
assert.equal((html.match(/class="regional-leader-region"/g) || []).length, 2,
  "history and current records share one region frame each");
const frames = html.match(/<section class="regional-leader-region"[\s\S]*?<\/section>/g);
assert.match(frames[0], /福建[\s\S]*闽发铝业[\s\S]*华映科技/);
assert.doesNotMatch(frames[0], /粤桂股份|广百股份|拓日新能/);
assert.match(frames[1], /广东[\s\S]*粤桂股份[\s\S]*广百股份[\s\S]*拓日新能/);
assert.equal((html.match(/class="regional-leader-scope history"/g) || []).length, 2);
assert.equal((html.match(/class="regional-leader-scope current"/g) || []).length, 2);
assert.match(html, /闽发铝业<\/a>[\s\S]*2026\.11\.28/);
assert.match(html, /华映科技<\/a>[\s\S]*2026\.12\.05/);
assert.match(html, /近 30 个交易日/);
assert.match(html, /当前连板 2026\.12\.05/);
assert.match(context.renderRegionalLeaders({...data, provisional: true}), /当前连板 2026\.12\.05 · 盘中暂定/);
assert.match(html, /href="\?date=2026-11-28&amp;code=002578"/);
assert.match(html, /href="\?date=2026-12-05&amp;code=000536"/);
assert.match(html, /<li class="industry-stock daily-ladder-stock" data-card-code="002578" data-card-date="2026-11-28"/);
assert.match(html, /<li class="industry-stock daily-ladder-stock" data-card-code="000536" data-card-date="2026-12-05"/);
assert.match(frames[0], /<strong class="regional-leader-board-count">6<small>板/);
assert.match(frames[0], /<strong class="regional-leader-board-count">4<small>板/);
assert.match(frames[1], /3 只股票/);
assert.equal(JSON.stringify(data), original, "rendering leaves archive objects unchanged");

context.state.regionalLeaderRegion = "福建";
const selected = context.renderRegionalLeaders(data);
assert.equal(context.filteredRegionalLeaderGroups(data).length, 1);
assert.match(selected, /闽发铝业[\s\S]*华映科技/);
assert.doesNotMatch(selected, /粤桂股份|广百股份|拓日新能/);
assert.match(selected, /value="广东"/, "all region choices remain available after filtering");
const missing = context.renderRegionalLeaders({...data, history: [], current: [data.current[1]]});
assert.match(missing, /value="福建" selected>福建（当前范围无记录）/);
assert.match(missing, /可切换地域或清空筛选/);
assert.equal(context.filteredRegionalLeaderGroups({...data, history: [], current: []}).length, 0);
context.state.regionalLeaderRegion = "地区待补充";
const unknown = {...data, history: [{...data.history[0], province: ""}], current: []};
assert.equal(context.filteredRegionalLeaderGroups(unknown).length, 1);
assert.match(context.renderRegionalLeaders(unknown), /闽发铝业/);
context.state.regionalLeaderRegion = "";
assert.equal(context.filteredRegionalLeaderGroups(data).length, 2);
assert.equal(JSON.stringify(data), original, "filters never rewrite regional results");

const sameStock = {...data, history: [data.history[0]], current: [data.history[0]]};
const sameHTML = context.renderRegionalLeaders(sameStock);
assert.equal((sameHTML.match(/class="regional-leader-region"/g) || []).length, 1);
assert.equal((sameHTML.match(/class="industry-stock daily-ladder-stock"/g) || []).length, 2,
  "a stock leading both scopes retains both dated results");
assert.match(sameHTML, /2 个口径 · 1 只股票/);
const pastOnly = context.renderRegionalLeaders({...data, current: []});
assert.match(pastOnly, /当前暂无连板记录/);
assert.match(pastOnly, /闽发铝业/);
const currentOnly = context.renderRegionalLeaders({...data, history: []});
assert.match(currentOnly, /华映科技/);
assert.match(currentOnly, /近 30 个交易日暂无记录/);
assert.equal((currentOnly.match(/class="regional-leader-region"/g) || []).length, 2);
const empty = context.renderRegionalLeaders({...data, history: [], current: [], trading_days: 0});
assert.match(empty, /暂无可统计的涨停记录/);
const unsafe = context.renderRegionalLeaders({...data, current: [], history: [
  {province: '<省份"', boards: 1, rows: [{name: '<股票"', code: '"<', date: '"<', boards: 1}]},
]});
assert.doesNotMatch(unsafe, /<股票|<省份/);
assert.match(unsafe, /&lt;股票&quot;/);
console.log("Regional leaders render one shared frame per province with both scopes and tied stocks.");

// A completed request still belongs to the archive when the user changes views.
async function checkNavigationDuringLoad() {
  let resolveRequest;
  const state = {tab: "date", dateDetail: "region"};
  const elements = new Map();
  const chartPreloads = [];
  const asyncContext = vm.createContext({state,
    request: () => new Promise(resolve => {resolveRequest = resolve;}),
    preloadDateStockCharts(day, rows) { chartPreloads.push({day, rows}); },
    numberValue: value => value == null ? "—" : String(value),
    filteredRegionalLeaderGroups: result => [...(result.history || []), ...(result.current || [])],
    renderDateDetails() {},
    dateLabel: context.dateLabel,
    $: id => {
      if (!elements.has(id)) elements.set(id, {value: id === "trade-date" ? "2026-12-05" : "", textContent: "", title: ""});
      return elements.get(id);
    },
  });
  vm.runInContext(source.slice(source.indexOf("async function loadRegionalLeaders"), source.indexOf("function updateIndustryNavigation")), asyncContext);
  const pending = asyncContext.loadRegionalLeaders();
  state.tab = "stock";
  resolveRequest(data);
  await pending;
  assert.equal(state.regionalLeaders, data, "switching views during a fetch must retain its successful result");
  assert.equal(state.regionalLeadersPending, false);
  assert.equal(chartPreloads[0].day, "2026-12-05");
  assert.deepEqual(Array.from(chartPreloads[0].rows, row => row.code), ["002578", "000833", "002187", "000536", "002218"],
    "regional history and current charts preload even if the regional tab is inactive when data arrives");
  state.tab = "date";
  vm.runInContext(source.slice(source.indexOf("function renderDateStatus"), source.indexOf("function currentDateDown")), asyncContext);
  asyncContext.$("date-coverage-note").textContent = "30 个交易日 · 按公司注册省份统计";
  asyncContext.$("date-coverage-note").title = "地域统计说明";
  asyncContext.renderDateStatus({date: "2026-12-05", provisional: true, fetched_at: "2026-12-05 10:30:00"});
  assert.equal(asyncContext.$("date-coverage-note").textContent, "30 个交易日 · 按公司注册省份统计");
  assert.equal(asyncContext.$("date-coverage-note").title, "地域统计说明");
  assert.match(asyncContext.$("date-subtitle").textContent, /2026\.12\.05/);
  console.log("Regional load survives navigation and periodic date status preserves regional coverage.");
}
async function checkDateEntry() {
  for (const failingDate of [false, true]) {
    const state = {tab: "stock", dateDetail: "region", requests: {}, meta: {}};
    const elements = new Map();
    const view = vm.createContext({state, URLSearchParams,
      $: id => {
        if (!elements.has(id)) elements.set(id, {value: id === "trade-date" ? "2026-12-05" : "", innerHTML: "", setAttribute() {}});
        return elements.get(id);
      },
      setView(tab) {state.tab = tab;},
      loadShareholderAlerts() {}, clearError() {}, setStats() {},
      renderHistoricalSimilarity() {}, renderDateLeaders() {},
      updateDateNavigation() {}, updateURL() {}, showError() {},
      preloadDateStockCharts() {},
      loadSelectedDateDetail() { void view.loadRegionalLeaders(); },
      getDateQuery: () => "date=2026-12-05",
      loadingHTML: () => "LOADING",
      emptyHTML: title => title,
      renderDateDetails: () => {view.$("date-table-area").innerHTML = state.regionalLeaders ? context.renderRegionalLeaders(state.regionalLeaders) : "LOADING";},
      request: async (url, channel) => {
        if (channel === "regional-leaders") return data;
        if (failingDate) throw new Error("Day query unavailable");
        return null;
      },
    });
    vm.runInContext(source.slice(source.indexOf("async function loadDate("), source.indexOf("function renderHistoricalSimilarity")), view);
    vm.runInContext(source.slice(source.indexOf("async function loadRegionalLeaders"), source.indexOf("function updateIndustryNavigation")), view);
    await view.loadDate();
    assert.equal(state.regionalLeaders, data, "returning with an invalidated regional cache must fetch it again");
    assert.match(view.$("date-table-area").innerHTML, /闽发铝业/,
      "a day query failure must not replace independently loaded regional results");
  }
  console.log("Returning to regional view reloads invalidated data, independently of daily query failures.");
}
async function checkDateChanges() {
  for (const oldFails of [false, true]) {
    const state = {tab: "date", dateDetail: "region"};
    const input = {value: "2026-12-05"};
    const requests = [];
    const view = vm.createContext({state, $: () => input, renderDateDetails() {},
      preloadDateStockCharts() {},
      numberValue: value => value == null ? "—" : String(value),
      filteredRegionalLeaderGroups: result => [...(result.history || []), ...(result.current || [])],
      request: url => new Promise((resolve, reject) => requests.push({url, resolve, reject})),
    });
    vm.runInContext(source.slice(source.indexOf("async function loadRegionalLeaders"), source.indexOf("function updateIndustryNavigation")), view);
    const first = view.loadRegionalLeaders();
    assert.equal(requests[0].url, "/api/regional-leaders?date=2026-12-05");
    await view.loadRegionalLeaders();
    assert.equal(requests.length, 1, "reuse an in-flight request for the same date");
    input.value = "2026-12-04";
    const second = view.loadRegionalLeaders();
    assert.equal(requests[1].url, "/api/regional-leaders?date=2026-12-04");
    assert.equal(state.regionalLeaders, null, "clear old results immediately on a date change");
    if (oldFails) requests[0].reject(new Error("Old date unavailable"));
    else requests[0].resolve(data);
    await first;
    assert.equal(state.regionalLeadersPending, true, "old completion cannot clear the new loading state");
    assert.equal(state.regionalLeaders, null);
    assert.equal(state.regionalLeadersError, "");
    const earlier = {...data, current_date: input.value, end_date: input.value, current: []};
    requests[1].resolve(earlier);
    await second;
    assert.equal(state.regionalLeaders, earlier);
    await view.loadRegionalLeaders();
    assert.equal(requests.length, 2, "cache is reusable only for the same selected date");
    input.value = "2026-12-05";
    const third = view.loadRegionalLeaders();
    input.value = "2026-12-04";
    const fourth = view.loadRegionalLeaders();
    requests[3].resolve(earlier);
    await fourth;
    requests[2].resolve(data);
    await third;
    assert.equal(state.regionalLeaders, earlier, "a late old response must not overwrite the new result");
    input.value = "";
    await view.loadRegionalLeaders();
    assert.equal(requests.length, 4, "an empty date does not fetch the latest archive instead");
    assert.equal(state.regionalLeaders, null);
    assert.equal(state.regionalLeadersPending, false);
    input.value = "2026-12-03";
    const failing = view.loadRegionalLeaders();
    requests[4].reject(new Error("Unavailable"));
    await failing;
    assert.equal(state.regionalLeadersError, "Unavailable");
    const retry = view.loadRegionalLeaders();
    requests[5].resolve(earlier);
    await retry;
    assert.equal(state.regionalLeadersError, "");
  }
  console.log("Regional dates refresh independently, reject stale success/failure, and retry failed dates.");
}
checkNavigationDuringLoad().then(checkDateEntry).then(checkDateChanges).catch(error => {console.error(error); process.exitCode = 1;});
