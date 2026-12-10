import { useEffect, useState } from 'react';
import { FolderOpen } from 'lucide-react';
import { api } from '@/api/client';
import { Button, Input } from '@/components/ui';
import { Checkbox } from '@/components/ui/checkbox';
import { Progress } from '@/components/ui/progress';

type Migration = { id: string; status: string; total: number; completed: number; message: string; destination: string };
const migrationActive = (job: Migration | null) => Boolean(job && !['completed', 'failed'].includes(job.status));

export type StoragePreferences = {
  directory: string; default_directory: string; can_configure: boolean; can_save_locally: boolean; can_browse: boolean;
  migration?: Migration | null;
};
export default function StorageSettings() {
  const [value, setValue] = useState<StoragePreferences | null>(null);
  const [directory, setDirectory] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [migrateExisting, setMigrateExisting] = useState(true);
  const [migration, setMigration] = useState<Migration | null>(null);
  const migrating = migrationActive(migration);
  const locked = Boolean(busy) || migrating;
  async function load() {
    try {
      const settings = await api.get<StoragePreferences>('/api/desktop-storage');
      setValue(settings); setDirectory(migrationActive(settings.migration ?? null) ? settings.migration!.destination : settings.directory ?? ''); setMigration(settings.migration ?? null); setError('');
    } catch { setError('无法读取存储设置，请重试。'); }
  }
  useEffect(() => { void load(); }, []);
  useEffect(() => {
    if (!migrating) return;
    let active = true;
    let timer: number;
    async function poll() {
      try {
        const job = await api.get<Migration>('/api/desktop-storage/migration');
        if (!active) return;
        setMigration(job);
        if (job.status === 'completed') {
          await load(); setNotice(job.message); return;
        }
        if (job.status === 'failed') { setError(job.message); return; }
      } catch { if (active) setError('暂时无法读取迁移进度，请重新打开设置查看。'); }
      if (active) timer = window.setTimeout(() => void poll(), 1000);
    }
    timer = window.setTimeout(() => void poll(), 500);
    return () => { active = false; window.clearTimeout(timer); };
  }, [migrating]);
  async function save(path: string | null) {
    setBusy('save'); setError(''); setNotice('');
    try {
      if (migrateExisting) {
        const job = await api.post<Migration>('/api/desktop-storage/migration', { directory: path });
        setMigration(job); setDirectory(job.destination);
        return;
      }
      const updated = await api.put<StoragePreferences>('/api/desktop-storage', { directory: path });
      setValue(updated); setDirectory(updated.directory); setMigration(null); setNotice('存储位置已更新，新报表将保存到此处。');
    } catch (error) { setError(error instanceof Error ? error.message : '存储位置保存失败，请重试。'); }
    finally { setBusy(''); }
  }
  async function browse() {
    setBusy('browse'); setError(''); setNotice('');
    try {
      const result = await api.post<{ directory: string | null }>('/api/desktop-storage/browse');
      if (result.directory) setDirectory(result.directory);
    } catch (error) { setError(error instanceof Error ? error.message : '无法选择文件夹，请直接输入完整路径。'); }
    finally { setBusy(''); }
  }
  async function open() {
    setBusy('open'); setError('');
    try { await api.post('/api/desktop-storage/open'); }
    catch (error) { setError(error instanceof Error ? error.message : '无法打开存储文件夹。'); }
    finally { setBusy(''); }
  }
  return <section aria-labelledby="report-storage" className="mt-6 rounded-xl border border-[#e6ebee] bg-white px-5 py-5 sm:px-7">
    <div className="flex items-center justify-between gap-4"><h2 id="report-storage" className="font-semibold text-[#1c3039]">文件与存储</h2>
      {value?.can_configure && <Button size="sm" variant="ghost" disabled={locked} onClick={() => void open()}><FolderOpen className="size-4" />打开文件夹</Button>}
    </div>
    {!value && !error && <p role="status" className="mt-4 text-xs text-[#687985]">正在读取存储位置…</p>}
    {value?.can_configure ? <form className="mt-4" onSubmit={event => { event.preventDefault(); void save(directory.trim()); }}>
      <label className="text-sm font-medium text-[#1c3039]" htmlFor="report-storage-path">默认存储位置</label>
      <p className="mt-1.5 text-xs leading-5 text-[#687985]">用于各平台采集归档及手动下载的报表。修改前会检查文件夹是否可写。</p>
      <div className="mt-3 flex flex-wrap gap-2"><Input id="report-storage-path" className="min-w-48 flex-1 text-sm" title={directory}
        value={directory} disabled={locked} maxLength={4096} placeholder="请输入完整的文件夹路径" onChange={event => { setDirectory(event.target.value); setNotice(''); }} />
        {value.can_browse && <Button type="button" variant="outline" disabled={locked} onClick={() => void browse()}>{busy === 'browse' ? '正在选择…' : '选择文件夹'}</Button>}
      </div>
      <div className="mt-4 flex items-start gap-2.5"><Checkbox id="migrate-existing-reports" checked={migrateExisting} disabled={locked} onCheckedChange={checked => setMigrateExisting(checked === true)} />
        <div><label htmlFor="migrate-existing-reports" className="cursor-pointer text-sm font-medium">同时迁移已有报表</label>
          <p className="mt-1 text-xs leading-5 text-[#687985]">包含历史归档和下载副本。复制校验完成后切换目录，并清理已迁移的旧文件。</p></div>
      </div>
      {migrating && <div role="status" className="mt-4 space-y-2 rounded-lg bg-primary/5 p-3 text-xs text-primary">
        <p>{migration?.status === 'scanning' ? '正在检查已有报表…' : migration?.status === 'cleaning' ? '正在清理已校验的旧副本…' : '正在迁移并校验报表…'} {migration?.completed ?? 0} / {migration?.total || '—'}</p>
        <Progress aria-label="报表迁移进度" value={migration?.total ? Math.round(migration.completed / migration.total * 100) : 0} />
        <p>迁移期间，新的归档写入会等待；重新打开设置仍可查看进度。</p>
      </div>}
      <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
        <Button type="button" size="sm" variant="ghost" disabled={locked || value.directory === value.default_directory} onClick={() => void save(null)}>恢复默认位置</Button>
        <div className="flex gap-2">{directory !== value.directory && <Button type="button" size="sm" variant="outline" disabled={locked} onClick={() => { setDirectory(value.directory); setError(''); }}>取消修改</Button>}
          <Button size="sm" type="submit" disabled={locked || !directory.trim() || (!migrateExisting && directory.trim() === value.directory)}>{migrating ? '正在迁移…' : busy === 'save' ? '正在保存…' : migrateExisting ? '保存并迁移' : '保存并使用'}</Button></div>
      </div>
      <p className="mt-3 text-xs leading-5 text-[#687985]">{migrateExisting ? '失败时仍可使用原目录，校验未通过的原文件不会删除。' : '仅更改新文件的存储位置，旧报表仍留在原处并可下载。'}登录会话和密码不随之移动。</p>
      {migrateExisting && migration?.status === 'failed' && <Button type="button" title={migration.destination} size="sm" variant="outline" className="mt-3" disabled={locked} onClick={() => { setMigrateExisting(true); setDirectory(migration.destination); setBusy('save'); setError(''); void api.post<Migration>('/api/desktop-storage/migration', { directory: migration.destination }).then(setMigration).catch(error => setError(error instanceof Error ? error.message : '迁移失败，请重试。')).finally(() => setBusy('')); }}>重试迁移</Button>}
    </form> : value && <p className="mt-4 text-xs text-[#687985]">请在本机 StaffDeck 使用管理员账号配置存储位置。</p>}
    {(notice || migration?.status === 'completed') && <p role="status" className="mt-3 text-xs text-primary">{notice || migration?.message}</p>}
    {(error || migration?.status === 'failed') && <div role="alert" className="mt-3 flex items-center justify-between gap-3 text-xs text-destructive"><span>{error || migration?.message}</span>{!value && <Button size="sm" variant="outline" onClick={() => void load()}>重试</Button>}</div>}
  </section>;
}
