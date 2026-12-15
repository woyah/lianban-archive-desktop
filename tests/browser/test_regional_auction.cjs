// Offline, synthetic regression for the two independent date views.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require(process.env.LIANBAN_PLAYWRIGHT_MODULE || 'playwright');
const root = path.resolve(__dirname, '../../web');
const days = Array.from({length:20}, (_, i) => `2026-11-${String(2 + i + 2 * Math.floor(i / 5)).padStart(2,'0')}`);
const latest = days.at(-1);
const regions = ['广东', '浙江', '江苏', '上海', '北京', '广西', '云南'].map((name, i) => ({
  name, counts: days.map((_, d) => i === 6 ? 0 : (8 - i) * 2 + d % 3),
  heights: days.map((_, d) => i === 6 ? 0 : 7 - i + d % 2),
  hot: days.map((_, d) => [{name:`${name}概念${d}`, category:'concept', count:1}]),
}));
const meta = {latest_date:latest, dates:days, minute_dates:days, available_start:days[0], available_end:latest,
  coverage:{days:20,records:20,status:'ok'}, capabilities:{limit_down:false,edit_tags:false,edit_notes:false,personal_preferences:false}};
const quote = {time:'09:24:57', side:'buy', price:12.31, volume:10000000, amount:123100000};
const stock = {date:latest, code:'000001', name:'示例股份', initials:'SLGF', registered_province:'广西壮族自治区',
  boards:2, match_price:12.34, match_volume:5600, broken_time:'10:15', unmatched:quote};
const sell = {...quote, side:'sell', volume:10000, amount:123100};
const stocks = [stock, {...stock,code:'000002',name:'示例科技',registered_province:'浙江省',unmatched:sell},
  {...stock,code:'000003',name:'示例能源',registered_province:'河南省',unmatched:{...quote,side:'none',volume:0,amount:0}},
  {...stock,code:'000004',name:'示例制造',registered_province:'广东省',unmatched:null}];
(async () => {
  const browser = await chromium.launch({headless:true, ...(process.env.LIANBAN_CHROMIUM_EXECUTABLE ? {executablePath:process.env.LIANBAN_CHROMIUM_EXECUTABLE} : {})});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:1000}});
    page.setDefaultTimeout(7000);
    const errors = [];
    let supplements = 0;
    let chartQuote = null;
    const batchRequests = [];
    let batch = false, finishPending;
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.hostname !== 'region.test') return route.abort();
      const day = url.searchParams.get('date') || latest;
      if (url.pathname.startsWith('/api/')) {
        if (url.pathname === '/api/intraday/auction-unmatched') {
          assert.equal(route.request().method(), 'POST');
          if (batch) {
            const {date,code} = route.request().postDataJSON();
            assert.equal(date, latest);
            batchRequests.push(code);
            if (batch === 'wait') return new Promise(resolve => {
              finishPending = () => resolve(route.fulfill({json:{date,code,unmatched:quote}}));
            });
            return route.fulfill({json:{date,code,unmatched:quote}});
          }
          assert.deepEqual(route.request().postDataJSON(), {date:latest,code:'000004'});
          if (!supplements++) return route.fulfill({status:400,json:{error:'快照暂缺'}});
          return route.fulfill({json:{date:latest,code:'000004',unmatched:quote}});
        }
        const card = stocks.find(item => item.code === url.searchParams.get('code')) || stock;
        const responses = {
          '/api/meta':meta, '/api/site-links':{links:[]}, '/api/shareholder-alerts':{rows:[]},
          '/api/date':{date:day,rows:[],stats:{total:0,first_boards:0,consecutive:0,max_boards:0}},
          '/api/date/limit-up-insights':{date:day,days,regions,archive_complete:true,sector_coverage:'ok'},
          '/api/date/auction-one-price':day === latest ? {date:day,status:'partial',rows:stocks,coverage:{checked_count:4,candidate_count:5,accepted_count:4}}
            : {date:day,status:'missing',rows:[],available_through:latest},
          '/api/regional-leaders':{current_date:day,history:[],current:[]}, '/api/review':{date:day,editable:false},
          '/api/intraday/broken-pool':{date:day,rows:[],broken_pool:{}}, '/api/date/stock-industries':{industries:{}},
          '/api/intraday/stock':{date:day,stock:card,points:[],auction:{points:[],unmatched:day !== latest ? {...sell,time:'09:25:00'} : chartQuote || card.unmatched}},
        };
        if (!(url.pathname in responses)) errors.push(url.pathname);
        return route.fulfill({json:responses[url.pathname] || {}});
      }
      const asset = path.join(root, url.pathname === '/' ? 'index.html' : url.pathname);
      if (!asset.startsWith(root + path.sep) || !fs.existsSync(asset)) return route.fulfill({status:404,body:''});
      return route.fulfill({path:asset});
    });
    await page.goto(`http://region.test/?date=${latest}`);
    const openFlow = async () => {
      await page.locator('#date-detail-flow').click();
      await page.waitForSelector('.regional-flow-chart');
    };
    await openFlow();
    const picker = page.locator('[data-flow-region-picker] > summary');
    await picker.click();
    await page.locator('[data-flow-clear-regions]').click();
    await page.locator('#date-detail-up').click();
    await openFlow();
    assert.equal(await page.locator('[data-flow-region-count]').textContent(), '0 / 7 个');
    assert.ok((await page.locator('[data-flow-detail]').allTextContents()).every(text => text.includes('暂未选择地域')));
    await picker.click();
    for (const region of ['浙江','广西']) await page.locator(`[data-flow-region-choice][value="${region}"]`).check();
    await picker.click();
    await page.reload();
    await openFlow();
    assert.equal(await page.locator('[data-flow-region-count]').textContent(), '2 / 7 个');
    for (const metric of ['counts','heights']) {
      const plot = page.locator(`[data-regional-metric="${metric}"]`);
      const details = page.locator(`[data-flow-detail="${metric}"]`);
      await plot.evaluate(node => {
        const chart = echarts.getInstanceByDom(node);
        chart.setOption({animation:false});
        chart.dispatchAction({type:'dataZoom', dataZoomIndex:1, start:50, end:100});
      });
      await page.evaluate(() => loadDate({quiet:true}));
      assert.ok(await plot.evaluate(node => echarts.getInstanceByDom(node).getOption().dataZoom[1].start >= 49));
      for (const [name, index] of [['广西',16],['浙江',16],['广西',13]]) {
        const [x,y] = await plot.evaluate((node, {name,index}) => {
          const chart = echarts.getInstanceByDom(node);
          const series = chart.getOption().series.find(item => item.name === name);
          return chart.convertToPixel({gridIndex:0}, [index,series.data[index]]);
        }, {name,index});
        await plot.hover({position:{x:x+4,y}});
        const text = await details.textContent();
        assert.ok(text.includes(`${days[index]} · ${name}`) && text.includes(`${name}概念${index}`), `${metric} ${name} day ${index}: ${text}`);
      }
      const legend = await plot.evaluate(node => {
        const chart = echarts.getInstanceByDom(node);
        const label = chart.getZr().storage.getDisplayList().find(item => item.style?.text === '浙江');
        const box = label.getBoundingRect();
        return label.transformCoordToGlobal(box.x + box.width / 2, box.y + box.height / 2);
      });
      await plot.hover({position:{x:legend[0], y:legend[1]}});
      assert.ok((await details.textContent()).includes('· 浙江'), 'hovering a legend also identifies its region');
    }
    await page.locator('[data-flow-preset="active"]').click();
    await page.locator('#date-detail-auction-one-price').click();
    const auction = page.locator('.auction-one-price-view');
    await auction.waitFor();
    assert.match(await auction.textContent(), /示例股份.*12\.34.*5,600.*盘中炸板.*10:15.*部分覆盖/);
    const cards = auction.locator('[data-card-code]');
    assert.ok((await cards.first().locator('[data-stock-detail-link]').getAttribute('href')).includes(latest));
    assert.equal(await page.locator('#date-result-count-auction-one-price').textContent(),'4');
    assert.equal(await cards.first().locator('.stock-location,.stock-region-tag').innerText(),'广西');
    assert.match(await cards.first().innerText(), /09:24:57 快照[\s\S]*买方[\s\S]*1\.23 亿元/);
    assert.match(await cards.nth(1).innerText(), /卖方[\s\S]*12\.31 万元/);
    assert.match(await cards.nth(2).innerText(), /平衡[\s\S]*0 元/);
    assert.match(await cards.last().innerText(), /暂无数据/);
    assert.equal(await auction.locator('[data-auction-collect]').count(),0);
    assert.equal(await auction.locator('[data-auction-batch]').count(),0);
    assert.match(await auction.locator('[data-auction-coverage]').innerText(), /金额已取 3 \/ 4/);
    await cards.first().locator('.auction-amount summary').press('Enter');
    assert.match(await cards.first().innerText(),/12\.31 元 × 10,000,000 股 = 123,100,000 元/);
    if (process.env.LIANBAN_AUCTION_PREVIEW) await auction.screenshot({path:process.env.LIANBAN_AUCTION_PREVIEW});
    await page.setViewportSize({width:390,height:844});
    assert.ok(await cards.evaluateAll(els => els.every(card => card.scrollWidth <= card.clientWidth + 1)), 'no card overflow at mobile width');
    await page.setViewportSize({width:1440,height:1000});
    await page.evaluate(() => {state.meta.capabilities.edit_tags = true; renderDateAuctionPanel();});
    const collect = cards.last().locator('[data-auction-collect]');
    await collect.click();
    await cards.last().getByRole('button',{name:'重试',exact:true}).waitFor();
    await collect.click();
    await cards.last().locator('.auction-amount').waitFor();
    assert.match(await cards.last().innerText(), /1\.23 亿元/);
    assert.equal(supplements,2);
    assert.match(await auction.locator('[data-auction-coverage]').innerText(), /金额已取 4 \/ 4/);
    await page.evaluate(() => {state.meta.capabilities.edit_tags = false; renderDateAuctionPanel();});
    assert.match(await cards.last().innerText(), /1\.23 亿元/, 'rerender keeps supplemental amount');
    if (await page.evaluate(() => typeof StockCardCharts !== 'undefined')) {
      const card = cards.first();
      await card.locator('[data-card-chart-step="-1"]').click();
      await card.locator(`[data-card-chart-date="${days.at(-2)}"][aria-busy="false"]`).waitFor();
      assert.match(await card.innerText(),/买方[\s\S]*1\.23 亿元/, 'adjacent day cannot change the original card amount');
      await card.locator('[data-card-chart-step="1"]').click();
      await card.locator(`[data-card-chart-date="${latest}"][aria-busy="false"]`).waitFor();
      chartQuote = {...sell,time:'09:24:59'};
      await card.locator('[data-card-chart-retry]').click();
      await card.locator('.auction-amount[data-side="sell"]').waitFor();
      assert.match(await card.innerText(),/09:24:59 快照[\s\S]*12\.31 万元/, 'refresh updates the correct card');
      assert.match(await cards.last().innerText(),/买方[\s\S]*1\.23 亿元/);
    }
    const resetMissing = async () => page.evaluate(() => {
      state.meta.capabilities.edit_tags = true;
      for (const row of state.dateAuctionOnePrice.data.rows.slice(-2)) row.unmatched = null;
      // Isolate batch loading from the separately tested lazy chart collector.
      if (window.StockCardCharts) window.StockCardCharts.mount = () => {};
      renderDateAuctionPanel();
    });
    batch = true;
    await resetMissing();
    await auction.locator('[data-auction-batch]').click();
    await auction.locator('[data-auction-batch]').waitFor({state:'detached'});
    assert.deepEqual(batchRequests,['000003','000004']);
    assert.match(await auction.locator('[data-auction-coverage]').innerText(), /金额已取 4 \/ 4/);
    batch = 'wait';
    await resetMissing();
    await page.evaluate(() => { window.previousAuctionEntry = state.dateAuctionOnePrice; });
    await auction.locator('[data-auction-batch]').click();
    await auction.getByText('补取中…').first().waitFor();
    await page.evaluate(() => {state.meta.capabilities.edit_tags = false;});
    await page.locator('#prev-date').click();
    await page.waitForFunction(() => document.querySelector('.auction-one-price-view')?.textContent.includes('覆盖缺失'));
    await finishPending();
    await page.waitForFunction(() => !window.previousAuctionEntry.batch);
    assert.deepEqual(batchRequests,['000003','000004','000003'], 'changing day stops pending batch');
    assert.equal(await page.locator('#date-result-count-auction-one-price').textContent(),'—');
    assert.equal(await auction.locator('[data-card-code]').count(),0);
    await openFlow();
    assert.equal(await page.locator('[data-flow-preset="active"]').getAttribute('aria-pressed'),'true');
    assert.equal(await page.locator('[data-flow-region-count]').textContent(), '6 / 7 个');
    assert.deepEqual(errors,[]);
    console.log('PASS: regional filters, reload, zoomed hover, auction regions, snapshot amounts, zero, missing, retry, keyboard, date isolation and mobile sizing.');
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode=1;});
