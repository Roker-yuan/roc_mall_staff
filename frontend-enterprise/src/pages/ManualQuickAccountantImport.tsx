import { useState } from 'react';
import { api, TENANT_ID } from '@/api/client';
import { Button, Input } from '@/components/ui';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '@/components/ui/dialog';
import type { ShopRun } from './shopSyncReports';

export default function ManualQuickAccountantImport({ run, disabled, onImported }: {
  run: ShopRun; disabled: boolean; onImported: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function submit() {
    if (!file || !confirmed || busy) return;
    setBusy(true); setError('');
    try {
      await api.uploadFile(`/api/enterprise/shop-sync/runs/${encodeURIComponent(run.id)}/manual-quick-accountant?tenant_id=${encodeURIComponent(TENANT_ID)}&confirmed=true&filename=${encodeURIComponent(file.name)}`, file);
      setOpen(false); onImported();
    } catch (e) { setError(e instanceof Error ? e.message : '归档失败，请重试'); }
    finally { setBusy(false); }
  }
  return <>
    <Button size="sm" variant="outline" disabled={disabled} onClick={() => { setFile(null); setConfirmed(false); setError(''); setOpen(true); }}>导入报表</Button>
    <Dialog open={open} onOpenChange={(value) => { if (!busy) setOpen(value); }}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader><DialogTitle>手动导出并归档</DialogTitle>
          <DialogDescription>自动识别不可用时，可将千牛快计师导出的原始文件归档到这条采集记录。</DialogDescription></DialogHeader>
        <div className="space-y-4 text-sm">
          <ol className="list-decimal space-y-2 pl-5 text-muted-foreground">
            <li>在千牛打开当前店铺的快计师 → 交易管理 → 订单管理。</li>
            <li>选择主订单、付款时间，日期为 <strong className="text-foreground">{run.start_date} 至 {run.end_date}</strong>，筛选后导出 Excel。</li>
            <li>选择导出的原始 XLSX 文件。归档后可在本记录的操作列下载。</li>
          </ol>
          <Input aria-label="快计师原始 Excel 报表" type="file" accept=".xlsx" disabled={busy} onChange={(e) => {
            const next = e.target.files?.[0] || null;
            setConfirmed(false);
            if (next && next.size > 25 * 1024 * 1024) { setError('文件超过 25 MB，请缩小日期范围'); setFile(null); }
            else { setFile(next); setError(''); }
          }} />
          <label className="flex items-start gap-2 leading-relaxed"><input type="checkbox" checked={confirmed} disabled={busy || !file} onChange={(e) => setConfirmed(e.target.checked)} className="mt-1" />我已核对文件属于当前任务的店铺，付款日期与上方一致。系统检查文件完整性，不自动证明文件的店铺和日期归属。</label>
          {error && <p role="alert" className="text-destructive">{error}</p>}
          <div className="flex justify-end gap-2"><Button variant="outline" disabled={busy} onClick={() => setOpen(false)}>取消</Button><Button disabled={!file || !confirmed || busy} onClick={() => void submit()}>{busy ? '正在校验并归档…' : '确认并归档'}</Button></div>
        </div>
      </DialogContent>
    </Dialog>
  </>;
}
