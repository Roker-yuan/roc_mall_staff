// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { setEnterpriseAuthSession } from '@/auth';
import { I18nProvider } from '@/i18n';
import AccountProfile from './AccountProfile';
import AppHeader from './AppHeader';

vi.mock('@/api/client', () => ({ api: { get: vi.fn(), delete: vi.fn() } }));
vi.mock('@/components/ui/app-toast', () => ({ notify: { success: vi.fn(), error: vi.fn() } }));
afterEach(() => { cleanup(); localStorage.clear(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it('uploads and removes the profile avatar while keeping the sidebar in sync', async () => {
  const user = { id: 'fixture', tenant_id: 'fixture', username: 'fixture', display_name: '头像测试', role: 'admin' as const };
  setEnterpriseAuthSession({ token: 'fixture-token', user });
  let configured = false;
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => 'blob:avatar-fixture');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  vi.stubGlobal('fetch', vi.fn(async (_url, options) => {
    if (options?.method === 'PUT') configured = true;
    return { ok: true, blob: async () => new Blob(['fixture'], { type: 'image/png' }) };
  }));
  vi.mocked(api.get).mockImplementation(async () => ({ ...user, avatar_url: configured ? '/api/auth/me/avatar' : undefined }));
  vi.mocked(api.delete).mockImplementation(async () => { configured = false; });
  render(<I18nProvider><AppHeader accountOnly /><AccountProfile /></I18nProvider>);
  expect(screen.queryByRole('button', { name: '移除头像' })).toBeNull();
  await userEvent.upload(screen.getByLabelText('选择头像图片'), new File(['fixture'], 'avatar.png', { type: 'image/png' }));
  await screen.findByRole('button', { name: '移除头像' });
  await waitFor(() => expect(screen.getByRole('button', { name: '账户菜单' }).querySelector('img')).not.toBeNull());
  expect(screen.getByAltText('当前头像')).toBeTruthy();
  await userEvent.click(screen.getByRole('button', { name: '移除头像' }));
  await waitFor(() => expect(screen.queryByAltText('当前头像')).toBeNull());
  await waitFor(() => expect(screen.getByRole('button', { name: '账户菜单' }).querySelector('img')).toBeNull());
  expect(api.delete).toHaveBeenCalledWith('/api/auth/me/avatar');
});
