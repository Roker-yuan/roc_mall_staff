// @vitest-environment jsdom

import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';

import { api } from '@/api/client';
import AboutStaffDeck from './AboutStaffDeck';

vi.mock('@/api/client', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
afterEach(cleanup);

it('shows compatible releases from the sidebar and opens the installer after verification', async () => {
  const latest = { version: 'v0.1.9-beta.3', prerelease: true, update_available: true, published_at: '2026-12-06T00:00:00Z' };
  const job = { version: latest.version, status: 'downloading', received: 2, total: 4, message: null };
  vi.mocked(api.get)
    .mockResolvedValueOnce({ version: 'v0.1.9-beta.2', edition: 'macos', can_update: true, latest })
    .mockResolvedValueOnce(null)
    .mockResolvedValueOnce({ ...job, status: 'ready', received: 4 });
  vi.mocked(api.post).mockResolvedValueOnce(job).mockResolvedValueOnce({ opened: true });
  const user = userEvent.setup();
  render(<AboutStaffDeck />);

  await user.click(screen.getByRole('button', { name: '关于 StaffDeck 和更新' }));
  expect(await screen.findByRole('dialog', { name: 'StaffDeck' })).toBeTruthy();
  expect(await screen.findByText('v0.1.9-beta.2')).toBeTruthy();
  expect(screen.getByText(latest.version)).toBeTruthy();
  await user.click(screen.getByRole('button', { name: '下载更新' }));
  expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('50');
  const installer = await screen.findByRole('button', { name: '打开安装包' }, { timeout: 2500 });
  await user.click(installer);
  expect(await screen.findByText('安装包已打开，请退出 StaffDeck，然后在 Finder 中替换应用。')).toBeTruthy();
  expect(api.post).toHaveBeenNthCalledWith(2, '/api/desktop-updates/install', { version: latest.version });
});
