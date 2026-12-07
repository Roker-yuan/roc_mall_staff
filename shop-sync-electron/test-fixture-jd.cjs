const { app, session } = require('electron');
const { appendFileSync } = require('node:fs');
const path = require('node:path');
const config = require('./jd.example.json');
const { orderExportPath } = require('./jd-orders.cjs');

const merchant = config.origin;
const passport = 'https://passport.shop.jd.com';
const security = 'https://aq.jd.com';
const shangzhi = 'https://jdsz.jd.com';
const storage = 'https://storage.jd.com';
const orderEndpoint = 'https://export.shop.jd.com/exportCenter/export.action';
const home = `${merchant}/jdm/home`;
const profilePath = process.env.STAFFDECK_SHOP_PROFILE;
const shopName = '京东自营业务测试店';
const yesterday = new Date(Date.now() + 8 * 3_600_000 - 86_400_000).toISOString().slice(0, 10);
const reportName = `52_商品明细_离线_不包括对比时间_汇总下载_${yesterday}_${yesterday}`;
const shangzhiHeader = `<header class="page-top-header-right"><div class="shop-name"><div class="user-name">${shopName}</div></div></header>`;
const portal = `<div id="jdb-shop-portal"><header class="header"><span>测试账号</span>
  <span class="shop-menu-accountV1__right-account-top-name" title="${shopName}">京东自营业务测试…</span>
  </header></div>
  <script>window.__jdm_portal_260907_1788763850333_promise_api_accountInfo = Promise.resolve({
    pin: '测试账号', currentBelongType: 2, venderId: '52',
    belongVos: [{ belongType: 2, belongBizId: '42', venderId: '52' }]
  });</script>`;
const html = (body) => new Response(`<!doctype html><meta charset="utf-8">${body}`, {
  headers: { 'content-type': 'text/html; charset=utf-8' },
});
app.whenReady().then(() => {
  const browser = session.fromPartition('persist:jd');
  let created;
  let createdOrder;
  const localTimestamp = (value) => new Date(value + 8 * 3_600_000).toISOString().slice(0, 19).replace('T', ' ');
  browser.protocol.handle('https', async (request) => {
    const url = new URL(request.url);
    if (url.origin + url.pathname === orderEndpoint) {
      return new Response((url.searchParams.has('old') ? '旧订单号' : '订单号') + ',实付金额\n101,23\n', {
        headers: { 'content-type': 'text/csv; charset=utf-8', 'content-disposition': 'attachment; filename="orders.csv"' },
      });
    }
    if (url.origin === storage && /^\/fixture-(SKU|SPU|old)\.csv$/.test(url.pathname)) {
      const dimension = url.pathname.slice(9, -4);
      return new Response(dimension + ',成交金额\n101,23\n', { headers: {
        'content-type': 'text/csv; charset=utf-8', 'content-disposition': 'attachment; filename="fixture-report.csv"',
      } });
    }
    if (url.origin === shangzhi) {
      if (/^\/fixture-create\/(SKU|SPU)$/.test(url.pathname)) {
        created = { time: Date.now(), dimension: url.pathname.split('/').at(-1) };
        return new Response(null, { status: 204 });
      }
      if (url.pathname.endsWith('/download-center.html')) {
        const download = (time, dimension) => `<tr><td>${reportName}</td><td>商品明细</td><td>${time}</td><td>已生成</td>
          <td><button onclick="window.open('${storage}/fixture-${dimension}.csv')">下载</button></td></tr>`;
        return html(`${shangzhiHeader}<h1>下载列表</h1><table><tbody>${download(localTimestamp(0), 'old')}${created ? download(localTimestamp(created.time), created.dimension) : ''}</tbody></table>`);
      }
      return html(`${shangzhiHeader}<ul class="jmt-combo-date-picker-list-wrap">
        <li onclick="this.classList.add('jmt-combo-date-picker-list-tag-select')">昨天</li></ul>
        <p>当前: ${yesterday}</p>${['SKU', 'SPU'].map((value) => `<div class="jd-tabs-tab"><button class="jd-tabs-tab-btn"
          onclick="document.querySelector('.jd-tabs-tab-active')?.classList.remove('jd-tabs-tab-active'); this.parentElement.classList.add('jd-tabs-tab-active')">${value}</button></div>`).join('')}
        <button onclick="document.querySelector('.jd-modal').hidden=false">下载数据</button>
        <section class="jd-modal jd-modal-wrap" hidden><h2 class="jd-modal-title">下载数据</h2><label><input type="radio" name="mode" checked>汇总下载</label>
          <label><input type="radio" name="range" checked>不包含对比时间</label>
          <div class="jd-modal-footer"><button onclick="fetch('/fixture-create/' + document.querySelector('.jd-tabs-tab-active').innerText.trim()).then(() => document.querySelector('output').textContent = '下载任务【${reportName}】已创建成功')">确定</button></div>
        </section><output></output>`);
    }
    if (url.origin === passport) return html(`<script>
      addEventListener('message', (event) => {
        if (event.origin === '${security}' && event.data === 'verified') location.href = '${home}';
      });
      setTimeout(() => window.open('${security}/fixture-verification'), 550);
    </script>`);
    if (url.origin === security) {
      if (url.pathname === '/fixture-verification') return Response.redirect(`${security}/fixture-verified`);
      appendFileSync(path.join(profilePath, 'fixture-security.visits'), '1');
      await browser.cookies.set({ url: merchant, name: 'fixture-signed-in', value: 'yes', secure: true,
        expirationDate: Math.floor(Date.now() / 1000) + 3600 });
      return html(`<script>window.opener?.postMessage('verified', '${passport}');</script>`);
    }
    if (url.origin !== merchant) return new Response(null, { status: 404 });
    const signedIn = (await browser.cookies.get({ url: merchant, name: 'fixture-signed-in' })).length > 0;
    if (!signedIn) return Response.redirect(`${passport}/login/index.action/jdm`);
    if (url.pathname === '/fixture-order-creation') {
      createdOrder = Date.now();
      return new Response(null, { status: 204 });
    }
    if (url.pathname === orderExportPath) {
      const [year, month, day] = yesterday.split('-').map(Number);
      const orderType = '订单 / 订单明细信息【加密】';
      const inputs = ['开始日期', '开始时间', '结束日期', '结束时间'];
      const columns = ['taskTypeName', 'taskData', 'exportPin', 'createDate', 'taskStatus'];
      const ids = createdOrder ? ['old', 'new'] : ['old'];
      const conditions = `订单时间：${yesterday} 00:00:00 - ${yesterday} 23:59:59 不含收货人信息`;
      const row = (id) => {
        const cells = ['订单明细信息', conditions, '测试账号', localTimestamp(id === 'old' ? 0 : createdOrder), '成功'];
        return `<div class="ag-row" row-id="${id}">${columns.map((col, index) => `<div class="ag-cell" col-id="${col}">${cells[index]}</div>` ).join('')}</div>`;
      };
      return html(`${portal}<main class="export-list-page">
        <button onclick="location.reload()">查询</button>
        <button onclick="document.querySelector('.el-dialog').hidden=false">新建导出任务</button>
        <div class="el-table-ag">
          ${['导出类型', '导出条件', '创建者', '任务提交时间', '状态', '操作'].map((label) => `<span class="ag-header-cell-text">${label}</span>` ).join('')}
          <div class="ag-center-cols-container">${ids.map(row).join('')}</div>
          <div class="ag-pinned-right-cols-container">
            ${ids.map((id) => `<div class="ag-row" row-id="${id}"><button onclick="window.open('${orderEndpoint}${id === 'old' ? '?old' : ''}')">下载文件</button></div>` ).join('')}
          </div>
        </div>
        <section class="el-dialog" hidden>
          <div class="el-form-item"><span class="el-form-item__label">导出类型：</span>
            <input id="export-type" readonly onclick="document.querySelector('.el-select-dropdown__item').hidden=false">
            <div class="el-select-dropdown__item" hidden onclick="document.getElementById('export-type').value=this.innerText;this.hidden=true">${orderType}</div>
          </div>
          <div class="el-form-item"><span class="el-form-item__label">下单时间：</span>
            <input id="start" class="el-range-input" onfocus="document.querySelector('.el-date-range-picker').hidden=false">
            <input id="end" class="el-range-input">
          </div>
          <div class="el-form-item"><span class="el-form-item__label">订单状态：</span><label>全部<input type="checkbox"></label></div>
          <div class="el-form-item"><span class="el-form-item__label">敏感信息：</span>
            <label>无需导出收货人信息<input id="private-option" name="private" type="radio"></label>
            <label>导出收货人信息<input name="private" type="radio" checked></label>
          </div>
          <button onclick="fetch('/fixture-order-creation').then(() => {document.querySelector('.el-dialog').hidden=true;location.reload()})">确 认</button>
        </section>
        <section class="el-date-range-picker" hidden>
          ${inputs.map((label) => `<input placeholder="${label}">` ).join('')}
          <div class="el-date-range-picker__content"><div class="el-date-range-picker__header">${year} 年 ${month} 月</div>
            <table><tr><td class="available"><span class="el-date-table-cell" onclick="setDate()">${day}</span></td></tr></table>
          </div>
          <button onclick="document.getElementById('start').value='${yesterday} 00:00:00';document.getElementById('end').value='${yesterday} 23:59:59';this.parentElement.hidden=true">确定</button>
        </section>
        <script>
          let clicks = 0;
          function setDate() {
            if (++clicks < 2) return;
            const values = ['${yesterday}', '00:00:00', '${yesterday}', '23:59:59'];
            document.querySelectorAll('.el-date-range-picker input').forEach((el, i) => el.value = values[i]);
          }
        </script>
      </main>`);
    }
    return html(portal);
  });
});
require('./main.cjs').start();
