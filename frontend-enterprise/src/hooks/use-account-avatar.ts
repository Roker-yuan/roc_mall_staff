import { useEffect, useRef, useState } from 'react';
import { api } from '@/api/client';
import { getEnterpriseAuthSession, setEnterpriseAuthSession, type EnterpriseAuthUser } from '@/auth';
import { notify } from '@/components/ui/app-toast';

const ACCOUNT_PROFILE_CHANGED = 'staffdeck-account-profile-changed';

/** 只允许 http/https/data:image/blob 协议的图片地址,其余一律视为无效。 */
function safeImageUrl(value: string): string {
  const text = value.trim();
  if (!text) return '';
  try {
    const parsed = new URL(text, window.location.origin);
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') return parsed.href;
    if (parsed.protocol === 'blob:') return parsed.href;
    if (parsed.protocol === 'data:' && /^data:image\//i.test(text)) return text;
  } catch {
    // 非法 URL 视为无效
  }
  return '';
}

export function useAccountAvatar() {
  const [user, setUser] = useState(() => getEnterpriseAuthSession()?.user);
  const [uploadPreviewUrl, setUploadPreviewUrl] = useState('');
  const uploadPreviewUrlRef = useRef('');
  const [avatarBlobUrl, setAvatarBlobUrl] = useState('');
  const avatarBlobUrlRef = useRef('');
  const [avatarSaving, setAvatarSaving] = useState(false);
  const avatarLoadGeneration = useRef(0);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const displayName = user?.display_name || user?.username || '';
  const initial = (displayName || '').trim()?.[0]?.toUpperCase();
  // avatar_url 是资源指针(非图片地址):渲染只用预览/已拉取的 blob URL
  const avatarUrl = uploadPreviewUrl || avatarBlobUrl;
  // 仅放行 http/https/data:image/blob 协议,阻止 javascript: 等可执行协议注入
  const safeAvatarUrl = safeImageUrl(avatarUrl);

  // blob URL 由 ref 跟踪:替换/清除/组件卸载时都能 revoke 到最新值,不受闭包快照影响
  function replaceTrackedUrl(ref: { current: string }, set: (v: string) => void, next: string) {
    const prev = ref.current;
    if (prev && prev !== next) URL.revokeObjectURL(prev);
    ref.current = next;
    set(next);
  }

  function replaceUploadPreview(next: string) {
    replaceTrackedUrl(uploadPreviewUrlRef, setUploadPreviewUrl, next);
  }

  function replaceAvatarBlob(next: string) {
    replaceTrackedUrl(avatarBlobUrlRef, setAvatarBlobUrl, next);
  }

  function clearUploadPreview() {
    replaceUploadPreview('');
    if (fileInputRef.current) fileInputRef.current.value = '';
  }

  // 头像二进制不随 login/me 内联:凭指针用认证请求拉字节,转 blob URL 渲染
  async function loadAvatar() {
    const generation = ++avatarLoadGeneration.current;
    const session = getEnterpriseAuthSession();
    if (!session?.token || !session.user?.avatar_url) {
      replaceAvatarBlob('');
      return;
    }
    try {
      const apiBase = import.meta.env.VITE_API_BASE_URL || '';
      const response = await fetch(`${apiBase}/api/auth/me/avatar`, {
        headers: { Authorization: `Bearer ${session.token}` },
      });
      if (!response.ok) {
        if (generation === avatarLoadGeneration.current) replaceAvatarBlob('');
        return;
      }
      const blob = await response.blob();
      if (generation === avatarLoadGeneration.current) replaceAvatarBlob(URL.createObjectURL(blob));
    } catch {
      // 头像加载失败不阻断,回退为首字母
    }
  }

  useEffect(() => {
    const sync = () => { setUser(getEnterpriseAuthSession()?.user); void loadAvatar(); };
    window.addEventListener(ACCOUNT_PROFILE_CHANGED, sync);
    return () => window.removeEventListener(ACCOUNT_PROFILE_CHANGED, sync);
  }, []);

  const avatarPointer = user?.avatar_url || '';
  const userId = user?.id || '';
  useEffect(() => {
    void loadAvatar();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [avatarPointer, userId]);

  useEffect(
    () => () => {
      avatarLoadGeneration.current++;
      if (uploadPreviewUrlRef.current) URL.revokeObjectURL(uploadPreviewUrlRef.current);
      if (avatarBlobUrlRef.current) URL.revokeObjectURL(avatarBlobUrlRef.current);
    },
    [],
  );

  async function refreshSessionUser() {
    const session = getEnterpriseAuthSession();
    if (!session?.token) return;
    try {
      const fresh = await api.get<EnterpriseAuthUser>('/api/auth/me');
      setEnterpriseAuthSession({ token: session.token, user: fresh });
      setUser(fresh);
      window.dispatchEvent(new Event(ACCOUNT_PROFILE_CHANGED));
    } catch {
      // 头像操作已成功时会话刷新失败不阻断,下次登录/刷新自然同步
    }
  }

  // 选图即传:本地预览乐观渲染,成功后刷新会话;失败回滚并提示
  async function pickAvatar(file: File | null) {
    if (!file || avatarSaving) return;
    clearUploadPreview();
    const objectUrl = URL.createObjectURL(file);
    replaceUploadPreview(objectUrl);
    setAvatarSaving(true);
    try {
      const session = getEnterpriseAuthSession();
      const form = new FormData();
      form.append('file', file);
      const apiBase = import.meta.env.VITE_API_BASE_URL || '';
      const response = await fetch(`${apiBase}/api/auth/me/avatar`, {
        method: 'PUT',
        headers: session?.token ? { Authorization: `Bearer ${session.token}` } : {},
        body: form,
      });
      if (!response.ok) throw new Error('上传头像失败');
      notify.success('头像已更新');
      await refreshSessionUser();
      // 覆盖上传时指针字符串不变,effect 不会重触发,显式重拉头像字节
      await loadAvatar();
    } catch (error) {
      notify.error(error instanceof Error ? error.message : '上传头像失败');
    } finally {
      setAvatarSaving(false);
      clearUploadPreview();
    }
  }

  async function removeAvatar() {
    if (avatarSaving) return;
    setAvatarSaving(true);
    try {
      await api.delete('/api/auth/me/avatar');
      notify.success('头像已移除');
      await refreshSessionUser();
      await loadAvatar();
    } catch (error) {
      notify.error(error instanceof Error ? error.message : '移除头像失败');
    } finally {
      setAvatarSaving(false);
    }
  }

  return { user, displayName, initial, safeAvatarUrl, avatarSaving, fileInputRef, pickAvatar, removeAvatar };
}
