import { useState } from 'react';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { ChevronLeft, ChevronRight, Download, FolderOpen, Trash2 } from 'lucide-react';
import { Button, Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui';
import { ShopPlatform, ShopRunState } from '@/enums/shopSync';
import { StatusBadge } from './scheduled-tasks/StatusBadge';
import ManualQuickAccountantImport from './ManualQuickAccountantImport';
import {
  HISTORY_PAGE_SIZE, periodText, reportName, requestedReports, runBadge, shanghaiTime, transactionReports,
  type HistoryStatus, type ReportSelection, type RunHistory, type ShopReport, type ShopRun,
} from './shopSyncReports';

const statusOptions = [
  ['all', '全部记录'], ['attention', '需处理'], ['completed', '已完成'],
] as const;

type Props = {
  history: RunHistory;
  platform: ShopPlatform;
  reports: readonly ReportSelection[];
  loading: boolean;
  hasShop: boolean;
  status: HistoryStatus;
  report: ReportSelection | 'all';
  page: number;
  pageSize?: number;
  locked: boolean;
  canRetry: boolean;
  onStatusChange: (status: HistoryStatus) => void;
  onReportChange: (report: ReportSelection | 'all') => void;
  onPageChange: (page: number) => void;
  onDownload: (run: ShopRun, report: ShopReport) => void;
  onDelete: (run: ShopRun) => void;
  onRetry: (run: ShopRun) => void;
  onLogin: () => void;
  canLogin: boolean;
  onImported?: () => void;
};

export default function ShopSyncHistory({ history, platform, reports, loading, hasShop, status, report, page, locked,
  pageSize = HISTORY_PAGE_SIZE, canRetry, onStatusChange, onReportChange, onPageChange, onDownload, onDelete, onRetry, onLogin, canLogin, onImported }: Props) {
  const [deleteTarget, setDeleteTarget] = useState<ShopRun>();
  const pages = Math.max(1, Math.ceil(history.total / pageSize));

  return (
    <section aria-labelledby={`${platform}-sync-runs`} aria-busy={loading} className="overflow-hidden rounded-xl border border-border bg-card">
      <header className="flex flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-5">
        <h2 id={`${platform}-sync-runs`} className="text-base font-semibold">采集记录</h2>
        {hasShop && (
          <Select value={report} onValueChange={(value) => onReportChange(value as Props['report'])}>
            <SelectTrigger aria-label="筛选采集记录报表" className="max-w-full"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部报表</SelectItem>
              {reports.map((kind) => <SelectItem key={kind} value={kind}>
                {kind === 'transactions' ? '订单和退款' : reportName(kind, platform)}
              </SelectItem>)}
            </SelectContent>
          </Select>
        )}
        {hasShop && (
          <div role="group" aria-label="筛选采集记录状态" className="-mb-4 flex w-full flex-wrap gap-x-4 gap-y-1">
            {statusOptions.map(([value, label]) => (
              <button key={value} type="button" aria-pressed={value === status} onClick={() => onStatusChange(value)}
                className="border-b-2 border-transparent px-0.5 pt-1 pb-3 text-sm text-muted-foreground hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring aria-pressed:border-primary aria-pressed:font-medium aria-pressed:text-primary">
                {label}
              </button>
            ))}
          </div>
        )}
      </header>

      {history.items.length > 0 ? (
        <div className="overflow-x-auto border-t border-border">
          <table className="w-full min-w-[575px] text-left text-sm">
            <thead className="bg-primary/[0.035] text-muted-foreground">
              <tr>{['报表', '采集范围', '状态', '操作'].map((name) => (
                <th key={name} scope="col" className="px-4 py-2.5 text-xs font-medium sm:px-5">{name}</th>
              ))}</tr>
            </thead>
            <tbody>
              {history.items.map((run) => {
                const [tone, label] = runBadge(run, platform);
                const startedAt = run.created_at && shanghaiTime(run.created_at);
                return (
                  <tr key={run.id} className="border-t border-border align-top">
                    <td className="px-4 py-3 font-medium sm:px-5">
                      <div className="flex flex-wrap gap-x-3 gap-y-1">
                        {requestedReports(run).map((kind) => {
                          const found = run.reports.find((item) => item.kind === kind);
                          return <span key={kind}>{reportName(kind, platform)}
                            {found && platform === ShopPlatform.Tmall && transactionReports.includes(kind) && ` · ${found.row_count} 条`}
                          </span>;
                        })}
                      </div>
                      {startedAt && <p className="mt-0.5 text-xs font-normal text-muted-foreground tabular-nums">提交于 {startedAt}</p>}
                    </td>
                    <td className="px-4 py-3 tabular-nums sm:px-5">{periodText(run)}</td>
                    <td className="px-4 py-3 sm:px-5">
                      <StatusBadge tone={tone}>{label}</StatusBadge>
                      {run.error && <p className="mt-1 max-w-60 text-xs leading-relaxed text-muted-foreground">{run.error}</p>}
                    </td>
                    <td className="px-4 py-3 sm:px-5"><div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                      {run.reports.map((item) => (
                        <Button key={item.kind} type="button" variant="link" className="h-auto p-0"
                          aria-label={`下载${reportName(item.kind, platform)}`} disabled={locked} onClick={() => onDownload(run, item)}>
                          <Download aria-hidden="true" className="size-3.5" />
                          {run.report_kinds || (platform === ShopPlatform.Tmall && transactionReports.includes(item.kind))
                            ? `下载${reportName(item.kind, platform)}` : '下载'}
                        </Button>
                      ))}
                      {run.status === ShopRunState.Failed && <Button size="sm" variant="outline" disabled={!canRetry} onClick={() => onRetry(run)}>补跑</Button>}
                      {run.status === ShopRunState.Failed && platform === ShopPlatform.Tmall && requestedReports(run).length === 1 && requestedReports(run)[0] === 'quick_accountant_orders' && <ManualQuickAccountantImport run={run} disabled={locked} onImported={() => onImported?.()} />}
                      {run.status === ShopRunState.WaitingLogin && <Button size="sm" variant="outline" disabled={!canLogin} onClick={onLogin}>重新登录</Button>}
                      {(run.status === ShopRunState.Failed || run.status === ShopRunState.Succeeded) && (
                        <Button type="button" size="sm" variant="ghost" disabled={locked}
                          className="gap-1 px-1.5 text-destructive hover:bg-destructive/10 hover:text-destructive"
                          onClick={() => setDeleteTarget(run)}>
                          <Trash2 aria-hidden="true" className="size-3.5" />删除
                        </Button>
                      )}
                    </div></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="grid justify-items-center gap-2 border-t border-border px-4 py-7 text-center text-sm text-muted-foreground">
          <FolderOpen aria-hidden="true" className="size-5 text-primary" />
          <p>{loading ? '正在读取采集记录…' : !hasShop ? '绑定店铺后可查看采集记录。'
            : status !== 'all' || report !== 'all' ? '没有符合筛选条件的记录。' : '暂无采集记录。完成采集后可在这里下载原始报表。'}</p>
        </div>
      )}

      {history.total > 0 && (
        <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-border px-4 py-2.5 text-xs text-muted-foreground sm:px-5">
          <p className="tabular-nums">共 {history.total} 条</p>
          {pages > 1 && <div className="flex items-center gap-2">
            <Button type="button" variant="outline" size="icon-sm" aria-label="上一页" disabled={loading || page === 1} onClick={() => onPageChange(page - 1)}><ChevronLeft /></Button>
            <span className="tabular-nums">第 {page} / {pages} 页</span>
            <Button type="button" variant="outline" size="icon-sm" aria-label="下一页" disabled={loading || page >= pages} onClick={() => onPageChange(page + 1)}><ChevronRight /></Button>
          </div>}
        </footer>
      )}
      {deleteTarget && <ConfirmDialog open title="删除这条采集记录？" confirmText="确认删除"
        description={<>{requestedReports(deleteTarget).map(kind => reportName(kind, platform)).join('、')} · {periodText(deleteTarget)}
          <br />删除后无法在采集记录中找回，已归档的报表文件和分析数据会保留。</>}
        onOpenChange={open => { if (!open) setDeleteTarget(undefined); }}
        onConfirm={() => onDelete(deleteTarget)} loading={locked} />}
    </section>
  );
}
