const { createAccountLogin } = require('./account-login.cjs');
const { app, BaseWindow, WebContentsView, session } = require("electron");
const { createReadStream, readFileSync, renameSync, rmSync, writeFileSync } = require("node:fs");
const { createInterface } = require("node:readline");
const path = require("node:path");
const { setTimeout: pause } = require("node:timers/promises");
const { runDouyin } = require("./douyin.cjs");
const { runJD } = require("./jd.cjs");
const { runPinduoduo } = require("./pinduoduo.cjs");
let verificationPage;
let collectorHidden = false;
const marketingOrigin = "https://one.alimama.com";
const marketingLoginOrigin = "https://pass.alimama.com";
const marketingDownloadCenter = `${marketingOrigin}/index.html#!/report/download-list`;
const marketingAttachmentHost = "ad-report-async-download-files.oss-accelerate.aliyuncs.com";
const externalReports = {
  product_ranking: { url: "https://sycm.taobao.com/cc/item_rank", title: "生意参谋商品排行" },
  marketing_content: { url: `${marketingOrigin}/index.html#!/report/other_promotion?rptType=other_promotion`, title: "万相台内容报表" },
  marketing_sitewide_cost_ratio: { url: `${marketingOrigin}/index.html#!/report/site-cost-ratio?rptType=site_cost_ratio&bizCode=onebpSite`, title: "万相台全站费比模式" },
};

function readConfig() {
  const source = process.env.STAFFDECK_SHOP_CONFIG || process.argv[2];
  if (!source || !path.isAbsolute(source)) throw new Error("Invalid collector configuration path");
  return JSON.parse(readFileSync(source, "utf8").replace(/^\uFEFF/, ""));
}

function send(value) {
  return new Promise((resolve) => process.stdout.write("@staffdeck:" + JSON.stringify(value) + "\n", resolve));
}

function start() {
  const profile = process.env.STAFFDECK_SHOP_PROFILE;
  if (!profile || !path.isAbsolute(profile)) {
    app.exit(1);
    return;
  }
  app.setPath("userData", profile);
  app.on("window-all-closed", () => {});
  app.whenReady().then(main).then(() => app.exit(0), async () => {
    await send({ status: "error", message: "内嵌浏览器初始化失败，请重启 ZHERON 后重试" });
    app.exit(1);
  });
}

async function respond(line, profileSession, verificationFile) {
  let result;
  let request;
  const delivered = new Set();
  const progress = async (stage) => {
    if (delivered.has(stage)) return;
    delivered.add(stage);
    await send({ status: "progress", stage });
  };
  try {
    if (collectorHidden) {
      collectorHidden = false;
      await app.dock.show();
    }
    const config = readConfig();
    request = JSON.parse(line);
    // A manually opened workbench can share the collector's profile.
    const existingWindows = request.operation === "export" ? BaseWindow.getAllWindows() : [];
    if (request.operation === "login" && request.resetSession) {
      await profileSession.clearStorageData();
      await profileSession.clearCache();
    }
    if (request.operation === "unbind") {
      for (const window of BaseWindow.getAllWindows()) window.destroy();
      await profileSession.clearStorageData();
      await profileSession.clearCache();
      result = { status: "ok" };
    } else if (request.operation === "probe") {
      const { window, contents } = openWindow(profileSession, false);
      try {
        await contents.loadURL("about:blank");
        const loaded = await contents.executeJavaScriptInIsolatedWorld(1001, [{ code: "document.readyState === 'complete'" }]);
        if (!loaded) fail("内嵌浏览器页面初始化失败");
        result = { status: "ok", platform: config.platform || "tmall" };
      } finally {
        window.destroy();
      }
    } else if (config.platform === "douyin") {
      result = await runDouyin(request, config, profileSession, progress, { openWindow, beginDownload, waitFor, fail });
    } else if (config.platform === "jd") {
      result = await runJD(request, config, profileSession, progress, { openWindow, beginDownload, waitFor, fail });
    } else if (config.platform === "pinduoduo") {
      result = await runPinduoduo(request, config, profileSession, progress, { openWindow, beginDownload, waitFor, fail });
    } else {
      result = await runCommand(request, config, profileSession, verificationFile, progress);
    }
    if (existingWindows.some(window => !window.isDestroyed())) {
      result.workbenchOpen = true;
    } else if (request.operation === "export" && result.status === "ok" && config.homeUrl) {
      // Never persist temporary login cookies just to bridge consecutive exports.
      const cookies = await profileSession.cookies.get({ url: config.homeUrl }).catch(() => []);
      if (cookies.length && cookies.every(cookie => cookie.session)) {
        result.sessionOnly = true;
        if (app.dock) {
          app.dock.hide();
          collectorHidden = true;
        }
      }
    }
  } catch (error) {
    try {
      const frames = String(error.stack || "").split("\n").filter(line => /^\s+at /.test(line))
        .map(line => line.replace(/https?:\/\/[^\s)]+/g, "[page]")).slice(0, 8);
      writeFileSync(path.join(app.getPath("userData"), "collector-error.json"),
        JSON.stringify({ operation: request?.operation, name: error.name, code: error.code, frames }), { mode: 0o600 });
    } catch {}
    result = { status: error.status || "error", message: error.userMessage || "页面操作失败，请核对采集机的页面配置" };
    if (error.status === "verification_required" && request?.operation === "export"
      && ["orders", "refunds"].includes(request.kind)) {
      try {
        writeFileSync(verificationFile, request.kind);
      } catch {
        // The current process can still reopen the page if the profile cannot be written.
      }
    }
  }
  await send(result);
}

function fail(message, status = "error") {
  const error = new Error(message);
  error.status = status;
  error.userMessage = message;
  throw error;
}

function managedUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && (!url.port || url.port === "443") && !url.username && !url.password
      && (/(^|\.)(taobao\.com|tmall\.com)$/.test(url.hostname)
        || [marketingOrigin, marketingLoginOrigin].includes(url.origin));
  } catch {
    return false;
  }
}

const remotePreferences = {
  nodeIntegration: false,
  sandbox: true,
  contextIsolation: true,
  webSecurity: true,
  backgroundThrottling: false,
};

function restrictNavigation(contents, preferences, download, isDownloadPopup = false, allowUrl = managedUrl) {
  function restrict(event, target) {
    const url = typeof target === "string" ? target : event.url;
    if (allowUrl(url) || download?.allowsAttachmentHost(url)) return;
    event.preventDefault();
    download?.noteBlockedNavigation(url);
  }
  contents.on("will-navigate", restrict);
  contents.on("will-redirect", (event, target, _inPlace, isMainFrame) => {
    if ((event.isMainFrame ?? isMainFrame) !== false) restrict(event, target);
  });
  contents.setWindowOpenHandler(({ url }) => {
    if (isDownloadPopup) return { action: "deny" };
    const downloading = download?.isExpected();
    if ((!downloading && allowUrl(url))
      || (downloading && download.canOpenPopup()
        && (url === "about:blank" || allowUrl(url) || download.allowsAttachmentHost(url)))) {
      return {
        action: "allow",
        overrideBrowserWindowOptions: { webPreferences: preferences, ...(downloading && { show: false }) },
      };
    }
    download?.noteBlockedNavigation(url);
    return { action: "deny" };
  });
  contents.on("did-create-window", (window) => {
    const downloadPopup = download?.trackPopup(window);
    restrictNavigation(window.webContents, preferences, downloadPopup ? download : undefined, downloadPopup, allowUrl);
  });
}

function openWindow(profileSession, visible, title = "ZHERON · 天猫店铺采集") {
  const window = new BaseWindow({ title, width: 1120, height: 820, show: visible });
  const preferences = { ...remotePreferences, session: profileSession };
  const view = new WebContentsView({ webPreferences: preferences });
  window.contentView.addChildView(view);
  const resize = () => {
    const { width, height } = window.getContentBounds();
    view.setBounds({ x: 0, y: 0, width, height });
  };
  window.on("resize", resize);
  window.on("closed", () => view.webContents.close());
  resize();
  if (visible && process.platform === "darwin") {
    app.focus({ steal: true });
    window.focus();
  }
  return { window, contents: view.webContents, preferences };
}

async function openPage(contents, url) {
  if (!managedUrl(url)) fail("采集地址必须是已配置的 HTTPS 商家页面");
  try {
    await contents.loadURL(url);
  } catch (error) {
    if (contents.isDestroyed()) fail("采集窗口已关闭，请重新打开", "login_required");
    if (error.code === "ERR_ABORTED" && new URL(url).origin === marketingOrigin
      && await waitFor(() => loginUrl(contents) || contents.getURL().startsWith(`${marketingOrigin}/`), 3500)) return;
    if (!loginUrl(contents)) fail("未能打开商家报表页面，请检查网络或登录状态");
  }
}

async function dom(contents, operation, ...args) {
  if (contents.isDestroyed()) fail("采集窗口已关闭", "login_required");
  if (!managedUrl(contents.getURL())) fail("商家页面跳转到未配置的站点");
  const code = `(${pageOperation.toString()})(...${JSON.stringify([operation, ...args])})`;
  const pageUrl = contents.getURL();
  try {
    return await contents.executeJavaScriptInIsolatedWorld(1001, [{ code }], true);
  } catch (error) {
    if (contents.isDestroyed()) fail("采集窗口已关闭", "login_required");
    if (contents.isLoadingMainFrame() || contents.getURL() !== pageUrl) return null;
    throw error;
  }
}

function pageOperation(operation, selector, value, extra) {
  const visible = (element) => Boolean(element && element.getClientRects().length);
  const find = (root, query) => Array.from(root.querySelectorAll(query)).filter(visible);
  const clean = (text) => (text || "").replace(/\s+/g, " ").trim();
  const unique = (items) => items.length === 1 ? items[0] : null;
  const enabled = (item) => item && !item.matches(":disabled,[aria-disabled=true],.next-disabled");
  const pointFor = (element) => {
    if (!enabled(element)) return null;
    element.scrollIntoView({ block: "center", inline: "nearest" });
    const bounds = element.getBoundingClientRect();
    const x = Math.round(bounds.left + bounds.width / 2);
    const y = Math.round(bounds.top + bounds.height / 2);
    return element.contains(document.elementFromPoint(x, y)) ? { x, y } : null;
  };
  if (operation === "portalAccount") {
    const normalize = (name) => clean(name).normalize("NFKC").toLowerCase();
    const expected = normalize(value);
    return Array.from(document.querySelectorAll(selector)).some((element) => {
      const labels = [element.title, element.textContent?.trim()];
      return labels.some((label) => {
        if (!label || label.length > 120) return false;
        const name = normalize(label).replace(/\s+主店$/, "");
        const prefix = name.replace(/(?:\.{3}|…+)$/, "");
        return (name === expected || name.startsWith(`${expected}:`)
          || (prefix !== name && prefix.length >= 10 && expected.startsWith(prefix)))
          && visible(element) && element.checkVisibility({ opacityProperty: true, visibilityProperty: true });
      });
    });
  }
  if (operation === "alimamaExport") {
    const open = (element) => visible(element) && element.checkVisibility({ opacityProperty: true, visibilityProperty: true });
    const containers = (query) => Array.from(document.querySelectorAll(query)).filter(open);
    const dialog = unique(containers('[id^="dlg_"]').filter((el) => el.innerText.includes("文件名称")));
    const panel = unique(containers('.mx-output-open').filter((el) => el.innerText.includes("快捷日期")));
    if (selector === "submitted") return !dialog;
    if (selector === "has-dialog") return Boolean(dialog);
    if (selector === "status" || selector === "download") {
      const row = unique(containers(".mxgc-grid tr").filter((el) => Array.from(el.cells).some((td) => clean(td.innerText) === value.name)));
      if (!row) return false;
      const text = clean(row.innerText).replace(/\s/g, "");
      if (!text.includes(`${value.start}至${value.end}`)) return "wrong-range";
      if (text.includes("生成失败")) return "failed";
      if (selector === "status") return "submitted";
      const operations = row.nextElementSibling;
      if (operations?.cells?.length !== 1) return false;
      const downloadButton = unique(find(operations, "button").filter((el) => clean(el.innerText) === "下载"));
      if (!text.includes("生成成功")) return false;
      if (!enabled(downloadButton) || !open(downloadButton)) {
        row.dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));
        return false;
      }
      downloadButton.click();
      return "downloaded";
    }
    if (selector === "date") {
      const picker = unique(containers('.mx-output-open').filter((el) => el.querySelector('span[title]') && !el.innerText.includes("快捷日期")));
      if (!picker) return false;
      const header = unique(find(picker, "span").filter((el) => /^\d{4}年\d{1,2}月$/.test(clean(el.innerText))));
      const month = clean(header?.innerText).match(/^(\d{4})年(\d{1,2})月$/);
      if (!month) return false;
      const current = Number(month[1]) * 12 + Number(month[2]);
      const target = Number(value.slice(0, 4)) * 12 + Number(value.slice(5, 7));
      if (current !== target) {
        const arrow = target < current ? header.previousElementSibling : header.nextElementSibling;
        if (!enabled(arrow)) return false;
        arrow.click();
        return false;
      }
      const day = unique(find(picker, `span[title="${value}"]`));
      if (!enabled(day)) return false;
      day.click();
      return true;
    }
    if (selector === "dates" || selector === "date-trigger-point") {
      const trigger = dialog && find(dialog, ".mx-trigger")[0];
      if (!trigger) return false;
      if (selector === "date-trigger-point") return pointFor(trigger);
      trigger.click();
      return true;
    }
    if (selector === "start" || selector === "end") {
      const fields = panel && find(panel, ".mx-trigger");
      if (fields?.length !== 2) return false;
      fields[selector === "start" ? 0 : 1].click();
      return true;
    }
    if (selector === "selected-dates") {
      const fields = panel && find(panel, ".mx-trigger");
      if (fields?.length !== 2) return null;
      const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
      const yesterday = new Date(Date.parse(today) - 86400000).toISOString().slice(0, 10);
      return fields.map((field) => clean(field.innerText).match(/\d{4}-\d{2}-\d{2}/)?.[0]
        ?? (field.innerText.includes("昨日") ? yesterday : null));
    }
    const root = selector === "confirm-dates" ? panel : dialog;
    if (!root) return false;
    if (selector === "filename") return fill(unique(find(root, 'input[type="text"]')), value);
    const button = unique(find(root, "button").filter((el) => clean(el.innerText) === "确定"));
    if (!enabled(button)) return false;
    button.click();
    return true;
  }
  const dateFields = (field) => find(document, field.startInput).flatMap((start) => {
    for (let group = start.parentElement; group; group = group.parentElement) {
      const ends = find(group, field.endInput);
      if (!ends.length) continue;
      if (ends.length !== 1 || find(group, field.startInput).length !== 1) break;
      if (find(group, "label,span,div").some((label) => clean(label.innerText) === field.label)) {
        return [field.side === "start" ? start : ends[0]];
      }
    }
    return [];
  });
  const matches = typeof selector === "string" ? find(document, selector) : selector ? dateFields(selector) : [];
  function fill(input, value) {
    if (!(input instanceof HTMLInputElement) || input.readOnly || input.disabled) return false;
    const expected = input.type === "datetime-local" ? value.replace(" ", "T") : value;
    input.focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, expected);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    input.blur();
    return input.value === expected || (input.type === "datetime-local" && input.value === expected.replace(/:00$/, ""));
  }
  const monthIndex = (text) => {
    const year = text.match(/[0-9]{4}/)?.[0];
    const month = text.match(/(十二|十一|十|九|八|七|六|五|四|三|二|一)月/)?.[1];
    const names = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二"];
    return year && month ? Number(year) * 12 + names.indexOf(month) : null;
  };
  if (operation === "clickText" || operation === "buttonPoint") {
    const buttons = matches.filter((el) => clean(el.innerText) === value);
    if (buttons.length !== 1 || buttons[0].matches(":disabled,[aria-disabled=true]")) return false;
    if (operation === "buttonPoint") return pointFor(buttons[0]);
    buttons[0].click();
    return true;
  }
  const element = matches.length === 1 ? matches[0] : undefined;
  if (operation === "count") return matches.length;
  if (operation === "hasText") return matches.some((element) => clean(element.innerText) === value);
  if (operation === "displayedDates") return clean(element?.innerText).match(/\d{4}-\d{2}-\d{2}/g) || [];
  if (operation === "rangeTimeOption") {
    const options = matches.filter((option) => clean(option.innerText) === value);
    if (options.length !== 1 || options[0].matches(":disabled,[aria-disabled=true],.next-disabled")) return false;
    options[0].click();
    return true;
  }
  if (operation === "visibleVerification") {
    return matches.some((frame) => {
      if (!frame.checkVisibility({ opacityProperty: true, visibilityProperty: true })) return false;
      const bounds = frame.getBoundingClientRect();
      return bounds.width > 0 && bounds.height > 0
        && bounds.right > 0 && bounds.bottom > 0 && bounds.left < innerWidth && bounds.top < innerHeight;
    });
  }
  if (operation === "focusRangeEndTime" || operation === "commitRangeEndTime") {
    const inputs = matches.length === 2 ? matches : find(document, "input")
      .filter((input) => /^\d{2}:\d{2}:\d{2}$/.test(input.value));
    if (inputs.length !== 2) return false;
    const endTime = inputs[1];
    if (!(endTime instanceof HTMLInputElement) || endTime.readOnly || endTime.disabled) return false;
    if (operation === "commitRangeEndTime") {
      if (endTime.value !== value) return false;
      let blurred = false;
      const observeBlur = () => { blurred = true; };
      endTime.addEventListener("blur", observeBlur, { once: true });
      endTime.blur();
      endTime.removeEventListener("blur", observeBlur);
      if (!blurred) {
        endTime.dispatchEvent(new FocusEvent("blur"));
        endTime.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
      }
      return true;
    }
    endTime.focus();
    if (document.activeElement !== endTime) return false;
    endTime.select();
    return true;
  }
  if (operation === "read" || operation === "shopSession") {
    if (!element) return null;
    const name = clean(element.innerText ?? element.textContent);
    const identityAttribute = operation === "read" ? value : value.identityAttribute;
    const result = { name, identity: identityAttribute ? element.getAttribute(identityAttribute) : name };
    if (operation === "shopSession" && value.accountMarker) {
      const account = find(document, value.accountMarker)[0];
      const label = value.accountAttribute ? account?.getAttribute(value.accountAttribute) : account?.innerText;
      result.accountName = clean(label) || null;
    }
    return result;
  }
  if (operation === "rows" || operation === "reportClick") {
    const rows = matches.map((row) => ({
      row,
      id: value.attribute ? row.getAttribute(value.attribute)
        : clean(row.querySelector(value.timestamp)?.innerText).match(/[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}/)?.[0],
    }));
    if (rows.some(({ id }) => !id) || new Set(rows.map(({ id }) => id)).size !== rows.length) return null;
    const matching = value.range ? rows.filter(({ row }) => {
      const cell = row.querySelector(value.range.selector);
      if (!cell) return false;
      const text = clean(cell.innerText).replaceAll("T", " ");
      const times = text.match(/[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}/g);
      return times?.length === 2 && times[0] === value.range.start && times[1] === value.range.end;
    }) : rows;
    if (operation === "rows") return matching.map(({ id }) => id);
    const row = matching.find(({ id }) => id === extra.id)?.row;
    const buttons = row ? find(row, extra.button) : [];
    if (buttons.length !== 1 || buttons[0].matches(":disabled,[aria-disabled=true]")) return false;
    buttons[0].click();
    return true;
  }
  if (!element || element.matches(":disabled,[aria-disabled=true]")) return false;
  if (operation === "exportType") {
    const types = find(element, "label")
      .filter((label) => clean(label.innerText) === value)
      .map((label) => label.querySelector('input[type="radio"]'))
      .filter(Boolean);
    if (types.length !== 1 || types[0].disabled) return false;
    if (!types[0].checked) types[0].click();
    return types[0].checked;
  }
  if (operation === "exportFields") {
    const options = find(element, "label").flatMap((label) => {
      const input = label.querySelector('input[type="checkbox"]');
      const name = clean(label.innerText);
      return input && name && name !== "全选" ? [{ name, input }] : [];
    });
    if (!value.every((name) => options.some((field) => field.name === name))) return false;
    for (const { name, input } of options) {
      if (input.checked !== value.includes(name) && input.disabled) return false;
      if (input.checked !== value.includes(name)) input.click();
    }
    return options.every(({ name, input }) => input.checked === value.includes(name));
  }
  if (operation === "rangeDate") {
    const [year, month, day] = value.split("-").map(Number);
    const target = year * 12 + month - 1;
    const headers = Array.from(element.querySelectorAll(
      ".next-calendar-panel-header-left, .next-calendar-panel-header-right",
    )).map((header) => monthIndex(header.innerText));
    const tables = Array.from(element.querySelectorAll(".next-calendar-table"));
    if (!headers.length || headers.some((header) => header === null) || tables.length !== headers.length) return false;
    const index = headers.indexOf(target);
    if (index < 0) {
      const previous = target < headers[0];
      const button = element.querySelector(previous ? ".next-calendar-btn-prev-month" : ".next-calendar-btn-next-month");
      if (!button || button.disabled) return null;
      button.click();
      return false;
    }
    const cells = find(tables[index], ".next-calendar-cell:not(.next-calendar-cell-prev-month):not(.next-calendar-cell-next-month)")
      .filter((cell) => clean(cell.innerText) === String(day));
    if (cells.length !== 1 || cells[0].matches(".next-disabled,[aria-disabled=true]")) return null;
    (cells[0].querySelector(".next-calendar-date") || cells[0]).click();
    return true;
  }
  if (operation === "dateValue" && element instanceof HTMLInputElement) return element.value;
  if (operation === "click") {
    element.click();
    return true;
  }
  if (operation === "fill") return fill(element, value);
  return false;
}

async function waitFor(action, limit) {
  const until = Date.now() + limit;
  do {
    const result = await action();
    if (result) return result;
    await pause(350);
  } while (Date.now() < until);
  return null;
}

async function shopIdentity(contents, config, request, onMismatch) {
  const marker = await dom(contents, "read", config.shopMarker, config.identityAttribute);
  return matchedShopIdentity(marker, request, onMismatch);
}

async function workbenchSession(contents, config, marker) {
  if (!config.workbenchSession || new URL(contents.getURL()).origin !== new URL(config.homeUrl).origin) {
    return {};
  }
  // The workbench populates these fields for its signed-in account menu.
  const code = `(() => {
    const shop = window.QN_WORKBENCH_CFG?.shopInfo;
    const key = (value) => typeof value === 'string'
      ? value.normalize('NFKC').trim().replace(/\\s+/g, ' ').toLowerCase() : '';
    if (!shop || key(shop.shopName) !== key(${JSON.stringify(marker.name)})) return {};
    return {
      accountName: typeof shop.displayNick === 'string' ? shop.displayNick.trim() : undefined,
      platformShopId: /^(?:[1-9][0-9]{0,24})$/.test(String(shop.shopId)) ? String(shop.shopId) : undefined,
    };
  })()`;
  const pageUrl = contents.getURL();
  try {
    return await contents.mainFrame.executeJavaScript(code);
  } catch (error) {
    if (contents.isDestroyed() || contents.isLoadingMainFrame() || contents.getURL() !== pageUrl) return {};
    throw error;
  }
}

function matchedShopIdentity(marker, request, onMismatch) {
  if (!marker) return null;
  const key = (value) => value.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
  if ((request.platformShopId && marker.platformShopId && marker.platformShopId !== request.platformShopId)
      || key(marker.name) !== key(request.shopName) || !marker.identity
      || (request.identity && marker.identity !== request.identity)) {
    if (onMismatch) {
      onMismatch();
      return null;
    }
    fail("店铺名称或身份与绑定信息不一致，请核对扫码账号", "login_required");
  }
  return marker.identity;
}

function loginUrl(contents) {
  try {
    const url = new URL(contents.getURL());
    return url.origin === marketingLoginOrigin
      || (url.origin === marketingOrigin && url.hash.startsWith("#!/login"))
      || /^(?:login|loginmyseller|passport)\./.test(url.hostname)
      || /(?:^|\/)login(?:[./]|$)/.test(url.pathname);
  } catch {
    return false;
  }
}

async function onLoginPage(contents, config) {
  if (contents.isDestroyed()) fail("采集窗口已关闭，请重新打开", "login_required");
  return loginUrl(contents) || Boolean(config.loginMarker && await dom(contents, "count", config.loginMarker));
}

async function openMerchantQrTab(contents) {
  const page = new URL(contents.getURL());
  if (page.origin !== "https://loginmyseller.taobao.com") return false;
  const frame = contents.mainFrame.frames.find((child) => {
    try {
      const url = new URL(child.url);
      return url.origin === "https://havanalogin.taobao.com" && url.pathname === "/mini_login.htm";
    } catch {
      return false;
    }
  });
  if (!frame) return false;
  try {
    const point = await frame.executeJavaScript(`(() => {
      const icon = document.querySelector(".corner-icon-view.view-type-qrcode .icon-qrcode");
      const box = icon?.getBoundingClientRect();
      if (!box?.width || !box.height) return null;
      return { x: box.left + box.width / 2, y: box.top + box.height / 2 };
    })()`);
    if (!point || new URL(contents.getURL()).origin !== page.origin) return false;
    const position = await contents.executeJavaScriptInIsolatedWorld(1001, [{
      code: `(() => {
        const frames = [...document.querySelectorAll("iframe[src]")].filter(element => {
          const url = new URL(element.src);
          return url.origin === "https://havanalogin.taobao.com" && url.pathname === "/mini_login.htm"
            && element.getClientRects().length;
        });
        if (frames.length !== 1) return null;
        const element = frames[0];
        const box = element.getBoundingClientRect();
        const x = Math.round(box.left + element.clientLeft + ${point.x});
        const y = Math.round(box.top + element.clientTop + ${point.y});
        return document.elementFromPoint(x, y) === element ? { x, y } : null;
      })()`,
    }]);
    if (!position || new URL(contents.getURL()).origin !== page.origin) return false;
    contents.focus();
    contents.sendInputEvent({ type: "mouseMove", ...position });
    contents.sendInputEvent({ type: "mouseDown", button: "left", clickCount: 1, ...position });
    contents.sendInputEvent({ type: "mouseUp", button: "left", clickCount: 1, ...position });
    return true;
  } catch {
    // The public login iframe may be replaced as the page finishes loading.
    return false;
  }
}

async function ensureAuthenticated(contents, config) {
  if (await onLoginPage(contents, config)) {
    fail("店铺登录已失效，请重新打开登录窗口", "login_required");
  }
  if (await verificationRequired(contents)) {
    verificationPage = contents.getURL();
    fail("千牛要求安全验证，请重新打开登录窗口完成验证", "verification_required");
  }
}

async function verificationRequired(contents) {
  const current = new URL(contents.getURL());
  return (current.origin === "https://aq.taobao.com" && current.pathname.startsWith("/durex/validate"))
    || Boolean(await dom(contents, "visibleVerification", 'iframe[src^="https://aq.taobao.com/durex/validate"]'));
}

async function click(contents, config, selector, label) {
  if (!await waitFor(async () => {
    await ensureAuthenticated(contents, config);
    return label ? dom(contents, "clickText", selector, label) : dom(contents, "click", selector);
  }, 8000)) fail("找不到唯一可点击的报表控件");
}

function beginDownload(profileSession, contents, request, attachmentHosts = [], accept = () => true) {
  let expected = false;
  let popup;
  let popupContents;
  let blockedNavigation;
  let item;
  let resolveDownload;
  let rejectDownload;
  const result = new Promise((resolve, reject) => { resolveDownload = resolve; rejectDownload = reject; });
  // A fast download can fail while the click is still in flight.
  void result.catch(() => {});
  const listener = (event, candidate, source) => {
    if (!source || (source !== contents && source !== popupContents)) return;
    if (!expected || item || !accept(candidate, source)) {
      event.preventDefault();
      return;
    }
    item = candidate;
    const types = {
      "text/csv": ".csv",
      "application/zip": ".zip",
      "application/vnd.ms-excel": ".xls",
      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    };
    const extension = path.extname(item.getFilename()).toLowerCase()
      || types[item.getMimeType().split(";")[0]];
    if (![".csv", ".xlsx", ".xls", ".zip"].includes(extension) || item.getTotalBytes() > 25 * 1024 * 1024) {
      event.preventDefault();
      rejectDownload(new Error("unsupported-download"));
      return;
    }
    const filename = "report" + extension;
    item.setSavePath(path.join(request.destination, filename));
    item.on("updated", () => {
      if (item.getReceivedBytes() > 25 * 1024 * 1024) item.cancel();
    });
    item.once("done", (_event, state) => {
      if (state === "completed") resolveDownload(filename);
      else rejectDownload(new Error("download-failed"));
    });
  };
  profileSession.on("will-download", listener);
  const noteBlockedNavigation = (target) => {
    if (!expected) return;
    try {
      const url = new URL(target);
      blockedNavigation = url.protocol === "https:" || url.protocol === "http:" ? url.hostname : url.protocol;
    } catch {
      blockedNavigation = "未知目标";
    }
  };
  return {
    expect(active = true) { expected = active; },
    isExpected() { return expected; },
    canOpenPopup() { return !popup; },
    allowsAttachmentHost(target) {
      if (!expected || !Array.isArray(attachmentHosts)) return false;
      try {
        const url = new URL(target);
        return url.protocol === "https:" && !url.port && !url.username && !url.password
          && attachmentHosts.includes(url.hostname);
      } catch {
        return false;
      }
    },
    noteBlockedNavigation,
    trackPopup(child) {
      if (!expected) return false;
      popup = child;
      popupContents = child.webContents;
      return true;
    },
    async get(checkLogin, timeout = 35000) {
      const timer = setTimeout(() => rejectDownload(new Error("download-timeout")), timeout);
      let checking = true;
      async function watchLogin() {
        while (checking) {
          await pause(500);
          if (!checking) return;
          await checkLogin(contents);
          if (popupContents && !popupContents.isDestroyed() && managedUrl(popupContents.getURL())) {
            await checkLogin(popupContents);
          }
        }
      }
      try {
        return await Promise.race([result, watchLogin()]);
      } catch (error) {
        if (error.status) throw error;
        if (error.message === "unsupported-download") fail("平台返回的报表格式不受支持或超过 25 MB");
        if (error.message === "download-failed") fail("报表下载中断，请补跑本次同步");
        if (blockedNavigation) fail(`报表请求打开采集范围以外的页面（${blockedNavigation}），未收到下载`);
        if (request.platform === "pinduoduo") fail("拼多多报表生成或下载超时，已保留导出任务供恢复");
        fail(timeout === 35000 ? "点击导出后，Electron 未收到平台返回的报表附件" : "未收到报表文件，请补跑后在采集窗口完成下载");
      } finally {
        checking = false;
        clearTimeout(timer);
      }
    },
    close() {
      profileSession.removeListener("will-download", listener);
      if (popup && !popup.isDestroyed()) popup.destroy();
    },
  };
}

async function exportReport(contents, config, request, downloads) {
  const flow = config.reports?.[request.kind];
  if (!flow?.url || !flow.startInput || !flow.endInput || !flow.exportButton) {
    fail("缺少对应的订单或退款页面配置");
  }
  const checkLogin = (target = contents) => ensureAuthenticated(target, config);
  const waitForPage = (operation, timeout) => waitFor(async () => {
    await checkLogin();
    return operation();
  }, timeout);
  const confirmShop = async (page) => {
    if (page.shopMarker && !await waitForPage(() => shopIdentity(contents, page, request), 10000)) {
      fail("报表页无法核验店铺，请检查该页的店铺名称定位");
    }
  };
  const report = flow.generated;
  const lookup = report && { attribute: report.idAttribute, timestamp: report.timestamp };
  const matchingLookup = report?.dateRange ? {
    ...lookup,
    range: {
      selector: report.dateRange,
      start: `${request.startDate} 00:00:00`,
      end: `${request.endDate} 23:59:59`,
    },
  } : lookup;
  const reportUrl = report?.url || flow.url;
  const checkpoint = request.reportCheckpoint;
  const clickReport = async (id) => {
    downloads.expect();
    const clicked = await dom(contents, "reportClick", report.rows, matchingLookup, { id, button: report.downloadButton });
    if (!clicked) downloads.expect(false);
    return clicked;
  };
  let previousIds;
  if (report) {
    if (!report.rows || (!report.idAttribute && !report.timestamp) || !report.downloadButton) fail("缺少下载中心报表标识配置");
    await openPage(contents, reportUrl);
    await ensureAuthenticated(contents, config);
    await confirmShop(report);
    if (report.ready && !await waitForPage(() => dom(contents, "count", report.ready), 10000)) {
      fail("下载中心未加载完成");
    }
    if (report.emptyText && !await waitForPage(async () => {
      return await dom(contents, "count", report.rows)
        || await dom(contents, "hasText", "h1,h2,h3,p,span,div", report.emptyText);
    }, 10000)) fail("下载中心未加载完成");
    previousIds = await dom(contents, "rows", report.rows, lookup);
    if (!previousIds) fail("下载中心的报表编号不唯一");
    if (checkpoint) {
      let pending;
      try {
        pending = JSON.parse(readFileSync(checkpoint, "utf8"));
      } catch (error) {
        if (error.code !== "ENOENT") fail("无法读取上次生成的报表记录");
      }
      if (pending?.url === reportUrl && previousIds.includes(pending.id) && await clickReport(pending.id)) {
        return downloads.get(checkLogin);
      }
    }
  }
  await openPage(contents, flow.url);
  await ensureAuthenticated(contents, config);
  await confirmShop(flow);
  for (const selector of flow.beforeDates || []) await click(contents, config, selector);
  const suffix = flow.timeSuffix ? [" 00:00:00", " 23:59:59"] : ["", ""];
  const dateField = (side, selector) => flow.dateLabel
    ? { label: flow.dateLabel, startInput: flow.startInput, endInput: flow.endInput, side }
    : selector;
  const startInput = dateField("start", flow.startInput);
  const endInput = dateField("end", flow.endInput);
  if (flow.datePicker) {
    await click(contents, config, flow.datePicker.trigger || startInput);
    for (const date of [request.startDate, request.endDate]) {
      const picked = await waitForPage(async () => {
        const result = await dom(contents, "rangeDate", flow.datePicker.calendar, date);
        if (result === null) fail("所选日期超出千牛允许的查询范围");
        return result;
      }, 14000);
      if (!picked) fail("无法选择报表日期");
    }
    if (flow.datePicker.timeInputs) {
      const timeMenu = flow.datePicker.endTimeMenu;
      if (timeMenu && flow.datePicker.timeToggle) {
        await dom(contents, "clickText", flow.datePicker.timeToggle, "选择时间");
      }
      if (!await waitForPage(
        () => dom(contents, "focusRangeEndTime", flow.datePicker.timeInputs), 5000,
      )) fail("无法定位报表的结束时间输入框");
      if (timeMenu) {
        for (const [unit, number] of [["hour", "23"], ["minute", "59"], ["second", "59"]]) {
          if (!await waitForPage(() => dom(contents, "rangeTimeOption",
            `${timeMenu} .next-time-picker-menu-${unit} .next-time-picker-menu-item`, number,
          ), 5000)) fail(`无法选择报表结束时间 ${number}`);
        }
      } else await contents.insertText("23:59:59");
      if (!await waitForPage(
        () => dom(contents, "commitRangeEndTime", flow.datePicker.timeInputs, "23:59:59"), 5000,
      )) fail("千牛未保留输入的报表结束时间");
    }
    if (flow.datePicker.apply && !await waitForPage(
      () => dom(contents, "clickText", flow.datePicker.apply, "确定"), 5000,
    )) fail("无法确认报表日期");
    for (const [selector, date, time, label] of [
      [startInput, request.startDate, "00:00:00", "开始时间"],
      [endInput, request.endDate, "23:59:59", "结束时间"],
    ]) {
      let displayed;
      if (!await waitForPage(async () => {
        displayed = await dom(contents, "dateValue", selector);
        return flow.timeSuffix ? displayed === `${date} ${time}` : (displayed || "").startsWith(date);
      }, 5000)) {
        const rendered = /^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$/.test(displayed || "")
          ? `，页面显示 ${displayed}` : "";
        fail(`千牛未应用选定的报表${label}${rendered}`);
      }
    }
  } else {
    for (const [selector, value] of [[startInput, request.startDate + suffix[0]], [endInput, request.endDate + suffix[1]]]) {
      if (!await waitForPage(() => dom(contents, "fill", selector, value), 8000)) fail("日期输入框不可用");
    }
  }
  if (flow.searchButton) await click(contents, config, flow.searchButton, flow.searchText);
  if (flow.ready) {
    if (!await waitForPage(() => dom(contents, "count", flow.ready), 12000)) fail("查询结果未加载完成");
  }
  await ensureAuthenticated(contents, config);
  if (!report) {
    downloads.expect();
    await click(contents, config, flow.exportButton, flow.exportText);
    return downloads.get(checkLogin);
  }
  await click(contents, config, flow.exportButton, flow.exportText);
  if (flow.exportType && !await waitForPage(
    () => dom(contents, "exportType", flow.exportType.group, flow.exportType.label), 6000,
  )) fail("无法选择订单报表类型");
  if (flow.exportFields && !await waitForPage(
    () => dom(contents, "exportFields", flow.exportFields.group, flow.exportFields.labels), 6000,
  )) fail("无法确认报表导出字段");
  if (flow.confirmExport) await click(contents, config, flow.confirmExport, flow.confirmText);
  const acknowledgment = flow.acknowledgeExport;
  if (acknowledgment?.optional) {
    await waitForPage(() => dom(contents, "clickText", acknowledgment.button, acknowledgment.text), 3000);
  } else if (acknowledgment) {
    await click(contents, config, acknowledgment.button, acknowledgment.text);
  }
  if (flow.submitted && !await waitForPage(() => dom(contents, "count", flow.submitted), 12000)) {
    fail("平台未确认接收本次导出请求");
  }
  if (report.url) {
    const expectedUrl = new URL(report.url);
    const opened = await waitForPage(() => {
      const current = new URL(contents.getURL());
      return current.origin === expectedUrl.origin && current.pathname === expectedUrl.pathname
        && !contents.isLoadingMainFrame();
    }, report.autoOpen ? 20000 : 1500);
    if (!opened) {
      if (report.autoOpen) fail("千牛未打开已生成报表页面");
      await openPage(contents, report.url);
    }
  } else if (report.openButton) await click(contents, config, report.openButton);
  await confirmShop(report);
  let lastRefresh = Date.now();
  const found = await waitFor(async () => {
    await ensureAuthenticated(contents, config);
    const ids = await dom(contents, "rows", report.rows, matchingLookup);
    if (!ids) fail("下载中心的报表编号不唯一");
    const added = ids.filter((id) => !previousIds.includes(id));
    if (added.length > 1) fail("下载中心同时出现多条新报表，无法确认本次文件");
    if (added.length && await clickReport(added[0])) {
      if (checkpoint) {
        const temporary = `${checkpoint}.tmp`;
        writeFileSync(temporary, JSON.stringify({ url: reportUrl, id: added[0] }));
        renameSync(temporary, checkpoint);
      }
      return true;
    }
    if ((report.refreshButton || report.reloadWhileWaiting) && Date.now() - lastRefresh >= 5000) {
      lastRefresh = Date.now();
      if (report.refreshButton) await dom(contents, "click", report.refreshButton);
      else {
        await openPage(contents, reportUrl);
        await confirmShop(report);
      }
    }
    return false;
  }, 75000);
  if (!found) fail("等待平台生成报表超时，可从 ZHERON 补跑");
  return downloads.get(checkLogin);
}

async function downloadExternalReport(window, contents, request, downloads, portal) {
  const context = `${portal.title} · ${request.startDate} 至 ${request.endDate}`;
  window.setTitle(`ZHERON · ${context}`);
  const reportUrl = new URL(portal.url);
  const origin = reportUrl.origin;
  const singleProductDay = request.kind === "product_ranking" && request.startDate === request.endDate;
  if (singleProductDay) {
    reportUrl.searchParams.set("dateRange", `${request.startDate}|${request.endDate}`);
    reportUrl.searchParams.set("dateType", "day");
  }
  await openPage(contents, reportUrl.href);
  const connected = async () => {
    if (contents.isDestroyed()) fail("采集窗口已关闭，请补跑任务");
    const current = contents.getURL();
    if (!current.startsWith(`${origin}/`) || new URL(current).hash.startsWith("#!/login")) return false;
    const marker = origin === marketingOrigin ? "[class*='ellipsis']" : "[class*='headerShopSelect'] span";
    return dom(contents, "portalAccount", marker, request.shopName);
  };
  const deadline = Date.now() + 190000;
  if (!await waitFor(connected, 4000)) {
    window.show();
    if (!await waitFor(connected, 95000)) fail("未核对到对应店铺，请补跑并在采集窗口登录正确的店铺");
    await openPage(contents, reportUrl.href);
  }
  const checkShop = async (target = contents) => {
    if (target === contents && !await connected()) {
      fail("报表账号或页面发生变化，请补跑后核对店铺");
    }
  };
  if (origin === marketingOrigin) return downloadAlimamaReport(window, contents, request, reportUrl.href, downloads, checkShop, deadline);
  if (!singleProductDay) window.show();
  const hasDates = async () => {
    const dates = await dom(contents, "displayedDates", ".oui-date-picker-current-date");
    return dates?.[0] === request.startDate && (dates[1] || dates[0]) === request.endDate;
  };
  const remaining = () => Math.max(1000, deadline - Date.now());
  if (!await waitFor(hasDates, singleProductDay ? 8000 : remaining())) fail("生意参谋没有显示所选日期，请核对日期范围");
  await checkShop();
  if (singleProductDay) {
    if (!await dom(contents, "clickText", "label.ant-radio-wrapper", "拆分视角")) {
      fail("生意参谋没有显示「拆分视角」");
    }
    downloads.expect();
    if (!await waitFor(() => dom(contents, "clickText", "button, a", "下载"), 8000)) {
      fail("当前生意参谋商品排行未显示「下载」，请核对该账号的报表下载权限");
    }
    return downloads.get(checkShop);
  }
  window.setTitle(`ZHERON · ${context} · 日期已核对，可点击下载`);
  downloads.expect();
  return downloads.get(async (target) => {
    await checkShop(target);
    if (target === contents && !await hasDates()) fail("生意参谋的统计日期已变更，请补跑后核对日期");
  }, remaining());
}

async function downloadAlimamaReport(window, contents, request, reportUrl, downloads, checkShop, deadline) {
  if (!/^shoprun_[\da-f]+$/.test(request.runId || "")) fail("万相台导出缺少任务编号");
  const report = { name: `ZHERON_${request.runId.slice(8)}`, start: request.startDate, end: request.endDate };
  const command = (action, value) => dom(contents, "alimamaExport", action, value);
  const nativeClick = async (locatePoint) => {
    window.show();
    contents.focus();
    const point = await waitFor(locatePoint, 5000);
    if (!point) return;
    contents.sendInputEvent({ type: "mouseMove", ...point });
    contents.sendInputEvent({ type: "mouseDown", button: "left", clickCount: 1, ...point });
    contents.sendInputEvent({ type: "mouseUp", button: "left", clickCount: 1, ...point });
  };
  const step = async (action, value, error, timeout = 7000) => {
    if (!await waitFor(() => command(action, value), timeout)) fail(error);
  };
  const locate = async (action) => {
    const state = await command(action, report);
    if (state === "wrong-range") fail("万相台生成的报表日期与所选范围不一致");
    if (state === "failed") fail("万相台报表生成失败，请在下载任务管理中查看");
    return state;
  };
  await openPage(contents, marketingDownloadCenter);
  if (!await waitFor(() => dom(contents, "count", ".mxgc-grid"), 9000)) fail("万相台下载任务管理未加载完成");
  await checkShop();
  if (await locate("status") !== "submitted") {
    await openPage(contents, reportUrl);
    await checkShop();
    if (!await waitFor(() => dom(contents, "clickText", "button", "下载报表"), 9000)) fail("当前万相台报表页没有可用的下载入口");
    if (!await waitFor(() => command("has-dialog"), 2500)) {
      await nativeClick(() => dom(contents, "buttonPoint", "button", "下载报表"));
      await step("has-dialog", null, "万相台没有打开下载报表弹窗");
    }
    await step("dates", null, "报表弹窗里找不到日期范围控件");
    if (!await waitFor(() => command("selected-dates"), 2500)) {
      await nativeClick(() => command("date-trigger-point"));
    }
    const selected = await waitFor(() => command("selected-dates"), 5000);
    const dates = [["start", report.start], ["end", report.end]];
    if (selected?.[1] && report.start > selected[1]) dates.reverse();
    for (const [side, day] of dates) {
      await step(side, null, "找不到万相台日期选择器");
      await step("date", day, "万相台日期选择器未接受所选日期", 14000);
    }
    if (!await waitFor(async () => {
      const current = await command("selected-dates");
      return current?.[0] === report.start && current?.[1] === report.end;
    }, 5000)) fail("万相台未保留所选日期，未提交下载任务");
    await step("confirm-dates", null, "万相台日期范围未确认");
    await step("filename", report.name, "无法填写万相台报表文件名");
    await step("submit", null, "万相台未确认生成报表");
    await step("submitted", null, "万相台生成报表窗口未关闭");
    await openPage(contents, marketingDownloadCenter);
  }
  await checkShop();
  downloads.expect();
  let lastRefresh = Date.now();
  const ready = await waitFor(async () => {
    if (await locate("download") === "downloaded") return true;
    if (Date.now() - lastRefresh >= 5000) {
      lastRefresh = Date.now();
      await dom(contents, "clickText", "button", "刷新表格");
    }
    return false;
  }, Math.max(1000, Math.min(85000, deadline - Date.now() - 35000)));
  if (!ready) fail("万相台报表仍在生成，可补跑继续下载同一份文件");
  return downloads.get(checkShop);
}

async function main() {
  const config = readConfig();
  const platform = ['douyin', 'jd', 'pinduoduo'].includes(config.platform) ? config.platform : 'tmall';
  const profileSession = session.fromPartition(`persist:${platform}`);
  profileSession.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  profileSession.setPermissionCheckHandler(() => false);
  const verificationFile = path.join(app.getPath("userData"), "pending-report-verification");
  const input = createReadStream(null, { fd: 0, autoClose: false });
  for await (const line of createInterface({ input, crlfDelay: Infinity, terminal: false })) {
    if (line.trim()) await respond(line, profileSession, verificationFile);
  }
}

async function runCommand(request, config, profileSession, verificationFile, progress) {
  if (!config.shopMarker) fail("请配置千牛页面的店铺名称定位");
  if (!["bind", "login", "export", "open"].includes(request.operation)) fail("未知采集操作");
  const binding = request.operation === "bind";
  const login = binding || request.operation === "login";
  const entering = request.operation === "open";
  if (entering && !request.identity) fail("请先登录已绑定店铺", "login_required");
  if (request.operation === "export" && (!path.isAbsolute(request.destination) || !/^\d{4}-\d{2}-\d{2}$/.test(request.startDate) || !/^\d{4}-\d{2}-\d{2}$/.test(request.endDate))) {
    fail("采集日期或临时目录无效");
  }
  if (request.reportCheckpoint !== undefined && !path.isAbsolute(request.reportCheckpoint)) fail("报表记录路径无效");
  if (request.operation === "export" && request.kind === "quick_accountant_orders") {
    const { exportQuickAccountant } = require("./quick-accountant.cjs");
    return exportQuickAccountant(request, profileSession, progress, {
      openWindow, restrictNavigation, beginDownload, waitFor, fail,
    });
  }
  const { window, contents, preferences } = openWindow(profileSession, login);
  const attachmentHosts = request.operation !== "export" ? undefined
    : ["marketing_content", "marketing_sitewide_cost_ratio"].includes(request.kind) ? [marketingAttachmentHost]
    : config.reports?.[request.kind]?.downloadHosts;
  const downloads = entering ? undefined : beginDownload(profileSession, contents, request, attachmentHosts);
  restrictNavigation(contents, preferences, downloads);
  let leaveOpen = false;
  try {
    const loginDeadline = Date.now() + 215000;
    await openPage(contents, config.homeUrl);
    let mismatched = false;
    let qrTabOpened = false;
    const accountLogin = createAccountLogin(request, progress);
    let accountDeadline;
    const shop = await waitFor(async () => {
      if (!login) await ensureAuthenticated(contents, config);
      else if (await onLoginPage(contents, config)) {
        await progress("waiting_scan");
        if (!await accountLogin(contents) && !qrTabOpened) qrTabOpened = await openMerchantQrTab(contents);
        return null;
      }
      if (binding && new URL(contents.getURL()).origin !== new URL(config.homeUrl).origin) return null;
      const marker = await dom(contents, "shopSession", config.shopMarker, {
        identityAttribute: config.identityAttribute,
        accountMarker: config.accountMarker,
        accountAttribute: config.accountAttribute,
      });
      if (!marker?.name || !marker.identity) return null;
      if (binding) await progress("identifying");
      const workbench = await workbenchSession(contents, config, marker);
      marker.accountName = workbench.accountName || marker.accountName;
      marker.platformShopId = workbench.platformShopId;
      if ((login || entering) && config.workbenchSession && !(marker.accountName && marker.platformShopId)) {
        accountDeadline ??= Date.now() + 4000;
        if (Date.now() < accountDeadline) return null;
      }
      if (binding) return marker;
      const identity = matchedShopIdentity(marker, request, login ? () => {
        if (!mismatched) window.setTitle("ZHERON · 当前店铺不匹配，请退出后重新扫码");
        mismatched = true;
      } : undefined);
      return identity ? marker : null;
    }, login ? 180000 : 10000);
    if (!shop) {
      if (mismatched) fail("扫码账号与绑定店铺不一致，请切换到正确账号", "login_required");
      if (login) fail("未完成扫码登录，请重新打开登录窗口", "login_required");
      fail("无法核验店铺身份，请检查登录状态和店铺名称定位");
    }
    const { identity, name: shopName, accountName, platformShopId } = shop;
    if (binding) {
      await profileSession.cookies.flushStore();
      return { status: "ok", identity, shopName, accountName, platformShopId };
    }
    if (entering) {
      await profileSession.cookies.flushStore();
      window.setTitle("ZHERON · 千牛工作台");
      window.show();
      window.focus();
      leaveOpen = true;
      return { status: "ok", identity, accountName, platformShopId };
    }
    if (login) {
      let pendingKind;
      try {
        pendingKind = readFileSync(verificationFile, "utf8");
      } catch (error) {
        if (error.code !== "ENOENT") throw error;
      }
      const pendingUrl = verificationPage || (["orders", "refunds"].includes(pendingKind)
        ? config.reports?.[pendingKind]?.url : undefined);
      if (pendingUrl) {
        window.setTitle("ZHERON · 请在千牛页面完成安全验证");
        await openPage(contents, pendingUrl);
        await pause(1200);
        if (!await waitFor(async () => {
          if (await onLoginPage(contents, config)) return false;
          return !await verificationRequired(contents);
        }, Math.min(165000, loginDeadline - Date.now()))) {
          fail("请完成千牛的安全验证后再补跑", "login_required");
        }
        await openPage(contents, config.homeUrl);
        if (!await waitFor(
          () => shopIdentity(contents, config, { ...request, identity }), 10000,
        )) fail("店铺身份不匹配，请重新登录原店铺", "login_required");
        rmSync(verificationFile, { force: true });
        verificationPage = undefined;
      }
    }
    let filename;
    if (!login) {
      filename = Object.hasOwn(externalReports, request.kind)
        ? await downloadExternalReport(window, contents, request, downloads, externalReports[request.kind])
        : await exportReport(contents, config, { ...request, identity }, downloads);
    }
    await profileSession.cookies.flushStore();
    return { status: "ok", identity, filename, ...(login && { accountName, platformShopId }) };
  } finally {
    downloads?.close();
    if (!leaveOpen && !window.isDestroyed()) window.close();
  }
}

module.exports = { start };
