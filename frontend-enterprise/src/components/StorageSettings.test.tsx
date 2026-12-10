// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { I18nProvider } from '@/i18n';
import StorageSettings from './StorageSettings';

vi.mock('@/api/client', () => ({ api: { get: vi.fn(), put: vi.fn(), post: vi.fn() } }));
const current = { directory: 'C:\\StaffDeck', default_directory: 'C:\\StaffDeck', can_configure: true, can_save_locally: true, can_browse: true };
beforeEach(() => { vi.resetAllMocks(); vi.mocked(api.get).mockResolvedValue(current); });
afterEach(cleanup);
function setup() { render(<I18nProvider><StorageSettings /></I18nProvider>); }

it('saves a selected directory only after explicit confirmation', async () => {
  vi.mocked(api.post).mockResolvedValue({ directory: 'D:\\报表' });
  vi.mocked(api.put).mockResolvedValue({ ...current, directory: 'D:\\报表' });
  setup();
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: '选择文件夹' }));
  await screen.findByDisplayValue('D:\\报表');
  expect(api.put).not.toHaveBeenCalled();
  await user.click(screen.getByRole('checkbox', { name: '同时迁移已有报表' }));
  await user.click(screen.getByRole('button', { name: '保存并使用' }));
  expect(api.put).toHaveBeenCalledWith('/api/desktop-storage', { directory: 'D:\\报表' });
  expect(await screen.findByText('存储位置已更新，新报表将保存到此处。')).toBeTruthy();
});

it('keeps the current directory when selection is cancelled', async () => {
  vi.mocked(api.post).mockResolvedValue({ directory: null });
  setup();
  await userEvent.click(await screen.findByRole('button', { name: '选择文件夹' }));
  await waitFor(() => expect((screen.getByRole('button', { name: '选择文件夹' }) as HTMLButtonElement).disabled).toBe(false));
  expect((screen.getByLabelText('默认存储位置') as HTMLInputElement).value).toBe(current.directory);
  expect(api.put).not.toHaveBeenCalled();
});

it('shows validation failures and keeps the edited path available to correct', async () => {
  vi.mocked(api.put).mockRejectedValue(new Error('无法写入此文件夹'));
  setup();
  const user = userEvent.setup();
  const input = await screen.findByLabelText('默认存储位置');
  await user.clear(input); await user.type(input, 'D:\\只读');
  await user.click(screen.getByRole('checkbox', { name: '同时迁移已有报表' }));
  await user.click(screen.getByRole('button', { name: '保存并使用' }));
  expect(await screen.findByRole('alert')).toBeTruthy();
  expect((input as HTMLInputElement).value).toBe('D:\\只读');
});

it('migrates existing reports by default and displays completion progress', async () => {
  let completed = false;
  const job = { id: 'migration', status: 'copying', total: 2, completed: 0, destination: 'D:\\报表', message: '' };
  vi.mocked(api.post).mockResolvedValue(job);
  vi.mocked(api.get).mockImplementation(async path => {
    if (path.endsWith('/migration')) { completed = true; return { ...job, status: 'completed', completed: 2, message: '迁移完成，共处理 2 份报表。' }; }
    return completed ? { ...current, directory: job.destination, migration: { ...job, status: 'completed', message: '迁移完成，共处理 2 份报表。' } } : current;
  });
  setup();
  const user = userEvent.setup();
  const input = await screen.findByLabelText('默认存储位置');
  await user.clear(input); await user.type(input, job.destination);
  expect(screen.getByRole('checkbox', { name: '同时迁移已有报表' }).getAttribute('aria-checked')).toBe('true');
  await user.click(screen.getByRole('button', { name: '保存并迁移' }));
  expect(api.post).toHaveBeenCalledWith('/api/desktop-storage/migration', { directory: job.destination });
  expect(await screen.findByRole('progressbar', { name: '报表迁移进度' })).toBeTruthy();
  expect(await screen.findByText('迁移完成，共处理 2 份报表。')).toBeTruthy();
  expect(api.put).not.toHaveBeenCalled();
});
