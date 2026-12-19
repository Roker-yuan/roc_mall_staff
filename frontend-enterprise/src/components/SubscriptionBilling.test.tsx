// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { I18nProvider } from '@/i18n';
import SubscriptionBilling from './SubscriptionBilling';

vi.mock('@/api/client', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
vi.mock('qrcode', () => ({ default: { toDataURL: vi.fn().mockResolvedValue('data:image/png;base64,AA==') } }));
const offer = { planCode: 'PRO', amountFen: 1234, days: 30 };
const order = { ...offer, orderNo: 'a'.repeat(32), channel: 'alipay', status: 'PENDING', placedAt: '2026-01-01T00:00:00Z' };

afterEach(() => { cleanup(); vi.clearAllMocks(); });

function setup() {
  const onPaid = vi.fn().mockResolvedValue(undefined);
  render(<I18nProvider><SubscriptionBilling tenant="local" plan="TRIAL" onPaid={onPaid} onClose={vi.fn()} /></I18nProvider>);
  return { user: userEvent.setup(), onPaid };
}

it('已扣款待开通时停止重复购买', async () => {
  vi.mocked(api.get).mockResolvedValueOnce({ offers: [offer], orders: [{ ...order, status: 'ACTIVATING' }] });
  setup();
  expect(await screen.findByText('已付款，等待开通，请勿重复支付')).toBeTruthy();
  expect(screen.getByRole<HTMLButtonElement>('button', { name: '购买' }).disabled).toBe(true);
  expect(api.post).not.toHaveBeenCalled();
});

it.each([['alipay', '支付宝'], ['wxpay', '微信支付']])('使用 %s 扫码，仅在云端确认收款后续签', async (channel, label) => {
  const pending = { ...order, channel };
  vi.mocked(api.get).mockResolvedValueOnce({ offers: [offer], orders: [] })
    .mockResolvedValueOnce({ offers: [offer], orders: [pending] })
    .mockResolvedValueOnce({ offers: [offer], orders: [{ ...pending, status: 'PAID' }] });
  vi.mocked(api.post).mockResolvedValueOnce({ order: pending, url: 'https://pay.example.invalid/api/pay/submit?test=1' });
  const { user, onPaid } = setup();
  await user.click(await screen.findByLabelText(label));
  await user.click(screen.getByText('购买'));
  expect(api.post).toHaveBeenCalledWith('/api/enterprise/subscription/orders?tenant_id=local', {
    ...offer, channel, requestId: expect.stringMatching(/^[a-f0-9]{32}$/),
  });
  expect(await screen.findByAltText(label + '付款二维码')).toBeTruthy();
  await user.click(screen.getByText('已付款，更新授权'));
  expect(await screen.findByText(/暂未收到付款确认/)).toBeTruthy();
  expect(onPaid).not.toHaveBeenCalled();
  await user.click(screen.getByText('已付款，更新授权'));
  await waitFor(() => expect(onPaid).toHaveBeenCalledTimes(1));
  expect(screen.getByText('申请开票')).toBeTruthy();
});

it('下单响应超时后沿用请求标识，切换渠道时重新生成', async () => {
  vi.mocked(api.get).mockResolvedValueOnce({ offers: [offer], orders: [] });
  vi.mocked(api.post).mockRejectedValue(new Error('连接超时'));
  const { user } = setup();
  const buy = await screen.findByText('购买');
  await user.click(buy);
  await user.click(buy);
  await user.click(screen.getByLabelText('微信支付'));
  await user.click(buy);
  const ids = vi.mocked(api.post).mock.calls.map(call => (call[1] as { requestId: string }).requestId);
  expect(ids[0]).toEqual(ids[1]);
  expect(ids[2]).not.toEqual(ids[1]);
});

it('重新打开订单时同步已付款的凭证，无需再次点击续签', async () => {
  vi.mocked(api.get).mockResolvedValueOnce({ offers: [offer], orders: [{ ...order, status: 'PAID' }], updated: true });
  const { onPaid } = setup();
  expect(await screen.findByText('付款已确认，本机授权已更新。')).toBeTruthy();
  expect(onPaid).toHaveBeenCalledWith(true);
  expect(api.post).not.toHaveBeenCalled();
});

it('设备续签失败仍显示已付款订单，避免重复付款', async () => {
  vi.mocked(api.get).mockResolvedValueOnce({ offers: [offer], orders: [{ ...order, status: 'PAID' }], syncError: '设备已解绑' });
  const { onPaid } = setup();
  expect((await screen.findByRole('alert')).textContent).toContain('请勿重复支付');
  expect(screen.getByText('已付款')).toBeTruthy();
  expect(screen.queryByText('继续支付')).toBeNull();
  expect(onPaid).not.toHaveBeenCalled();
});
