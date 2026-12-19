// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { EMPLOYEE_AVATAR_PRESETS, employeeAvatarImage, employeeProfile } from '@/employee';
import { I18nProvider } from '@/i18n';
import type { AgentProfileRead } from '@/types';
import EmployeeAvatarEditor from './EmployeeAvatarEditor';

vi.mock('@/api/client', () => ({ api: { put: vi.fn() }, TENANT_ID: 'local' }));
afterEach(cleanup);

const analyst: AgentProfileRead = {
  tenant_id: 'local', is_overall: false, status: 'active', resources: [],
  created_at: '2026-12-15', updated_at: '2026-12-15',
  id: 'analyst', name: '经营分析师', metadata: { builtin_role: 'zheron_operations_analyst_v1' },
};

it('十个职业形象各有独立图片，原岗位和自定义头像保持优先', () => {
  const images = EMPLOYEE_AVATAR_PRESETS.map(({ key }) => employeeAvatarImage({
    avatarKind: 'preset', avatarPreset: key, avatarImage: '',
  }));
  expect(new Set(images).size).toBe(10);
  expect(employeeProfile(analyst).avatarPreset).toBe('analytics');
  const metadata = { ...analyst.metadata, avatar_preset: 'quality-star' };
  expect(employeeProfile({ ...analyst, metadata }).avatarPreset).toBe('quality-star');
  const upload = employeeProfile({ ...analyst, metadata: { ...metadata, avatar_kind: 'upload', avatar_image: 'custom.png' } });
  expect(employeeAvatarImage(upload)).toBe('custom.png');
});

it('形象库可预览并保存第十个形象，保留原岗位元数据', async () => {
  vi.mocked(api.put).mockResolvedValue(analyst);
  const close = vi.fn();
  render(<I18nProvider><EmployeeAvatarEditor open agent={analyst} onClose={close} /></I18nProvider>);
  expect(screen.getAllByRole('button', { pressed: false })).toHaveLength(9);
  expect(screen.getByRole('button', { pressed: true }).getAttribute('aria-label')).toBe('数据分析');
  await userEvent.click(screen.getByRole('button', { name: '视觉设计' }));
  expect(screen.getByRole('button', { pressed: true }).getAttribute('aria-label')).toBe('视觉设计');
  expect(api.put).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole('button', { name: '保存头像' }));
  expect(api.put).toHaveBeenCalledWith('/api/enterprise/agents/analyst', {
    tenant_id: 'local',
    metadata: expect.objectContaining({ ...analyst.metadata, avatar_kind: 'preset', avatar_preset: 'design' }),
  });
  expect(close).toHaveBeenCalledOnce();
});
