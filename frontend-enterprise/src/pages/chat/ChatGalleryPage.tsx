import { Navigate, useLocation } from 'react-router-dom';
import { EnterpriseRoute } from '@/enums/routes';
import VideoStudio from '../VideoStudio';
import Workbench from '../Workbench';

import { api, TENANT_ID } from '@/api/client';
import { notify } from '@/components/ui/app-toast';
import { getEnterpriseAuthSession, isEnterpriseAdmin } from '@/auth';
import type { AgentProfileRead } from '@/types';

import EmployeeGalleryPage from '../EmployeeGalleryPage';
import type { UseChatSession } from './useChatSession';

export default function ChatGalleryPage({ chat }: { chat: UseChatSession }) {
  const { pathname } = useLocation();
  const gallery = pathname === EnterpriseRoute.Gallery;
  const video = pathname === EnterpriseRoute.Video;
  const auth = getEnterpriseAuthSession();
  const isAdmin = isEnterpriseAdmin(auth?.user);

  if (video && !isAdmin) return <Navigate to={EnterpriseRoute.Workspace} replace />;

  async function startGalleryChat(agent: AgentProfileRead, prompt?: string) {
    try {
      await api.post<AgentProfileRead>(`/api/chat/agents/${agent.id}/use?tenant_id=${encodeURIComponent(chat.tenantId || TENANT_ID)}`, {});
      await chat.refreshAgents(agent.id);
      chat.setSessionAgentFilter(agent.id);
      chat.openDraftForAgent(agent.id, prompt);
    } catch (error) {
      notify.error(error instanceof Error ? error.message : '无法打开数字员工');
    }
  }

  return (
    <main className="min-h-0 min-w-0 flex-1 overflow-y-auto">
      {video ? <VideoStudio tenant={chat.tenantId} /> : gallery ? <EmployeeGalleryPage
        currentUser={auth?.user}
        isAdmin={isAdmin}
        onStartChat={startGalleryChat}
        onLogout={chat.logout}
      /> : <Workbench chat={chat} start={startGalleryChat} />}
    </main>
  );
}
