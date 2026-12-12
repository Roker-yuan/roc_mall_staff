const { test } = require('node:test');
const assert = require('node:assert/strict');
const { JSDOM } = require('../frontend-enterprise/node_modules/jsdom');
const { mkdtempSync, writeFileSync, rmSync } = require('node:fs');
const { tmpdir } = require('node:os');
const { join } = require('node:path');
const { reportControl, automateReport } = require('./pinduoduo.cjs');
const dates = {startDate:'2026-12-04', endDate:'2026-12-05'};
function page(body) {
  const dom = new JSDOM(body, {runScripts:'outside-only', url:'https://mms.pinduoduo.com/orders/list'});
  dom.window.HTMLElement.prototype.getClientRects = function () { return this.style.display === 'none' ? [] : [{}]; };
  dom.window.control = dom.window.eval('(' + reportControl.toString() + ')');
  return dom.window;
}
test('refuses ambiguous date fields and export buttons', () => {
  const w = page('<input type="date"><input type="date"><input type="date"><button>导出</button><button>导出</button><button>提现</button>');
  assert.equal(w.control('range', dates), false);
  assert.equal(w.control('canExport'), false);
  assert.equal(w.control('export'), false);
  w.close();
});
test('sets both ends of the requested range and emits framework events', () => {
  const w = page('<input type="date"><input type="date">');
  let changes = 0; w.document.addEventListener('change', () => changes++);
  assert.equal(w.control('range', dates), true);
  assert.equal(w.control('rangeMatches', dates), true);
  assert.equal(changes, 2); w.close();
});
test('read-only date picker uses the full calendar date without editing readonly fields', () => {
  const w = page('<input type="date" readonly><input type="date" readonly><button title="2026-12-04">4</button><button title="2026-12-05">5</button>');
  const fields = [...w.document.querySelectorAll('input')];
  const days = [...w.document.querySelectorAll('button')];
  days.forEach((day,i) => day.onclick = () => { fields[i].value = day.title; });
  for (let i=0;i<3;i++) w.control('range', dates);
  assert.equal(w.control('rangeMatches', dates), true); w.close();
});
test('ignores historical jobs even when their generation finishes later', () => {
  const w = page('<table><tr data-id="old"><td>2026-12-04 至 2026-12-05 生成中</td></tr></table>');
  const previous = Array.from(w.control('rows'));
  w.document.querySelector('tr').innerHTML = '<td>2026-12-04 至 2026-12-05 已完成</td><td><button>下载</button></td>';
  assert.equal(w.control('download', {...dates, previous}), false);
  let downloaded = false;
  const row = w.document.createElement('tr'); row.dataset.id = 'new';
  row.innerHTML = '<td>2026-12-04 至 2026-12-05 已完成</td><td><button>下载</button></td>';
  row.querySelector('button').onclick = () => {downloaded = true;};
  w.document.querySelector('tbody').append(row);
  assert.equal(w.control('download', {...dates, previous}), true);
  assert.equal(downloaded, true); w.close();
});
test('does not guess between two newly generated reports', () => {
  const w = page('<table><tr><td>2026-12-04 2026-12-05 A</td><td><button>下载</button></td></tr><tr><td>2026-12-04 2026-12-05 B</td><td><button>下载</button></td></tr></table>');
  assert.equal(w.control('download', {...dates, previous:[]}), false); w.close();
});
test('account restrictions and verification are distinguished', () => {
  const w = page('<form>安全验证</form>'); assert.equal(w.control('verification'), true);
  w.document.body.innerHTML = '<p>系统检测到您的账号异常，存在盗号风险</p>';
  assert.equal(w.control('verification'), 'account_restricted'); w.close();
});
test('checkpoint resumes an existing export without resubmitting or requerying', async () => {
  const directory = mkdtempSync(join(tmpdir(),'zheron-pdd-test-'));
  try {
    const request = {...dates, identity:'shop-1', kind:'orders', runId:'run-1', reportCheckpoint:join(directory,'pending.json')};
    const key = [request.identity, request.kind, request.startDate, request.endDate, request.runId].join('|');
    writeFileSync(request.reportCheckpoint, JSON.stringify({key, previous:['old'], submitted:true}));
    const w = page('<button>查询</button><button>导出</button><table><tr data-id="new"><td>2026-12-04 至 2026-12-05 已完成</td><td><button>下载</button></td></tr></table>');
    const buttons = [...w.document.querySelectorAll('button')];
    buttons[0].onclick = buttons[1].onclick = () => {throw Error('Must not resubmit');};
    let downloaded = false; buttons[2].onclick = () => {downloaded = true;};
    const contents = {isLoadingMainFrame:()=>false, executeJavaScriptInIsolatedWorld:async (_, scripts)=>w.eval(scripts[0].code)};
    const downloads = {expect(){}, async get(watch){await watch(); assert.equal(downloaded,true); return 'report.csv';}};
    const fail = message => {throw Error(message);};
    assert.equal(await automateReport(contents, request, downloads, async()=>{}, async()=>false, fn=>fn(), fail), 'report.csv');
    request.identity = 'other-shop';
    await assert.rejects(automateReport(contents, request, downloads, async()=>{}, async()=>false, fn=>fn(), fail), /恢复记录与当前任务不一致/);
    w.close();
  } finally { rmSync(directory, {recursive:true, force:true}); }
});
