// Regression: limit-up cards show THS memberships only, one visible row, with overflow behind an arrow.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('web/app.js', 'utf8');
const state = {meta: {capabilities: {edit_tags: true}, tag_hierarchy: []}};
const context = vm.createContext({state});
vm.runInContext(source.slice(source.indexOf('function escapeHTML'), source.indexOf('function debounce')), context);
vm.runInContext(source.slice(source.indexOf('function stockTags('), source.indexOf('function renderTagEditor(')), context);
const row = {code: '000721', name: '西安饮食', initials: 'XAYS', boards: 6, registered_province: '陕西省',
  tags: ['消费', '预制菜', '教育', '标签<&"'], first_time: '09:30:00', last_time: '14:56:00',
  limit_up_history: {count: 9, max_boards: 6, complete: false}};
const html = context.renderStockCard(row, {ladder: true, showFinalTime: true, pinyinGroups: [['AY', []]]});
assert.doesNotMatch(html, /class=\"daily-ladder-tag-path\"/, 'the separate archive tags are not rendered as visible chips');
assert.doesNotMatch(html, /data-edit-stock-tags/, 'the removed archive-tag block no longer leaves its edit control');
assert.match(html, /class="daily-ladder-ths-memberships" data-ths-industry-code="000721"/, 'THS memberships have their own row');
assert.match(html, /读取中…/, 'the THS row has a clear loading state');
assert.match(html, /已收录/);
assert.match(html, /2025\.12 起/);
assert.match(html, /涨停 <b>9<\/b> 次/);
assert.match(html, /最高 <b>6<\/b> 连板/);
assert.match(html, /最后涨停时间：14:56:00/, 'the prominent time matches final-seal sorting');
const one = context.dailyLadderTHSHTML(['旅游及酒店']);
assert.match(one, /旅游及酒店/);
assert.doesNotMatch(one, /<details/, 'a single THS membership uses only the single visible row');
const many = context.dailyLadderTHSHTML(['旅游及酒店', '预制菜', '教育<&"']);
assert.match(many, /旅游及酒店/);
assert.match(many, /<details class="daily-ladder-ths-more"[\s\S]*<summary[^>]*><span aria-hidden="true"><\/span><\/summary>/, 'extra memberships use an arrow disclosure');
assert.doesNotMatch(many, /<details[^>]* open/, 'the arrow disclosure starts collapsed');
assert.match(many, /预制菜[\s\S]*教育&lt;&amp;&quot;/, 'all THS names remain available and escaped after expansion');
assert.doesNotMatch(context.renderDailyLadder([row]), /regional-flow/, 'the stock ladder no longer embeds trends');
console.log('Compact cards: THS-only row, one-line default, arrow overflow and final-seal time passed.');
