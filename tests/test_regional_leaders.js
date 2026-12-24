const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const start = source.indexOf("function escapeHTML");
const end = source.indexOf("async function loadRegionalLeaders");
const context = vm.createContext({state: {regionalLeaderRegion: "", regionalLeadersError: ""}, URLSearchParams});
vm.runInContext(source.slice(start, end), context);
vm.runInContext(source.slice(source.indexOf("function regionLabel"), source.indexOf("function nameInitials")), context);

const data = {
  current_date: "2026-12-24",
  trading_days: 1,
  history: [],
  current: [
    {province: "浙江省", max_pct_change: 20, rows: [
      {date: "2026-12-24", code: "300001", name: "创业板甲", boards: 1, pct_change: 20},
    ]},
    {province: "广东省", max_pct_change: 10, rows: [
      {date: "2026-12-24", code: "000001", name: "主板甲", boards: 3, pct_change: 10},
      {date: "2026-12-24", code: "000002", name: "主板乙", boards: 2, pct_change: 10},
    ]},
  ],
};

const html = context.renderRegionalLeaders(data);
assert.equal((html.match(/class="regional-leader-region"/g) || []).length, 2);
assert.match(html, /浙江[\s\S]*最高涨幅 20\.00%/);
assert.match(html, /广东[\s\S]*最高涨幅 10\.00%/);
assert.match(html, /创业板甲/);
assert.match(html, /主板甲/);
assert.match(html, /主板乙/);
assert.match(html, /value="浙江"[^>]*>浙江（20\.00%）/);
assert.match(html, /value="广东"[^>]*>广东（10\.00%）/);
assert.match(html, /仅显示所选交易日各地域涨停股票中涨幅最高的股票/);
assert.doesNotMatch(html, /近 30 个交易日/);

context.state.regionalLeaderRegion = "广东";
const selected = context.renderRegionalLeaders(data);
assert.equal(context.filteredRegionalLeaderGroups(data).length, 1);
assert.match(selected, /主板甲/);
assert.match(selected, /主板乙/);
assert.doesNotMatch(selected, /创业板甲/);

context.state.regionalLeaderRegion = "";
const missing = context.renderRegionalLeaders({...data, current: []});
assert.match(missing, /当天暂无可统计的涨停记录/);
console.log("Regional leaders show current-day highest-change stocks and annotate region filters.");
