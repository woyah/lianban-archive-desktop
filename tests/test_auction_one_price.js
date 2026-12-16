const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const markup = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
const context = vm.createContext({
  state: {meta: {live: {today: "2026-12-11"}}},
  escapeHTML: value => String(value ?? "").replace(/[&<>"']/g, char => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[char])),
  emptyHTML: (title, note) => `<div class="empty-state"><h4>${title}</h4><p>${note}</p></div>`,
  renderStockCard: (row, options) => `<article data-code="${row.code}"><a data-stock-detail-link href="${options.detailDate}?${row.code}">${row.name}</a>${options.leaderDetail}</article>`,
  numberValue: (value, digits = 0) => value == null ? "—" : Number(value).toFixed(digits)
});
vm.runInContext(source.slice(source.indexOf("function localISODate"), source.indexOf("function dateDownOverviewCount")), context);

const brokenIndex = markup.indexOf('data-date-detail="broken"');
const whaishengIndex = markup.indexOf('data-date-detail="whaisheng"');
const auctionIndex = markup.indexOf('data-date-detail="auction-one-price"');
const practiceIndex = markup.indexOf('data-date-detail="auction-practice"');
assert.ok(brokenIndex >= 0 && auctionIndex > brokenIndex, "竞价一字板 tab follows 炸板明细");
assert.ok(whaishengIndex > brokenIndex && auctionIndex > whaishengIndex, "whaisheng tab is between broken details and auction one-price");
assert.match(markup.slice(auctionIndex, markup.indexOf("</button>", auctionIndex)), /已返回并核验记录数/);
assert.ok(practiceIndex > auctionIndex, "竞价练习 tab follows 竞价一字板");
assert.equal(markup.slice(auctionIndex, practiceIndex).match(/data-date-detail=/g).length, 1, "the tabs are adjacent");

const row = {code: "600000", name: "浦发银行", match_price: 10, match_volume: 12000, boards: 2, broken_time: "10:03", source: "通达信历史成交"};
const complete = context.renderAuctionOnePrice({status: "complete", rows: [row], source: "通达信历史成交", note: "核验完成", available_through: "2026-12-09", coverage: {checked_count: 18, candidate_count: 18, accepted_count: 1}}, "2026-12-10");
for (const value of ["600000", "浦发银行", "10", "12000", "2", "盘中炸板", "通达信历史成交", "核验完成", "数据截至 2026-12-09", "已核验候选 18 / 18", "确认一字板 1"]) assert.ok(complete.includes(value), `complete card/footer includes ${value}`);
assert.match(complete, /data-stock-detail-link/);
assert.match(complete, /未匹配金额.*暂无数据/);
assert.doesNotMatch(complete, /data-auction-collect/);
assert.match(complete, /金额已取 0 \/ 1/);
const quote = {time: '09:24:57', side: 'buy', price: 12.34, volume: 10000000, amount: 123400000};
const withQuote = context.auctionUnmatchedHTML(quote);
for (const value of ['未匹配金额', '买方', '09:24:57', '快照', '1.23 亿', '123400000', '10000000 股', '12.34 元']) assert.ok(withQuote.includes(value), value);
assert.match(context.auctionUnmatchedHTML({...quote, side: 'sell', volume: 10000, amount: 123400}), /卖方.*12\.34 万/);
assert.match(context.auctionUnmatchedHTML({...quote, side: 'none', volume: 0, amount: 0}), /0 元/);
assert.match(context.auctionUnmatchedHTML({...quote, amount: null}), /暂无数据/);
context.state.meta.capabilities = {edit_tags: true};
assert.match(context.auctionUnmatchedHTML(null), /data-auction-collect/);
assert.match(context.auctionCoverageHTML([row, {...row, unmatched:quote}]), /金额已取 1 \/ 2.*data-auction-batch/);
const auctionRows = [null, 0, 120000, 99000000, 120000].map((amount, index) => ({
  ...row, code: String(600005 - index), unmatched: amount === null ? null : {...quote, amount},
}));
const ranked = context.renderAuctionOnePrice({status: "complete", rows: auctionRows}, "2026-12-10");
const order = [...ranked.matchAll(/data-code="(\d+)"/g)].map(match => match[1]);
assert.deepEqual(order, ["600002", "600001", "600003", "600004", "600005"],
  "rank by unrounded yuan, code for ties, zero before missing");
assert.equal(auctionRows[0].code, "600005", "sorting must not reorder a running collection queue");

// Supplementing one quote must move its existing card without remounting other charts.
const list = {insertBefore(card, before) {
  order.splice(order.indexOf(card.code), 1);
  order.splice(before ? order.indexOf(before.code) : order.length, 0, card.code);
}};
const cards = new Map(order.map(code => [code, {code, parentElement: list}]));
const area = {querySelector(selector) {
  const code = selector.match(/"(\d+)"/)?.[1];
  if (!code) return null;
  return selector.includes("data-auction-unmatched") ? {closest: () => cards.get(code)} : cards.get(code);
}};
const day = "2026-12-10";
context.$ = id => id === "trade-date" ? {value: day} : area;
context.CSS = {escape: value => value};
context.state.dateAuctionOnePrice = {day, data: {rows: auctionRows}};
context.updateAuctionUnmatched(day, "600005", quote);
assert.deepEqual(order, ["600005", "600002", "600001", "600003", "600004"]);
context.updateAuctionUnmatched(day, "600005", {...quote, time: "09:24:55", amount: 0});
assert.equal(order[0], "600005", "a stale quote cannot change the ranking");
context.updateAuctionUnmatched(day, "600005", {...quote, time: "09:24:59", amount: 0});
assert.equal(order.at(-1), "600005", "newer smaller quotes can move to the end");
const withoutBrokenFeedback = context.renderAuctionOnePrice({status: "complete", rows: [{...row, broken_time: null}], source: "通达信历史成交", note: "核验完成"}, "2026-12-10");
assert.match(withoutBrokenFeedback, /炸板反馈待核验|炸板反馈未记录/);
assert.doesNotMatch(withoutBrokenFeedback, /盘中未炸板/);
const completeEmpty = context.renderAuctionOnePrice({status: "complete", rows: [], note: "核验完成", available_through: "2026-12-09", coverage: {checked_count: 0, candidate_count: 0, accepted_count: 0}}, "2026-12-10");
assert.match(completeEmpty, /已核验，暂无竞价一字板/);
assert.match(completeEmpty, /数据截至 2026-12-09/);
assert.match(completeEmpty, /已核验候选 0 \/ 0/);
const partial = context.renderAuctionOnePrice({status: "partial", rows: [row], note: "仍有 1 只未取得撮合", available_through: "2026-12-09", coverage: {checked_count: 18, candidate_count: 19, missing_count: 1, accepted_count: 1}}, "2026-12-10");
assert.match(partial, /部分覆盖/);
assert.match(partial, /已核验候选 18 \/ 19/);
assert.match(partial, /仍有 1 只未取得撮合/);
const partialEmpty = context.renderAuctionOnePrice({status: "partial", rows: [], note: "未取得撮合", coverage: {checked_count: 0, candidate_count: 3, missing_count: 3}}, "2026-12-10");
assert.match(partialEmpty, /空列表不代表没有一字板/);
assert.match(partialEmpty, /已核验候选 0 \/ 3/);
assert.match(context.renderAuctionOnePrice({status: "pending", rows: [], note: "收盘后确认"}, "2026-12-11"), /尚未收盘|收盘后确认/);
assert.match(context.renderAuctionOnePrice({status: "missing", rows: [], note: "未覆盖"}, "2026-12-09"), /覆盖缺失/);
assert.match(context.renderAuctionOnePrice({status: "missing", rows: [], note: "待收盘确认"}, "2026-12-11", "", "2026-12-11"), /当日尚未收盘|竞价一字板待核验/);
assert.match(context.renderAuctionOnePrice(null, "2026-12-10", "网络错误"), /读取失败/);
assert.equal(context.dateAuctionOnePriceCount({status: "complete", rows: [row]}), "1");
assert.equal(context.dateAuctionOnePriceCount({status: "partial", rows: [row, row]}), "2");
assert.equal(context.dateAuctionOnePriceCount({status: "pending", rows: []}), "—");
assert.equal(context.dateAuctionOnePriceCount({status: "missing", rows: []}), "—");
assert.equal(context.dateAuctionOnePriceCount({status: "partial", rows: []}), "—");
assert.equal(context.dateAuctionOnePriceCount({status: "complete", rows: []}), "0");
const boardGroups = context.renderAuctionOnePrice({status: "complete", rows: [
  {...row, code: "600011", boards: 2, unmatched: {...quote, amount: 900}},
  {...row, code: "600012", boards: 1, unmatched: {...quote, amount: 100}},
  {...row, code: "600013", boards: 2, unmatched: {...quote, amount: 800}},
  {...row, code: "600014", boards: 0, unmatched: {...quote, amount: 500}},
]}, "2026-12-10");
assert.match(boardGroups, /data-board-height="1"[\s\S]*首板[\s\S]*data-board-height="2"[\s\S]*二板[\s\S]*板数待确认/,
  "auction one-price view groups cards by first-board, second-board and unknown board height");
assert.match(boardGroups, /auction-one-price-tier[^>]*>[\s\S]*?class="daily-ladder-tier-heading sr-only"/,
  "board grouping remains accessible without a visible left-side board label");
const styles = fs.readFileSync(path.join(__dirname, "../web/styles.css"), "utf8");
assert.match(styles, /\.auction-one-price-tier\{grid-template-columns:minmax\(0,1fr\)\}/);
assert.match(styles, /\.auction-one-price-tier>\.daily-ladder-tier-heading\{display:none\}/);
assert.deepEqual([...boardGroups.matchAll(/data-code="(\d+)"/g)].map(match => match[1]), ["600012", "600011", "600013", "600014"],
  "auction one-price cards rank by unmatched amount inside each board group");

const dateRefreshContext = vm.createContext({
  state: {dateDetail: "auction-one-price", dateAuctionOnePrice: {day: "2026-12-10", data: {status: "complete", rows: [{code: "600001"}]}}},
  $(id) { return id === "trade-date" ? {value: "2026-12-11"} : {textContent: ""}; },
  getDateQuery: () => "date=2026-12-11", renderDateDetails() {},
  preloadDateStockCharts() {}, dateAuctionOnePriceCount: data => data?.rows?.length ?? "—",
  loadRegionalLeaders() {}, loadDateBroken() {},
  request: async url => {
    assert.equal(url, "/api/date/auction-one-price?date=2026-12-11");
    return {date: "2026-12-11", status: "partial", rows: [{code: "600002"}]};
  }
});
vm.runInContext(source.slice(source.indexOf("function currentDateBroken"), source.indexOf("function localISODate")), dateRefreshContext);
const selectedDateRefresh = dateRefreshContext.loadDateAuctionOnePrice();

const handlers = new Map();
const tabNames = [...markup.matchAll(/data-date-detail="([^"]+)"/g)].map(match => match[1]);
const tabs = tabNames.map(name => ({
  id: `date-detail-${name}`, dataset: {dateDetail: name}, tabIndex: -1,
  setAttribute(key, value) { this[key] = value; }, focus() { this.focused = true; },
  click() { handlers.get("click")({target: {closest: () => this}}); }
}));
const root = {addEventListener(type, fn) { handlers.set(type, fn); }, querySelectorAll() { return tabs; }};
const panel = {setAttribute(key, value) { this[key] = value; }};
let switchedToAuction = 0, switchedToPractice = 0;
const tabContext = vm.createContext({
  state: {dateDetail: "broken"},
  $: id => id === "date-detail-tabs" ? root : id === "date-detail-panel" ? panel : tabs.find(tab => tab.id === id),
  loadDateAuctionOnePrice() { switchedToAuction++; }, loadDateAuctionPractice() { switchedToPractice++; }, renderDateDetails() {}, loadRegionalLeaders() {}, loadDateBroken() {},
  eventTarget: null
});
const tabHandlers = source.slice(source.indexOf('$("date-detail-tabs").addEventListener("click"'), source.indexOf("for (const [param, field, id]"));
vm.runInContext(tabHandlers, tabContext);
let prevented = false;
const whaishengTab = tabs.find(tab => tab.dataset.dateDetail === "whaisheng");
handlers.get("keydown")({target: {closest: () => whaishengTab}, key: "ArrowRight", preventDefault() { prevented = true; }});
assert.equal(prevented, true);
assert.equal(tabContext.state.dateDetail, "auction-one-price", "ArrowRight activates the next date tab");
assert.equal(switchedToAuction, 1, "activating the auction tab loads its selected date");
const practiceTab = tabs.find(tab => tab.dataset.dateDetail === "auction-practice");
handlers.get("keydown")({target: {closest: () => tabs.find(tab => tab.dataset.dateDetail === "auction-one-price")}, key: "ArrowRight", preventDefault() {}});
assert.equal(tabContext.state.dateDetail, "auction-practice", "ArrowRight advances from auction one-price to practice");
assert.equal(switchedToPractice, 1, "activating practice loads the previous trading session");
assert.equal(practiceTab.focused, true);
assert.equal(practiceTab["aria-selected"], "true");
assert.equal(practiceTab.tabIndex, 0);

async function switchingDaysDiscardsLateAuctionResponses() {
  const day = {value: "2026-12-10"}, count = {}, pending = [];
  const state = {tab: "date", dateDetail: "up"};
  const view = vm.createContext({state, $: id => id === "trade-date" ? day : count,
    request: () => new Promise(resolve => pending.push(resolve)),
    dateAuctionOnePriceCount: context.dateAuctionOnePriceCount, preloadDateStockCharts() {},
    renderDateDetails() { assert.fail("hidden auction results must not replace the active panel"); }});
  vm.runInContext(source.slice(source.indexOf("async function loadDateAuctionOnePrice"), source.indexOf("function localISODate")), view);
  const old = view.loadDateAuctionOnePrice();
  await view.loadDateAuctionOnePrice();
  assert.equal(pending.length, 1);
  day.value = "2026-12-11";
  const current = view.loadDateAuctionOnePrice();
  assert.equal(count.textContent, "—");
  pending[1]({date: day.value, status: "complete", rows: []});
  await current;
  pending[0]({date: "2026-12-10", status: "complete", rows: [row]});
  await old;
  assert.equal(state.dateAuctionOnePrice.data.date, day.value);
  assert.equal(count.textContent, "0", "late results must not change the new day's count");
}

Promise.all([selectedDateRefresh, switchingDaysDiscardsLateAuctionResponses()]).then(() => {
  assert.equal(dateRefreshContext.state.dateAuctionOnePrice.day, "2026-12-11");
  assert.equal(dateRefreshContext.state.dateAuctionOnePrice.data.rows[0].code, "600002", "the new selected date replaces stale auction data");
  console.log("auction one-price frontend rendering: ok");
}).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
