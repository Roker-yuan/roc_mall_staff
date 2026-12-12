import { useState } from 'react';

import { api, TENANT_ID } from '../api/client';
import { setEnterpriseAuthSession, type EnterpriseAuthSession } from '../auth';
import BrandLogo from '../components/BrandLogo';
import { PRODUCT_NAME, PRODUCT_SUBTITLE } from '../brand';
import loginVisual from '../assets/zheron/login-visual.png';
import IconFieldEye from '../assets/icons/field-eye.svg?react';
import IconFieldEyeOn from '../assets/icons/field-eye-on.svg?react';

export type LoginPageProps = {
  onLogin: (session: EnterpriseAuthSession) => void;
};

export default function LoginPage({ onLogin }: LoginPageProps) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [usernameError, setUsernameError] = useState('');
  const [passwordError, setPasswordError] = useState('');
  const [loading, setLoading] = useState(false);

  async function login() {
    if (loading) return;
    const trimmedUsername = username.trim();
    const trimmedPassword = password.trim();
    setUsernameError(trimmedUsername ? '' : '请输入账号');
    setPasswordError(trimmedPassword ? '' : '请输入密码');
    if (!trimmedUsername || !trimmedPassword) return;

    setLoading(true);
    try {
      const session = await api.post<EnterpriseAuthSession>('/api/auth/login', {
        tenant_id: TENANT_ID,
        username: trimmedUsername,
        password: trimmedPassword,
      });
      setEnterpriseAuthSession(session);
      onLogin(session);
    } catch (error) {
      const messageText = error instanceof Error ? error.message : '登录失败';
      setUsernameError('账号输入错误');
      setPasswordError(messageText || '密码输入错误');
    } finally {
      setLoading(false);
    }
  }


  const inputClass = 'h-12 w-full rounded-xl border border-[#dce3ef] bg-white px-4 text-sm text-[#182338] outline-none transition-colors placeholder:text-[#95a0b1] focus:border-[#2464eb] focus:ring-3 focus:ring-[#2464eb]/10 disabled:opacity-60';
  const error = passwordError || usernameError;

  return (
    <div className="flex min-h-dvh flex-col bg-white text-[#182338]">
      <header className="flex h-20 shrink-0 items-center px-6 sm:px-10 lg:px-12">
        <BrandLogo markSize={36} />
      </header>
      <main className="mx-auto grid w-full max-w-[1440px] flex-1 items-center gap-10 px-6 pb-10 sm:px-10 lg:grid-cols-[1.25fr_1fr] lg:gap-16 lg:px-12">
        <div aria-hidden="true" className="hidden h-[min(76dvh,740px)] min-h-[420px] items-center justify-center overflow-hidden rounded-[28px] bg-[#f2f6fd] lg:flex">
          <img src={loginVisual} alt="" className="h-full w-full object-contain mix-blend-multiply" draggable={false} />
        </div>
        <section aria-labelledby="login-heading" className="mx-auto w-full max-w-[360px] py-8 lg:py-12">
          <h1 id="login-heading" className="text-[38px] font-semibold leading-tight tracking-[-1.2px] text-[#153c3b]">{PRODUCT_NAME}</h1>
          <p className="mt-3 text-base text-[#6f7d93]">{PRODUCT_SUBTITLE}</p>
          <form className="mt-10 space-y-6" onSubmit={event => { event.preventDefault(); void login(); }}>
            <div className="space-y-2">
              <label htmlFor="login-account" className="block text-sm font-medium">账号</label>
              <input id="login-account" value={username} autoComplete="username" placeholder="请输入账号"
                disabled={loading} aria-invalid={Boolean(usernameError)} aria-describedby={error ? 'login-error' : undefined}
                onChange={event => { setUsername(event.target.value); setUsernameError(''); setPasswordError(''); }}
                className={inputClass} />
            </div>
            <div className="space-y-2">
              <label htmlFor="login-password" className="block text-sm font-medium">密码</label>
              <div className="relative">
                <input id="login-password" value={password} type={showPassword ? 'text' : 'password'} autoComplete="current-password"
                  placeholder="请输入密码" disabled={loading} aria-invalid={Boolean(passwordError)} aria-describedby={error ? 'login-error' : undefined}
                  onChange={event => { setPassword(event.target.value); setUsernameError(''); setPasswordError(''); }}
                  className={inputClass + ' pr-12'} />
                <button type="button" aria-label={showPassword ? '隐藏密码' : '显示密码'} onClick={() => setShowPassword(value => !value)}
                  className="absolute inset-y-0 right-0 flex w-12 items-center justify-center rounded-r-xl text-[#8290a5] hover:text-[#2464eb] focus-visible:outline-2 focus-visible:outline-[#2464eb]">
                  {showPassword ? <IconFieldEyeOn className="size-[18px]" /> : <IconFieldEye className="size-[18px]" />}
                </button>
              </div>
            </div>
            {error && <p id="login-error" role="alert" className="text-sm text-[#ce3e46]">{error}</p>}
            <button type="submit" disabled={loading}
              className="flex h-12 w-full items-center justify-center rounded-xl bg-[#2464eb] text-sm font-medium text-white transition-colors hover:bg-[#1954d1] focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#2464eb] disabled:cursor-wait disabled:opacity-60">
              {loading ? '登录中…' : '登录'}
            </button>
          </form>
        </section>
      </main>
    </div>
  );
}
