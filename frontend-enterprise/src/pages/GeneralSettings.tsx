import { useLocation } from 'react-router-dom';
import { useEffect, useState, type ReactNode } from 'react';
import { ArrowUpRight, CalendarDays, Check, Globe2, ListFilter, RefreshCw, Settings2 } from 'lucide-react';
import { Button, Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui';
import { Switch } from '@/components/ui/switch';
import { useI18n, type AppLocale } from '@/i18n';
import { useWorkspacePreferences, type WorkspacePreferences } from '@/lib/workspace-preferences';
import AccountProfile from '@/components/AccountProfile';
import SubscriptionSettings from '@/components/SubscriptionSettings';
import StorageSettings from '@/components/StorageSettings';
import { OPEN_ABOUT_EVENT, useUpdatePreferences } from '@/hooks/use-update-preferences';

function SettingRow({ icon, title, description, children }: { icon: ReactNode; title: string; description: string; children: ReactNode }) {
  return <div className="flex flex-wrap items-center justify-between gap-x-8 gap-y-4 py-6">
    <div className="flex min-w-0 flex-1 items-start gap-3.5"><span className="mt-0.5 shrink-0 text-[#667781] [&>svg]:size-[18px]" aria-hidden="true">{icon}</span>
      <div><h3 className="text-sm font-medium text-[#1c3039]">{title}</h3><p className="mt-1.5 max-w-md text-xs leading-5 text-[#687985]">{description}</p></div>
    </div><div className="ml-8 shrink-0 sm:ml-0">{children}</div>
  </div>;
}

export default function GeneralSettings() {
  const location = useLocation();
  useEffect(() => {
    if (location.hash === '#application-updates') {
      document.getElementById('application-updates')?.scrollIntoView({ block: 'center' });
    }
  }, [location]);
  const { locale, setLocale } = useI18n();
  const { preferences, update } = useWorkspacePreferences();
  const { preferences: updates, preferenceError, savingPreference, loadPreferences, toggleAutoDownload } = useUpdatePreferences();
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  function save(patch: Partial<WorkspacePreferences>) {
    try { update(patch); setError(''); setNotice('偏好已保存'); }
    catch { setNotice(''); setError('当前设备无法保存设置，请检查可用存储空间后重试。'); }
  }
  return <main className="mx-auto w-full max-w-4xl px-4 py-6 sm:px-8 sm:py-10">
    <header className="mb-8 flex items-start justify-between gap-4">
      <div><h1 className="flex items-center gap-3 text-2xl font-semibold tracking-tight text-[#1c3039]"><Settings2 className="size-6 text-primary" aria-hidden="true" />通用设置</h1>
        <p className="mt-2 text-sm leading-6 text-[#687985]">调整语言、采集习惯和应用更新方式。</p></div>
      {notice && <span role="status" className="mt-2 flex items-center gap-1.5 text-xs text-primary"><Check className="size-3.5" />{notice}</span>}
    </header>
    <AccountProfile />
    <section aria-labelledby="workspace-preferences" className="rounded-xl border border-[#e6ebee] bg-white px-5 sm:px-7">
      <div className="flex items-center justify-between gap-4 border-b border-[#edf1f3] py-5"><div><h2 id="workspace-preferences" className="font-semibold text-[#1c3039]">工作偏好</h2><p className="mt-1 text-xs text-[#687985]">修改后自动保存，在当前设备生效。</p></div><Button variant="ghost" size="sm" onClick={() => { setLocale('zh-CN'); save({ collectionDays: 1, historyPageSize: 8 }); }}>恢复默认偏好</Button></div>
      <div className="divide-y divide-[#edf1f3]">
        <SettingRow icon={<Globe2 />} title="系统语言" description="切换菜单、页面和操作提示的显示语言。">
          <Select value={locale} onValueChange={value => { setLocale(value as AppLocale); setNotice('偏好已保存'); }}>
            <SelectTrigger aria-label="系统语言" className="h-9! w-40"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="zh-CN">中文</SelectItem><SelectItem value="en-US">English</SelectItem></SelectContent>
          </Select>
        </SettingRow>
        <SettingRow icon={<CalendarDays />} title="默认采集日期" description="进入店铺采集时使用的日期范围，均截至昨天，按北京时间计算。">
          <Select value={String(preferences.collectionDays)} onValueChange={value => save({ collectionDays: Number(value) as WorkspacePreferences['collectionDays'] })}>
            <SelectTrigger aria-label="默认采集日期" className="h-9! w-40"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="1">昨天</SelectItem><SelectItem value="7">近 7 天</SelectItem><SelectItem value="30">近 30 天</SelectItem></SelectContent>
          </Select>
        </SettingRow>
        <SettingRow icon={<ListFilter />} title="采集记录每页条数" description="统一设置各平台采集记录的分页大小。">
          <Select value={String(preferences.historyPageSize)} onValueChange={value => save({ historyPageSize: Number(value) as WorkspacePreferences['historyPageSize'] })}>
            <SelectTrigger aria-label="采集记录每页条数" className="h-9! w-40"><SelectValue /></SelectTrigger>
            <SelectContent>{[8, 20, 50].map(value => <SelectItem key={value} value={String(value)}>{value} 条 / 页</SelectItem>)}</SelectContent>
          </Select>
        </SettingRow>
      </div>
    </section>
    {error && <p role="alert" className="mt-3 text-sm text-destructive">{error}</p>}
    <SubscriptionSettings />
    <StorageSettings />
    <section aria-labelledby="application-updates" className="mt-6 rounded-xl border border-[#e6ebee] bg-white px-5 sm:px-7">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#edf1f3] py-5"><h2 id="application-updates" className="font-semibold text-[#1c3039]">应用更新</h2>
        <Button variant="ghost" size="sm" onClick={() => window.dispatchEvent(new Event(OPEN_ABOUT_EVENT))}>版本与更新<ArrowUpRight className="size-3.5" /></Button></div>
      <SettingRow icon={<RefreshCw />} title="自动下载更新" description="后台检查并准备新版本，就绪后提醒你。">
        <Switch aria-label="自动下载更新" checked={updates?.auto_download ?? false} disabled={!updates?.can_configure || savingPreference} onCheckedChange={enabled => void toggleAutoDownload(enabled)} />
      </SettingRow>
      {!updates && !preferenceError && <p role="status" className="pb-5 text-xs text-[#687985]">正在读取更新设置…</p>}
      {updates && !updates.can_configure && <p className="pb-5 text-xs text-[#687985]">请在已安装的桌面端使用管理员账号配置自动更新。</p>}
      {preferenceError && <div role="alert" className="flex items-center justify-between gap-3 pb-5 text-xs text-destructive"><span>{preferenceError}</span><Button size="sm" variant="outline" onClick={() => void loadPreferences()}>重试</Button></div>}
    </section>
    <p className="mt-5 px-1 text-xs leading-5 text-[#687985]">店铺账号、密码和导出验证，请在对应店铺的设置中管理。</p>
  </main>;
}
