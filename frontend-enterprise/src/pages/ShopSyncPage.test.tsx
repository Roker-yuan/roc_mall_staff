// @vitest-environment jsdom

import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/api/client';
import { ShopPlatform, ShopReportKind } from '@/enums/shopSync';
import { I18nProvider } from '@/i18n';
import ShopSyncPage, { type PlatformDefinition } from './ShopSyncPage';
import { douyinReports, externalReports, pinduoduoReports, periodText, shanghaiDay, shanghaiTime, type ShopRun } from './shopSyncReports';

vi.mock('@/components/AppHeader', () => ({ default: () => null }));
vi.mock('@/api/client', () => ({
  TENANT_ID: 'tenant',
  api: { get: vi.fn(), delete: vi.fn(), post: vi.fn(), put: vi.fn(), blob: vi.fn() },
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function history(rows: object[] = [], active: object | null = null, total = rows.length) {
  return { items: rows, total, active_run: active, latest_run: rows[0] ?? null };
}

const desktopPlatforms: PlatformDefinition[] = [
  { id: ShopPlatform.Tmall, binding_enabled: true, collection_enabled: true,
    report_kinds: [ShopReportKind.Orders, ShopReportKind.Refunds, ...externalReports], report_groups: [] },
  { id: ShopPlatform.Douyin, binding_enabled: true, collection_enabled: true, report_kinds: [...douyinReports], report_groups: [] },
  { id: ShopPlatform.JD, binding_enabled: true, collection_enabled: true,
    report_kinds: [ShopReportKind.JDOrders, ShopReportKind.JDShangzhiProducts, ShopReportKind.JDShangzhiProductsSPU], report_groups: [] },
  { id: ShopPlatform.Pinduoduo, binding_enabled: true, collection_enabled: true, report_kinds: pinduoduoReports,
    report_groups: [{ id: 'orders', name: '订单明细', description: '订单编号和支付金额' }] },
];

function mockShopGet(other: (path: string) => Promise<unknown>, catalog = desktopPlatforms) {
  vi.mocked(api.get).mockImplementation((path) => path.includes('/shop-sync/platforms?') ? Promise.resolve(catalog) : other(path));
}

describe('ShopSyncPage', () => {
  it('confirms deletion and refreshes history without offering deletion for active runs', async () => {
    const shop = { profile_id: 'store', shop_name: '测试店', login_state: 'connected' };
    const run = { id: 'done', connection_id: 'store', start_date: '2026-12-05', end_date: '2026-12-05',
      status: 'succeeded', report_kind: 'quick_accountant_orders', reports: [] };
    const active = { ...run, id: 'active', status: 'running' };
    let deleted = false;
    mockShopGet(path => Promise.resolve(path.includes('/connections') ? [shop]
      : path.includes('/runs/history') ? history(deleted ? [active] : [run, active], active) : null));
    vi.mocked(api.delete).mockImplementationOnce(async () => { deleted = true; });
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    await userEvent.click(await screen.findByRole('button', { name: '删除' }));
    await userEvent.click(screen.getByRole('button', { name: '取消' }));
    expect(api.delete).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: '删除' }));
    await userEvent.click(screen.getByRole('button', { name: '确认删除' }));
    expect(api.delete).toHaveBeenCalledWith('/api/enterprise/shop-sync/runs/done?tenant_id=tenant');
    await screen.findByText('共 1 条');
    expect(screen.queryByRole('button', { name: '删除' })).toBeNull();
  });

  it('saves a local archive download through the configured storage instead of the browser', async () => {
    const shop = { profile_id: 'local-shop', shop_name: '存储测试店', login_state: 'connected' };
    const run = { id: 'stored-run', connection_id: shop.profile_id, start_date: '2026-12-05', end_date: '2026-12-05',
      status: 'succeeded', report_kind: 'quick_accountant_orders', reports: [{ kind: 'quick_accountant_orders', row_count: 0, extension: '.xlsx' }] };
    mockShopGet(path => Promise.resolve(path === '/api/desktop-storage' ? { can_save_locally: true }
      : path.includes('/connections') ? [shop] : path.includes('/runs/history') ? history([run]) : null));
    vi.mocked(api.post).mockResolvedValue({ path: 'D:\\ZHERON\\downloads\\report.xlsx' });
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    await userEvent.click(await screen.findByRole('button', { name: '下载快计师订单报表' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/enterprise/shop-sync/runs/stored-run/reports/quick_accountant_orders/save?tenant_id=tenant'));
    expect(api.blob).not.toHaveBeenCalled();
  });

  it('applies saved collection dates and history page size to the shop screen', async () => {
    const key = 'staffdeck-workspace-preferences:["",""]';
    localStorage.setItem(key, JSON.stringify({ collectionDays: 7, historyPageSize: 20 }));
    try {
      mockShopGet(path => Promise.resolve(path.includes('/connections')
        ? [{ profile_id: 'preferences-shop', shop_name: '偏好测试店', login_state: 'connected' }]
        : path.includes('/runs/history') ? history([], null, 21) : null));
      render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
      await screen.findByText('偏好测试店');
      const tmall = within(screen.getByRole('tabpanel', { name: '天猫' }));
      expect((tmall.getByLabelText('开始日期') as HTMLInputElement).value).toBe(shanghaiDay(7));
      expect((tmall.getByLabelText('结束日期') as HTMLInputElement).value).toBe(shanghaiDay(1));
      await tmall.findByText('第 1 / 2 页');
      expect(vi.mocked(api.get).mock.calls.some(([path]) => path.includes('page_size=20'))).toBe(true);
    } finally { localStorage.removeItem(key); }
  });

  it.each([['required', false], ['unbound', true]])('uses the native client for quick-accountant with browser state %s', async (login_state, disabled) => {
    HTMLElement.prototype.scrollIntoView = vi.fn();
    mockShopGet(path => Promise.resolve(path.includes('/connections')
      ? [{ profile_id: 'shop-native', shop_name: '原生店铺', login_state }]
      : path.includes('/runs/history') ? history() : null));
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    await screen.findByText('原生店铺');
    const user = userEvent.setup();
    const selector = screen.getByRole('combobox', { name: '报表类型' });
    selector.focus();
    await user.keyboard('{Enter}');
    await user.click(await screen.findByRole('option', { name: '快计师订单报表' }));
    await waitFor(() => expect((screen.getByRole('button', { name: '采集所选报表' }) as HTMLButtonElement).disabled).toBe(disabled));
    if (!disabled) expect(screen.getByText(/通过本机千牛客户端自动采集/)).toBeTruthy();
  });

  it('binds JD and Pinduoduo independently while preserving the Tmall date selection', async () => {
    const shop = { profile_id: 'tmall-store', shop_name: '天猫测试店', login_state: 'connected' };
    mockShopGet((path) => Promise.resolve(
      path.includes('/connections') ? (path.includes('platform=') ? [] : [shop])
        : path.includes('/runs/history') ? history() : null,
    ));
    vi.mocked(api.post).mockImplementation(async (path) => ({
      id: path.includes('platform=jd') ? 'jd-binding' : 'pinduoduo-binding',
      state: 'waiting_scan', connection_id: null, error: null,
    }));
    const user = userEvent.setup();
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    await screen.findByText('天猫测试店');
    const tmall = within(screen.getByRole('tabpanel', { name: '天猫' }));
    const startDate = tmall.getByLabelText('开始日期') as HTMLInputElement;
    const endDate = tmall.getByLabelText('结束日期') as HTMLInputElement;
    await user.clear(startDate);
    await user.type(startDate, '2024-01-15');
    expect(startDate.value).toBe('2024-01-15');
    expect(endDate.value).not.toBe(startDate.value);

    await user.click(screen.getByRole('tab', { name: '京东' }));
    const jd = within(screen.getByRole('tabpanel', { name: '京东' }));
    await waitFor(() => expect((jd.getByRole('button', { name: '店铺绑定' }) as HTMLButtonElement).disabled).toBe(false));
    await user.click(jd.getByRole('button', { name: '店铺绑定' }));
    expect(api.post).toHaveBeenCalledWith('/api/enterprise/shop-sync/bindings?tenant_id=tenant&platform=jd');
    expect(await jd.findByText('请在京麦窗口登录要绑定的店铺')).toBeTruthy();
    expect(jd.getByRole('heading', { name: '发起采集' })).toBeTruthy();
    expect(jd.getByRole('combobox', { name: '报表类型' }).textContent).toContain('京麦订单明细');

    const pinduoduoTab = screen.getByRole('tab', { name: '拼多多' });
    await user.click(pinduoduoTab);
    expect(pinduoduoTab.getAttribute('aria-selected')).toBe('true');
    const pinduoduo = within(screen.getByRole('tabpanel', { name: '拼多多' }));
    const pinduoduoBinding = pinduoduo.getByRole<HTMLButtonElement>('button', { name: '店铺绑定' });
    await waitFor(() => expect(pinduoduoBinding.disabled).toBe(false));
    await user.click(pinduoduoBinding);
    expect(api.post).toHaveBeenCalledWith('/api/enterprise/shop-sync/bindings?tenant_id=tenant&platform=pinduoduo');
    expect(await pinduoduo.findByText('请在拼多多商家后台登录要绑定的店铺')).toBeTruthy();
    expect(pinduoduo.getByRole('heading', { name: '发起采集' })).toBeTruthy();
    expect(pinduoduo.getByRole<HTMLButtonElement>('button', { name: '自动采集报表' }).disabled).toBe(true);

    await user.click(screen.getByRole('tab', { name: '天猫' }));
    await screen.findByRole('button', { name: '打开登录窗口' });
    expect((tmall.getByLabelText('开始日期') as HTMLInputElement).value).toBe('2024-01-15');
    expect(api.post).toHaveBeenCalledTimes(2);
  });

  it('offers Mac Tmall collection and limits Douyin to its supported report', async () => {
    const macos = desktopPlatforms.map((item) => ({
      ...item,
      collection_enabled: item.id === 'tmall' || item.id === 'douyin',
      report_kinds: item.id === 'tmall' ? [ShopReportKind.Orders, ShopReportKind.Refunds]
        : item.id === 'douyin' ? [ShopReportKind.Orders] : [],
    }));
    const shop = { profile_id: 'tmall-store', shop_name: '天猫测试店', login_state: 'connected' };
    mockShopGet((url) => Promise.resolve(
      url.includes('/connections') ? (url.includes('platform=') ? [] : [shop])
        : url.includes('/runs/history') ? history() : null,
    ), macos);
    const user = userEvent.setup();
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    await user.click(await screen.findByRole('tab', { name: '抖音' }));
    const douyin = within(await screen.findByRole('tabpanel', { name: '抖音' }));
    expect(await douyin.findByRole('button', { name: '店铺绑定' })).toBeTruthy();
    HTMLElement.prototype.scrollIntoView = vi.fn();
    douyin.getByRole('combobox', { name: '报表类型' }).focus();
    await user.keyboard('{Enter}');
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual(['抖店订单报表']);
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('tab', { name: '天猫' }));
    const tmall = within(screen.getByRole('tabpanel', { name: '天猫' }));
    expect(await tmall.findByRole('button', { name: '店铺绑定' })).toBeTruthy();
    expect(tmall.getByRole('button', { name: '同步订单和退款' })).toBeTruthy();
    expect(tmall.getByRole('button', { name: '设置' })).toBeTruthy();
  });

  it('starts automatic Douyin orders collection and shows when the platform requires verification', async () => {
    const shop = { profile_id: 'douyin-store', shop_name: '抖店测试店', account_name: '测试客服', login_state: 'connected' };
    const run = { id: 'd-run', connection_id: shop.profile_id, start_date: '2026-12-05', end_date: '2026-12-05',
      status: 'waiting_platform_download', report_kind: 'orders', reports: [] };
    let submitted = false;
    mockShopGet((url) => Promise.resolve(
      url.includes('/connections') ? (url.includes('platform=douyin') ? [shop] : [])
        : url.includes('/runs/history') ? (submitted ? history([run], run) : history()) : null,
    ));
    vi.mocked(api.post).mockImplementation(async () => { submitted = true; return run; });
    const user = userEvent.setup();
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    await user.click(screen.getByRole('tab', { name: '抖音' }));
    await screen.findByText('测试客服');
    const button = screen.getByRole('button', { name: '自动采集订单' }) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(false));
    await user.click(button);
    expect(api.post).toHaveBeenCalledWith('/api/enterprise/shop-sync/runs?tenant_id=tenant&platform=douyin',
      expect.objectContaining({ connection_id: shop.profile_id, report_kind: 'orders' }));
    await within(screen.getByRole('complementary')).findByText('等待抖店验证');
    expect(button.disabled).toBe(true);
  });

  it('downloads the original Douyin archive from the operation cell', async () => {
    const shop = { profile_id: 'douyin-store', shop_name: '抖店测试店', login_state: 'connected' };
    const run = { id: 'd-run', connection_id: shop.profile_id, start_date: '2026-12-05', end_date: '2026-12-05',
      status: 'succeeded', report_kind: 'orders', reports: [{ kind: 'orders', row_count: 0, extension: '.zip' }] };
    mockShopGet((url) => Promise.resolve(
      url.includes('/connections') ? (url.includes('platform=douyin') ? [shop] : [])
        : url.includes('/runs/history') ? history([run]) : null,
    ));
    vi.mocked(api.blob).mockResolvedValue(new Blob(['original report'], { type: 'application/zip' }));
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL() { return 'blob:report'; }
      static revokeObjectURL() {}
    });
    const delivered = vi.fn();
    const anchor = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      delivered(this.download);
    });
    try {
      const user = userEvent.setup();
      render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
      await user.click(screen.getByRole('tab', { name: '抖音' }));
      const table = within(await screen.findByRole('table'));
      const row = (await table.findByText('已归档')).closest('tr')!;
      const operation = within(within(row).getAllByRole('cell').pop()!);
      await user.click(operation.getByRole('button', { name: '下载抖店订单报表' }));
      expect(api.blob).toHaveBeenCalledWith('/api/enterprise/shop-sync/runs/d-run/reports/orders?tenant_id=tenant&platform=douyin');
      expect(delivered).toHaveBeenCalledWith(expect.stringMatching(/抖店订单报表-2026-12-05-2026-12-05\.zip$/));
    } finally {
      anchor.mockRestore();
      vi.unstubAllGlobals();
    }
  });

  it('binds by scanning without a shop name, follows progress, and selects the authenticated shop', async () => {
    const shop = { profile_id: 'shop-a', shop_name: '扫码识别店铺', account_name: '客服小张', login_state: 'connected' };
    const scanning = { id: 'binding-a', state: 'waiting_scan', shop_name: null, connection_id: null, error: null };
    let complete = false;
    mockShopGet((url) => Promise.resolve(
      url.includes('/bindings/current') && complete
        ? { ...scanning, state: 'succeeded', shop_name: shop.shop_name, connection_id: shop.profile_id }
        : url.includes('/bindings/current') ? null : url.includes('/connections') && complete ? [shop]
          : url.includes('/runs/history') ? history() : [],
    ));
    vi.mocked(api.post).mockResolvedValue(scanning);
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    const bind = await screen.findByRole('button', { name: '店铺绑定' });
    await waitFor(() => expect((bind as HTMLButtonElement).disabled).toBe(false));
    expect(screen.queryByRole('textbox', { name: '千牛店铺名称' })).toBeNull();
    await userEvent.click(bind);
    expect(api.post).toHaveBeenLastCalledWith('/api/enterprise/shop-sync/bindings?tenant_id=tenant');
    const progress = await screen.findByRole('progressbar', { name: '店铺绑定进度' });
    expect(progress.getAttribute('aria-valuetext')).toBe('请在千牛窗口扫码');
    complete = true;
    await screen.findByText('客服小张', {}, { timeout: 3500 });
    const storeSelector = screen.getByRole('combobox', { name: '选择店铺' });
    expect(storeSelector.textContent).toBe('扫码识别店铺');
    const storeActions = within(storeSelector.parentElement!);
    expect(storeActions.getByRole('button', { name: '打开登录窗口' })).toBeTruthy();
    expect(storeActions.getByRole('button', { name: '进入店铺' })).toBeTruthy();
    expect(screen.queryByRole('progressbar')).toBeNull();
  });

  it('saves and clears the export password only for the selected shop', async () => {
    const path = '/api/enterprise/shop-sync/connections/shop-1/tmall-settings?tenant_id=tenant';
    mockShopGet((url) => Promise.resolve(
      url === path ? { quick_accountant_export_password_configured: false }
        : url.includes('/connections') ? [{ profile_id: 'shop-1', shop_name: '测试店', login_state: 'connected' }]
          : url.includes('/runs/history') ? history() : null,
    ));
    vi.mocked(api.put).mockResolvedValueOnce({ quick_accountant_export_password_configured: true })
      .mockResolvedValueOnce({ quick_accountant_export_password_configured: false });
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '设置' }));
    const settings = await screen.findByRole('dialog', { name: '店铺设置' });
    await user.click(within(settings).getByRole('tab', { name: '报表导出' }));
    const dialog = settings;
    const password = within(dialog).getByLabelText('快计师导出密码') as HTMLInputElement;
    await waitFor(() => expect(password.disabled).toBe(false));
    await user.type(password, 'Fixture123');
    await user.click(within(dialog).getByRole('button', { name: '保存导出设置' }));
    expect(api.put).toHaveBeenLastCalledWith(path, { quick_accountant_export_password: 'Fixture123' });
    expect(password.value).toBe('');
    await user.click(await within(dialog).findByRole('button', { name: '清除导出密码' }));
    expect(api.put).toHaveBeenLastCalledWith(path, { quick_accountant_export_password: null });
    await within(dialog).findByText('已清除，快计师采集会恢复手动验证。');
  });

  it('opens the selected connected shop without submitting the login form', async () => {
    const shop = { profile_id: 'shop-1', shop_name: '测试店', login_state: 'connected', open_requested: false };
    let requested = false;
    mockShopGet((path) => Promise.resolve(
      path.includes('/connections') ? [{ ...shop, open_requested: requested }] : path.includes('/runs/history') ? history() : null,
    ));
    vi.mocked(api.post).mockImplementation(async () => {
      requested = true;
      return { ...shop, open_requested: true };
    });
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    const enter = await screen.findByRole('button', { name: '进入店铺' });
    await waitFor(() => expect((enter as HTMLButtonElement).disabled).toBe(false));
    await userEvent.click(enter);
    expect(api.post).toHaveBeenLastCalledWith('/api/enterprise/shop-sync/connection/open?tenant_id=tenant', {
      connection_id: 'shop-1',
    });
    const opening = await screen.findByRole('button', { name: '正在打开店铺' });
    expect((opening as HTMLButtonElement).disabled).toBe(true);
  });

  it('submits a manual sync with a date range and displays downloaded reports', async () => {
    const run = {
      id: 'run-1', connection_id: 'shop-1', start_date: '2026-12-04', end_date: '2026-12-04', status: 'succeeded',
      reports: [
        { kind: 'orders', row_count: 2, extension: '.csv' },
        { kind: 'refunds', row_count: 1, extension: '.csv' },
      ],
    };
    let submitted = false;
    mockShopGet((path) => Promise.resolve(
      path.includes('/connections') ? [{ profile_id: 'shop-1', shop_name: '测试店', login_state: 'connected' }]
        : path.includes('/runs/history') ? history(submitted ? [run] : []) : null,
    ));
    vi.mocked(api.post).mockImplementation(async () => { submitted = true; return run; });
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    const sync = await screen.findByRole('button', { name: '同步订单和退款' });
    await waitFor(() => expect((sync as HTMLButtonElement).disabled).toBe(false));
    await userEvent.click(sync);
    expect(api.post).toHaveBeenCalledWith('/api/enterprise/shop-sync/runs?tenant_id=tenant', {
      start_date: expect.stringMatching(/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/),
      end_date: expect.stringMatching(/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/),
      connection_id: 'shop-1',
    });
    const row = (await screen.findByText('订单 · 2 条')).closest('tr')!;
    const [reportCell, , , actionCell] = within(row).getAllByRole('cell');
    expect(within(reportCell).getByText('退款 · 1 条')).toBeTruthy();
    expect(within(reportCell).queryByRole('button')).toBeNull();
    expect(within(actionCell).getByRole('button', { name: '下载订单' })).toBeTruthy();
    expect(within(actionCell).getByRole('button', { name: '下载退款' })).toBeTruthy();
  });

  it('offers re-login on a paused run without submitting a new date range', async () => {
    const waiting = { id: 'run-1', connection_id: 'shop-1', start_date: '2026-12-04', end_date: '2026-12-04',
      status: 'waiting_login', reports: [] };
    mockShopGet((path) => Promise.resolve(
      path.includes('/connections') ? [{ profile_id: 'shop-1', shop_name: '测试店', login_state: 'required' }]
        : path.includes('/runs/history') ? history([waiting], waiting) : null,
    ));
    vi.mocked(api.post).mockResolvedValue({ profile_id: 'shop-1', shop_name: '测试店', login_state: 'requested' });
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    await userEvent.click(await screen.findByRole('button', { name: '重新登录并补跑' }));
    expect(api.post).toHaveBeenLastCalledWith('/api/enterprise/shop-sync/connection/login?tenant_id=tenant', {
      shop_name: '测试店',
      connection_id: 'shop-1',
    });
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('shows Quick Accountant verification and the archived download in the action column', async () => {
    const quickAccountant = {
      connection_id: 'shop-1', start_date: '2026-12-04', end_date: '2026-12-04',
      report_kind: 'quick_accountant_orders',
    };
    const waiting = { ...quickAccountant, id: 'waiting', status: 'waiting_export_password', reports: [] };
    const archivedRun = { ...quickAccountant, id: 'archived', status: 'succeeded',
      reports: [{ kind: 'quick_accountant_orders', row_count: 0, extension: '.xlsx' }] };
    mockShopGet((path) => Promise.resolve(
      path.includes('/connections') ? [{ profile_id: 'shop-1', shop_name: '测试店', login_state: 'connected' }]
        : path.includes('/runs/history') ? history([waiting, archivedRun], waiting) : null,
    ));
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    await within(await screen.findByRole('complementary')).findByText('等待输入导出密码');
    expect(within(screen.getByRole('complementary')).getByText(/快计师弹窗输入导出密码/)).toBeTruthy();
    const archived = (await screen.findByText('已归档')).closest('tr')!;
    const [reportCell, , , actionCell] = within(archived).getAllByRole('cell');
    expect(reportCell.textContent).toBe('快计师订单报表');
    expect(within(actionCell).getByRole('button', { name: '下载快计师订单报表' })).toBeTruthy();
  });

  it('names each report in an MCP batch and offers downloads for the successful subset', async () => {
    const run = {
      id: 'batch', connection_id: 'shop-1', start_date: '2026-12-04', end_date: '2026-12-04', status: 'failed',
      report_kind: null, report_kinds: ['product_ranking', 'marketing_content'],
      reports: [{ kind: 'product_ranking', row_count: 0, extension: '.xlsx' }],
    };
    mockShopGet((path) => Promise.resolve(
      path.includes('/connections') ? [{ profile_id: 'shop-1', shop_name: '测试店', login_state: 'connected' }]
        : path.includes('/runs/history') ? history([run]) : null,
    ));
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    const table = within(await screen.findByRole('table'));
    expect(table.getByText('已归档 1/2 份')).toBeTruthy();
    expect(table.getByText('内容报表')).toBeTruthy();
    expect(table.getByRole('button', { name: '下载生意参谋商品排行' })).toBeTruthy();
    expect(table.queryByRole('button', { name: '下载内容报表' })).toBeNull();
  });

  it('submits the cost ratio mode as a separate report and displays its archived file', async () => {
    HTMLElement.prototype.scrollIntoView = vi.fn();
    const run = {
      id: 'run-2', connection_id: 'shop-1', start_date: '2026-12-04', end_date: '2026-12-04', status: 'succeeded',
      report_kind: 'marketing_sitewide_cost_ratio',
      reports: [{kind: 'marketing_sitewide_cost_ratio', row_count: 0, extension: '.xlsx'}],
    };
    let submitted = false;
    mockShopGet((path) => Promise.resolve(
      path.includes('/connections') ? [{ profile_id: 'shop-1', shop_name: '测试店', login_state: 'connected' }]
        : path.includes('/runs/history') ? history(submitted ? [run] : []) : null,
    ));
    vi.mocked(api.post).mockImplementation(async () => { submitted = true; return run; });
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    const user = userEvent.setup();
    await waitFor(() => expect((screen.getByRole('button', {name: '同步订单和退款'}) as HTMLButtonElement).disabled).toBe(false));
    const selector = screen.getByRole('combobox', {name: '报表类型'});
    selector.focus();
    await user.keyboard('{Enter}');
    await user.click(await screen.findByRole('option', {name: '货品全站推广（全站费比模式）'}));
    await user.click(screen.getByRole('button', {name: '采集所选报表'}));
    expect(api.post).toHaveBeenLastCalledWith('/api/enterprise/shop-sync/runs?tenant_id=tenant',
      expect.objectContaining({connection_id: 'shop-1', report_kind: 'marketing_sitewide_cost_ratio'}));
    const row = (await within(await screen.findByRole('table')).findByText('已归档')).closest('tr')!;
    const [reportCell, , , actionCell] = within(row).getAllByRole('cell');
    expect(reportCell.textContent).toBe('货品全站推广（全站费比模式）');
    expect(within(actionCell).getByRole('button', {name: '下载货品全站推广（全站费比模式）'}).textContent).toBe('下载');
  });

  it('applies complete Beijing dates and filters the server history without hiding a waiting task', async () => {
    const waiting = { id: 'active', connection_id: 'shop-1', start_date: '2026-12-04', end_date: '2026-12-04',
      status: 'waiting_export_password', report_kind: 'quick_accountant_orders', reports: [] };
    const older = { ...waiting, id: 'older', status: 'succeeded', report_kind: 'marketing_content',
      reports: [{ kind: 'marketing_content', row_count: 0, extension: '.xlsx' }] };
    mockShopGet((path) => Promise.resolve(
      path.includes('/connections') ? [{ profile_id: 'shop-1', shop_name: '测试店', login_state: 'connected' }]
        : path.includes('/runs/history') ? (path.includes('status=attention') ? history([], waiting)
          : path.includes('page=2') ? history([older], waiting, 9) : history([waiting], waiting, 9)) : null,
    ));
    const user = userEvent.setup();
    render(<I18nProvider><ShopSyncPage onLogout={() => {}} /></I18nProvider>);
    await user.click(await screen.findByRole('button', { name: '近 7 天' }));
    const tmall = within(screen.getByRole('tabpanel', { name: '天猫' }));
    expect((tmall.getByLabelText('开始日期') as HTMLInputElement).value).toBe(shanghaiDay(7));
    expect((tmall.getByLabelText('结束日期') as HTMLInputElement).value).toBe(shanghaiDay(1));
    await user.click(await screen.findByRole('button', { name: '下一页' }));
    await within(await screen.findByRole('table')).findByText('内容报表');
    await user.click(screen.getByRole('button', { name: '需处理' }));
    await screen.findByText('没有符合筛选条件的记录。');
    expect(within(screen.getByRole('complementary')).getByText('等待输入导出密码')).toBeTruthy();
    expect((screen.getByRole('button', { name: '同步订单和退款' }) as HTMLButtonElement).disabled).toBe(true);
    expect(api.get).toHaveBeenCalledWith(expect.stringContaining('status=attention&page=1'));
  });

  it('uses Beijing midnight when computing dates and displaying task submission times', () => {
    const now = Date.parse('2026-12-04T16:15:00Z');
    expect(shanghaiDay(1, now)).toBe('2026-12-04');
    expect(shanghaiDay(7, now)).toBe('2026-11-28');
    expect(shanghaiTime('2026-12-04T16:15:00')).toBe('2026/12/05 00:15');
    expect(periodText({ start_date: '2026-12-04', end_date: '2026-12-04' } as ShopRun)).toBe('2026-12-04');
  });
});
