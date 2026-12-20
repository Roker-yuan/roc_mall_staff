import { sessionHasUnreadReply } from '@/pages/chat/chatHelpers';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { LayoutDashboard, FolderOpen, ListChecks, MessagesSquare, Store, BookOpen, Clapperboard, Users, Globe, Contact, Blocks, UserCog, PanelLeftClose, PanelLeftOpen, SquarePen } from 'lucide-react';
import type { UseChatSession } from '@/pages/chat/useChatSession';
import AppHeader from './AppHeader';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui';
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarHeader,
  useSidebar,
} from '@/components/ui/sidebar';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { cn } from '@/lib/utils';
import EmployeeAvatar from './EmployeeAvatar';
import AboutProduct from './AboutProduct';
import { employeeDisplayNameWithCreator, employeeProfile, productDisplayText } from '../employee';
import { EnterpriseRoute } from '../enums/routes';
import type { AgentProfileRead, ChatSession } from '../types';
import IconChevronDown from '../assets/icons/chevron-down.svg?react';
import IconSort from '../assets/icons/sort.svg?react';
import IconChatBubble from '../assets/icons/chat.svg?react';
import IconEdit from '../assets/icons/edit.svg?react';
import IconTrash from '../assets/icons/trash.svg?react';
export type ChatSessionFilterOption = { value: string; label: string };

const links = [
  [EnterpriseRoute.Workspace, '工作台', LayoutDashboard],
  [EnterpriseRoute.Messages, '消息中心', MessagesSquare],
  [EnterpriseRoute.Tasks, '任务中心', ListChecks],
  [EnterpriseRoute.Results, '工作成果', FolderOpen],
  [EnterpriseRoute.Video, '视频创作', Clapperboard, true],
  [EnterpriseRoute.ShopSync, '店铺管理', Store, true],
  [EnterpriseRoute.Knowledge, '知识库', BookOpen],
] as const;

const team = [
  [EnterpriseRoute.Gallery, '数字员工广场', Globe],
  [EnterpriseRoute.Agents, '我的数字员工', Users],
  [EnterpriseRoute.Dashboard, '员工配置', Contact],
  [EnterpriseRoute.Platform, '资源广场', Blocks],
  [EnterpriseRoute.Accounts, '账号管理', UserCog, true],
] as const;

const tabs = [
  [EnterpriseRoute.Dashboard, '员工档案'],
  [EnterpriseRoute.ScheduledTasks, '定时任务'],
  [EnterpriseRoute.Memories, '记忆'],
  [EnterpriseRoute.Feedback, '对话日志'],
  [EnterpriseRoute.Knowledge, '知识库'],
  [EnterpriseRoute.GeneralSkills, '技能'],
  [EnterpriseRoute.Skills, 'SOP'],
  [EnterpriseRoute.Tools, '工具'],
] as const;

export function employeeSection(path: string) {
  return tabs.find(([to]) => path === to || path.startsWith(to + '/'))?.[0];
}

export function EmployeeNavigation({ agents, current, onSelect }: {
  agents: AgentProfileRead[];
  current?: AgentProfileRead;
  onSelect: (id: string) => void;
}) {
  const { pathname } = useLocation();
  const section = employeeSection(pathname);
  if (!section) return null;
  const employeeAgents = agents.filter(agent => !agent.is_overall);
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-x-4 border-b border-sidebar-border bg-white px-5">
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button type="button" aria-label="切换当前员工" disabled={!employeeAgents.length}
            className="my-1 flex h-10 max-w-48 items-center gap-2 rounded-lg px-2 text-sm font-medium hover:bg-teal-50">
            {current && <EmployeeAvatar agent={current} size={28} />}
            <span className="truncate">{current ? employeeDisplayNameWithCreator(current) : '选择员工'}</span>
            <IconChevronDown className="size-3 shrink-0" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent
          align="start"
          className="flex max-h-[320px] w-56 flex-col gap-[4px] overflow-y-auto"
        >
          {employeeAgents.map((agent) => (
            <DropdownMenuItem
              key={agent.id}
              data-active={agent.id === current?.id}
              onSelect={() => onSelect(agent.id)}
              className="shrink-0 gap-2 rounded-[14px] cursor-pointer focus:bg-[#F6F6F6] focus:[&_strong]:text-foreground! focus:[&_small]:text-muted-foreground! data-[active=true]:bg-[#F6F6F6] data-[active=true]:[&_strong]:text-foreground!"
            >
              <EmployeeAvatar agent={agent} size={28} />
              <span className="flex min-w-0 flex-col">
                <strong className="truncate text-[12px] font-medium">
                  {employeeDisplayNameWithCreator(agent)}
                </strong>
                <small className="truncate text-[10px] text-muted-foreground">
                  {employeeProfile(agent).roleName}
                </small>
              </span>
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
      <nav aria-label="员工配置" className="flex min-w-0 flex-wrap gap-x-4">
        {tabs.map(([to, label]) => (
          <NavLink key={to} to={to} data-guide-target={'route-' + to}
            className={cn('flex h-11 items-center border-b-2 text-sm hover:text-teal-800',
              section === to ? 'border-teal-700 font-medium text-teal-800' : 'border-transparent text-slate-600')}>
            {label}
          </NavLink>
        ))}
      </nav>
    </div>
  );
}

export function WorkspaceLinks({ compact, admin }: { compact: boolean; admin: boolean }) {
  const { pathname } = useLocation();
  const section = employeeSection(pathname);
  const active = section && section !== EnterpriseRoute.Knowledge ? EnterpriseRoute.Dashboard : pathname;
  return (
    <nav aria-label="工作导航" className="grid gap-1">
      {[links, team].map(group => (
        <div key={group[0][0]} className="grid gap-0.5 first:border-b first:border-sidebar-border first:pb-1">
          {group.map(([to, label, Icon, restricted]) => {
            if (restricted && !admin) return null;
            const selected = active === to || (to !== EnterpriseRoute.Workspace && active.startsWith(to + '/'));
            return (
              <Link key={to} to={to} aria-current={selected ? 'page' : undefined}
                data-guide-target={to === EnterpriseRoute.Gallery ? 'open-chat' : 'route-' + to}
                aria-label={label} title={label}
                className={cn('flex h-8 items-center gap-3 rounded-lg text-sm focus-visible:ring-2 focus-visible:ring-teal-600',
                  compact ? 'justify-center' : 'px-3',
                  selected ? 'bg-[#e3f4f0] font-semibold text-teal-900' : 'text-[#42566a] hover:bg-slate-100')}>
                <Icon size={16} aria-hidden />
                {!compact && label}
              </Link>
            );
          })}
        </div>
      ))}
    </nav>
  );
}

function sessionAgentFor(session: ChatSession, agents: AgentProfileRead[]): AgentProfileRead | null {
  if (!session.agent_id) return null;
  return agents.find((agent) => agent.id === session.agent_id) || null;
}

function sessionTitleFor(session: ChatSession, _agent: AgentProfileRead | null): string {
  if (session.title) return productDisplayText(session.title);
  return session.id || '新对话';
}

function sessionSubtitleFor(session: ChatSession, _agent: AgentProfileRead | null): string {
  const recent = (session.last_agent_question || session.summary || '').replace(/^最近回复[:：]\s*/, '');
  return recent ? productDisplayText(recent) : '新对话';
}

function ChatSessionFilter({
  sessionFilter,
  sessionFilterOptions,
  onSessionFilterChange,
  collapsed = false,
}: {
  sessionFilter: string;
  sessionFilterOptions: ChatSessionFilterOption[];
  onSessionFilterChange: (value: string) => void;
  collapsed?: boolean;
}) {
  const current = sessionFilterOptions.find((option) => option.value === sessionFilter) || sessionFilterOptions[0];
  const [namePart, countPart] = current
    ? current.label.split('·').map((part) => part.trim())
    : ['全部员工', ''];

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        {collapsed ? (
          <button
            type="button"
            aria-label="筛选会话"
            className="flex h-[32px] w-full items-center justify-center rounded-[10px] border-[0.5px] border-[#e3e7f1] bg-[#f6f6f6] transition-colors hover:border-[#c9d2e4]"
          >
            <IconSort className="size-[14px]! shrink-0 text-[#858b9c]" />
          </button>
        ) : (
          <button
            type="button"
            aria-label="筛选会话"
            className="flex h-[40px] w-full items-center justify-between rounded-[14px] border-[0.5px] border-[#e3e7f1] bg-[#f6f6f6] min-w-0 px-3 py-2 text-left transition-colors hover:border-[#c9d2e4]"
          >
            <span className="flex min-w-0 items-center gap-[6px]">
              <span className="truncate text-[14px] text-[#464c5e]">{namePart}</span>
              {countPart && (
                <span className="inline-flex h-[18px] min-w-[30px] items-center justify-center rounded-full bg-white px-[4px] text-[12px] text-[#757f9c]">
                  {countPart}
                </span>
              )}
            </span>
            <IconSort className="size-[14px]! shrink-0 text-[#858b9c]" />
          </button>
        )}
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align={collapsed ? 'center' : 'start'}
        side={collapsed ? 'right' : 'bottom'}
        className={cn(
          'flex max-h-[320px] flex-col gap-[6px] overflow-y-auto rounded-[14px] bg-white p-[6px] shadow-[0px_16px_15px_rgba(0,0,0,0.1)] ring-0',
          collapsed ? 'min-w-[160px]' : 'w-(--radix-dropdown-menu-trigger-width)',
        )}
      >
        {sessionFilterOptions.map((option) => {
          const [optionName, optionCount] = option.label.split('·').map((part) => part.trim());
          const active = option.value === sessionFilter;
          return (
            <DropdownMenuItem
              key={option.value}
              data-active={active}
              onSelect={() => onSessionFilterChange(option.value)}
              className={cn(
                'group/filter flex h-[32px] shrink-0 cursor-pointer items-center gap-[4px] rounded-[14px] px-[12px] py-[4px] transition-colors focus:bg-[#f6f6f6]',
                active ? 'bg-[#f6f6f6]' : 'bg-transparent',
              )}
            >
              <span
                className={cn(
                  'truncate text-[12px] leading-none',
                  active
                    ? 'text-[#18181a]!'
                    : 'text-[#858b9c]!',
                )}
              >
                {optionName}
              </span>
              {optionCount && (
                <span
                  className={cn(
                    'inline-flex h-[14px] items-center justify-center rounded-full px-[8px] text-[10px] leading-none text-[#757f9c]! capitalize',
                    active
                      ? 'bg-white'
                      : 'bg-[#f6f6f6] group-focus/filter:bg-white',
                  )}
                >
                  {optionCount}
                </span>
              )}
            </DropdownMenuItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function ChatHandoffButton({
  count = 0,
  onOpen,
  collapsed = false,
}: {
  count?: number;
  onOpen?: () => void;
  collapsed?: boolean;
}) {
  if (!onOpen) return null;
  const badge = count > 99 ? '99+' : String(count);

  if (collapsed) {
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            onClick={onOpen}
            aria-label="待回答"
            className="relative flex h-[32px] w-full items-center justify-center rounded-[8px] text-sidebar-foreground transition-colors hover:bg-sidebar-accent hover:text-sidebar-accent-foreground"
          >
            <IconChatBubble className="size-[16px]!" />
            {count > 0 && (
              <span className="absolute -right-[3px] -top-[4px] inline-flex h-[16px] min-w-[16px] items-center justify-center rounded-full bg-[#f5483b] px-[4px] text-[9px] leading-none text-white ring-[2px] ring-sidebar">
                {badge}
              </span>
            )}
          </button>
        </TooltipTrigger>
        <TooltipContent side="right" align="center">
          {count > 0 ? `待回答 ${badge}` : '待回答'}
        </TooltipContent>
      </Tooltip>
    );
  }

  return (
    <button
      type="button"
      onClick={onOpen}
      className="flex items-center justify-between gap-[12px] rounded-[8px] w-full px-3 py-2 text-left text-[14px] text-[#858b9c] transition-colors hover:bg-sidebar-accent hover:text-sidebar-accent-foreground"
    >
      <span className="flex min-w-0 items-center gap-[12px]">
        <IconChatBubble className="size-[16px]! shrink-0" />
        <span className="truncate">待回答</span>
      </span>
      {count > 0 && (
        <span className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-white px-[6px] text-[11px] leading-none text-[#f5483b] shadow-[0_0_0_0.5px_rgba(245,72,59,0.18)]">
          {badge}
        </span>
      )}
    </button>
  );
}

function ChatSessionRow({
  session,
  agent,
  active,
  unread,
  onOpenSession,
  onRenameSession,
  onDeleteSession,
}: {
  session: ChatSession;
  agent: AgentProfileRead | null;
  active: boolean;
  unread: boolean;
  onOpenSession: (id: string) => void;
  onRenameSession: (session: ChatSession) => void;
  onDeleteSession: (session: ChatSession) => void;
}) {
  const title = sessionTitleFor(session, agent);
  const subtitle = sessionSubtitleFor(session, agent);

  return (
    <div
      role="button"
      tabIndex={0}
      aria-current={active ? 'page' : undefined}
      onClick={() => onOpenSession(session.id)}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onOpenSession(session.id);
        }
      }}
      className={cn(
        'group/session relative flex w-full cursor-pointer items-center gap-[6px] rounded-[14px] py-[6px] pl-[8px] pr-[12px] text-left transition-colors',
        active
          ? 'border-[0.5px] border-[#e3e7f1] bg-white shadow-[0px_0px_5px_rgba(0,0,0,0.05)]'
          : 'border-[0.5px] border-transparent hover:bg-[#f4f5f7]',
      )}
    >
      <span className="inline-grid size-[42px] shrink-0 place-items-center overflow-hidden rounded-[12px] bg-[#f1f2f5] text-[#464c5e]">
        {agent ? (
          <EmployeeAvatar agent={agent} size={42} radius={12} />
        ) : (
          <IconChatBubble className="size-[20px]!" />
        )}
      </span>
      <span className="flex min-w-0 flex-1 flex-col justify-between self-stretch py-[3px]">
        <span className="truncate text-[14px] leading-none text-[#464c5e] capitalize" title={title}>
          {title}
        </span>
        <span className="truncate text-[12px] leading-none text-[#757f9c]" title={subtitle}>
          {subtitle}
        </span>
      </span>
      {unread && (
        <span className="ml-[2px] size-[7px] shrink-0 rounded-full bg-[#f5483b]" aria-label="未读回复" />
      )}
      <span className="ml-auto hidden shrink-0 items-center gap-[6px] group-hover/session:flex">
        <button
          type="button"
          aria-label="重命名会话"
          onClick={(event) => {
            event.stopPropagation();
            onRenameSession(session);
          }}
          className="inline-grid size-[24px] place-items-center rounded-[10px] text-[#858b9c] transition-colors hover:bg-[#e3e7f1] hover:text-[#18181a]"
        >
          <IconEdit className="size-[14px]!" />
        </button>
        <button
          type="button"
          aria-label="删除会话"
          onClick={(event) => {
            event.stopPropagation();
            onDeleteSession(session);
          }}
          className="inline-grid size-[24px] place-items-center rounded-[10px] text-[#858b9c] transition-colors hover:bg-[#fce7e7] hover:text-[#f5483b]"
        >
          <IconTrash className="size-[14px]!" />
        </button>
      </span>
    </div>
  );
}

function ChatSessionRowSkeleton() {
  return (
    <div className="flex w-full animate-pulse items-center gap-[6px] rounded-[14px] border-[0.5px] border-transparent px-[8px] py-[6px]">
      <span className="size-[42px] shrink-0 rounded-[12px] bg-[#eef0f4]" />
      <span className="flex min-w-0 flex-1 flex-col gap-[6px] pb-[2px]">
        <span className="h-[12px] w-[60%] rounded-full bg-[#eef0f4]" />
        <span className="h-[10px] w-[40%] rounded-full bg-[#f1f2f5]" />
      </span>
    </div>
  );
}

function ChatSessionSkeletonList({ rows = 5 }: { rows?: number }) {
  return (
    <div className="flex flex-col gap-[2px]">
      {Array.from({ length: rows }).map((_, index) => (
        <ChatSessionRowSkeleton key={index} />
      ))}
    </div>
  );
}


export default function AppSidebar({ chat, admin, attention, onLogout }: {
  chat: UseChatSession;
  admin: boolean;
  attention: boolean;
  onLogout: () => void;
}) {
  const { open, toggleSidebar } = useSidebar();
  const { visibleSidebarSessions: sessions, sessionAgentFilter, sessionId } = chat;
  const toggleLabel = open ? '收起边栏' : '展开边栏';
  function startChat() {
    const agent = sessionAgentFilter === 'all' ? chat.displayedAgent : chat.agents.find(a => a.id === sessionAgentFilter);
    if (agent) chat.openDraftForAgent(agent.id);
    else chat.openGallery();
  }
  return (
    <Sidebar collapsible="icon" className="overflow-hidden border-r border-sidebar-border bg-sidebar">
      <SidebarHeader className={cn('flex items-center px-4 py-3', open ? 'flex-row justify-between' : 'flex-col')}>
        <AboutProduct markOnly={!open} />
        <button type="button" title={toggleLabel} aria-label={toggleLabel} onClick={toggleSidebar}
          className="grid size-7 place-items-center rounded-lg text-slate-500 hover:bg-slate-100">
          {open ? <PanelLeftClose size={16} /> : <PanelLeftOpen size={16} />}
        </button>
      </SidebarHeader>
      <SidebarContent className="block! overflow-y-auto! px-3 [@media(min-height:740px)]:flex!">
        <WorkspaceLinks admin={admin} compact={!open} />
        <ChatHandoffButton count={chat.handoffs.length} onOpen={chat.openHandoffInbox} collapsed={!open} />
        <div className="mt-1 flex min-h-0 flex-col gap-2 border-t border-sidebar-border py-3">
          <div className={cn('flex items-center gap-1', !open && 'flex-col')}>
            <ChatSessionFilter collapsed={!open} sessionFilter={sessionAgentFilter}
              sessionFilterOptions={chat.sessionFilterOptions} onSessionFilterChange={chat.setSessionAgentFilter} />
            <button type="button" aria-label="新建对话" title="新建对话" onClick={startChat}
              className="grid size-8 shrink-0 place-items-center rounded-lg text-teal-700 hover:bg-teal-50">
              <SquarePen size={16} />
            </button>
          </div>
          <div className="grid gap-1 [@media(min-height:740px)]:overflow-y-auto">
            {chat.sessionsLoading ? (open && <ChatSessionSkeletonList />) : sessions.length === 0
              ? open && <span className="py-3 text-center text-xs text-slate-500">暂无历史会话</span>
              : sessions.map(session => {
                const agent = sessionAgentFor(session, chat.agents);
                const active = session.id === sessionId;
                const unread = sessionHasUnreadReply(session, chat.sessionReadTimes, sessionId);
                const title = sessionTitleFor(session, agent);
                return open ? (
                  <ChatSessionRow key={session.id} session={session} agent={agent} active={active} unread={unread}
                    onOpenSession={chat.openSession} onRenameSession={chat.openRename} onDeleteSession={chat.requestDelete} />
                ) : (
                  <button type="button" key={session.id} title={title} aria-current={active ? 'page' : undefined} aria-label={title} onClick={() => chat.openSession(session.id)}
                    className={cn('relative mx-auto grid size-10 place-items-center rounded-lg hover:bg-slate-100', active && 'bg-teal-50 ring-1 ring-teal-600')}>
                    {agent ? <EmployeeAvatar agent={agent} size={30} /> : <IconChatBubble className="size-4" />}
                    {unread && <span className="absolute right-0 top-0 size-2 rounded-full bg-red-500" />}
                  </button>
                );
              })}
          </div>
        </div>
      </SidebarContent>
      <SidebarFooter className="border-t border-sidebar-border px-3 py-1">
        <AppHeader accountOnly modelSetupAttention={attention} onNavigate={chat.navigate} onLogout={onLogout} />
      </SidebarFooter>
    </Sidebar>
  );
}
