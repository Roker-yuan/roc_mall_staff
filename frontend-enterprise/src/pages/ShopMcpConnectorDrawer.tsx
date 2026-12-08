import { useEffect, useState, type FormEvent } from 'react';
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, Button, Input, Sheet, SheetContent, SheetDescription,
  SheetHeader, SheetTitle, Tabs, TabsContent, TabsList, TabsTrigger,
} from '@/components/ui';
import { api } from '@/api/client';
import {
  appLabels, connectorUrl, formatMcpTime, mcpConnectorsUrl, mcpTenant, mcpUrl, platformLabels, statusLabels,
  type ClientApp, type Connector, type ConnectorStatus, type IssuedConnector, type McpShop,
} from './shopMcp';

type Permission = 'read' | 'collect';
type Setup = {
  url: string;
  version: string;
  packaged: boolean;
  auto_discovery: boolean;
  workbuddy: { type: 'stdio'; command: string; args: string[] } | null;
};
type Diagnosis = {
  status: ConnectorStatus;
  last_used_at: string | null;
  token_check: 'not_checked' | 'valid' | 'mismatch' | 'paused' | 'revoked' | 'owner_unavailable';
  available_count: number;
  missing_count: number;
};
type Action = 'pause' | 'resume' | 'rotate' | 'revoke';
const actions = {
  pause: { title: '暂停连接器', description: '暂停后，客户端将无法查询或发起新采集。恢复后可继续使用现有令牌。' },
  resume: { title: '恢复连接器', description: '恢复后，客户端可按当前店铺授权继续使用原令牌。' },
  rotate: { title: '轮换令牌', description: '旧令牌会立即失效。请保存新令牌并更新客户端。' },
  revoke: { title: '撤销授权', description: '撤销后，当前令牌永久失效，客户端将无法发起新调用。已排队的采集任务会继续处理。' },
};
const tokenChecks = {
  not_checked: '本机服务可达。输入令牌可核对它是否属于当前连接器。',
  valid: '令牌在当前 StaffDeck 实例有效。',
  mismatch: '令牌与当前连接器不匹配。请检查是否用了旧令牌或另一套 StaffDeck 的配置。',
  paused: '令牌属于当前连接器，连接器已暂停。',
  revoked: '连接器已撤销，令牌无法使用。',
  owner_unavailable: '签发该令牌的管理员已失去授权。请使用当前管理员创建新的连接器。',
};
const selectClass = 'h-8 max-w-full rounded-lg border border-input bg-background px-2 text-sm';

function downloadToken(issued: IssuedConnector) {
  const url = URL.createObjectURL(new Blob([issued.token + '\n'], { type: 'text/plain;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'staffdeck-' + issued.id + '.token';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30_000);
}

export default function ShopMcpConnectorDrawer({ initial, onClose, onRestoreFocus, onChanged }: {
  initial?: Connector;
  onClose: () => void;
  onRestoreFocus: () => void;
  onChanged: () => void;
}) {
  const [connector, setConnector] = useState(initial);
  const [tab, setTab] = useState('permissions');
  const [label, setLabel] = useState(initial?.label ?? '');
  const [app, setApp] = useState<ClientApp | ''>(initial?.client_app ?? (initial ? '' : 'workbuddy'));
  const [shops, setShops] = useState<McpShop[]>();
  const [setup, setSetup] = useState<Setup>();
  const [loadError, setLoadError] = useState('');
  const [setupError, setSetupError] = useState(false);
  const [query, setQuery] = useState('');
  const [permissions, setPermissions] = useState<Record<string, Permission>>(() => {
    const collect = new Set(initial?.collect_shop_ids);
    return Object.fromEntries((initial?.shop_ids ?? []).map((id) => [id, collect.has(id) ? 'collect' : 'read']));
  });
  const [issued, setIssued] = useState<IssuedConnector>();
  const [tokenPath, setTokenPath] = useState('');
  const [testToken, setTestToken] = useState('');
  const [diagnosis, setDiagnosis] = useState<Diagnosis>();
  const [confirm, setConfirm] = useState<Action>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const revoked = connector?.status === 'revoked';

  useEffect(() => {
    let active = true;
    void api.get<McpShop[]>(mcpUrl + '/shops?' + mcpTenant).then((result) => {
      if (active) setShops(result);
    }).catch((err) => {
      if (active) setLoadError(err instanceof Error ? err.message : '无法读取店铺。');
    });
    void api.get<Setup>(mcpUrl + '/setup?' + mcpTenant).then((result) => {
      if (active) setSetup(result);
    }).catch(() => { if (active) setSetupError(true); });
    return () => { active = false; };
  }, []);

  const shopIds = Object.keys(permissions);
  const available = new Set(shops?.map((shop) => shop.profile_id));
  const unavailable = shops ? shopIds.filter((id) => !available.has(id)) : [];
  const filteredShops = shops?.filter((shop) => (
    (platformLabels[shop.platform] + ' ' + shop.shop_name).toLowerCase().includes(query.trim().toLowerCase())
  )) ?? [];
  const path = tokenPath.trim();
  const absoluteTokenPath = /^(?:[A-Za-z]:[\\/]|\/(?!\/))/.test(path);
  const workbuddyConfig = setup?.workbuddy && absoluteTokenPath && connector ? JSON.stringify({
    mcpServers: {
      ['staffdeck-shop-sync-' + connector.id]: {
        ...setup.workbuddy,
        args: [...setup.workbuddy.args.slice(0, -1), path],
      },
    },
  }, null, 2) : '';

  async function run(action: () => Promise<void>, failure: string) {
    if (busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : failure);
    } finally {
      setBusy(false);
    }
  }

  function changePermission(id: string, value: string) {
    setPermissions((current) => {
      const updated = { ...current };
      if (value === 'read' || value === 'collect') updated[id] = value;
      else delete updated[id];
      return updated;
    });
  }

  const canSave = Boolean(shops && label.trim() && shopIds.length && !unavailable.length && !revoked && !busy);

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSave) return;
    const body = {
      label, client_app: app || null, shop_ids: shopIds, collect_shop_ids: shopIds.filter((id) => permissions[id] === 'collect'),
    };
    void run(async () => {
      if (connector) {
        setConnector(await api.put<Connector>(connectorUrl(connector.id), body));
        setNotice('授权已保存，继续使用现有配置和令牌。');
      } else {
        const created = await api.post<IssuedConnector>(mcpConnectorsUrl + '?' + mcpTenant, body);
        const { token: _token, ...connection } = created;
        setConnector(connection);
        setIssued(created);
        setTab('connection');
      }
      setDiagnosis(undefined);
      onChanged();
    }, '保存连接器失败。');
  }

  function applyAction(action: Action) {
    if (!connector || revoked) return;
    setConfirm(undefined);
    void run(async () => {
      if (action === 'rotate') {
        const result = await api.post<IssuedConnector>(connectorUrl(connector.id, '/rotate'));
        const { token: _token, ...connection } = result;
        setConnector(connection);
        setIssued(result);
        setTestToken('');
        setTab('connection');
        setNotice('旧令牌已失效，请更新客户端使用的新令牌。');
      } else if (action === 'revoke') {
        await api.delete(connectorUrl(connector.id));
        setConnector({ ...connector, status: 'revoked' });
        setIssued(undefined);
        setTestToken('');
        setNotice('授权已撤销，可在列表按「已撤销」查阅。');
      } else {
        setConnector(await api.put<Connector>(connectorUrl(connector.id, '/status'), { paused: action === 'pause' }));
        setNotice(action === 'pause' ? '连接器已暂停。' : '连接器已恢复。');
      }
      setDiagnosis(undefined);
      onChanged();
    }, '操作连接器失败。');
  }

  function testConnection() {
    if (!connector) return;
    void run(async () => {
      const token = testToken.trim() || issued?.token;
      const result = await api.post<Diagnosis>(connectorUrl(connector.id, '/diagnose'), { token });
      setDiagnosis(result);
      setConnector({ ...connector, status: result.status, last_used_at: result.last_used_at });
    }, '无法完成连接诊断。');
  }

  async function copy(text: string, message: string) {
    setError('');
    try {
      await navigator.clipboard.writeText(text);
      setNotice(message);
    } catch {
      setError('无法复制，请检查本机剪贴板权限。');
    }
  }

  return (
    <Sheet open onOpenChange={(open) => { if (!open && !busy) onClose(); }}>
      <SheetContent className="w-full! gap-0! overflow-y-auto sm:max-w-[36rem]!"
        onCloseAutoFocus={(event) => { event.preventDefault(); onRestoreFocus(); }}
        onEscapeKeyDown={() => { if (!busy && !confirm) onClose(); }}>
        <SheetHeader className="border-b border-border px-5 py-4">
          <SheetTitle className="pr-8 text-lg">{connector?.label ?? '新建连接器'}</SheetTitle>
          <SheetDescription>
            {connector ? <>{connector.client_app ? appLabels[connector.client_app] : '未分类'} / {statusLabels[connector.status]}
              <span className="block">创建于 {formatMcpTime(connector.created_at)} · <code>{connector.id}</code></span></> :
              '为本机客户端选择可访问的店铺和采集权限。'}
          </SheetDescription>
        </SheetHeader>
        <Tabs value={tab} onValueChange={setTab} className="gap-4 px-5 py-4">
          {connector && <TabsList className="grid h-auto w-full grid-cols-3" aria-label="连接器详情">
            <TabsTrigger value="permissions">店铺授权</TabsTrigger>
            <TabsTrigger value="connection">连接配置</TabsTrigger>
            <TabsTrigger value="diagnostics">连接诊断</TabsTrigger>
          </TabsList>}
          <TabsContent value="permissions">
            <form onSubmit={save} className="space-y-4">
              <fieldset disabled={busy || revoked} className="grid gap-3 sm:grid-cols-2">
                <label className="space-y-1 text-sm">连接器名称
                  <Input placeholder="例如 财务归档" value={label} maxLength={100}
                    onChange={(event) => setLabel(event.target.value)} required />
                </label>
                <label className="space-y-1 text-sm">应用
                  <select className={selectClass + ' w-full'} value={app}
                    onChange={(event) => setApp(event.target.value as ClientApp | '')}>
                    <option value="">未分类</option>
                    {Object.entries(appLabels).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
                  </select>
                </label>
              </fieldset>
              <fieldset className="space-y-2" disabled={busy || revoked}>
                <legend className="pb-1 font-medium">店铺权限</legend>
                {shops && shops.length > 0 && <Input type="search" aria-label="搜索店铺" placeholder="搜索平台或店名"
                  value={query} onChange={(event) => setQuery(event.target.value)} />}
                {filteredShops.length > 0 ? (
                  <div className="max-h-72 divide-y divide-border overflow-y-auto rounded-lg border border-border">
                    {filteredShops.map((shop) => (
                      <label key={shop.profile_id} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 px-3 py-2">
                        <span className="min-w-0 break-words">
                          <span className="mr-2 text-xs text-muted-foreground">{platformLabels[shop.platform]}</span>{shop.shop_name}
                        </span>
                        <select className={selectClass} value={permissions[shop.profile_id] ?? ''}
                          onChange={(event) => changePermission(shop.profile_id, event.target.value)}>
                          <option value="">未授权</option><option value="read">仅查询</option><option value="collect">查询和采集</option>
                        </select>
                      </label>
                    ))}
                  </div>
                ) : <p className="text-muted-foreground" role={loadError ? 'alert' : 'status'}>
                  {loadError || (!shops ? '正在读取店铺…' : shops.length ? '没有匹配的店铺。' : '绑定店铺后可授权。')}
                </p>}
                {unavailable.length > 0 && <Button type="button" variant="outline" size="sm" onClick={() =>
                  setPermissions((current) => Object.fromEntries(Object.entries(current).filter(([id]) => available.has(id))))}>
                  移除 {unavailable.length} 家已不可用的店铺
                </Button>}
              </fieldset>
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
                <span className="text-xs text-muted-foreground">
                  {shopIds.length} 家可查询，{shopIds.filter((id) => permissions[id] === 'collect').length} 家可采集
                </span>
                {!revoked && <Button type="submit" disabled={!canSave}>{connector ? '保存授权' : '创建连接器'}</Button>}
              </div>
            </form>
          </TabsContent>
          <TabsContent value="connection" className="space-y-4">
            {issued && <section className="space-y-2 rounded-lg border border-border p-3">
              <h3 className="font-medium">新令牌</h3>
              <p className="text-xs text-muted-foreground">关闭后需轮换才能取得新令牌。请下载到本机，避免粘贴到对话。</p>
              <div className="flex flex-wrap gap-2">
                <Button variant="outline" size="sm" onClick={() => downloadToken(issued)}>下载令牌文件</Button>
                <Button variant="outline" size="sm" onClick={() => void copy(issued.token, '令牌已复制。')}>复制令牌</Button>
                <Button variant="ghost" size="sm" onClick={() => setIssued(undefined)}>已保存</Button>
              </div>
            </section>}
            {setup ? <section className="space-y-2">
              <h3 className="font-medium">{setup.packaged ? 'StaffDeck 桌面版' : 'StaffDeck 开发实例'} {setup.version}</h3>
              <label className="block space-y-1 text-xs text-muted-foreground">实际 MCP 地址<Input readOnly value={setup.url} /></label>
              <Button variant="outline" size="sm" onClick={() => void copy(setup.url, 'MCP 地址已复制。')}>复制地址</Button>
              {setup.workbuddy && !revoked && <div className="space-y-2 border-t border-border pt-3">
                <h3 className="font-medium">WorkBuddy 配置</h3>
                <label className="block space-y-1 text-xs text-muted-foreground">本机令牌文件完整路径
                  <Input value={tokenPath} placeholder="例如 C:/Users/用户/Downloads/staffdeck.token"
                    onChange={(event) => setTokenPath(event.target.value)} />
                </label>
                <Button variant="outline" size="sm" disabled={!workbuddyConfig}
                  onClick={() => void copy(workbuddyConfig, '配置已复制，请到 WorkBuddy 导入并确认信任。')}>复制 WorkBuddy 配置</Button>
                <p className="text-xs text-muted-foreground">
                  将配置合并进 WorkBuddy 的 mcpServers。{setup.auto_discovery ? '端口变化后客户端会自动找到当前实例。' : '端口变化后请重新复制配置。'}
                </p>
              </div>}
              {!setup.workbuddy && <p className="text-xs text-muted-foreground">当前实例未找到本机 WorkBuddy 桥接组件。</p>}
            </section> : <p className="text-muted-foreground" role={setupError ? 'alert' : 'status'}>
              {setupError ? '无法读取本机 MCP 配置，请重新打开详情。' : '正在读取本机配置…'}
            </p>}
          </TabsContent>
          <TabsContent value="diagnostics" className="space-y-4">
            <section className="space-y-2">
              <p>最近成功调用 <span className="text-muted-foreground">{formatMcpTime(connector?.last_used_at ?? null)}</span></p>
              <label className="block space-y-1 text-xs text-muted-foreground">连接令牌（可选）
                <Input type="password" autoComplete="off" value={testToken} maxLength={120}
                  onChange={(event) => setTestToken(event.target.value)} placeholder="可从本机令牌文件粘贴到此处核验" />
              </label>
              <Button variant="outline" onClick={testConnection} disabled={busy}>测试连接</Button>
              {diagnosis && <div className="space-y-1 text-sm" role="status">
                <p>{tokenChecks[diagnosis.token_check]}</p>
                <p>{diagnosis.available_count} 家已授权店铺可查询。{diagnosis.missing_count > 0 && `${diagnosis.missing_count} 家授权店铺已不在本实例。`}</p>
                <p className="text-xs text-muted-foreground">
                  {diagnosis.last_used_at ? '最近成功调用 ' + formatMcpTime(diagnosis.last_used_at) :
                    '尚无客户端成功调用。请启动客户端，确认信任后查询店铺。'}
                </p>
              </div>}
            </section>
            {connector && !revoked && <div className="flex flex-wrap gap-2 border-t border-border pt-3">
              <Button variant="outline" size="sm" disabled={busy}
                onClick={() => setConfirm(connector.status === 'paused' ? 'resume' : 'pause')}>
                {connector.status === 'paused' ? '恢复连接器' : '暂停连接器'}
              </Button>
              <Button variant="outline" size="sm" disabled={busy} onClick={() => setConfirm('rotate')}>轮换令牌</Button>
              <Button variant="destructive" size="sm" disabled={busy} onClick={() => setConfirm('revoke')}>撤销授权</Button>
            </div>}
          </TabsContent>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          {notice && <p role="status" className="text-sm text-muted-foreground">{notice}</p>}
        </Tabs>
        <AlertDialog open={Boolean(confirm)} onOpenChange={(open) => { if (!open) setConfirm(undefined); }}>
          {confirm && <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>{actions[confirm].title}</AlertDialogTitle>
              <AlertDialogDescription>{connector?.label} · 涉及 {connector?.shop_ids.length} 家店铺。{actions[confirm].description}</AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>取消</AlertDialogCancel>
              <AlertDialogAction onClick={() => applyAction(confirm)}>{actions[confirm].title}</AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>}
        </AlertDialog>
      </SheetContent>
    </Sheet>
  );
}
