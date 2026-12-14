import { useEffect, useState, type FormEvent } from 'react';
import { Monitor, RefreshCw } from 'lucide-react';
import SubscriptionActivity from './SubscriptionActivity';
import SubscriptionBilling from './SubscriptionBilling';
import { api } from '@/api/client';
import { getEnterpriseAuthSession } from '@/auth';
import { Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, Input } from '@/components/ui';

const plans = { FREE: '免费版', PRO: '专业版', TEAM: '团队版', TRIAL: '团队版试用', ENTERPRISE: '企业版' };
const resources = { shops: '店铺', employees: '数字员工', members: '成员', scheduled_tasks: '定时任务', custom_skills: '自定义技能', devices: '设备' };
type Subscription = {
  state: 'disabled' | 'unbound' | 'active' | 'invalid';
  plan?: keyof typeof plans;
  cloud_tenant_id?: string;
  device_name?: string;
  device_id?: string;
  limits?: Record<string, number>;
  allocated?: Record<string, number>;
  usage?: Record<string, number>;
  offline_until?: number;
  expires_at?: number;
  message?: string;
};
type Captcha = { isEnabled: boolean; uuid: string; img: string };
type Device = { id: string; name: string; offlineUntil: string };
const formatTime = (time: number) => new Date(time * 1000).toLocaleString('zh-CN', { hour12: false });

function deadlineNotice(info: Subscription) {
  if (!info.offline_until) return null;
  const now = Date.now() / 1000;
  const day = 86400;
  if (info.offline_until <= now) return '本机授权已到期，请联网续签。';
  if (info.offline_until - now < day && info.offline_until !== info.expires_at) {
    return '本机离线授权剩余不足 24 小时，请联网续签。';
  }
  if (!info.expires_at || info.expires_at - now > 7 * day) return null;
  const days = Math.ceil((info.expires_at - now) / day);
  const remaining = days === 1 ? '不足 24 小时' : '约 ' + days + ' 天';
  return (info.plan === 'TRIAL' ? '试用' : '订阅') + '剩余' + remaining + '。到期后将转为免费版，超出额度的定时任务会暂停，历史记录仍可查看。';
}

export default function SubscriptionSettings() {
  const user = getEnterpriseAuthSession()?.user;
  const tenant = user?.role === 'admin' ? user.tenant_id : '';
  const path = (suffix = '') => `/api/enterprise/subscription${suffix}?tenant_id=${encodeURIComponent(tenant)}`;
  const [info, setInfo] = useState<Subscription>();
  const [captcha, setCaptcha] = useState<Captcha>();
  const [devices, setDevices] = useState<Device[]>();
  const [confirm, setConfirm] = useState('');
  const [open, setOpen] = useState(false);
  const [billing, setBilling] = useState(false);
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!tenant) return;
    let active = true;
    api.get<Subscription>(path()).then(data => { if (active) setInfo(data); })
      .catch(() => { if (active) setError('无法读取企业订阅，请重新打开设置。'); });
    return () => { active = false; };
  }, [tenant]);

  useEffect(() => {
    if (!tenant || !info?.device_id || busy || editing || open || billing) return;
    let active = true;
    const sync = () => {
      if (document.visibilityState === 'hidden') return;
      api.get<Subscription>(path()).then(next => { if (active) setInfo(next); }).catch(() => {});
    };
    const timer = window.setInterval(sync, 60000);
    window.addEventListener('focus', sync);
    return () => {
      active = false;
      window.clearInterval(timer);
      window.removeEventListener('focus', sync);
    };
  }, [tenant, info?.device_id, busy, editing, open, billing]);

  async function run(action: () => Promise<void>) {
    setError('');
    setNotice('');
    setBusy(true);
    try { await action(); }
    catch (err) { setError(err instanceof Error ? err.message : '操作失败，请稍后重试'); }
    finally { setBusy(false); }
  }

  async function reloadCaptcha() {
    setCaptcha(undefined);
    setCaptcha(await api.get<Captcha>(path('/captcha')));
  }

  function allocate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const requested = Object.fromEntries(Array.from(new FormData(event.currentTarget), ([key, value]) => [key, Number(value)]));
    void run(async () => {
      const next = await api.put<Subscription>(path('/allocation'), requested);
      setInfo(next);
      setEditing(false);
      const partial = Object.keys(requested).some(key => next.allocated?.[key] !== requested[key]);
      setNotice(partial ? '部分额度已由其他设备占用，已按剩余额度分配。' : '本机额度已更新。');
    });
  }

  function activate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    void run(async () => {
      try {
        setInfo(await api.post<Subscription>(path('/activate'), { ...values, uuid: captcha?.uuid || '' }));
        setDevices(undefined);
        setOpen(false);
      } catch (err) {
        form.querySelectorAll('input[type=password], input[name=captcha]').forEach(input => { (input as HTMLInputElement).value = ''; });
        await reloadCaptcha();
        throw err;
      }
    });
  }

  if (!tenant || info?.state === 'disabled' || (!info && !error)) return null;
  const warning = info && deadlineNotice(info);
  return <section aria-labelledby="subscription-heading" className="mt-6 rounded-xl border border-[#e6ebee] bg-white px-5 py-5 sm:px-7">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 id="subscription-heading" className="font-semibold text-[#1c3039]">企业订阅
        {info?.plan && <span className="ml-3 text-sm text-teal-700">{plans[info.plan]}</span>}
      </h2>
      <div className="flex flex-wrap gap-2">
        {info?.allocated && <Button size="sm" variant="outline" disabled={busy} onClick={() => setEditing(!editing)}>
          {editing ? '取消调整' : '调整本机额度'}
        </Button>}
        {info?.device_id && <>
          <Button size="sm" disabled={busy} onClick={() => setBilling(true)}>购买与订单</Button>
          <Button variant="ghost" size="sm" disabled={busy} onClick={() => void run(async () => {
            setInfo(await api.post<Subscription>(path('/renew')));
          })}><RefreshCw className="size-3.5" />续签授权</Button>
          <Button variant="outline" size="sm" disabled={busy} onClick={() => void run(async () => {
            setConfirm('');
            setDevices(devices ? undefined : await api.get<Device[]>(path('/devices')));
          })}>{devices ? '收起设备' : '管理设备'}</Button>
        </>}
        {info && <Button size="sm" variant={info.device_id ? 'ghost' : 'default'} disabled={busy} onClick={() => {
          setOpen(true);
          void run(reloadCaptcha);
        }}>{info.device_id ? '重新登录' : '激活本机'}</Button>}
      </div>
    </div>
    {info?.state === 'unbound' && <p className="mt-2 text-sm text-[#687985]">用企业管理员账号激活本机。符合试用条件的企业首次成功完成采集或定时任务后，可试用团队版 14 天。</p>}
    {warning && <p role="status" className="mt-3 text-sm text-amber-800">{warning}</p>}
    {info?.message && <p className="mt-3 text-sm text-amber-800">{info.message}</p>}
    {info?.device_id && <p className="mt-3 flex flex-wrap items-center gap-x-2 text-sm text-[#526775]">
      <Monitor className="size-4" />{info.device_name}<span>企业编号 {info.cloud_tenant_id}</span>
    </p>}
    {info?.limits && <dl className="my-4 grid grid-cols-2 gap-y-3 border-y border-[#edf1f3] py-4 text-sm sm:grid-cols-3 xl:grid-cols-6">
      {Object.entries(resources).map(([key, label]) => <div key={key}>
        <dt className="text-xs text-[#687985]">{label}上限</dt>
        <dd className="mt-1 font-medium tabular-nums text-[#1c3039]">{info.limits?.[key] ?? 0}</dd>
        {key !== 'devices' && info.allocated && <dd className={`mt-1 text-xs tabular-nums ${(info.usage?.[key] ?? 0) > info.allocated[key] ? 'text-amber-800' : 'text-[#526775]'}`}>
          本机已用 {info.usage?.[key] ?? 0} / {info.allocated[key] ?? 0}
        </dd>}
      </div>)}
    </dl>}
    {editing && info?.allocated && <form onSubmit={allocate} className="mb-4 space-y-3">
      <p className="text-sm text-[#526775]">输入本机需要的额度。其他设备可使用剩余额度。调低额度后，超出的定时任务将暂停，历史记录会保留。</p>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
        {Object.entries(resources).filter(([key]) => key !== 'devices').map(([key, label]) =>
          <label key={key} className="text-sm">{label}
            <Input name={key} required type="number" min={0} max={info.limits?.[key]} defaultValue={info.allocated?.[key] ?? 0} />
          </label>)}
      </div>
      <Button size="sm" type="submit" disabled={busy}>保存分配</Button>
    </form>}
    {notice && <p className="mb-3 text-sm text-teal-800" role="status">{notice}</p>}
    {info?.offline_until && <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs text-[#526775]">
      {!!info.expires_at && <span>订阅到期 {formatTime(info.expires_at)}</span>}
      <span>本机可离线使用至 {formatTime(info.offline_until)}</span>
    </div>}
    {info?.device_id && <SubscriptionActivity tenant={tenant} />}
    {devices && <ul className="mt-4 divide-y border-t">
      {devices.map(device => <li key={device.id} className="flex flex-wrap items-center justify-between gap-2 py-3 text-sm">
        <div>{device.name}{device.id === info?.device_id && '（本机）'}
          <p className="text-xs text-[#687985]">离线截止 {new Date(device.offlineUntil).toLocaleString('zh-CN')}</p>
        </div>
        {confirm === device.id ? <div className="flex items-center gap-2">
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => setConfirm('')}>取消</Button>
          <Button size="sm" variant="destructive" disabled={busy} onClick={() => void run(async () => {
            const next = await api.delete<Subscription>(path('/devices/' + device.id));
            setInfo(next);
            setEditing(false);
            setDevices(next.device_id ? devices.filter(d => d.id !== device.id) : undefined);
            setConfirm('');
          })}>确认解绑</Button>
        </div> : <Button size="sm" variant="outline" disabled={busy} onClick={() => setConfirm(device.id)}>解绑</Button>}
      </li>)}
    </ul>}
    {busy && !open && <p role="status" className="mt-3 text-xs">正在连接云端…</p>}
    {error && !open && <p role="alert" className="mt-3 text-sm text-destructive">{error}</p>}
    {billing && <SubscriptionBilling tenant={tenant} plan={info?.plan} onClose={() => setBilling(false)}
      onPaid={async updated => {
        setInfo(updated ? await api.get<Subscription>(path()) : await api.post<Subscription>(path('/renew')));
      }} />}
    <Dialog open={open} onOpenChange={value => { if (!busy) { setOpen(value); setError(''); } }}>
      <DialogContent>
        <DialogHeader><DialogTitle>登录企业并激活本机</DialogTitle>
          <DialogDescription>请使用云端企业管理员账号。管理员密码不会保存在本机。</DialogDescription>
        </DialogHeader>
        <form onSubmit={activate} className="grid gap-4 text-sm">
          <label>企业编号<Input name="cloud_tenant_id" required readOnly={!!info?.cloud_tenant_id} defaultValue={info?.cloud_tenant_id} inputMode="numeric" pattern="[1-9][0-9]{0,18}" /></label>
          <label>设备名称<Input name="device_name" required defaultValue={info?.device_name} maxLength={80} placeholder="例如，运营部工作电脑" /></label>
          <label>管理员账号<Input name="username" required autoComplete="username" /></label>
          <label>密码<Input name="password" type="password" required autoComplete="current-password" /></label>
          {captcha?.isEnabled && <div className="flex items-end gap-3">
            <label>验证码<Input required name="captcha" autoComplete="off" /></label>
            <button type="button" aria-label="更换验证码" disabled={busy} onClick={() => void run(reloadCaptcha)}><img src={captcha.img} alt="图形验证码" /></button>
          </div>}
          {error && <p role="alert" className="text-destructive">{error}</p>}
          {!captcha && !busy && <Button type="button" variant="outline" onClick={() => void run(reloadCaptcha)}>重新获取验证码</Button>}
          <Button type="submit" disabled={busy || !captcha}>{busy ? '正在连接云端…' : '登录并激活'}</Button>
        </form>
      </DialogContent>
    </Dialog>
  </section>;
}
