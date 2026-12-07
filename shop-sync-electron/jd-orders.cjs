const { existsSync, readFileSync, renameSync, writeFileSync } = require('node:fs');

const orderExportPath = '/jdm/trade/tools/export/ExprotList';

function readOrderPage(action, value) {
  const visible = (node) => node?.checkVisibility({ visibilityProperty: true, opacityProperty: true });
  const label = (node) => (node?.innerText || node?.textContent || '').replace(/\s+/g, ' ').trim();
  const select = (scope, selector) => [...(scope?.querySelectorAll(selector) ?? [])].filter(visible);
  const dialog = select(document, '.el-dialog').find((node) => select(node, '.el-form-item__label')
    .some((item) => /^下单时间/.test(label(item))));
  const panel = select(document, '.el-date-range-picker')[0];
  const field = (name) => select(dialog, '.el-form-item').find((item) => label(item.querySelector('.el-form-item__label'))
    .replace(/[：:]\s*$/, '') === name);
  const click = (scope, selector, matches) => {
    const targets = select(scope, selector).filter((node) => matches(node)
      && !node.matches(':disabled,[aria-disabled=true],.is-disabled'));
    if (targets.length !== 1) return false;
    targets[0].click();
    return true;
  };
  const choice = (name, text) => select(field(name), 'label').find((item) => label(item) === text);
  const orderDetails = (text) => /^订单\s*\/\s*订单明细信息\s*[【（(]加密[】）)]$/.test(text);
  const range = () => select(dialog, 'input.el-range-input').map((input) => input.value);
  const button = (scope, text) => click(scope, 'button', (node) => label(node).replace(/\s/g, '') === text);
  const taskPage = document.querySelector('.export-list-page');
  const grid = taskPage?.querySelector('.el-table-ag');
  if (action === 'shop') {
    const names = select(document, '#jdb-shop-portal .shop-menu-accountV1__right-account-top-name[title]');
    return names.length === 1 && names[0].getAttribute('title')?.replace(/\s+/g, ' ').trim() === value;
  }
  const rows = () => select(grid, '.ag-center-cols-container .ag-row').map((row) => {
    const [type, conditions, creator, time, status] = ['taskTypeName', 'taskData', 'exportPin', 'createDate', 'taskStatus']
      .map((column) => label(row.querySelector(`[col-id="${column}"]`)));
    return { type, conditions, creator, time, status, rowId: row.getAttribute('row-id') };
  }).filter(({ type, conditions, time, rowId }) => type === '订单明细信息' && conditions && time && rowId !== null);
  if (action === 'loaded') {
    const headers = select(grid, '.ag-header-cell-text').map(label);
    return ['导出类型', '导出条件', '创建者', '任务提交时间', '状态', '操作'].every((label) => headers.includes(label))
      && !select(taskPage, '.el-loading-mask').length;
  }
  if (action === 'rows') return rows().map(({ type, conditions, creator, time, status }) => ({ type, conditions, creator, time, status }));
  if (action === 'refresh') return button(taskPage, '查询');
  if (action === 'download') {
    const matching = rows().filter((row) => row.time === value.time && row.conditions === value.conditions
      && row.creator === value.creator && row.status === '成功');
    if (matching.length !== 1) return false;
    const target = select(grid, '.ag-pinned-right-cols-container .ag-row')
      .find((row) => row.getAttribute('row-id') === matching[0].rowId);
    return button(target, '下载文件');
  }
  if (action === 'new') return button(document, '新建导出任务');
  if (action === 'open-type') return click(field('导出类型'), 'input', () => true);
  if (action === 'select-type') return orderDetails(field('导出类型')?.querySelector('input')?.value ?? '')
    || click(document, '.el-select-dropdown__item', (item) => orderDetails(label(item)));
  if (action === 'choices') {
    const all = choice('订单状态', '全部');
    const privateFields = choice('敏感信息', '无需导出收货人信息');
    if (!all || !privateFields) return false;
    if (!all.querySelector('input')?.checked) all.click();
    if (!privateFields.querySelector('input')?.checked) privateFields.click();
    return true;
  }
  if (action === 'calendar') {
    const input = select(dialog, 'input.el-range-input')[0];
    if (!input) return false;
    input.focus();
    return true;
  }
  if (action === 'day') {
    if (!panel) return 'loading';
    const [year, month, day] = value.split('-').map(Number);
    const targetMonth = year * 12 + month;
    const calendars = select(panel, '.el-date-range-picker__content');
    const header = (element) => element.querySelector('.el-date-range-picker__header');
    const monthNumber = (element) => {
      const parsed = label(header(element)).match(/(\d{4})\s*年\s*(\d{1,2})\s*月/);
      return parsed ? Number(parsed[1]) * 12 + Number(parsed[2]) : 0;
    };
    const calendar = calendars.find((element) => monthNumber(element) === targetMonth);
    if (calendar) {
      return click(calendar, 'td.available:not(.prev-month,.next-month,.disabled) .el-date-table-cell',
        (node) => label(node) === String(day)) ? 'selected' : 'unavailable';
    }
    if (!calendars.length || !monthNumber(calendars[0])) return 'loading';
    const earlier = targetMonth < monthNumber(calendars[0]);
    const side = earlier ? calendars[0] : calendars.at(-1);
    const direction = earlier ? '.arrow-left' : '.arrow-right';
    return click(header(side), 'button' + direction, () => true) ? 'moved' : 'unavailable';
  }
  if (action === 'accept-dates') {
    const inputs = select(panel, 'input');
    const [from, to] = value;
    const fields = Object.fromEntries(inputs.map((input) => [input.placeholder, input.value]));
    if (fields['开始日期'] !== from.slice(0, 10) || fields['结束日期'] !== to.slice(0, 10)
      || fields['开始时间'] !== '00:00:00' || fields['结束时间'] !== '23:59:59') return false;
    return button(panel, '确定');
  }
  if (action === 'verified') {
    return range().join('|') === value.join('|')
      && orderDetails(field('导出类型')?.querySelector('input')?.value ?? '')
      && choice('订单状态', '全部')?.querySelector('input')?.checked
      && choice('敏感信息', '无需导出收货人信息')?.querySelector('input')?.checked;
  }
  if (action === 'submit') return dialog && button(dialog, '确认');
  if (action === 'submitted') return !dialog;
}

async function exportJDOrders(request, contents, downloads, { progress, waitFor, fail, loginPage, verifyShop, accountName, origin }) {
  const page = new URL(orderExportPath, origin).href;
  const times = [request.startDate + ' 00:00:00', request.endDate + ' 23:59:59'];
  const checkpoint = request.reportCheckpoint;
  if (!checkpoint) fail('京麦订单采集缺少任务记录路径');
  const matches = (row) => {
    const dates = row.conditions.match(/\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}/g);
    return dates?.join('|') === times.join('|') && /不含收货人信息/.test(row.conditions)
      && (!accountName || row.creator === accountName);
  };

  async function read(action, value) {
    if (contents.isDestroyed()) fail('京麦窗口已关闭，请补跑');
    const url = contents.getURL();
    if (loginPage(url)) fail('京麦登录已失效，请重新登录原店铺', 'login_required');
    if (url.split(/[?#]/)[0] !== page) return null;
    const code = '(' + readOrderPage + ')(...' + JSON.stringify([action, value]) + ')';
    try {
      return await contents.executeJavaScriptInIsolatedWorld(1001, [{ code }], true);
    } catch (error) {
      if (contents.isDestroyed()) fail('京麦窗口已关闭，请补跑');
      if (contents.getURL() !== url || contents.isLoadingMainFrame()) return null;
      throw error;
    }
  }

  async function requireAction(action, message, value) {
    if (!await waitFor(() => read(action, value), 8000)) fail(message);
  }
  async function isSameShop() {
    return await read('shop', request.shopName) && await verifyShop();
  }

  void contents.loadURL(page).catch(() => {});
  if (!await waitFor(async () => await read('loaded') && await isSameShop(), 22000)) {
    if (!await isSameShop()) fail('无法确认京麦订单导出页面显示原店铺，请从京麦店铺工作台补跑');
    fail('当前店铺没有可用的京麦订单导出入口');
  }

  let record;
  if (existsSync(checkpoint)) {
    record = JSON.parse(readFileSync(checkpoint, 'utf8'));
    if (record.range !== times.join('|') || !Array.isArray(record.before) || !Number.isFinite(record.requestedAt)) {
      fail('京麦待下载任务与当前采集范围不一致');
    }
  } else {
    const before = (await read('rows') ?? []).filter(matches).map((row) => row.time);
    await requireAction('new', '当前店铺没有可用的京麦订单导出入口');
    await requireAction('open-type', '京麦订单导出类型不可选');
    await requireAction('select-type', '京麦未提供加密订单明细导出');
    await requireAction('choices', '京麦未提供全部订单与无需导出收货人信息选项');
    await requireAction('calendar', '京麦的下单时间控件不可用');
    for (const date of [request.startDate, request.endDate]) {
      let selected = false;
      for (let month = 0; month < 36; month++) {
        const action = await waitFor(async () => {
          const status = await read('day', date);
          return status !== 'loading' && status;
        }, 4000);
        if (action === 'selected') { selected = true; break; }
        if (action !== 'moved') break;
      }
      if (!selected) fail('京麦当前无法选择所请求的下单日期');
    }
    await requireAction('accept-dates', '京麦日期面板的起止时间与采集范围不一致', times);
    await requireAction('verified', '京麦表单的下单时间、明细类型或收货人选项与采集条件不一致', times);
    if (!await isSameShop()) fail('京麦店铺已切换，请登录原店铺', 'login_required');
    record = { range: times.join('|'), before, requestedAt: Date.now() };
    writeFileSync(checkpoint + '.tmp', JSON.stringify(record));
    renameSync(checkpoint + '.tmp', checkpoint);
    await requireAction('submit', '京麦订单导出确认按钮不可用');
    await requireAction('submitted', '京麦未接受订单导出申请，请核对下单时间和店铺权限');
  }

  await progress('waiting_platform_download');
  let lastRefresh = 0;
  const previousTasks = new Set(record.before);
  const row = await waitFor(async () => {
    const candidates = (await read('rows') ?? []).filter((entry) => matches(entry) && !previousTasks.has(entry.time)
      && Date.parse(entry.time.replace(' ', 'T') + '+08:00') >= record.requestedAt - 5000);
    if (candidates.length > 1) fail('京麦出现多个相同条件的新导出任务，无法确认对应文件');
    const [candidate] = candidates;
    if (candidate?.status === '成功') return candidate;
    if (candidate && /失败|已过期|无数据/.test(candidate.status)) fail('京麦订单明细生成失败或已过期');
    if (Date.now() - lastRefresh >= 4000) {
      lastRefresh = Date.now();
      await read('refresh');
    }
    return null;
  }, 90000);
  if (!row) fail('京麦还未提供本次订单报表，请稍后补跑同一任务');
  if (!await isSameShop()) fail('京麦店铺已切换，请登录原店铺', 'login_required');
  downloads.expect();
  await requireAction('download', '京麦当前任务的下载文件按钮不可用', row);
  return downloads.get(() => read('loaded'));
}

module.exports = { exportJDOrders, orderExportPath };
