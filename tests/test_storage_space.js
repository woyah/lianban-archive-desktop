// Pure Node.js: synthetic usage and an in-memory view; no UI runtime or network.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(require('node:path').join(__dirname, '../web/app.js'), 'utf8');
const bars = Array.from({length: 4}, () => ({style: {}}));
const elements = {};
const $ = id => elements[id] ||= {classList: {toggle() {}, remove() {}, add() {}}, querySelectorAll: () => bars, replaceChildren(...items) { this.children = items; }, addEventListener() {}};
const created = [];
const document = {createElement() { const node = {className: '', innerHTML: ''}; created.push(node); return node; }};
const state = {tab: 'settings', meta: {capabilities: {local_storage: true}}};
const calls = [];
const replies = [];
const context = vm.createContext({$, state, document, escapeHTML: value => String(value), window: {confirm: () => true}, setTimeout: fn => fn(), request: async (path, channel, options) => {
  calls.push({path, options});
  const result = replies.shift();
  if (result instanceof Error) throw result;
  return result;
}});
vm.runInContext(source.slice(source.indexOf('function storageBytes('), source.indexOf('async function loadStorageSettings(')), context);
(async () => {
  const GiB = 1024 ** 3;
  const report = {sizes: {database: GiB, snapshots: 5 * GiB, cache: 2 * GiB, builds: 0},
    total: 8 * GiB, plain: 10, compressed: 23, saved: GiB, updated: 1797280200, status: 'ready',
    backups: [{id: 'a'.repeat(24), label: 'backup-1', bytes: 1024, compressed: false}]};
  replies.push({status: 'scanning'}, {...report, status: 'compressing'}, report);
  await context.loadStorageSpace(true);
  assert.equal(calls.length, 3);
  assert.equal(calls[0].path, '/api/settings/storage-space');
  assert.deepEqual(JSON.parse(calls[0].options.body), {refresh: true});
  assert.ok(calls.slice(1).every(call => !call.options.method));
  assert.deepEqual(bars.map(bar => bar.style.width), ['12.5%', '62.5%', '25%', '0%']);
  assert.equal($('space-total').textContent, '8 GiB');
  assert.equal($('space-builds').textContent, '0 B');
  assert.equal($('space-backup-list').children.length, 1);
  assert.match(created[0].innerHTML, /backup-1.*未压缩/);
  assert.match($('space-backups').textContent, /未压缩 10 份.*已压缩 23 份.*节省 1 GiB/);
  context.renderStorageSpace({...report, skipped: 1});
  assert.match($('space-status').textContent, /跳过 1 份/);
  context.renderStorageSpace({...report, unreadable: 2});
  assert.match($('space-status').textContent, /统计不完整/);
  replies.push(new Error('测试读取失败'));
  await context.loadStorageSpace();
  assert.equal($('space-status').textContent, '测试读取失败');
  assert.equal($('space-refresh').disabled, false);
  replies.push({deleted: 1, status: 'scanning'}, report);
  const deleteButton = {disabled: false};
  await context.deleteStorageBackups(['a'.repeat(24), 'b'.repeat(24)], deleteButton);
  assert.deepEqual(JSON.parse(calls.at(-2).options.body), {delete_backups: ['a'.repeat(24), 'b'.repeat(24)]});
  assert.equal(Object.keys(calls.at(-1).options).length, 0);
  state.meta.capabilities.local_storage = false;
  await context.loadStorageSpace();
  assert.equal(calls.length, 6);
  console.log('Storage reports and backup list rendering passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });
