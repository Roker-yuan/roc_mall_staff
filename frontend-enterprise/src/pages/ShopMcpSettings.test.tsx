// @vitest-environment jsdom

import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { api } from '@/api/client';
import { I18nProvider } from '@/i18n';
import ShopMcpSettings from './ShopMcpSettings';
import type { Connector } from './shopMcp';

vi.mock('@/api/client', () => ({
  TENANT_ID: 'tenant',
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() },
}));
vi.mock('@/components/AppHeader', () => ({ default: () => null }));

const workbuddy: Connector = {
  id: 'wb', label: '财务归档', client_app: 'workbuddy', shop_ids: ['douyin-shop'],
  collect_shop_ids: ['douyin-shop'], created_at: '2026-12-04T01:00:00Z', last_used_at: null, status: 'pending',
};

function openPage() {
  return render(<I18nProvider><MemoryRouter><ShopMcpSettings onLogout={() => {}} /></MemoryRouter></I18nProvider>);
}

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('changes a shop grant without issuing a new token', async () => {
  vi.mocked(api.get).mockImplementation(async (path) => {
    if (path.includes('/connectors/page')) return { items: [workbuddy], total: 1 };
    if (path.includes('/setup')) return { url: 'http://127.0.0.1:9826/api/enterprise/shop-sync/mcp' };
    return [
      { shop_name: '原抖店', profile_id: 'douyin-shop', platform: 'douyin' },
      { shop_name: '新拼多多店', profile_id: 'pdd-shop', platform: 'pinduoduo' },
    ];
  });
  vi.mocked(api.put).mockResolvedValue({ ...workbuddy, shop_ids: ['douyin-shop', 'pdd-shop'] });
  const user = userEvent.setup();
  openPage();
  await user.click(await screen.findByRole('button', { name: '财务归档 查看详情' }));
  const drawer = within(screen.getByRole('dialog'));
  expect((await drawer.findByRole<HTMLSelectElement>('combobox', { name: /原抖店/ })).value).toBe('collect');
  await user.type(drawer.getByRole('searchbox', { name: '搜索店铺' }), '拼多多');
  await user.selectOptions(drawer.getByRole('combobox', { name: /新拼多多店/ }), 'read');
  await user.click(drawer.getByRole('button', { name: '保存授权' }));
  expect(api.put).toHaveBeenCalledWith('/api/enterprise/shop-sync/mcp/connectors/wb?tenant_id=tenant', {
    label: '财务归档', client_app: 'workbuddy', shop_ids: ['douyin-shop', 'pdd-shop'], collect_shop_ids: ['douyin-shop'],
  });
  expect(await drawer.findByText('2 家可查询，1 家可采集')).toBeTruthy();
  expect(await drawer.findByText(/继续使用现有配置和令牌/)).toBeTruthy();
  expect(api.post).not.toHaveBeenCalled();
});

it('keeps the current list page and distinguishes a local test from a client call', async () => {
  vi.mocked(api.get).mockImplementation(async (path) => {
    if (path.includes('/connectors/page') && path.includes('page=2')) return { items: [workbuddy], total: 125 };
    if (path.includes('/connectors/page')) return { items: [{ ...workbuddy, id: 'first', label: '首页连接器' }], total: 125 };
    if (path.includes('/shops')) return [];
    return { url: 'http://127.0.0.1:9826/api/enterprise/shop-sync/mcp' };
  });
  vi.mocked(api.post).mockResolvedValue({
    status: 'pending', last_used_at: null, token_check: 'not_checked', available_count: 1, missing_count: 0,
  });
  const user = userEvent.setup();
  openPage();
  expect(await screen.findByText('首页连接器')).toBeTruthy();
  await user.click(screen.getByRole('button', { name: '下一页' }));
  await user.click(await screen.findByRole('button', { name: '财务归档 查看详情' }));
  const drawer = within(screen.getByRole('dialog'));
  await user.click(drawer.getByRole('tab', { name: '连接诊断' }));
  await user.click(drawer.getByRole('button', { name: '测试连接' }));
  expect(await drawer.findByText(/尚无客户端成功调用/)).toBeTruthy();
  await user.click(drawer.getByRole('button', { name: 'Close' }));
  expect(await screen.findByText('第 21–40 条，共 125 条')).toBeTruthy();
  expect(screen.getByRole('button', { name: '财务归档 查看详情' })).toBeTruthy();
});
