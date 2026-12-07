const { app, session } = require("electron");
const { existsSync, readFileSync, writeFileSync } = require("node:fs");
const path = require("node:path");

const tmall = "https://staffdeck-test.taobao.com";
const quick = "https://www.topkjs.com";
const profile = process.env.STAFFDECK_SHOP_PROFILE;
const completed = path.join(profile, "fixture-quick-export-completed");
const wrongShop = path.join(profile, "fixture-quick-different-shop");
const report = "主订单_付款2026-12-04至2026-12-04_Fixture Shop_20261204140101.xlsx";

function html(body) {
  return new Response(`<!doctype html><meta charset="utf-8">${body}`, {
    headers: { "Content-Type": "text/html; charset=utf-8" },
  });
}

function quickPage() {
  const shop = existsSync(wrongShop) ? "A Different Shop" : "Fixture Shop";
  const available = existsSync(completed);
  return `
    <button id="user-info-dropdown">${shop}</button>
    <a href="#trades" onclick="orders.hidden=false;return false">交易管理</a>
    <section id="orders" hidden>
      <select id="trade-or-order-filter"><option value="TRADE">主订单</option><option selected>子订单</option></select>
      <select id="time-type"><option value="tpay_time">付款时间</option><option selected>创建时间</option></select>
      <input id="start" placeholder="起始时间"><input id="end" placeholder="结束时间">
      <button id="filter">筛选</button>
      <button id="mono-background-download-btn" onclick="modal.hidden=false">导出</button>
    </section>
    <section id="mono-background-download-modal" hidden>
      <label><input type="radio" name="orders">合并至主订单</label>
      <label><input type="radio" name="refunds">不导出退款</label>
      <button id="start-export">开始导出</button>
      <a href="/user_downloads/1">主订单_付款2026-12-04至2026-12-04_Fixture Shop_20261204130000.xlsx</a>
      <a id="new-file" href="/user_downloads/2"${available ? "" : " hidden"}>${report}</a>
    </section>
    <div role="dialog" hidden>
      <h3>数据导出二次验证</h3><input id="export-password" type="password">
      <button id="confirm">确定</button>
    </div>
    <script>
      const modal = document.getElementById('mono-background-download-modal');
      const field = document.getElementById('export-password');
      const dialog = field.parentElement;
      document.getElementById('filter').onclick = () => {
        location.hash = 'trades?p1/' + document.getElementById('time-type').value + '/'
          + encodeURIComponent(document.getElementById('start').value) + '/'
          + encodeURIComponent(document.getElementById('end').value) + '/'
          + document.getElementById('trade-or-order-filter').value;
      };
      document.getElementById('start-export').onclick = () => {
        if (location.hash.includes('/tpay_time/2026-12-04%2000%3A00%3A00/2026-12-04%2023%3A59%3A59/TRADE')
          && [...modal.querySelectorAll('input')].every((radio) => radio.checked)) dialog.hidden = false;
      };
      document.getElementById('confirm').onclick = async () => {
        if (field.value !== 'Fixture123') return;
        await fetch('/fixture-confirm', { method: 'POST' });
        dialog.hidden = true;
        document.getElementById('new-file').hidden = false;
      };
    </script>`;
}

app.whenReady().then(() => {
  const partition = session.fromPartition("persist:tmall");
  partition.protocol.handle("https", async (request) => {
    const url = new URL(request.url);
    if (url.origin === tmall && url.pathname === "/home") {
      await partition.cookies.set({ url: tmall, name: "fixture-linked-shop", value: "fixture-id",
        expirationDate: Date.now() / 1000 + 3600 });
      return html('<span id="shop" data-id="fixture-id">Fixture Shop</span>');
    }
    if (url.origin !== quick) return new Response(null, { status: 403 });
    if (!(await partition.cookies.get({ url: tmall, name: "fixture-linked-shop" })).length) {
      return new Response(null, { status: 403 });
    }
    if (url.pathname === "/") return html(quickPage());
    if (url.pathname === "/fixture-confirm" && request.method === "POST") {
      writeFileSync(completed, "confirmed");
      return new Response(null, { status: 204 });
    }
    if (url.pathname === "/user_downloads/2" && existsSync(completed)) {
      return new Response(readFileSync(path.join(path.dirname(profile), "quick-orders.xlsx")), {
        headers: {
          "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          "Content-Disposition": `attachment; filename="orders.xlsx"; filename*=UTF-8''${encodeURIComponent(report)}`,
        },
      });
    }
    return new Response(null, { status: 404 });
  });
});

require("./main.cjs").start();
