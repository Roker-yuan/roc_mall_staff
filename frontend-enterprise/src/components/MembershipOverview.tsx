import { useEffect, useState, type ReactNode } from 'react';
import { Bot, Clock3, Laptop, Layers, ReceiptText, Store, Users } from 'lucide-react';
import { api } from '@/api/client';
import artwork from '@/assets/membership.png';
import { Button } from '@/components/ui';
import { useAccountAvatar } from '@/hooks/use-account-avatar';
import { plans, type Subscription } from '@/lib/subscription';

const benefits = [
  ['shops', '店铺', Store], ['employees', '数字员工', Bot], ['members', '成员', Users],
  ['scheduled_tasks', '定时任务', Clock3], ['custom_skills', '自定义技能', Layers], ['devices', '授权设备', Laptop],
] as const;

type Props = {
  info: Subscription;
  tenant: string;
  devices?: { id: string }[];
  adjust: ReactNode;
  allocationForm: ReactNode;
  actions: ReactNode;
  busy: boolean;
  openBilling: () => void;
};

export default function MembershipOverview({ info, tenant, devices, adjust, actions, busy, openBilling, allocationForm }: Props) {
  const { displayName, safeAvatarUrl, initial } = useAccountAvatar();
  const [deviceCount, setDeviceCount] = useState<number>();
  useEffect(() => {
    if (!info.device_id) return;
    if (devices) {
      setDeviceCount(devices.length);
      return;
    }
    let current = true;
    api.get<unknown[]>(`/api/enterprise/subscription/devices?tenant_id=${encodeURIComponent(tenant)}`)
      .then(rows => { if (current) setDeviceCount(rows.length); })
      .catch(() => { if (current) setDeviceCount(undefined); });
    return () => { current = false; };
  }, [tenant, info.device_id, devices]);

  const paid = info.plan && info.plan !== 'TRIAL';
  return <>
    <header className="mb-5 flex items-center justify-between">
      <h1 className="text-2xl font-semibold tracking-tight">会员中心</h1>
      {(info.device_id || info.state === 'expired') && <Button variant="ghost" disabled={busy} onClick={openBilling} className="text-teal-800">
        <ReceiptText className="size-4" />订单与发票
      </Button>}
    </header>
    <div className="relative isolate min-h-56 overflow-hidden rounded-2xl bg-[#004544] p-6 text-white sm:px-9 sm:py-7">
      <img src={artwork} alt="" className="absolute inset-0 -z-20 size-full object-cover object-[77%_22%]" />
      <div className="absolute inset-0 -z-10 bg-gradient-to-r from-[#002f30]/90 via-[#003635]/60 to-transparent sm:via-transparent" />
      <div className="flex items-center gap-3">
        <span className="grid size-10 shrink-0 place-items-center overflow-hidden rounded-full bg-[#fff6dd] text-lg font-semibold text-teal-900">
          {safeAvatarUrl ? <img src={safeAvatarUrl} alt="" className="size-full object-cover" /> : initial}
        </span>
        <span className="max-w-[50%] truncate font-semibold">{displayName}</span>
        <span className="rounded-md border border-white/40 px-2 py-0.5 text-xs">管理员</span>
      </div>
      <div className="mt-5 flex items-center gap-3">
        <h2 className="text-3xl font-semibold">{info.plan ? plans[info.plan] : info.state === 'expired' ? '订阅已到期' : info.device_id ? '授权待更新' : '企业未激活'}</h2>
        {info.state === 'active' && <span className="rounded-md border border-[#ffe3a4]/70 px-2 py-1 text-xs text-[#ffe3a4]">生效中</span>}
      </div>
      {!!info.expires_at && <p className="mt-2 text-sm">有效期至 {new Date(info.expires_at * 1000).toLocaleDateString('zh-CN', { dateStyle: 'long' })}</p>}
      {(info.device_id || info.state === 'expired') && <Button disabled={busy} onClick={openBilling} className="mt-5 bg-[#ffe3ab] px-7 font-semibold text-[#203730] hover:bg-[#fff0cc]">
        {paid || info.state === 'expired' ? '续费会员' : info.plan ? '升级套餐' : '查看订单'}
      </Button>}
    </div>
    {info.limits && <section className="mt-5 rounded-xl border border-[#e2e9ec] bg-white p-6">
      <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="font-semibold">会员权益</h2>{adjust}</div>
      <dl className="mt-5 grid gap-x-9 gap-y-6 sm:grid-cols-2 lg:grid-cols-3">
        {benefits.map(([key, label, Icon]) => {
          const limit = info.limits?.[key] ?? 0;
          const allocated = key === 'devices' ? limit : info.allocated?.[key] ?? 0;
          const used = key === 'devices' ? deviceCount : info.usage?.[key];
          const over = used !== undefined && used > allocated;
          const width = used === undefined ? 0 : Math.min(100, 100 * used / Math.max(allocated, 1));
          return <div key={key} className="grid grid-cols-[1fr_auto] items-center gap-y-2 text-sm">
            <dt className="flex items-center gap-2"><Icon className="size-4 text-[#526775]" />{label}</dt>
            <dd className={over ? 'tabular-nums text-amber-800' : 'tabular-nums'}>{used ?? '—'} / {allocated}</dd>
            <dd className="col-span-2">
              <div className="h-1.5 overflow-hidden rounded-full bg-[#edf1f3]">
                <div className={over ? 'h-full bg-amber-500' : 'h-full bg-teal-700'} style={{ width: width + '%' }} />
              </div>
              <p className="mt-1.5 text-xs text-[#687985]">{key === 'devices' ? '已绑定 / 企业上限' : `本机已用 / 分配 · 企业上限 ${limit}`}</p>
            </dd>
          </div>;
        })}
      </dl>
      {allocationForm}
    </section>}
    <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#e2e9ec] bg-white px-6 py-5">
      <div className="flex min-w-0 items-center gap-3">
        <Laptop className="size-6 shrink-0 text-teal-800" />
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold">{info.device_name || '本机'}{info.device_name && <span className="ml-2 text-xs font-normal text-teal-700">本机</span>}</p>
          {!!info.offline_until && <p className="mt-1 text-xs text-[#687985]">离线授权至 {new Date(info.offline_until * 1000).toLocaleString('zh-CN', { hour12: false })}</p>}
        </div>
      </div>
      <div className="flex flex-wrap gap-2">{actions}</div>
    </div>
  </>;
}
