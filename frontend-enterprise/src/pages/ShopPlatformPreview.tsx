import { Archive, ChartNoAxesCombined, Megaphone, ReceiptText, RotateCcw, Wallet } from 'lucide-react';
import type { ShopPlatform } from '@/enums/shopSync';

export type ReportGroup = { id: string; name: string; description: string };

const icons: Record<string, typeof ReceiptText> = {
  orders: ReceiptText,
  refunds: RotateCcw,
  sales: ChartNoAxesCombined,
  promotion: Megaphone,
  costs: Wallet,
};

export function ShopReportPlan({ platform, groups }: { platform: ShopPlatform; groups: ReportGroup[] }) {
  if (!groups.length) return null;
  return (
    <section aria-labelledby={`${platform}-report-heading`} className="min-w-0 px-5 py-4 sm:px-6">
      <h2 id={`${platform}-report-heading`} className="text-sm font-semibold">拟接入报表</h2>
      <ul className="mt-2 grid lg:grid-cols-2 lg:gap-x-8">
        {groups.map(({ id, name, description }) => {
          const Icon = icons[id] ?? ReceiptText;
          return (
            <li key={id} className="flex items-center gap-3 border-b border-border/80 py-3 last:border-0 lg:last:border-b">
              <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-primary/8 text-primary">
                <Icon aria-hidden="true" className="size-4" />
              </span>
              <div className="min-w-0">
                <h3 className="text-sm font-medium">{name}</h3>
                <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{description}</p>
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

export default function ShopPlatformPreview({ platform, label, groups }: { platform: ShopPlatform; label: string; groups: ReportGroup[] }) {
  return (
    <div className="overflow-hidden rounded-xl border border-border bg-card text-card-foreground">
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-5 py-5 sm:px-6">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">{label}店铺</h1>
          <p className="mt-1 text-sm leading-relaxed text-muted-foreground">当前版本暂未开放{label}店铺绑定。</p>
        </div>
        <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-600/25 bg-amber-500/10 px-2.5 py-1 text-xs font-medium text-amber-800 dark:text-amber-200">
          <span aria-hidden="true" className="size-1.5 rounded-full bg-amber-600 dark:bg-amber-400" />
          待接入
        </span>
      </header>

      <div>
        <ShopReportPlan platform={platform} groups={groups} />

        <div className="flex items-center gap-2.5 border-t border-border bg-primary/[0.035] px-5 py-3 text-sm text-muted-foreground sm:px-6">
          <Archive aria-hidden="true" className="size-4 text-primary" />
          <p>暂无采集记录</p>
        </div>
      </div>
    </div>
  );
}
