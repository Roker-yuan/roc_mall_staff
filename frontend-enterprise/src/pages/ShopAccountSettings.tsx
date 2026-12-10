
import { useEffect, useId, useState } from 'react';
import { Settings2, ShieldCheck, Store, Trash2 } from 'lucide-react';
import { api, TENANT_ID } from '@/api/client';
import { Button, Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, Input } from '@/components/ui';
import TmallShopSettings from './TmallShopSettings';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';

type Shop = { profile_id: string; shop_name: string };
type Settings = { username: string; password_configured: boolean };
export default function ShopAccountSettings({ shop, tmall, platformLabel, disabled = false, onChanged }: { shop: Shop; tmall: boolean; platformLabel: string; disabled?: boolean; onChanged: () => void }) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState<Settings | null>(null);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [confirmUnbind, setConfirmUnbind] = useState(false);
  const [tab, setTab] = useState('login');
  const [exportBusy, setExportBusy] = useState(false);
  const locked = busy || exportBusy;
  const root = '/api/enterprise/shop-sync/connections/' + encodeURIComponent(shop.profile_id);
  const query = '?tenant_id=' + encodeURIComponent(TENANT_ID);
  useEffect(() => {
    if (!open) return;
    let active = true;
    setValue(null); setError(''); setNotice(''); setPassword(''); setConfirmUnbind(false); setTab('login');
    void api.get<Settings>(root + '/login-settings' + query).then(v => { if (active) setValue(v); })
      .catch(e => { if (active) setError(e instanceof Error ? e.message : '读取设置失败，请重新打开。'); });
    return () => { active = false; };
  }, [open, root, query]);
  async function save(clear = false) {
    if (!value || disabled || locked) return;
    setBusy(true); setError(''); setNotice('');
    try {
      const updated = await api.put<Settings>(root + '/login-settings' + query, {
        username: value.username, password: password || null, clear_password: clear,
      });
      setValue(updated); setPassword(''); setNotice(clear ? '已清除登录密码。' : '已保存，打开登录窗口时会尝试使用此账号。');
    } catch (e) { setError(e instanceof Error ? e.message : '保存失败'); }
    finally { setBusy(false); }
  }
  async function unbind() {
    if (disabled || locked) return;
    setBusy(true); setError('');
    try {
      await api.post(root + '/unbind' + query, {});
      setPassword(''); setOpen(false); onChanged();
    } catch (e) { setError(e instanceof Error ? e.message : '解绑失败'); }
    finally { setBusy(false); }
  }
  return <>
    <Button size="sm" variant="outline" onClick={() => setOpen(true)}><Settings2 aria-hidden="true" />设置</Button>
    <Dialog open={open} onOpenChange={next => { if (!locked) { setOpen(next); setPassword(''); } }}>
      <DialogContent className="gap-0 overflow-hidden p-0 sm:max-w-xl max-h-[calc(100dvh-2rem)] overflow-y-auto"
        onEscapeKeyDown={() => { if (!locked) setOpen(false); }} onInteractOutside={e => { if (locked) e.preventDefault(); }}>
        <DialogHeader className="border-b px-6 pb-5 pt-6 pr-12">
          <DialogTitle className="text-lg font-semibold">店铺设置</DialogTitle>
          <div className="mt-3 flex min-w-0 items-center gap-3">
            <span className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary"><Store aria-hidden="true" className="size-5" /></span>
            <div className="min-w-0"><DialogDescription className="break-words font-medium text-foreground">{shop.shop_name}</DialogDescription>
              <p className="mt-1 text-xs text-muted-foreground">{platformLabel} · 配置仅对这家店铺生效</p></div>
          </div>
        </DialogHeader>
        <Tabs value={tab} onValueChange={next => { if (!locked) { setTab(next); setConfirmUnbind(false); } }} className="gap-0">
          <div className="border-b px-6 pt-3"><TabsList variant="line" className="w-full justify-start gap-4">
            <TabsTrigger value="login" disabled={locked}>登录账号</TabsTrigger>
            {tmall && <TabsTrigger value="export" disabled={locked}>报表导出</TabsTrigger>}
            <TabsTrigger value="manage" disabled={locked}>店铺管理</TabsTrigger>
          </TabsList></div>
          <TabsContent value="login" forceMount hidden={tab !== 'login'} className="space-y-5 p-6">
            <div className="flex items-start justify-between gap-3"><div><h2 className="font-semibold">账号与密码</h2>
              <p className="mt-1 text-xs leading-5 text-muted-foreground">保存后，登录时会自动尝试使用此账号。也可继续扫码登录。</p></div>
              <span className="shrink-0 rounded-full bg-primary/5 px-2 py-1 text-xs text-primary">{!value ? '读取中' : value.password_configured ? '已保存密码' : '未保存密码'}</span></div>
        <form className="space-y-4" onSubmit={e => { e.preventDefault(); void save(); }}>
          <label className="grid gap-2">登录账号<Input autoComplete="off" value={value?.username ?? ''} disabled={busy || !value || disabled}
            placeholder="请输入这家店铺的登录账号" onChange={e => { setNotice(''); setValue(v => v && ({ ...v, username: e.target.value })); }} maxLength={256} /></label>
          <label className="grid gap-2">登录密码<Input type="password" autoComplete="new-password" value={password}
            placeholder={value?.password_configured ? '已保存，留空保留' : '选填'} disabled={busy || !value || disabled}
            onChange={e => { setNotice(''); setPassword(e.target.value); }} maxLength={1024} /></label>
          <p className="flex items-start gap-2 rounded-lg bg-primary/5 p-3 text-xs leading-5 text-muted-foreground"><ShieldCheck className="mt-0.5 size-4 shrink-0" aria-hidden="true" />密码在本机加密保存。遇到验证码或安全验证时，会提示你在登录窗口完成。</p>
          <div className="flex justify-end gap-2">
            {value?.password_configured && <Button type="button" variant="outline" disabled={busy || disabled} onClick={() => void save(true)}>清除密码</Button>}
            <Button disabled={busy || !value || disabled} type="submit">{busy ? '保存中…' : '保存登录设置'}</Button>
          </div>
        </form>
        {disabled && <p className="text-xs text-muted-foreground">当前有登录或采集任务，请等待结束后修改设置。</p>}
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        {notice && <p role="status" className="text-sm text-primary">{notice}</p>}
          </TabsContent>
          {tmall && <TabsContent value="export" forceMount hidden={tab !== 'export'} className="p-6"><TmallShopSettings shop={shop} disabled={disabled} onBusyChange={setExportBusy} /></TabsContent>}
          <TabsContent value="manage" className="space-y-5 p-6">
            <div><h2 className="font-semibold">店铺绑定</h2><p className="mt-1 text-xs text-muted-foreground">管理这家店铺的登录会话与授权。</p></div>
        <div className="space-y-3 rounded-lg border border-destructive/20 p-4">
          <h3 className="flex items-center gap-2 font-medium"><Trash2 className="size-4 text-destructive" aria-hidden="true" />解绑店铺</h3>
          <p className="text-xs text-muted-foreground">解绑会清除已保存的密码和 MCP 授权，下次登录会重新建立会话。历史报表继续保留。</p>
          {confirmUnbind && <p className="text-sm font-medium" id={`${id}-unbind`}>确认解绑「{shop.shop_name}」？</p>}
          {confirmUnbind ? <div className="flex justify-end gap-2">
            <Button variant="outline" disabled={busy} onClick={() => setConfirmUnbind(false)}>取消</Button>
            <Button variant="destructive" aria-describedby={`${id}-unbind`} disabled={busy || disabled} onClick={() => void unbind()}>{busy ? '正在解绑…' : '确认解绑'}</Button>
          </div> : <Button variant="outline" className="text-destructive" disabled={busy || disabled} onClick={() => setConfirmUnbind(true)}>解绑店铺</Button>}
        </div>
        {disabled && <p className="text-xs text-muted-foreground">当前有登录或采集任务，请等待结束后解绑。</p>}
        {error && <p role="alert" className="text-destructive">{error}</p>}
          </TabsContent>
        </Tabs>
      </DialogContent>
    </Dialog>
  </>;
}
