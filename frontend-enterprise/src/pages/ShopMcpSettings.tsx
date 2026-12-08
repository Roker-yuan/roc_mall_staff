import { useState, type FormEvent } from 'react';
import { api, TENANT_ID } from '@/api/client';
import {
  Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger, Input,
} from '@/components/ui';
import { ShopPlatform } from '@/enums/shopSync';

type Shop = { profile_id: string; shop_name: string };
type Connector = { id: string; label: string; shop_ids: string[]; allow_collect: boolean };
type IssuedConnector = Connector & { token: string };

const origin = '/api/enterprise/shop-sync';
const tenant = 'tenant_id=' + encodeURIComponent(TENANT_ID);
const connectorsUrl = origin + '/mcp/connectors?' + tenant;

export default function ShopMcpSettings({ platforms }: { platforms: { id: ShopPlatform; label: string }[] }) {
  const [open, setOpen] = useState(false);
  const [shops, setShops] = useState<(Shop & { platform: string })[]>([]);
  const [connectors, setConnectors] = useState<Connector[]>([]);
  const [selection, setSelection] = useState<string[]>([]);
  const [label, setLabel] = useState('');
  const [collect, setCollect] = useState(false);
  const [issued, setIssued] = useState<IssuedConnector>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);

  async function changeOpen(value: boolean) {
    if (busy) return;
    setOpen(value);
    setIssued(undefined);
    setCopied(false);
    setError('');
    if (!value) return;
    setBusy(true);
    try {
      const [configured, ...groups] = await Promise.all([
        api.get<Connector[]>(connectorsUrl),
        ...platforms.map(({ id, label: name }) => api.get<Shop[]>(origin + '/connections?' + tenant + '&platform=' + id)
          .then((rows) => rows.map((shop) => ({ ...shop, platform: name })))),
      ]);
      setConnectors(configured);
      setShops(groups.flat());
    } catch (err) {
      setError(err instanceof Error ? err.message : '无法读取 MCP 配置');
    } finally {
      setBusy(false);
    }
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!label.trim() || !selection.length || busy) return;
    setBusy(true);
    setError('');
    setCopied(false);
    try {
      const connector = await api.post<IssuedConnector>(connectorsUrl, {
        label, shop_ids: selection, allow_collect: collect,
      });
      const { token: _token, ...summary } = connector;
      setConnectors((rows) => [summary, ...rows]);
      setIssued(connector);
      setSelection([]);
      setLabel('');
      setCollect(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : '创建连接器失败');
    } finally {
      setBusy(false);
    }
  }

  async function revoke(id: string) {
    setBusy(true);
    setError('');
    try {
      await api.delete(origin + '/mcp/connectors/' + encodeURIComponent(id) + '?' + tenant);
      setConnectors((rows) => rows.filter((row) => row.id !== id));
      if (issued?.id === id) setIssued(undefined);
    } catch (err) {
      setError(err instanceof Error ? err.message : '撤销连接器失败');
    } finally {
      setBusy(false);
    }
  }

  async function copyToken() {
    if (!issued) return;
    try {
      await navigator.clipboard.writeText(issued.token);
      setCopied(true);
    } catch {
      setError('无法写入剪贴板，请手动复制令牌。');
    }
  }

  const endpoint = window.location.origin + origin + '/mcp';
  return (
    <Dialog open={open} onOpenChange={(value) => void changeOpen(value)}>
      <DialogTrigger asChild><Button type="button" size="sm" variant="outline">MCP 接入</Button></DialogTrigger>
      <DialogContent className="max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>店铺采集 MCP</DialogTitle>
          <DialogDescription>为外部应用选择可访问的店铺和采集权限。报表原文件可在 StaffDeck 下载。</DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          <label htmlFor="shop-mcp-url" className="text-sm font-medium">本机 MCP 地址</label>
          <Input id="shop-mcp-url" value={endpoint} readOnly />
        </div>
        <form onSubmit={create} className="space-y-3">
          <div className="space-y-2">
            <label htmlFor="shop-mcp-name" className="text-sm font-medium">连接器名称</label>
            <Input id="shop-mcp-name" placeholder="例如 WorkBuddy" value={label} maxLength={100}
              onChange={(event) => setLabel(event.target.value)} />
          </div>
          <fieldset className="space-y-1 rounded-md border border-border p-3">
            <legend className="px-1 text-sm font-medium">可访问的店铺</legend>
            {!shops.length && <p className="text-sm text-muted-foreground">{busy ? '正在读取…' : '完成店铺绑定后可授权。'}</p>}
            {shops.map((shop) => (
              <label className="flex items-center gap-2 py-1 text-sm" key={shop.profile_id}>
                <input type="checkbox" checked={selection.includes(shop.profile_id)}
                  onChange={(event) => setSelection((ids) => event.target.checked
                    ? [...ids, shop.profile_id] : ids.filter((id) => id !== shop.profile_id))} />
                {shop.platform} · {shop.shop_name}
              </label>
            ))}
          </fieldset>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={collect} onChange={(event) => setCollect(event.target.checked)} />
            允许发起采集
          </label>
          <Button type="submit" disabled={busy || !label.trim() || !selection.length}>创建连接器</Button>
        </form>
        {issued && <div className="space-y-2 rounded-md border border-border p-3">
          <label htmlFor="shop-mcp-token" className="text-sm font-medium">连接令牌（仅显示一次）</label>
          <Input readOnly id="shop-mcp-token" value={issued.token} onFocus={(event) => event.target.select()} />
          <Button type="button" size="sm" variant="outline" onClick={() => void copyToken()}>
            {copied ? '已复制' : '复制令牌'}
          </Button>
        </div>}
        {connectors.length > 0 && <ul aria-label="已授权连接器" className="divide-y divide-border border-t border-border">
          {connectors.map((connector) => (
            <li key={connector.id} className="flex items-center justify-between gap-2 py-2">
              <div className="min-w-0">
                <p className="break-words text-sm font-medium">{connector.label}</p>
                <p className="text-xs text-muted-foreground">
                  {connector.shop_ids.length} 家店铺 · {connector.allow_collect ? '查询和采集' : '查询'}
                </p>
              </div>
              <Button type="button" size="sm" variant="outline" disabled={busy}
                aria-label={connector.label + ' 撤销授权'} onClick={() => void revoke(connector.id)}>撤销授权</Button>
            </li>
          ))}
        </ul>}
        {error && <p className="text-sm text-destructive" role="alert">{error}</p>}
      </DialogContent>
    </Dialog>
  );
}
