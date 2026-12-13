// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import DesktopSessionPanel from './DesktopSessionPanel';

vi.mock('@/api/client', () => ({ TENANT_ID: 'test&tenant', api: { get: vi.fn(), post: vi.fn() } }));
afterEach(cleanup);

it('shows only observed controls and sends commands for the displayed run', async () => {
  const session = { events: ['查找店铺窗口'], preview: [{label: '交易管理', x: .1, y: .3}] };
  vi.mocked(api.get).mockResolvedValue({ ...session, state: 'running' });
  vi.mocked(api.post).mockResolvedValueOnce({ ...session, state: 'manual' })
    .mockResolvedValueOnce({ ...session, state: 'running' }).mockResolvedValueOnce({ ...session, state: 'stop' });
  render(<DesktopSessionPanel runId="demo" active />);
  const user = userEvent.setup();
  await screen.findByText('交易管理');
  expect(api.get).toHaveBeenCalledWith('/api/enterprise/shop-sync/runs/demo/desktop?tenant_id=test%26tenant');
  for (const [name, action] of [['人工接管', 'manual'], ['继续', 'resume'], ['停止', 'stop']]) {
    await user.click(await screen.findByRole('button', { name }));
    expect(api.post).toHaveBeenLastCalledWith('/api/enterprise/shop-sync/runs/demo/desktop/' + action + '?tenant_id=test%26tenant');
  }
  await screen.findByText('正在停止');
});
