// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearEnterpriseAuthSession, setEnterpriseAuthSession } from '@/auth';
import { notify } from '@/components/ui/app-toast';
import { taskAlerts } from './taskAlerts';

vi.mock('@/components/ui/app-toast', () => ({ notify: { info: vi.fn() } }));
const navigate = vi.fn();
const notices: Notification[] = [];
const key = 'zheron.notifications.company.user';

beforeEach(() => {
  setEnterpriseAuthSession({ token: 'fixture', user: { tenant_id: 'company', id: 'user', role: 'member', username: 'test' } });
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
  vi.spyOn(window, 'focus').mockImplementation(() => {});
  vi.stubGlobal('Notification', class {
    static permission = 'granted';
    close = vi.fn();
    constructor() { notices.push(this as unknown as Notification); }
  });
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
  notices.length = 0;
  localStorage.clear();
});

it('未开启系统通知时只在应用内提醒，不自动跳转', () => {
  taskAlerts(['one'], 'company', 'user', navigate);
  expect(notify.info).toHaveBeenCalledTimes(1);
  expect(notices).toHaveLength(0);
  expect(navigate).not.toHaveBeenCalled();
});

it('多条定时任务只发一条汇总，点击后进入消息中心', () => {
  localStorage.setItem(key, 'yes');
  taskAlerts(['a', 'b'], 'company', 'user', navigate);
  expect(notify.info).toHaveBeenCalledWith(expect.stringContaining('2 个'), expect.anything());
  expect(notices).toHaveLength(1);
  expect(navigate).not.toHaveBeenCalled();
  notices[0].onclick?.(new Event('click'));
  expect(navigate).toHaveBeenCalledWith('/workspace/messages');
});

it('单条打开对应会话，退出登录后旧通知失效', () => {
  localStorage.setItem(key, 'yes');
  taskAlerts(['one'], 'company', 'user', navigate);
  notices[0].onclick?.(new Event('click'));
  expect(navigate).toHaveBeenCalledWith('/workspace/chat/one');
  taskAlerts(['two'], 'company', 'user', navigate);
  clearEnterpriseAuthSession();
  notices[1].onclick?.(new Event('click'));
  expect(navigate).toHaveBeenCalledTimes(1);
  expect(notices[1].close).toHaveBeenCalledOnce();
});
