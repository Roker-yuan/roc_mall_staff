import { afterEach, expect, it, vi } from "vitest";
import { api } from "@/api/client";
import { videoWork } from "./videoWork";

vi.mock("@/api/client", () => ({ api: { get: vi.fn(), post: vi.fn() } }));
afterEach(() => { vi.resetAllMocks(); vi.unstubAllGlobals(); });

it("工作台首页不预启动视频引擎，打开任务时自动加载项目与成片", async () => {
  vi.mocked(api.get).mockResolvedValue({ state: "offline" });
  vi.mocked(api.post).mockResolvedValue({ state: "ready", port: 51234 });
  const signal = new AbortController().signal;
  expect((await videoWork("demo", signal)).connected).toBe(false);
  expect(api.post).not.toHaveBeenCalled();
  const date = "2026-12-20T12:00:00Z";
  vi.stubGlobal("fetch", async (url: string) => Response.json(url.endsWith("/project")
    ? [{ id: "demo", name: "样片", updatedAt: date, status: "assets" }]
    : { works: [{ id: "film", projectId: "demo", createdAt: date, url: "/api/output/demo/film.mp4" }] }));
  const library = await videoWork("demo", signal, true);
  expect(library.tasks[0].video?.page).toBe("/project/demo/assets");
  expect(library.results[0].video?.media).toBe("http://127.0.0.1:51234/api/output/demo/film.mp4");
  expect(api.post).toHaveBeenCalledTimes(1);
});
