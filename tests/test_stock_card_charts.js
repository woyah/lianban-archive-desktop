const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const filename = path.join(__dirname, '../web/stock-card-charts.js');
assert.ok(fs.existsSync(filename), 'stock cards need an independent chart renderer and shared data loader');
const {chartHTML, chartSamples, chartPlot, createLoader, adjacentDay, auctionHoverPoint} = require(filename);
const detail = {
  date: '2026-12-04', stock: {code: '002682', name: '龙洲股份'}, previous_close: 10,
  status: 'partial', source: '公开分钟数据',
  auction: {status: 'ok', points: [{time: '09:25', price: 10.2, volume: 300, amount: 3060}]},
  points: [
    {slot: 0, time: '09:30', price: 10.3, average: 10.25, volume: 500, amount: 5120},
    {slot: 1, time: '09:31', price: 10.5, average: 10.4, volume: 100, amount: 1050},
    {slot: 4, time: '09:34', price: 11, average: 10.7, volume: 200, amount: 2200},
  ],
};
const original = JSON.stringify(detail);
const html = chartHTML(detail);
assert.match(html, /09:25/);
assert.match(html, /15:00/);
assert.match(html, /竞价.*\+2\.00%/);
assert.match(html, /部分分时/);
assert.match(html, /class="card-chart-auction"/);
const pricePath = html.match(/class="card-chart-price" d="([^"]+)"/)[1];
assert.equal((pricePath.match(/M/g) || []).length, 2, 'missing minutes must break the price path');
assert.match(html, /09:30 成交量 2\.00 手/, 'opening minute excludes the 3 auction lots');
assert.equal(JSON.stringify(detail), original, 'drawing must preserve the cached samples');
const historicalHTML = chartHTML({...detail, points: [{time: '09:31', slot: 1, price: 10.3,
  amount: null, average: null, volume: 500, includes_auction: true}]});
assert.match(historicalHTML, /09:31 成交量 2\.00 手/, 'historical first minute excludes the 3 auction lots');
const noAuction = chartHTML({...detail, auction: {status: 'missing', points: []}});
assert.match(noAuction, /竞价暂无数据/);
assert.doesNotMatch(noAuction, /class="card-chart-auction"/);
const auctionOnly = chartHTML({...detail, points: []});
assert.match(auctionOnly, /分时暂无数据/);
assert.match(auctionOnly, /class="card-chart-auction"/);
assert.doesNotMatch(chartHTML({...detail, previous_close: 0}), /NaN|Infinity|<svg/);
assert.match(chartHTML({...detail, points: [], previous_close: null, stock: {...detail.stock, close: 11, pct_change: 10}}),
  /竞价.*\+2\.00%/, "a limit-up record supplies the reference when only the auction is available");
assert.match(html, /09:15/);
assert.match(html, /09:20/);
assert.match(html, /竞价过程暂无数据/, 'a match point cannot stand in for the pre-open curve');
assert.match(html, />10\.00<.*>0\.00%</s, 'previous close and zero change share a baseline');
const aroundLunch = chartSamples({...detail, points: [
  {slot: 119, time: "11:29", price: 10.1},
  {slot: 120, time: "11:30", price: 10.1},
  {slot: 120, time: "13:00", price: 10.2},
  {slot: 121, time: "13:01", price: 10.2},
]}).minutes;
assert.deepEqual(aroundLunch.map(point => point.move), [true, false, true, false]);
assert.deepEqual(aroundLunch.map(point => point.afternoon), [false, false, true, true]);
assert.match(html, /class="card-chart-price-dot"/, "a minute surrounded by gaps still has a visible price marker");
const days = ['2026-12-07', '2026-12-03', '2026-12-04'];
assert.equal(adjacentDay(days, '2026-12-04', 1), '2026-12-07', 'navigation skips the weekend');
assert.equal(adjacentDay(days, '2026-12-04', -1), '2026-12-03');
assert.equal(adjacentDay(days, '2026-12-07', 1), '');
const withHistory = {...detail, auction: {...detail.auction, history: {status:'full_fields', unmatched_available:true, points:[
  {time:'09:15:00',price:10.1,matched_volume:10000,unmatched_volume:6000,unmatched_side:'buy'},
  {time:'09:24:57',price:10.2,matched_volume:20000,unmatched_volume:3000,unmatched_side:'sell'},
  {time:'09:25:00',price:10.2,matched_volume:300,unmatched_volume:0,unmatched_side:'none'}]}}};
const historyHTML = chartHTML(withHistory);
assert.match(historyHTML,/class="card-chart-auction-line"/);
assert.match(historyHTML,/09:15:00 匹配量 100\.00 手/);
assert.match(historyHTML,/09:24:57 未匹配卖量 30\.00 手/);
assert.doesNotMatch(historyHTML,/竞价过程暂无数据/);
const imbalancedAuction = {...detail, auction: {points: [], history: {status: 'full_fields', unmatched_available: true, points: [
  {time: '09:15:00', price: 10.1, matched_volume: 10000, unmatched_volume: 450000, unmatched_side: 'buy', kind: 'indicative'},
  {time: '09:16:00', price: 10.12, matched_volume: 20000, unmatched_volume: 900000, unmatched_side: 'buy', kind: 'indicative'},
  {time: '09:25:00', price: 10.2, matched_volume: 1000, unmatched_volume: 0, unmatched_side: 'none', kind: 'actual'},
]}}};
const imbalancedPlot = chartPlot(imbalancedAuction, chartSamples(imbalancedAuction), 'auction', 840).svg;
const volumeBar = className => {
  const [, y, height] = imbalancedPlot.match(new RegExp(`<rect [^>]*y="([0-9.]+)"[^>]*height="([0-9.]+)"[^>]*class="card-chart-volume ${className}"`));
  return {y: Number(y), height: Number(height)};
};
const volumeBars = className => [...imbalancedPlot.matchAll(new RegExp(`<rect [^>]*y="([0-9.]+)"[^>]*height="([0-9.]+)"[^>]*class="card-chart-volume ${className}"`, 'g'))]
  .map(([, y, height]) => ({y: Number(y), height: Number(height)}));
const matchedBar = volumeBar('card-chart-match-volume');
const unmatchedBar = volumeBar('card-chart-unmatched-buy');
assert.ok(matchedBar.height > 20, 'matched volume uses its own scale instead of being flattened by larger unmatched volume');
assert.ok(unmatchedBar.height > 20, 'unmatched volume independently fills its comparison band');
assert.ok(matchedBar.y < unmatchedBar.y, 'matched-volume bars start at the top of their band and hang downward, like the reference chart');
assert.ok(unmatchedBar.y + unmatchedBar.height > matchedBar.y + matchedBar.height,
  'unmatched-volume bars rise from the bottom band, opposite to matched-volume bars');
const matchedBars = volumeBars('card-chart-match-volume');
const unmatchedBars = volumeBars('card-chart-unmatched-buy');
assert.equal(matchedBars[0].y, matchedBars[1].y, 'matched bars hang from a shared top baseline');
assert.equal(unmatchedBars[0].y + unmatchedBars[0].height, unmatchedBars[1].y + unmatchedBars[1].height,
  'unmatched bars rise from a shared bottom baseline');
assert.match(imbalancedPlot, /200\.0 手/, 'matched-volume axis label reflects matched data, not unmatched maximum');
assert.match(imbalancedPlot, /9000\.0 手/, 'unmatched-volume axis label reflects unmatched data');
assert.match(imbalancedPlot, /class="card-chart-volume-label"[^>]*>200\.0 手/);
assert.match(imbalancedPlot, /class="card-chart-volume-label"[^>]*>9000\.0 手/);
const matchedOnly = chartHTML({...withHistory,auction:{...withHistory.auction,history:{...withHistory.auction.history, unmatched_available:false,points:withHistory.auction.history.points.map(({unmatched_volume,unmatched_side,...point})=>point)}}});
assert.match(matchedOnly,/未匹配量暂无数据/);
assert.doesNotMatch(matchedOnly,/未匹配卖量/);
const indicativeOnly = chartHTML({...detail, auction: {points: [], history: {
  ...withHistory.auction.history,
  points: withHistory.auction.history.points.map(point => ({...point, kind: 'indicative'}))
}}});
assert.match(indicativeOnly, /card-chart-auction-line/);
assert.doesNotMatch(indicativeOnly, /class="card-chart-auction"/, '09:25 indicative snapshot is not an actual trade');
assert.match(indicativeOnly, /09:30 成交量 5\.00 手/, 'indicative volume must not be subtracted from actual minute volume');
const separated = {...detail, auction: {points: [{time:'09:25', price:10.18, volume:80000, amount:814400}],
  history: {status:'full_fields', unmatched_available:true, points: [
    {time:'09:15:00',price:10.16,matched_volume:600,kind:'indicative'},
    {time:'09:24:57',price:10.16,matched_volume:63700,kind:'indicative'}]}}};
assert.match(chartHTML(separated), /09:25 撮合量 800\.00 手/, 'actual match remains visible alongside process volumes');
assert.equal(auctionHoverPoint(chartSamples(separated), 565 * 60, true), separated.auction.points[0], '09:25 hover prioritizes the actual match');
assert.equal(auctionHoverPoint(chartSamples(separated), 564 * 60 + 57, false), separated.auction.history.points[1]);
assert.equal(auctionHoverPoint(chartSamples(separated), 560 * 60, false), null, "a time far from any auction snapshot stays empty");

const joinedDay = {...withHistory, points: [withHistory.points[0], ...aroundLunch.map(point => ({...point, average: point.price}))]};
const allDay = detail => chartPlot(detail, chartSamples(detail), "day", 840);
const combined = allDay(joinedDay);
assert.equal((combined.svg.match(/class="card-chart-frame"/g) || []).length, 1);
assert.doesNotMatch(combined.svg, /card-chart-session-gap/);
assert.match(combined.svg, /09:15:00 匹配量 100\.00 手/);
assert.match(combined.svg, /09:25 正式撮合/);
const pathCommands = (plot, name) => plot.svg.match(new RegExp(`class="card-chart-${name}" d="([^"]+)"`))[1].match(/[ML]/g).join("");
assert.equal(pathCommands(combined, 'auction-line'), 'MLL', 'the last indicative snapshot connects to the actual match');
assert.equal(pathCommands(combined, 'price'), 'MLMLLL', 'connect the auction to the opening price and the morning to the afternoon');
assert.equal(pathCommands(combined, 'average'), 'MMLLL', 'the minute average connects across lunch');
assert.ok(Math.abs(combined.dayX(120, true) - combined.dayX(120) - combined.minuteStep) < 1e-9);
const without1300 = allDay({...joinedDay, points: joinedDay.points.filter(point => point.time !== '13:00')});
assert.ok(Math.abs(without1300.dayX(121) - without1300.dayX(120) - without1300.minuteStep) < 1e-9);
assert.equal(pathCommands(without1300, 'price'), 'MLMLL', 'minute-end data connects directly to 13:01');
const incompleteLunch = allDay({...joinedDay, points: joinedDay.points.filter(point => point.time !== '11:30')});
assert.equal(pathCommands(incompleteLunch, 'price'), 'MLMML', 'a missing trading minute near lunch still breaks the line');
const preview = {svg: chartHTML(joinedDay)};
assert.equal((preview.svg.match(/class="card-chart-frame"/g) || []).length, 1, 'the card preview has one frame');
assert.doesNotMatch(preview.svg, /card-chart-session-gap/);
assert.equal(pathCommands(preview, 'auction-line'), 'MLL', 'the card preview connects the auction to the actual match');
assert.equal(pathCommands(preview, 'price'), 'MLMLLL', 'the card preview connects the opening and lunch boundaries');
assert.equal(pathCommands(preview, 'average'), 'MMLLL');

(async () => {
  const calls = [], pending = [];
  const loader = createLoader((day, code, current) => new Promise(resolve => {
    calls.push({day, code, current}); pending.push(resolve);
  }), 2);
  loader.select('2026-12-04');
  const first = loader.get('002682');
  assert.equal(loader.get('002682'), first, 'duplicate cards share the same request');
  const second = loader.get('600001'), queued = loader.get('600002');
  assert.equal(calls.length, 2, 'only two upstream requests run concurrently');
  loader.select('2026-12-03');
  assert.equal(calls[0].current(), false, 'late old-day responses cannot trigger collection');
  const nextDay = loader.get('002682');
  pending.shift()(detail);
  await first;
  assert.equal(calls.at(-1).day, '2026-12-03');
  assert.equal(calls.some(call => call.code === '600002'), false, 'old-day queued requests are discarded');
  pending.shift()({...detail, stock: {code: '600001'}});
  await second;
  pending.shift()({...detail, date: '2026-12-03'});
  const latest = await nextDay;
  assert.equal(latest.date, '2026-12-03');
  assert.equal(await queued, null);
  loader.select('2026-12-04');
  assert.equal((await loader.get('002682')).date, '2026-12-04', 'historical cache remains keyed by date and code');
  const bad = createLoader(async () => ({...detail, date: '2026-12-02'}));
  bad.select('2026-12-04');
  await assert.rejects(bad.get('002682'), /交易日或股票不符/);
  let attempts = 0;
  const interrupted = createLoader(async () => ++attempts === 1 ? null : detail);
  interrupted.select('2026-12-04');
  assert.equal(await interrupted.get('002682'), null);
  assert.equal((await interrupted.get('002682')).date, '2026-12-04', 'interrupted data must not poison the cache');
  const returns = [], switching = createLoader((day, code, current) => new Promise(resolve => returns.push({resolve, current})), 2);
  switching.select('2026-12-04');
  const old = switching.get('002682');
  switching.select('2026-12-03');
  switching.select('2026-12-04');
  const revisited = switching.get('002682');
  assert.notEqual(old, revisited, 'returning to a date cannot reuse its invalidated pending request');
  returns[0].resolve(null);
  await old;
  assert.equal(switching.get('002682'), revisited, 'old completion cannot remove the replacement request');
  returns[1].resolve(detail);
  await revisited;
  let requested;
  const localDays = createLoader(async (day, code, current, force) => {
    requested = {day, force, current: current()};
    return {...detail, date: day};
  });
  localDays.select('2026-12-04');
  assert.equal((await localDays.get('002682', true, '2026-12-03')).date, '2026-12-03');
  assert.deepEqual(requested, {day: '2026-12-03', force: true, current: true}, 'local day navigation and manual refresh reach the data boundary');
  const appSource = fs.readFileSync(path.join(__dirname, '../web/app.js'), 'utf8');
  const network = [];
  const context = vm.createContext({state: {meta: {capabilities: {edit_tags: true}}},
    request: async (url, channel, options) => {network.push({url, options}); return detail;}, encodeURIComponent});
  vm.runInContext(appSource.slice(appSource.indexOf('async function requestMinuteData'), appSource.indexOf('async function refreshMinuteBrokenPool')), context);
  await context.requestMinuteData('2026-12-04', '002682', 'card', () => true, {force: true});
  assert.equal(network[0].url, '/api/intraday/collect');
  assert.deepEqual(JSON.parse(network[0].options.body), {date: '2026-12-04', code: '002682', force: true});
  context.state.meta.capabilities.edit_tags = false;
  await context.requestMinuteData('2026-12-04', '002682', 'card', () => true, {force: true});
  assert.equal(network[1].url, '/api/intraday/stock?date=2026-12-04&code=002682', 'read-only clients never POST on manual refresh');
  await context.requestMinuteData('2026-12-04', '002682', 'card-auction', () => true, {auctionOnly: true});
  assert.equal(network[2].url, '/api/intraday/stock?date=2026-12-04&code=002682&auction_only=1',
    'auction-only cards read dated auction evidence without requiring minutes or collecting');

  const chartLoads = [];
  let observer;
  class TestIntersectionObserver {
    constructor(callback) { this.callback = callback; observer = this; }
    observe(node) { this.node = node; }
    unobserve() {}
    disconnect() {}
    enter() { this.callback([{target: this.node, isIntersecting: true}]); }
  }
  let chartNode;
  const chartCard = {
    dataset: {cardCode: '002682', cardDate: '2026-12-04'},
    querySelector(selector) { return selector === '[data-card-chart-code]' ? this.chartNode : null; },
    insertBefore(node) { this.chartNode = node; chartNode = node; },
  };
  const chartArea = {
    querySelectorAll() { return [chartCard]; },
  };
  const browser = vm.createContext({
    document: {createElement: () => ({
      dataset: {}, innerHTML: '', attrs: {}, isConnected: true,
      addEventListener() {},
      setAttribute(key, value) { this.attrs[key] = value; },
      querySelector(selector) { return selector === 'svg' && this.innerHTML.includes('<svg') ? {} : null; },
    })},
    IntersectionObserver: TestIntersectionObserver,
    setInterval() {},
  });
  vm.runInContext(fs.readFileSync(filename, 'utf8'), browser);
  const loadChart = async (day, code) => {
    chartLoads.push(`${day}|${code}`);
    return {...detail, date: day, stock: {...detail.stock, code}};
  };
  const row = {code: '002682', name: '龙洲股份'};
  browser.StockCardCharts.preload('2026-12-04', [row], loadChart, ['2026-12-04']);
  browser.StockCardCharts.mount(chartArea, '2026-12-04', [row], loadChart, ['2026-12-04']);
  assert.equal(chartLoads.length, 0, 'offscreen card charts are not queued in advance');
  observer.enter();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(chartLoads.length, 1, 'a chart loads when it approaches the viewport');
  assert.match(chartNode.innerHTML, /<svg/, 'the loaded chart remains rendered');
  browser.StockCardCharts.mount(chartArea, '2026-12-04', [row], loadChart, ['2026-12-04']);
  assert.match(chartNode.innerHTML, /<svg/, 'remounting preserves the rendered chart');
  assert.equal(chartNode.attrs['aria-busy'], 'false', 'a cached historical chart does not return to loading');
  observer.enter();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(chartLoads.length, 1, 'scrolling past a loaded historical chart does not reread it');
  console.log('Card charts: auction, volume, missing minutes, date isolation, request sharing and concurrency passed.');
})().catch(error => {console.error(error); process.exitCode = 1;});
