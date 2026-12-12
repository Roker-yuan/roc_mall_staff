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
      return new Response(`报表类型,开始日期,结束日期,金额\n${url.searchParams.get('kind')},${url.searchParams.get('start')},${url.searchParams.get('end')},15.25\n`, {
        headers: { 'content-type': 'text/csv; charset=utf-8', 'content-disposition': 'attachment; filename="report.csv"' },
      });
    }
    const kind = reportRoutes.get(url.href);
    if (kind) {
      return html(`<label>开始日期<input type="date" aria-label="开始日期"></label>
        <label>结束日期<input type="date" aria-label="结束日期"></label>
        <button id="query">查询</button><button id="export" disabled>批量导出</button>
        <table id="tasks"><tr><td>2026-12-04 2026-12-04 历史报表</td><td><a download href="/fixture/report.csv?kind=WRONG">下载</a></td></tr></table>
        <script>
        const inputs = [...document.querySelectorAll('input')];
        let chosen;
        document.querySelector('#query').onclick = () => {
          if (inputs.some(n => !n.value)) throw Error('Dates required');
          chosen = inputs.map(n => n.value);
          document.querySelector('#export').disabled = false;
        };
        document.querySelector('#export').onclick = () => {
          if (!chosen || inputs.some((n,i) => n.value !== chosen[i])) throw Error('Query first');
          const dialog = document.createElement('div'); dialog.role = 'dialog';
          dialog.innerHTML = '<label><input type="radio" name="format" value="reconciliation">对账报表</label><button>确认导出</button>';
          document.body.append(dialog);
          dialog.querySelector('button').onclick = () => {
            if ('${kind}' === 'orders' && !dialog.querySelector('input').checked) throw Error('Wrong report format');
            if (sessionStorage.getItem('submitted-${kind}')) throw Error('Duplicate export');
            sessionStorage.setItem('submitted-${kind}', 'yes'); dialog.remove();
            const row = document.createElement('tr'); row.innerHTML = '<td>' + chosen.join(' 至 ') + ' 生成中</td>';
            document.querySelector('#tasks').append(row);
            // A verification interruption must resume the same generated task.
            const verification = document.createElement('form'); verification.textContent = '安全验证'; document.body.append(verification);
            setTimeout(() => { verification.remove();
              row.innerHTML = '<td>' + chosen.join(' 至 ') + ' 本次报表 已完成</td><td><a download href="/fixture/report.csv?kind=${kind}&start=' + chosen[0] + '&end=' + chosen[1] + '">下载</a></td>';
            }, 1000);
          };
        };
        </script>`);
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
