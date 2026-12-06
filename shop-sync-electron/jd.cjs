const portalSelector = '#jdb-shop-portal .header';
const accountPromise = '__jdm_portal_250330_1743178691002_promise_api_accountInfo';

function trustedOrigin(value, origins) {
  if (!URL.canParse(value)) return false;
  const url = new URL(value);
  return url.protocol === 'https:' && !url.username && !url.password && origins.includes(url.origin);
}

async function readShop(contents, origin) {
  const page = contents.getURL();
  if (!trustedOrigin(page, [origin])) return null;
  try {
    return await contents.mainFrame.executeJavaScript(`(${readPortalShop.toString()})(${JSON.stringify(portalSelector)}, ${JSON.stringify(accountPromise)})`);
  } catch (error) {
    if (contents.isDestroyed() || contents.isLoadingMainFrame() || contents.getURL() !== page) return null;
    throw error;
  }
}

async function readPortalShop(selector, promiseKey) {
  const header = document.querySelector(selector);
  if (!header?.getClientRects().length) return null;
  // Read the account record already loaded by the first-party workbench.
  const info = await Promise.race([window[promiseKey], new Promise((resolve) => setTimeout(resolve, 1000))])
    .catch(() => null);
  const type = Number(info?.currentBelongType);
  if (!Number.isSafeInteger(type) || type <= 0 || !Array.isArray(info?.belongVos)) return null;
  const belongs = info.belongVos.filter((item) => Number(item?.belongType) === type);
  if (belongs.length !== 1) return null;
  const [store] = belongs;
  const id = (value) => {
    if (typeof value === 'number' && !Number.isSafeInteger(value)) return '';
    const text = typeof value === 'string' || typeof value === 'number' ? String(value) : '';
    return /^[1-9][0-9]{0,24}$/.test(text) ? text : '';
  };
  const normalize = (value) => typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : '';
  const shown = new Set([...header.querySelectorAll('*')].flatMap((element) => {
    if (!element.getClientRects().length) return [];
    return [normalize(element.getAttribute('title')), normalize(element.textContent)];
  }));
  const verifiedText = (...candidates) => candidates.map(normalize).find((value) => value && shown.has(value));
  const bizId = id(store.belongBizId);
  const shopName = verifiedText(store.shopName, store.belongName);
  if (!bizId || !shopName) return null;
  const identity = `${type}:${bizId}`;
  return { shopName, identity, platformShopId: id(store.shopId) || identity,
    accountName: verifiedText(info.pin, info.loginName, info.accountName) || null };
}

async function runJD(request, config, profileSession, progress, { openWindow, waitFor, fail }) {
  const binding = request.operation === 'bind';
  const login = binding || request.operation === 'login';
  const entering = request.operation === 'open';
  if (!login && !entering) fail('京东报表待联调');
  if (!binding && !request.identity) fail('请先扫码绑定京东店铺', 'login_required');

  const loginPage = (url) => trustedOrigin(url, config.loginOrigins);
  const allowed = (url) => loginPage(url) || trustedOrigin(url, [config.origin]);
  const title = 'StaffDeck · 京麦工作台';
  const { window, contents } = openWindow(profileSession, login, title);
  let leaveOpen = false;
  let navigationError;
  const restrict = (event, url) => {
    if (!allowed(url)) event.preventDefault();
  };
  contents.on('will-navigate', restrict);
  contents.on('will-redirect', (event, url, _inPlace, isMainFrame) => {
    if ((event.isMainFrame ?? isMainFrame) !== false) restrict(event, url);
  });
  contents.setWindowOpenHandler(({ url }) => {
    if (allowed(url)) void contents.loadURL(url).catch(() => {});
    return { action: 'deny' };
  });

  try {
    const home = new URL(config.homePath, config.origin).href;
    if (!trustedOrigin(home, [config.origin])) fail('京麦工作台地址配置无效');
    void contents.loadURL(home).catch((error) => {
      if (error.code !== 'ERR_ABORTED') navigationError = error;
    });
    let wrongShop = false;
    let reachedPortal = false;
    const shop = await waitFor(async () => {
      if (contents.isDestroyed()) fail('京麦窗口已关闭，请重新打开', 'login_required');
      const url = contents.getURL();
      if (navigationError && !allowed(url)) fail('无法打开京麦工作台，请检查网络后重试');
      if (loginPage(url)) {
        if (!login) fail('京麦登录已失效，请重新登录', 'login_required');
        await progress('waiting_scan');
        return null;
      }
      if (!trustedOrigin(url, [config.origin])) return null;
      reachedPortal = true;
      if (binding) await progress('identifying');
      const current = await readShop(contents, config.origin);
      if (!current) return null;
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
    if (entering) {
      window.show();
      window.focus();
      leaveOpen = true;
    }
    return { status: 'ok', ...shop };
  } finally {
    if (!leaveOpen && !window.isDestroyed()) window.close();
  }
}

module.exports = { runJD };
