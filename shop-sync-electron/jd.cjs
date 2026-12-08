const { createAccountLogin } = require('./account-login.cjs');
const path = require('node:path');
const { exportJDOrders, orderExportPath } = require('./jd-orders.cjs');
const { exportShangzhi, shangzhiCenter, shangzhiDimensions } = require('./jd-shangzhi.cjs');

const portalSelector = '#jdb-shop-portal';
const shangzhiOrigin = 'https://jdsz.jd.com';
const shangzhiAttachment = 'https://storage.jd.com';
const orderAttachment = 'https://export.shop.jd.com/exportCenter/export.action';

function trustedOrigin(value, origins) {
  if (!URL.canParse(value)) return false;
  const url = new URL(value);
  return url.protocol === 'https:' && !url.username && !url.password && origins.includes(url.origin);
}

async function readShop(contents, origin) {
  const page = contents.getURL();
  if (!trustedOrigin(page, [origin])) return null;
  try {
    return await contents.mainFrame.executeJavaScript(`(${readPortalShop.toString()})(${JSON.stringify(portalSelector)})`);
  } catch (error) {
    if (contents.isDestroyed() || contents.isLoadingMainFrame() || contents.getURL() !== page) return null;
    throw error;
  }
}

async function readPortalShop(selector) {
  const portal = document.querySelector(selector);
  if (!portal?.querySelector('.header')?.getClientRects().length) return null;
  // Read the account record already loaded by the first-party workbench.
  const keys = Object.getOwnPropertyNames(window).filter((key) => /^__jdm_portal_\d+_\d+_promise_api_accountInfo$/.test(key));
  if (keys.length !== 1 || typeof window[keys[0]]?.then !== 'function') return null;
  const [promiseKey] = keys;
  const info = await Promise.race([window[promiseKey], new Promise((resolve) => setTimeout(resolve, 1000))])
    .catch(() => null);
  const type = Number(info?.currentBelongType);
  if (!Number.isSafeInteger(type) || type <= 0 || !Array.isArray(info?.belongVos)) return null;
  const belongs = info.belongVos.filter((item) => Number(item?.belongType) === type);
  const id = (value) => {
    if (typeof value === 'number' && !Number.isSafeInteger(value)) return '';
    const text = typeof value === 'string' || typeof value === 'number' ? String(value) : '';
    return /^[1-9][0-9]{0,24}$/.test(text) ? text : '';
  };
  const normalize = (value) => typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : '';
  const verify = (candidates, scope, allowTruncation = false) => {
    const expected = [...new Set(candidates.map(normalize).filter(Boolean))];
    const prefixMatches = new Set();
    for (const element of scope.querySelectorAll('*')) {
      const labels = [element.getAttribute('title'), element.getAttribute('aria-label'), element.textContent]
        .map(normalize);
      const exact = expected.find((text) => labels.includes(text));
      const prefixes = allowTruncation ? labels.filter((label) => /(?:\.{3}|…+)$/.test(label))
        .map((label) => label.replace(/(?:\.{3}|…+)$/, '')).filter((prefix) => prefix.length >= 8) : [];
      const partial = expected.filter((text) => prefixes.some((prefix) => text.startsWith(prefix)));
      if ((exact || partial.length) && element.checkVisibility({ visibilityProperty: true, opacityProperty: true })) {
        if (exact) return exact;
        for (const value of partial) prefixMatches.add(value);
      }
    }
    return prefixMatches.size === 1 ? [...prefixMatches][0] : null;
  };
  const menuNames = [...portal.querySelectorAll('.shop-menu-accountV1__right-account-top-name[title]')]
    .filter((element) => element.checkVisibility({ visibilityProperty: true, opacityProperty: true }))
    .map((element) => normalize(element.getAttribute('title'))).filter(Boolean);
  const currentVendor = id(info.venderId);
  // Some self-operated accounts provide only business and vendor IDs in the account record.
  const menuName = belongs.length === 1 && menuNames.length === 1 && currentVendor
    && currentVendor === id(belongs[0].venderId) ? menuNames[0] : null;
  const shops = belongs.map((store) => ({
    shopName: verify([store.shopName, store.belongName], portal, true) || menuName,
    bizId: id(store.belongBizId),
    shopId: id(store.shopId),
  })).filter((store) => store.bizId && store.shopName);
  if (shops.length !== 1) return null;
  const [{ shopName, bizId, shopId }] = shops;
  const identity = `${type}:${bizId}`;
  return { shopName, identity, platformShopId: shopId || identity,
    accountName: verify([info.pin, info.loginName, info.accountName], portal.querySelector('.header')) };
}

async function runJD(request, config, profileSession, progress, { openWindow, beginDownload, waitFor, fail }) {
  const binding = request.operation === 'bind';
  const login = binding || request.operation === 'login';
  const entering = request.operation === 'open';
  const dimension = shangzhiDimensions.get(request.kind);
  const orders = request.kind === 'jd_orders';
  const exporting = request.operation === 'export' && (orders || Boolean(dimension));
  if (!login && !entering && !exporting) fail('京东暂不支持该报表');
  if (exporting && (!path.isAbsolute(request.destination) || !request.shopName)) fail('京东报表缺少店铺或保存位置');
  if (!binding && !request.identity) fail('请先扫码绑定京东店铺', 'login_required');

  const loginPage = (url) => trustedOrigin(url, config.loginOrigins);
  const title = 'StaffDeck · 京麦工作台';
  const { window, contents, preferences } = openWindow(profileSession, login, title);
  const authWindows = new Set();
  let leaveOpen = false;
  let reportReady = false;
  let navigationError;
  const downloadPage = orders ? new URL(orderExportPath, config.origin).href : shangzhiCenter;
  const onDownloadCenter = (url) => typeof url === 'string' && url.split(/[?#]/)[0] === downloadPage;
  const orderFile = (url) => typeof url === 'string' && url.split(/[?#]/)[0] === orderAttachment;
  const downloads = exporting ? beginDownload(profileSession, contents, request, [], (item, source) => {
    const chain = item.getURLChain();
    return onDownloadCenter(source.getURL()) && chain.length > 0
      && (orders ? chain.every(orderFile) : chain.every((url) => trustedOrigin(url, [shangzhiAttachment, shangzhiOrigin])));
  }) : undefined;
  const allowed = (url) => loginPage(url) || trustedOrigin(url, [config.origin])
    || (reportReady && trustedOrigin(url, [shangzhiOrigin]))
    || (leaveOpen && trustedOrigin(url, config.workbenchOrigins ?? []));
  const secureWorkbenchEntry = (url) => leaveOpen && url === 'https://sz.jd.com/sz/view/indexs.html'
    ? 'https://jdsz.jd.com/szweb/view/index/home.html' : url;
  const restrict = (event, target) => {
    const url = typeof target === 'string' ? target : event.url;
    const entry = secureWorkbenchEntry(url);
    if (entry === url && allowed(url)) return;
    event.preventDefault();
    if (entry !== url && allowed(entry)) void contents.loadURL(entry).catch(() => {});
  };
  function restrictNavigation(page) {
    page.on('will-navigate', restrict);
    page.on('will-redirect', (event, target, _inPlace, isMainFrame) => {
      if ((event.isMainFrame ?? isMainFrame) !== false) restrict(event, target);
    });
  }
  restrictNavigation(contents);
  contents.setWindowOpenHandler(({ url }) => {
    if (reportReady && downloads.isExpected() && onDownloadCenter(contents.getURL())
      && (orders ? orderFile(url) : trustedOrigin(url, [shangzhiAttachment]))) {
      contents.downloadURL(url);
      return { action: 'deny' };
    }
    if (login && loginPage(contents.getURL()) && loginPage(url)) {
      // Keep the opener so official verification windows can report completion back to the login page.
      return { action: 'allow', overrideBrowserWindowOptions: { parent: window, webPreferences: preferences } };
    }
    const entry = secureWorkbenchEntry(url);
    if (allowed(entry)) void contents.loadURL(entry).catch(() => {});
    return { action: 'deny' };
  });
  contents.on('did-create-window', (child) => {
    authWindows.add(child);
    child.once('closed', () => authWindows.delete(child));
    restrictNavigation(child.webContents);
    child.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  });

  try {
    const home = new URL(config.homePath, config.origin).href;
    if (!trustedOrigin(home, [config.origin])) fail('京麦工作台地址配置无效');
    void contents.loadURL(home).catch((error) => {
      if (error.code !== 'ERR_ABORTED') navigationError = error;
    });
    let wrongShop = false;
    let reachedPortal = false;
    const accountLogin = createAccountLogin(request, progress);
    const shop = await waitFor(async () => {
      if (contents.isDestroyed()) fail('京麦窗口已关闭，请重新打开', 'login_required');
      const url = contents.getURL();
      if (navigationError && !allowed(url)) fail('无法打开京麦工作台，请检查网络后重试');
      if (loginPage(url)) {
        if (login) await accountLogin(contents);
        if (!login) fail('京麦登录已失效，请重新登录', 'login_required');
        await progress('waiting_scan');
        return null;
      }
      if (!trustedOrigin(url, [config.origin])) return null;
      reachedPortal = true;
      const current = await readShop(contents, config.origin);
      if (!current) return null;
      if (binding) await progress('identifying');
      if (!binding && current.identity !== request.identity) {
        wrongShop = true;
        if (!login) fail('当前京麦店铺与绑定店铺不一致，请重新登录原店铺', 'login_required');
        window.setTitle(`${title} · 请切回已绑定的店铺`);
        return null;
      }
      return current;
    }, login ? 180000 : 20000);
    if (!shop) {
      if (wrongShop) fail('请切回原京东店铺后重试', 'login_required');
      if (reachedPortal) fail('无法核验店铺身份，请确认京麦工作台已显示要绑定的店铺', 'login_required');
      fail('京麦登录尚未完成，请重新打开登录窗口', 'login_required');
    }
    await profileSession.cookies.flushStore();
    if (exporting) {
      reportReady = true;
      window.setSize(1320, 900);
      window.showInactive();
      contents.focus();
      const helpers = { progress, waitFor, fail, loginPage };
      const filename = orders ? await exportJDOrders(request, contents, downloads, {
        ...helpers,
        origin: config.origin,
        accountName: shop.accountName,
        verifyShop: async () => {
          // The orders app uses the verified merchant window but can omit the full store record.
          const current = await readShop(contents, config.origin);
          return !current || current.identity === request.identity;
        },
      }) : await exportShangzhi(request, dimension, contents, downloads, helpers);
      return { status: 'ok', filename, ...shop };
    }
    if (entering) {
      leaveOpen = true;
      window.show();
      window.focus();
    }
    return { status: 'ok', ...shop };
  } finally {
    downloads?.close();
    for (const child of authWindows) child.destroy();
    if (!leaveOpen && !window.isDestroyed()) window.close();
  }
}

module.exports = { runJD };
