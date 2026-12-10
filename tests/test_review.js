"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const {renderMarket, renderCandidate, renderPrevious, init} = require(path.join(__dirname, "..", "web", "review.js"));

const missing = renderMarket({indices: [{code: "sh000001", name: "上证指数", status: "missing"}]});
assert.match(missing, /未取得/);
assert.doesNotMatch(missing, /0\.00%/);

const candidate = renderCandidate({code: "600001", name: "测试股", expectation: "强于同梯队"}, 0, false);
assert.match(candidate, /股票代码/);
assert.match(candidate, /次日预期/);
assert.match(candidate, /失效条件/);

const previous = renderPrevious({date: "2026-12-09", thesis: "观察承接", candidates: [{
  code: "600001", name: "测试股", role: "方向核心", expectation: "竞价偏强", confirm: "开盘承接", invalidation: "竞价明显弱", action: "确认后观察",
  outcome: {status: "unresolved", evidence: "缺少竞价记录"},
}]}, "2026-12-10", true);
assert.match(previous, /2026-12-09 预案回看/);
assert.match(previous, /value="unresolved" selected/);
assert.match(previous, /缺少竞价记录/);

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
