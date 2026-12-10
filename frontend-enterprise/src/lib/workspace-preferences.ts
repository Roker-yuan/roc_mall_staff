import { useEffect, useState } from 'react';
import { getEnterpriseAuthSession } from '@/auth';

export type WorkspacePreferences = { collectionDays: 1 | 7 | 30; historyPageSize: 8 | 20 | 50 };
const defaults: WorkspacePreferences = { collectionDays: 1, historyPageSize: 8 };
const changed = 'staffdeck-workspace-preferences';
function storageKey() {
  const user = getEnterpriseAuthSession()?.user;
  return 'staffdeck-workspace-preferences:' + JSON.stringify([user?.tenant_id ?? '', user?.id ?? '']);
}
function read(key: string): WorkspacePreferences {
  try {
    const value = JSON.parse(localStorage.getItem(key) || '{}');
    return {
      collectionDays: [1, 7, 30].includes(value.collectionDays) ? value.collectionDays : defaults.collectionDays,
      historyPageSize: [8, 20, 50].includes(value.historyPageSize) ? value.historyPageSize : defaults.historyPageSize,
    };
  } catch { return defaults; }
}
export function useWorkspacePreferences() {
  const key = storageKey();
  const [preferences, setPreferences] = useState(() => read(key));
  useEffect(() => {
    const reload = () => setPreferences(read(key));
    reload();
    window.addEventListener(changed, reload);
    window.addEventListener('storage', reload);
    return () => { window.removeEventListener(changed, reload); window.removeEventListener('storage', reload); };
  }, [key]);
  function update(patch: Partial<WorkspacePreferences>) {
    const next = { ...read(key), ...patch };
    localStorage.setItem(key, JSON.stringify(next));
    setPreferences(next);
    window.dispatchEvent(new Event(changed));
  }
  return { preferences, update };
}
