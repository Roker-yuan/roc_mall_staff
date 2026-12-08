
import { useEffect, useState } from 'react';
import { api, TENANT_ID } from '@/api/client';
import { Button, Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, Input } from '@/components/ui';
import TmallShopSettings from './TmallShopSettings';

type Shop = { profile_id: string; shop_name: string };
type Settings = { username: string; password_configured: boolean };
export default function ShopAccountSettings({ shop, tmall, onChanged }: { shop: Shop; tmall: boolean; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState<Settings | null>(null);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [confirmUnbind, setConfirmUnbind] = useState(false);
  const root = '/api/enterprise/shop-sync/connections/' + encodeURIComponent(shop.profile_id);
  const query = '?tenant_id=' + encodeURIComponent(TENANT_ID);
  useEffect(() => {
    if (!open) return;
    let active = true;
    setValue(null); setError(''); setNotice(''); setPassword(''); setConfirmUnbind(false);
    void api.get<Settings>(root + '/login-settings' + query).then(v => { if (active) setValue(v); })
      .catch(e => { if (active) setError(e instanceof Error ? e.message : '读取设置失败，请重新打开。'); });
    return () => { active = false; };
  }, [open, root, query]);
  async function save(clear = false) {
    if (!value) return;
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
    setBusy(true); setError('');
    try {
      await api.post(root + '/unbind' + query, {});
      setPassword(''); setOpen(false); onChanged();
    } catch (e) { setError(e instanceof Error ? e.message : '解绑失败'); }
    finally { setBusy(false); }
  }
  return <>
    <Button size="sm" variant="outline" className="ml-auto" onClick={() => setOpen(true)}>设置</Button>
    <Dialog open={open} onOpenChange={next => { if (!busy) { setOpen(next); setPassword(''); } }}>
      <DialogContent>
        <DialogHeader><DialogTitle>店铺设置</DialogTitle><DialogDescription>{shop.shop_name}</DialogDescription></DialogHeader>
        <form className="space-y-4" onSubmit={e => { e.preventDefault(); void save(); }}>
          <label className="grid gap-2">登录账号<Input autoComplete="off" value={value?.username ?? ''} disabled={busy || !value}
            onChange={e => setValue(v => v && ({ ...v, username: e.target.value }))} maxLength={256} /></label>
          <label className="grid gap-2">登录密码<Input type="password" autoComplete="new-password" value={password}
            placeholder={value?.password_configured ? '已保存，留空保留' : '选填'} disabled={busy || !value}
            onChange={e => setPassword(e.target.value)} maxLength={1024} /></label>
          <p className="text-xs text-muted-foreground">密码在本机加密保存。需要验证码或安全验证时，请在店铺登录窗口完成。</p>
          <div className="flex justify-end gap-2">
            {value?.password_configured && <Button type="button" variant="outline" disabled={busy} onClick={() => void save(true)}>清除密码</Button>}
            <Button disabled={busy || !value} type="submit">{busy ? '处理中…' : '保存'}</Button>
          </div>
        </form>
        {tmall && <div className="flex items-center justify-between border-t pt-4"><span>快计师导出验证</span><TmallShopSettings shop={shop} /></div>}
        <div className="space-y-3 border-t pt-4">
          <p className="text-xs text-muted-foreground">解绑会清除已保存的密码和 MCP 授权，下次登录会重新建立会话。历史报表继续保留。</p>
          {confirmUnbind ? <div className="flex justify-end gap-2">
            <Button variant="outline" disabled={busy} onClick={() => setConfirmUnbind(false)}>取消</Button>
            <Button variant="destructive" disabled={busy} onClick={() => void unbind()}>确认解绑</Button>
          </div> : <Button variant="outline" disabled={busy} onClick={() => setConfirmUnbind(true)}>解绑店铺</Button>}
        </div>
        {error && <p role="alert" className="text-destructive">{error}</p>}
        {notice && <p role="status">{notice}</p>}
      </DialogContent>
    </Dialog>
  </>;
}
