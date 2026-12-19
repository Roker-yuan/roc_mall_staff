import { useEffect, useState, type FormEvent } from 'react';
import { Monitor, RefreshCw } from 'lucide-react';
import SubscriptionActivity from './SubscriptionActivity';
import SubscriptionBilling from './SubscriptionBilling';
import { api } from '@/api/client';
import { getEnterpriseAuthSession } from '@/auth';
import { Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, Input } from '@/components/ui';
import MembershipOverview from './MembershipOverview';
import { plans, type Subscription } from '@/lib/subscription';

const resources = { shops: '店铺', employees: '数字员工', members: '成员', scheduled_tasks: '定时任务', custom_skills: '自定义技能', devices: '设备' };
type Captcha = { isEnabled: boolean; uuid: string; img: string };
type Device = { id: string; name: string; offlineUntil: string };
const formatTime = (time: number) => new Date(time * 1000).toLocaleString('zh-CN', { hour12: false });

function quotaNotices(info: Subscription) {
  const { usage, allocated, limits } = info;
  if (!usage || !allocated || !limits) return [];
  const local: string[] = [];
  const plan: string[] = [];
  for (const [key, label] of Object.entries(resources)) {
    if (key === 'devices' || usage[key] == null || allocated[key] == null || limits[key] == null) continue;
    const excess = usage[key] - allocated[key];
    if (excess <= 0) continue;
    const group = usage[key] > limits[key] ? plan : local;
    group.push(`${label}超出 ${excess} 个名额`);
  }
  const messages: string[] = [];
  if (local.length) messages.push(`${local.join('、')}。可在“调整本机额度”中申请企业剩余名额。`);
  if (plan.length) messages.push(`${plan.join('、')}。本机用量已超过套餐上限，请减少用量或升级套餐。`);
  return messages;
}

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
  return (info.plan === 'TRIAL' ? '试用' : '订阅') + '剩余' + remaining + '。到期后需购买或续费才能继续使用，历史记录仍可查看。';
}

export default function SubscriptionSettings({ membership = false }: { membership?: boolean }) {
  const user = getEnterpriseAuthSession()?.user;
  const tenant = user?.role === 'admin' ? user.tenant_id : '';
  const path = (suffix = '') => `/api/enterprise/subscription${suffix}?tenant_id=${encodeURIComponent(tenant)}`;
  const [info, setInfo] = useState<Subscription>();
  const [captcha, setCaptcha] = useState<Captcha>();
  const [devices, setDevices] = useState<Device[]>();
  const [confirm, setConfirm] = useState('');
  const [open, setOpen] = useState(false);
  const [registering, setRegistering] = useState(false);
  const [registered, setRegistered] = useState<{code: string; username: string}>();
  const [billing, setBilling] = useState(false);
  const [redeeming, setRedeeming] = useState(false);
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!tenant) return;
    let active = true;
    api.get<Subscription>(path()).then(data => { if (active) setInfo(data); })
      .catch(() => { if (active) setError('无法读取企业订阅，请重新打开会员中心。'); });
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
      if (registering) {
        const result = await api.post<{code: string}>(path('/register'), values);
        setRegistered({code: result.code, username: String(values.username)});
        setRegistering(false);
        setCaptcha(undefined);
        await reloadCaptcha();
        return;
      }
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

  if (!tenant || info?.state === 'disabled' || (!info && !error)) {
    if (!membership) return null;
    return <>
      <h1 className="mb-5 text-2xl font-semibold tracking-tight">会员中心</h1>
      <p className="rounded-xl border bg-white p-6 text-sm text-[#526775]">
        {!tenant ? '请联系企业管理员查看和管理订阅。' : info ? '当前为本地模式，尚未配置企业订阅服务。' : '正在读取订阅…'}
      </p>
    </>;
  }
  const warning = info && deadlineNotice(info);
  const overages = info ? quotaNotices(info) : [];
  const adjust = info?.allocated && <Button size="sm" variant="outline" disabled={busy} onClick={() => setEditing(!editing)}>
    {editing ? '取消调整' : '调整本机额度'}
  </Button>;
  const deviceActions = <>
    {(info?.device_id || info?.state === 'expired') && <>
      <Button variant="outline" size="sm" disabled={busy} onClick={() => { setError(''); setRedeeming(true); }}>兑换会员</Button>
      <Button variant="ghost" size="sm" disabled={busy} onClick={() => void run(async () => {
        setInfo(await api.post<Subscription>(path('/renew')));
      })}><RefreshCw className="size-3.5" />续签授权</Button>
      <Button variant="outline" size="sm" disabled={busy} onClick={() => void run(async () => {
        setConfirm('');
        setDevices(devices ? undefined : await api.get<Device[]>(path('/devices')));
      })}>{devices ? '收起设备' : '管理设备'}</Button>
    </>}
    {info && <Button size="sm" variant={info.device_id ? 'ghost' : 'default'} disabled={busy} onClick={() => {
      setRegistering(false);
      setOpen(true);
      void run(reloadCaptcha);
    }}>{info.device_id ? '重新登录' : '激活本机'}</Button>}
  </>;
  const allocationForm = editing && info?.allocated && <form onSubmit={allocate} className="my-4 space-y-3">
    <p className="text-sm text-[#526775]">输入本机需要的额度。其他设备可使用剩余额度。调低额度后，超出的定时任务将暂停，历史记录会保留。</p>
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
      {Object.entries(resources).filter(([key]) => key !== 'devices').map(([key, label]) =>
        <label key={key} className="text-sm">{label}
          <Input name={key} required type="number" min={0} max={info.limits?.[key]} defaultValue={info.allocated?.[key] ?? 0} />
        </label>)}
    </div>
    <Button size="sm" type="submit" disabled={busy}>保存分配</Button>
  </form>;
  const openBilling = () => setBilling(true);
  return <section aria-label={membership ? '会员服务' : '订阅信息'} className={membership ? 'text-[#1c3039]' : 'mb-6 rounded-xl border border-[#e6ebee] bg-white px-5 py-5 sm:px-7'}>
    {membership ? info && <MembershipOverview info={info} tenant={tenant} busy={busy}
      adjust={adjust} allocationForm={allocationForm} actions={deviceActions} openBilling={openBilling} devices={devices} /> :
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-semibold text-[#1c3039]">订阅信息
          {info?.plan && <span className="ml-3 text-sm text-teal-700">{plans[info.plan]}</span>}
        </h2>
        <div className="flex flex-wrap gap-2">
          {adjust}
          {(info?.device_id || info?.state === 'expired') && <Button size="sm" disabled={busy} onClick={openBilling}>购买与订单</Button>}
          {deviceActions}
        </div>
      </div>}
    {info?.state === 'unbound' && <p className="mt-2 text-sm text-[#687985]">用企业管理员账号激活本机。新企业首次成功激活赠送 14 天团队版体验，每家企业限一次，到期后需付费开通。</p>}
    {warning && <p role="status" className="mt-3 text-sm text-amber-800">{warning}</p>}
    {info?.message && <p className="mt-3 text-sm text-amber-800">{info.message}</p>}
    {!membership && info?.device_id && <p className="mt-3 flex flex-wrap items-center gap-x-2 text-sm text-[#526775]">
      <Monitor className="size-4" />{info.device_name}<span>企业编号 {info.cloud_tenant_id}</span>
    </p>}
    {!membership && info?.limits && <dl className="my-4 grid grid-cols-2 gap-y-3 border-y border-[#edf1f3] py-4 text-sm sm:grid-cols-3 xl:grid-cols-6">
      {Object.entries(resources).map(([key, label]) => <div key={key}>
        <dt className="text-xs text-[#687985]">{label}上限</dt>
        <dd className="mt-1 font-medium tabular-nums text-[#1c3039]">{info.limits?.[key] ?? 0}</dd>
        {key !== 'devices' && info.allocated && <dd className={`mt-1 text-xs tabular-nums ${(info.usage?.[key] ?? 0) > info.allocated[key] ? 'text-amber-800' : 'text-[#526775]'}`}>
          本机已用 {info.usage?.[key] ?? 0} / {info.allocated[key] ?? 0}
        </dd>}
      </div>)}
    </dl>}
    {overages.length > 0 && <div role="status" className="my-4 space-y-1 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900">
      <p className="font-medium">本机额度不足，已有数据保留</p>
      {overages.map(message => <p key={message}>{message}</p>)}
    </div>}
    {!membership && allocationForm}
    {notice && <p className="mb-3 text-sm text-teal-800" role="status">{notice}</p>}
    {!membership && info?.offline_until && <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs text-[#526775]">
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
    {error && !open && !redeeming && <p role="alert" className="mt-3 text-sm text-destructive">{error}</p>}
    {redeeming && (info?.device_id || info?.state === 'expired') && <Dialog open onOpenChange={value => {
      if (!busy) { setRedeeming(value); setError(''); }
    }}>
      <DialogContent className="max-w-md">
        <DialogHeader><DialogTitle>兑换会员</DialogTitle>
          <DialogDescription>将兑换到当前企业 {info.cloud_tenant_id}。有效期内仅支持同套餐续期，兑换后不能转移。</DialogDescription>
        </DialogHeader>
        <form className="space-y-4" onSubmit={event => {
          event.preventDefault();
          const code = String(new FormData(event.currentTarget).get('code') ?? '').trim();
          void run(async () => {
            const result = await api.post<{updated: boolean; subscription?: Subscription}>(path('/redeem'), {code});
            setRedeeming(false);
            if (result.updated && result.subscription) {
              setInfo(result.subscription);
              setNotice('兑换已确认，本机授权已更新。');
            } else setNotice('云端兑换已确认，请点击「续签授权」同步本机权益。');
          });
        }}>
          <label className="block text-sm">兑换码<Input required name="code" autoComplete="off" maxLength={48} placeholder="请输入 32 位兑换码" /></label>
          {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
          <Button type="submit" disabled={busy}>{busy ? '正在兑换…' : '确认兑换'}</Button>
        </form>
      </DialogContent>
    </Dialog>}
    {billing && <SubscriptionBilling tenant={tenant} plan={info?.plan} onClose={() => setBilling(false)}
      onPaid={async updated => {
        setInfo(updated ? await api.get<Subscription>(path()) : await api.post<Subscription>(path('/renew')));
      }} />}
    <Dialog open={open} onOpenChange={value => { if (!busy) { setOpen(value); setError(''); } }}>
      <DialogContent>
        <DialogHeader><DialogTitle>{registering ? '注册企业' : '登录企业并激活本机'}</DialogTitle>
          <DialogDescription>{registering ? '使用邀请方提供的一次性邀请码创建企业。' : '请使用云端企业管理员账号。管理员密码不会保存在本机。'}</DialogDescription>
        </DialogHeader>
        {!registering && registered && !info?.cloud_tenant_id && <p role="status" className="text-sm text-teal-700">注册成功，请保存企业编号 {registered.code}，再登录激活本机。</p>}
        <form key={String(registering)} onSubmit={activate} className="grid gap-4 text-sm">
          {registering ? <>
            <label>邀请码<Input name="invitation" required maxLength={32} pattern="[A-Fa-f0-9]{32}" autoComplete="off" placeholder="32 位企业邀请码" /></label>
            <label>企业名称<Input name="name" required maxLength={30} /></label>
          </> : <>
          <label>企业编号<Input name="cloud_tenant_id" required readOnly={!!info?.cloud_tenant_id} defaultValue={info?.cloud_tenant_id ?? registered?.code}
            placeholder="企业编码或数字 ID" autoCapitalize="none" spellCheck={false}
            pattern="[1-9][0-9]{0,18}|[A-Za-z][A-Za-z0-9]{0,29}" title="请输入企业编码或数字 ID，注意区分大小写" /></label>
          <label>设备名称<Input name="device_name" required defaultValue={info?.device_name} maxLength={80} placeholder="例如，运营部工作电脑" /></label>
          </>}
          <label>管理员账号<Input name="username" required autoComplete="username" defaultValue={!registering ? registered?.username : undefined}
            pattern={registering ? '[A-Za-z][A-Za-z0-9_]{3,63}' : undefined} placeholder={registering ? '字母开头，4–64 位字母、数字或下划线' : undefined} /></label>
          <label>密码<Input name="password" type="password" required autoComplete={registering ? 'new-password' : 'current-password'}
            minLength={registering ? 8 : undefined} maxLength={registering ? 32 : undefined} placeholder={registering ? '8–32 位，包含小写字母和数字' : undefined} /></label>
          {!registering && captcha?.isEnabled && <div className="flex items-end gap-3">
            <label>验证码<Input required name="captcha" autoComplete="off" /></label>
            <button type="button" aria-label="更换验证码" disabled={busy} onClick={() => void run(reloadCaptcha)}><img src={captcha.img} alt="图形验证码" /></button>
          </div>}
          {error && <p role="alert" className="text-destructive">{error}</p>}
          {!registering && !captcha && !busy && <Button type="button" variant="outline" onClick={() => void run(reloadCaptcha)}>重新获取验证码</Button>}
          <Button type="submit" disabled={busy || (!registering && !captcha)}>{busy ? '正在连接云端…' : registering ? '确认注册' : '登录并激活'}</Button>
          {!info?.cloud_tenant_id && <Button type="button" variant="ghost" disabled={busy} onClick={() => {
            setError(''); setRegistering(!registering);
          }}>{registering ? '已有企业，返回登录' : '有邀请码？注册企业'}</Button>}
        </form>
      </DialogContent>
    </Dialog>
  </section>;
}
