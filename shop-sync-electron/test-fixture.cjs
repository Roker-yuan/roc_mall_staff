// Native Electron integration fixture. All shop requests are intercepted in memory.
const { app, BaseWindow, session } = require("electron");
const { existsSync, writeFileSync, readFileSync } = require("node:fs");
const { join } = require("node:path");

const origin = "https://staffdeck-test.taobao.com";
const attachments = "https://staffdeck-test.oss-cn-zhangjiakou.aliyuncs.com";
const loginOrigin = "https://loginmyseller.taobao.com";
const marketingOrigin = "https://one.alimama.com";
const marketingLoginOrigin = "https://pass.alimama.com";
const marketingAttachments = "https://ad-report-async-download-files.oss-accelerate.aliyuncs.com";
const analyticsOrigin = "https://sycm.taobao.com";
const verification = "https://aq.taobao.com/durex/validate";
const profile = process.env.STAFFDECK_SHOP_PROFILE;
const expired = join(profile, "fixture-expired");
const generation = join(profile, "fixture-generation");
const orderGeneration = join(profile, "fixture-order-generation");
const orderHistoryVisited = join(profile, "fixture-order-history-visited");
const marketingLogin = join(profile, "fixture-marketing-login");
const loginCounter = join(profile, "fixture-login-count");
const workspaceOpened = join(profile, "fixture-workspace-opened");
const verifyOperator = join(profile, "fixture-verify-operator");
const verified = join(profile, "fixture-verified");
const shopFile = join(profile, "fixture-shop.json");
const shop = existsSync(shopFile) ? JSON.parse(readFileSync(shopFile, "utf8")) : { id: "fixture-id", name: "Fixture Shop" };
const marker = `<span id="shop" data-id="${shop.id}">${shop.name}</span>`;
const account = '<span id="account">Fixture Operator</span>';
const reportMarker = `<span id="report-shop" data-id="${shop.id}">${shop.name}<span hidden>店铺说明</span></span>`;
const html = (body) => new Response(`<!doctype html><meta charset="utf-8">${body}`, {
  headers: { "content-type": "text/html; charset=utf-8" },
});
const redirect = (target) => Response.redirect(origin + target);
const csv = (body) => new Response(body, {
  headers: { "content-type": "text/csv", "content-disposition": 'attachment; filename="export.csv"' },
});
const count = () => existsSync(generation) ? Number(readFileSync(generation, "utf8")) : 0;
const inputs = '<input type="date" id="start"><input type="date" id="end">';
const calendarDays = `
    <div class="next-calendar-panel-header-left">十二月2026</div>
    <div class="next-calendar-panel-header-right">一月2027</div>
    <table class="next-calendar-table"><tbody><tr><td class="next-calendar-cell"
      onclick="if (!start.value) start.value='2026-12-04 00:00:00'; else end.value='2026-12-04 23:59:59'">4</td></tr></tbody></table>
    <table class="next-calendar-table"></table>`;
const calendar = `
  <input id="start" readonly onclick="picker.hidden=false"><input id="end" readonly>
  <section id="picker" hidden>
    ${calendarDays}
    <button id="apply" onclick="picker.hidden=true">确定</button>
  </section>`;
const unrelatedDateInputs = '<input placeholder="起始日期"><input placeholder="结束日期">';
const orderCalendar = `
  <div><span>付款时间</span>${unrelatedDateInputs}</div>
  <div><span>创建时间</span><section><input id="start" placeholder="起始日期" readonly onclick="picker.hidden=false"><input id="end" placeholder="结束日期" readonly></section></div>
  <div><span>确认收货时间</span>${unrelatedDateInputs}</div>
  <section id="picker" hidden>
    ${calendarDays}
    <input placeholder="HH:mm:ss" value="00:00:00"><input id="end-time" placeholder="HH:mm:ss" value="00:00:00"
      oninput="if (!event.isTrusted) this.value='00:00:00'" onblur="end.dataset.time=this.value">
    <div id="end-menu">
      <div class="next-time-picker-menu-hour"><button class="next-time-picker-menu-item" onclick="document.querySelector('#end-time').value='23:00:00'">23</button></div>
      <div class="next-time-picker-menu-minute"><button class="next-time-picker-menu-item" onclick="document.querySelector('#end-time').value='23:59:00'">59</button></div>
      <div class="next-time-picker-menu-second"><button class="next-time-picker-menu-item" onclick="document.querySelector('#end-time').value='23:59:59'">59</button></div>
    </div>
    <button id="apply" onclick="end.value=end.value.slice(0,10)+' '+(end.dataset.time||'00:00:00');picker.hidden=true">确定</button>
  </section>`;

function alimamaFixture() {
  return html(`<header><span class="ellipsis">${shop.name}</span></header>
    <button id="open-export" onclick="dlg_fixture.hidden=false">下载报表</button>
    <div id="dlg_fixture" hidden><p>文件名称</p><input type="text" id="file-name">
      <div class="mx-trigger" onclick="range.hidden=false">日期范围</div>
      <button onclick="saveReport()">确定</button>
    </div>
    <div id="range" class="mx-output-open" hidden>快捷日期
      <button class="mx-trigger" onclick="openDates('start-day')" id="start-day">2026-12-01</button>
      <button class="mx-trigger" onclick="openDates('end-day')" id="end-day">2026-12-06</button>
      <button onclick="range.hidden=true">确定</button>
    </div>
    <div id="calendar" class="mx-output-open" hidden>
      <div><span>上月</span><span>2026年12月</span><span>下月</span></div>
      <span title="2026-12-04" onclick="selectDay()">4</span>
    </div>
    <div class="mxgc-grid" id="files" hidden><table><tbody id="report-rows"></tbody></table></div>
    <script>
      let field;
      function openDates(id) { field = document.getElementById(id); calendar.hidden=false; }
      function selectDay() { field.textContent='2026-12-04'; calendar.hidden=true; }
      function saveReport() {
        const name = document.getElementById('file-name').value;
        const start = document.getElementById('start-day').textContent;
        const end = document.getElementById('end-day').textContent;
        if (!/^StaffDeck_[a-f0-9]+$/.test(name)) return;
        localStorage.setItem('fixture-report', JSON.stringify({name, start, end}));
        dlg_fixture.hidden=true;
      }
      function render() {
        const history = location.hash.includes('download-list');
        files.hidden=!history;
        document.getElementById('open-export').hidden=history;
        const report = JSON.parse(localStorage.getItem('fixture-report'));
        if (history && report) {
          document.getElementById('report-rows').innerHTML = '<tr><td>生成成功</td><td>'+report.name+'</td><td>'+report.start+'至'+report.end+'</td></tr>'
            + '<tr><td><button id="file-download" style="visibility:hidden">下载</button></td></tr>';
          const button = document.getElementById('file-download');
          button.closest('tr').previousElementSibling.onmouseover = () => { button.style.visibility='visible'; };
          button.onclick = () => { location.href='${marketingAttachments}/marketing.csv'; };
        }
      }
      addEventListener('hashchange',render); render();
    </script>`);
}

app.on("web-contents-created", (_event, contents) => {
  contents.on("did-finish-load", () => {
    if (contents.getURL() === loginOrigin + "/") {
      // Stand in for an operator confirming the test login on a phone.
      void contents.executeJavaScript(
        'setTimeout(() => document.querySelector("#fixture-confirm")?.click(), 700)',
      ).catch(() => {});
    }
    const challenge = contents.mainFrame.frames.find((frame) => frame.url === verification);
    if (challenge && existsSync(verifyOperator)) {
      void challenge.executeJavaScript('document.querySelector("#fixture-verify")?.click()').catch(() => {});
    }
  });
});

app.whenReady().then(() => {
  const watchWorkspace = setInterval(() => {
    if (BaseWindow.getAllWindows().some((window) => window.getTitle() === "StaffDeck · 千牛工作台" && window.isVisible())) {
      writeFileSync(workspaceOpened, "");
      clearInterval(watchWorkspace);
    }
  }, 100);
  watchWorkspace.unref();
  const profileSession = session.fromPartition("persist:tmall");
  profileSession.protocol.handle("https", async (request) => {
    const url = new URL(request.url);
    if (url.origin === marketingLoginOrigin && url.pathname === "/add") {
      writeFileSync(marketingLogin, "");
      return Response.redirect(`${marketingOrigin}/index.html#!/report/other_promotion?rptType=other_promotion`);
    }
    if (url.origin === marketingAttachments && url.pathname === "/marketing.csv") {
      return csv("日期,花费\n2026-12-04,42.50\n");
    }
    if ([marketingOrigin, analyticsOrigin].includes(url.origin)) {
      if (url.pathname === "/marketing.csv") return csv("日期,花费\n2026-12-04,42.50\n");
      if (url.origin === marketingOrigin) {
        if (!existsSync(marketingLogin)) return Response.redirect(`${marketingLoginOrigin}/add`);
        return alimamaFixture();
      }
      return html(`<header class="headerShopSelect"><span>${shop.name}</span></header>
        <span class="oui-date-picker-current-date">统计时间 2026-12-04</span>
        <label class="ant-radio-wrapper">拆分视角</label><a href="/marketing.csv">下载</a>`);
    }
    if (url.href === verification) {
      return html(`<button id="fixture-verify" onclick="fetch('/durex/confirmed').then(() =>
        parent.postMessage('fixture-verified', '${origin}'))">确认测试安全验证</button>`);
    }
    if (url.href === "https://aq.taobao.com/durex/confirmed") {
      writeFileSync(verified, "");
      return new Response("ok");
    }
    if (url.origin === loginOrigin && url.pathname === "/") {
      return html('<a id="fixture-confirm" href="/fixture-confirm">确认测试登录</a>');
    }
    if (url.origin === loginOrigin && url.pathname === "/fixture-confirm") {
      const previous = existsSync(loginCounter) ? Number(readFileSync(loginCounter, "utf8")) : 0;
      writeFileSync(loginCounter, String(previous + 1));
      await profileSession.cookies.set({
        url: origin, name: "fixture-auth", value: "1", secure: true,
      });
      return redirect("/home");
    }
    if (url.origin !== origin && !(url.origin === attachments && url.pathname === "/refunds.csv")) {
      return new Response(null, { status: 404 });
    }
    if (!(await profileSession.cookies.get({ url: origin, name: "fixture-auth" })).length) {
      return Response.redirect(loginOrigin + "/");
    }
    switch (url.pathname) {
      case "/home":
        return html(marker + account + `<script>
          setTimeout(() => { window.QN_WORKBENCH_CFG = { shopInfo: {
            shopName: document.querySelector('#shop').textContent,
            displayNick: document.querySelector('#shop').textContent + ':Fixture Operator',
            shopId: '42',
          }}; }, 450);
        </script>`);
      case "/orders":
        if (url.searchParams.has("verify") && !existsSync(verified)) {
          return html(marker + `<iframe src="${verification}"></iframe><script>
            addEventListener('message', event => {
              if (event.origin === 'https://aq.taobao.com' && event.data === 'fixture-verified') location.reload();
            });
            </script>`);
        }
        if (url.searchParams.has("calendar")) {
          return html(marker + orderCalendar + `<button id="export" onclick="orderForm.hidden=false">导出</button>
            <section id="orderForm" class="next-dialog" role="dialog" hidden>
              <label><input type="radio" name="report" checked>订单报表</label>
              <label><input id="items" type="radio" name="report" onclick="itemFields.hidden=false">宝贝销售明细报表</label>
              <section id="itemFields" hidden>
                <label><input id="subOrder" type="checkbox">子订单编号</label>
                <label><input id="privateField" type="checkbox" checked>买家留言</label>
              </section>
              <button id="generateOrder" onclick="if (items.checked && subOrder.checked && !privateField.checked) orderNotice.hidden=false">生成报表</button>
            </section>
            <section id="orderNotice" class="next-dialog" role="dialog" hidden><button id="acceptOrder" onclick="
              const dates=new URLSearchParams({start:start.value,end:end.value});
              fetch('/generate-orders?'+dates).then(res=>{if(res.ok)location.href='/order-files';});
            ">确认</button></section>`);
        }
        return html(marker + inputs + '<button id="export" onclick="location.href=\'/orders.csv?start=\'+start.value+\'&end=\'+end.value">导出</button>'
          + (url.searchParams.has("hiddenVerify") ? `<iframe style="visibility:hidden" src="${verification}"></iframe>` : ""));
      case "/generate-orders":
        if (url.searchParams.get("start") !== "2026-12-04 00:00:00" || url.searchParams.get("end") !== "2026-12-04 23:59:59") {
          return new Response(null, { status: 422 });
        }
        writeFileSync(orderGeneration, "");
        return new Response("ok");
      case "/order-files": {
        const historical = '<article><time>2026-12-04 09:00:00</time><a href="/older-orders.csv">下载订单报表</a></article>'
          + '<article><time>2026-12-04 09:10:00</time><a href="/older-orders.csv">下载订单报表</a></article>';
        const fresh = '<article><time>2026-12-05 12:49:00</time><a href="/item-orders.csv">下载订单报表</a></article>';
        if (!existsSync(orderGeneration)) {
          return html(marker + `<section id="orderHistory"></section><template id="historyRows">${historical}</template>
            <script>setTimeout(() => orderHistory.append(historyRows.content.cloneNode(true)), 850)</script>`);
        }
        const visited = existsSync(orderHistoryVisited);
        writeFileSync(orderHistoryVisited, "");
        return html(marker + `<section id="orderHistory">${historical}${visited ? fresh : ""}</section>`);
      }
      case "/item-orders.csv":
        return csv("子订单编号,订单状态,买家实付金额,订单创建时间,订单付款时间\n1234567890123456789,已付款,99.00,2026-12-04,2026-12-04\n");
      case "/orders.csv": {
        const start = "2026-12-04";
        const end = start;
        if (url.searchParams.get("start") !== start || url.searchParams.get("end") !== end) {
          return new Response(null, { status: 422 });
        }
        return csv("子订单编号,订单状态,实付金额,支付时间\n1234567890123456789,已付款,99.00,2026-12-04\n");
      }
      case "/refunds":
        if (url.searchParams.get("expiry") === "page" && !existsSync(expired)) {
          writeFileSync(expired, "");
          await profileSession.cookies.remove(origin, "fixture-auth");
          return Response.redirect(loginOrigin + "/");
        }
        return html(reportMarker + calendar
          + `<button id="export" onclick="fieldChoices.hidden=false">导出</button>
            <section id="fieldChoices" hidden>
              <label><input id="neededField" type="checkbox">退款编号</label>
              <label><input id="extraField" type="checkbox" checked>无关列</label>
              <button id="submit" onclick="if (neededField.checked && !extraField.checked) acknowledgment.hidden=false">生成报表</button>
            </section>
            <section id="acknowledgment" hidden>
              <button id="ack" onclick="
                fetch('/generate?start='+start.value.slice(0,10)+'&end='+end.value.slice(0,10))
                  .then(res => { if (res.ok) location.href='/files${url.searchParams.get("expiry") === "popup" ? "?popup=cdn" : url.searchParams.get("expiry") === "page" ? "?popup=1" : ""}'; })
              ">确认</button>
            </section>`);
      case "/generate":
        if (url.searchParams.get("start") !== "2026-12-04" || url.searchParams.get("end") !== "2026-12-04") {
          return new Response(null, { status: 422 });
        }
        writeFileSync(generation, String(count() + 1));
        return new Response("ok");
      case "/files": {
        const refundAttachment = url.searchParams.get("popup") === "cdn" ? `${attachments}/refunds.csv` : "/refunds.csv";
        const download = url.searchParams.has("popup")
          ? `<a href="${refundAttachment}" onclick="const popup = window.open(); if (popup) popup.location.href = this.href; return false">下载</a>`
          : `<a href="/refunds.csv">下载</a>`;
        const rows = Array.from({ length: count() }, (_, index) =>
          `<tr><td class="created">报表申请时间：2026-12-05 12:50:${String(index).padStart(2, "0")}</td>
            <td class="range">退款申请时间范围：2026-12-04 00:00:00 到 2026-12-04 23:59:59</td><td>${download}</td></tr>`,
        );
        if (rows.length) rows.unshift(`<tr><td class="created">2026-12-05 12:49:59</td>
          <td class="range">退款申请时间范围：2026-12-03 00:00:00 到 2026-12-03 23:59:59</td>
          <td><a href="/older-refunds.csv">下载退款单报表</a></td></tr>`);
        const empty = rows.length ? "" : "<p>目前没有已生成的报表</p>";
        return html(reportMarker + empty + `<table><thead><tr><th>报表</th></tr></thead><tbody>${rows.join("")}</tbody></table>`);
      }
      case "/refunds.csv":
        if (!existsSync(expired)) {
          writeFileSync(expired, "");
          await profileSession.cookies.remove(origin, "fixture-auth");
          return Response.redirect(loginOrigin + "/");
        }
        return csv("退款编号,子订单编号,退款状态,退款金额\n9001,1234567890123456789,退款成功,2.50\n");
      default:
        return new Response(null, { status: 404 });
    }
  });
});

require("./main.cjs").start();
