// A single stock ladder keeps attribute relationships without duplicating stocks.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const state = {dailyLadderIndustries: new Map(), meta: {latest_date: "2026-12-04", capabilities: {edit_tags: false, edit_notes: false},
  tag_hierarchy: [{name: "电网设备", parent: "电力"}]}};
const context = vm.createContext({state});
vm.runInContext(source.slice(source.indexOf("function escapeHTML"), source.indexOf("function debounce")), context);
vm.runInContext(source.slice(source.indexOf("function stockTags"), source.indexOf("function renderTagEditor")), context);

assert.equal(typeof context.renderDailyLadder, "function", "daily details need one unified board-height ladder");
const trendHTML = context.renderRegionalTrend({date: "2026-12-04", days: ["2026-12-03", "2026-12-04"],
  regions: [{name: "上海", counts: [2, 4], heights: [2, 4], hot: [[], [{name: "机器人概念", category: "concept", count: 3}]]}],
  sector_coverage: "ok", archive_complete: true});
assert.match(trendHTML, /地域资金动向/);
assert.match(trendHTML, /class="regional-flow-chart"[^>]*role="group"/);
assert.doesNotMatch(trendHTML, /<svg/i, "the regional trend is rendered by ECharts, not handwritten SVG");
assert.match(trendHTML, /近 2 个已收录交易日/);
assert.match(trendHTML, /data-flow-preset="active"/);
assert.match(trendHTML, /data-flow-preset="top"/);
assert.match(trendHTML, /data-flow-region-search/);
assert.match(trendHTML, /data-flow-region-choice value="上海"/);
assert.equal(typeof context.regionalTrendOption, "function", "regional chart configuration can be tested independently");
assert.equal(typeof context.regionalTrendInitialSelection, "function", "the initial regional chart selection is testable");
assert.equal(typeof context.regionalTrendYAxisMax, "function", "the regional chart scale can be recalculated for a visible date range");
assert.ok(source.includes('chart.on("datazoom", updateYAxisScale);'), "zooming recomputes the chart y-axis range");
assert.ok(source.includes('chart.setOption({yAxis: {max}});'), "the recalculated range is applied to the live chart");
assert.ok(source.includes('item.updateYAxisScale();'), "changing selected regions also recalculates the y-axis");
assert.deepEqual({...context.regionalTrendZoomRange({batch: [{start: 50, end: 100}]})}, {start: 50, end: 100},
  "the chart reads the active zoom window from ECharts datazoom events");
const zoomScaleInsights = {days: ["d1", "d2", "d3", "d4"], regions: [
  {name: "甲", counts: [85, 4, 10, 18], heights: [8, 2, 3, 4]},
  {name: "乙", counts: [40, 60, 70, 80], heights: [4, 5, 6, 7]},
]};
const fullRangeMax = context.regionalTrendYAxisMax(zoomScaleInsights, "counts", ["甲"]);
const zoomedRangeMax = context.regionalTrendYAxisMax(zoomScaleInsights, "counts", ["甲"], 50, 100);
assert.equal(zoomedRangeMax, 20, "a zoomed peak of 18 scales the y-axis to 20 instead of retaining the full-range height");
assert.ok(zoomedRangeMax < fullRangeMax, "zooming recalculates the y-axis from the selected regions and visible dates");
assert.equal(context.regionalTrendYAxisMax(zoomScaleInsights, "heights", ["乙"], 50, 100), 8,
  "the board-height chart gets an independent scale from its visible selected data");
const sampleRegions = Array.from({length: 34}, (_, index) => ({name: `地区${index + 1}`, counts: [index, index + 1],
  heights: [index % 3, index % 3 + 1], hot: [[], [{name: "机器人<概念>", category: "concept", count: 3}]]}));
const trendOption = context.regionalTrendOption({days: ["2026-12-03", "2026-12-04"], regions: sampleRegions}, "counts");
assert.equal(trendOption.series[0].type, "line");
assert.equal(trendOption.series.length, sampleRegions.length, "all regional series remain in the chart data");
assert.equal(trendOption.legend.data.length, sampleRegions.length, "all regions are selected by default");
assert.deepEqual(Array.from(trendOption.series[0].data), [0, 1]);
const presetRegions = context.regionalTrendRegionSets([
  {name: "甲", counts: [1, 3], heights: [1, 2]}, {name: "乙", counts: [0, 0], heights: [0, 0]},
  {name: "丙", counts: [2, 2], heights: [2, 3]}, {name: "丁", counts: [1, 1], heights: [1, 1]},
  {name: "戊", counts: [3, 0], heights: [3, 2]}, {name: "己", counts: [1, 0], heights: [1, 1]},
]);
assert.deepEqual(Array.from(presetRegions.active), ["甲", "丙", "丁", "戊", "己"], "active preset omits regions with no limit-ups");
assert.deepEqual(Array.from(presetRegions.top), ["丙", "甲", "戊", "丁", "己"], "top five sort by 20-day limit-up total, then peak ladder height");
const selectionRegions = [
  {name: "甲", counts: [1, 3], heights: [1, 2]}, {name: "乙", counts: [0, 0], heights: [0, 0]},
  {name: "丙", counts: [2, 2], heights: [2, 3]}, {name: "丁", counts: [1, 1], heights: [1, 1]},
  {name: "戊", counts: [3, 0], heights: [3, 2]}, {name: "己", counts: [1, 0], heights: [1, 1]},
];
assert.deepEqual([...context.regionalTrendInitialSelection(selectionRegions, "active").selected],
  ["丙", "甲", "戊", "丁", "己"], "a previously saved broad preset defaults to the top five on a fresh view");
assert.deepEqual([...context.regionalTrendInitialSelection(selectionRegions, ["乙", "戊"]).selected],
  ["乙", "戊"], "an explicit custom region selection remains available");
const topNames = ["地区34", "地区33", "地区32", "地区31", "地区30"];
const topOption = context.regionalTrendOption({days: ["2026-12-04"], regions: sampleRegions}, "counts", topNames);
assert.equal(topOption.yAxis.max, context.regionalTrendYAxisMax({days: ["2026-12-04"], regions: sampleRegions}, "counts", topNames),
  "the initial y-axis honors the selected region set");
assert.equal(topOption.series.length, sampleRegions.length, "filtering retains full data for re-selection");
assert.deepEqual(Array.from(topOption.legend.data), [...topNames].reverse(), "the legend only shows selected regions in stable data order");
assert.equal(topOption.legend.selected["地区34"], true);
assert.equal(topOption.legend.selected["地区1"], false);
assert.ok(trendOption.dataZoom.some(item => item.type === "inside"));
assert.ok(trendOption.dataZoom.some(item => item.type === "slider" && item.xAxisIndex === 0), "the chart includes a bottom timeline slider");
const countTooltip = trendOption.tooltip.formatter({seriesName: "上海", seriesIndex: 0, value: 4, dataIndex: 1, color: "#4777b8"});
assert.match(countTooltip, /机器人&lt;概念&gt;/, "the ECharts tooltip annotates the most active THS sector safely");
assert.match(countTooltip, /概念 · 3 只/);
const fiveRegionTooltip = trendOption.tooltip.formatter(Array.from({length: 6}, (_, index) => ({
  seriesName: `地区${index + 1}`, seriesIndex: index, value: 10 - index, dataIndex: 1,
  color: "#4777b8", data: 10 - index,
})));
for (let index = 1; index <= 5; index++) assert.ok(fiveRegionTooltip.includes(`地区${index}`), `tooltip shows top-five entry ${index}`);
assert.ok(!fiveRegionTooltip.includes("地区6"), "tooltip limits visible region leaders to five");
assert.equal((fiveRegionTooltip.match(/class="regional-flow-tooltip-region"/g) || []).length, 5,
  "tooltip renders five complete region entries");
const tooltipWithQuietRegions = trendOption.tooltip.formatter([
  {seriesName: "甲", seriesIndex: 0, value: 9, dataIndex: 1},
  {seriesName: "乙", seriesIndex: 1, value: 7, dataIndex: 1},
  {seriesName: "丙", seriesIndex: 2, value: 3, dataIndex: 1},
  {seriesName: "丁", seriesIndex: 3, value: 0, dataIndex: 1},
  {seriesName: "戊", seriesIndex: 4, value: 0, dataIndex: 1},
]);
assert.equal((tooltipWithQuietRegions.match(/class="regional-flow-tooltip-region"/g) || []).length, 5,
  "tooltip keeps the selected top five visible even when some regions have zero for that day");
const tooltipStyles = fs.readFileSync(path.join(__dirname, "../web/styles.css"), "utf8");
const tooltipRule = tooltipStyles.match(/\.regional-flow-tooltip\{([^}]*)\}/)?.[1] || "";
assert.match(tooltipRule, /max-height:min\(420px,calc\(100vh - 24px\)\)/,
  "tooltip height follows the available native window space instead of clipping at 240px");
const heightOption = context.regionalTrendOption({days: ["2026-12-03", "2026-12-04"], regions: sampleRegions}, "heights");
assert.equal(heightOption.series.length, sampleRegions.length, "the regional ladder chart also includes every region");
assert.deepEqual(Array.from(heightOption.series[0].data), [0, 1]);
assert.match(heightOption.tooltip.formatter({seriesName: "上海", seriesIndex: 0, value: 3, dataIndex: 1}), /3 板/);
assert.equal(heightOption.yAxis.name, "板");
assert.equal(heightOption.dataZoom.find(item => item.type === "slider").bottom, 4, "the slider is anchored to the bottom edge");
assert.equal((trendHTML.match(/class="regional-flow-chart"/g) || []).length, 2, "both regional trends render separately");
assert.match(trendHTML, /data-regional-metric="counts"/);
assert.match(trendHTML, /data-regional-metric="heights"/);
assert.match(trendHTML, /地域最高连板数/);
assert.match(trendHTML, /regional-flow-status/, "coverage status is visually distinct from the plot");
assert.match(trendHTML, /区间最高涨停家数 <b>4<\/b>/, "the trend summary calls out the peak daily limit-up count");
const stock = (code, boards, tags, initials, province, first_time = "10:00:00") =>
  ({code, boards, tags, initials, registered_province: province, first_time, name: `样本${code}`, date: "2026-12-04"});
assert.match(context.renderStockCard({...stock("000090", 1, [], "", null), limit_up_history: {count: 7, max_boards: 5, complete: false}}, {ladder: true}),
  /2025\.12 起 · 已收录[\s\S]*涨停 <b>7<\/b> 次[\s\S]*最高 <b>5<\/b> 连板/);
assert.match(context.renderStockCard({...stock("000091", 1, [], "", null), limit_up_history: {count: 4, max_boards: 3, complete: true}}, {ladder: true}),
  /2025\.12 起[\s\S]*涨停 <b>4<\/b> 次[\s\S]*最高 <b>3<\/b> 连板/);
assert.match(context.renderStockCard({...stock("000092", 1, [], "", null), limit_up_history: {count: 2, max_boards: 2, complete: true}}, {showLimitUpHistory: true}),
  /2025\.12 起[\s\S]*涨停 <b>2<\/b> 次[\s\S]*最高 <b>2<\/b> 连板/,
  "the history statistic also appears in the optional grouped limit-up layouts");
const rows = [
  stock("000003", 1, ["电力", "光伏"], "XXHYZ", "广东省"),
  stock("000001", 5, ["电网设备", "机器人"], "HYGJ", "广西壮族自治区"),
  stock("000004", 2, [], "", null),
  stock("000002", 2, ["光伏"], "HYW", "广西壮族自治区", "09:31:00"),
  stock("000005", 2, ["医药"], "YY", "浙江省", "09:30:00"),
];
const suspended = {...stock("000006", 3, ["电网设备"], "CCJG", "广东省"), suspended: true};
for (const [code, names] of Object.entries({
  "000001": ["电力设备", "机器人概念"], "000002": ["光伏设备"], "000003": ["光伏设备", "电力设备"],
  "000004": [], "000005": ["化学制药"], "000006": ["电力设备", "人工智能"],
})) state.dailyLadderIndustries.set(code, {names, checkedAt: Date.now()});
const original = JSON.stringify(rows);
const codes = html => [...html.matchAll(/data-card-code="([^"]+)"/g)].map(match => match[1]);
const selectedCodes = filters => Array.from(context.dailyLadderRows(rows, filters), row => row.code);
const filterHTML = context.renderDailyLadderFilters(rows);
const optionCounts = kind => {
  const select = filterHTML.match(new RegExp(`<select id="daily-ladder-filter-${kind}"[^>]*>([\\s\\S]*?)</select>`))?.[1] || "";
  return [...select.matchAll(/<option value="[^"]*"[^>]*>[^<]*（(\d+)）<\/option>/g)].map(match => Number(match[1]));
};
assert.deepEqual(optionCounts("industry"), [...optionCounts("industry")].sort((a, b) => b - a),
  "THS industry/concept choices rank by descending limit-up stock count");
assert.deepEqual(optionCounts("region"), [...optionCounts("region")].sort((a, b) => b - a),
  "region choices rank by descending limit-up stock count");
const html = context.renderDailyLadder(rows, {suspendedRows: [suspended, rows[0]]});
assert.deepEqual(codes(html), ["000001", "000006", "000005", "000002", "000004", "000003"],
  "descending board heights, then first seal time and code; each stock appears once including suspended stocks");
assert.deepEqual([...html.matchAll(/data-board-height="([^"]+)"/g)].map(match => match[1]), ["5", "3", "2", "1"]);
assert.match(html.replace(/<[^>]*>/g, ""), /5 只涨停[\s\S]*1 只停牌/);
assert.deepEqual(codes(context.renderDailyLadder([...rows].reverse(), {suspendedRows: [suspended]})), codes(html),
  "input order cannot change ladder order");
assert.deepEqual(selectedCodes({industry: "电力设备"}), ["000003", "000001"], "industry filters use same-day THS labels");
assert.deepEqual(selectedCodes({industry: "光伏"}), [], "local archive tags are not used for limit-up filtering");
assert.deepEqual(selectedCodes({region: "广西"}), ["000001", "000002"]);
assert.deepEqual(selectedCodes({industry: "光伏设备", region: "广西"}), ["000002"], "industry and region filters intersect");
assert.deepEqual(selectedCodes({nameGroup: "HY"}), ["000003", "000001", "000002"], "pinyin group filter matches the same overlapping initials as the pinyin layout");
assert.deepEqual(selectedCodes({codeGroup: "000"}), ["000003", "000001", "000004", "000002", "000005"], "code group filter matches the code layout categories");
assert.deepEqual(selectedCodes({nameGroup: "HY", name: "样本000002"}), ["000002"], "a selected pinyin group intersects with typed name text");
assert.deepEqual(selectedCodes({industry: "化学制药", region: "广西"}), []);
assert.deepEqual(selectedCodes({name: "样本00000", code: " 002 "}), ["000002"], "partial name and code searches intersect and trim surrounding spaces");
assert.deepEqual(selectedCodes({industry: "光伏设备", region: "广西", name: "样本", code: "000002"}), ["000002"]);
assert.deepEqual(selectedCodes({industry: "光伏设备", region: "广西", name: "不匹配", code: "000002"}), []);
assert.equal(context.dailyLadderRows([{code: "000001", name: "ST样本", tags: []}], {name: " st "}).length, 1, "Latin letters match regardless of case");
assert.deepEqual(selectedCodes({industry: "暂无同花顺标签", region: "地区待补充"}), ["000004"], "missing THS tags can be filtered without inventing data");
assert.equal(JSON.stringify(rows), original, "rendering and filtering cannot rewrite archive data");
const finalSealRows = [
  {...stock("600003", 2, [], "", null, "09:30:00"), last_time: "14:52:00"},
  {...stock("600001", 2, [], "", null, "10:00:00"), last_time: "09:45:00"},
  {...stock("600002", 2, [], "", null, "09:45:00"), last_time: "09:45:00"},
  {...stock("600004", 2, [], "", null, "09:00:00"), last_time: null},
];
assert.deepEqual(codes(context.renderDailyLadder(finalSealRows, {sortByFinalTime: true})),
  ["600001", "600002", "600003", "600004"],
  "limit-up detail sorting uses final seal time ascending, code for same-second ties, and missing times last");
const finalTimeCard = context.renderDailyLadder(finalSealRows, {sortByFinalTime: true});
assert.match(finalTimeCard.split('data-card-code="600004"')[1].split('</li>')[0], /最后涨停时间暂缺/,
  "a missing final time must not be replaced by a first seal");
assert.match(finalTimeCard.split('data-card-code="600001"')[1].split('</li>')[0], /最后涨停时间：09:45:00/,
  "sorted limit-up cards display the final seal time used by the ordering");
assert.deepEqual(codes(context.renderDailyLadder(finalSealRows)),
  ["600004", "600003", "600002", "600001"],
  "other daily ladder callers retain their existing first-seal ordering");

const markup = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
const sortOptions = markup.match(/<select id="date-seal-sort"[^>]*>([\s\S]*?)<\/select>/)?.[1] || "";
assert.match(sortOptions, /value="first_time">首次涨停时间/);
assert.match(sortOptions, /value="last_time" selected>最终涨停时间/);
const styles = fs.readFileSync(path.join(__dirname, "../web/styles.css"), "utf8");
assert.match(styles, /\.regional-flow-chart\{[^}]*height:clamp\(270px,38vh,480px\)/, "regional chart height follows native window height within usable bounds");
const sticky = styles.match(/#daily-ladder-results \.daily-ladder-tier-heading\s*\{([^}]+)\}/)?.[1] || "";
assert.match(sticky, /position:\s*sticky/);
assert.match(sticky, /align-self:\s*start/);
assert.match(sticky, /top:.*--query-sticky-bottom.*--date-heading-height/);
const heights = new Map();
const offsets = vm.createContext({$: id => ({getBoundingClientRect: () => ({height: id === 'stock-sticky' ? 81 : 123.5})}),
  getComputedStyle: () => ({top: '4px'}), document: {documentElement: {style: {setProperty: (key, value) => heights.set(key, value)}}}});
vm.runInContext(source.slice(source.indexOf('function updateQueryStickyOffset'), source.indexOf('function updateURL')), offsets);
offsets.updateQueryStickyOffset();
assert.equal(heights.get('--query-sticky-bottom'), '85px');
assert.equal(heights.get('--date-heading-height'), '124px', 'account for wrapped detail tabs');

state.dailyLadderFilters = {industry: "光伏设备", region: "广西"};
const filtered = context.renderDailyLadder(rows);
assert.deepEqual(codes(filtered), ["000002"]);
assert.match(filtered, /value="光伏设备" selected/);
assert.match(filtered, /value="广西" selected/);
assert.match(filtered, /daily-ladder-filter-name-group/);
assert.match(filtered, /daily-ladder-filter-code-group/);
assert.match(filtered, /value="化学制药"/, "filter choices remain available from THS labels independently of current results");
assert.match(filtered, /同花顺行业／概念/, "the filter clearly identifies the THS label source");
state.dailyLadderFilters = {industry: "当日不存在的行业", region: "广西"};
const empty = context.renderDailyLadder(rows);
assert.deepEqual(codes(empty), []);
assert.match(empty, /没有符合筛选条件的股票/);
assert.match(empty, /data-ladder-reset/, "an empty result still provides a way to clear both filters");
assert.match(empty, /value="当日不存在的行业" selected/, "date changes cannot silently drop an active filter");
state.dailyLadderFilters = {};
state.dailyLadderFilters = {name: '名称<&"', code: "123"};
const textEmpty = context.renderDailyLadder(rows);
assert.match(textEmpty, /value="名称&lt;&amp;&quot;"/);
assert.match(textEmpty, /data-ladder-reset>/, "text filters alone enable reset even with no matches");
state.dailyLadderFilters = {};

const groups = context.dailyLadderPinyinGroups(rows);
const groupCodes = token => Array.from(groups.find(([name]) => name === token)?.[1] || [], row => row.code).sort();
assert.deepEqual(groupCodes("HY"), ["000001", "000002", "000003"], "shared initials also match in the middle of a name");
assert.deepEqual(groupCodes("Y"), ["000001", "000002", "000003", "000005"], "single letters retain the original overlapping membership");
const longGroups = context.dailyLadderPinyinGroups([
  stock("000010", 1, [], "CCJGZ", "浙江省"), stock("000011", 2, [], "XXCCJG", "广东省"),
]);
for (const token of ["CCJG", "CCJ", "CJG", "CC", "CJ", "JG", "C", "J", "G"]) {
  const group = longGroups.find(([name]) => name === token);
  assert.ok(group && group[1].length === 2, `original 4/3/2/1-letter token ${token} remains available`);
}
assert.match(html, /data-ladder-kind="pinyin" data-ladder-value="H"/);
assert.match(html, /data-ladder-kind="region" data-ladder-value="广西"/);
const firstCard = html.split('data-card-code="000001"')[1].split('</li>')[0];
assert.match(firstCard, /class="daily-ladder-ths-memberships" data-ths-industry-code="000001"/);
state.meta.capabilities.edit_tags = true;
const editableCard = context.renderStockCard(rows[1], {ladder: true});
assert.doesNotMatch(editableCard, /data-edit-stock-tags|daily-ladder-tag-path|daily-ladder-ths-more/, "ladder cards omit editable archive tags and show the THS placeholder only");
state.meta.capabilities.edit_tags = false;

function classList() {
  const values = new Set();
  return {contains: name => values.has(name), toggle(name, enabled) {if (enabled) values.add(name); else values.delete(name);}};
}
const f10 = {"000001": "电力|新能源", "000002": "电力", "000005": "医药"};
const cards = rows.map(row => ({dataset: {
  ladderTags: JSON.stringify((row.tags || []).flatMap(tag => [...context.tagAncestors(tag).reverse(), tag])),
  ladderRegion: row.registered_province ? context.regionLabel(row) : "",
  ladderInitials: context.nameInitials(row),
}, classList: classList(), querySelectorAll: selector =>
  selector === '[data-ladder-kind="ths-industry"]' && f10[row.code] ? f10[row.code].split("|").map(ladderValue => ({dataset: {ladderValue}})) : []}));
const status = {textContent: ""};
const area = {querySelectorAll: () => cards, querySelector: () => status};
const highlighted = () => rows.filter((_, i) => cards[i].classList.contains("is-ladder-highlighted")).map(row => row.code);
context.setDailyLadderHighlight(area, "industry", "电力");
assert.deepEqual(highlighted(), ["000003", "000001"]);
assert.ok(cards[3].classList.contains("is-ladder-dimmed"), "nonmatching stocks dim instead of disappearing");
context.setDailyLadderHighlight(area, "ths-industry", "电力");
assert.deepEqual(highlighted(), ["000001", "000002"]);
assert.ok(cards[0].classList.contains("is-ladder-dimmed"), "the F10 badge matches stocks using their F10 industry");
assert.equal(status.textContent, "同花顺板块：电力 · 2 只关联股票");
context.setDailyLadderHighlight(area, "ths-industry", "新能源");
assert.deepEqual(highlighted(), ["000001"], "a stock matches any of its Tonghuashun memberships");
context.setDailyLadderHighlight(area, "region", "广西");
assert.deepEqual(highlighted(), ["000001", "000002"], "switching attributes clears the previous highlight");
assert.ok(cards[0].classList.contains("is-ladder-dimmed"));
context.setDailyLadderHighlight(area, "pinyin", "hy");
assert.deepEqual(highlighted(), ["000003", "000001", "000002"]);
assert.ok(cards[4].classList.contains("is-ladder-dimmed"), "overlapping letters do not create transitive matches");
context.setDailyLadderHighlight(area, "industry", "不存在");
assert.ok(cards.every(card => !card.classList.contains("is-ladder-dimmed") && !card.classList.contains("is-ladder-highlighted")),
  "a stale attribute cannot leave the whole view dimmed");
context.setDailyLadderHighlight(area, "pinyin", "Y");
context.setDailyLadderHighlight(area);
assert.ok(cards.every(card => !card.classList.contains("is-ladder-dimmed") && !card.classList.contains("is-ladder-highlighted")),
  "leaving an attribute restores every visible stock");

const unsafe = context.renderDailyLadder([stock("000099", 1, ['行业<&"'], "AB", '地区<&"')]);
assert.doesNotMatch(unsafe, /value="行业<&"/);
assert.match(unsafe, /地区&lt;&amp;&quot;/, "region filter values remain escaped");
assert.doesNotMatch(unsafe, /value="行业&lt;&amp;&quot;"/, "archive-owned labels are no longer offered as limit-up filters");
console.log("Unified daily ladder: unique stocks, board/time order, intersecting filters, inherited industries, original pinyin tokens, highlights and restoration passed.");
