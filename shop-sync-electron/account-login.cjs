
function createAccountLogin(request, progress) {
  const attempted = new Set();
  return async (contents) => {
    if (!request.credentials?.username || !request.credentials?.password) return false;
    for (const frame of contents.mainFrame.framesInSubtree) {
      let host;
      try { host = new URL(frame.url).hostname; } catch { continue; }
      if (!/(^|\.)(taobao.com|tmall.com|jinritemai.com|douyin.com|jd.com|pinduoduo.com)$/.test(host)) continue;
      if (attempted.has(frame)) {
        const verification = await frame.executeJavaScriptInIsolatedWorld(1001, [{
          code: "!![...document.querySelectorAll('input')].find(e => e.getClientRects().length && /验证码/.test(e.placeholder))",
        }]).catch(() => false);
        if (verification) await progress('waiting_verification');
        continue;
      }
      const result = await frame.executeJavaScriptInIsolatedWorld(1001, [{
        code: '(' + fillAccount.toString() + ')(' + JSON.stringify(request.credentials) + ')',
      }]).catch(() => 'unavailable');
      if (result === 'submitted' || result === 'verification') attempted.add(frame);
      if (result === 'verification') await progress('waiting_verification');
      if (result === 'submitted') await progress('password_submitted');
    }
    return true;
  };
}
function fillAccount(credentials) {
  const visible = e => !!(e.getClientRects().length && !e.disabled);
  const inputs = [...document.querySelectorAll('input')].filter(visible);
  const passwords = inputs.filter(e => e.type === 'password');
  if (passwords.length !== 1) {
    const toggle = [...document.querySelectorAll('button,a,[role=tab],span')].find(e => visible(e) && /^(密码登录|账号密码登录|账户登录)$/.test(e.textContent.trim()));
    toggle?.click();
    return 'unavailable';
  }
  const accounts = inputs.filter(e => e !== passwords[0] && ['text','tel','email'].includes(e.type) && !/验证码|搜索/.test(e.placeholder));
  if (accounts.length !== 1) return 'unavailable';
  const set = (el, value) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, value);
    el.dispatchEvent(new Event('input', {bubbles:true}));
    el.dispatchEvent(new Event('change', {bubbles:true}));
  };
  set(accounts[0], credentials.username);
  set(passwords[0], credentials.password);
  if (inputs.some(e => /验证码/.test(e.placeholder))) return 'verification';
  const submit = [...document.querySelectorAll('button,input[type=submit],[role=button]')].filter(e => visible(e) && /^(立即登录|登\s*录)$/.test((e.textContent || e.value || '').trim()));
  if (submit.length !== 1) return 'unavailable';
  submit[0].click();
  return 'submitted';
}
module.exports = { createAccountLogin };
