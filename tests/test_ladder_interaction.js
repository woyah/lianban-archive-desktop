const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../web/app.js"),"utf8");
function setup() {
 const handlers={},globalHandlers={},calls=[];
 let generation={},present=new Set();
 const area={addEventListener:(type,fn)=>handlers[type]=fn,contains:node=>present.has(node),querySelector:()=>generation};
 const context=vm.createContext({document:{addEventListener:(type,fn)=>globalHandlers[type]=fn},
  setDailyLadderHighlight:(_area,kind="",value="")=>calls.push([kind,value])});
 vm.runInContext(source.slice(source.indexOf("function bindDailyLadder"),source.indexOf("function toggleIndustryCellSort")),context);
 context.bindDailyLadder(area);
 const node=(kind,value)=>{const n={dataset:{ladderKind:kind,ladderValue:value},closest:selector=>selector==="[data-ladder-kind]"?n:null,blur(){}};present.add(n);return n;};
 const a=node("industry","电力"),b=node("region","广西"),peer=node("industry","电力");
 const event=(target,relatedTarget=null)=>({target,relatedTarget,pointerType:"mouse"});
 return {handlers,globalHandlers,calls,a,b,peer,area,event,revision(){generation.dataset={ladderRevision:"1"};},render(){generation={};present=new Set();},node};
}
test("moving inside a badge or between equal attributes never reapplies the same card highlight",()=>{
 const {handlers,calls,a,peer,event}=setup();
 handlers.pointerover(event(a));
 handlers.pointerout(event(a,a));handlers.pointerover(event(a,a));
 handlers.pointerout(event(a,peer));handlers.pointerover(event(peer,a));
 assert.deepEqual(calls,[["industry","电力"]]);
 handlers.pointerout(event(peer));assert.deepEqual(calls.at(-1),["",""]);
 assert.equal(calls.length,2);
});
test("click pin ignores unrelated pointer chatter until an explicit new selection or outside dismissal",()=>{
 const {handlers,globalHandlers,calls,a,b,event}=setup();
 handlers.pointerover(event(a));globalHandlers.click(event(a));
 const before=calls.length;
 for(let i=0;i<50;i++){handlers.pointerout(event(a,b));handlers.pointerover(event(b));handlers.pointerout(event(b));}
 assert.equal(calls.length,before,"pinned groups do no repeated whole-ladder work");
 globalHandlers.click(event(b));assert.deepEqual(calls.at(-1),["region","广西"]);
 globalHandlers.click(event({closest:()=>null}));assert.deepEqual(calls.at(-1),["",""]);
});
test("keyboard focus resumes after pointer preview leaves, and touch does not create hover",()=>{
 const {handlers,calls,a,b,event}=setup();
 handlers.focusin(event(a));handlers.pointerover(event(b));handlers.pointerout(event(b));
 assert.deepEqual(calls.at(-1),["industry","电力"]);
 handlers.focusout(event(a));assert.deepEqual(calls.at(-1),["",""]);
 const before=calls.length;
 handlers.pointerover({...event(b),pointerType:"touch"});
 assert.equal(calls.length,before);
});
test("a replaced ladder discards a prior pin even when its semantic attribute still exists",()=>{
 const {handlers,globalHandlers,calls,a,event,render,node}=setup();
 globalHandlers.click(event(a));render();const replacement=node("region","广西");
 handlers.pointerover(event(replacement));assert.deepEqual(calls.at(-1),["region","广西"]);
 handlers.pointerout(event(replacement));assert.deepEqual(calls.at(-1),["",""]);
});

test("asynchronous F10 membership updates invalidate only the current preview",()=>{
 const {handlers,calls,a,event,revision}=setup();handlers.pointerover(event(a));revision();
 handlers.ladderattributeschange();assert.equal(calls.length,2);
 handlers.ladderattributeschange();assert.equal(calls.length,2,"unchanged data does no more work");
});
test("Escape cancels a pure pointer preview even when keyboard focus is elsewhere",()=>{
 const {handlers,globalHandlers,calls,a,event}=setup();handlers.pointerover(event(a));
 globalHandlers.keydown({...event({closest:()=>null}),key:"Escape"});
 assert.deepEqual(calls.at(-1),["",""]);
});
test("keyboard navigation takes over a stationary pointer preview until the pointer selects another attribute",()=>{
 const {handlers,calls,a,b,event}=setup();
 handlers.pointerover(event(a));handlers.focusin(event(b));
 assert.deepEqual(calls.at(-1),["region","广西"]);
 handlers.pointerout(event(a));assert.deepEqual(calls.at(-1),["region","广西"]);
 handlers.pointerover(event(a));assert.deepEqual(calls.at(-1),["industry","电力"]);
 handlers.pointerout(event(a));assert.deepEqual(calls.at(-1),["region","广西"]);
});
