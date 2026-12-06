const { app, session } = require("electron");
const { appendFileSync, existsSync, readFileSync } = require("node:fs");
const path = require("node:path");

const origin = "https://fxg.jinritemai.com";
const affiliateOrigin = "https://buyin.jinritemai.com";
const compassOrigin = "https://compass.jinritemai.com";
const profile = process.env.STAFFDECK_SHOP_PROFILE;
const expire = path.join(profile, "expire-session");
const html = (markup) => new Response(`<!doctype html><meta charset="utf-8">${markup}`, {
  headers: { "content-type": "text/html; charset=utf-8" },
});
const workspace = `<header class="index_headerShopName__fixture"><span class="index_userName__fixture" title="抖店测试店">抖店测试店</span></header>
  <script>window.__INITIAL_USER_INFO__ = { data: { id: '1234', shop_name: '抖店测试店', sub_toutiao_id: '5678' } };</script>`;
const orderList = `
  <div>筛选排序 <button onclick="filters.hidden = false">展开</button></div>
  <div id="filters" hidden><div>下单时间
    <div class="auxo-picker-range">
      <input id="start" placeholder="开始范围" onclick="document.getElementById('calendar').hidden = false" readonly>
      <input id="end" placeholder="结束范围" readonly>
    </div>
  </div></div>
  <div id="calendar" class="auxo-picker-dropdown" hidden>
    <table><tr><td class="auxo-picker-cell-in-view" title="2026-12-04">
      <div class="auxo-picker-cell-inner" onclick="picked++">4</div>
    </td></tr></table>
    <div class="sp-picker-range-time">
      <input placeholder="开始时间" value="00:00:00">
      <input placeholder="结束时间" value="23:59:59">
    </div>
    <button class="sp-picker-range-ok-btn" onclick="apply()">确定</button>
  </div>
  <button onclick="from = start.value; until = end.value">查询</button>
  <button class="aurora-dropdown-trigger" onclick="menu.hidden = false">导出</button>
  <div id="menu" hidden><button onclick="showDrawer()">导出订单</button></div>
  <div id="drawer" hidden>
    <div>导出查询订单</div><div>筛选条件</div><div>下单时间 <span id="range"></span></div>
    <div>报表类型</div><button onclick="custom.hidden = true">标准报表</button>
    <div id="custom">以商品维度导出</div>
    <button onclick="document.getElementById('notice').hidden = false">导出</button>
  </div>
  <div id="notice" role="dialog" hidden>
    <div>请注意</div><div>报表中包含敏感的用户个人信息，仅限用于交易履约。</div>
    <button onclick="notice.hidden = true">取消</button>
    <button onclick="submitReport()">确认</button>
  </div>
  <script>
    let picked = 0, from, until;
    function apply() {
      if (picked !== 2) return;
      start.value = '2026/12/04 00:00:00';
      end.value = '2026/12/04 23:59:59';
      calendar.hidden = true;
    }
    function showDrawer() {
      menu.hidden = true;
      if (from && until) {
        range.textContent = from + ' 至 ' + until;
        drawer.hidden = false;
      }
    }
    function submitReport() {
      if (!custom.hidden) return;
      localStorage.setItem('fixture-new-report', '1');
      location.href = '/ffa/morder/order/export';
    }
  </script>`;
const exportHistory = `
  <article><div>生成时间 2026/12/04 15:40:00</div><div><span>报表ID</span> 20001</div>
    <div>标准报表</div><div>下单时间 2026/12/04 00:00:00至2026/12/04 23:59:59</div>
    <button onclick="location.href='/fixtures/old.zip'">下载报表</button></article>
  <article id="newReport" hidden><div>生成时间 2026/12/04 15:45:00</div><div><span>报表ID</span> 20002</div>
    <div>标准报表</div><div>下单时间 2026/12/04 00:00:00至2026/12/04 23:59:59</div>
    <button onclick="location.href='/fixtures/orders.zip'">下载报表</button></article>
  <script>newReport.hidden = !localStorage.getItem('fixture-new-report');</script>`;
const refundList = `
  <button onclick="filters.hidden=false">更多筛选</button>
  <div id="filters" class="aurora-space-compact" hidden>
    <div class="aurora-select-content-value">申请时间</div>
    <div class="aurora-picker-range">
      <input id="start" date-range="start" onclick="calendar.hidden=false" readonly>
      <input id="end" date-range="end" readonly>
    </div>
  </div>
  <div id="calendar" class="aurora-picker-dropdown" hidden>
    <table><tr><td class="aurora-picker-cell-in-view" title="2026-12-04">
      <div class="aurora-picker-cell-inner" onclick="picked++">4</div>
    </td></tr></table>
    <input placeholder="开始时间" value="00:00:00"><input placeholder="结束时间" value="23:59:59">
    <button class="aurora-picker-range-join-ok-btn" onclick="apply()">确定</button>
  </div>
  <button onclick="searched=Boolean(start.value && end.value)">查询</button>
  <button data-guide="export" onclick="if (searched) location.href='/fixtures/refunds.csv'">导出</button>
  <script>
    let picked = 0, searched = false;
    function apply() {
      if (picked !== 2) return;
      start.value = '2026/12/04 00:00:00';
      end.value = '2026/12/04 23:59:59';
      calendar.hidden = true;
    }
  </script>`;
const productList = `
  <header class="shopHeaderWrapper-fixture"><span class="userName-fixture">抖店测试店</span></header>
  <div class="aurora-dorami-date-picker-picker-display" id="pickedDate">2026/11/28 - 2026/12/04</div>
  <div data-node-key="day"><div role="tab" aria-selected="false" id="naturalDay">
    <span class="aurora-dropdown-trigger" onclick="calendar.hidden=false">自然日</span>
  </div></div>
  <table id="calendar" hidden><tr><td class="aurora-picker-cell-in-view" title="2026-12-04">
    <div class="aurora-picker-cell-inner" onclick="chooseDay()">4</div>
  </td></tr></table>
  <button class="aurora-dropdown-trigger" onclick="downloadMenu.hidden=false">下载明细</button>
  <div id="downloadMenu" hidden><button role="menuitem"
    onclick="if (pickedDate.textContent === '2026-12-04') location.href='/fixtures/products.csv'">下载当前明细</button></div>
  <script>
    function chooseDay() {
      naturalDay.setAttribute('aria-selected', 'true');
      pickedDate.textContent='2026-12-04';
      calendar.hidden=true;
    }
  </script>`;
const affiliateReports = `
  <div class="btn-item-role-exchange-name__title">抖店测试店</div>
  <div role="tab" aria-selected="true" id="ordersTab" onclick="selectTab(this)">联盟订单</div>
  <div role="tab" aria-selected="false" id="leaderTab" onclick="selectTab(this)">团长服务费</div>
  <div class="aurora-select-content-value" id="paymentFilter">付款时间</div>
  <table id="leaderTable" hidden><tr><th>支付金额</th></tr></table>
  <div class="aurora-form-item-control-input-content">时间周期
    <div class="auxo-picker-range">
      <input id="start" placeholder="开始日期" onclick="calendar.hidden=false" readonly>
      <input id="end" placeholder="结束日期" readonly>
    </div>
  </div>
  <div id="calendar" class="auxo-picker-dropdown" hidden>
    <table><tr><td class="auxo-picker-cell-in-view" title="2026-12-04"><button type="button" class="auxo-picker-cell-inner" onclick="picked++">4</button></td></tr></table>
    <div class="sp-picker-range-time"><input placeholder="开始时间" value="00:00:00"><input placeholder="结束时间" value="23:59:59"></div>
    <button class="sp-picker-range-ok-btn" onclick="apply()">确定</button>
  </div>
  <button onclick="searched=Boolean(start.value && end.value)">查询</button>
  <button onclick="if(searched) confirmation.hidden=false">导出数据</button>
  <div id="confirmation" role="dialog" hidden>
    <h3>导出提示</h3><p>5分钟内仅可导出一次，请到导出记录下载。</p>
    <button onclick="confirmation.hidden=true">取消</button><button onclick="deliver()">导出</button>
  </div>
  <script>
    let picked=0, searched=false;
    function selectTab(tab) {
      ordersTab.setAttribute('aria-selected', String(tab===ordersTab));
      leaderTab.setAttribute('aria-selected', String(tab===leaderTab));
      paymentFilter.hidden = tab===leaderTab;
      leaderTable.hidden = tab!==leaderTab;
    }
    function apply() {
      if(picked!==2) return;
      start.value='2026/12/04 00:00:00';
      end.value='2026/12/04 23:59:59';
      calendar.hidden=true;
    }
    function deliver() {
      if (!searched) return;
      const kind = leaderTab.getAttribute('aria-selected') === 'true' ? 'leader' : 'alliance';
      localStorage.setItem(kind, '1');
      location.href = '/dashboard/data/financial/export-list';
    }
  </script>`;
const affiliateHistory = `
  <div class="btn-item-role-exchange-name__title">抖店测试店</div>
  <div id="empty">暂无记录</div>
  <div class="export-list-item" id="allianceRecord" hidden>
    <div class="export-list-item-header-title">佣金订单明细导出</div>
    <div class="export-list-item-header-time">导出时间：2026-12-04 15:45:00</div>
    <div>支付时间 2026/12/04 00:00:00-2026/12/04 23:59:59</div>
    <button onclick="location.href='/fixtures/alliance.csv'">下载列表</button>
  </div>
  <div class="export-list-item" id="leaderRecord" hidden>
    <div class="export-list-item-header-title">招商订单明细导出</div>
    <div class="export-list-item-header-time">导出时间：2026-12-04 15:51:00</div>
    <div>支付时间 2026/12/04 00:00:00-2026/12/04 23:59:59</div>
    <button onclick="location.href='/fixtures/leader.csv'">下载列表</button>
  </div>
  <script>
    allianceRecord.hidden = !localStorage.getItem('alliance');
    leaderRecord.hidden = !localStorage.getItem('leader');
    empty.hidden = !allianceRecord.hidden || !leaderRecord.hidden;
  </script>`;
const csvFixture = (filename, content) => new Response(content, {
  headers: { "content-type": "text/csv", "content-disposition": `attachment; filename=${filename}` },
});

app.whenReady().then(() => {
  const partition = session.fromPartition("persist:douyin");
  partition.protocol.handle("https", async (request) => {
    const url = new URL(request.url);
    if (url.origin === compassOrigin) {
      if (url.pathname === "/shop/commodity/product-list") return html(productList);
      if (url.pathname === "/fixtures/products.csv") return csvFixture("products.csv", "商品,成交\n10,5\n");
    }
    if (url.origin === affiliateOrigin) {
      if (url.pathname === "/dashboard/data/financial/list") return html(affiliateReports);
      if (url.pathname === "/dashboard/data/financial/export-list") return html(affiliateHistory);
      if (url.pathname === "/fixtures/alliance.csv") return csvFixture("alliance.csv", "联盟订单,费用\n20,5\n");
      if (url.pathname === "/fixtures/leader.csv") return csvFixture("leader.csv", "团长订单,费用\n30,5\n");
    }
    if (url.origin !== origin) return new Response(null, { status: 404 });
    if (url.pathname === "/login/common") {
      return html(`<script>setTimeout(() => location.href = '/fixture-confirm', 600);</script>`);
    }
    if (url.pathname === "/fixture-confirm") {
      await partition.cookies.set({ url: origin, name: "fixture-auth", value: "1", secure: true,
        expirationDate: Math.floor(Date.now() / 1000) + 3600 });
      appendFileSync(path.join(profile, "fixture-confirmations"), "confirmed\n");
      return Response.redirect(origin + "/ffa/ml/home");
    }
    if (existsSync(expire) || !(await partition.cookies.get({ url: origin, name: "fixture-auth" })).length) {
      return Response.redirect(origin + "/login/common");
    }
    switch (url.pathname) {
      case "/ffa/ml/home": return html(workspace);
      case "/ffa/morder/order/list": return html(workspace + orderList);
      case "/ffa/morder/order/export": return html(workspace + exportHistory);
      case "/ffa/merchant-aftersale-workbench/aftersale/list": return html(workspace + refundList);
      case "/fixtures/orders.zip":
        return new Response(readFileSync(path.join(path.dirname(profile), "orders.zip")), {
          headers: { "content-type": "application/zip", "content-disposition": "attachment; filename=orders.zip" },
        });
      case "/fixtures/refunds.csv":
        return new Response("售后单号,订单号,退款金额\n10,20,5\n", {
          headers: { "content-type": "text/csv", "content-disposition": "attachment; filename=refunds.csv" },
        });
      default: return new Response(null, { status: 404 });
    }
  });
});
require("./main.cjs").start();
