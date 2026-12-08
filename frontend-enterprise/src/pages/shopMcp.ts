import { TENANT_ID } from '@/api/client';
import { ShopPlatform } from '@/enums/shopSync';

export const mcpUrl = '/api/enterprise/shop-sync/mcp';
export const mcpTenant = 'tenant_id=' + encodeURIComponent(TENANT_ID);
export const mcpConnectorsUrl = mcpUrl + '/connectors';
export const isLocalMcp = () => ['127.0.0.1', 'localhost', '[::1]'].includes(window.location.hostname);

export const appLabels = { workbuddy: 'WorkBuddy', qwen: '千问办公', custom: '其他客户端' } as const;
export const statusLabels = { ready: '已启用', pending: '待首次调用', paused: '已暂停', revoked: '已撤销' } as const;
export const platformLabels = {
  [ShopPlatform.Tmall]: '天猫', [ShopPlatform.Douyin]: '抖音',
  [ShopPlatform.JD]: '京东', [ShopPlatform.Pinduoduo]: '拼多多',
} as const;

export type ClientApp = keyof typeof appLabels;
export type ConnectorStatus = keyof typeof statusLabels;
export type Connector = {
  id: string;
  label: string;
  client_app: ClientApp | null;
  shop_ids: string[];
  collect_shop_ids: string[];
  status: ConnectorStatus;
  created_at: string;
  last_used_at: string | null;
};
export type IssuedConnector = Connector & { token: string };
export type McpShop = { profile_id: string; shop_name: string; platform: ShopPlatform };

export function connectorUrl(id: string, action = '') {
  return mcpConnectorsUrl + '/' + encodeURIComponent(id) + action + '?' + mcpTenant;
}

export function formatMcpTime(value: string | null) {
  return value ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(value)) : '暂无记录';
}
