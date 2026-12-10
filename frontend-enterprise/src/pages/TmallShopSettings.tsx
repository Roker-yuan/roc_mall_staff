import { useEffect, useState, type FormEvent } from 'react';
import { Button, Input } from '@/components/ui';
import { api, TENANT_ID } from '@/api/client';

type Settings = { quick_accountant_export_password_configured: boolean };

export default function TmallShopSettings({ shop, disabled = false, onBusyChange }: {
  shop: { profile_id: string; shop_name: string }; disabled?: boolean; onBusyChange: (busy: boolean) => void;
}) {
  const path = `/api/enterprise/shop-sync/connections/${encodeURIComponent(shop.profile_id)}/tmall-settings?tenant_id=${encodeURIComponent(TENANT_ID)}`;
  const [configured, setConfigured] = useState<boolean | null>(null);
  const [password, setPassword] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    let active = true;
    setConfigured(null); setPassword(''); setError(''); setNotice('');
    void api.get<Settings>(path).then(settings => {
      if (active) setConfigured(settings.quick_accountant_export_password_configured);
    }).catch(() => {
      if (active) setError('无法读取导出设置，请关闭后重试。');
    });
    return () => { active = false; };
  }, [path]);

  async function save(value: string | null) {
    if (disabled || saving || configured === null) return;
    setSaving(true); onBusyChange(true); setError(''); setNotice('');
    try {
      const result = await api.put<Settings>(path, { quick_accountant_export_password: value });
      setConfigured(result.quick_accountant_export_password_configured);
      setPassword('');
      setNotice(value ? '已保存，快计师采集会自动验证。' : '已清除，快计师采集会恢复手动验证。');
    } catch (exception) {
      setError(exception instanceof Error ? exception.message : '无法保存导出设置。');
    } finally {
      setSaving(false); onBusyChange(false);
    }
  }
  function submit(event: FormEvent) {
    event.preventDefault();
    void save(password);
  }

  return (
    <div className="space-y-5">
      <div className="flex items-start justify-between gap-3">
        <div><h2 className="font-semibold">快计师导出验证</h2>
          <p className="mt-1 text-xs leading-5 text-muted-foreground">通过本机千牛客户端导出订单报表，使用这家店铺保存的导出密码。</p></div>
        <span className="shrink-0 rounded-full bg-primary/5 px-2 py-1 text-xs text-primary">{configured === null ? '读取中' : configured ? '已配置' : '未配置'}</span>
      </div>
      <form onSubmit={submit} className="space-y-4">
        <label className="grid gap-2 font-medium">快计师导出密码
          <Input type="password" autoComplete="new-password" required minLength={6} maxLength={16}
            pattern="(?=.*[A-Za-z])(?=.*[0-9])[A-Za-z0-9]{6,16}" disabled={disabled || saving || configured === null}
            placeholder={configured ? '已保存，输入新密码可替换' : '请输入快计师中已设置的导出密码'}
            value={password} onChange={event => { setNotice(''); setPassword(event.target.value); }} />
        </label>
        <p className="text-xs leading-5 text-muted-foreground">6–16 位，包含字母和数字。此密码与店铺登录密码独立，在本机加密保存。</p>
        {!configured && configured !== null && <p className="rounded-lg bg-primary/5 p-3 text-xs leading-5 text-muted-foreground">尚未配置导出密码。快计师要求验证时，需要你手动完成。</p>}
        <div className="flex flex-wrap justify-end gap-2">
          {configured && <Button type="button" variant="outline" disabled={disabled || saving} onClick={() => void save(null)}>清除导出密码</Button>}
          <Button type="submit" disabled={disabled || saving || configured === null || !password}>{saving ? '保存中…' : '保存导出设置'}</Button>
        </div>
      </form>
      <p className="rounded-lg bg-primary/5 p-3 text-xs leading-5 text-muted-foreground">请先在千牛客户端登录这家店铺并确认已授权快计师。Mac 首次采集需在系统设置 → 隐私与安全性 → 辅助功能中允许 StaffDeck，然后重新打开应用。</p>
      {disabled && <p className="text-xs text-muted-foreground">当前有登录或采集任务，请等待结束后修改设置。</p>}
      {error && <p role="alert" className="text-destructive">{error}</p>}
      {notice && <p role="status" className="text-primary">{notice}</p>}
    </div>
  );
}
