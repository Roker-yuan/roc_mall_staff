const { app, session } = require('electron');
const { origin, shopLinkPath, shopPath, reports } = require('./pinduoduo.example.json');
const fundsPath = '/fixture/funds';
const promotionOrigin = reports.pinduoduo_promotion.origin;
const reportRoutes = new Map([...Object.entries(reports).filter(([, report]) => report.path)
  .map(([kind, report]) => [new URL(report.path, report.origin ?? origin).href, kind]),
  [new URL(fundsPath, origin).href, 'pinduoduo_funds']]);

const html = (body) => new Response(`<!doctype html><meta charset="utf-8">${body}`, {
  headers: { 'content-type': 'text/html; charset=utf-8' },
});

app.whenReady().then(() => {
  const browser = session.fromPartition('persist:pinduoduo');
  browser.protocol.handle('https', async (request) => {
    const url = new URL(request.url);
    if (![origin, promotionOrigin].includes(url.origin)) return new Response(null, { status: 404 });
    if (url.pathname === '/login/') {
      await browser.cookies.set({
        url: origin, name: 'fixture-signed-in', value: 'yes', secure: true,
      });
      return html('<script>setTimeout(() => location.href = "/", 550)</script>');
    }
    const signedIn = await browser.cookies.get({ url: origin, name: 'fixture-signed-in' });
    if (!signedIn.length) return Response.redirect(`${origin}/login/`);
    if (url.pathname === '/fixture/report.csv') {
      return new Response(`报表类型,金额\n${url.searchParams.get('kind')},15.25\n`, {
        headers: { 'content-type': 'text/csv; charset=utf-8', 'content-disposition': 'attachment; filename="report.csv"' },
      });
    }
    const kind = reportRoutes.get(url.href);
    if (kind) {
      return html(`<a id="report" href="/fixture/report.csv?kind=${kind}" download>下载</a>
        <script>setTimeout(() => document.getElementById('report').click(), 850)</script>`);
    }
    if (url.pathname === shopLinkPath) return Response.redirect(`${origin}${shopPath}`);
    if (url.pathname === shopPath) {
      return html(`<nav><a href="${fundsPath}">对账中心</a></nav>
        <div><span>店铺名称</span><div><span>拼多多测试店</span><a href="#">复制</a></div></div>
        <div><span>开店时间</span><span>2024-10-14</span></div>`);
    }
    return html(`<nav><a href="${shopLinkPath}">店铺信息</a></nav>`);
  });
});
require('./main.cjs').start();
