// Real-browser regression. Requires Playwright and Chrome; all API data is synthetic.
// Optional: LIANBAN_PLAYWRIGHT_MODULE, LIANBAN_CHROMIUM_EXECUTABLE, LIANBAN_UI_SCREENSHOT_DIR.
const {chromium} = require(process.env.LIANBAN_PLAYWRIGHT_MODULE || 'playwright');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname, '../..');
const output = process.env.LIANBAN_UI_SCREENSHOT_DIR || require('node:os').tmpdir();
const version = JSON.parse(fs.readFileSync(path.join(root, 'VERSION.json'), 'utf8')).version;
const rows=[
  {code:'000001',name:'华阳国际',boards:5,tags:['电网设备','机器人'],initials:'HYGJ',registered_province:'广西壮族自治区',first_time:'09:31:00',date:'2026-12-04'},
  {code:'000002',name:'海洋王',boards:2,tags:['光伏'],initials:'HYW',registered_province:'广西壮族自治区',first_time:'09:35:00',date:'2026-12-04'},
  {code:'000003',name:'合源制造',boards:1,tags:['电力','光伏'],initials:'XXHYZ',registered_province:'广东省',first_time:'09:41:00',date:'2026-12-04'},
  {code:'000004',name:'资料待补',boards:2,tags:[],initials:'',registered_province:null,first_time:null,date:'2026-12-04'},
  {code:'000005',name:'医药样本',blacklisted:true,boards:2,tags:['医药'],initials:'YY',registered_province:'浙江省',first_time:'09:30:00',date:'2026-12-04'},
];
const suspended={code:'000006',name:'停牌样本',boards:3,tags:['电网设备'],initials:'CCJG',registered_province:'广东省',suspended:true,board_date:'2026-12-03',resume_date:null,date:'2026-12-04'};
const firstBoardCohort={date:'2026-12-01',stocks:[rows[0],rows[2]].map(({code,name})=>({code,name}))};
rows[0].first_board_cohorts=[firstBoardCohort];
rows[2].first_board_cohorts=[firstBoardCohort];
const hierarchy=[{name:'电网设备',parent:'电力'}];
const data={date:'2026-12-04',rows,suspended_rows:[suspended],stats:{total:5,first_boards:1,consecutive:4,max_boards:5},suspension_status:'ok',sector_pending:false};
const meta={latest_date:'2026-12-05',latest_limit_ups:[{code:'000002',boards:4}],dates:['2026-12-04','2026-12-05'],minute_dates:['2026-12-04','2026-12-05'],available_start:'2026-12-04',available_end:'2026-12-04',coverage:{days:1,records:5,status:'ok'},tag_hierarchy:hierarchy,app_version:{channel:'共享版',version},capabilities:{edit_tags:true,edit_notes:false,manage_tags:false,personal_preferences:false,limit_down:true}};
const brokenRows=[{date:'2026-12-04',code:'000007',name:'炸板样本',market:'深市主板',boards:0,stock_type:'broken',close:10.2,pct_change:2,first_time:'09:32:00',broken_time:'14:21:00',tags:['电力']}];
(async()=>{
  const browser=await chromium.launch({headless:true,...(process.env.LIANBAN_CHROMIUM_EXECUTABLE ? {executablePath:process.env.LIANBAN_CHROMIUM_EXECUTABLE} : {channel:"chrome"})});
  try {
    const page=await browser.newPage({viewport:{width:1440,height:1100},deviceScaleFactor:1});
    const pageErrors=[], unexpectedAPIs=[]; let brokenPoolRequests=0; page.on('pageerror',e=>pageErrors.push(e.message));
    const html=fs.readFileSync(path.join(root,'web/index.html'),'utf8');
    await page.route('**/*', async route=>{
      const url=new URL(route.request().url());
      if(url.hostname!=='ladder.test') return route.abort();
      if(url.pathname==='/') return route.fulfill({status:200,contentType:'text/html',body:html});
      if(url.pathname.startsWith('/api/')) {
        let payload;
        if(url.pathname==='/api/meta') payload=meta;
        else if(url.pathname==='/api/date') payload=data;
        else if(url.pathname==='/api/date/stock-industries') payload={industries:Object.fromEntries(rows.map(row=>[row.code,{name:'测试行业'}]))};
        else if(url.pathname==='/api/regional-leaders') {
          const day=url.searchParams.get('date');
          const groups=[
            {province:'广西壮族自治区',boards:5,rows:[rows[0]]},
            {province:'广东省',boards:1,rows:[rows[2]]},
          ].filter(group=>day==='2026-12-04'||group.province==='广东省');
          payload={start_date:'2026-11-01',end_date:day,current_date:day,trading_days:30,
            history:groups.map(group=>({...group,rows:group.rows.map(row=>({...row,date:'2026-11-20'}))})),
            current:groups.map(group=>({...group,rows:group.rows.map(row=>({...row,date:day}))}))};
        }
        else if(url.pathname==='/api/date/limit-down') payload={date:data.date,data_status:'ok',stats:{total:0},rows:[]};
        else if(url.pathname==='/api/intraday/broken-pool') {brokenPoolRequests++;payload={date:data.date,broken_pool:{needs_collection:false,source:'炸板池',fetched_at:'2026-12-04T15:10:00+08:00'},rows:brokenRows};}
        else if(url.pathname==='/api/site-links') payload={links:{}};
        else if(url.pathname==='/api/shareholder-alerts') payload={rows:[]};
        else if(url.pathname==='/api/intraday/stock') payload={date:data.date,stock:rows.find(row=>row.code===url.searchParams.get('code')),previous_close:10,points:[],auction:{status:'unavailable',points:[]},needs_collection:false};
        else {unexpectedAPIs.push(url.pathname);return route.fulfill({status:404,contentType:'application/json',body:JSON.stringify({error:'Unmocked test endpoint'})});}
        return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(payload)});
      }
      const file=path.join(root,'web',decodeURIComponent(url.pathname));
      if(!file.startsWith(path.join(root,'web')+path.sep)||!fs.existsSync(file)) return route.fulfill({status:404,body:''});
      const mime=file.endsWith('.css')?'text/css':file.endsWith('.js')?'application/javascript':file.endsWith('.woff2')?'font/woff2':'application/octet-stream';
      return route.fulfill({status:200,contentType:mime,body:fs.readFileSync(file)});
    });
    await page.goto('http://ladder.test/?date=2026-12-04');
    await page.waitForFunction(()=>document.querySelectorAll('.daily-ladder-stock').length===6);
    assert.equal(await page.locator('#error-banner').isVisible(),false,'the complete application initializes successfully');
    const codes=()=>page.locator('.daily-ladder-stock').evaluateAll(nodes=>nodes.map(node=>node.dataset.cardCode));
    assert.deepEqual(await codes(),['000001','000006','000005','000002','000004','000003']);
    assert.equal(await page.locator('#date-layout-picker').evaluate(node=>node.open),false,'optional matrix controls start collapsed');
    assert.equal(await page.locator('[data-grouping=ladder]').getAttribute('aria-pressed'),'true','daily ladder stays the default layout');
    assert.equal(await page.locator('.industry-board').count(),0,'initial daily details contain no matrix');
    for (const [code, statusClass] of [['000002','latest-limit-up'], ['000005','blacklisted-stock']]) {
      const expected = await page.evaluate(statusClass => {
        const reference = document.createElement('li');
        reference.className = `industry-stock ${statusClass}`;
        document.body.append(reference);
        const background = getComputedStyle(reference).backgroundColor;
        reference.remove();
        return background;
      }, statusClass);
      const actual = await page.locator(`.daily-ladder-stock[data-card-code="${code}"]`).evaluate(node=>getComputedStyle(node).backgroundColor);
      assert.equal(actual, expected, `the ladder preserves the existing ${statusClass} background`);
    }
    const highCodes=()=>page.locator('.daily-ladder-stock.is-ladder-highlighted').evaluateAll(nodes=>nodes.map(node=>node.dataset.cardCode).sort());
    const cohortBadges=page.locator('.daily-first-board-cohort');
    assert.equal(await cohortBadges.count(),2);
    assert.match(await cohortBadges.first().getAttribute('title'),/华阳国际（000001）.*合源制造（000003）/);
    assert.equal(await cohortBadges.first().textContent(),'同批首板 · 12-01');
    await cohortBadges.first().hover();
    assert.deepEqual(await highCodes(),['000001','000003']);
    await page.mouse.move(2,2);
    await cohortBadges.last().focus();
    assert.deepEqual(await highCodes(),['000001','000003'],'cohort keyboard focus matches the same dated batch');
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('.is-ladder-dimmed,.is-ladder-highlighted').count(),0);
    await page.locator('[data-ladder-kind="industry"][data-ladder-value="电力"]').first().hover();
    assert.deepEqual(await highCodes(),['000001','000003','000006']);
    await page.waitForFunction(()=>Number(getComputedStyle(document.querySelector('.daily-ladder-stock[data-card-code="000002"]')).opacity)<0.5);
    await page.mouse.move(2,2);
    assert.equal(await page.locator('.is-ladder-dimmed,.is-ladder-highlighted').count(),0,'moving away restores all stocks');
    await page.locator('[data-ladder-kind="region"][data-ladder-value="广西"]').first().focus();
    assert.deepEqual(await highCodes(),['000001','000002'],'keyboard focus shares the same highlighting');
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('.is-ladder-dimmed,.is-ladder-highlighted').count(),0);
    await page.locator('[data-ladder-kind="pinyin"][data-ladder-value="HY"]').first().hover();
    assert.deepEqual(await highCodes(),['000001','000002','000003']);
    const industryBadge=page.locator('[data-ladder-kind="industry"][data-ladder-value="电力"]').first();
    const regionBadge=page.locator('[data-ladder-kind="region"][data-ladder-value="广西"]').first();
    await industryBadge.click();
    await page.mouse.move(2,2);
    assert.deepEqual(await highCodes(),['000001','000003','000006'],'click pins the related stocks after leaving');
    await regionBadge.hover();
    assert.deepEqual(await highCodes(),['000001','000003','000006'],'hovering another badge does not replace a pinned selection');
    await page.locator('.daily-ladder-stock[data-card-code="000002"] .row-stock-code').click();
    assert.deepEqual(await highCodes(),['000001','000003','000006'],'clicking a non-attribute part of any stock card keeps the selection');
    await regionBadge.click();
    await page.mouse.move(2,2);
    assert.deepEqual(await highCodes(),['000001','000002'],'clicking another attribute switches the pinned group');
    await regionBadge.click();
    await page.mouse.move(2,2);
    assert.deepEqual(await highCodes(),['000001','000002'],'repeated clicks keep the same group pinned');
    await page.locator('.daily-ladder-summary').click();
    assert.equal(await page.locator('.is-ladder-dimmed,.is-ladder-highlighted').count(),0,'clicking outside cards clears the selection');
    await industryBadge.hover();
    await page.mouse.move(2,2);
    assert.equal(await page.locator('.is-ladder-dimmed,.is-ladder-highlighted').count(),0,'hover is temporary again after outside dismissal');
    await cohortBadges.first().click();
    await page.locator('.intro-description').evaluate(node=>node.addEventListener('click',event=>event.stopPropagation(),{once:true}));
    await page.locator('.intro-description').click();
    assert.equal(await page.locator('.is-ladder-dimmed,.is-ladder-highlighted').count(),0,'outside clicks still clear when other controls stop bubbling');
    await regionBadge.focus();
    await page.keyboard.press('Enter');
    await page.locator('.daily-ladder-stock[data-card-code="000002"] .row-stock-code').click();
    assert.deepEqual(await highCodes(),['000001','000002'],'keyboard activation pins independently of focus');
    await regionBadge.focus();
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('.is-ladder-dimmed,.is-ladder-highlighted').count(),0,'Escape releases a pinned selection');
    await regionBadge.click();
    await page.mouse.move(2,2);
    await page.locator('#date-detail-up').focus();
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('.is-ladder-dimmed,.is-ladder-highlighted').count(),0,'Escape also releases a pin after keyboard focus leaves the card area');
    await cohortBadges.first().click();
    await page.locator('#daily-ladder-filter-industry').selectOption('光伏');
    assert.deepEqual(await codes(),['000002','000003']);
    assert.equal(await page.locator('.is-ladder-dimmed,.is-ladder-highlighted').count(),0,'filter rendering clears pinned highlights');
    await page.locator('[data-ladder-kind="region"][data-ladder-value="广西"]').first().hover();
    assert.deepEqual(await highCodes(),['000002'],'a removed pinned badge cannot override a new hover after rendering');
    await page.mouse.move(2,2);
    assert.equal(await page.locator('.is-ladder-dimmed,.is-ladder-highlighted').count(),0);

    await page.locator('#daily-ladder-filter-region').selectOption('广西');
    assert.deepEqual(await codes(),['000002']);
    assert.equal(await page.locator('#date-result-count-up').textContent(),'1');
    await page.locator('#daily-ladder-filter-industry').selectOption('医药');
    assert.deepEqual(await codes(),[]);
    assert.match(await page.locator('#daily-ladder-results').textContent(),/没有符合筛选条件/);
    await page.locator('[data-ladder-reset]').click();
    assert.equal((await codes()).length,6);
    assert.equal(await page.locator('#daily-ladder-filter-region').inputValue(),'');
    await page.locator('#daily-ladder-filter-name').pressSequentially('海洋');
    assert.deepEqual(await codes(),['000002'],'partial Chinese names filter immediately');
    assert.equal(await page.locator('#daily-ladder-filter-name').evaluate(node=>document.activeElement===node),true);
    await page.locator('#daily-ladder-filter-code').pressSequentially('000002');
    await page.locator('#daily-ladder-filter-industry').selectOption('光伏');
    await page.locator('#daily-ladder-filter-region').selectOption('广西');
    assert.deepEqual(await codes(),['000002'],'all four filters intersect');
    await page.locator('#daily-ladder-filter-code').press('Home');
    await page.keyboard.type('1');
    assert.deepEqual(await codes(),[]);
    assert.equal(await page.locator('#daily-ladder-filter-code').inputValue(),'1000002');
    assert.equal(await page.locator('#daily-ladder-filter-code').evaluate(node=>node.selectionStart),1,'rerender retains the insertion caret');
    await page.locator('[data-ladder-reset]').click();
    await page.locator('#daily-ladder-filter-name').evaluate(node=>{
      node.focus();
      node.dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true}));
      node.value='海';
      node.dispatchEvent(new InputEvent('input',{bubbles:true,isComposing:true}));
      if(!node.isConnected) throw new Error('IME field was replaced before composition completed');
    });
    assert.equal((await codes()).length,6,'Chinese composition does not prematurely filter');
    await page.locator('#daily-ladder-filter-name').dispatchEvent('compositionend',{data:'海'});
    assert.deepEqual(await codes(),['000002'],'completed Chinese composition filters results');
    await page.locator('#date-layout-picker > summary').click();
    await page.locator('[data-grouping=industry]').click();
    await page.waitForSelector('.industry-board');
    assert.equal(new URL(page.url()).searchParams.get('layout'),'industry','optional matrix selection is navigable');
    assert.equal(await page.locator('[data-grouping=industry]').getAttribute('aria-pressed'),'true');
    assert.equal(await page.locator('.daily-ladder').count(),0);
    assert.equal(await page.locator('#daily-ladder-filter-name').inputValue(),'海','matrix keeps the existing stock filters');
    await page.locator('#date-detail-region').click();
    await page.waitForSelector('#regional-leader-filter-region');
    assert.ok(await page.locator('.regional-leader-stocks .daily-ladder-stock').count()>0,'regional leader stocks use the daily ladder stock card');
    assert.equal(await page.locator('#date-layout-picker').isVisible(),false,'regional leaders use their independent controls');
    await page.locator('#date-detail-up').click();
    await page.waitForSelector('.industry-board');
    assert.equal(await page.locator('[data-grouping=industry]').getAttribute('aria-pressed'),'true','returning restores the optional matrix');
    await page.locator('[data-grouping=ladder]').click();
    await page.waitForSelector('.daily-ladder');
    assert.equal(new URL(page.url()).searchParams.has('layout'),false,'default ladder needs no layout parameter');
    assert.equal(await page.locator('#daily-ladder-filter-name').inputValue(),'海');
    await page.locator('#date-detail-region').click();
    await page.waitForSelector('#regional-leader-filter-region');
    assert.equal(await page.locator('.regional-leader-region').count(),2);
    await page.locator('#regional-leader-filter-region').selectOption('广西');
    assert.equal(await page.locator('.regional-leader-region').count(),1);
    assert.equal(await page.locator('.regional-leader-card').count(),2,'selected region keeps both scopes');
    assert.equal(await page.locator('#date-result-count-region').textContent(),'1');
    await page.locator('#date-detail-up').click();
    assert.equal(await page.locator('#daily-ladder-filter-name').inputValue(),'海','regional filters do not change stock filters');
    await page.locator('#date-detail-down').click();
    await page.waitForSelector('.daily-ladder-stock');
    assert.ok(await page.locator('.daily-ladder-stock').count()>0,'limit-down stocks use the daily ladder stock card');
    await page.locator('#date-detail-broken').click();
    await page.waitForFunction(()=>document.querySelector('.daily-ladder-stock[data-card-code="000007"]'));
    assert.equal(brokenPoolRequests,1,'opening broken-board details collects the selected date once');
    assert.equal(await page.locator('#date-result-count-broken').textContent(),'1');
    await page.locator('#date-detail-region').click();
    assert.equal(await page.locator('#regional-leader-filter-region').inputValue(),'广西');
    await page.locator('#next-date').click();
    await page.waitForFunction(()=>document.querySelector('#regional-leader-results')?.textContent.includes('可切换地域或清空筛选'));
    assert.equal(await page.locator('#date-result-count-region').textContent(),'0');
    assert.equal(await page.locator('#regional-leader-filter-region').inputValue(),'广西');
    await page.locator('[data-regional-reset]').click();
    assert.equal(await page.locator('.regional-leader-region').count(),1);
    await page.setViewportSize({width:390,height:844});
    assert.ok(await page.locator('.regional-leaders').evaluate(node=>node.scrollWidth<=node.clientWidth+1),'regional filter fits on mobile');
    await page.locator('#date-detail-up').click();
    await page.locator('[data-ladder-reset]').click();
    assert.equal(await page.locator('#daily-ladder-filter-name').inputValue(),'');
    assert.equal(await page.locator('#daily-ladder-filter-code').inputValue(),'');
    await page.setViewportSize({width:1440,height:1100});
    await page.evaluate(()=>document.fonts.ready);
    await page.locator('#date-results-panel').screenshot({path:path.join(output,'lianban-daily-ladder-desktop.png')});
    const industryColor=await page.locator('[data-ladder-kind="industry"][data-ladder-value="电力"]').first().evaluate(node=>getComputedStyle(node).backgroundColor);
    const regionColor=await page.locator('[data-ladder-kind="region"][data-ladder-value="广西"]').first().evaluate(node=>getComputedStyle(node).backgroundColor);
    assert.notEqual(industryColor,regionColor,'industry and region metadata are independently colored');
    await page.setViewportSize({width:390,height:844});
    const overflow=await page.locator('.daily-ladder').evaluate(node=>({scroll:node.scrollWidth,client:node.clientWidth}));
    assert.ok(overflow.scroll<=overflow.client+1,`mobile ladder overflow ${JSON.stringify(overflow)}`);
    await page.locator('#date-results-panel').screenshot({path:path.join(output,'lianban-daily-ladder-mobile.png')});
    const interactionWork = await page.evaluate(() => {
      const area=document.querySelector('#date-table-area');
      const list=area.querySelector('.daily-ladder-stocks');
      const reference=area.querySelector('.daily-ladder-stock');
      for(let i=0;i<200;i++) {
        const card=reference.cloneNode(true);card.dataset.cardCode=String(100000+i);
        const plot=document.createElementNS('http://www.w3.org/2000/svg','svg');
        plot.setAttribute('viewBox','0 0 600 120');
        const line=document.createElementNS(plot.namespaceURI,'path');
        line.setAttribute('d',Array.from({length:240},(_,n)=>`${n?'L':'M'}${n*2},${30+n%43}`).join(' '));
        line.setAttribute('fill','none');line.setAttribute('stroke','currentColor');plot.append(line);card.append(plot);list.append(card);
      }
      const ladder=area.querySelector('.daily-ladder');ladder.replaceWith(ladder.cloneNode(true));
      const first=area.querySelector('[data-ladder-kind="industry"][data-ladder-value="电力"]');
      const other=area.querySelector('[data-ladder-kind="region"]');
      const child=document.createElement('span');child.textContent=first.textContent;first.replaceChildren(child);
      const query=area.querySelectorAll;let scans=0;
      area.querySelectorAll=function(selector){if(selector==='.daily-ladder-stock')scans++;return query.call(this,selector);};
      const point=(type,target,relatedTarget=null)=>target.dispatchEvent(new PointerEvent(type,{bubbles:true,pointerType:'mouse',relatedTarget}));
      const start=performance.now();
      try {
        point('pointerover',first);
        for(let n=0;n<50;n++){point('pointerout',first,child);point('pointerover',child,first);}
        const nested=scans;
        first.click();
        for(let n=0;n<50;n++){point('pointerout',first,other);point('pointerover',other);point('pointerout',other);}
        const pinned=scans;
        const style=getComputedStyle(area.querySelector('.is-ladder-dimmed'));
        const filter=style.filter, transition=style.transitionProperty;
        area.querySelector('.daily-ladder-summary').click();
        return {cards:query.call(area,'.daily-ladder-stock').length,nested,pinned,cleared:scans,
          elapsed_ms:Math.round((performance.now()-start)*100)/100,filter,transition};
      } finally {area.querySelectorAll=query;}
    });
    assert.equal(interactionWork.nested,1,'100 nested pointer transitions apply a highlight once');
    assert.equal(interactionWork.pinned,1,'150 pointer transitions under a pin never rescan cards');
    assert.equal(interactionWork.cleared,2,'outside dismissal clears all cards in one pass');
    assert.equal(interactionWork.filter,'none','SVG plots are not repainted through a whole-card color filter');
    assert.ok(!interactionWork.transition.split(',').map(s=>s.trim()).includes('opacity'),'restoration has no delayed opacity fade');
    console.log('Attribute highlight stress:',JSON.stringify(interactionWork));
    assert.deepEqual(pageErrors,[]);
    assert.deepEqual(unexpectedAPIs,[],'only expected local test endpoints are requested');
    console.log('Browser PASS: stock and regional filters; four-condition intersections; IME/caret; date changes; empty/reset; counts; hover/focus; desktop/mobile fit.');
    console.log('Screenshots:',output);
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
