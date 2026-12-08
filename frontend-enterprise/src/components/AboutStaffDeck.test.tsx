// @vitest-environment jsdom

import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { api } from '@/api/client';
import AboutStaffDeck from './AboutStaffDeck';
import { notify } from '@/components/ui/app-toast';

vi.mock('@/api/client', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('@/components/ui/app-toast', () => ({ notify: { info: vi.fn() } }));
beforeEach(() => vi.resetAllMocks());
afterEach(cleanup);

it('shows compatible releases from the sidebar and opens the installer after verification', async () => {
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


it('saves auto download preference without opening an installer', async () => {
  vi.mocked(api.get).mockImplementation(async path => {
    if (path.endsWith('/preferences')) return { auto_download: false, can_configure: true };
    return { version:'v0.1.9-beta.2',edition:'macos',can_update:true,latest:null };
  });
  vi.mocked(api.put).mockResolvedValue({ auto_download:true, can_configure:true });
  const user = userEvent.setup();
  render(<AboutStaffDeck />);
  await user.click(screen.getByRole('button', {name:'关于 StaffDeck 和更新'}));
  const toggle = await screen.findByRole('switch', {name:'自动下载更新'});
  await user.click(toggle);
  expect(api.put).toHaveBeenCalledWith('/api/desktop-updates/preferences', {auto_download:true});
  expect(api.post).not.toHaveBeenCalled();
});

it('announces a completed background download while the version dialog is closed', async () => {
  vi.mocked(api.get).mockImplementation(async path => path.endsWith('/preferences')
    ? {auto_download:true,can_configure:true}
    : {version:'v0.1.9-beta.3',status:'ready',received:4,total:4,message:null});
  render(<AboutStaffDeck />);
  await vi.waitFor(() => expect(notify.info).toHaveBeenCalled(), {timeout:2500});
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(api.post).not.toHaveBeenCalled();
});
