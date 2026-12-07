const { existsSync, readFileSync, writeFileSync, renameSync, rmSync } = require("node:fs");
const path = require("node:path");
const { setTimeout: sleep } = require("node:timers/promises");

const orderPath = "/ffa/morder/order/list";
const historyPath = "/ffa/morder/order/export";
const affiliateHistory = "/dashboard/data/financial/export-list";
const affiliateOrders = "/dashboard/data/financial/list";
const calendarStart = ".auxo-picker-range input[placeholder='开始范围']";
const calendarEnd = ".auxo-picker-range input[placeholder='结束范围']";

function pageAction(action, options) {
  const clean = (value) => String(value ?? "").replace(/\s+/g, " ").trim();
  const compact = (value) => clean(value).replace(/\s/g, "").replaceAll("/", "-");
  const visible = (el) => Boolean(el?.getClientRects().length && el.checkVisibility({ checkVisibilityCSS: true }));
  const nodes = (root, selector) => Array.from(root.querySelectorAll(selector)).filter(visible);
  const text = (node) => clean(node?.innerText ?? node?.textContent);
  const exact = (root, selector, value) => nodes(root, selector).filter((node) => text(node) === value);
  const leaf = (root, value) => exact(root, "span, div, label, button, a, li", value)
    .filter((el) => !Array.from(el.children).some((child) => text(child) === value && visible(child)));
  const unique = (items) => items.length === 1 ? items[0] : null;
  const click = (el) => {
    if (!el || el.closest("[disabled],[aria-disabled='true'],.auxo-picker-cell-disabled,.aurora-picker-cell-disabled")) return false;
    el.click();
    return true;
  };
  const field = (selector) => unique(nodes(document, selector).filter((el) => !el.closest(".auxo-picker-dropdown")));
  const selectedDate = () => comparableRange(`${field(options.startSelector)?.value} 至 ${field(options.endSelector)?.value}`);
  const expected = `${options.startDate}00:00:00至${options.endDate}23:59:59`;
  const refunds = options.kind === "refunds";
  const productList = options.kind === "douyin_product_list";
  const affiliate = ["douyin_alliance_orders", "douyin_leader_data"].includes(options.kind);
  const affiliateTab = options.kind === "douyin_leader_data" ? "团长服务费" : "联盟订单";
  const picker = refunds || productList ? "aurora-picker" : "auxo-picker";
  const dateLabel = refunds ? "申请时间" : affiliate ? "时间周期" : "下单时间";
  function comparableRange(value) {
    return compact(value).replace(/[–—~～]/g, "至");
  }
  const drawer = () => {
    const headings = leaf(document, "导出查询订单");
    for (const heading of headings) {
      let root = heading.parentElement;
      while (root && root !== document.body) {
        const value = text(root);
        if (value.includes("筛选条件") && value.includes("标准报表") && value.includes("报表类型")) return root;
        root = root.parentElement;
      }
    }
    return null;
  };

  if (action === "expand") {
    if (field(options.startSelector)) return true;
    if (refunds) return click(unique(leaf(document, "更多筛选")));
    const toggles = leaf(document, "展开").filter((node) => {
      let parent = node.parentElement;
      for (let depth = 0; depth < 4 && parent; depth++, parent = parent.parentElement) {
        if (text(parent).length < 36 && text(parent).includes("筛选排序")) return true;
      }
      return false;
    });
    return click(unique(toggles));
  }
  if (action === "affiliateTab") {
    const tab = unique(exact(document, "[role='tab']", affiliateTab));
    if (!tab) return false;
    if (tab.getAttribute("aria-selected") === "true") return true;
    click(tab);
    return false;
  }
  if (action === "productDate") {
    return click(unique(exact(document, "span.aurora-dropdown-trigger", "自然日")));
  }
  if (action === "dateClickReceived") return globalThis.staffDeckDateClickReceived === true;
  if (action === "openDates") {
    const start = field(options.startSelector);
    if (!start || !field(options.endSelector)) return false;
    let group = start.parentElement;
    while (group && !text(group).includes(dateLabel) && text(group).length < 28) group = group.parentElement;
    if (!group || !text(group).startsWith(dateLabel) || text(group).length > 40) return false;
    for (const type of ["pointerdown", "mousedown"]) {
      start.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, button: 0, buttons: 1 }));
    }
    start.focus();
    return click(start);
  }
  if (action === "chooseDate") {
    const cells = nodes(document, `td.${picker}-cell-in-view[title='${options.day}']`);
    if (cells.length) {
      const day = unique(cells)?.querySelector(`.${picker}-cell-inner`);
      if (options.kind !== "douyin_leader_data" || options.directClick) return click(day) ? "picked" : false;
      if (!day || day.closest(".auxo-picker-cell-disabled")) return false;
      day.scrollIntoView({ block: "nearest", inline: "nearest" });
      const rect = day.getBoundingClientRect();
      const x = Math.round(rect.left + rect.width / 2);
      const y = Math.round(rect.top + rect.height / 2);
      if (!day.contains(document.elementFromPoint(x, y))) return false;
      globalThis.staffDeckDateClickListener?.abort();
      globalThis.staffDeckDateClickListener = new AbortController();
      globalThis.staffDeckDateClickReceived = false;
      day.addEventListener("click", () => { globalThis.staffDeckDateClickReceived = true; }, {
        once: true, capture: true, signal: globalThis.staffDeckDateClickListener.signal,
      });
      return { x, y };
    }
    const panels = nodes(document, `.${picker}-date-panel`);
    const months = panels.map((panel) => text(panel.querySelector(`.${picker}-header-view`))
      .match(/(20\d{2})年\s*(\d{1,2})月/)).filter(Boolean);
    if (months.length !== (productList ? 1 : 2)) return false;
    const firstMonth = `${months[0][1]}-${months[0][2].padStart(2, "0")}`;
    const last = months.at(-1);
    const lastMonth = `${last[1]}-${last[2].padStart(2, "0")}`;
    const target = options.day.slice(0, 7);
    if (target >= firstMonth && target <= lastMonth) return false;
    const control = target < firstMonth ? `.${picker}-header-prev-btn` : `.${picker}-header-next-btn`;
    return click(unique(nodes(document, control))) ? firstMonth : false;
  }
  if (action === "applyDates") {
    const timeScope = refunds ? ".aurora-picker-dropdown" : ".sp-picker-range-time";
    const confirm = refunds ? "button.aurora-picker-range-join-ok-btn" : "button.sp-picker-range-ok-btn";
    const [startTime, endTime] = ["开始时间", "结束时间"].map((label) =>
      unique(nodes(document, `${timeScope} input[placeholder='${label}']`))?.value);
    return startTime === "00:00:00" && endTime === "23:59:59"
      && click(unique(exact(document, confirm, "确定")));
  }
  if (action === "search") return selectedDate() === expected && click(unique(exact(document, "button", "查询")));
  if (action === "exportRefunds") {
    const start = field(options.startSelector);
    const scope = start?.closest(".aurora-space-compact");
    const label = unique(exact(scope ?? document, ".aurora-select-content-value", "申请时间"));
    return Boolean(scope && label && selectedDate() === expected
      && click(unique(exact(document, "button[data-guide='export']", "导出"))));
  }
  if (action === "exportAffiliate") {
    const selected = unique(exact(document, "[role='tab'][aria-selected='true']", affiliateTab));
    const range = field(options.startSelector)?.closest(".aurora-form-item-control-input-content");
    const payment = affiliateTab === "团长服务费"
      ? exact(document, "th", "支付金额").length
      : exact(document, ".aurora-select-content-value", "付款时间").length === 1;
    return Boolean(selected && range && text(range).includes("时间周期") && payment
      && selectedDate() === expected && click(unique(exact(document, "button", "导出数据"))));
  }
  if (action === "affiliateConfirm") {
    const headings = exact(document, "h1,h2,h3,h4,strong,span,div", "导出提示");
    for (const heading of headings) {
      let root = heading.parentElement;
      while (root && root !== document.body) {
        const value = text(root);
        if (value.length > 400) break;
        if (value.includes("导出记录") && /5\s*分钟/.test(value) && exact(root, "button", "取消").length === 1) {
          return click(unique(exact(root, "button", "导出")));
        }
        root = root.parentElement;
      }
    }
    return false;
  }
  if (action === "affiliateHistory" || action === "affiliateDownload") {
    const cards = nodes(document, ".export-list-item");
    if (!cards.length && !/暂无(?:数据|记录)|没有导出记录/.test(text(document.body))) return null;
    const title = affiliateTab === "团长服务费" ? "招商订单明细导出" : "佣金订单明细导出";
    const range = `${options.startDate}00:00:00-${options.endDate}23:59:59`;
    const records = cards.flatMap((card) => {
      const header = text(card.querySelector(".export-list-item-header-title"));
      const time = text(card.querySelector(".export-list-item-header-time")).match(/20\d{2}-\d{2}-\d{2}\s\d{2}:\d{2}:\d{2}/)?.[0];
      if (!header.includes(title) || !time || !compact(text(card)).includes(`支付时间${range}`)) return [];
      const button = unique(nodes(card, "button, a").filter((el) =>
        ["下载", "下载列表", "下载报表", "立即下载"].includes(text(el))
        && !el.closest("[disabled],[aria-disabled='true']")));
      return [{ time, button }];
    });
    if (action === "affiliateDownload") {
      return click(unique(records.filter(({ time }) => time === options.reportId))?.button);
    }
    return records.map(({ time, button }) => ({ time, ready: Boolean(button) }));
  }
  if (["productExportMenu", "productExportClick", "productExportReady", "productDownload"].includes(action)) {
    const selected = exact(document, "[data-node-key='day'] [aria-selected='true']", "自然日");
    const date = unique(exact(document, ".aurora-dorami-date-picker-picker-display", options.startDate));
    if (!selected.length || !date || options.startDate !== options.endDate) return false;
    const button = unique(exact(document, "button.aurora-dropdown-trigger", "下载明细"));
    const item = unique(exact(document, "[role='menuitem'], .aurora-dropdown-menu-item", "下载当前明细"));
    if (action === "productExportReady") return Boolean(item);
    if (action === "productDownload") return click(item);
    if (!button) return false;
    if (item) return true;
    if (action === "productExportClick") return click(button);
    button.scrollIntoView({ block: "nearest", inline: "nearest" });
    button.dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));
    return true;
  }
  if (action === "openExport") {
    return selectedDate() === expected && click(unique(exact(document, "button.aurora-dropdown-trigger", "导出")));
  }
  if (action === "chooseExport") return click(unique(leaf(document, "导出订单")));
  if (action === "standard") {
    const root = drawer();
    if (!root) return false;
    // The drawer shows the filters snapshotted by the official export workflow.
    if (!compact(text(root)).includes(`下单时间${expected}`)) return false;
    const standards = leaf(root, "标准报表");
    if (!click(unique(standards))) return false;
    return true;
  }
  if (action === "submit") {
    const root = drawer();
    if (!root || !compact(text(root)).includes(`下单时间${expected}`)
        || text(root).includes("以商品维度导出")) return false;
    const remember = nodes(root, "label").find((el) => text(el).includes("记住本次选择"));
    const checkbox = remember?.querySelector("input[type='checkbox']");
    if (checkbox?.checked && !click(checkbox)) return false;
    return click(unique(exact(root, "button", "导出")));
  }
  if (action === "verification") {
    return ["获取验证码", "发送验证码", "重新发送验证码", "获取短信验证码", "获取邮箱验证码", "安全验证", "选择验证方式"].some((label) =>
      exact(document, "button", label).length || leaf(document, label).length)
      || nodes(document, "input").some((el) => /验证码/.test(el.placeholder));
  }
  if (action === "confirmNotice") {
    for (const heading of leaf(document, "请注意")) {
      let dialog = heading.parentElement;
      while (dialog && dialog !== document.body) {
        const message = text(dialog);
        if (message.length > 480) break;
        if (message.includes("敏感的用户个人信息") && message.includes("交易履约")
            && exact(dialog, "button", "取消").length === 1) {
          return click(unique(exact(dialog, "button", "确认")));
        }
        dialog = dialog.parentElement;
      }
    }
    return false;
  }
  if (action === "history" || action === "download") {
    const records = new Map();
    for (const el of leaf(document, "报表ID")) {
      let row = el.parentElement;
      while (row && row !== document.body) {
        const value = text(row);
        const id = value.match(/报表\s*ID\s*[:：]?\s*(\d{5,})/i)?.[1];
        if (id && value.includes("生成时间") && value.includes("下单时间")) {
          const fullRange = compact(value).includes(`下单时间${expected}`);
          const standard = value.includes("标准报表") && !value.includes("自定义报表");
          const button = unique(exact(row, "button", "下载报表"));
          records.set(id, { id, fullRange, standard, button });
          break;
        }
        row = row.parentElement;
      }
    }
    if (action === "download") {
      const report = records.get(options.reportId);
      return Boolean(report?.fullRange && report.standard && click(report.button));
    }
    if (!records.size && !/暂无(?:数据|记录|报表)|没有(?:导出|历史)记录/.test(text(document.body))) return null;
    return [...records.values()].map(({ id, fullRange, standard, button }) => ({ id, fullRange, standard, ready: Boolean(button) }));
  }
  return false;
}

function orderAutomation({ contents, origin, request, fail, waitFor, open, requireShop }) {
  const { kind, startDate, endDate } = request;
  const fields = kind === "refunds"
    ? [".aurora-picker-range input[date-range='start']", ".aurora-picker-range input[date-range='end']"]
    : kind === "orders" ? [calendarStart, calendarEnd]
      : [".auxo-picker-range input[placeholder='开始日期']", ".auxo-picker-range input[placeholder='结束日期']"];
  const [startSelector, endSelector] = fields;
  const options = { kind, startDate, endDate, startSelector, endSelector };
  async function page(action, extra = {}) {
    if (!await requireShop(request.identity)) return null;
    if (!URL.canParse(contents.getURL()) || new URL(contents.getURL()).origin !== origin) return null;
    const code = `(${pageAction.toString()})(${JSON.stringify(action)}, ${JSON.stringify({ ...options, ...extra })})`;
    try {
      const result = await contents.executeJavaScriptInIsolatedWorld(1001, [{ code }], true);
      if (action === "chooseDate" && result && typeof result === "object") {
        const { x, y } = result;
        contents.focus();
        contents.sendInputEvent({ type: "mouseMove", x, y });
        contents.sendInputEvent({ type: "mouseDown", x, y, button: "left", clickCount: 1 });
        contents.sendInputEvent({ type: "mouseUp", x, y, button: "left", clickCount: 1 });
        if (await waitFor(() => page("dateClickReceived"), 950)) return "picked";
        return page("chooseDate", { ...extra, directClick: true });
      }
      return result;
    } catch (error) {
      if (contents.isDestroyed()) fail("抖店采集窗口已关闭，请补跑任务");
      if (contents.isLoadingMainFrame()) return null;
      throw error;
    }
  }

  async function required(action, message) {
    if (!await waitFor(() => page(action), 14000)) fail(message);
  }

  async function select(day) {
    let lastMonth;
    for (let attempt = 0; attempt < 10; attempt++) {
      const result = await waitFor(() => page("chooseDate", { day }), 3500);
      if (result === "picked") return;
      if (!result || result === lastMonth) break;
      lastMonth = result;
    }
    fail(`抖店日期选择器无法选中 ${day}`);
  }

  async function filterByDate() {
    await required("expand", "找不到抖店的更多筛选条件");
    await required("openDates", "找不到抖店日期范围选择器");
    await select(startDate);
    await select(endDate);
    await required("applyDates", "抖店没有应用整天的起止时间");
    await required("search", "抖店查询范围与任务不一致");
  }

  async function exportRefunds() {
    await filterByDate();
    await required("exportRefunds", "无法按照核验后的申请时间导出抖店售后报表");
  }

  async function exportProductList() {
    if (startDate !== endDate) fail("罗盘商品列表请选择单个自然日");
    await required("productDate", "找不到罗盘商品列表的自然日选择器");
    await select(startDate);
    await required("productExportMenu", "罗盘商品列表未显示指定日期或下载入口");
    if (!await waitFor(() => page("productExportReady"), 1800)) {
      await required("productExportClick", "无法展开罗盘下载明细菜单");
    }
    await required("productDownload", "找不到罗盘的下载当前明细入口");
  }

  async function exportAffiliate(reportOrigin) {
    if (!path.isAbsolute(request.reportCheckpoint)) fail("缺少精选联盟导出记录路径");
    const checkpoint = request.reportCheckpoint;
    let previous;
    if (existsSync(checkpoint)) {
      const saved = JSON.parse(readFileSync(checkpoint, "utf8"));
      if (saved.kind !== kind || saved.identity !== request.identity || saved.startDate !== startDate
          || saved.endDate !== endDate || !Array.isArray(saved.previous)) fail("精选联盟原任务无法核验");
      previous = saved.previous;
    } else {
      await open(affiliateHistory, reportOrigin);
      const records = await waitFor(() => page("affiliateHistory"), 16000);
      if (!records) fail("无法读取精选联盟导出记录");
      previous = records.map(({ time }) => time);
      await open(affiliateOrders, reportOrigin);
      await required("affiliateTab", "精选联盟未显示所选报表类型");
      await filterByDate();
      await required("exportAffiliate", "无法按指定付款日期导出精选联盟报表");
      const temp = `${checkpoint}.tmp`;
      writeFileSync(temp, JSON.stringify({ kind, identity: request.identity, startDate, endDate, previous }));
      renameSync(temp, checkpoint);
      if (!await waitFor(() => page("affiliateConfirm"), 10000)) {
        rmSync(checkpoint, { force: true });
        fail("找不到精选联盟的导出确认框");
      }
      await sleep(1800);
    }

    let refreshed = 0;
    const actual = await waitFor(async () => {
      if (Date.now() - refreshed > 4500) {
        await open(affiliateHistory, reportOrigin);
        refreshed = Date.now();
      }
      const records = await page("affiliateHistory");
      const candidates = records?.filter(({ time }) => !previous.includes(time)) ?? [];
      if (candidates.length > 1) fail("精选联盟生成多份同日期报表，无法唯一核对下载对象");
      return candidates[0]?.ready ? candidates[0].time : null;
    }, 70000);
    if (!actual) fail("精选联盟未返回可下载的本次报表，请稍后补跑原任务");
    return actual;
  }

  async function prepare(showVerification) {
    if (!path.isAbsolute(request.reportCheckpoint)) fail("缺少抖店导出记录路径");
    const checkpoint = request.reportCheckpoint;
    let previous;
    if (existsSync(checkpoint)) {
      const saved = JSON.parse(readFileSync(checkpoint, "utf8"));
      if (saved.identity !== request.identity || saved.startDate !== request.startDate || saved.endDate !== request.endDate
          || !Array.isArray(saved.previous) || saved.previous.some((id) => !/^\d+$/.test(id))) fail("抖店原任务无法核验，请检查报表记录");
      previous = saved.previous;
    } else {
      await open(historyPath);
      const history = await waitFor(() => page("history"), 15000);
      if (!history) fail("无法读取抖店导出记录，请检查账号权限");
      previous = history.map(({ id }) => id);
      await open(orderPath);
      await filterByDate();
      await required("openExport", "找不到抖店订单导出菜单");
      await required("chooseExport", "找不到导出查询订单入口");
      await required("standard", "导出弹窗未显示指定日期范围，已停止生成报表");
      const temp = `${checkpoint}.tmp`;
      writeFileSync(temp, JSON.stringify({ identity: request.identity, startDate: request.startDate, endDate: request.endDate, previous }));
      renameSync(temp, checkpoint);
      if (!await page("submit")) {
        rmSync(checkpoint, { force: true });
        fail("抖店标准报表无法提交，请检查日期和导出权限");
      }
      let confirmed = false;
      for (let attempt = 0; attempt < 12; attempt++) {
        if (URL.canParse(contents.getURL()) && new URL(contents.getURL()).pathname === historyPath) break;
        if (!confirmed) confirmed = await page("confirmNotice");
        if (await page("verification")) {
          await showVerification();
          if (!await waitFor(async () => await page("verification") === false, 190000)) {
            fail("抖店导出验证尚未完成，请补跑原任务");
          }
        }
        await sleep(600);
      }
    }

    let refreshed = 0;
    const match = await waitFor(async () => {
      if (!URL.canParse(contents.getURL()) || new URL(contents.getURL()).pathname !== historyPath || Date.now() - refreshed > 5000) {
        await open(historyPath);
        refreshed = Date.now();
      }
      const rows = await page("history");
      if (!rows) return null;
      const matching = rows.filter((row) => row.fullRange && row.standard && !previous.includes(row.id));
      if (matching.length > 1) fail("抖店有多份同日期新报表，请核对导出记录后处理");
      return matching[0]?.ready ? matching[0] : null;
    }, 70000);
    if (!match) fail("抖店报表尚未生成。可稍后补跑，StaffDeck 会继续查找这一批报表");
    return match.id;
  }

  return { prepare, page, exportRefunds, exportProductList, exportAffiliate };
}

module.exports = { orderAutomation };
