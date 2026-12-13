import { useEffect, useRef, useState } from 'react';
import { Monitor, Pause, Play, Hand, Square } from 'lucide-react';
import { api, TENANT_ID } from '@/api/client';
import { Button } from '@/components/ui';

const labels = {
  running: '执行中', paused: '已暂停', manual: '已交由你操作', pausing: '正在暂停',
  taking_over: '正在交接', stop: '正在停止', stopped: '已停止', failed: '未完成', finished: '已完成',
};
type Session = {
  state: keyof typeof labels;
  events: string[];
  preview: { label: string; x: number; y: number }[];
};

export default function DesktopSessionPanel({ runId, active }: { runId: string; active: boolean }) {
  const path = `/api/enterprise/shop-sync/runs/${runId}/desktop`;
  const tenant = `?tenant_id=${encodeURIComponent(TENANT_ID)}`;
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const revision = useRef(0);
  useEffect(() => {
    let disposed = false;
    let timer: number;
    async function refresh() {
      const n = revision.current;
      try {
        const result = await api.get<Session | null>(path + tenant);
        if (!disposed && revision.current === n) {
          setSession(result);
          setError('');
        }
      } catch {
        if (!disposed) setError('暂时无法获取操控状态');
      }
      if (!disposed && active) timer = window.setTimeout(refresh, 1000);
    }
    void refresh();
    return () => { disposed = true; window.clearTimeout(timer); };
  }, [active, path, tenant]);

  async function control(action: string) {
    setBusy(true);
    ++revision.current;
    try {
      setSession(await api.post<Session>(`${path}/${action}${tenant}`));
      setError('');
    } catch {
      setError('指令未确认，请检查任务状态');
    } finally {
      ++revision.current;
      setBusy(false);
    }
  }

  if (!session?.events?.length) return error && active ? <p role="alert">{error}</p> : null;
  const state = session.state;
  const paused = state === 'paused' || state === 'manual';
  const live = active && !['finished', 'failed', 'stopped'].includes(state);
  return <section aria-label="电脑操控" className="rounded-2xl border border-border bg-background p-5">
    <header className="flex flex-wrap items-center gap-3">
      <Monitor className="size-5 text-primary" />
      <h3 className="font-semibold">电脑操控 · 千牛</h3>
      <span role="status" className="text-sm text-primary">{labels[state]}</span>
      {live && <div className="ml-auto flex flex-wrap gap-2">
        <Button variant="outline" size="sm" disabled={busy || (!paused && state !== 'running')} onClick={() => void control(paused ? 'resume' : 'pause')}>
          {paused ? <Play /> : <Pause />}{paused ? '继续' : '暂停'}
        </Button>
        <Button variant="outline" size="sm" disabled={busy || !['running','paused'].includes(state)} onClick={() => void control('manual')}><Hand />人工接管</Button>
        <Button variant="outline" size="sm" className="text-destructive" disabled={busy || state === 'stop'} onClick={() => void control('stop')}><Square />停止</Button>
      </div>}
    </header>
    {paused && <p className="mt-3 text-sm">请在 5 分钟内切回原店铺页面并点「继续」。已提交的导出不会撤销。</p>}
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    <div className="mt-4 flex flex-wrap items-center gap-5">
      <ol className="min-w-52 flex-1 space-y-2 text-sm">
        {session.events.slice(-6).map((item, i, list) =>
          <li key={i} className="flex items-center gap-2">
            {i === list.length - 1 ? <span className="mx-1 size-2 rounded-full bg-primary" /> : <span className="mx-1 size-2 rounded-full bg-muted-foreground/40" />}
            {item}
          </li>)}
      </ol>
      {session.preview.length > 0 && <figure className="min-w-60 flex-[2]">
        <div className="relative h-44 overflow-hidden rounded-xl border border-primary/15 bg-primary/[0.04]">
          {session.preview.map((p, i) => <span key={i} className="absolute whitespace-nowrap rounded border border-primary/20 bg-background px-1 text-xs text-primary"
            style={{left: p.x * 86 + '%', top: p.y * 88 + '%'}}>{p.label}</span>)}
        </div>
        <figcaption className="mt-1 text-xs text-muted-foreground">最近识别的控件位置 · 已隐藏业务数据</figcaption>
      </figure>}
    </div>
  </section>;
}
