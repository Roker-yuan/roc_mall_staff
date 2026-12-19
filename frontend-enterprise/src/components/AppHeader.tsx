import { useEffect, useState, type ReactNode } from 'react';
import { api } from '@/api/client';
import { plans, type Subscription } from '@/lib/subscription';
import { useAccountAvatar } from '@/hooks/use-account-avatar';

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from '@/components/ui';
import { cn } from '@/lib/utils';

import IconLogout from '../assets/icons/logout.svg?react';
import { ChevronsUpDown, CreditCard, Plug, Settings2 } from 'lucide-react';
import { EnterpriseRoute } from '../enums/routes';
import IconGlobe from '../assets/icons/globe.svg?react';
import IconModels from '../assets/icons/sys-models.svg?react';

export type AppHeaderProps = {
  /**
   * Page-specific content rendered on the left side of the header. When
   * provided it takes precedence over the `title` / `description` fields.
   */
  left?: ReactNode;
  /** Convenience field for the left slot's title line. Ignored when `left` is set. */
  title?: ReactNode;
  /** Convenience field for the left slot's description line. Ignored when `left` is set. */
  description?: ReactNode;
  /**
   * Custom content for the right side of the header. When provided it fully
   * replaces the default user avatar / logout dropdown (used e.g. on the
   * signed-out login page which shows a theme toggle + login button instead).
   */
  right?: ReactNode;
  /** Called when the logout menu item is clicked. */
  onLogout?: () => void;
  /** Current user's display name, used for the avatar initial. */
  userName?: string;
  className?: string;
  accountOnly?: boolean;
  modelSetupAttention?: boolean;
  onNavigate?: (route: string) => void;
};

function SubscriptionSummary({ tenant }: { tenant: string }) {
  const [info, setInfo] = useState<Subscription | null>();
  useEffect(() => {
    let active = true;
    api.get<Subscription>(`/api/enterprise/subscription?tenant_id=${encodeURIComponent(tenant)}`)
      .then(data => { if (active) setInfo(data); })
      .catch(() => { if (active) setInfo(null); });
    return () => { active = false; };
  }, [tenant]);

  const label = info === undefined ? '正在读取订阅…' : !info ? '订阅信息暂不可用'
    : info.state === 'disabled' ? '本地模式' : info.state === 'unbound' ? '企业未激活'
    : info.state === 'expired' ? '订阅已到期' : info.state === 'invalid' ? '授权待更新' : info.plan && plans[info.plan];
  return <div className="mt-2 flex flex-wrap items-center justify-between gap-1 text-xs">
    <span className="font-medium text-primary">{label}</span>
    {!!info?.expires_at && <span className="text-[#687985]">
      {new Date(info.expires_at * 1000).toLocaleDateString('zh-CN')} 到期
    </span>}
  </div>;
}

/**
 * Global page header. The right side shows a user avatar button whose dropdown
 * holds the logout action; the left side is provided per-page via the `left`
 * slot, or via the `title` / `description` convenience fields. When `left` is
 * passed it is rendered as-is and the convenience fields are ignored.
 * Pass `right` to override the default avatar with page-specific actions.
 */
function AccountMenu({
  left,
  title,
  description,
  right,
  onLogout,
  onNavigate,
  userName,
  className,
  accountOnly = false,
  modelSetupAttention = false,
}: AppHeaderProps) {
  const { user, displayName, initial, safeAvatarUrl } = useAccountAvatar();
  const isAdmin = user?.role === 'admin';
  const username = user?.username || userName || displayName;
  const leftContent = left ?? (
    (title !== undefined || description !== undefined) ? (
      <div className="flex min-h-[40px] flex-col justify-center gap-[4px]">
        {title !== undefined && (
          <p className="text-[16px] font-medium leading-[normal] text-[#464c5e]">{title}</p>
        )}
        {description !== undefined && (
          <p className="text-[14px] leading-[normal] text-[#757f9c]">{description}</p>
        )}
      </div>
    ) : null
  );

  return (
    <header className={cn('flex w-full items-start gap-[16px]', !accountOnly && title === '店铺采集' && right === undefined && 'hidden', className)}>
      {!accountOnly && <div className="min-w-0 flex-1">{leftContent}</div>}
      <div className={cn("flex shrink-0 items-center gap-2", accountOnly && "w-full", !accountOnly && right === undefined && "hidden")}>

        {right !== undefined ? right : (
          <DropdownMenu>
            <DropdownMenuTrigger
              aria-label="账户菜单"
              className="group group-data-[collapsible=icon]:justify-center group-data-[collapsible=icon]:px-0 flex min-h-14 w-full min-w-0 items-center gap-2 rounded-xl border border-transparent px-2 py-2 text-left outline-none transition-colors hover:border-[#e3e9ec] hover:bg-[#f5f8f9] focus-visible:ring-2 focus-visible:ring-primary/30 data-[state=open]:border-[#dce7e8] data-[state=open]:bg-[#eef6f5]"
            >
              <span className="grid size-[32px] shrink-0 place-items-center overflow-hidden rounded-full bg-[#eef1fb] text-[14px] font-medium leading-none text-[#7e96dc]">
                {safeAvatarUrl ? (
                  <img src={safeAvatarUrl} alt="" className="size-full object-cover" />
                ) : (
                  (initial ?? '--')
                )}
              </span>
              {accountOnly && <span title={username} className="min-w-0 flex-1 truncate text-[13px] font-semibold text-[#263e47] group-data-[collapsible=icon]:hidden">{username}</span>}
              <ChevronsUpDown className="size-3.5 shrink-0 text-[#8b999f] group-data-[collapsible=icon]:hidden" />
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="start" side="top" sideOffset={10}
              className="w-60 rounded-xl border border-[#e2e9ec] bg-white p-1.5 shadow-[0_8px_32px_-8px_rgba(24,48,57,0.18)] ring-0 [--accent:#f1f6f6] [--accent-foreground:#1c3039]"
            >
              {user && <DropdownMenuLabel className="mb-1 border-b border-[#edf1f3] px-3 py-3">
                <div className="flex items-center gap-2">
                  <span title={displayName} className="min-w-0 flex-1 truncate text-sm font-semibold text-[#263e47]">{displayName}</span>
                  <span className="shrink-0 text-[#687985]">{isAdmin ? '管理员' : '成员'}</span>
                </div>
                {isAdmin && <SubscriptionSummary key={user.tenant_id} tenant={user.tenant_id} />}
              </DropdownMenuLabel>}
              <DropdownMenuItem
                onSelect={() => onNavigate ? onNavigate(EnterpriseRoute.Membership) : window.location.assign(EnterpriseRoute.Membership)}
                className="h-10 cursor-pointer gap-3 rounded-lg px-3 text-[13px] font-medium text-[#263e47]"
              ><CreditCard className="size-4 text-[#70848c]" />会员中心</DropdownMenuItem>
              <DropdownMenuItem
                onSelect={() => onNavigate ? onNavigate(EnterpriseRoute.Settings) : window.location.assign(EnterpriseRoute.Settings)}
                className="h-10 cursor-pointer gap-3 rounded-lg px-3 text-[13px] font-medium text-[#263e47]"
              ><Settings2 className="size-4 text-[#70848c]" />通用设置</DropdownMenuItem>
              <div className="mx-2 my-1.5 h-px bg-[#edf1f3]" />
              <DropdownMenuItem
                onSelect={() => onNavigate ? onNavigate(EnterpriseRoute.Channels) : window.location.assign(EnterpriseRoute.Channels)}
                className="h-10 cursor-pointer gap-3 rounded-lg px-3 text-[13px] text-[#52656f]"
              >
                <IconGlobe className="size-4" />
                渠道接入
              </DropdownMenuItem>
              {isAdmin && ['127.0.0.1', 'localhost', '[::1]'].includes(window.location.hostname) && <DropdownMenuItem
                onSelect={() => onNavigate ? onNavigate(EnterpriseRoute.ShopMcp) : window.location.assign(EnterpriseRoute.ShopMcp)}
                className="h-10 cursor-pointer gap-3 rounded-lg px-3 text-[13px] text-[#52656f]"
              >
                <Plug className="size-4" />
                MCP 接入
              </DropdownMenuItem>}
              {isAdmin && <DropdownMenuItem
                onSelect={() => onNavigate ? onNavigate(EnterpriseRoute.Models) : window.location.assign(EnterpriseRoute.Models)}
                className="h-10 cursor-pointer gap-3 rounded-lg px-3 text-[13px] text-[#52656f]"
              >
                <IconModels className="size-4 shrink-0" />
                <span className="flex min-w-0 flex-1 items-center justify-between gap-3">
                  <span>模型配置</span>
                  {modelSetupAttention && <span title="还没有可用模型，配置后数字员工才能调用模型"
                    className="rounded-md bg-amber-50 px-1.5 py-0.5 text-xs text-amber-700">待配置</span>}
                </span>
              </DropdownMenuItem>}
              <div className="mx-2 my-1.5 h-px bg-[#edf1f3]" />
              <DropdownMenuItem
                onSelect={() => onLogout?.()}
                className="h-9 cursor-pointer gap-3 rounded-lg px-3 text-[13px] text-[#9a5151]"
              >
                <IconLogout className="size-[16px]" />
                退出登录
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </div>
    </header>
  );
}


export default function AppHeader(props: AppHeaderProps) {
  if (props.accountOnly) return <AccountMenu {...props} />;
  if (props.title === '店铺采集' && props.left === undefined && props.right === undefined) return null;
  return <header className={cn('flex w-full items-start gap-4', props.className)}>
    <div className="min-w-0 flex-1">{props.left ?? <div className="flex min-h-10 flex-col justify-center gap-1">
      {props.title !== undefined && <p className="text-base font-medium text-[#464c5e]">{props.title}</p>}
      {props.description !== undefined && <p className="text-sm text-[#757f9c]">{props.description}</p>}
    </div>}</div>
    {props.right}
  </header>;
}
