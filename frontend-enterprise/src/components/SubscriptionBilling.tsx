import { useEffect, useRef, useState, type FormEvent } from 'react';
import QRCode from 'qrcode';
import { api } from '@/api/client';
import { Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, Input } from '@/components/ui';

const labels = { PRO: '专业版', TEAM: '团队版', ENTERPRISE: '企业版' };
const channels = { alipay: '支付宝', wxpay: '微信支付' };
const states = { PENDING: '待付款', EXPIRED: '已过期', PAID: '已付款', REFUNDING: '退款处理中', REFUNDED: '已退款', ACTIVATING: '已付款，等待开通，请勿重复支付' };
type Offer = { planCode: keyof typeof labels; days: number; amountFen: number };
type Channel = keyof typeof channels;
type Order = Offer & {
  orderNo: string; status: keyof typeof states; channel: Channel; placedAt: string;
  invoiceTitle?: string; invoiceNo?: string;
};
type Checkout = { order: Order; url: string | null };
type Billing = { offers: Offer[]; orders: Order[]; updated?: boolean; syncError?: string };
type Props = {
  tenant: string;
  plan?: string;
  onClose: () => void;
  onPaid: (updated: boolean) => Promise<void>;
};

function money(fen: number) {
  return '¥' + (fen / 100).toFixed(2);
}

export default function SubscriptionBilling({ tenant, plan, onClose, onPaid }: Props) {
  const path = (suffix: string) => `/api/enterprise/subscription/${suffix}?tenant_id=${encodeURIComponent(tenant)}`;
  const [data, setData] = useState<Billing>();
  const [ticket, setTicket] = useState<{ order: Order; image: string }>();
  const [invoice, setInvoice] = useState<Order>();
  const [channel, setChannel] = useState<Channel>('alipay');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const submission = useRef({ key: '', id: '' });

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError('');
    setNotice('');
    try { await action(); }
    catch (err) { setError(err instanceof Error ? err.message : '无法获取订单，请重试'); }
    finally { setBusy(false); }
  }

  async function refresh() {
    const result = await api.get<Billing>(path('billing'));
    setData(result);
    if (result.syncError) {
      setTicket(undefined);
      setError('付款已确认，请勿重复支付。授权更新失败，' + result.syncError);
    } else if (result.updated) {
      await onPaid(true);
      setNotice('付款已确认，本机授权已更新。');
    }
    return result;
  }

  useEffect(() => { void run(async () => { await refresh(); }); }, [tenant]);

  async function display(result: Checkout) {
    if (result.order.status === 'PAID') {
      setTicket(undefined);
      const result = await refresh();
      if (result.updated || result.syncError) return;
      await onPaid(false);
      setNotice('付款已确认，本机授权已更新。');
      return;
    }
    if (result.order.status !== 'PENDING') {
      setTicket(undefined);
      await refresh();
      setNotice(states[result.order.status]);
      return;
    }
    if (!result.url || new URL(result.url).protocol !== 'https:') throw new Error('无法获取安全的支付链接');
    const image = await QRCode.toDataURL(result.url, { width: 330, margin: 4, errorCorrectionLevel: 'M' });
    setTicket({ order: result.order, image });
  }

  async function buy(offer: Offer) {
    const key = [offer.planCode, offer.days, offer.amountFen, channel].join('-');
    if (key !== submission.current.key) submission.current = { key, id: crypto.randomUUID().replace(/-/g, '') };
    const result = await api.post<Checkout>(path('orders'), { ...offer, channel, requestId: submission.current.id });
    await display(result);
    submission.current.key = '';
  }

  async function checkPayment(automatic = false) {
    if (!ticket) return;
    const result = await refresh();
    if (result.syncError) return;
    const order = result.orders.find(item => item.orderNo === ticket.order.orderNo);
    if (order?.status === 'PAID') {
      setTicket(undefined);
      if (!result.updated) await onPaid(false);
      setNotice('付款已确认，本机授权已更新。');
    } else if (order?.status === 'EXPIRED') {
      setTicket(undefined);
      setNotice('支付链接已过期。若已扣款，请联系管理员核对订单。');
    } else if (order && order.status !== 'PENDING') {
      setTicket(undefined);
      setNotice(states[order.status]);
    } else if (!automatic) {
      setNotice('暂未收到付款确认。若已扣款，请稍后刷新，避免重复支付。');
    }
  }

  useEffect(() => {
    if (!ticket || busy) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'hidden') void run(() => checkPayment(true));
    }, 15000);
    return () => window.clearInterval(timer);
  }, [ticket, busy]);

  function applyInvoice(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!invoice) return;
    const values = new FormData(event.currentTarget);
    void run(async () => {
      await api.post(path('orders/' + invoice.orderNo + '/invoice'), {
        invoiceTitle: String(values.get('invoiceTitle')).trim(),
        taxNo: String(values.get('taxNo')).trim().toUpperCase(),
      });
      setInvoice(undefined);
      setNotice('开票申请已提交，可在订单记录中查看进度。');
      await refresh();
    });
  }

  const canBuy = (offer: Offer) => !data?.orders.some(item => item.status === 'ACTIVATING')
    && (!plan || plan === 'TRIAL' || plan === offer.planCode);
  return <Dialog open onOpenChange={open => { if (!open) onClose(); }}>
    <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
      <DialogHeader>
        <DialogTitle>{invoice ? '申请企业发票' : ticket ? channels[ticket.order.channel] : '购买与订单'}</DialogTitle>
        <DialogDescription>{invoice ? '请核对抬头和税号，提交后如需修改请联系管理员。' :
          ticket ? '请扫码核对商户和金额。付款后会自动更新授权，关闭窗口也会继续核对。' : '付费套餐未到期时，续费天数会加在现有有效期之后。'}</DialogDescription>
      </DialogHeader>
      {invoice ? <form className="grid gap-4 text-sm" onSubmit={applyInvoice}>
        <p>{labels[invoice.planCode]} · {money(invoice.amountFen)}</p>
        <label>发票抬头<Input name="invoiceTitle" required maxLength={120} /></label>
        <label>纳税人识别号<Input name="taxNo" required pattern="[0-9A-Za-z]{8,32}" /></label>
        <div className="flex justify-end gap-2"><Button type="button" variant="outline" disabled={busy} onClick={() => setInvoice(undefined)}>取消</Button>
          <Button type="submit" disabled={busy}>提交申请</Button></div>
      </form> : ticket ? <div className="grid justify-items-center gap-2 text-sm">
        <p className="text-base font-semibold">{labels[ticket.order.planCode]} · {ticket.order.days} 天 · {money(ticket.order.amountFen)}</p>
        <img className="w-full max-w-[330px]" src={ticket.image} alt={channels[ticket.order.channel] + '付款二维码'} />
        <p className="break-all text-xs text-[#526775]">订单号 {ticket.order.orderNo}</p>
        <div className="mt-2 flex gap-2">
          <Button variant="outline" disabled={busy} onClick={() => void run(async () => { setTicket(undefined); await refresh(); })}>返回订单</Button>
          <Button disabled={busy} onClick={() => void run(() => checkPayment())}>已付款，更新授权</Button>
        </div>
      </div> : data && <div className="grid gap-4 text-sm">
        {data.offers.length ? <>
          <fieldset className="flex gap-5" disabled={busy}>
            <legend className="mb-2 font-medium">支付方式</legend>
            {(Object.keys(channels) as Channel[]).map(code => <label key={code} className="flex items-center gap-2">
              <input type="radio" className="accent-teal-700" name="payment" checked={code === channel} onChange={() => setChannel(code)} />{channels[code]}
            </label>)}
          </fieldset>
          {data.offers.map(offer => <div className="flex items-center justify-between gap-2" key={offer.planCode}>
            <span>{labels[offer.planCode]} · {offer.days} 天</span>
            <strong className="ml-auto tabular-nums">{money(offer.amountFen)}</strong>
            <Button size="sm" disabled={busy || !canBuy(offer)} onClick={() => void run(() => buy(offer))}>{plan === offer.planCode ? '续费' : '购买'}</Button>
          </div>)}
        </> : <p>暂未开放在线购买，请联系管理员开通或续费。</p>}
        <div className="flex items-center justify-between border-t pt-3">
          <h3 className="font-medium">最近订单</h3>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => void run(async () => { await refresh(); })}>刷新订单</Button>
        </div>
        {!data.orders.length && <p className="text-[#687985]">暂无订单</p>}
        {data.orders.map(order => <div key={order.orderNo} className="grid gap-1 border-b pb-3">
          <div className="flex flex-wrap items-center justify-between gap-1">
            <span>{labels[order.planCode]} · {money(order.amountFen)} · {channels[order.channel]}</span>
            <span>{states[order.status]}</span>
          </div>
          <p className="break-all text-xs text-[#526775]">{new Date(order.placedAt).toLocaleString('zh-CN')} · {order.orderNo}</p>
          {order.status === 'PENDING' && <Button size="sm" className="justify-self-end" disabled={busy} variant="outline" onClick={() => void run(async () => {
            await display(await api.post<Checkout>(path('orders/' + order.orderNo + '/checkout')));
          })}>继续支付</Button>}
          {order.status === 'PAID' && (order.invoiceTitle ? <p>{order.invoiceNo ? '发票号码 ' + order.invoiceNo : '已申请开票'} · {order.invoiceTitle}</p> :
            <Button size="sm" className="justify-self-end" disabled={busy} variant="outline" onClick={() => setInvoice(order)}>申请开票</Button>)}
        </div>)}
      </div>}
      {busy && <p role="status" className="text-sm">正在查询云端…</p>}
      {notice && <p role="status" className="text-sm text-teal-800">{notice}</p>}
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {!data && !busy && <Button onClick={() => void run(async () => { await refresh(); })}>重新加载订单</Button>}
    </DialogContent>
  </Dialog>;
}
