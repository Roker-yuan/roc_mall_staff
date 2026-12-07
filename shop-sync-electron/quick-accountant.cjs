const { readFileSync, renameSync, rmSync, writeFileSync } = require("node:fs");
const path = require("node:path");

const origin = "https://www.topkjs.com";
const modalSelector = "#mono-background-download-modal";

function allowUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.port && !url.username && !url.password
      && (url.origin === origin || /(^|\.)(?:taobao|tmall)\.com$/.test(url.hostname));
  } catch {
    return false;
  }
}

function controls(operation, value, dialogSelector) {
  const visible = (element) => element?.getClientRects().length && getComputedStyle(element).visibility === "visible";
  const find = (selector, root = document) => [...root.querySelectorAll(selector)].filter(visible);
  const unique = (items) => items.length === 1 ? items[0] : null;
  const text = (element) => element?.textContent.replace(/\s+/g, " ").trim() || "";
  const button = (label, root) => unique(find("button, input[type=submit]", root)
    .filter((element) => (element.matches("button") ? text(element) : element.value) === label));
  const click = (element) => {
    if (!element || element.matches(":disabled,[aria-disabled=true]")) return false;
    element.click();
    return true;
  };
  const fill = (element, content) => {
    if (!element || element.disabled || element.readOnly) return false;
    element.focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(element, content);
    element.dispatchEvent(new Event("input", { bubbles: true }));
    element.dispatchEvent(new Event("change", { bubbles: true }));
    element.blur();
    return element.value === content;
  };
  const modal = unique(find(dialogSelector));
  const passwordDialog = () => unique(find("input[type=password]").map((field) => {
    const panel = field.closest(".modal, [role=dialog]");
    return panel && text(panel).includes("数据导出二次验证") && { field, panel };
  }).filter(Boolean));

  switch (operation) {
    case "shop": return text(unique(find("#user-info-dropdown")));
    case "login": return click(unique(find("a[href]").filter((element) =>
      new URL(element.href).origin === location.origin && new URL(element.href).pathname === "/sessions/new")));
    case "trades": return click(unique(find('a[href="#trades"], a[href="/#trades"]')
      .filter((element) => text(element) === "交易管理")));
    case "filter": {
      const begin = unique(find('input[placeholder="起始时间"]'));
      const end = unique(find('input[placeholder="结束时间"]'));
      const orderType = unique(find("#trade-or-order-filter"));
      const payTime = unique(find("select").filter((select) => [...select.options].some((option) => text(option) === "付款时间")));
      if (!begin || !end || !orderType || !payTime) return false;
      for (const [select, label] of [[orderType, "主订单"], [payTime, "付款时间"]]) {
        const option = unique([...select.options].filter((item) => text(item) === label));
        if (!option || option.disabled) return false;
        if (select.value !== option.value) {
          select.value = option.value;
          select.dispatchEvent(new Event("change", { bubbles: true }));
        }
      }
      return fill(begin, value.start) && fill(end, value.end) && click(button("筛选"));
    }
    case "open-export": return click(unique(find("#mono-background-download-btn")));
    case "dialog": return Boolean(modal);
    case "files": return modal ? find("a[href]", modal).map((link) => ({ name: text(link), url: link.href })) : [];
    case "export-options": {
      if (!modal) return false;
      for (const label of ["合并至主订单", "不导出退款"]) {
        const choice = unique(find("label", modal).filter((item) => text(item) === label));
        if (!choice?.control || !click(choice.control) || !choice.control.checked) return false;
      }
      return Boolean(button("开始导出", modal));
    }
    case "start-export": return Boolean(modal && click(button("开始导出", modal)));
    case "password": return Boolean(passwordDialog());
    case "confirm-password": {
      const dialog = passwordDialog();
      return Boolean(dialog && fill(dialog.field, value) && click(button("确定", dialog.panel)));
    }
    default: return null;
  }
}

function key(value) {
  return value.normalize("NFKC").replace(/\s+/g, "").toLowerCase();
}

async function exportQuickAccountant(request, session, progress, tools) {
  const { openWindow, restrictNavigation, beginDownload, waitFor, fail } = tools;
  if (!request.identity || !request.shopName || !request.reportCheckpoint || !path.isAbsolute(request.reportCheckpoint)) {
    fail("缺少快计师任务的店铺身份或导出记录路径");
  }

  const { window, contents, preferences } = openWindow(session, false, "StaffDeck · 快计师订单报表");
  let selectedUrl;
  const downloads = beginDownload(session, contents, request, [], (item) =>
    /\.xlsx$/i.test(item.getFilename()) && item.getURLChain().includes(selectedUrl));
  restrictNavigation(contents, preferences, downloads, false, allowUrl);
  const show = (title) => {
    window.setTitle(`StaffDeck · ${title}`);
    window.show();
    window.focus();
  };
  const dom = async (operation, input) => {
    if (contents.isDestroyed()) fail("快计师窗口已关闭，请补跑");
    if (!contents.getURL().startsWith(`${origin}/`)) return null;
    const before = contents.getURL();
    try {
      const args = JSON.stringify([operation, input, modalSelector]);
      return await contents.executeJavaScriptInIsolatedWorld(1001, [{ code: `(${controls})(...${args})` }], true);
    } catch (error) {
      if (!contents.isDestroyed() && (contents.isLoadingMainFrame() || contents.getURL() !== before)) return null;
      throw error;
    }
  };
  const expectedShop = key(request.shopName);
  const sameShop = async () => {
    const name = await dom("shop");
    if (!name) return false;
    if (key(name) !== expectedShop) fail("快计师当前店铺与已绑定店铺不一致，请切换店铺后补跑");
    return true;
  };
  const required = async (operation, error, timeout = 10000, input) => {
    if (!await waitFor(() => dom(operation, input), timeout)) fail(error);
  };

  try {
    try {
      await contents.loadURL(`${origin}/`);
    } catch (error) {
      if (error.code !== "ERR_ABORTED" || !allowUrl(contents.getURL())) fail("无法打开快计师官网，请检查网络后补跑");
    }
    if (!await waitFor(sameShop, 4500)) {
      show("请登录对应店铺的快计师");
      // The vendor's normal Taobao sign-in can reuse this shop's Chromium session.
      await waitFor(() => dom("login"), 4000);
      if (!await waitFor(sameShop, 95000)) fail("快计师尚未登录或当前子账号未授权，请在窗口确认后补跑");
    }
    await required("trades", "找不到快计师交易管理入口");
    const dates = { start: `${request.startDate} 00:00:00`, end: `${request.endDate} 23:59:59` };
    await required("filter", "无法设置主订单的付款日期范围", 11000, dates);
    const paymentRange = `/tpay_time/${dates.start}/${dates.end}/TRADE`;
    const hasExpectedDates = () => {
      const hash = decodeURIComponent(new URL(contents.getURL()).hash);
      const offset = hash.indexOf(paymentRange);
      return hash.startsWith("#trades?") && offset >= 0 && ["", "/", "&"].includes(hash.charAt(offset + paymentRange.length));
    };
    if (!await waitFor(hasExpectedDates, 14000) || !await sameShop()) fail("快计师未确认所选付款日期和店铺，未提交导出");
    await required("open-export", "找不到快计师订单导出按钮");
    await required("dialog", "快计师未打开订单导出窗口");
    const prefix = key(`主订单_付款${request.startDate}至${request.endDate}_${request.shopName}_`);
    const matchingFiles = async () => (await dom("files") || []).filter(({ name, url }) => {
      const href = new URL(url);
      return key(name).startsWith(prefix) && /\.xlsx$/i.test(name)
        && href.origin === origin && /^\/user_downloads\/\d+$/.test(href.pathname);
    });
    let before;
    let awaitingPassword = false;
    try {
      const saved = JSON.parse(readFileSync(request.reportCheckpoint, "utf8"));
      if (saved.prefix !== prefix || !Array.isArray(saved.before) || saved.before.some((name) => typeof name !== "string")) {
        fail("无法核对原快计师导出记录");
      }
      before = saved.before;
      awaitingPassword = saved.awaitingPassword === true;
    } catch (error) {
      if (error.code !== "ENOENT") fail("无法核对原快计师导出记录");
    }
    function saveCheckpoint() {
      const temporary = `${request.reportCheckpoint}.tmp`;
      writeFileSync(temporary, JSON.stringify({ prefix, before, awaitingPassword }), { mode: 0o600 });
      renameSync(temporary, request.reportCheckpoint);
    }
    const newFile = async () => {
      const files = (await matchingFiles()).filter(({ name }) => !before.includes(name));
      if (files.length > 1) fail("同一付款区间存在多份新报表，无法确认本次导出的文件");
      return files[0];
    };
    const available = before && await newFile();
    if (!before || (awaitingPassword && !available)) {
      await required("export-options", "未找到合并主订单和不导出退款的选项");
      before = (await matchingFiles()).map(({ name }) => name);
      awaitingPassword = false;
      saveCheckpoint();
      if (!await dom("start-export")) {
        rmSync(request.reportCheckpoint, { force: true });
        fail("快计师未接受导出，请重试");
      }
    }
    const started = available || await waitFor(async () => await newFile() || (await dom("password") && "password"), 80000);
    if (!started) fail("快计师报表尚未生成，请补跑原任务");
    let file = started;
    if (started === "password") {
      if (!await sameShop()) fail("验证前无法确认快计师店铺");
      awaitingPassword = true;
      saveCheckpoint();
      if (request.exportPassword) {
        await required("confirm-password", "无法填写快计师导出密码", 5000, request.exportPassword);
        if (!await waitFor(async () => !await dom("password"), 8000)) fail("快计师导出密码验证未通过，请核对设置后补跑");
      } else {
        show("请填写快计师导出密码");
        await progress("waiting_export_password");
        if (!await waitFor(async () => !await dom("password"), 100000)) fail("快计师导出验证超时，请补跑");
        await progress("running");
      }
      awaitingPassword = false;
      saveCheckpoint();
      file = await waitFor(newFile, 80000);
    }
    if (!file || !await sameShop() || !hasExpectedDates()) fail("快计师未返回可核对的订单报表，请补跑原任务");
    selectedUrl = file.url;
    downloads.expect();
    contents.downloadURL(selectedUrl);
    const filename = await downloads.get(async () => {
      if (contents.isDestroyed()) fail("快计师窗口已关闭，请补跑");
    });
    await session.cookies.flushStore();
    return { status: "ok", identity: request.identity, filename };
  } finally {
    downloads.close();
    if (!window.isDestroyed()) window.close();
  }
}

module.exports = { exportQuickAccountant };
