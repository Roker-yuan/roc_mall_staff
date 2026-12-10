import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '@/api/client';

type UpdatePreferences = { auto_download: boolean; can_configure: boolean };
const path = '/api/desktop-updates/preferences';
const changed = 'staffdeck-update-preferences-changed';
export const OPEN_ABOUT_EVENT = 'staffdeck-open-about';

export function useUpdatePreferences() {
  const [preferences, setPreferences] = useState<UpdatePreferences | null>(null);
  const [savingPreference, setSaving] = useState(false);
  const [preferenceError, setError] = useState('');
  const revision = useRef(0);
  const loadPreferences = useCallback(async () => {
    const started = revision.current;
    try {
      const result = await api.get<UpdatePreferences>(path);
      if (started === revision.current) { setPreferences(result); setError(''); }
    } catch { if (started === revision.current) setError('无法读取自动更新设置，请稍后重试。'); }
  }, []);
  useEffect(() => {
    void loadPreferences();
    const sync = (event: Event) => { revision.current++; setPreferences((event as CustomEvent<UpdatePreferences>).detail); setError(''); };
    window.addEventListener(changed, sync);
    return () => window.removeEventListener(changed, sync);
  }, [loadPreferences]);
  async function toggleAutoDownload(enabled: boolean) {
    if (savingPreference || !preferences?.can_configure) return;
    revision.current++;
    setSaving(true); setError('');
    try {
      const updated = await api.put<UpdatePreferences>(path, { auto_download: enabled });
      setPreferences(updated);
      window.dispatchEvent(new CustomEvent(changed, { detail: updated }));
    } catch (error) { setError(error instanceof Error ? error.message : '设置保存失败，请重试。'); }
    finally { setSaving(false); }
  }
  return { preferences, savingPreference, preferenceError, loadPreferences, toggleAutoDownload };
}
