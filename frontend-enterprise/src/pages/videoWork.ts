import { getConnection, originFor } from "./clipforge";
import { EnterpriseRoute as R } from "@/enums/routes";
import type { WorkItem } from "./workItems";

const validId = (id: unknown): id is string =>
  typeof id === "string" && /^[a-zA-Z0-9_-]{1,128}$/.test(id);
const steps: Record<string, [string, string, string]> = {
  scripting: ["script", "编辑脚本", "editing"],
  script: ["script", "编辑脚本", "editing"],
  assets: ["assets", "准备素材", "editing"],
  video: ["video", "制作视频", "editing"],
  composing: ["video", "合成中", "running"],
  done: ["export", "已完成", "succeeded"],
  failed: ["video", "制作失败", "failed"],
};
function date(value: unknown) {
  if (typeof value !== "string" || !Number.isFinite(Date.parse(value))) return "";
  return new Date(value).toISOString();
}
const label = (value: unknown) => (typeof value === "string" ? value.trim().slice(0, 150) : "");

export async function videoWork(tenant: string, signal: AbortSignal, ensure = false) {
  const origin = originFor(await getConnection(tenant, ensure));
  const tasks: WorkItem[] = [],
    results: WorkItem[] = [];
  if (!origin || signal.aborted) return { tasks, results, connected: false };
  async function read(path: string) {
    const response = await fetch(origin + path, {
      credentials: "include",
      redirect: "error",
      referrerPolicy: "no-referrer",
      signal: AbortSignal.any([signal, AbortSignal.timeout(5000)]),
    });
    if (!response.ok) throw new Error();
    return response.json();
  }
  const [projects, works] = await Promise.allSettled([read("/api/project"), read("/api/works")]);
  const rows = projects.status === "fulfilled" ? projects.value : null;
  const exports = works.status === "fulfilled" ? works.value?.works : null;
  if (Array.isArray(rows))
    for (const p of rows) {
      const time = date(p?.updatedAt);
      if (!validId(p?.id) || !time) continue;
      const [step, stage, status] = Object.prototype.hasOwnProperty.call(steps, p.status)
        ? steps[p.status]
        : ["script", "待编辑", "editing"];
      tasks.push({
        id: "video-" + p.id,
        title: label(p.name) || label(p.productName) || "未命名视频",
        time,
        source: "视频创作",
        status,
        href: R.Video,
        detail: stage + " · " + (label(p.productName) || "本机视频项目"),
        video: { page: "/project/" + p.id + "/" + step, stage },
      });
    }
  if (Array.isArray(exports))
    for (const w of exports) {
      const time = date(w?.createdAt);
      if (!validId(w?.id) || !validId(w.projectId) || !time) continue;
      const prefix = "/api/output/" + w.projectId + "/";
      const media =
        typeof w.url === "string" &&
        w.url.startsWith(prefix) &&
        /^[\w.-]+\.mp4$/i.test(w.url.slice(prefix.length))
          ? origin + w.url
          : undefined;
      const name = label(w.projectName) || label(w.productName) || "未命名视频";
      results.push({
        id: "film-" + w.id,
        title: [name, label(w.label)].filter(Boolean).join(" · "),
        time,
        source: "视频成片",
        status: "succeeded",
        href: R.Video,
        detail: "本机成片 · " + name,
        video: { page: "/project/" + w.projectId + "/export", stage: "查看成片", media },
      });
    }
  return {
    tasks,
    results,
    connected: true,
    partial: !Array.isArray(rows) || !Array.isArray(exports),
  };
}
