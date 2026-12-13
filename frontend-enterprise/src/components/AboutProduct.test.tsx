// @vitest-environment jsdom

import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { MemoryRouter } from 'react-router-dom';
import { api } from '@/api/client';
import AboutProduct from './AboutProduct';
import { notify } from '@/components/ui/app-toast';

vi.mock('@/api/client', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('@/components/ui/app-toast', () => ({ notify: { info: vi.fn() } }));
beforeEach(() => vi.resetAllMocks());
afterEach(cleanup);

it('shows compatible releases from the sidebar and installs and restarts the Mac app only after a click', async () => {
  const latest = { version: 'v0.1.9-beta.3', prerelease: true, update_available: true, published_at: '2026-12-06T00:00:00Z' };
  const job = { version: latest.version, status: 'downloading', received: 2, total: 4, message: null };
  let downloaded = false;
  vi.mocked(api.get).mockImplementation(async (path) => {
    if (path.endsWith('/preferences')) return { auto_download: false, can_configure: true };
    if (path.endsWith('/info')) return { version: 'v0.1.9-beta.2', edition: 'macos', can_update: true, latest };
    return downloaded ? { ...job, status: 'ready', received: 4 } : null;
  });
  vi.mocked(api.post).mockImplementation(async (path) => {
    if (path.endsWith('/download')) { downloaded = true; return job; }
    return { opened: true };
  });
  const user = userEvent.setup();
  render(<MemoryRouter><AboutProduct /></MemoryRouter>);

  await user.click(screen.getByRole('button', { name: '关于 ZHERON 和更新' }));
  expect(await screen.findByRole('dialog', { name: '知鹭 ZHERON' })).toBeTruthy();
  expect(await screen.findByText('v0.1.9-beta.2')).toBeTruthy();
  expect(screen.getByText(latest.version)).toBeTruthy();
  await user.click(screen.getByRole('button', { name: '下载更新' }));
  expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('50');
  const installer = await screen.findByRole('button', { name: '立即重启' }, { timeout: 2500 });
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(screen.getByText('新版已就绪，请保存工作后重启 ZHERON。')).toBeTruthy();
  await user.click(installer);
  expect(await screen.findByText('正在重启 ZHERON，新版将在重启后生效。')).toBeTruthy();
  expect(api.post).toHaveBeenNthCalledWith(2, '/api/desktop-updates/install', { version: latest.version });
});


it('links to general settings without duplicating the auto-download switch', async () => {
  vi.mocked(api.get).mockImplementation(async path => {
    if (path.endsWith('/preferences')) return { auto_download: false, can_configure: true };
    return { version:'v0.1.9-beta.2',edition:'macos',can_update:true,latest:null };
  });
  const user = userEvent.setup();
  render(<MemoryRouter><AboutProduct /></MemoryRouter>);
  await user.click(screen.getByRole('button', {name:'关于 ZHERON 和更新'}));
  expect(screen.queryByRole('switch')).toBeNull();
  const link = screen.getByRole('link', { name: '前往通用设置管理自动下载更新' });
  expect(link.getAttribute('href')).toBe('/enterprise/settings#application-updates');
  await user.click(link);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(api.put).not.toHaveBeenCalled();
  expect(api.post).not.toHaveBeenCalled();
});

it('announces a completed background download while the version dialog is closed', async () => {
  vi.mocked(api.get).mockImplementation(async path => path.endsWith('/preferences')
    ? {auto_download:true,can_configure:true}
    : {version:'v0.1.9-beta.3',status:'ready',received:4,total:4,message:null});
  render(<MemoryRouter><AboutProduct /></MemoryRouter>);
  await vi.waitFor(() => expect(notify.info).toHaveBeenCalled(), {timeout:2500});
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(api.post).not.toHaveBeenCalled();
});

it('offers a single restart from the Mac notification without opening an installer', async () => {
  const version = 'v0.1.9-beta.22';
  vi.mocked(api.get).mockImplementation(async path => path.endsWith('/preferences')
    ? { auto_download: true, can_configure: true }
    : { version, status: 'ready', restart_ready: true, received: 4, total: 4, message: null });
  render(<MemoryRouter><AboutProduct /></MemoryRouter>);
  await vi.waitFor(() => expect(notify.info).toHaveBeenCalled(), { timeout: 2500 });
  expect(api.post).not.toHaveBeenCalled();
  const action = vi.mocked(notify.info).mock.calls[0][1]?.action;
  expect(action).toMatchObject({ label: '立即重启' });
  if (action && typeof action === 'object' && 'onClick' in action) {
    await action.onClick({} as React.MouseEvent<HTMLButtonElement>);
  }
  expect(api.post).toHaveBeenCalledWith('/api/desktop-updates/install', { version });
  expect(screen.queryByRole('dialog')).toBeNull();
});
