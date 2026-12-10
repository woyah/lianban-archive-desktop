"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const {renderMarket, renderCandidate, renderCandidateEvidence, renderPrevious, init} = require(path.join(__dirname, "..", "web", "review.js"));

const missing = renderMarket({indices: [{code: "sh000001", name: "上证指数", status: "missing"}]});
assert.match(missing, /未取得/);
assert.doesNotMatch(missing, /0\.00%/);

const candidate = renderCandidate({code: "600001", name: "测试股", expectation: "强于同梯队"}, 0, false);
assert.match(candidate, /股票代码/);
assert.match(candidate, /次日预期/);
assert.match(candidate, /失效条件/);

const evidence = renderCandidateEvidence({
  auction: "match_only",
  auction_detail: {status: "match_only", source: "通达信实际撮合", actual: {price: 10.1, volume: 1000, amount: 10100}},
  auction_process: {status: "full_fields", point_count: 11, source: "通达信竞价过程", points: [{time: "09:15:00", price: 10, matched_volume: 1000, unmatched_volume: 200, unmatched_side: "buy"}]},
  minutes: "partial", minutes_detail: {status: "partial", point_count: 80, source: "历史分时", open: {time: "09:30", price: 10.1}},
  price_feedback: {status: "ok", first_limit_up: "09:45:00", last_limit_up: "14:50:00", open_times: 2},
  broken_board: {available: true, present: true, source: "炸板池"},
  related_board: {status: "available", industry: "行业A", leaders: [{name: "领涨股", code: "600002", boards: 3}], helpers: [], dropouts: [], note: "行业指数表现未取得"},
});
assert.match(evidence, /竞价过程/);
assert.match(evidence, /11 点/);
assert.match(evidence, /09:15:00/);
assert.match(evidence, /买/);
assert.match(evidence, /快照量变化可能来自委托新增、撮合或撤单/);
assert.match(evidence, /10\.1 · 1000股 · 10100元/);
assert.match(evidence, /09:30 10\.1/);
assert.match(evidence, /首次封板 09:45:00/);
assert.match(evidence, /在炸板池中/);
assert.match(evidence, /领涨股 600002 3板/);
assert.match(evidence, /行业指数表现未取得/);

const previous = renderPrevious({date: "2026-12-09", thesis: "观察承接", candidates: [{
  code: "600001", name: "测试股", role: "方向核心", expectation: "竞价偏强", confirm: "开盘承接", invalidation: "竞价明显弱", action: "确认后观察",
  coverage: {auction_process: {status: "missing", point_count: 0}, minutes: {status: "missing", point_count: 0}, related_board: {note: "未保存历史题材归属"}},
  outcome: {status: "unresolved", evidence: "缺少竞价记录"},
}]}, "2026-12-10", true);
assert.match(previous, /2026-12-09 预案回看/);
assert.match(previous, /value="unresolved" selected/);
assert.match(previous, /缺少竞价记录/);
assert.match(previous, /未保存历史题材归属/);

console.log("Review market and plan rendering passed.");

async function testDateLoadKeepsMissingDataEmptyAndHonorsReadOnlyMode() {
  const ids = ["trade-date", "review-feedback", "review-market-status", "review-market-indices", "review-market-note", "review-market-collect",
    "review-readonly", "review-add-candidate", "review-save-plan", "review-thesis", "review-candidates", "review-previous-plan", "review-plan-form"];
  const nodes = new Map(ids.map(id => [id, {id, value: "", hidden: false, disabled: false, innerHTML: "", textContent: "", listeners: {},
    addEventListener(event, callback) { this.listeners[event] = callback; }}]));
  nodes.get("trade-date").value = "2026-12-10";
  const document = {readyState: "loading", getElementById(id) { assert.ok(nodes.has(id), `Missing review page element ${id}`); return nodes.get(id); }, addEventListener() {}};
  const previousFetch = global.fetch;
  global.fetch = async url => {
    assert.equal(url, "/api/review?date=2026-12-10");
    return {ok: true, json: async () => ({date: "2026-12-10", editable: false, current_plan: null, previous_plan: null,
      market_context: {status: "missing", coverage: "0/3 个指数收盘已核验", indices: [], note: "指数缺失"}})};
  };
  try {
    const page = init(document);
    await page.load();
    assert.match(nodes.get("review-market-indices").innerHTML, /未取得/);
    assert.equal(nodes.get("review-market-collect").hidden, true);
    assert.equal(nodes.get("review-save-plan").disabled, true);
    assert.equal(nodes.get("review-readonly").hidden, false);
    assert.match(nodes.get("review-feedback").textContent, /尚未建立预案/);
  } finally {
    global.fetch = previousFetch;
  }
}

testDateLoadKeepsMissingDataEmptyAndHonorsReadOnlyMode().then(() => console.log("Review date loading and read-only state passed."));

async function testDateLoaderIsExposedOnBrowserAPI() {
  const modulePath = path.join(__dirname, "..", "web", "review.js");
  delete require.cache[require.resolve(modulePath)];
  try {
    const api = require(modulePath);
    assert.equal(typeof api.load, "function");
  } finally {
    delete require.cache[require.resolve(modulePath)];
  }
}

testDateLoaderIsExposedOnBrowserAPI().then(() => console.log("Review browser API loading passed."));
