// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { setEnterpriseAuthSession } from '@/auth';
import { I18nProvider } from '@/i18n';
import { EnterpriseRoute } from '@/enums/routes';
import AppHeader from './AppHeader';
import { api } from '@/api/client';

vi.mock('@/api/client', () => ({ api: { get: vi.fn() } }));
afterEach(() => { cleanup(); localStorage.clear(); vi.resetAllMocks(); });
it.each(['admin', 'member'] as const)('shows a compact account menu for %s and navigates to settings', async role => {
  setEnterpriseAuthSession({ token: 'fixture-token', user: {
    id: 'fixture-user', username: 'fixture', display_name: '测试用户', tenant_id: 'fixture-tenant', role,
  } });
  const navigate = vi.fn();
  vi.mocked(api.get).mockResolvedValue({ state: 'active', plan: 'PRO', expires_at: 1900000000 });
  render(<I18nProvider><AppHeader accountOnly onNavigate={navigate} /></I18nProvider>);
  const trigger = screen.getByRole('button', { name: '账户菜单' });
  expect(trigger.querySelector('[title]')?.textContent).toBe('fixture');
  expect(trigger.textContent).not.toMatch(/测试用户|管理员|成员|@fixture/);
  expect(api.get).not.toHaveBeenCalledWith('/api/enterprise/subscription?tenant_id=fixture-tenant');
  await userEvent.click(trigger);
  expect(screen.getByText(role === 'admin' ? '管理员' : '成员')).toBeTruthy();
  if (role === 'admin') {
    expect(await screen.findByText('专业版')).toBeTruthy();
    expect(screen.getByText(/到期$/)).toBeTruthy();
  } else {
    expect(api.get).not.toHaveBeenCalledWith('/api/enterprise/subscription?tenant_id=fixture-tenant');
  }
  expect(screen.queryByText('fixture-tenant')).toBeNull();
  expect(screen.getAllByText('测试用户')).toHaveLength(1);
  expect(screen.queryByRole('button', { name: '切换语言' })).toBeNull();
  expect(Boolean(screen.queryByRole('menuitem', { name: '模型配置' }))).toBe(role === 'admin');
  expect(screen.queryByRole('menuitem', { name: '更换头像' })).toBeNull();
  expect(screen.queryByRole('menuitem', { name: '移除头像' })).toBeNull();
  await userEvent.click(screen.getByRole('menuitem', { name: '通用设置' }));
  expect(navigate).toHaveBeenCalledWith(EnterpriseRoute.Settings);
});

it('会员中心位于通用设置上方，打开独立页面', async () => {
  setEnterpriseAuthSession({ token: 'fixture-token', user: {
    id: 'user', username: 'fixture', tenant_id: 'tenant', role: 'admin',
  } });
  vi.mocked(api.get).mockResolvedValue({ state: 'unbound' });
  const navigate = vi.fn();
  render(<I18nProvider><AppHeader accountOnly onNavigate={navigate} /></I18nProvider>);
  await userEvent.click(screen.getByRole('button', { name: '账户菜单' }));
  const items = screen.getAllByRole('menuitem');
  expect(items.slice(0, 2).map(item => item.textContent)).toEqual(['会员中心', '通用设置']);
  await userEvent.click(items[0]);
  expect(navigate).toHaveBeenCalledWith('/enterprise/membership');
});
