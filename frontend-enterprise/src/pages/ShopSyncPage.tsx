import { useEffect, useRef, useState, type FormEvent } from 'react';
import { CalendarDays, CircleCheck, Clock3, FileDown, Plus } from 'lucide-react';
import douyinLogo from '@/assets/shop-platforms/douyin.png';
import jdLogo from '@/assets/shop-platforms/jd.png';
import pinduoduoLogo from '@/assets/shop-platforms/pinduoduo.png';
import tmallLogo from '@/assets/shop-platforms/tmall.png';
import AppHeader from '@/components/AppHeader';
import { Button, Input, Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui';
import { Progress } from '@/components/ui/progress';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { api, TENANT_ID } from '@/api/client';
import { ShopBindingState, ShopLoginState, ShopPlatform, ShopReportKind, ShopRunState } from '@/enums/shopSync';
import { StatusBadge } from './scheduled-tasks/StatusBadge';
import type { BadgeTone } from './scheduled-tasks/shared';
import DesktopSessionPanel from './DesktopSessionPanel';
import ShopAccountSettings from './ShopAccountSettings';
import { useWorkspacePreferences } from '@/lib/workspace-preferences';
import { notify } from '@/components/ui/app-toast';
import type { StoragePreferences } from '@/components/StorageSettings';
import ShopPlatformPreview, { type ReportGroup } from './ShopPlatformPreview';
import ShopSyncHistory from './ShopSyncHistory';
import {
  douyinReports, emptyHistory, externalReports, periodText, pinduoduoReports, reportName, runBadge, shanghaiDay,
  type HistoryStatus, type ReportSelection, type RunHistory, type ShopReport, type ShopRun,
} from './shopSyncReports';

type Connection = {
  profile_id: string;
  shop_name: string;
  account_name: string | null;
  login_state: ShopLoginState;
  login_error: string | null;
  open_requested: boolean;
};

type Binding = {
  id: string;
  state: ShopBindingState;
  shop_name: string | null;
  connection_id: string | null;
  error: string | null;
};

export type PlatformDefinition = {
  id: ShopPlatform;
  binding_enabled: boolean;
  collection_enabled: boolean;
  report_kinds: ShopReportKind[];
  report_groups: ReportGroup[];
};

const endpoint = '/api/enterprise/shop-sync';
const tenant = `?tenant_id=${encodeURIComponent(TENANT_ID)}`;
const platforms = [
  { id: ShopPlatform.Tmall, label: '天猫', logo: tmallLogo },
  { id: ShopPlatform.Douyin, label: '抖音', logo: douyinLogo },
  { id: ShopPlatform.JD, label: '京东', logo: jdLogo },
  { id: ShopPlatform.Pinduoduo, label: '拼多多', logo: pinduoduoLogo },
] as const;
const loginStatus: Record<ShopLoginState, [BadgeTone, string]> = {
  [ShopLoginState.Unbound]: ['gray', '未绑定'],
  [ShopLoginState.Requested]: ['blue', '等待采集器'],
  [ShopLoginState.Open]: ['blue', '等待扫码'],
  [ShopLoginState.Connected]: ['green', '已连接'],
  [ShopLoginState.Required]: ['orange', '需要登录'],
};
const datePresets = [[1, '昨天'], [7, '近 7 天'], [30, '近 30 天']] as const;
const tmallReports = ['transactions', ...externalReports] as const;
const reportHint: Record<ReportSelection, string> = {
  transactions: '按千牛后台的北京时间采集，成功后将订单和退款入库。',
  [ShopReportKind.Orders]: '按抖店下单时间自动筛选、导出标准报表并归档原文件。抖店要求验证时会打开采集窗口。',
  [ShopReportKind.Refunds]: '按售后申请时间自动导出并归档原表。',
  [ShopReportKind.DouyinProductList]: '按罗盘商品列表的单个自然日下载当前明细。',
  [ShopReportKind.DouyinAllianceOrders]: '按付款时间从精选联盟订单明细导出。',
  [ShopReportKind.DouyinLeaderData]: '从精选联盟「团长服务费」导出，按付款时间筛选。',
  [ShopReportKind.Products]: '单日报表自动下载。跨日需在生意参谋窗口选择日期并下载。',
  [ShopReportKind.Content]: '万相台生成报表后，ZHERON 会自动归档原始文件。',
  [ShopReportKind.SitewideCostRatio]: '万相台生成报表后，ZHERON 会自动归档原始文件。',
  [ShopReportKind.QuickAccountantOrders]: '通过本机千牛客户端自动采集。Mac 控件不可读取时自动切换画面识别，使用已保存的导出密码验证、下载并归档。首次需允许 ZHERON 辅助功能和屏幕录制权限。',
  [ShopReportKind.JDShangzhiProducts]: '按 SKU 汇总成交明细，归档商智原始文件。请选择截至昨天的 1 天、7 天或 30 天。',
  [ShopReportKind.JDOrders]: '按北京时间的下单时间采集全部订单状态，归档京麦原始文件。加密文件使用京麦提供的密码打开。',
  [ShopReportKind.JDShangzhiProductsSPU]: '按商品汇总各规格的成交指标。请选择截至昨天的 1 天、7 天或 30 天。',
  [ShopReportKind.PinduoduoProducts]: '自动按所选日期查询商品经营数据、导出并校验归档。',
  [ShopReportKind.PinduoduoPromotion]: '自动在推广后台按所选日期生成报表、下载并归档原文件。',
  [ShopReportKind.PinduoduoFunds]: '自动在对账中心按所选日期查询货款明细、下载并归档。',
};
const tmallBindingSteps: Partial<Record<ShopBindingState, [string, number]>> = {
  [ShopBindingState.Queued]: ['等待采集器', 10],
  [ShopBindingState.Opening]: ['正在打开千牛登录窗口', 25],
  [ShopBindingState.WaitingScan]: ['请在千牛窗口扫码', 50],
  [ShopBindingState.Identifying]: ['正在识别登录店铺和账号', 70],
  [ShopBindingState.Checking]: ['正在检查店铺是否已绑定', 90],
};
const douyinBindingSteps: typeof tmallBindingSteps = {
  ...tmallBindingSteps,
  [ShopBindingState.Opening]: ['正在打开抖店登录窗口', 25],
  [ShopBindingState.WaitingScan]: ['点抖店登录框右上角的二维码，打开抖店 App 扫码', 50],
};
const jdBindingSteps: typeof tmallBindingSteps = {
  ...tmallBindingSteps,
  [ShopBindingState.Opening]: ['正在打开京麦登录窗口', 25],
  [ShopBindingState.WaitingScan]: ['请在京麦窗口登录要绑定的店铺', 50],
};
const pinduoduoBindingSteps: typeof tmallBindingSteps = {
  ...tmallBindingSteps,
  [ShopBindingState.Opening]: ['正在打开拼多多商家后台', 25],
  [ShopBindingState.WaitingScan]: ['请在拼多多商家后台登录要绑定的店铺', 50],
  [ShopBindingState.Identifying]: ['正在核验店铺。如未自动跳转，请打开「店铺管理 → 店铺信息」', 70],
};
const shopPortals = {
  [ShopPlatform.Tmall]: { name: '千牛', bindingSteps: tmallBindingSteps },
  [ShopPlatform.Douyin]: { name: '抖店', bindingSteps: douyinBindingSteps },
  [ShopPlatform.JD]: { name: '京麦', bindingSteps: jdBindingSteps },
  [ShopPlatform.Pinduoduo]: { name: '拼多多商家后台', bindingSteps: pinduoduoBindingSteps },
};

function errorText(error: unknown) {
  return error instanceof Error ? error.message : '操作失败，请重试';
}

export default function ShopSyncPage({ onLogout }: { onLogout: () => void }) {
  const [selectedPlatform, setPlatform] = useState<string | undefined>(() => {
    const platform = new URLSearchParams(window.location.search).get('platform');
    return Object.values(ShopPlatform).find(item => item === platform);
  });
  const [catalog, setCatalog] = useState<PlatformDefinition[] | null>(null);
  const [catalogError, setCatalogError] = useState('');
  const [catalogRevision, retryCatalog] = useState(0);
  const platform = selectedPlatform ?? catalog?.find((item) => item.binding_enabled)?.id ?? ShopPlatform.Tmall;

  useEffect(() => {
    let active = true;
    void api.get<PlatformDefinition[]>(`${endpoint}/platforms${tenant}`).then((definitions) => {
      if (active) setCatalog(definitions);
    }).catch((error) => {
      if (active) setCatalogError(errorText(error));
    });
    return () => { active = false; };
  }, [catalogRevision]);

  return (
    <div className="min-w-0">
      <AppHeader title="店铺采集" onLogout={onLogout} />
      <main className="mx-auto max-w-6xl px-4 py-5 sm:px-8 sm:py-6">
        <Tabs value={platform} onValueChange={setPlatform} activationMode="manual" className="gap-4 sm:gap-5">
          <TabsList aria-label="采集平台"
            className="grid h-auto! w-full grid-cols-2 gap-1 rounded-xl border border-border bg-card p-1 sm:grid-cols-4">
            {platforms.map(({ id, label, logo }) => {
              const definition = catalog?.find((item) => item.id === id);
              return (
                <TabsTrigger key={id} value={id} aria-label={label}
                  className="h-full min-w-0 justify-start gap-2 rounded-lg px-2 py-2 text-left hover:bg-primary/5 motion-reduce:transition-none sm:gap-3 sm:px-3 data-active:border-primary/25 data-active:bg-primary/8 data-active:shadow-none">
                  <img src={logo} alt="" width={32} height={32} className="size-8 shrink-0 rounded-md object-contain" />
                  <span className="min-w-0 leading-tight">
                    <span className="block text-sm font-semibold text-foreground">{label}</span>
                    <span className="mt-0.5 block text-xs font-normal text-muted-foreground">
                      {definition?.collection_enabled ? '可采集' : definition?.binding_enabled ? '店铺绑定' : catalog ? '待接入' : '读取中'}
                    </span>
                  </span>
                </TabsTrigger>
              );
            })}
          </TabsList>
          {catalog ? platforms.map(({ id, label }) => {
            const definition = catalog.find((item) => item.id === id);
            return definition?.binding_enabled ? (
              <TabsContent key={id} forceMount value={id} hidden={platform !== id}>
                <ConnectedShopSync active={platform === id} definition={definition} platformLabel={label} />
              </TabsContent>
            ) : (
              <TabsContent key={id} value={id}>
                <ShopPlatformPreview platform={id} label={label} groups={definition?.report_groups ?? []} />
              </TabsContent>
            );
          }) : catalogError ? (
            <div className="flex items-center gap-2" role="alert">
              <span className="text-sm text-destructive">读取采集平台失败。{catalogError}</span>
              <Button type="button" variant="outline" size="sm" onClick={() => {
                setCatalogError('');
                retryCatalog((value) => value + 1);
              }}>重试</Button>
            </div>
          ) : <p role="status" className="text-sm text-muted-foreground">正在读取采集平台…</p>}
        </Tabs>
      </main>
    </div>
  );
}

function ConnectedShopSync({ active, definition, platformLabel }: {
  active: boolean; definition: PlatformDefinition; platformLabel: string;
}) {
  const { preferences } = useWorkspacePreferences();
  const pageSize = preferences.historyPageSize;
  const { id: platform, collection_enabled: collectionEnabled, report_kinds: reportKinds } = definition;
  const tmall = platform === ShopPlatform.Tmall;
  const douyin = platform === ShopPlatform.Douyin;
  const jd = platform === ShopPlatform.JD;
  const pinduoduo = platform === ShopPlatform.Pinduoduo;
  const { name: portalName, bindingSteps } = shopPortals[platform];
  const query = tmall ? tenant : `${tenant}&platform=${platform}`;
  const reports = (jd ? reportKinds : pinduoduo ? pinduoduoReports : douyin ? douyinReports : tmallReports).filter((kind) => kind === 'transactions'
    ? reportKinds.includes(ShopReportKind.Orders) && reportKinds.includes(ShopReportKind.Refunds)
    : reportKinds.includes(kind));
  const supportsCollection = collectionEnabled && reports.length > 0;
  const [connections, setConnections] = useState<Connection[]>([]);
  const [selectedStore, setSelectedStore] = useState(() => {
    const params = new URLSearchParams(window.location.search);
    return params.get('platform') === platform ? params.get('store') || '' : '';
  });
  const [binding, setBinding] = useState<Binding | null>(null);
  const activeBindingId = useRef<string | null>(null);
  const appliedBindingId = useRef<string | null>(null);
  const [snapshot, setSnapshot] = useState<{ key: string; filters: string; store: string; revision: number; history: RunHistory }>();
  const [historyStatus, setHistoryStatus] = useState<HistoryStatus>('all');
  const [historyReport, setHistoryReport] = useState<ReportSelection | 'all'>('all');
  const [page, setPage] = useState(1);
  useEffect(() => setPage(1), [pageSize]);
  const [revision, refresh] = useState(0);
  const [startDate, setStartDate] = useState(() => shanghaiDay(preferences.collectionDays));
  const [endDate, setEndDate] = useState(() => shanghaiDay(1));
  const [reportSelection, setReportSelection] = useState<ReportSelection>(reports[0] ?? 'transactions');
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [pollError, setPollError] = useState('');
  const [actionError, setActionError] = useState('');
  const filters = `${historyStatus}:${historyReport}`;
  const historyParams = new URLSearchParams({
    connection_id: selectedStore, status: historyStatus, page: String(page), page_size: String(pageSize),
  });
  if (historyReport !== 'all') historyParams.set('report_kind', historyReport);
  const historyKey = historyParams.toString();

  useEffect(() => {
    if (!active) return;
    let disposed = false;
    let timer: number;
    async function poll() {
      try {
        const [nextConnections, nextHistory, nextBinding] = await Promise.all([
          api.get<Connection[]>(`${endpoint}/connections${query}`),
          selectedStore && supportsCollection
            ? api.get<RunHistory>(`${endpoint}/runs/history${query}&${historyKey}`)
            : Promise.resolve(emptyHistory),
          api.get<Binding | null>(`${endpoint}/bindings/current${query}`),
        ]);
        if (disposed) return;
        setConnections(nextConnections);
        if (!selectedStore || !nextConnections.some(({ profile_id }) => profile_id === selectedStore)) {
          setSelectedStore(nextConnections[0]?.profile_id || '');
          setPage(1);
        }
        if (nextBinding?.id) {
          if (bindingSteps[nextBinding.state]) activeBindingId.current = nextBinding.id;
          if (nextBinding.id === activeBindingId.current) {
            setBinding(nextBinding);
            if (nextBinding.connection_id && appliedBindingId.current !== nextBinding.id) {
              appliedBindingId.current = nextBinding.id;
              setSelectedStore(nextBinding.connection_id);
              setPage(1);
            }
          }
        }
        setSnapshot({ key: historyKey, filters, store: selectedStore, revision, history: nextHistory });
        const lastPage = Math.max(1, Math.ceil(nextHistory.total / pageSize));
        if (page > lastPage) setPage(lastPage);
        setPollError('');
      } catch (error) {
        if (!disposed) setPollError(errorText(error));
      } finally {
        if (!disposed) {
          setLoading(false);
          timer = window.setTimeout(poll, 2000);
        }
      }
    }
    void poll();
    return () => {
      disposed = true;
      window.clearTimeout(timer);
    };
  }, [active, selectedStore, historyKey, filters, page, revision, query, bindingSteps, supportsCollection]);

  const connection = connections.find((row) => row.profile_id === selectedStore);
  const storeSnapshot = snapshot?.store === selectedStore ? snapshot : undefined;
  const historyLoaded = snapshot?.key === historyKey;
  const history = historyLoaded ? snapshot.history : {
    ...emptyHistory, total: storeSnapshot?.filters === filters ? storeSnapshot.history.total : 0,
  };
  const activeRun = storeSnapshot?.history.active_run;
  const latestRun = storeSnapshot?.history.latest_run;

  async function action(callback: () => Promise<void>) {
    setSubmitting(true);
    setActionError('');
    try {
      await callback();
    } catch (error) {
      setActionError(errorText(error));
    } finally {
      setSubmitting(false);
    }
  }

  function bindShop() {
    return action(async () => {
      const started = await api.post<Binding>(`${endpoint}/bindings${query}`);
      activeBindingId.current = started.id;
      setBinding(started);
      refresh((previous) => previous + 1);
    });
  }

  function openLogin() {
    if (!connection) return;
    return action(async () => {
      const updated = await api.post<Connection>(`${endpoint}/connection/login${query}`, {
        shop_name: connection.shop_name,
        connection_id: connection.profile_id,
      });
      setConnections((previous) => previous.map((row) => row.profile_id === updated.profile_id ? updated : row));
      refresh((previous) => previous + 1);
    });
  }

  function sync(event: FormEvent) {
    event.preventDefault();
    return action(async () => {
      await api.post<ShopRun>(`${endpoint}/runs${query}`, {
        start_date: startDate,
        end_date: endDate,
        connection_id: selectedStore,
        ...(reportSelection !== 'transactions' && { report_kind: reportSelection }),
      });
      setHistoryStatus('all');
      setHistoryReport('all');
      setPage(1);
      refresh((previous) => previous + 1);
    });
  }

  function enterShop() {
    if (!connection) return;
    return action(async () => {
      const updated = await api.post<Connection>(`${endpoint}/connection/open${query}`, {
        connection_id: connection.profile_id,
      });
      setConnections((previous) => previous.map((row) => row.profile_id === updated.profile_id ? updated : row));
      refresh((previous) => previous + 1);
    });
  }

  async function retry(run: ShopRun) {
    await action(async () => {
      await api.post<ShopRun>(`${endpoint}/runs/${run.id}/retry${query}`);
      refresh((previous) => previous + 1);
    });
  }

  async function download(run: ShopRun, report: ShopReport) {
    await action(async () => {
      const storage = await api.get<StoragePreferences | null>('/api/desktop-storage').catch((error: unknown) => {
        if ((error as { status?: number })?.status === 404) return null;
        throw error;
      });
      if (storage?.can_save_locally) {
        const saved = await api.post<{ path: string }>(`${endpoint}/runs/${run.id}/reports/${report.kind}/save${query}`);
        notify.info('报表已保存到默认存储位置', { description: saved.path, duration: 6500,
          action: { label: '打开文件夹', onClick: () => { void api.post('/api/desktop-storage/open?downloads=true').catch(() => notify.error('无法打开存储文件夹。')); } },
        });
        return;
      }
      const blob = await api.blob(`${endpoint}/runs/${run.id}/reports/${report.kind}${query}`);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `${platformLabel}-${reportName(report.kind, platform)}-${run.start_date}-${run.end_date}${report.extension}`;
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 30000);
    });
  }

  const login = connection?.login_state ?? ShopLoginState.Unbound;
  const connected = login === ShopLoginState.Connected;
  const openingShop = connection?.open_requested;
  const loginPending = login === ShopLoginState.Requested || login === ShopLoginState.Open;
  const waiting = activeRun?.status === ShopRunState.WaitingLogin;
  const busy = Boolean(activeRun && !waiting);
  const bindingStep = binding && bindingSteps[binding.state];
  const task = activeRun ?? latestRun;
  const storeReady = storeSnapshot?.revision === revision;
  const canLogin = Boolean(connection && storeReady && !loginPending && !openingShop && !busy && !submitting && !bindingStep);
  const nativeClientReport = tmall && reportSelection === ShopReportKind.QuickAccountantOrders;
  const canUseSession = connected || (nativeClientReport && connection && login === ShopLoginState.Required);
  const canCollect = Boolean(canUseSession && storeReady && !openingShop && !activeRun && !submitting && !bindingStep);
  const singleDayReport = reportSelection === ShopReportKind.DouyinProductList;
  const today = Date.now();
  const needsShangzhiDates = reportSelection === ShopReportKind.JDShangzhiProducts || reportSelection === ShopReportKind.JDShangzhiProductsSPU;
  const shangzhiRange = !needsShangzhiDates
    || (endDate === shanghaiDay(1, today) && datePresets.some(([days]) => startDate === shanghaiDay(days, today)));
  const formValid = Boolean(startDate && endDate && startDate <= endDate && (!singleDayReport || startDate === endDate) && shangzhiRange);
  let selectedReportHint = reportHint[reportSelection];
  if (pinduoduo && reportSelection === ShopReportKind.Orders) {
    selectedReportHint = '自动筛选订单日期，选择对账报表、生成、下载并校验归档。';
  }
  if (pinduoduo && reportSelection === ShopReportKind.Refunds) {
    selectedReportHint = '自动按售后申请日期筛选，批量导出、下载并校验归档。';
  }

  return (
    <div className="space-y-4 sm:space-y-5">
      <section aria-labelledby={`${platform}-shop-heading`} className="rounded-xl border border-border bg-card px-5 py-4 sm:px-6">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <h1 id={`${platform}-shop-heading`} className="text-lg font-semibold">{platformLabel}店铺</h1>
          <StatusBadge tone={loginStatus[login][0]}>{loading ? '读取中' : loginStatus[login][1]}</StatusBadge>
          {connected && (!pinduoduo || connection?.account_name) && (
            <p className="text-xs text-muted-foreground">
              登录账号 <span className="font-medium text-foreground">{connection?.account_name || '重新登录后显示'}</span>
            </p>
          )}

        </div>

        <div className="mt-3 flex flex-wrap items-center gap-2">
          {connections.length > 0 && (
            <Select value={selectedStore} onValueChange={(id) => {
              setSelectedStore(id);
              setPage(1);
              setActionError('');
            }}>
              <SelectTrigger aria-label="选择店铺" className="h-9! max-w-full sm:min-w-48">
                <SelectValue placeholder="选择店铺" />
              </SelectTrigger>
              <SelectContent>
                {connections.map((row) => <SelectItem key={row.profile_id} value={row.profile_id}>{row.shop_name}</SelectItem>)}
              </SelectContent>
            </Select>
          )}
          {connection && <ShopAccountSettings key={connection.profile_id} shop={connection} tmall={tmall}
            platformLabel={platformLabel} disabled={loginPending || Boolean(openingShop) || Boolean(activeRun) || Boolean(bindingStep)}
            onChanged={() => refresh(previous => previous + 1)} />}
          {connection && (
            <>
              <Button type="button" variant={connected ? 'outline' : 'default'} disabled={!canLogin}
                onClick={() => void openLogin()}>
                {waiting ? '重新登录并补跑' : login === ShopLoginState.Unbound ? '重新绑定' : '打开登录窗口'}
              </Button>
              <Button type="button" variant="outline"
                disabled={!connected || !storeReady || openingShop || activeRun != null || submitting || Boolean(bindingStep)}
                onClick={() => void enterShop()}>
                {openingShop ? '正在打开店铺' : '进入店铺'}
              </Button>
            </>
          )}
          <Button type="button" variant={connection ? 'ghost' : 'default'}
            disabled={loading || submitting || Boolean(bindingStep)} onClick={() => void bindShop()}>
            <Plus aria-hidden="true" />
            {bindingStep ? '正在绑定' : '店铺绑定'}
          </Button>
        </div>

        {(bindingStep || binding?.error || binding?.state === ShopBindingState.Succeeded || loginPending || connection?.login_error) && (
          <div className="mt-3 space-y-2 text-sm text-muted-foreground" aria-live="polite">
            {bindingStep && (
              <div className="max-w-md space-y-2 rounded-lg border border-primary/20 bg-primary/5 p-3">
                <p className="font-medium text-foreground">{bindingStep[0]}</p>
                <Progress value={bindingStep[1]} aria-label="店铺绑定进度"
                  aria-valuetext={bindingStep[0]} indicatorClassName="motion-safe:animate-pulse" />
              </div>
            )}
            {binding?.state === ShopBindingState.Succeeded && <p>已绑定 {binding.shop_name}</p>}
            {binding?.state === ShopBindingState.Duplicate && <p>{binding.error}</p>}
            {binding?.state === ShopBindingState.Failed && <p role="alert" className="text-destructive">{binding.error}</p>}
            {login === ShopLoginState.Requested && <p>正在等待采集器打开{portalName}登录窗口。</p>}
            {login === ShopLoginState.Open && <p>请在{portalName}窗口完成扫码或安全验证。</p>}
            {connection?.login_error && !waiting && <p className="text-destructive">{connection.login_error}</p>}
          </div>
        )}
      </section>

      {supportsCollection && <section aria-labelledby={`${platform}-collect-heading`} className="grid overflow-hidden rounded-xl border border-border bg-card lg:grid-cols-[minmax(0,1fr)_17rem]">
        <form onSubmit={sync} className="min-w-0 px-5 py-4 sm:px-6 sm:py-5">
          <h2 id={`${platform}-collect-heading`} className="mb-4 text-base font-semibold">发起采集</h2>
          <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)]">
            <div className="grid min-w-0 content-start gap-1.5">
              <label htmlFor={`${platform}-report-type`} className="text-sm font-medium">报表类型</label>
              <Select value={reportSelection} onValueChange={(value) => setReportSelection(value as ReportSelection)}>
                <SelectTrigger id={`${platform}-report-type`} className="h-9! w-full min-w-0"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {reports.map((kind) => <SelectItem key={kind} value={kind}>
                    {kind === 'transactions' ? '订单和退款' : reportName(kind, platform)}
                  </SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <label className="grid min-w-0 gap-1.5 text-sm font-medium">
                开始日期
                <Input type="date" className="h-9 w-full min-w-0" value={startDate} max={endDate || undefined}
                  onChange={(event) => setStartDate(event.target.value)} required />
              </label>
              <label className="grid min-w-0 gap-1.5 text-sm font-medium">
                结束日期
                <Input type="date" className="h-9 w-full min-w-0" value={endDate} min={startDate || undefined}
                  onChange={(event) => setEndDate(event.target.value)} required />
              </label>
            </div>
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-1.5" role="group" aria-label="常用采集日期">
            <CalendarDays aria-hidden="true" className="mr-0.5 size-4 text-muted-foreground" />
            {datePresets.map(([days, label]) => {
              const start = shanghaiDay(days, today);
              const end = shanghaiDay(1, today);
              return (
                <Button key={days} type="button" variant="outline" size="sm"
                  aria-pressed={startDate === start && endDate === end}
                  className="aria-pressed:border-primary/25 aria-pressed:bg-primary/8 aria-pressed:text-primary"
                  onClick={() => { setStartDate(start); setEndDate(end); }}>
                  {label}
                </Button>
              );
            })}
            <span className="ml-1 text-xs text-muted-foreground">快捷范围截至昨天 · 北京时间</span>
          </div>
          <div className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-border pt-3">
            <Button type="submit" size="lg" disabled={!canCollect || !formValid} aria-describedby={`${platform}-report-hint`}>
              <FileDown aria-hidden="true" />
              {pinduoduo ? '自动采集报表' : douyin && reportSelection === ShopReportKind.Orders ? '自动采集订单'
                : reportSelection === 'transactions' ? '同步订单和退款' : '采集所选报表'}
            </Button>
            <p id={`${platform}-report-hint`} className="min-w-44 flex-1 text-xs leading-relaxed text-muted-foreground">
              {!loading && !canUseSession
                ? (connection ? '完成登录后可发起采集。' : '完成店铺绑定后可发起采集。')
                : selectedReportHint}
            </p>
          </div>
        </form>

        <aside aria-labelledby={`${platform}-activity-heading`} className="border-t border-border bg-primary/[0.035] p-5 lg:border-t-0 lg:border-l">
          <h3 id={`${platform}-activity-heading`} className="flex items-center gap-2 text-sm font-semibold">
            <Clock3 aria-hidden="true" className="size-4 text-primary" />
            {activeRun ? '当前任务' : '最近一次采集'}
          </h3>
          <div aria-live="polite" className="mt-3 space-y-2 text-sm">
            {task ? (
              <>
                <p className="font-medium">{task.report_kinds
                  ? `多报表采集（${task.report_kinds.length} 份）`
                  : task.report_kind ? reportName(task.report_kind, platform) : '订单和退款'}</p>
                {task.current_report_kind && <p className="text-xs text-muted-foreground">
                  当前报表 {reportName(task.current_report_kind, platform)}
                </p>}
                <p className="text-xs text-muted-foreground tabular-nums">{periodText(task)}</p>
                <p className="flex items-center gap-2">
                  {task.status === ShopRunState.Succeeded && <CircleCheck aria-hidden="true" className="size-4 text-primary" />}
                  <StatusBadge tone={runBadge(task, platform)[0]}>{runBadge(task, platform)[1]}</StatusBadge>
                </p>
                {task.status === ShopRunState.WaitingExportPassword && <p className="text-xs leading-relaxed text-muted-foreground">请在快计师弹窗输入导出密码并确认。</p>}
                {task.status === ShopRunState.WaitingPlatformDownload && (
                  <p className="text-xs leading-relaxed text-muted-foreground">
                    {pinduoduo ? '正在自动生成、下载并归档报表。平台要求身份验证时，请在采集窗口完成，随后自动继续。'
                      : '请在抖店窗口完成下载验证，ZHERON 会继续下载并归档。'}
                  </p>
                )}
                {task.status === ShopRunState.WaitingLogin && <p className="text-xs leading-relaxed text-muted-foreground">用店铺上方的「重新登录并补跑」继续原任务。</p>}
                {task.status === ShopRunState.Running && task.report_kind === ShopReportKind.Products && task.start_date !== task.end_date
                  && <p className="text-xs leading-relaxed text-muted-foreground">请在生意参谋窗口选好日期并点击下载。</p>}
                {task.status === ShopRunState.Failed && <p className="text-xs leading-relaxed text-muted-foreground">在采集记录中查看原因或补跑。</p>}
              </>
            ) : (
              <p className="text-sm text-muted-foreground">{loading || (connection && !storeReady) ? '正在读取任务…' : '暂无任务'}</p>
            )}
          </div>
        </aside>
      </section>}

      {task && (task.report_kind === ShopReportKind.QuickAccountantOrders ||
        task.current_report_kind === ShopReportKind.QuickAccountantOrders) &&
        <DesktopSessionPanel key={task.id} runId={task.id} active={!!activeRun} />}

      {(actionError || pollError) && (
        <p role="alert" className="rounded-lg border border-destructive/30 px-4 py-3 text-sm text-destructive">
          {actionError || pollError}
        </p>
      )}

      {supportsCollection ? <ShopSyncHistory
        platform={platform} reports={reports} pageSize={pageSize}
        history={history} hasShop={Boolean(connection)} loading={loading || Boolean(connection && !historyLoaded && !pollError)}
        status={historyStatus} report={historyReport} page={page} locked={submitting}
        canRetry={canCollect} canLogin={canLogin}
        onStatusChange={(value) => { setHistoryStatus(value); setPage(1); }}
        onReportChange={(value) => { setHistoryReport(value); setPage(1); }}
        onPageChange={setPage}
        onDownload={(run, report) => void download(run, report)}
        onDelete={(run) => void action(async () => {
          await api.delete(`${endpoint}/runs/${run.id}${query}`);
          refresh(previous => previous + 1);
        })}
        onRetry={(run) => void retry(run)}
        onImported={() => refresh(previous => previous + 1)}
        onLogin={() => void openLogin()}
      /> : <p className="px-1 text-sm text-muted-foreground">当前平台尚未开放报表采集。</p>}
    </div>
  );
}
