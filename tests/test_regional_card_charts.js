const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

// Exercise the real mount, viewport loading and click handlers with dated cards.
const flush = () => new Promise(resolve => setImmediate(resolve));
const element = () => ({
  dataset: {}, innerHTML: "", isConnected: true, events: {},
  setAttribute() {},
  addEventListener(type, handler) { this.events[type] = handler; },
  querySelector(selector) { return selector === "svg" && this.innerHTML.includes("<svg") ? {} : null; },
});
const card = (code, date) => ({
  dataset: {cardCode: code, ...(date ? {cardDate: date} : {})}, node: null,
  querySelector(selector) { return selector === "[data-card-chart-code]" ? this.node : null; },
  insertBefore(node) { this.node = node; },
});
const area = cards => ({querySelectorAll: () => cards});
let observed = [];
const context = vm.createContext({
  document: {createElement: element}, setInterval() {},
  IntersectionObserver: class {
    constructor(callback) { this.callback = callback; }
    disconnect() { observed = []; }
    observe(target) { observed.push(() => this.callback([{isIntersecting: true, target}])); }
    unobserve() {}
  },
});
vm.runInContext(fs.readFileSync(path.join(__dirname, "../web/stock-card-charts.js"), "utf8"), context);
const dates = ["2026-11-27", "2026-11-30", "2026-12-04", "2026-12-07"];
const rows = [
  {code: "002578", name: "历史名称", date: dates[0]},
  {code: "002578", name: "当前名称", date: dates[3]},
];
const requests = [];
const pending = [];
const load = (day, code, channel, current) => {
  requests.push({day, code, channel});
  return new Promise(resolve => pending.push(() => resolve(current() ? {
    date: day, stock: {code}, previous_close: 10,
    points: [{slot: 1, time: "09:31", price: 10.2, volume: 100}],
  } : null)));
};
const enterViewport = () => observed.splice(0).forEach(show => show());
const clickStep = (node, step) => node.events.click({target: {
  closest: selector => selector === "[data-card-chart-step]" ? {dataset: {cardChartStep: step}} : null,
}});

(async () => {
  const cards = [card("002578", dates[0]), card("002578", dates[3]), card("002578", dates[3])];
  context.StockCardCharts.mount(area(cards), dates[3], rows, load, dates);
  assert.equal(requests.length, 0, "offscreen cards wait for visibility");
  assert.match(cards[0].node.innerHTML, /历史名称/);
  assert.match(cards[1].node.innerHTML, /当前名称/);
  enterViewport();
  assert.deepEqual(requests.map(request => request.day), [dates[0], dates[3]],
    "different record dates stay separate, while repeated same-day stocks share a request");
  pending.splice(0).forEach(resolve => resolve());
  await flush();
  assert.match(cards[0].node.innerHTML, /放大历史名称在2026-11-27/);
  assert.match(cards[1].node.innerHTML, /放大当前名称在2026-12-07/);
  assert.match(cards[2].node.innerHTML, /<svg/);

  clickStep(cards[0].node, 1);
  assert.equal(requests.at(-1).day, dates[1], "historical card navigation skips the weekend");
  assert.equal(cards[1].node.dataset.cardChartDate, dates[3], "other cards keep their own date");
  assert.equal(cards[0].dataset.cardDate, dates[0], "the archive link keeps its original record date");
  pending.splice(0).forEach(resolve => resolve());
  await flush();
  assert.match(cards[0].node.innerHTML, /放大历史名称在2026-11-30/);

  context.StockCardCharts.mount(area(cards), dates[3], rows, load, dates);
  enterViewport();
  await flush();
  assert.equal(cards[0].node.dataset.cardChartDate, dates[1], "remount preserves per-card navigation");
  assert.equal(requests.length, 3, "remount reuses cached charts");

  clickStep(cards[0].node, 1);
  const oldHTML = cards[0].node.innerHTML;
  context.StockCardCharts.mount(area([]), "", [], load, dates);
  pending.splice(0).forEach(resolve => resolve());
  await flush();
  assert.equal(cards[0].node.innerHTML, oldHTML, "leaving the view ignores late chart results");

  const daily = card("002578"), suspended = card("600000");
  context.StockCardCharts.mount(area([daily, suspended]), dates[3], [
    rows[1], {code: "600000", suspended: true},
  ], load, dates);
  assert.equal(daily.node.dataset.cardChartDate, dates[3], "ordinary limit-up cards use the selected date");
  assert.equal(suspended.node, null, "suspended cards still do not request charts");
  enterViewport();
  await flush();
  assert.match(daily.node.innerHTML, /<svg/);
  console.log("Regional charts: dated records, duplicate sharing, independent navigation, remount and stale results passed.");
})().catch(error => {console.error(error); process.exitCode = 1;});
