const { createAccountLogin } = require('./account-login.cjs');
const path = require("node:path");
const { orderAutomation } = require("./douyin-orders.cjs");

const storeMarker = "[class*='index_headerShopName__']";
const allowedOperations = new Set(["bind", "login", "open", "export"]);
const externalStoreMarkers = {
  "https://compass.jinritemai.com": "[class*='shopHeaderWrapper'] [class^='userName-']",
  "https://buyin.jinritemai.com": ".btn-item-role-exchange-name__title",
};

function merchantURL(value, origin) {
  if (!URL.canParse(value)) return false;
  const url = new URL(value);
  return url.protocol === "https:" && url.origin === origin && !url.username && !url.password;
}

function attachmentURL(value, origin) {
  if (!URL.canParse(value)) return false;
  const url = new URL(value);
  if (url.protocol === "blob:") return url.origin === origin;
  return url.protocol === "https:" && !url.port && !url.username && !url.password
    && (url.origin === origin || /\.(?:jinritemai\.com|ecombdstatic\.com)$/.test(url.hostname));
}

function loginPage(contents, origin) {
  const url = contents.getURL();
  return merchantURL(url, origin) && /^\/login(?:\/|$)/.test(new URL(url).pathname);
}

async function smsLoginHint(contents) {
  const url = contents.getURL();
  try {
    return await contents.executeJavaScriptInIsolatedWorld(1001, [{ code: `(() => {
      const control = [...document.querySelectorAll('.account-center-code-captcha')]
        .find((element) => element.getClientRects().length && element.textContent.trim() === '发送验证码');
      const phone = [...document.querySelectorAll('input[placeholder="手机号码"]')]
        .find((element) => element.getClientRects().length);
      if (!control || !phone) return '';
      const disabled = control.matches('.disable, :disabled, [aria-disabled="true"]');
      if (!disabled) return '';
      const warning = control.getAttribute('title')?.trim() ?? '';
      if (warning === '手机号码不能为空') {
        return phone.value.length
          ? '手机号已显示，抖店尚未识别，请重新键入号码'
          : '请输入手机号后发送验证码';
      }
      if (/^(手机号码|手机号).*(格式|有误|不正确)/.test(warning)) return '请检查手机号格式';
      if (/勾选.*协议|同意.*协议/.test(warning)) return '请阅读并勾选抖店登录协议';
      if (/频繁|稍后再试/.test(warning)) return '抖店提示短信操作需稍后重试';
      return '';
    })()` }]);
  } catch (error) {
    if (contents.isDestroyed() || contents.isLoadingMainFrame() || contents.getURL() !== url) return '';
    throw error;
  }
}

async function readStore(contents, origin) {
  if (contents.isDestroyed() || !merchantURL(contents.getURL(), origin) || loginPage(contents, origin)) return null;
  const url = contents.getURL();
  try {
    // The merchant shell uses this signed-in object to render the selected shop.
    // Return just its identifiers. Session credentials never leave the profile.
    return await contents.mainFrame.executeJavaScript(`(() => {
      const account = window.__INITIAL_USER_INFO__;
      const store = account?.data ?? account;
      const header = document.querySelector(${JSON.stringify(storeMarker)});
      const id = (value) => (typeof value === 'string' && /^[1-9][0-9]{0,24}$/.test(value))
        || (Number.isSafeInteger(value) && value > 0) ? String(value) : null;
      const shopName = typeof store?.shop_name === 'string' ? store.shop_name.trim() : '';
      const shopId = id(store?.id);
      if (!header?.getClientRects().length || !shopName || !shopId) return null;
      const shownName = header.querySelector("[class*='index_userName__']")?.getAttribute('title')?.trim();
      if (shownName !== shopName) return null;
      const accountId = id(store.sub_toutiao_id) || id(store.toutiao_id);
      return { shopName, identity: shopId, platformShopId: shopId,
        accountName: accountId ? '账号 ID ' + accountId : null };
    })()`);
  } catch (error) {
    if (contents.isDestroyed() || contents.isLoadingMainFrame() || contents.getURL() !== url) return null;
    throw error;
  }
}

async function runDouyin(request, config, profileSession, progress, { openWindow, beginDownload, waitFor, fail }) {
  if (!allowedOperations.has(request.operation)) fail("未知抖店采集操作");
  const binding = request.operation === "bind";
  const login = binding || request.operation === "login";
  const exporting = request.operation === "export";
  const report = exporting && config.reports[request.kind];
  if (!binding && !request.identity) fail("请先扫码绑定抖店", "login_required");
  if (exporting && (!report || !path.isAbsolute(request.destination) || !/^\d{4}-\d{2}-\d{2}$/.test(request.startDate)
      || !/^\d{4}-\d{2}-\d{2}$/.test(request.endDate))) fail("请选择有效的抖店报表和日期范围");

  const title = exporting
    ? `StaffDeck · 抖店${report.title} · ${request.startDate} 至 ${request.endDate}`
    : "StaffDeck · 抖店工作台";
  const { window, contents } = openWindow(profileSession, login, title);
  // Platform date pickers need a rendered window to finish their animations.
  if (report?.automatic) window.showInactive();
  const { origin } = config;
  const reportOrigin = report?.origin ?? origin;
  const externalMarker = externalStoreMarkers[reportOrigin];
  if (reportOrigin === "https://buyin.jinritemai.com") {
    window.setSize(1400, 900);
    window.focus();
  }
  if (reportOrigin !== origin && !externalMarker) fail("抖店报表站点未配置");
  const reportPage = (url) => merchantURL(url, reportOrigin)
    && report.paths.some((prefix) => new URL(url).pathname.startsWith(prefix));
  const trustedPage = (url) => merchantURL(url, origin) || (exporting && reportPage(url));
  const downloads = exporting ? beginDownload(profileSession, contents, request, [], (item, source) => (
    reportPage(source.getURL()) && item.getURLChain().length > 0
      && item.getURLChain().every((url) => attachmentURL(url, reportOrigin))
  )) : undefined;
  let leaveOpen = false;

  function restrict(event, destination) {
    const url = typeof destination === "string" ? destination : event.url;
    if (trustedPage(url) || (downloads?.isExpected() && reportPage(contents.getURL()) && attachmentURL(url, reportOrigin))) return;
    event.preventDefault();
    downloads?.noteBlockedNavigation(url);
  }
  contents.on("will-navigate", restrict);
  contents.on("will-redirect", (event, target, _inPlace, isMainFrame) => {
    if ((event.isMainFrame ?? isMainFrame) !== false) restrict(event, target);
  });
  contents.setWindowOpenHandler(({ url }) => {
    // Keep report navigation in the same window that the user is operating.
    if (trustedPage(url) || (downloads?.isExpected() && reportPage(contents.getURL()) && attachmentURL(url, reportOrigin))) {
      if (downloads?.isExpected() && !trustedPage(url)) contents.downloadURL(url);
      else void contents.loadURL(url).catch(() => {});
    }
    return { action: "deny" };
  });

  async function open(route, base = origin) {
    const target = new URL(route, base);
    if (!trustedPage(target.href)) fail("抖店采集地址无效");
    let resolveReady;
    let timeout;
    const ready = new Promise((resolve, reject) => {
      resolveReady = resolve;
      timeout = setTimeout(() => reject(new Error("navigation-timeout")), 20000);
    });
    contents.once("dom-ready", resolveReady);
    try {
      await Promise.race([contents.loadURL(target.href), ready]);
    } catch (error) {
      if (contents.isDestroyed()) fail("抖店采集窗口已关闭，请重试");
      if (error.code !== "ERR_ABORTED" && !loginPage(contents, origin)) fail("未能打开抖店，请检查网络后重试");
    } finally {
      clearTimeout(timeout);
      contents.removeListener("dom-ready", resolveReady);
    }
  }

  let wrongShop = false;
  let verifiedShop;
  async function requireShop(expectedId) {
    if (contents.isDestroyed()) fail("抖店采集窗口已关闭，请补跑后继续下载");
    if (loginPage(contents, origin)) fail("抖店登录已失效，请重新登录", "login_required");
    if (externalMarker && reportPage(contents.getURL())) {
      const url = contents.getURL();
      const label = await contents.executeJavaScriptInIsolatedWorld(1001, [{ code: `(() => {
        const names = [...document.querySelectorAll(${JSON.stringify(externalMarker)})].filter((el) => el.getClientRects().length > 0);
        return names.length === 1 ? names[0].textContent.trim() : null;
      })()` }]).catch(() => null);
      if (contents.getURL() !== url || !label) return null;
      if (label !== verifiedShop?.shopName || verifiedShop.identity !== expectedId) {
        fail("报表页面显示的店铺与绑定店铺不一致", "login_required");
      }
      return verifiedShop;
    }
    const current = await readStore(contents, origin);
    if (current && current.identity !== expectedId) fail("当前抖店与任务店铺不一致，请切回原店铺", "login_required");
    return current;
  }

  try {
    await open(config.homePath);
    const accountLogin = createAccountLogin(request, progress);
    const shop = await waitFor(async () => {
      if (contents.isDestroyed()) fail("抖店登录窗口已关闭，请重新扫码", "login_required");
      if (loginPage(contents, origin)) {
        if (login) await accountLogin(contents);
        if (!login) fail("抖店登录已失效，请重新登录", "login_required");
        const hint = await smsLoginHint(contents);
        window.setTitle(hint ? `StaffDeck · 抖店工作台 · ${hint}` : title);
        await progress("waiting_scan");
        return null;
      }
      const current = await readStore(contents, origin);
      if (!current) return null;
      if (binding) await progress("identifying");
      if (!binding && current.identity !== request.identity) {
        wrongShop = true;
        if (!login) fail("当前抖店与绑定店铺不一致，请重新登录原店铺", "login_required");
        window.setTitle("StaffDeck · 抖店账号不匹配，请登录原店铺");
        return null;
      }
      return current;
    }, login ? 180000 : 12000);
    if (!shop) fail(wrongShop ? "请登录原抖店后重试" : "未能识别已登录的抖店，请确认已进入店铺工作台", "login_required");
    if (exporting) {
      verifiedShop = shop;
      await open(report.path, reportOrigin);
      if (!await waitFor(async () => (await requireShop(shop.identity)) && reportPage(contents.getURL()), 15000)) {
        fail("未能打开该店铺的报表页面，请检查子账号权限");
      }
      let checkDownload = () => requireShop(shop.identity);
      if (report.automatic) {
        const automation = orderAutomation({ contents, origin: reportOrigin, request, fail, waitFor, open, requireShop });
        const showVerification = async () => {
          await progress("waiting_platform_download");
          window.show();
          window.focus();
        };
        if (request.kind === "refunds") {
          downloads.expect();
          await automation.exportRefunds();
        } else if (request.kind === "douyin_product_list") {
          downloads.expect();
          await automation.exportProductList();
        } else if (externalMarker) {
          const reportId = await automation.exportAffiliate(reportOrigin);
          downloads.expect();
          if (!await waitFor(() => automation.page("affiliateDownload", { reportId }), 12000)) {
            fail("找不到已核验的精选联盟报表下载按钮");
          }
        } else {
          const reportId = await automation.prepare(showVerification);
          downloads.expect();
          if (!await waitFor(() => automation.page("download", { reportId }), 12000)) {
            fail("找不到已核验抖店订单报表的下载按钮，请补跑");
          }
        }
        let verificationShown = false;
        let noticeConfirmed = false;
        checkDownload = async () => {
          await requireShop(shop.identity);
          if (!noticeConfirmed) noticeConfirmed = await automation.page("confirmNotice");
          if (!verificationShown && await automation.page("verification")) {
            verificationShown = true;
            await showVerification();
          }
        };
      } else {
        await progress("waiting_platform_download");
        downloads.expect();
        window.show();
        window.focus();
      }
      const filename = await downloads.get(checkDownload, report.automatic ? 350000 : 480000);
      if (!await requireShop(shop.identity)) fail("下载后无法核验抖店身份，请补跑后重试");
      await profileSession.cookies.flushStore();
      return { status: "ok", ...shop, filename };
    }
    await profileSession.cookies.flushStore();
    if (request.operation === "open") {
      window.show();
      window.focus();
      leaveOpen = true;
    }
    return { status: "ok", ...shop };
  } finally {
    downloads?.close();
    if (!leaveOpen && !window.isDestroyed()) window.close();
  }
}

module.exports = { runDouyin };
