const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.join(__dirname, '..');
const source = fs.readFileSync(path.join(root, 'web/whaisheng-actions.js'), 'utf8');
const context = vm.createContext({Intl, URL});
vm.runInContext(source, context);
const actions = context.WhaishengActions;

assert.ok(actions, 'the daily operation archive is available to the date view');
const decemberFifth = actions.forDate('2026-12-05');
assert.ok(decemberFifth.some(item => item.excerpt.includes('黑芝麻') && item.postedAt.startsWith('2026-12-08')),
  'a clearly described prior-session trade is filed under its operation date, not the later post date');
const decemberEighth = actions.forDate('2026-12-08');
assert.ok(decemberEighth.some(item => item.actionTags.some(tag => tag.includes('卖出')) && item.excerpt.includes('博菲') && item.excerpt.includes('新股') && item.excerpt.includes('怕')),
  'same-day buy/sell details and the blogger’s stated rationale are visible together');
assert.ok(decemberEighth.every(item => item.sourceUrl.startsWith('https://www.tgb.cn/')),
  'each operation note retains its original post link');
assert.deepEqual([...actions.forDate('2026-12-11')], [], 'dates absent from the captured booklet remain empty');
assert.match(actions.renderForDate('2026-12-11'), /未收录所选日期可核验的操作/);
assert.match(actions.renderForDate('2026-12-08'), /黑芝麻|博菲/);
assert.ok(actions.forDate('2026-12-03').some(item => item.excerpt.includes('昨天尾盘才卖的') && item.postedAt.startsWith('2026-12-04')),
  'relative-date exits are filed under the stated prior trading day');
assert.ok(actions.forDate('2026-10-13').some(item => item.excerpt.includes('买的德才')),
  'a buy described as yesterday is filed under its operation date');
assert.ok(actions.forDate('2026-07-10').some(item => item.excerpt.includes('兆易今天早上') && item.excerpt.includes('卖了一半')),
  'operation explanations outside daily report posts remain available');
assert.ok(actions.forDate('2026-04-10').some(item => item.excerpt.includes('周五买了来伊份')),
  'weekend recaps are filed under the described purchase date');
assert.ok(actions.forDate('2026-04-13').some(item => item.excerpt.includes('来伊份翻红出')),
  'a multi-day recap is split so sells appear on the actual operation date');
assert.ok(actions.forDate('2025-12-05').some(item => item.sourceUrl.includes('93131255') && item.postedAt.startsWith('2025-12-07')),
  'a post explicitly marked as a delayed report is filed on the named operation date');
assert.ok(actions.forDate('2026-02-24').some(item => item.excerpt.includes('昨天买的晓程科技')),
  'relative-date entries in operation reports use the preceding session date');
assert.ok(actions.forDate('2026-09-04').some(item => item.excerpt.includes('竞价全买满了')),
  'one-line operation notes are retained even without a daily-report prefix');
assert.ok(actions.forDate('2026-12-09').some(item => item.id === '105882869' && item.excerpt.includes('挂完单废单了 下来又低吸')),
  'clearly stated order cancellation and re-entry notes are not omitted when the ticker is absent from the preview');
assert.ok(actions.forDate('2026-11-17').some(item => item.id === '104977296' && item.excerpt.includes('看来看去买了广百')),
  'the final selected purchase is recorded after rejected auction candidates');
assert.ok(actions.forDate('2026-07-28').some(item => item.id === '101443203' && item.excerpt.includes('728 做中利') && item.excerpt.includes('涨速')),
  'an explicitly dated purchase retains its stated selection logic');
assert.ok(actions.forDate('2026-06-09').some(item => item.id === '99605913' && item.excerpt.includes('未开新仓')),
  'daily action summaries include both exits and the stated no-new-position status');
assert.ok(actions.forDate('2026-03-27').some(item => item.id === '97063230' && item.excerpt.includes('低吸奥瑞德') && item.excerpt.includes('美诺华')),
  'concise same-day multi-stock action summaries are retained');
assert.ok(actions.forDate('2026-07-01').some(item => item.id === '100354163' && item.excerpt.includes('打板中矿') && item.excerpt.includes('全打满')),
  'explicit holdings and same-day order details are included');
assert.ok(actions.forDate('2026-05-18').some(item => item.id === '98781890' && item.excerpt.includes('竞价买的大业')),
  'brief auction purchases are retained with their original explanation');
assert.ok(actions.forDate('2025-12-03').some(item => item.id === '93025999' && item.postedAt.startsWith('2025-12-04') && item.excerpt.includes('昨天加的不多')),
  'relative-date additions are filed on the described previous trading day');
assert.ok(actions.forDate('2026-04-16').some(item => item.id === '97760981' && item.dateBasis.includes('具体首板日期未注明')),
  'an undated retrospective stays on its post date and explicitly flags the missing transaction date');
for (const item of actions.records) {
  assert.match(item.date, /^20\d{2}-\d{2}-\d{2}$/);
  assert.match(item.postedAt, /^20\d{2}-\d{2}-\d{2} \d{2}:\d{2}$/);
  assert.ok(item.sourceUrl.startsWith('https://www.tgb.cn/'));
  assert.ok(item.excerpt && item.actionTags.length, 'every note includes visible source text and an action/status label');
}

const page = fs.readFileSync(path.join(root, 'web/index.html'), 'utf8');
const app = fs.readFileSync(path.join(root, 'web/app.js'), 'utf8');
assert.match(page, /id="date-detail-whaisheng"[^>]*data-date-detail="whaisheng"/,
  'the blogger’s operation archive is a tab within the selected-date details');
assert.match(app, /state\.dateDetail === "whaisheng"[\s\S]*?renderForDate/,
  'selecting the tab renders records for the currently selected date');
