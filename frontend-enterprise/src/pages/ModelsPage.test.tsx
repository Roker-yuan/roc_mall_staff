// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { I18nProvider } from '@/i18n';
import ModelsPage from './ModelsPage';

vi.mock('@/api/client', () => ({ TENANT_ID: 'tenant_a', api: { get: vi.fn(), delete: vi.fn(), post: vi.fn(), put: vi.fn() } }));
const model = { id: 'old-model', name: '旧模型', model: 'gpt-old', api_protocol: 'openai_chat_completions', base_url: 'https://example.com/v1', api_key_masked: 'sk-****', enabled: false, is_default: false };
beforeEach(() => {
  vi.resetAllMocks();
  HTMLElement.prototype.scrollIntoView = vi.fn();
  vi.mocked(api.get).mockImplementation(async (path) => path.includes('/protocols') ? { protocols: ['openai_chat_completions'] } : [model]);
});
afterEach(cleanup);
async function openDelete() {
  const user = userEvent.setup();
  render(<I18nProvider><ModelsPage /></I18nProvider>);
  await waitFor(() => expect(screen.getAllByRole('button', { name: '模型操作' }).length).toBeGreaterThan(0));
  await user.click(screen.getAllByRole('button', { name: '模型操作' })[0]);
  await user.click(await screen.findByRole('menuitem', { name: '删除' }));
  expect(await screen.findByRole('alertdialog', { name: '删除模型配置？' })).toBeTruthy();
  return user;
}

it('does not delete until confirmed and refreshes the list after success', async () => {
  const user = await openDelete();
  expect(api.delete).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', { name: '取消' }));
  expect(api.delete).not.toHaveBeenCalled();
  await user.click(screen.getAllByRole('button', { name: '模型操作' })[0]);
  await user.click(await screen.findByRole('menuitem', { name: '删除' }));
  vi.mocked(api.delete).mockResolvedValue({});
  vi.mocked(api.get).mockResolvedValue([]);
  await user.click(screen.getByRole('button', { name: '确认删除' }));
  await waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/enterprise/model-configs/old-model?tenant_id=tenant_a'));
  await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
  expect(screen.queryByRole('button', { name: '模型操作' })).toBeNull();
});

it('keeps the confirmation open and explains why a referenced model cannot be deleted', async () => {
  const user = await openDelete();
  vi.mocked(api.delete).mockRejectedValue(new Error('MODEL_CONFIG_IN_USE'));
  await user.click(screen.getByRole('button', { name: '确认删除' }));
  expect((await screen.findByRole('alert')).textContent).toContain('请先在员工档案中更换模型');
  expect(screen.getByRole('alertdialog')).toBeTruthy();
});
