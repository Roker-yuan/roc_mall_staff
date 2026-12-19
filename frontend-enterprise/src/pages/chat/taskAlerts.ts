import { getEnterpriseAuthSession } from '@/auth';
import { notify } from '@/components/ui/app-toast';
import { EnterpriseRoute } from '@/enums/routes';

export function taskAlerts(ids: string[], tenantId: string, userId: string, navigate: (path: string) => void) {
  if (!ids.length) return;
  const sameAccount = () => {
    const user = getEnterpriseAuthSession()?.user;
    return user?.id === userId && user.tenant_id === tenantId;
  };
  if (!sameAccount()) return;
  const batch = ids.length > 1;
  const message = batch ? `有 ${ids.length} 个定时任务发来新消息` : '定时任务有新消息';
  const open = () => {
    if (sameAccount()) navigate(batch ? EnterpriseRoute.Messages : EnterpriseRoute.Chat + '/' + encodeURIComponent(ids[0]));
  };
  notify.info(message, { action: { label: batch ? '查看消息中心' : '查看会话', onClick: open } });
  try {
    if (!document.hidden || typeof Notification === 'undefined' || Notification.permission !== 'granted'
      || localStorage.getItem('zheron.notifications.' + tenantId + '.' + userId) !== 'yes') return;
    const notice = new Notification('知鹭 · 定时任务', { body: message + '，点击查看。', tag: ids[0] });
    notice.onclick = () => {
      notice.close();
      if (!sameAccount()) return;
      window.focus();
      open();
    };
  } catch {
    // 系统通知不可用时保留应用内提醒。
  }
}
