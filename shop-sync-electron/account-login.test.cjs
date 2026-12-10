const test = require('node:test');
const assert = require('node:assert/strict');
const { createAccountLogin } = require('./account-login.cjs');

test('uses WebFrameMain executeJavaScript and submits only once', async () => {
  const events = [];
  const scripts = [];
  const frame = {
    url: 'https://havanalogin.taobao.com/mini_login.htm',
    async executeJavaScript(code) {
      scripts.push(code);
      return scripts.length === 1 ? 'submitted' : true;
    },
  };
  const login = createAccountLogin({ credentials: { username: 'fixture', password: 'Fixture123' } },
    async stage => events.push(stage));
  const contents = { mainFrame: { framesInSubtree: [frame] } };
  assert.equal(await login(contents), true);
  assert.equal(await login(contents), true);
  assert.deepEqual(events, ['password_submitted', 'waiting_verification']);
  assert.equal(scripts.filter(code => code.includes('Fixture123')).length, 1);
});

test('does not send credentials to unrelated frame origins', async () => {
  const frame = { url: 'https://example.com', executeJavaScript() { assert.fail('Unexpected credential submission'); } };
  const login = createAccountLogin({ credentials: { username: 'fixture', password: 'Fixture123' } }, async () => {});
  await login({ mainFrame: { framesInSubtree: [frame] } });
});

test('keeps scan login available when no credentials were saved', async () => {
  const login = createAccountLogin({}, async () => {});
  assert.equal(await login({}), false);
});

test('tolerates a login frame being replaced during navigation', async () => {
  const frame = { url: 'https://passport.jd.com', async executeJavaScript() { throw new Error('frame detached'); } };
  const login = createAccountLogin({ credentials: { username: 'fixture', password: 'Fixture123' } }, async () => {});
  assert.equal(await login({ mainFrame: { framesInSubtree: [frame] } }), true);
});
