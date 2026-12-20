// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Routes, Route } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "@/api/client";
import { SessionDrafts } from "./SessionDrafts";
import VideoStudio, { VideoTransfer } from "./VideoStudio";
import { createStoryboard, originFor } from "./clipforge";

vi.mock("@/api/client", () => ({ api: { get: vi.fn(), post: vi.fn() } }));
const ready = { state: "ready", port: 51234 };
const base = "http://127.0.0.1:51234";
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});
function setup() {
  vi.mocked(api.get).mockResolvedValue(ready);
  const post = vi.fn();
  vi.stubGlobal("fetch", post);
  render(
    <SessionDrafts>
      <MemoryRouter>
        <Routes>
          <Route path="/" element={<VideoTransfer title="演示" content="第一句。第二句。" />} />
          <Route path="/workspace/video" element={<VideoStudio tenant="demo" />} />
        </Routes>
      </MemoryRouter>
    </SessionDrafts>,
  );
  return { post, user: userEvent.setup() };
}
it("员工文案先预览，明确创建后仅调用本地建项和导入接口", async () => {
  const { post, user } = setup();
  await user.click(screen.getByText("转为视频脚本"));
  expect(await screen.findByDisplayValue("第一句。第二句。")).toBeTruthy();
  expect((await screen.findByTitle("视频编辑器")).getAttribute("src")).toBe(base + "/projects");
  expect(screen.getByTitle("视频编辑器").getAttribute("name")).toBe("zheron-video-editor");
  expect(screen.queryByText(/ClipForge/)).toBeNull();
  expect(post).not.toHaveBeenCalled();
  post
    .mockResolvedValueOnce(Response.json({ id: "clip-1" }))
    .mockResolvedValueOnce(Response.json({ scriptId: "s", shots: 2 }));
  await user.click(screen.getByText("创建项目并导入分镜"));
  await screen.findByTitle("视频编辑器");
  expect(post.mock.calls.map(([url]) => url)).toEqual([
    base + "/api/project",
    base + "/api/project/clip-1/import-script",
  ]);
  expect(post.mock.calls[1][1].credentials).toBe("include");
  expect(post.mock.calls[1][1].headers).toEqual({ "Content-Type": "application/json" });
  expect(screen.getByTitle("视频编辑器").getAttribute("src")).toBe(base + "/project/clip-1/script");
});
it("端口变更时不传送文案", async () => {
  vi.mocked(api.get).mockResolvedValue({ ...ready, port: 52345 });
  const post = vi.fn();
  vi.stubGlobal("fetch", post);
  await expect(createStoryboard("t", base, "title", "script", vi.fn())).rejects.toThrow("变更");
  expect(post).not.toHaveBeenCalled();
  expect(originFor({ state: "ready", port: 99999 })).toBe("");
});
it("部分成功时保留草稿，不能直接重复建项", async () => {
  const { post, user } = setup();
  post
    .mockResolvedValueOnce(Response.json({ id: "clip-1" }))
    .mockResolvedValueOnce(new Response(null, { status: 422 }));
  await user.click(screen.getByText("转为视频脚本"));
  await screen.findByTitle("视频编辑器");
  await user.click(screen.getByText("创建项目并导入分镜"));
  expect(await screen.findByText("打开已有项目核对")).toBeTruthy();
  expect(screen.queryByText("创建项目并导入分镜")).toBeNull();
  expect(screen.getByDisplayValue("第一句。第二句。")).toBeTruthy();
  expect(post).toHaveBeenCalledTimes(2);
});

it("短视频运营回复只提取标记的口播，分镜说明不会读出来", async () => {
  vi.mocked(api.get).mockResolvedValue(ready);
  const user = userEvent.setup();
  render(
    <SessionDrafts>
      <MemoryRouter>
        <Routes>
          <Route
            path="/"
            element={
              <VideoTransfer content="镜头一，商品特写。【旁白开始】先放水果。再加水。【旁白结束】请核对。" />
            }
          />
          <Route path="/workspace/video" element={<VideoStudio tenant="demo" />} />
        </Routes>
      </MemoryRouter>
    </SessionDrafts>,
  );
  await user.click(screen.getByText("转为视频脚本"));
  expect((screen.getByLabelText("旁白文案") as HTMLTextAreaElement).value).toBe(
    "先放水果。再加水。",
  );
});

it("首次打开自动准备内置视频库，无需用户启动第二个程序", async () => {
  vi.mocked(api.get).mockResolvedValueOnce({ state: "offline" });
  vi.mocked(api.post).mockResolvedValueOnce(ready);
  render(<SessionDrafts><VideoStudio tenant="demo" /></SessionDrafts>);
  expect(await screen.findByTitle("视频编辑器")).toBeTruthy();
  expect(api.post).toHaveBeenCalledWith("/api/enterprise/clipforge/launch?tenant_id=demo", {});
  expect(screen.queryByText(/ClipForge/)).toBeNull();
});
