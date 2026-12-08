// Preserve the developer ladder while adding persistent cohort notes and filtered EBK export.
const test = require("node:test"), assert = require("node:assert/strict");
const fs = require("node:fs"), vm = require("node:vm"), path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const day="2026-12-08", first="2026-12-07";
function setup() {
 const state={tab:"date",dateDetail:"up",grouping:"ladder",meta:{latest_date:day,capabilities:{edit_notes:true}},
  dailyLadderFilters:{name:"甲"}};
 const context=vm.createContext({state,canEditNotes:()=>true});
 vm.runInContext(source.slice(source.indexOf("function escapeHTML"),source.indexOf("function debounce")),context);
 vm.runInContext(source.slice(source.indexOf("function stockTags"),source.indexOf("function renderTagEditor")),context);
 return context;
}
const rows=[{code:"600001",name:"甲",boards:2,date:day,first_board_date:"2026-12-04",tags:["电力"],initials:"J"},
 {code:"600002",name:"乙",boards:2,date:day,first_board_date:first,tags:["机器人"],initials:"Y"}];
test("ladder filters preserve the full tier's note identity and existing stock attributes",()=>{
 const context=setup();
 const html=context.renderDailyLadder(rows,{day,firstBoardNotes:{[first]:"保持同批备注"}});
 assert.match(html,/data-tier-note="2026-12-07\/up"/);
 assert.match(html,/保持同批备注/);
 assert.doesNotMatch(html,/data-tier-note="2026-12-04\/up"/);
 assert.equal((html.match(/data-card-code=/g)||[]).length,1);
 assert.match(html,/data-ladder-tags=/);
 assert.match(html,/data-export-industry-ebk/);
});
test("EBK uses the same intersection of ladder filters while keeping all data immutable",()=>{
 const context=setup(), original=JSON.stringify(rows);
 const files=context.industryEbkExportData({date:day,rows},false).files;
 assert.equal(files.size,1);
 assert.equal(files.get("电力").content,"1600001\r\n");
 assert.equal(JSON.stringify(rows),original);
 context.state.dateDetail="down";
 assert.equal(context.industryEbkExportData({date:day,rows},true).files.size,2,"up-ladder filters do not hide down stocks");
});

test("focused multi-stock profile opens that stock's combined auction and day chart",()=>{
 let listener, opened;
 const wanted={stock:{code:"600002"},points:[{time:"09:30",price:10}]};
 const context=vm.createContext({$:()=>({addEventListener:(_event,fn)=>listener=fn}),
   minuteSingleDetail:()=>null,minuteProfileStock:()=>wanted.stock,
   minuteChartDetail:code=>code==="600002"?wanted:null,
   StockCardCharts:{openDetail:detail=>opened=detail}});
 const start=source.indexOf('$("minute-stock-focus").addEventListener');
 vm.runInContext(source.slice(start,source.indexOf('$("minute-stock-history").addEventListener',start)),context);
 listener();
 assert.equal(opened,wanted);
});
