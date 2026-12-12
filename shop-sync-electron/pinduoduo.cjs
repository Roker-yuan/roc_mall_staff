const { readFileSync, writeFileSync, renameSync, rmSync } = require('node:fs');
const { createAccountLogin } = require('./account-login.cjs');
function shopInformation() {
  const visible = (element) => element?.getClientRects().length && getComputedStyle(element).visibility === 'visible';
  const text = (element) => visible(element) ? element.innerText?.trim() || '' : '';
  function siblingValue(element) {
    if (!visible(element)) return '';
    const first = Array.from(element.childNodes).find((node) => {
      if (node.nodeType === Node.TEXT_NODE) return Boolean(node.textContent.trim());
      return node.nodeType === Node.ELEMENT_NODE && !node.matches('a, button, [role="button"]') && Boolean(text(node));
    });
    return first?.textContent.trim() || '';
  }
  const elements = Array.from(document.querySelectorAll('div, span, dt, th, label, li, p, td'));
  const values = (label, valid) => new Set(elements.flatMap((element) => {
    const content = text(element);
    if (!content.startsWith(label)) return [];
    const rest = content.slice(label.length);
    if (rest && !/^\s*[:：]/.test(rest)) return [];
    const value = rest.replace(/^\s*[:：]?\s*/, '') || siblingValue(element.nextElementSibling)
      || siblingValue(element.parentElement?.nextElementSibling);
    return valid(value) ? [value] : [];
  }));
  const names = values('店铺名称', (value) => Boolean(value && value.length <= 100 && !/[:：\n]/.test(value)));
  const dates = values('开店时间', (value) => /^\d{4}-\d{2}-\d{2}$/.test(value));
  if (names.size !== 1 || dates.size !== 1) return null;
  const [shopName] = names;
  const [openedOn] = dates;
  return { shopName, identity: `${openedOn}:${shopName.normalize('NFKC').replace(/\s+/g, ' ').toLowerCase()}` };
}

function shopInformationLink(path) {
  const link = Array.from(document.links).find((element) => {
    const url = new URL(element.href);
    return url.origin === location.origin && url.pathname === path && element.textContent.trim() === '店铺信息';
  });
  return link?.href ?? null;
}

function merchantMenuLink(label) {
  const links = new Set(Array.from(document.links).filter((link) => link.textContent.trim() === label)
    .map((link) => new URL(link.href)).filter((url) => url.origin === location.origin && url.pathname !== '/')
    .map((url) => url.origin + url.pathname));
  return links.size === 1 ? [...links][0] : null;
}

function httpsUrl(value) {
  if (!URL.canParse(value)) return null;
  const url = new URL(value);
  return url.protocol === 'https:' && !url.port && !url.username && !url.password ? url : null;
}

function reportAttachment(value, origin) {
  if (value.startsWith('blob:')) return httpsUrl(value.slice(5))?.origin === origin;
  const url = httpsUrl(value);
  return Boolean(url && /(^|\.)(pinduoduo\.com|yangkeduo\.com|pddpic\.com)$/.test(url.hostname));
}


// Runs in Chromium's isolated world. Only exact, visible report controls are
// actionable; ambiguous controls are never guessed (especially on funds pages).
function reportControl(action, value = {}) {
  const visible = node => Boolean(node?.getClientRects().length)
    && getComputedStyle(node).visibility !== 'hidden';
  const text = node => (node?.innerText || node?.textContent || '').replace(/\s+/g, ' ').trim();
  const all = (selector, scope = document) => [...scope.querySelectorAll(selector)].filter(visible);
  const dialogs = all('[role="dialog"], .ant-modal, .pdd-modal');
  const scope = dialogs.at(-1) || document;
  const controls = (root = scope) => all('button,a,[role="button"],input[type="button"],input[type="submit"]', root)
    .filter(node => !node.disabled && node.getAttribute('aria-disabled') !== 'true');
  const click = (labels, root) => {
    const matches = controls(root).filter(node => labels.includes(text(node) || node.value));
    if (matches.length !== 1) return false;
    matches[0].click(); return true;
  };
  const inputs = () => all('input', scope).filter(node => !['hidden','password','checkbox','radio'].includes(node.type));
  const dateInputs = () => inputs().filter(node => /开始|结束|起始|截止|起止|日期|时间|start|end|date/i.test(
    [node.placeholder, node.getAttribute('aria-label'), node.name, node.type].join(' ')));
  const set = (node, date, end) => {
    const expected = node.type === 'date' ? date : node.type === 'datetime-local'
      ? date + (end ? 'T23:59:59' : 'T00:00:00')
      : date + (/时间/.test(node.placeholder + node.getAttribute('aria-label')) ? (end ? ' 23:59:59' : ' 00:00:00') : '');
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    node.focus(); setter.call(node, expected);
    node.dispatchEvent(new Event('input', {bubbles:true}));
    node.dispatchEvent(new Event('change', {bubbles:true})); node.blur();
    return node.value.replaceAll('/', '-').startsWith(date);
  };
  const range = () => {
    const fields = dateInputs();
    return fields.length === 2 ? fields : null;
  };
  const rows = () => all('tr,[role="row"],.ant-table-row').filter(node => /\d{4}[-/]\d{2}[-/]\d{2}/.test(text(node)))
    .map(node => ({node, key: node.getAttribute('data-row-key') || node.getAttribute('data-id')
      || text(node).replace(/生成中|排队中|已完成|已成功|生成成功|下载报表|下载文件|下载|失败|过期/g, '').replace(/\s+/g,' ').trim()}));
  if (action === 'busy') return all('[aria-busy="true"],.ant-spin-spinning').length > 0;
  if (action === 'verification') {
    if (/账号异常|盗号风险|账号已冻结/.test(text(document.body))) return 'account_restricted';
    return Boolean(all('iframe').some(node => /captcha|verify/.test(node.src))
      || all('[role="dialog"],form').some(node => /短信验证|安全验证|滑块验证|请输入验证码|扫码登录/.test(text(node))));
  }
  if (action === 'range') {
    const fields = range();
    if (!fields || fields.some(node => node.disabled)) return false;
    for (const [index, date] of [value.startDate, value.endDate].entries()) {
      const field = fields[index];
      if (field.value.replaceAll('/', '-').startsWith(date)) continue;
      if (!field.readOnly) { if (!set(field, date, Boolean(index))) return false; continue; }
      // Calendar fallback for read-only pickers; use a full date attribute,
      // never a day number that could belong to another month.
      field.click();
      const candidates = all('[title],[aria-label],[data-date]').filter(node =>
        [node.title, node.getAttribute('aria-label'), node.getAttribute('data-date')].includes(date)
        && node.getAttribute('aria-disabled') !== 'true');
      if (candidates.length !== 1) {
        const rendered = all('[title],[data-date]').flatMap(node => [node.title, node.getAttribute('data-date')])
          .filter(item => /^\d{4}-\d{2}-\d{2}$/.test(item || '')).sort();
        if (!rendered.length) return false;
        const labels = date < rendered[0] ? ['上个月','上一月','上月','Previous month']
          : date > rendered.at(-1) ? ['下个月','下一月','下月','Next month'] : [];
        const navigation = controls(document).filter(node => labels.includes(node.getAttribute('aria-label') || text(node)));
        if (navigation.length === 1) navigation[0].click();
        return false;
      }
      candidates[0].click(); return false;
    }
    return true;
  }
  if (action === 'rangeMatches') {
    const fields = range();
    return Boolean(fields && fields[0].value.replaceAll('/', '-').startsWith(value.startDate)
      && fields[1].value.replaceAll('/', '-').startsWith(value.endDate));
  }
  if (action === 'query') return click(['查询','筛选','搜索']);
  if (action === 'canExport') return controls().filter(node => ['批量导出','导出报表','导出数据','导出','下载数据','下载报表'].includes(text(node))).length === 1;
  if (action === 'export') return click(['批量导出','导出报表','导出数据','导出','下载数据','下载报表']);
  if (action === 'list') return click(['查看导出记录','导出记录','下载中心','查看报表','导出任务']);
  if (action === 'refresh') return click(['刷新','刷新列表']);
  if (action === 'options') {
    if (!dialogs.length) return true;
    if (!/导出|生成报表/.test(text(scope)) || /提现|支付|取消订单|同意退款/.test(text(scope))) return false;
    if (value.kind === 'orders') {
      const choices = all('label,[role="radio"]', scope).filter(node => text(node) === '对账报表');
      if (choices.length !== 1) return false;
      choices[0].click();
    }
    return click(['确认导出','确定导出','生成报表','开始导出','确定']);
  }
  if (action === 'rows') return rows().map(row => row.key);
  if (action === 'download') {
    const matches = rows().filter(row => text(row.node).includes(value.startDate) && text(row.node).includes(value.endDate)
      && !value.previous.includes(row.key) && !/生成中|排队中|失败|过期/.test(text(row.node)));
    return matches.length === 1 && click(['下载','下载报表','下载文件'], matches[0].node);
  }
  return false;
}

async function automateReport(contents, request, downloads, progress, verify, waitFor, fail) {
  const call = (action, extra = {}) => contents.executeJavaScriptInIsolatedWorld(1001, [{
    code: `(${reportControl.toString()})(${JSON.stringify(action)},${JSON.stringify({startDate:request.startDate, endDate:request.endDate, kind:request.kind, ...extra})})`,
  }]);
  // Bind recovery to the exact shop, report and date range. Never reuse another
  // task's download and never resubmit an export after its submission is uncertain.
  const key = [request.identity, request.kind, request.startDate, request.endDate, request.runId].join('|');
  let checkpoint;
  try {
    if (request.reportCheckpoint) checkpoint = JSON.parse(readFileSync(request.reportCheckpoint, 'utf8'));
  } catch (error) {
    if (error.code !== 'ENOENT') fail('无法读取导出恢复记录，为避免重复导出已停止任务');
  }
  if (checkpoint && checkpoint.key !== key) fail('导出恢复记录与当前任务不一致');
  const save = state => {
    if (!request.reportCheckpoint) return;
    writeFileSync(request.reportCheckpoint + '.tmp', JSON.stringify({key, ...state}), {mode:0o600});
    renameSync(request.reportCheckpoint + '.tmp', request.reportCheckpoint);
  };
  let verifying = false;
  const ready = async () => {
    const login = await verify();
    const challenge = await call('verification');
    if (challenge === 'account_restricted') fail('拼多多提示账号异常，请在平台解除账号限制后重试', 'login_required');
    if (login || challenge) {
      if (!verifying) { verifying = true; await progress('waiting_verification'); }
      return false;
    }
    if (verifying) { verifying = false; await progress('verification_completed'); }
    return !contents.isLoadingMainFrame() && !await call('busy');
  };
  if (!await waitFor(ready, 180000)) fail('拼多多身份验证尚未完成，任务已保留', 'verification_required');
  let previous = checkpoint?.previous || [];
  if (!checkpoint) {
    let filtered = false;
    // Retry page load failures before exporting. Once submitted, only poll the
    // existing generation task: a timeout must not create duplicate exports.
    for (let attempt = 0; attempt < 2 && !filtered; attempt++) {
      if (attempt) { contents.reload(); await waitFor(ready, 15000); }
      filtered = Boolean(await waitFor(async () => await ready() && await call('range'), 8000));
    }
    if (!filtered || !await call('rangeMatches')) fail('未能可靠设置拼多多报表日期，已停止导出，未归档任何文件');
    if (!await call('query')) fail('未找到唯一的拼多多报表查询控件，未提交导出');
    if (!await waitFor(async () => await ready() && await call('rangeMatches'), 15000)) fail('查询后的报表日期与任务不一致');
    previous = await call('rows');
    if (!await call('canExport')) fail('未找到唯一的拼多多导出控件，未提交导出');
    save({previous, submitted:true});
    downloads.expect();
    if (!await call('export')) { downloads.expect(false); if (request.reportCheckpoint) rmSync(request.reportCheckpoint, {force:true}); fail('未找到唯一的拼多多导出控件，未归档任何文件'); }
  } else downloads.expect();
  await progress('waiting_platform_download');
  let downloadClicked = false;
  let lastRefresh = Date.now();
  let openedList = false;
  return downloads.get(async () => {
    if (!await ready()) return;
    if (!await call('options')) return;
    if (downloadClicked) return;
    downloadClicked = Boolean(await call('download', {previous}));
    if (!downloadClicked && !openedList) openedList = Boolean(await call('list'));
    if (!downloadClicked && Date.now() - lastRefresh > 5000) {
      await call('refresh'); lastRefresh = Date.now();
    }
  }, 180000);
}

async function runPinduoduoOnce(request, config, profileSession, progress, { openWindow, beginDownload, waitFor, fail }) {
  const binding = request.operation === 'bind';
  const login = binding || request.operation === 'login';
  const entering = request.operation === 'open';
  const exporting = request.operation === 'export';
  const report = exporting && Object.hasOwn(config.reports ?? {}, request.kind) && config.reports[request.kind];
  if (!login && !entering && !report) fail('不支持该拼多多报表');
  if (!binding && !request.identity) fail('请先绑定拼多多店铺', 'login_required');

  const reportOrigin = report?.origin ?? config.origin;
  let reportPaths = report?.paths ?? [];
  const reportPage = (value) => {
    const url = httpsUrl(value);
    return url?.origin === reportOrigin && reportPaths.some((path) => url.pathname === path || url.pathname.startsWith(`${path}/`));
  };
  const allowed = (value) => {
    const origin = httpsUrl(value)?.origin;
    return origin === config.origin || (exporting && origin === reportOrigin);
  };
  const home = new URL(config.homePath, config.origin);
  if (!allowed(home.href)) fail('拼多多商家后台地址配置无效');
  const title = 'ZHERON · 拼多多商家后台';
  const { window, contents } = openWindow(profileSession, login, title);
  const downloads = exporting ? beginDownload(profileSession, contents, request, [], (item, source) => {
    const chain = item.getURLChain();
    return reportPage(source.getURL()) && chain.length > 0 && chain.every((url) => reportAttachment(url, reportOrigin));
  }) : undefined;
  let leaveOpen = false;
  let loadFailed = false;
  let returningToDetails = false;
  let wrongShop = false;
  const restrict = (event, target) => {
    const url = typeof target === 'string' ? target : event.url;
    if (allowed(url)) return;
    if (downloads?.isExpected() && reportPage(contents.getURL()) && reportAttachment(url, reportOrigin)) return;
    event.preventDefault();
    downloads?.noteBlockedNavigation(url);
  };
  contents.on('will-navigate', restrict);
  contents.on('will-redirect', (event, target, _inPlace, isMainFrame) => {
    if ((event.isMainFrame ?? isMainFrame) !== false) restrict(event, target);
  });
  contents.setWindowOpenHandler(({ url }) => {
    if (downloads?.isExpected() && reportPage(contents.getURL()) && reportAttachment(url, reportOrigin)
      && (!allowed(url) || /^blob:/.test(url))) {
      contents.downloadURL(url);
    } else if (allowed(url)) {
      void contents.loadURL(url).catch(() => {});
    }
    return { action: 'deny' };
  });

  try {
    async function load(url) {
      await contents.loadURL(url).catch((error) => {
        if (error.code !== 'ERR_ABORTED') loadFailed = true;
      });
    }
    const checkLogin = () => {
      if (contents.isDestroyed()) fail('拼多多窗口已关闭，请重新打开', exporting ? 'error' : 'login_required');
      return /^\/(?:login|passport)(?:[/.]|$)/.test(httpsUrl(contents.getURL())?.pathname ?? '');
    };
    const accountLogin = createAccountLogin(request, progress);
    const readShop = async () => {
      const onLoginPage = checkLogin();
      const page = contents.getURL();
      if (!allowed(page)) {
        if (loadFailed) fail('无法打开拼多多商家后台，请检查网络后重试');
        return null;
      }
      const pathname = new URL(page).pathname.replace(/\/$/, '');
      if (onLoginPage) {
        const challenge = await contents.executeJavaScriptInIsolatedWorld(1001, [{code: `(${reportControl.toString()})('verification')`}]);
        if (challenge === 'account_restricted') fail('拼多多提示账号异常，请在平台解除账号限制后重试', 'login_required');
        if (login || exporting) await accountLogin(contents);
        if (!login && !exporting) fail('拼多多登录已失效，请重新登录', 'login_required');
        if (exporting) { window.show(); await progress('waiting_verification'); }
        returningToDetails = false;
        await progress('waiting_scan');
        return null;
      }
      if (contents.isLoadingMainFrame()) return null;
      try {
        if (pathname !== config.shopPath) {
          if (!returningToDetails) {
            const link = await contents.executeJavaScriptInIsolatedWorld(1001, [
              { code: `(${shopInformationLink.toString()})(${JSON.stringify(config.shopLinkPath)})` },
            ]);
            if (httpsUrl(link)?.origin === config.origin) {
              returningToDetails = true;
              const shopPage = new URL(config.shopPath, config.origin);
              if (!allowed(shopPage.href)) fail('拼多多店铺信息地址配置无效');
              void load(shopPage.href);
            }
          }
          return null;
        }
        if (binding) await progress('identifying');
        const current = await contents.executeJavaScriptInIsolatedWorld(1001, [
          { code: `(${shopInformation.toString()})()` },
        ]);
        if (!current?.identity) return null;
        if (!binding && current.identity !== request.identity) {
          wrongShop = true;
          if (!login) fail('当前拼多多店铺与绑定店铺不一致', 'login_required');
          returningToDetails = false;
          window.setTitle(`${title} · 请切回已绑定的店铺`);
          return null;
        }
        return current;
      } catch (error) {
        if (contents.isDestroyed() || contents.isLoadingMainFrame() || contents.getURL() !== page) return null;
        throw error;
      }
    };
    void load(home.href);
    const shop = await waitFor(readShop, login || exporting ? 180000 : 20000);
    if (!shop) {
      if (wrongShop) fail('请切回原拼多多店铺后重试', 'login_required');
      fail('无法核验拼多多店铺，请完成登录并打开「店铺管理 → 店铺信息」', 'login_required');
    }
    await profileSession.cookies.flushStore();
    if (exporting) {
      let target = report.path ? new URL(report.path, reportOrigin) : null;
      if (report.linkLabel) {
        const url = await contents.executeJavaScriptInIsolatedWorld(1001, [
          { code: `(${merchantMenuLink.toString()})(${JSON.stringify(report.linkLabel)})` },
        ]);
        target = httpsUrl(url);
        if (target?.origin === config.origin) reportPaths = [target.pathname];
      }
      if (!target || !reportPage(target.href)) fail(`未找到${report.name}的商家后台入口`);
      const downloadTitle = `${title} · ${report.name} · ${request.startDate} 至 ${request.endDate}`;
      window.setTitle(downloadTitle);
      await load(target.href);
      if (checkLogin()) {
        window.show(); await progress('waiting_verification');
        if (!await waitFor(() => !checkLogin(), 180000)) fail('拼多多身份验证尚未完成', 'verification_required');
        returningToDetails = false; await load(home.href);
        if (!await waitFor(readShop, 20000)) fail('验证后无法核验拼多多店铺', 'login_required');
        await progress('verification_completed'); await load(target.href);
      }
      if (!reportPage(contents.getURL())) fail(`拼多多未打开${report.name}，请检查店铺报表权限`);
      window.show();
      window.focus();
      const filename = await automateReport(contents, request, downloads, progress,
        async () => { window.show(); return checkLogin(); }, waitFor, fail);
      downloads.expect(false);
      returningToDetails = false;
      void load(home.href);
      if (!await waitFor(readShop, 20000)) fail('下载后无法重新核验拼多多店铺', 'login_required');
      return { status: 'ok', ...shop, filename };
    }
    if (entering) {
      window.show();
      window.focus();
      leaveOpen = true;
    }
    return { status: 'ok', ...shop };
  } finally {
    downloads?.close();
    if (!leaveOpen && !window.isDestroyed()) window.close();
  }
}

async function runPinduoduo(request, config, profileSession, progress, helpers) {
  for (let attempt = 0; attempt < 2; attempt++) {
    try { return await runPinduoduoOnce(request, config, profileSession, progress, helpers); }
    catch (error) {
      if (request.operation !== 'export' || attempt || error.status === 'login_required'
        || error.status === 'verification_required'
        || !/下载中断|未收到报表文件|拼多多报表生成或下载超时|无法打开拼多多|ERR_(NETWORK|CONNECTION|TIMED_OUT)/.test(error.userMessage || error.message)) throw error;
      await progress('retrying_download');
    }
  }
}

module.exports = { runPinduoduo, reportControl, automateReport };
