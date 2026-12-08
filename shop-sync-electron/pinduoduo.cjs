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

async function runPinduoduo(request, config, profileSession, progress, { openWindow, beginDownload, waitFor, fail }) {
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
  const title = 'StaffDeck · 拼多多商家后台';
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
        if (login) await accountLogin(contents);
        if (!login) fail('拼多多登录已失效，请重新登录', 'login_required');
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
    const shop = await waitFor(readShop, login ? 180000 : 20000);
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
      if (checkLogin()) fail('拼多多登录已失效，请重新登录', 'login_required');
      if (!reportPage(contents.getURL())) fail(`拼多多未打开${report.name}，请检查店铺报表权限`);
      window.show();
      window.focus();
      downloads.expect();
      await progress('waiting_platform_download');
      const filename = await downloads.get(() => {
        if (checkLogin()) fail('拼多多登录已失效，请重新登录', 'login_required');
      }, 450000);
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

module.exports = { runPinduoduo };
