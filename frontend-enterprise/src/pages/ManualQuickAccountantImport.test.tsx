// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { I18nProvider } from '@/i18n';
import ManualQuickAccountantImport from './ManualQuickAccountantImport';
import type { ShopRun } from './shopSyncReports';
vi.mock('@/api/client', () => ({ TENANT_ID: 'tenant', api: { uploadFile: vi.fn() } }));
afterEach(() => { cleanup(); vi.resetAllMocks(); });
it('requires explicit ownership confirmation and archives the selected file to the original task', async () => {
  vi.mocked(api.uploadFile).mockResolvedValue({ status: 'succeeded' });
  const changed = vi.fn();
  render(<I18nProvider><ManualQuickAccountantImport disabled={false} run={{ id: 'run', start_date: '2026-12-10', end_date: '2026-12-10' } as ShopRun} onImported={changed} /></I18nProvider>);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: '导入报表' }));
  const file = new File(['report'], 'report.xlsx');
  await user.upload(screen.getByLabelText('快计师原始 Excel 报表'), file);
  expect((screen.getByRole('button', { name: '确认并归档' }) as HTMLButtonElement).disabled).toBe(true);
  await user.click(screen.getByRole('checkbox'));
  await user.click(screen.getByRole('button', { name: '确认并归档' }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(api.uploadFile).toHaveBeenCalledWith(expect.stringContaining('/runs/run/manual-quick-accountant?tenant_id=tenant'), file);
});
