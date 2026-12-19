import { Camera } from 'lucide-react';
import { Button } from '@/components/ui';
import { useAccountAvatar } from '@/hooks/use-account-avatar';

export default function AccountProfile() {
  const { user, displayName, initial, safeAvatarUrl, avatarSaving, fileInputRef, pickAvatar, removeAvatar } = useAccountAvatar();
  return <section aria-labelledby="account-profile" className="mb-6 rounded-xl border border-[#e6ebee] bg-white px-5 py-5 sm:px-7">
    <h2 id="account-profile" className="font-semibold text-[#1c3039]">基本信息</h2>
    <div className="mt-5 flex flex-wrap items-center gap-4">
      <span className="grid size-16 shrink-0 place-items-center overflow-hidden rounded-full bg-[#edf4f5] text-xl font-medium text-primary">
        {safeAvatarUrl ? <img src={safeAvatarUrl} alt="当前头像" className="size-full object-cover" /> : initial || 'A'}
      </span>
      <div className="min-w-0 flex-1"><p className="break-words text-sm font-medium text-[#1c3039]">{displayName || '当前账号'}</p>
        <p className="mt-1 text-xs text-[#687985]">{user && <>{user.role === 'admin' ? '管理员' : '成员'} · @{user.username}</>}</p>
        <div className="mt-3 flex flex-wrap gap-2">
          <Button size="sm" variant="outline" disabled={avatarSaving} onClick={() => {
            if (fileInputRef.current) fileInputRef.current.value = '';
            fileInputRef.current?.click();
          }}><Camera className="size-3.5" />{avatarSaving ? '正在更新头像…' : '更换头像'}</Button>
          {user?.avatar_url && <Button size="sm" variant="ghost" disabled={avatarSaving} onClick={() => void removeAvatar()}>移除头像</Button>}
        </div>
      </div>
    </div>
    <input aria-label="选择头像图片" ref={fileInputRef} type="file" accept="image/*" className="hidden"
      onChange={event => void pickAvatar(event.target.files?.[0] ?? null)} />
  </section>;
}
