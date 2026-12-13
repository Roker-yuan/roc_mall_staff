import { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronRight, Download, ExternalLink, RefreshCw, RotateCw } from 'lucide-react';

import { api, ApiError } from '@/api/client';
import BrandLogo, { type BrandLogoProps } from '@/components/BrandLogo';
import { PRODUCT_NAME, PRODUCT_SUBTITLE } from '@/brand';
import { Button } from '@/components/ui/button';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger,
} from '@/components/ui/dialog';
import { Progress } from '@/components/ui/progress';
import { Link } from 'react-router-dom';
import { EnterpriseRoute } from '@/enums/routes';
import { notify } from '@/components/ui/app-toast';
import { cn } from '@/lib/utils';
import { OPEN_ABOUT_EVENT, useUpdatePreferences } from '@/hooks/use-update-preferences';

type ProductInfo = {
  version: string | null;
  edition: string;
  can_update: boolean;
  latest: { version: string; published_at: string | null; prerelease: boolean; update_available: boolean } | null;
  message: string | null;
};


type UpdateDownload = {
  status: 'downloading' | 'preparing' | 'ready' | 'failed';
  restart_ready?: boolean;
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

export default function AboutProduct({ markOnly, wordmarkClassName }: Pick<BrandLogoProps, 'markOnly' | 'wordmarkClassName'>) {
  const [open, setOpen] = useState(false);
  const [info, setInfo] = useState<ProductInfo | null>(null);
  const [job, setJob] = useState<UpdateDownload | null>(null);
  const [checking, setChecking] = useState(true);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');
  const [opened, setOpened] = useState(false);
  const checkInProgress = useRef(false);
  const { preferences, loadPreferences } = useUpdatePreferences();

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
    const show = () => { setOpen(true); void check(); void loadPreferences(); };
    window.addEventListener(OPEN_ABOUT_EVENT, show);
    return () => window.removeEventListener(OPEN_ABOUT_EVENT, show);
  }, [check, loadPreferences]);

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
            if (current.restart_ready) {
              notify.info('新版已就绪，请保存工作后重启 ZHERON。', {
                action: {
                  label: '立即重启',
                  onClick: async () => {
                    try {
                      await api.post(`${UPDATES}/install`, { version: current.version });
                    } catch (err) {
                      notify.error(actionError(err, '更新操作失败，请重试。'));
                      void check();
                    }
                  },
                },
              });
            } else notify.info('新版 ' + current.version + ' 已下载，可在方便时安装。', {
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

  const preparing = job?.status === 'preparing';
  const downloading = job?.status === 'downloading' || preparing;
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
  const restarting = mac && ready && (working || opened);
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
      if (restarting) return;
      setOpen(next);
      if (next && !working) { void check(); void loadPreferences(); }
    }}>
      <DialogTrigger asChild>
        <button
          type="button"
          title="关于 ZHERON 和更新"
          aria-label="关于 ZHERON 和更新"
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
            <DialogTitle className="text-lg font-semibold">{PRODUCT_NAME}</DialogTitle>
            <DialogDescription>{PRODUCT_SUBTITLE}</DialogDescription>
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

          <Link
            to={`${EnterpriseRoute.Settings}#application-updates`}
            onClick={() => setOpen(false)}
            className="inline-flex w-fit items-center gap-1 rounded text-xs text-primary hover:underline focus-visible:ring-2 focus-visible:ring-ring"
          >
            前往通用设置管理自动下载更新
            <ChevronRight aria-hidden="true" className="size-3.5" />
          </Link>
          <div className="space-y-2 text-xs leading-relaxed text-muted-foreground" aria-live="polite">
            {checking && <p>正在检查更新…</p>}
            {!checking && info?.message && <p>{info.edition === 'development' ? '开发版随本地代码更新，安装版支持在线更新。' : info.message}</p>}
            {!checking && latest && !latest.update_available && <p>当前版本无需更新。</p>}
            {!checking && latest?.update_available && !info?.can_update && <p>请在 ZHERON 桌面端使用管理员账号更新。</p>}
            {preparing && <p>正在后台准备新版，你可以继续工作。</p>}
            {downloading && !preparing && (
              <div className="space-y-2">
                <p className="flex justify-between gap-3"><span>正在下载并校验更新包…</span><span className="tabular-nums">{percent}%</span></p>
                <Progress value={percent} aria-label="更新下载进度" />
              </div>
            )}
            {ready && !opened && !working && <p>{mac ? '新版已就绪，请保存工作后重启 ZHERON。' : '更新包已通过校验，可以安装。'}</p>}
            {opened && ready && <p>{mac ? '正在重启 ZHERON，新版将在重启后生效。' : '安装程序已打开，请按提示完成更新。'}</p>}
            {job?.status === 'failed' && job.version === latest?.version && <p className="text-destructive">{job.message}</p>}
            {error && error !== job?.message && <p className="text-destructive">{error}</p>}
          </div>
        </div>

        <DialogFooter className="border-t border-[#e6eaf0] bg-[#fafbfd] px-6 py-4 sm:justify-between">
          <Button variant="outline" onClick={() => { void check(); void loadPreferences(); }} disabled={checking || working || restarting || info?.edition === 'development'}>
            <RefreshCw className={checking ? 'animate-spin' : undefined} aria-hidden="true" />
            检查更新
          </Button>
          {info?.can_update && latest?.update_available && (
            <Button onClick={() => void update()} disabled={checking || working || downloading || restarting}>
              {ready && mac ? <RotateCw aria-hidden="true" className={restarting ? 'animate-spin' : ''} /> : ready ? <ExternalLink aria-hidden="true" /> : <Download aria-hidden="true" />}
              {preparing ? '正在准备…' : restarting ? '正在重启…' : ready ? (mac ? '立即重启' : '打开安装程序') : '下载更新'}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
