// @vitest-environment jsdom
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it } from 'vitest';
import { EmployeeNavigation, WorkspaceLinks } from './AppSidebar';

afterEach(cleanup);

it.each([true, false])('keeps the same navigation across workspace and employee routes, compact=%s', async compact => {
  render(
    <MemoryRouter initialEntries={['/workspace']}>
      <WorkspaceLinks admin compact={compact} />
      <EmployeeNavigation agents={[]} onSelect={() => {}} />
    </MemoryRouter>,
  );
  const nav = screen.getByRole('navigation', { name: '工作导航' });
  const menu = within(nav);
  for (const name of ['店铺管理', '知识库', '员工配置', '任务中心', '数字员工广场', '工作台']) {
    await userEvent.click(menu.getByRole('link', { name }));
    expect(nav.isConnected).toBe(true);
    expect(menu.getByRole('link', { current: 'page' }).getAttribute('aria-label')).toBe(name);
    if (name === '员工配置') {
      const tabs = within(screen.getByRole('navigation', { name: '员工配置' }));
      await userEvent.click(tabs.getByRole('link', { name: '技能' }));
      expect(tabs.getByRole('link', { current: 'page' }).textContent).toBe('技能');
      expect(menu.getByRole('link', { current: 'page' }).getAttribute('aria-label')).toBe(name);
    }
  }
});

it('keeps the correct parent highlighted for a nested route and respects member access', () => {
  render(<MemoryRouter initialEntries={['/enterprise/knowledge/new']}>
    <WorkspaceLinks admin={false} compact={false} />
  </MemoryRouter>);
  expect(screen.getByRole('link', { current: 'page' }).textContent).toBe('知识库');
  for (const name of ['账号管理', '店铺管理', '视频创作']) {
    expect(screen.queryByRole('link', { name })).toBeNull();
  }
});
