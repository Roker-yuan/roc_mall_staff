import { useEffect, useState } from 'react';
import { api } from '@/api/client';
import { Button } from '@/components/ui';

const metrics = {
  shops: '覆盖店铺',
  collections: '成功采集',
  reports: '归档报表',
  report_rows: '报表行数',
  tasks: '定时任务成功次数',
};
type Totals = Record<keyof typeof metrics, number> & { task_failures: number; collection_failures: number };
type Summary = { current: Totals; previous: Totals; days: number };
const number = new Intl.NumberFormat('zh-CN');

export default function SubscriptionActivity({ tenant }: { tenant: string }) {
  const [open, setOpen] = useState(false);
  const [days, setDays] = useState(30);
  const [retry, setRetry] = useState(0);
  const [summary, setSummary] = useState<Summary>();
  const [error, setError] = useState(false);
  useEffect(() => {
    if (!open) return;
    let active = true;
    setError(false);
    setSummary(undefined);
    api.get<Summary>(`/api/enterprise/subscription/activity?tenant_id=${encodeURIComponent(tenant)}&days=${days}`)
      .then(data => { if (active) setSummary(data); })
      .catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, [open, tenant, days, retry]);

  return <details className="mt-4 border-t border-[#edf1f3] pt-4 text-sm" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-medium text-[#1c3039]">本机工作统计</summary>
    <div className="mt-3 flex items-center justify-between gap-2">
      <p className="text-xs text-[#526775]">只统计当前企业在本机的工作记录。</p>
      <div className="flex shrink-0 gap-1">
        {[7, 30].map(value => <Button type="button" key={value} variant={days === value ? 'secondary' : 'ghost'}
          size="sm" aria-pressed={days === value} onClick={() => setDays(value)}>近 {value} 天</Button>)}
      </div>
    </div>
    {error ? <p role="alert">读取统计失败。<Button variant="ghost" onClick={() => setRetry(n => n + 1)}>重试</Button></p> :
      summary ? <>
        <table className="my-3 w-full text-right tabular-nums">
          <thead className="text-xs text-[#526775]"><tr>
            <th scope="col" className="py-2 text-left">工作内容</th>
            <th scope="col">近 {summary.days} 天</th><th scope="col">此前 {summary.days} 天</th><th scope="col">变化</th>
          </tr></thead>
          <tbody>{(Object.keys(metrics) as Array<keyof typeof metrics>).map(key => {
            const total = summary.current[key];
            const previous = summary.previous[key];
            const diff = total - previous;
            return <tr key={key} className="border-t border-[#edf1f3]">
              <th scope="row" className="py-2 text-left font-normal">{metrics[key]}</th>
              <td className="font-medium">{number.format(total)}</td>
              <td className="text-[#526775]">{number.format(previous)}</td>
              <td className={diff > 0 ? 'text-teal-700' : 'text-[#526775]'}>{diff > 0 ? '+' : ''}{number.format(diff)}</td>
            </tr>;
          })}</tbody>
        </table>
        {(summary.current.collection_failures > 0 || summary.current.task_failures > 0) &&
          <p className="mb-2 text-amber-800">本期有 {summary.current.collection_failures} 次采集失败、{summary.current.task_failures} 次定时任务失败，可在对应任务记录中查看原因。</p>}
        <p className="text-xs leading-5 text-[#526775]">采集按创建时间统计，仅计入未删除的成功采集及其报表。行数为各报表合计，重复采集可能包含相同订单。定时任务按完成时间统计。</p>
      </> : open && <p role="status" className="py-3 text-xs">正在读取本机记录…</p>}
  </details>;
}
