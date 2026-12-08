import { useEffect, useRef, useState, type FormEvent, type MouseEvent } from 'react';
import { ArrowLeft, ChevronLeft, ChevronRight, Plus, RefreshCw, Search } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import { api } from '@/api/client';
import AppHeader from '@/components/AppHeader';
import { Button, Input } from '@/components/ui';
import { EnterpriseRoute } from '@/enums/routes';
import ShopMcpConnectorDrawer from './ShopMcpConnectorDrawer';
import {
  appLabels, formatMcpTime, isLocalMcp, mcpConnectorsUrl, mcpTenant, platformLabels, statusLabels,
  type Connector, type ConnectorStatus,
} from './shopMcp';

type Page = { items: Connector[]; total: number };

const stateColors: Record<ConnectorStatus, string> = {
  ready: 'border-primary/20 bg-primary/8 text-primary',
  pending: 'border-amber-500/30 bg-amber-500/10 text-amber-800 dark:text-amber-300',
  paused: 'border-border bg-muted/12 text-foreground',
  revoked: 'border-border text-muted-foreground',
};

export default function ShopMcpSettings({ onLogout }: { onLogout: () => void }) {
  const [params, setParams] = useSearchParams();
  const search = params.get('search') ?? '';
  const [query, setQuery] = useState(search);
  const [data, setData] = useState<Page>();
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [selection, setSelection] = useState<Connector | 'new'>();
  const opener = useRef<HTMLButtonElement | null>(null);
  const createButton = useRef<HTMLButtonElement>(null);
  const local = isLocalMcp();
  const rawPage = Number(params.get('page') ?? 1);
  const page = Number.isInteger(rawPage) ? Math.max(1, Math.min(rawPage, 10000)) : 1;
  const limit = params.get('limit') === '50' ? 50 : 20;
  const platform = params.get('platform') ?? '';
  const app = params.get('app') ?? '';
  const status = params.get('status') ?? '';

  useEffect(() => { setQuery(search); }, [search]);

  useEffect(() => {
    if (!local) return;
    let current = true;
    setData(undefined);
    setError('');
    const requestParams = new URLSearchParams(mcpTenant);
    requestParams.set('page', String(page));
    requestParams.set('limit', String(limit));
    if (search) requestParams.set('search', search);
    if (platform) requestParams.set('platform', platform);
    if (app) requestParams.set('app', app);
    if (status) requestParams.set('status', status);
    void api.get<Page>(mcpConnectorsUrl + '/page?' + requestParams).then((result) => {
      if (!current) return;
      const lastPage = Math.max(1, Math.ceil(result.total / limit));
      if (page > lastPage) {
        setParams((previous) => {
          const next = new URLSearchParams(previous);
          next.set('page', String(lastPage));
          return next;
        }, { replace: true });
      } else {
        setData(result);
      }
    }).catch((err) => {
      if (current) setError(err instanceof Error ? err.message : '无法读取连接器。');
    });
    return () => { current = false; };
  }, [local, page, limit, search, platform, app, status, revision, setParams]);

  function changeFilter(name: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(name, value);
    else next.delete(name);
    if (name !== 'page') next.delete('page');
    setParams(next);
  }

  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    changeFilter('search', query.trim());
  }

  function openDrawer(event: MouseEvent<HTMLButtonElement>, item: Connector | 'new') {
    opener.current = event.currentTarget;
    setSelection(item);
  }

  const filtered = Boolean(search || platform || app || status);
  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / limit));
  const selectClass = 'h-8 rounded-lg border border-input bg-background px-2 text-sm';

  return (
    <div className="min-w-0">
      <AppHeader title="MCP 接入" onLogout={onLogout} />
      <main className="mx-auto max-w-7xl space-y-4 px-4 py-5 sm:px-8 sm:py-6">
        <Button variant="ghost" size="sm" className="-ml-2 text-muted-foreground" asChild>
          <a href={EnterpriseRoute.ShopSync}><ArrowLeft aria-hidden="true" /> 店铺采集</a>
        </Button>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-xl font-semibold tracking-tight">MCP 连接器</h1>
          {local && <Button ref={createButton} onClick={(event) => openDrawer(event, 'new')}>
            <Plus aria-hidden="true" /> 新建连接器
          </Button>}
        </div>
        {!local ? <p className="text-sm text-muted-foreground">请在本机 StaffDeck 桌面端管理 MCP 连接器。</p> : <>
          <div className="flex flex-wrap items-center gap-2">
            <form className="flex min-w-52 flex-[1_1_18rem] items-center gap-2" onSubmit={submitSearch}>
              <Input type="search" aria-label="搜索连接器" placeholder="搜索连接器名称或授权店铺"
                value={query} maxLength={120} onChange={(event) => setQuery(event.target.value)} />
              <Button type="submit" variant="outline" size="icon" aria-label="搜索"><Search aria-hidden="true" /></Button>
            </form>
            <select className={selectClass} aria-label="按应用筛选" value={app} onChange={(event) => changeFilter('app', event.target.value)}>
              <option value="">全部应用</option>
              {Object.entries(appLabels).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
              <option value="legacy">未分类</option>
            </select>
            <select className={selectClass} aria-label="按平台筛选" value={platform} onChange={(event) => changeFilter('platform', event.target.value)}>
              <option value="">全部平台</option>
              {Object.entries(platformLabels).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
            </select>
            <select className={selectClass} aria-label="按连接器状态筛选" value={status} onChange={(event) => changeFilter('status', event.target.value)}>
              <option value="">全部未撤销</option>
              {Object.entries(statusLabels).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
            </select>
            <Button variant="ghost" size="icon" aria-label="刷新列表" onClick={() => setRevision((value) => value + 1)}>
              <RefreshCw aria-hidden="true" />
            </Button>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
            <span aria-live="polite">
              {data && (data.total ? `第 ${(page - 1) * limit + 1}–${Math.min(page * limit, data.total)} 条，共 ${data.total} 条` : '共 0 条')}
            </span>
            <div className="flex items-center gap-2">
              <label className="flex items-center gap-2">每页
                <select className={selectClass} value={limit} onChange={(event) => changeFilter('limit', event.target.value)}>
                  <option value={20}>20 条</option><option value={50}>50 条</option>
                </select>
              </label>
              <Button variant="outline" size="icon-sm" aria-label="上一页" disabled={!data || page === 1}
                onClick={() => changeFilter('page', String(page - 1))}><ChevronLeft aria-hidden="true" /></Button>
              <span className="tabular-nums">{page} / {pages}</span>
              <Button variant="outline" size="icon-sm" aria-label="下一页" disabled={!data || page >= pages}
                onClick={() => changeFilter('page', String(page + 1))}><ChevronRight aria-hidden="true" /></Button>
            </div>
          </div>
          <div className="overflow-x-auto rounded-xl border border-border bg-card">
            <table className="w-full text-left text-sm" aria-label="MCP 连接器列表">
              <thead className="border-b border-border bg-muted/12 text-xs text-foreground/85">
                <tr>
                  <th scope="col" className="w-[30%] px-4 py-3 font-medium">连接器 / 应用</th>
                  <th scope="col" className="px-3 py-3 font-medium">授权范围</th>
                  <th scope="col" className="px-3 py-3 font-medium">状态</th>
                  <th scope="col" className="hidden px-3 py-3 font-medium lg:table-cell">最近成功调用</th>
                  <th scope="col" className="px-4 py-3 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/80">
                {data?.items.map((item) => (
                  <tr className="hover:bg-primary/4" key={item.id}>
                    <td className="px-4 py-3">
                      <span className="block break-words font-medium">{item.label}</span>
                      <span className="block text-xs text-muted-foreground">
                        {item.client_app ? appLabels[item.client_app] : '未分类'} · 创建于 {formatMcpTime(item.created_at)}
                      </span>
                    </td>
                    <td className="px-3 py-3 tabular-nums">
                      {item.shop_ids.length} 家可查询
                      <span className="block text-xs text-muted-foreground">{item.collect_shop_ids.length} 家可采集</span>
                    </td>
                    <td className="px-3 py-3">
                      <span className={'inline-block whitespace-nowrap rounded-md border px-1.5 py-0.5 text-xs ' + stateColors[item.status]}>
                        {statusLabels[item.status]}
                      </span>
                    </td>
                    <td className="hidden px-3 py-3 text-muted-foreground tabular-nums lg:table-cell">{formatMcpTime(item.last_used_at)}</td>
                    <td className="px-4 py-3 text-right">
                      <Button variant="ghost" size="sm" aria-label={item.label + ' 查看详情'}
                        onClick={(event) => openDrawer(event, item)}>详情</Button>
                    </td>
                  </tr>
                ))}
                {(!data || data.items.length === 0) && <tr><td colSpan={5} className="px-4 py-10 text-center text-muted-foreground">
                  {error ? <span role="alert">{error}</span> : !data ? <span role="status">正在读取连接器…</span>
                    : filtered ? '没有匹配的连接器。' : '暂无连接器。新建后可为应用授权店铺。'}
                </td></tr>}
              </tbody>
            </table>
          </div>
        </>}
      </main>
      {selection && <ShopMcpConnectorDrawer key={selection === 'new' ? 'new' : selection.id}
        initial={selection === 'new' ? undefined : selection} onClose={() => setSelection(undefined)}
        onRestoreFocus={() => (opener.current?.isConnected ? opener.current : createButton.current)?.focus()}
        onChanged={() => setRevision((value) => value + 1)} />}
    </div>
  );
}
