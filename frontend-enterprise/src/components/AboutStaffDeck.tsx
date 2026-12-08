import { useCallback, useEffect, useRef, useState } from 'react';
import { Download, ExternalLink, RefreshCw } from 'lucide-react';

import { api, ApiError } from '@/api/client';
import BrandLogo, { type BrandLogoProps } from '@/components/BrandLogo';
import { Button } from '@/components/ui/button';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger,
} from '@/components/ui/dialog';
import { Progress } from '@/components/ui/progress';
import { Switch } from '@/components/ui/switch';
import { notify } from '@/components/ui/app-toast';
import { cn } from '@/lib/utils';

type ProductInfo = {
  version: string | null;
  edition: string;
  can_update: boolean;
  latest: { version: string; published_at: string | null; prerelease: boolean; update_available: boolean } | null;
  message: string | null;
};

type UpdatePreferences = { auto_download: boolean; can_configure: boolean };

type UpdateDownload = {
  status: 'downloading' | 'ready' | 'failed';
  version: string;
  received: number;
  total: number;
  message: string | null;
};

const UPDATES = '/api/desktop-updates';
const EDITIONS: Record<string, string> = {
  macos: 'macOS 桌面版',
  windows: 'Windows 桌面版',
  'windows-shop-sync': 'Windows 店铺采集版',
  'windows-portable': 'Windows 便携版',
  development: '开发模式',
};

function actionError(error: unknown, fallback: string) {
  return error instanceof ApiError ? error.message : fallback;
}

export default function AboutStaffDeck({ markOnly, wordmarkClassName }: Pick<BrandLogoProps, 'markOnly' | 'wordmarkClassName'>) {
  const [open, setOpen] = useState(false);
  const [info, setInfo] = useState<ProductInfo | null>(null);
  const [job, setJob] = useState<UpdateDownload | null>(null);
  const [checking, setChecking] = useState(true);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');
  const [opened, setOpened] = useState(false);
  const checkInProgress = useRef(false);
  const [preferences, setPreferences] = useState<UpdatePreferences | null>(null);
  const [savingPreference, setSavingPreference] = useState(false);
  const [preferenceError, setPreferenceError] = useState('');

  const loadPreferences = useCallback(async () => {
    try {
      setPreferences(await api.get<UpdatePreferences>(UPDATES + '/preferences'));
      setPreferenceError('');
    } catch {
      setPreferenceError('无法读取自动更新设置，请稍后重试。');
    }
  }, []);

  useEffect(() => { void loadPreferences(); }, [loadPreferences]);

  async function toggleAutoDownload(enabled: boolean) {
    if (savingPreference) return;
    setSavingPreference(true);
    setPreferenceError('');
    try {
      setPreferences(await api.put<UpdatePreferences>(UPDATES + '/preferences', { auto_download: enabled }));
    } catch (err) {
      setPreferenceError(actionError(err, '设置保存失败，请重试。'));
    } finally {
      setSavingPreference(false);
    }
  }

  const check = useCallback(async () => {
    if (checkInProgress.current) return;
    checkInProgress.current = true;
    setChecking(true);
    setError('');
    try {
      const product = await api.get<ProductInfo>(`${UPDATES}/info`);
      setInfo(product);
      setJob(product.can_update ? await api.get<UpdateDownload | null>(`${UPDATES}/download`) : null);
    } catch (err) {
      setError(actionError(err, '无法检查更新，请稍后重试。'));
    } finally {
      checkInProgress.current = false;
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    if (!preferences?.auto_download || !preferences.can_configure) return;
    let active = true;
    let timer: number;
    async function poll() {
      try {
        const current = await api.get<UpdateDownload | null>(UPDATES + '/download');
        if (!active) return;
        setJob(current);
        if (current?.status === 'ready') {
          const key = 'staffdeck-update-notified:' + current.version;
          if (!sessionStorage.getItem(key)) {
            sessionStorage.setItem(key, '1');
            notify.info('新版 ' + current.version + ' 已下载，可在方便时安装。', {
              action: { label: '查看更新', onClick: () => { setOpen(true); void check(); } },
            });
          }
        }
      } catch {
        // Background checks resume without interrupting the current page.
      } finally {
        if (active) timer = window.setTimeout(() => void poll(), 30000);
      }
    }
    timer = window.setTimeout(() => void poll(), 1000);
    return () => { active = false; window.clearTimeout(timer); };
  }, [preferences?.auto_download, preferences?.can_configure, check]);

  const downloading = job?.status === 'downloading';
  useEffect(() => {
    if (!open || !downloading || checking) return;
    let active = true;
    const poll = window.setTimeout(async () => {
      try {
        const current = await api.get<UpdateDownload | null>(`${UPDATES}/download`);
        if (active) setJob(current);
      } catch (err) {
        if (active) setError(actionError(err, '暂时无法读取下载进度，请重新检查更新。'));
      }
    }, 1000);
    return () => {
      active = false;
      window.clearTimeout(poll);
    };
  }, [checking, downloading, job, open]);

  const latest = info?.latest;
  const ready = job?.status === 'ready' && job.version === latest?.version;
  const mac = info?.edition === 'macos';
  const percent = job?.total ? Math.min(100, Math.floor(job.received / job.total * 100)) : 0;
  const releaseDate = latest?.published_at?.slice(0, 10);

  async function update() {
    if (!latest || !info?.can_update || checking || downloading || working) return;
    setWorking(true);
    setError('');
    setOpened(false);
    try {
      if (ready) {
        await api.post(`${UPDATES}/install`, { version: latest.version });
        setOpened(true);
      } else {
        setJob(await api.post<UpdateDownload>(`${UPDATES}/download`, { version: latest.version }));
      }
    } catch (err) {
      setError(actionError(err, '更新操作失败，请重试。'));
      if (ready) {
        setJob(await api.get<UpdateDownload | null>(`${UPDATES}/download`).catch(() => job));
      }
    } finally {
      setWorking(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(next) => {
      setOpen(next);
      if (next && !working) { void check(); void loadPreferences(); }
    }}>
      <DialogTrigger asChild>
        <button
          type="button"
          title="关于 StaffDeck 和更新"
          aria-label="关于 StaffDeck 和更新"
          className={cn(
            'flex min-w-0 items-center justify-center rounded-lg transition-colors hover:bg-sidebar-accent focus-visible:outline-2 focus-visible:outline-ring',
            markOnly && 'p-[10px]',
          )}
        >
          <BrandLogo markOnly={markOnly} wordmarkClassName={wordmarkClassName} />
        </button>
      </DialogTrigger>
      <DialogContent className="gap-0 overflow-hidden p-0 sm:max-w-[460px]">
        <DialogHeader className="flex-row items-center gap-3 px-6 pt-6 pb-4 pr-12">
          <BrandLogo markOnly markSize={38} />
          <div className="space-y-1.5">
            <DialogTitle className="text-lg font-semibold">StaffDeck</DialogTitle>
            <DialogDescription>数字员工运营台</DialogDescription>
          </div>
        </DialogHeader>

        <div className="space-y-3 px-6 pb-5">
          <dl className="grid grid-cols-2 divide-x divide-[#e6eaf0] overflow-hidden rounded-xl border border-[#e6eaf0] bg-white">
            <div className="min-w-0 space-y-1 px-3.5 py-3">
              <dt className="text-xs text-muted-foreground">当前版本</dt>
              <dd className="break-all font-medium tabular-nums">{info?.version || (info?.edition === 'development' ? '本地开发版' : '—')}</dd>
              {info && EDITIONS[info.edition] && <dd className="text-xs text-muted-foreground">{EDITIONS[info.edition]}</dd>}
            </div>
            <div className="min-w-0 space-y-1 px-3.5 py-3">
              <dt className="text-xs text-muted-foreground">最新版本</dt>
              <dd className="break-all font-medium tabular-nums">{latest?.version || '—'}</dd>
              {latest?.prerelease && <dd className="text-xs text-muted-foreground">内测版</dd>}
              {releaseDate && <dd className="text-xs text-muted-foreground tabular-nums">{releaseDate}</dd>}
            </div>
          </dl>

          <div className="flex items-start justify-between gap-5 rounded-xl border border-[#e6eaf0] px-3.5 py-3.5">
            <div className="space-y-1.5">
              <label htmlFor="auto-download-updates" className="cursor-pointer text-sm font-medium">自动下载更新</label>
              <p id="auto-download-description" className="text-xs leading-relaxed text-muted-foreground">
                开启后在后台检查并下载新版，安装前会提醒你。
              </p>
            </div>
            <Switch id="auto-download-updates" aria-describedby="auto-download-description"
              checked={preferences?.auto_download ?? false}
              disabled={!preferences?.can_configure || savingPreference}
              onCheckedChange={enabled => void toggleAutoDownload(enabled)} />
          </div>
          {preferenceError && <p role="alert" className="text-xs text-destructive">{preferenceError}</p>}
          <div className="space-y-2 text-xs leading-relaxed text-muted-foreground" aria-live="polite">
            {checking && <p>正在检查更新…</p>}
            {!checking && info?.message && <p>{info.edition === 'development' ? '开发版随本地代码更新，安装版支持在线更新。' : info.message}</p>}
            {!checking && latest && !latest.update_available && <p>当前版本无需更新。</p>}
            {!checking && latest?.update_available && !info?.can_update && <p>请在 StaffDeck 桌面端使用管理员账号更新。</p>}
            {downloading && (
              <div className="space-y-2">
                <p className="flex justify-between gap-3"><span>正在下载并校验更新包…</span><span className="tabular-nums">{percent}%</span></p>
                <Progress value={percent} aria-label="更新下载进度" />
              </div>
            )}
            {ready && !opened && <p>更新包已通过校验，可以安装。</p>}
            {opened && ready && <p>{mac ? '安装包已打开，请退出 StaffDeck，然后在 Finder 中替换应用。' : '安装程序已打开，请按提示完成更新。'}</p>}
            {job?.status === 'failed' && job.version === latest?.version && <p className="text-destructive">{job.message}</p>}
            {error && error !== job?.message && <p className="text-destructive">{error}</p>}
          </div>
        </div>

        <DialogFooter className="border-t border-[#e6eaf0] bg-[#fafbfd] px-6 py-4 sm:justify-between">
          <Button variant="outline" onClick={() => { void check(); void loadPreferences(); }} disabled={checking || working || info?.edition === 'development'}>
            <RefreshCw className={checking ? 'animate-spin' : undefined} aria-hidden="true" />
            检查更新
          </Button>
          {info?.can_update && latest?.update_available && (
            <Button onClick={() => void update()} disabled={checking || working || downloading}>
              {ready ? <ExternalLink aria-hidden="true" /> : <Download aria-hidden="true" />}
              {ready ? (mac ? '打开安装包' : '打开安装程序') : '下载更新'}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
