// A single stock ladder keeps attribute relationships without duplicating stocks.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const state = {meta: {latest_date: "2026-12-04", capabilities: {edit_tags: false, edit_notes: false},
  tag_hierarchy: [{name: "电网设备", parent: "电力"}]}};
const context = vm.createContext({state});
vm.runInContext(source.slice(source.indexOf("function escapeHTML"), source.indexOf("function debounce")), context);
vm.runInContext(source.slice(source.indexOf("function stockTags"), source.indexOf("function renderTagEditor")), context);

assert.equal(typeof context.renderDailyLadder, "function", "daily details need one unified board-height ladder");
const stock = (code, boards, tags, initials, province, first_time = "10:00:00") =>
  ({code, boards, tags, initials, registered_province: province, first_time, name: `样本${code}`, date: "2026-12-04"});
const rows = [
  stock("000003", 1, ["电力", "光伏"], "XXHYZ", "广东省"),
  stock("000001", 5, ["电网设备", "机器人"], "HYGJ", "广西壮族自治区"),
  stock("000004", 2, [], "", null),
  stock("000002", 2, ["光伏"], "HYW", "广西壮族自治区", "09:31:00"),
  stock("000005", 2, ["医药"], "YY", "浙江省", "09:30:00"),
];
const suspended = {...stock("000006", 3, ["电网设备"], "CCJG", "广东省"), suspended: true};
const original = JSON.stringify(rows);
const codes = html => [...html.matchAll(/data-card-code="([^"]+)"/g)].map(match => match[1]);
const selectedCodes = filters => Array.from(context.dailyLadderRows(rows, filters), row => row.code);
const html = context.renderDailyLadder(rows, {suspendedRows: [suspended, rows[0]]});
assert.deepEqual(codes(html), ["000001", "000006", "000005", "000002", "000004", "000003"],
  "descending board heights, then first seal time and code; each stock appears once including suspended stocks");
assert.deepEqual([...html.matchAll(/data-board-height="([^"]+)"/g)].map(match => match[1]), ["5", "3", "2", "1"]);
assert.match(html.replace(/<[^>]*>/g, ""), /5 只涨停[\s\S]*1 只停牌/);
assert.deepEqual(codes(context.renderDailyLadder([...rows].reverse(), {suspendedRows: [suspended]})), codes(html),
  "input order cannot change ladder order");
assert.deepEqual(selectedCodes({industry: "电力"}), ["000003", "000001"], "a parent industry includes its descendant tags");
assert.deepEqual(selectedCodes({region: "广西"}), ["000001", "000002"]);
assert.deepEqual(selectedCodes({industry: "光伏", region: "广西"}), ["000002"], "industry and region filters intersect");
assert.deepEqual(selectedCodes({industry: "医药", region: "广西"}), []);
assert.deepEqual(selectedCodes({name: "样本00000", code: " 002 "}), ["000002"], "partial name and code searches intersect and trim surrounding spaces");
assert.deepEqual(selectedCodes({industry: "光伏", region: "广西", name: "样本", code: "000002"}), ["000002"]);
assert.deepEqual(selectedCodes({industry: "光伏", region: "广西", name: "不匹配", code: "000002"}), []);
assert.equal(context.dailyLadderRows([{code: "000001", name: "ST样本", tags: []}], {name: " st "}).length, 1, "Latin letters match regardless of case");
assert.deepEqual(selectedCodes({industry: "暂无标签", region: "地区待补充"}), ["000004"], "unknown attributes can be filtered without invented data");
assert.equal(JSON.stringify(rows), original, "rendering and filtering cannot rewrite archive data");

state.dailyLadderFilters = {industry: "光伏", region: "广西"};
const filtered = context.renderDailyLadder(rows);
assert.deepEqual(codes(filtered), ["000002"]);
assert.match(filtered, /value="光伏" selected/);
assert.match(filtered, /value="广西" selected/);
assert.match(filtered, /value="医药"/, "filter choices remain available independently of the current result");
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
assert.match(html, /data-ladder-kind="pinyin" data-ladder-value="HY"/);
assert.match(html, /data-ladder-kind="pinyin" data-ladder-value="H"/);
assert.match(html, /data-ladder-kind="industry" data-ladder-value="电力"/);
assert.match(html, /data-ladder-kind="region" data-ladder-value="广西"/);
const firstCard = html.split('data-card-code="000001"')[1].split('</li>')[0];
assert.match(firstCard, /class="stock-tags"[\s\S]*data-ladder-kind="industry"[\s\S]*class="daily-ladder-ths"[\s\S]*data-ths-industry-code="000001"[\s\S]*class="stock-note-row"/);
state.meta.capabilities.edit_tags = true;
const editableCard = context.renderStockCard(rows[1], {ladder: true});
assert.match(editableCard, /class="daily-ladder-tags"><div class="stock-tags">[\s\S]*?<\/div><button[^>]+data-edit-stock-tags="000001"[^>]*>编辑<\/button><div class="daily-ladder-ths"/);
state.meta.capabilities.edit_tags = false;

function classList() {
  const values = new Set();
  return {contains: name => values.has(name), toggle(name, enabled) {if (enabled) values.add(name); else values.delete(name);}};
}
const f10 = {"000001": "电力", "000002": "电力", "000005": "医药"};
const cards = rows.map(row => ({dataset: {
  ladderTags: JSON.stringify(Array.from(context.dailyLadderTags(row))),
  ladderRegion: row.registered_province ? context.regionLabel(row) : "",
  ladderInitials: context.nameInitials(row),
}, classList: classList(), querySelector: selector =>
  selector === '[data-ladder-kind="ths-industry"]' && f10[row.code] ? {dataset: {ladderValue: f10[row.code]}} : null}));
const status = {textContent: ""};
const area = {querySelectorAll: () => cards, querySelector: () => status};
const highlighted = () => rows.filter((_, i) => cards[i].classList.contains("is-ladder-highlighted")).map(row => row.code);
context.setDailyLadderHighlight(area, "industry", "电力");
assert.deepEqual(highlighted(), ["000003", "000001"]);
assert.ok(cards[3].classList.contains("is-ladder-dimmed"), "nonmatching stocks dim instead of disappearing");
context.setDailyLadderHighlight(area, "ths-industry", "电力");
assert.deepEqual(highlighted(), ["000001", "000002"]);
assert.ok(cards[0].classList.contains("is-ladder-dimmed"), "the F10 badge matches stocks using their F10 industry");
assert.equal(status.textContent, "同花顺行业：电力 · 2 只关联股票");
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
assert.match(unsafe, /行业&lt;&amp;&quot;/, "attribute labels and filter values remain escaped");
console.log("Unified daily ladder: unique stocks, board/time order, intersecting filters, inherited industries, original pinyin tokens, highlights and restoration passed.");
