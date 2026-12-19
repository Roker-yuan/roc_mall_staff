// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { setEnterpriseAuthSession } from '@/auth';
import { api } from '@/api/client';
import { I18nProvider } from '@/i18n';
import { useWorkspacePreferences } from '@/lib/workspace-preferences';
import AboutProduct from '@/components/AboutProduct';
import GeneralSettings from './GeneralSettings';

vi.mock('@/api/client', () => ({ api: { get: vi.fn(), put: vi.fn() } }));
beforeEach(() => {
  localStorage.clear(); vi.resetAllMocks();
  vi.mocked(api.get).mockResolvedValue({ auto_download: false, can_configure: true });
});
afterEach(cleanup);
function Probe() {
  const { preferences } = useWorkspacePreferences();
  return <output aria-label="有效偏好">{preferences.collectionDays}/{preferences.historyPageSize}</output>;
}
function setup() { return render(<MemoryRouter><I18nProvider><GeneralSettings /><Probe /></I18nProvider></MemoryRouter>); }
async function choose(user: ReturnType<typeof userEvent.setup>, label: string, option: string) {
  screen.getByRole('combobox', { name: label }).focus();
  await user.keyboard('{Enter}');
  await user.click(await screen.findByRole('option', { name: option }));
}

it('管理员的通用设置保留基本信息，不加载会员订阅', async () => {
  setEnterpriseAuthSession({ token: 'fixture-token', user: {
    id: 'user', username: 'fixture', tenant_id: 'tenant', role: 'admin',
  } });
  setup();
  expect(await screen.findByRole('heading', { name: '基本信息' })).toBeTruthy();
  expect(screen.getByRole('heading', { name: '工作偏好' })).toBeTruthy();
  expect(screen.queryByText('订阅信息')).toBeNull();
  expect(api.get).not.toHaveBeenCalledWith(expect.stringContaining('/api/enterprise/subscription'));
});

it('persists date and pagination choices across reopen and resets defaults', async () => {
  HTMLElement.prototype.scrollIntoView = vi.fn();
  const user = userEvent.setup();
  const view = setup();
  await choose(user, '默认采集日期', '近 7 天');
  await choose(user, '采集记录每页条数', '20 条 / 页');
  expect(screen.getByLabelText('有效偏好').textContent).toBe('7/20');
  view.unmount(); setup();
  expect(screen.getByLabelText('有效偏好').textContent).toBe('7/20');
  await user.click(screen.getByRole('button', { name: '恢复默认偏好' }));
  expect(screen.getByLabelText('有效偏好').textContent).toBe('1/8');
});

it('updates the existing desktop download preference without starting an installer', async () => {
  vi.mocked(api.put).mockResolvedValue({ auto_download: true, can_configure: true });
  setup();
  const toggle = screen.getByRole('switch', { name: '自动下载更新' });
  await waitFor(() => expect((toggle as HTMLButtonElement).disabled).toBe(false));
  await userEvent.click(toggle);
  await waitFor(() => expect(toggle.getAttribute('aria-checked')).toBe('true'));
  expect(api.put).toHaveBeenCalledWith('/api/desktop-updates/preferences', { auto_download: true });
});

it('keeps the previous update choice and shows a retryable failure', async () => {
  vi.mocked(api.put).mockRejectedValue(new Error('保存失败，请重试'));
  setup();
  const toggle = screen.getByRole('switch', { name: '自动下载更新' });
  await waitFor(() => expect((toggle as HTMLButtonElement).disabled).toBe(false));
  await userEvent.click(toggle);
  expect(await screen.findByRole('alert')).toBeTruthy();
  expect(toggle.getAttribute('aria-checked')).toBe('false');
});

it('opens the existing version and update dialog from general settings', async () => {
  vi.mocked(api.get).mockImplementation(async path => path.endsWith('/preferences')
    ? { auto_download: false, can_configure: true }
    : { version: 'v0.1.9-beta.13', edition: 'development', can_update: false, latest: null });
  render(<MemoryRouter><I18nProvider><GeneralSettings /><AboutProduct /></I18nProvider></MemoryRouter>);
  const scroll = vi.fn();
  screen.getByRole('heading', { name: '应用更新' }).scrollIntoView = scroll;
  await userEvent.click(screen.getByRole('button', { name: '版本与更新' }));
  expect(await screen.findByRole('dialog', { name: '知鹭 ZHERON' })).toBeTruthy();
  expect(await screen.findByText('v0.1.9-beta.13')).toBeTruthy();
  await userEvent.click(screen.getByRole('link', { name: '前往通用设置管理自动下载更新' }));
  expect(scroll).toHaveBeenCalled();
  expect(screen.getByRole('switch', { name: '自动下载更新' })).toBeTruthy();
});

it('does not enable unsupported desktop updates', async () => {
  vi.mocked(api.get).mockResolvedValue({ auto_download: false, can_configure: false });
  setup();
  await screen.findByText('请在已安装的桌面端使用管理员账号配置自动更新。');
  expect((screen.getByRole('switch', { name: '自动下载更新' }) as HTMLButtonElement).disabled).toBe(true);
});
