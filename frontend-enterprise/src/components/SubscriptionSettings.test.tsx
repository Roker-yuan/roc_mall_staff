// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { ENTERPRISE_AUTH_STORAGE_KEY } from '@/auth';
import { I18nProvider } from '@/i18n';
import SubscriptionSettings from './SubscriptionSettings';

vi.mock('@/api/client', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
const active = {
  state: 'active', plan: 'PRO', device_name: '运营电脑', device_id: '88', cloud_tenant_id: '123',
  limits: { shops: 5, devices: 2 }, offline_until: 1800000000,
};
function login(role: string) {
  localStorage.setItem(ENTERPRISE_AUTH_STORAGE_KEY, JSON.stringify({
    token: 'local', user: { role, tenant_id: 'local', username: 'user', id: '1' },
  }));
}
beforeEach(() => { vi.resetAllMocks(); login('admin'); });
afterEach(() => { cleanup(); localStorage.clear(); });

it('普通成员不读取设备管理接口', () => {
  login('member');
  render(<I18nProvider><SubscriptionSettings /></I18nProvider>);
  expect(api.get).not.toHaveBeenCalled();
});

it('激活后展示套餐和额度，续签失败不清除本机状态', async () => {
  const user = userEvent.setup();
  vi.mocked(api.get).mockResolvedValueOnce({ state: 'unbound' }).mockResolvedValueOnce({ isEnabled: false });
  vi.mocked(api.post).mockResolvedValueOnce(active).mockRejectedValueOnce(new Error('暂时无法连接云端'));
  render(<I18nProvider><SubscriptionSettings /></I18nProvider>);
  await user.click(await screen.findByText('激活本机'));
  await user.type(screen.getByLabelText('企业编号'), '123');
  await user.type(screen.getByLabelText('设备名称'), '运营电脑');
  await user.type(screen.getByLabelText('管理员账号'), 'admin');
  await user.type(screen.getByLabelText('密码'), 'test');
  await user.click(screen.getByText('登录并激活'));
  expect(await screen.findByText('专业版')).toBeTruthy();
  expect(screen.getByText('5')).toBeTruthy();
  await user.click(screen.getByText('续签授权'));
  expect((await screen.findByRole('alert')).textContent).toContain('暂时无法连接云端');
  expect(screen.getByText('专业版')).toBeTruthy();
});

it('确认后才解绑本机', async () => {
  const user = userEvent.setup();
  vi.mocked(api.get).mockResolvedValueOnce(active).mockResolvedValueOnce([
    { id: '88', name: '运营电脑', offlineUntil: '2026-12-31T23:00:00Z' },
  ]);
  vi.mocked(api.delete).mockResolvedValue({ state: 'unbound' });
  render(<I18nProvider><SubscriptionSettings /></I18nProvider>);
  await user.click(await screen.findByText('管理设备'));
  await user.click(await screen.findByText('解绑'));
  expect(api.delete).not.toHaveBeenCalled();
  await user.click(screen.getByText('确认解绑'));
  expect(api.delete).toHaveBeenCalledWith('/api/enterprise/subscription/devices/88?tenant_id=local');
  expect(await screen.findByText('激活本机')).toBeTruthy();
});

it('申请额度后显示云端实际分配数量', async () => {
  const user = userEvent.setup();
  const allocated = { shops: 1, employees: 1, members: 1, scheduled_tasks: 0, custom_skills: 0 };
  vi.mocked(api.get).mockResolvedValueOnce({ ...active, usage: allocated, allocated });
  vi.mocked(api.put).mockResolvedValueOnce({ ...active, usage: allocated, allocated: { ...allocated, shops: 3 } });
  render(<I18nProvider><SubscriptionSettings /></I18nProvider>);
  await user.click(await screen.findByText('调整本机额度'));
  const shops = screen.getByLabelText('店铺');
  await user.clear(shops);
  await user.type(shops, '5');
  await user.click(screen.getByText('保存分配'));
  expect(api.put).toHaveBeenCalledWith('/api/enterprise/subscription/allocation?tenant_id=local', { ...allocated, shops: 5 });
  expect(await screen.findByText('本机已用 1 / 3')).toBeTruthy();
  expect(screen.getByText(/部分额度已由其他设备占用/)).toBeTruthy();
});

it('区分订阅即将到期和本机离线授权到期', async () => {
  const now = Math.floor(Date.now() / 1000);
  const tomorrow = now + 3600 * 12;
  vi.mocked(api.get).mockResolvedValueOnce({ ...active, plan: 'TRIAL', offline_until: tomorrow, expires_at: tomorrow });
  const view = render(<I18nProvider><SubscriptionSettings /></I18nProvider>);
  expect(await screen.findByText(/试用剩余不足 24 小时/)).toBeTruthy();
  view.unmount();
  vi.mocked(api.get).mockResolvedValueOnce({ ...active, offline_until: tomorrow, expires_at: now + 30 * 86400 });
  render(<I18nProvider><SubscriptionSettings /></I18nProvider>);
  expect(await screen.findByText(/离线授权剩余不足 24 小时/)).toBeTruthy();
  expect(screen.queryByText(/转为免费版/)).toBeNull();
});

it('按需查询本地统计，对比前后等长时段', async () => {
  const user = userEvent.setup();
  const totals = { collections: 3, reports: 4, report_rows: 3200, tasks: 2, shops: 1, task_failures: 1, collection_failures: 0 };
  vi.mocked(api.get).mockResolvedValueOnce(active)
    .mockResolvedValueOnce({ days: 30, current: totals, previous: { ...totals, reports: 2 } })
    .mockResolvedValueOnce({ days: 7, current: totals, previous: { ...totals, tasks: 9 } });
  render(<I18nProvider><SubscriptionSettings /></I18nProvider>);
  const summary = await screen.findByText('本机工作统计');
  expect(api.get).toHaveBeenCalledTimes(1);
  await user.click(summary);
  expect(await screen.findByText('+2')).toBeTruthy();
  expect(screen.getByText(/1 次定时任务失败/)).toBeTruthy();
  await user.click(screen.getByRole('button', { name: '近 7 天' }));
  expect(await screen.findByText('-7')).toBeTruthy();
  expect(api.get).toHaveBeenLastCalledWith('/api/enterprise/subscription/activity?tenant_id=local&days=7');
});
