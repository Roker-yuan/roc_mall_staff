import { useEffect, useState, type FormEvent } from 'react';
import {
  Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger, Input,
} from '@/components/ui';
import { api, TENANT_ID } from '@/api/client';

type Settings = { quick_accountant_export_password_configured: boolean };

export default function TmallShopSettings({ shop }: { shop: { profile_id: string; shop_name: string } }) {
  const path = `/api/enterprise/shop-sync/connections/${encodeURIComponent(shop.profile_id)}/tmall-settings?tenant_id=${encodeURIComponent(TENANT_ID)}`;
  const [open, setOpen] = useState(false);
  const [configured, setConfigured] = useState<boolean | null>(null);
  const [password, setPassword] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    void api.get<Settings>(path).then((settings) => {
      if (!cancelled) setConfigured(settings.quick_accountant_export_password_configured);
    }, () => {
      if (!cancelled) setError('无法读取店铺设置，请关闭后重试。');
    });
    return () => { cancelled = true; };
  }, [open, path]);

  function changeOpen(next: boolean) {
    if (saving) return;
    setPassword('');
    setConfigured(null);
    setError('');
    setNotice('');
    setOpen(next);
  }

  async function save(value: string | null) {
    setSaving(true);
    setError('');
    setNotice('');
    setPassword('');
    try {
      const result = await api.put<Settings>(path, { quick_accountant_export_password: value });
      setConfigured(result.quick_accountant_export_password_configured);
      setNotice(value ? '已保存，快计师采集会自动验证。' : '已清除，快计师采集会恢复手动验证。');
    } catch (exception) {
      setError(exception instanceof Error ? exception.message : '无法保存店铺设置。');
    } finally {
      setSaving(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void save(password);
  }

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogTrigger asChild><Button variant="outline" size="sm" className="ml-auto">配置导出密码</Button></DialogTrigger>
      {open && <DialogContent onEscapeKeyDown={() => changeOpen(false)}>
        <DialogHeader>
          <DialogTitle>天猫店铺设置</DialogTitle>
          <DialogDescription>{shop.shop_name}</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-3">
          <label className="grid gap-2 font-medium">
            快计师导出密码
            <Input type="password" autoComplete="new-password" required minLength={6} maxLength={16}
              pattern="(?=.*[A-Za-z])(?=.*[0-9])[A-Za-z0-9]{6,16}" disabled={saving || configured === null}
              value={password} onChange={(event) => setPassword(event.target.value)} />
          </label>
          <p className="text-xs text-muted-foreground">
            {configured === null ? (error ? '' : '正在读取设置…') : configured ? '已配置自动验证。' : '未配置，导出时需手动验证。'}
            {configured !== null && ' 请输入快计师已设置的 6–16 位字母和数字密码。'}
          </p>
          {error && <p role="alert" className="text-destructive">{error}</p>}
          {notice && <p role="status">{notice}</p>}
          <div className="flex flex-wrap justify-end gap-2">
            {configured && <Button type="button" variant="outline" disabled={saving} onClick={() => void save(null)}>清除密码</Button>}
            <Button type="submit" disabled={saving || configured === null || !password}>保存</Button>
          </div>
        </form>
      </DialogContent>}
    </Dialog>
  );
}
