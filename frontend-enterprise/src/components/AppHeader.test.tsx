// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { setEnterpriseAuthSession } from '@/auth';
import { I18nProvider } from '@/i18n';
import { EnterpriseRoute } from '@/enums/routes';
import AppHeader from './AppHeader';

afterEach(() => { cleanup(); localStorage.clear(); });
it.each(['admin', 'member'] as const)('shows a compact account menu for %s and navigates to settings', async role => {
  setEnterpriseAuthSession({ token: 'fixture-token', user: {
    id: 'fixture-user', username: 'fixture', display_name: '测试用户', tenant_id: 'fixture-tenant', role,
  } });
  const navigate = vi.fn();
  render(<I18nProvider><AppHeader accountOnly onNavigate={navigate} /></I18nProvider>);
  await userEvent.click(screen.getByRole('button', { name: '账户菜单' }));
  expect(screen.queryByText('fixture-tenant')).toBeNull();
  expect(screen.getAllByText('测试用户')).toHaveLength(1);
  expect(screen.queryByRole('button', { name: '切换语言' })).toBeNull();
  expect(Boolean(screen.queryByRole('menuitem', { name: '模型配置' }))).toBe(role === 'admin');
  expect(screen.queryByRole('menuitem', { name: '更换头像' })).toBeNull();
  expect(screen.queryByRole('menuitem', { name: '移除头像' })).toBeNull();
  await userEvent.click(screen.getByRole('menuitem', { name: '通用设置' }));
  expect(navigate).toHaveBeenCalledWith(EnterpriseRoute.Settings);
});
