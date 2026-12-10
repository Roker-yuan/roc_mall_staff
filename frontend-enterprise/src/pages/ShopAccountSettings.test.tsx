// @vitest-environment jsdom
import { cleanup, render as baseRender, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ReactElement } from 'react';
import { I18nProvider } from '@/i18n';
import { api } from '@/api/client';
import ShopAccountSettings from './ShopAccountSettings';

function render(ui: ReactElement) { return baseRender(ui, { wrapper: I18nProvider }); }

vi.mock('@/api/client', () => ({ TENANT_ID: 'tenant', api: { get: vi.fn(), put: vi.fn(), post: vi.fn() } }));
afterEach(() => { cleanup(); vi.resetAllMocks(); });

describe('shop-specific settings', () => {
  it.each(['天猫', '抖音', '京东', '拼多多'])('shows the selected %s shop and saves only to its profile', async platformLabel => {
    vi.mocked(api.get).mockImplementation(async path => path.includes('tmall-settings')
      ? { quick_accountant_export_password_configured: false } : { username: 'shop-a', password_configured: false });
    vi.mocked(api.put).mockResolvedValue({ username: 'shop-a', password_configured: true });
    render(<ShopAccountSettings shop={{ profile_id: 'a', shop_name: '甲店' }} tmall={platformLabel === '天猫'} platformLabel={platformLabel} onChanged={() => {}} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: '设置' }));
    const dialog = within(screen.getByRole('dialog', { name: '店铺设置' }));
    await dialog.findByDisplayValue('shop-a');
    expect(dialog.getByText('甲店')).toBeTruthy();
    expect(Boolean(dialog.queryByRole('tab', { name: '报表导出' }))).toBe(platformLabel === '天猫');
    await user.type(dialog.getByLabelText('登录密码'), 'Fixture123');
    await user.click(dialog.getByRole('button', { name: '保存登录设置' }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/enterprise/shop-sync/connections/a/login-settings?tenant_id=tenant', {
      username: 'shop-a', password: 'Fixture123', clear_password: false,
    }));
    await waitFor(() => expect((dialog.getByLabelText('登录密码') as HTMLInputElement).value).toBe(''));
  });

  it('discards previous shop drafts when selecting another shop', async () => {
    vi.mocked(api.get).mockImplementation(async path => ({ username: path.includes('/a/') ? 'account-a' : 'account-b', password_configured: false }));
    const { rerender } = render(<ShopAccountSettings key="a" shop={{ profile_id: 'a', shop_name: '甲店' }} platformLabel="抖音" tmall={false} onChanged={() => {}} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: '设置' }));
    await screen.findByDisplayValue('account-a');
    await user.type(screen.getByLabelText('登录密码'), 'Unsaved123');
    rerender(<ShopAccountSettings key="b" shop={{ profile_id: 'b', shop_name: '乙店' }} platformLabel="抖音" tmall={false} onChanged={() => {}} />);
    expect(screen.queryByRole('dialog')).toBeNull();
    await user.click(screen.getByRole('button', { name: '设置' }));
    await screen.findByDisplayValue('account-b');
    expect((screen.getByLabelText('登录密码') as HTMLInputElement).value).toBe('');
    expect(screen.queryByText('甲店')).toBeNull();
  });

  it('keeps drafts across tabs and requires shop-specific unbind confirmation', async () => {
    vi.mocked(api.get).mockResolvedValue({ username: 'shop-a', password_configured: true });
    const changed = vi.fn();
    vi.mocked(api.post).mockResolvedValue(undefined);
    render(<ShopAccountSettings shop={{ profile_id: 'a', shop_name: '甲店' }} platformLabel="京东" tmall={false} onChanged={changed} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: '设置' }));
    await screen.findByDisplayValue('shop-a');
    await user.type(screen.getByLabelText('登录密码'), 'Unsaved123');
    await user.click(screen.getByRole('tab', { name: '店铺管理' }));
    await user.click(screen.getByRole('button', { name: '解绑店铺' }));
    expect(api.post).not.toHaveBeenCalled();
    expect(screen.getByText('确认解绑「甲店」？')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '取消' }));
    await user.click(screen.getByRole('tab', { name: '登录账号' }));
    expect((screen.getByLabelText('登录密码') as HTMLInputElement).value).toBe('Unsaved123');
    await user.click(screen.getByRole('tab', { name: '店铺管理' }));
    await user.click(screen.getByRole('button', { name: '解绑店铺' }));
    await user.click(screen.getByRole('button', { name: '确认解绑' }));
    await waitFor(() => expect(changed).toHaveBeenCalledOnce());
    expect(api.post).toHaveBeenCalledWith('/api/enterprise/shop-sync/connections/a/unbind?tenant_id=tenant', {});
  });
});
