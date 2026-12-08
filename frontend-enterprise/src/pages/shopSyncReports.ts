import { ShopPlatform, ShopReportKind, ShopRunState } from '@/enums/shopSync';
import type { BadgeTone } from './scheduled-tasks/shared';

export type ShopReport = { kind: ShopReportKind; row_count: number; extension: string };
export type ShopRun = {
  id: string;
  connection_id: string;
  start_date: string;
  end_date: string;
  report_kind?: ShopReportKind | null;
  report_kinds?: ShopReportKind[] | null;
  failed_report_kinds?: ShopReportKind[] | null;
  current_report_kind?: ShopReportKind | null;
  created_at?: string;
  status: ShopRunState;
  error: string | null;
  reports: ShopReport[];
};

export type HistoryStatus = 'all' | 'attention' | 'completed';
export type RunHistory = {
  items: ShopRun[];
  total: number;
  active_run: ShopRun | null;
  latest_run: ShopRun | null;
};

export const HISTORY_PAGE_SIZE = 8;
export const emptyHistory: RunHistory = { items: [], total: 0, active_run: null, latest_run: null };
export const transactionReports = [ShopReportKind.Orders, ShopReportKind.Refunds];
export const douyinReports = [...transactionReports, ShopReportKind.DouyinProductList, ShopReportKind.DouyinAllianceOrders, ShopReportKind.DouyinLeaderData];
export const pinduoduoReports = [ShopReportKind.PinduoduoProducts, ShopReportKind.Orders, ShopReportKind.PinduoduoPromotion,
  ShopReportKind.Refunds, ShopReportKind.PinduoduoFunds];
export const externalReports = [ShopReportKind.Products, ShopReportKind.Content, ShopReportKind.SitewideCostRatio, ShopReportKind.QuickAccountantOrders] as const;
export type ReportSelection = 'transactions' | ShopReportKind;

export const reportLabel: Record<ShopReportKind, string> = {
  [ShopReportKind.Orders]: '订单',
  [ShopReportKind.Refunds]: '退款',
  [ShopReportKind.Products]: '生意参谋商品排行',
  [ShopReportKind.Content]: '内容报表',
  [ShopReportKind.SitewideCostRatio]: '货品全站推广（全站费比模式）',
  [ShopReportKind.QuickAccountantOrders]: '快计师订单报表',
  [ShopReportKind.DouyinProductList]: '罗盘全域数据 · 商品列表',
  [ShopReportKind.DouyinAllianceOrders]: '精选联盟订单',
  [ShopReportKind.DouyinLeaderData]: '团长数据（团长服务费）',
  [ShopReportKind.JDOrders]: '京麦订单明细',
  [ShopReportKind.JDShangzhiProducts]: '商智商品成交明细（SKU）',
  [ShopReportKind.JDShangzhiProductsSPU]: '商智商品成交明细（SPU）',
  [ShopReportKind.PinduoduoProducts]: '商品经营报表',
  [ShopReportKind.PinduoduoPromotion]: '推广报表',
  [ShopReportKind.PinduoduoFunds]: '货款明细',
};

const statusLabels: Record<ShopRunState, [BadgeTone, string]> = {
  [ShopRunState.Queued]: ['gray', '排队中'],
  [ShopRunState.Running]: ['blue', '采集中'],
  [ShopRunState.WaitingExportPassword]: ['orange', '等待输入导出密码'],
  [ShopRunState.WaitingPlatformDownload]: ['orange', '等待在抖店下载'],
  [ShopRunState.WaitingLogin]: ['orange', '等待重新登录'],
  [ShopRunState.Succeeded]: ['green', '已入库'],
  [ShopRunState.Failed]: ['red', '采集失败'],
};

export function reportName(kind: ShopReportKind, platform: ShopPlatform): string {
  if (platform === ShopPlatform.Douyin && kind === ShopReportKind.Orders) return '抖店订单报表';
  if (platform === ShopPlatform.Douyin && kind === ShopReportKind.Refunds) return '抖店售后报表';
  if (platform === ShopPlatform.Pinduoduo && kind === ShopReportKind.Orders) return '订单对账报表';
  if (platform === ShopPlatform.Pinduoduo && kind === ShopReportKind.Refunds) return '退款售后报表';
  return reportLabel[kind];
}

export function requestedReports(run: ShopRun): readonly ShopReportKind[] {
  return run.report_kinds ?? (run.report_kind ? [run.report_kind] : transactionReports);
}

export function runBadge(run: ShopRun, platform: ShopPlatform): [BadgeTone, string] {
  if (run.report_kinds && run.status === ShopRunState.Failed && run.reports.length > 0) {
    return ['orange', `已归档 ${run.reports.length}/${run.report_kinds.length} 份`];
  }
  if (platform === ShopPlatform.Douyin && run.status === ShopRunState.WaitingPlatformDownload) {
    return ['orange', '等待抖店验证'];
  }
  if (platform === ShopPlatform.JD && run.status === ShopRunState.WaitingPlatformDownload) {
    return ['orange', (run.current_report_kind ?? run.report_kind) === ShopReportKind.JDOrders ? '等待京麦生成报表' : '等待商智生成报表'];
  }
  if (platform === ShopPlatform.Pinduoduo && run.status === ShopRunState.WaitingPlatformDownload) {
    return ['orange', '等待在拼多多下载'];
  }
  return run.status === ShopRunState.Succeeded
    && (run.report_kinds || platform === ShopPlatform.Douyin || platform === ShopPlatform.JD || platform === ShopPlatform.Pinduoduo || externalReports.some((kind) => kind === run.report_kind))
    ? ['green', '已归档'] : statusLabels[run.status];
}

export function periodText(run: ShopRun) {
  return run.start_date === run.end_date ? run.start_date : `${run.start_date} 至 ${run.end_date}`;
}

const dayFormat = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
});
const timeFormat = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});

export function shanghaiDay(daysAgo: number, now = Date.now()) {
  const parts = dayFormat.formatToParts(now - daysAgo * 86_400_000);
  return ['year', 'month', 'day'].map((type) => parts.find((part) => part.type === type)?.value).join('-');
}

export function shanghaiTime(value: string) {
  // SQLite can return a naive UTC timestamp for existing runs.
  const date = new Date(/Z$|[+-]\d{2}:\d{2}$/i.test(value) ? value : `${value}Z`);
  return Number.isNaN(date.getTime()) ? '' : timeFormat.format(date);
}
