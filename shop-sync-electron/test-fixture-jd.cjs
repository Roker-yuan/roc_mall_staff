const { app, session } = require('electron');
const { appendFileSync } = require('node:fs');
const path = require('node:path');
const config = require('./jd.example.json');

const merchant = config.origin;
const passport = 'https://passport.shop.jd.com';
const security = 'https://aq.jd.com';
const home = `${merchant}/jdm/home`;
const profilePath = process.env.STAFFDECK_SHOP_PROFILE;
const html = (body) => new Response(`<!doctype html><meta charset="utf-8">${body}`, {
  headers: { 'content-type': 'text/html; charset=utf-8' },
});
const navigate = (url) => html(`<script>setTimeout(() => location.href = ${JSON.stringify(url)}, 550);</script>`);

app.whenReady().then(() => {
  const browser = session.fromPartition('persist:jd');
  browser.protocol.handle('https', async (request) => {
    const url = new URL(request.url);
    if (url.origin === passport) return navigate(`${security}/fixture-verification`);
    if (url.origin === security) {
      appendFileSync(path.join(profilePath, 'fixture-security.visits'), '1');
      await browser.cookies.set({ url: merchant, name: 'fixture-signed-in', value: 'yes', secure: true });
      return navigate(home);
    }
    if (url.origin !== merchant) return new Response(null, { status: 404 });
    const signedIn = (await browser.cookies.get({ url: merchant, name: 'fixture-signed-in' })).length > 0;
    if (!signedIn) return Response.redirect(`${passport}/login/index.action/jdm`);
    return html(`<div id="jdb-shop-portal"><header class="header"><span>京东测试店</span><span>测试账号</span></header></div>
      <script>window.__jdm_portal_250330_1743178691002_promise_api_accountInfo = Promise.resolve({
        pin: '测试账号', currentBelongType: 2,
        belongVos: [{ belongType: 2, belongBizId: '42', belongName: '京东测试店' }]
      });</script>`);
  });
});
require('./main.cjs').start();
