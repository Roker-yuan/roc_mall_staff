"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, useEffect } from "react";
import { Settings2 } from "lucide-react";
import { TaskCenter } from "@/components/task-center";
import { useSettingsStore } from "@/lib/stores/settings-store";

const sections = [
  ["/projects", "项目与成片"],
  ["/start", "创作向导"],
  ["/project/clone", "参考片复刻"],
  ["/products", "商品库"],
  ["/presenters", "主播库"],
  ["/media-lab", "素材实验室", true],
  ["/batch", "批量制作", true],
] as const;

export function AppShell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const fail = () => setFailed(true);
    window.addEventListener("video-storage-error", fail);
    const off = useSettingsStore.persist.onFinishHydration(() => setReady(true));
    if (useSettingsStore.persist.hasHydrated()) setReady(true);
    const timeout = window.setTimeout(() => { if (!useSettingsStore.persist.hasHydrated()) fail(); }, 10000);
    return () => { off(); window.clearTimeout(timeout); window.removeEventListener("video-storage-error", fail); };
  }, []);
  const mode = useSettingsStore(s => s.uiMode);
  const change = useSettingsStore(s => s.setUiMode);
  useEffect(() => {
    if (window.parent !== window) window.parent.postMessage({ type: "zheron:video-page", path }, "*");
  }, [path]);

  if (!ready) return <p className="p-6 text-sm">{failed ? "视频设置读取失败，请检查磁盘后重试。" : "正在读取视频库…"}</p>;
  return (
    <div className="flex min-h-screen flex-col">
      {failed && <p role="alert" className="p-2 text-red-700">视频设置未能同步，请检查本机存储空间。</p>}
      <header className="sticky top-0 z-30 flex flex-wrap items-center gap-x-3 border-b bg-white px-5 text-sm">
        <nav aria-label="视频创作" className="mr-auto flex flex-wrap gap-x-5">
          {sections.map(([href, title, pro]) => pro && mode !== "pro" ? null : (
            <Link key={href} href={href} aria-current={path === href ? "page" : undefined}
              className="flex h-11 items-center border-b-2 border-transparent text-slate-600 hover:text-primary aria-[current=page]:border-primary aria-[current=page]:font-medium aria-[current=page]:text-primary">
              {title}
            </Link>
          ))}
        </nav>
        <div className="flex items-center gap-2 py-1">
          <button type="button" className="rounded-md bg-accent px-2 py-1 text-xs text-accent-foreground"
            aria-pressed={mode === "pro"} onClick={() => change(mode === "pro" ? "simple" : "pro")}>
            {mode === "pro" ? "导演模式" : "基础模式"}
          </button>
          <TaskCenter collapsed />
          <Link href="/settings" aria-label="视频设置" title="视频设置" className="rounded-md p-2 hover:bg-muted">
            <Settings2 size={17} />
          </Link>
        </div>
      </header>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
