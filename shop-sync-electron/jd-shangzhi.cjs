const { existsSync, readFileSync, renameSync, writeFileSync } = require('node:fs');
const path = require('node:path');

const origin = 'https://jdsz.jd.com';
const detailsPath = '/szweb/view/product/productDetail.html';
const centerPath = '/szweb/view/reports-center/download-center.html';
const dateSelector = '.jmt-combo-date-picker-list-wrap li';
const shangzhiDimensions = new Map([
  ['jd_shangzhi_products', 'SKU'],
  ['jd_shangzhi_products_spu', 'SPU'],
]);

function readPage(action, selector, value) {
  const clean = (text) => (text ?? '').replace(/\s+/g, ' ').trim();
  const visible = (el) => el.checkVisibility({ visibilityProperty: true, opacityProperty: true });
  const label = (el) => clean(el?.innerText || el?.textContent);
  const rows = [...document.querySelectorAll('tbody tr')].filter(visible);
  const dialog = [...document.querySelectorAll('.jd-modal-wrap,.jmt-modal-wrap')].find((el) => el.getClientRects().length
    && label(el.querySelector('.jd-modal-title,.jmt-modal-title')) === '下载数据');

  if (action === 'shop') {
    return [...document.querySelectorAll('.page-top-header-right .shop-name .user-name')]
      .some((element) => visible(element) && label(element) === value);
  }
  if (action === 'center') {
    const ready = rows.some((row) => row.cells.length >= 5 && /^\d{4}-\d{2}-\d{2} /.test(label(row.cells[2])))
      || [...document.querySelectorAll('td,span,div')].some((element) => label(element) === '暂无数据' && visible(element));
    return ready && [...document.querySelectorAll('a,span,h1,h2,div')]
      .some((el) => visible(el) && label(el) === '下载列表');
  }
  if (action === 'range') {
    const active = [...document.querySelectorAll(selector)].find((el) => visible(el)
      && el.classList.contains('jmt-combo-date-picker-list-tag-select'));
    const current = document.body.innerText.match(/当前[：:]\s*(\d{4}-\d{2}-\d{2})(?:\s*(?:至|~|～|—|-)\s*(\d{4}-\d{2}-\d{2}))?/);
    const dimension = [...document.querySelectorAll('.jd-tabs-tab-active .jd-tabs-tab-btn')]
      .find((el) => visible(el) && /^(SKU|SPU)$/.test(label(el)));
    return active && current ? [label(active), current[1], current[2] || current[1], label(dimension)] : null;
  }
  if (action === 'download-options') {
    const options = [...(dialog?.querySelectorAll('.jd-radio-wrapper,label') ?? [])];
    const selected = [/^汇总下载/, /^不(?:包含|包括)对比时间/].map((text) => options.find((el) => text.test(label(el))));
    if (selected.some((el) => !el)) return false;
    const unchecked = selected.filter((el) => !el.matches('.jd-radio-wrapper-checked')
      && !el.querySelector('input[type=radio]:checked,.jd-radio-checked'));
    for (const el of unchecked) el.click();
    return unchecked.length === 0;
  }
  if (action === 'receipt') {
    const match = document.body.innerText.match(/下载任务\s*[【\[]([^】\]]+)[】\]]\s*已创建成功/);
    return match ? clean(match[1]) : null;
  }
  if (action === 'rows') {
    return rows.map((row) => {
      const [name, type, time, status] = [...row.cells].map(label);
      return { name, type, time, status };
    }).filter(({ name, type, time }) => name && type === '商品明细' && time);
  }
  const source = action === 'confirm' ? dialog : action === 'download'
    ? rows.find((row) => label(row.cells[0]) === value.name && label(row.cells[2]) === value.time)
    : document;
  const targets = [...(source?.querySelectorAll(selector) ?? [])].filter((el) => el.getClientRects().length
    && !el.matches(':disabled,[aria-disabled=true]') && label(el) === (action === 'download' ? '下载' : value));
  if (targets.length !== 1) return false;
  targets[0].click();
  return true;
}

async function exportShangzhi(request, dimension, contents, downloads, { progress, waitFor, fail, loginPage }) {
  const day = Date.parse(request.endDate);
  const days = 1 + (day - Date.parse(request.startDate)) / 86_400_000;
  const preset = { 1: '昨天', 7: '近7天', 30: '近30天' }[days];
  const yesterday = new Date(Date.now() + 8 * 3_600_000 - 86_400_000).toISOString().slice(0, 10);
  if (!preset || !path.isAbsolute(request.reportCheckpoint)
    || (request.endDate !== yesterday && !existsSync(request.reportCheckpoint))) {
    fail('商智商品成交明细请选择截至昨天的 1 天、7 天或 30 天');
  }

  async function read(action, selector, value) {
    if (contents.isDestroyed()) fail('商智窗口已关闭，请补跑');
    const url = contents.getURL();
    if (loginPage(url) || url.startsWith(`${origin}/szweb/view/index/login`)) {
      fail('商智登录已失效，请重新登录原店铺', 'login_required');
    }
    if (![`${origin}${detailsPath}`, `${origin}${centerPath}`].some((entry) => url.split(/[?#]/)[0] === entry)) return null;
    const code = `(${readPage})(...${JSON.stringify([action, selector, value])})`;
    try {
      return await contents.executeJavaScriptInIsolatedWorld(1001, [{ code }], true);
    } catch (error) {
      if (contents.isDestroyed()) fail('商智窗口已关闭，请补跑');
      if (contents.getURL() !== url || contents.isLoadingMainFrame()) return null;
      throw error;
    }
  }
  async function open(route) {
    void contents.loadURL(`${origin}${route}`).catch(() => {});
    if (!await waitFor(() => read('shop', null, request.shopName), 15000)) {
      fail('无法核验商智当前店铺，请用原店铺账号重新登录', 'login_required');
    }
  }
  async function click(selector, label) {
    if (!await waitFor(() => read('click', selector, label), 10000)) {
      fail(`商智未找到可用的「${label}」控件`);
    }
  }
  async function readRows() {
    if (!await waitFor(() => read('center'), 15000)) fail('商智下载中心未加载');
    return await read('rows') || [];
  }

  const suffix = `_商品明细_离线_不包括对比时间_汇总下载_${request.startDate}_${request.endDate}`;
  const matching = (row) => row.name.endsWith(suffix);
  const key = (row) => `${row.name}\u0000${row.time}`;
  const time = (row) => Date.parse(`${row.time.replace(' ', 'T')}+08:00`);
  const checkpoint = request.reportCheckpoint;
  const save = (record) => {
    writeFileSync(`${checkpoint}.tmp`, JSON.stringify(record));
    renameSync(`${checkpoint}.tmp`, checkpoint);
  };

  let record;
  if (existsSync(checkpoint)) {
    record = JSON.parse(readFileSync(checkpoint, 'utf8'));
    if (record.suffix !== suffix || !Array.isArray(record.before) || !Number.isFinite(record.requestedAt)) {
      fail('商智待下载记录与当前采集范围不一致');
    }
  } else {
    await open(centerPath);
    const before = (await readRows()).filter(matching).map(key);
    await open(detailsPath);
    await click(dateSelector, preset);
    await click('.jd-tabs-tab .jd-tabs-tab-btn', dimension);
    if (!await waitFor(async () => {
      const range = await read('range', dateSelector);
      return range?.[0] === preset && range[1] === request.startDate && range[2] === request.endDate && range[3] === dimension;
    }, 10000)) fail(`商智页面日期或 ${dimension} 选项与采集条件不一致`);
    await click('button', '下载数据');
    if (!await waitFor(() => read('download-options'), 10000)) {
      fail('商智导出选项与预期不一致');
    }
    record = { suffix, before, requestedAt: Date.now() };
    save(record);
    if (!await waitFor(() => read('confirm', '.jd-modal-footer button,.jmt-modal-footer button', '确定'), 10000)) {
      fail('商智下载弹窗的确定按钮不可用');
    }
    const receipt = await waitFor(() => read('receipt'), 15000);
    if (receipt) {
      if (!receipt.endsWith(suffix)) fail('商智生成的下载任务日期或报表口径不一致');
      record.name = receipt;
      save(record);
    }
  }

  await progress('waiting_platform_download');
  const before = new Set(record.before);
  await open(centerPath);
  const initialRows = await readRows();
  let first = true;
  let refreshedAt = 0;
  const row = await waitFor(async () => {
    const rows = first ? initialRows : await read('rows');
    first = false;
    const candidates = (rows || []).filter((entry) => matching(entry) && !before.has(key(entry))
      && time(entry) >= record.requestedAt - 5000 && (!record.name || record.name === entry.name));
    const matches = [...new Map(candidates.map((entry) => [key(entry), entry])).values()];
    if (matches.length > 1) fail('商智下载中心出现多个相同的任务，请核实后补跑');
    const [candidate] = matches;
    if (candidate?.status === '已生成') return candidate;
    if (candidate && /失败|已过期/.test(candidate.status)) fail('商智生成报表失败或已过期');
    if (Date.now() - refreshedAt >= 3500) {
      refreshedAt = Date.now();
      await read('click', 'button', '刷新');
    }
    return null;
  }, 100000);
  if (!row) fail('商智仍在生成报表，请稍后补跑同一任务');
  if (!await read('shop', null, request.shopName)) fail('商智店铺已切换，请登录原店铺', 'login_required');
  downloads.expect();
  if (!await waitFor(() => read('download', 'button,a,[role=button]', row), 10000)) fail('商智报表下载按钮不可用');
  return await downloads.get(async () => {
    await read('shop', null, request.shopName);
  });
}

module.exports = { exportShangzhi, shangzhiCenter: `${origin}${centerPath}`, shangzhiDimensions };
