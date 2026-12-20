// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { SessionDrafts, useDrafts, draftPath } from "./SessionDrafts";
import VideoStudio from "./VideoStudio";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { api } from "@/api/client";
import { setEnterpriseAuthSession } from "@/auth";
import { readArchive, encodeArchive } from "./WorkArchive";
import Workbench from "./Workbench";
import type { UseChatSession } from "./chat/useChatSession";

vi.mock("@/api/client", () => ({
  TENANT_ID: "demo",
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
}));
vi.mock("@/components/EmployeeAvatar", () => ({ default: () => null }));
vi.mock("@/employee", () => ({
  visibleChatEmployees: (agents: unknown) => agents,
  employeeProfile: () => ({ roleName: "运营" }),
}));
vi.mock("./chat/chatHelpers", () => ({ sessionHasUnreadReply: () => true }));
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

function setup(path: string, role: "admin" | "member", failed = false, video = false) {
  const agent = { id: "a", name: "店铺运营" };
  const chat = {
    refreshAgents: vi.fn().mockResolvedValue(undefined),
    agents: [agent],
    sessions: [],
    handoffs: [],
  } as unknown as UseChatSession;
  const start = vi.fn().mockResolvedValue(undefined);
  setEnterpriseAuthSession({
    token: "fixture",
    user: { id: "u", tenant_id: "company", role, username: "test" },
  });
  vi.mocked(api.get).mockImplementation(async (url) => {
    if (url.includes("/clipforge/") && video) return { state: "ready", port: 51234 };
    if (url.includes("/connections"))
      return url.includes("platform=tmall") ? [{ profile_id: "a", shop_name: "测试店铺" }] : [];
    if (url.includes("platform=tmall"))
      return [
        {
          id: "1",
          platform: "tmall",
          status: "failed",
          start_date: "2026-12-01",
          end_date: "2026-12-02",
          created_at: new Date().toISOString(),
          reports: [{ kind: "orders", row_count: 12, extension: ".xlsx" }],
        },
      ];
    if (url.includes("subscription")) return { state: "expired" };
    if (url.includes("scheduled-tasks"))
      return [
        {
          id: "r",
          user_id: "another",
          session_id: "private",
          task_title: "每周总结",
          task_status: "active",
          scheduled_task_id: "weekly",
          status: failed ? "failed" : "succeeded",
          created_at: new Date().toISOString(),
          result_summary: "本周经营情况",
        },
      ];
    return [];
  });
  function Seed() {
    const drafts = useDrafts();
    return <button onClick={() => drafts.write(draftPath("a"), "原稿")}>准备旧草稿</button>;
  }
  const tree = (show = true, scope = "u") => (
    <SessionDrafts key={scope}>
      <MemoryRouter initialEntries={[path]}>
        <Seed />
        {show && (
          <Routes>
            <Route path="/workspace/video" element={<VideoStudio tenant="company" />} />
            <Route path="*" element={<Workbench chat={chat} start={start} />} />
          </Routes>
        )}
      </MemoryRouter>
    </SessionDrafts>
  );
  const view = render(tree());
  return {
    start,
    chat,
    agent,
    switchPage: (show: boolean, scope?: string) => view.rerender(tree(show, scope)),
  };
}

it("成员选择模板后先核对，不访问管理接口", async () => {
  const { start, agent } = setup("/workspace", "member");
  const user = userEvent.setup();
  await screen.findAllByText("每周总结");
  await user.click(screen.getByText("经营日报"));
  expect(start).not.toHaveBeenCalled();
  await user.click(screen.getByText("去交办"));
  expect(start).toHaveBeenCalledWith(agent, expect.stringContaining("退款率"));
  expect(
    vi
      .mocked(api.get)
      .mock.calls.every(
        ([url]) =>
          url.includes("tenant_id=company") &&
          !url.includes("shop-sync") &&
          !url.includes("subscription"),
      ),
  ).toBe(true);
});

it("到期后保留成果，可查看部分完成的报表并按账号收藏", async () => {
  setup("/workspace/results", "admin");
  const user = userEvent.setup();
  await screen.findByText(/订阅已到期/);
  await user.click(screen.getByText("采集报表"));
  await user.click(screen.getByText(/2026-12-01/));
  expect(screen.getByText("12 行数据")).toBeTruthy();
  await user.click(screen.getByLabelText("收藏"));
  await user.click(screen.getByText("收藏"));
  expect(screen.queryByText("每周总结")).toBeNull();
  expect(screen.getByLabelText("下载报表")).toBeTruthy();
  await user.click(screen.getByLabelText("取消收藏"));
  await waitFor(() => expect(screen.queryByLabelText("下载报表")).toBeNull());
});

it("本地简报保留不完整标记，交办前不自动发送", async () => {
  const { start } = setup("/workspace", "admin");
  const user = userEvent.setup();
  vi.mocked(api.post).mockResolvedValue({
    period: {
      start_date: "2026-12-18",
      end_date: "2026-12-18",
      shops: [
        {
          shop_id: "a",
          shop_name: "测试店铺",
          platform: "tmall",
          warnings: [],
          metrics_by_report: {
            orders: { complete: false, paid_amount: "12.30", date_basis: "付款时间" },
          },
        },
      ],
    },
    comparisons: [],
  });
  await user.click(screen.getByText("选择店铺 ›"));
  await user.click(await screen.findByText("生成简报"));
  await user.click(await screen.findByText("填入交办框"));
  const draft = screen.getByLabelText("任务要求") as HTMLTextAreaElement;
  expect(draft.value).toContain("数据不完整");
  expect(draft.value).toContain("12.30 元");
  expect(start).not.toHaveBeenCalled();
});

it("管理员可查看其他成员的任务摘要，但不能从工作台进入成员的会话", async () => {
  setup("/workspace/tasks", "admin");
  const user = userEvent.setup();
  await user.click(await screen.findByText("每周总结"));
  expect(screen.getByText("本周经营情况")).toBeTruthy();
  expect(screen.queryByText("继续对话")).toBeNull();
});

it("重新显示工作台时刷新一次，卸载后不再请求", async () => {
  setup("/workspace", "member");
  await screen.findAllByText("每周总结");
  const calls = () =>
    vi.mocked(api.get).mock.calls.filter(([url]) => url.includes("scheduled-tasks")).length;
  expect(calls()).toBe(1);
  document.dispatchEvent(new Event("visibilitychange"));
  await waitFor(() => expect(calls()).toBe(2));
  cleanup();
  document.dispatchEvent(new Event("visibilitychange"));
  expect(calls()).toBe(2);
});

it("暂停计划需确认，取消不会改变计划", async () => {
  setup("/workspace/tasks", "member");
  const user = userEvent.setup();
  await user.click(await screen.findByText("每周总结"));
  await user.click(screen.getByText("暂停计划"));
  await user.click(await screen.findByText("取消"));
  expect(api.put).not.toHaveBeenCalled();
  await user.click(screen.getByText("暂停计划"));
  await user.click(await screen.findByText("确认暂停计划"));
  expect(api.put).toHaveBeenCalledWith("/api/enterprise/scheduled-tasks/weekly", {
    tenant_id: "company",
    status: "paused",
  });
  expect(api.post).not.toHaveBeenCalled();
});

it("利润测算可在本机体验，未填写金额不当作零，零收入不显示虚假利润率", async () => {
  const { start } = setup("/workspace", "member");
  const user = userEvent.setup();
  await user.click(await screen.findByText("利润测算"));
  expect(screen.getByText(/示例 · 预估利润 2420.00 元/)).toBeTruthy();
  const input = screen.getByLabelText("实收金额");
  await user.clear(input);
  expect((screen.getByText("导出测算结果") as HTMLButtonElement).disabled).toBe(true);
  await user.type(input, "0");
  expect(screen.getByText(/实收为零/)).toBeTruthy();
  await user.click(screen.getByText("填入交办框"));
  expect((screen.getByLabelText("任务要求") as HTMLTextAreaElement).value).toContain("-7580.00 元");
  expect(start).not.toHaveBeenCalled();
  expect(api.post).not.toHaveBeenCalled();
});

it("失败记录在明确确认后才手动重跑，保留工作区范围", async () => {
  setup("/workspace/tasks", "member", true);
  vi.mocked(api.post).mockResolvedValue({ status: "running" });
  const user = userEvent.setup();
  await user.click(await screen.findByText("每周总结"));
  await user.click(screen.getByText("重新执行"));
  expect(api.post).not.toHaveBeenCalled();
  await user.click(await screen.findByText("确认重新执行"));
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith(
    "/api/enterprise/scheduled-tasks/weekly/run-now?tenant_id=company",
  );
});
it("到期后可暂停计划，不能发起重跑", async () => {
  setup("/workspace/tasks", "admin", true);
  const user = userEvent.setup();
  await user.click(await screen.findByText("每周总结"));
  expect(screen.getByText("暂停计划")).toBeTruthy();
  expect(screen.queryByText("重新执行")).toBeNull();
});

it("测算变更时拦住过期草稿，切页保留数据，退出清除", async () => {
  const { switchPage, start } = setup("/workspace", "member");
  const user = userEvent.setup();
  await user.click(await screen.findByText("利润测算"));
  await user.click(screen.getByText("填入交办框"));
  await user.clear(screen.getByLabelText("实收金额"));
  await user.type(screen.getByLabelText("实收金额"), "8100");
  switchPage(false);
  switchPage(true);
  expect((screen.getByLabelText("实收金额") as HTMLInputElement).value).toBe("8100");
  expect(screen.getByRole("alert").textContent).toContain("金额已变更");
  await user.click(screen.getByText("去交办"));
  expect(start).not.toHaveBeenCalled();
  await user.click(screen.getByText("填入交办框"));
  expect(screen.queryByText("使用原稿")).toBeNull();
  expect((screen.getByLabelText("任务要求") as HTMLTextAreaElement).value).toContain("520.00 元");
  expect(JSON.stringify(localStorage)).not.toContain("8100");
  switchPage(true, "other");
  expect((screen.getByLabelText("任务要求") as HTMLTextAreaElement).value).toBe("");
  expect(screen.queryByLabelText("实收金额")).toBeNull();
});
it("模板与会话都不直接覆盖手写草稿", async () => {
  const { start } = setup("/workspace", "member");
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("任务要求"), "我的要求");
  await user.click(screen.getByText("经营日报"));
  await user.click(await screen.findByText("保留原稿"));
  expect((screen.getByLabelText("任务要求") as HTMLTextAreaElement).value).toBe("我的要求");
  await user.click(screen.getByText("准备旧草稿"));
  await user.click(screen.getByText("去交办"));
  expect(start).not.toHaveBeenCalled();
  await user.click(await screen.findByText("替换草稿"));
  expect(start).toHaveBeenCalledTimes(1);
});

it("文字备份仅保留可读内容，排除会话、原始链接和报表文件", () => {
  const item = {
    id: "u1",
    time: "2026-12-19T00:00:00",
    source: "员工回复",
    title: "复盘",
    detail: "销售明细",
    href: "internal",
    session: "private",
    status: "succeeded",
  };
  const text = encodeArchive([item, { ...item, file: "report" }]);
  expect(text).not.toContain("internal");
  expect(text).not.toContain("private");
  expect(readArchive(text)).toEqual([
    { time: item.time, source: item.source, title: item.title, detail: item.detail },
  ]);
  expect(() => readArchive('{"format":"zheron.work-text.v1","entries":[null]}')).toThrow();
  expect(() => readArchive('{"format":"unknown","entries":[]}')).toThrow();
});
it("备份在本机预览与搜索，关闭不影响原有成果", async () => {
  setup("/workspace/results", "admin");
  const user = userEvent.setup();
  await screen.findByText("每周总结");
  await user.click(screen.getByText("文字成果备份"));
  expect(screen.getByText("导出文字备份（1 条）")).toBeTruthy();
  const item = {
    id: "a",
    title: "备份周报",
    source: "员工回复",
    detail: "<b>仅预览</b>",
    time: "2026-12-10T00:00:00Z",
    status: "succeeded",
    href: "",
  };
  const file = new File([encodeArchive([item])], "work.json", { type: "application/json" });
  if (!file.text) Object.defineProperty(file, "text", { value: async () => encodeArchive([item]) });
  await user.upload(screen.getByLabelText("选择文字备份"), file);
  await user.click(await screen.findByText(/备份周报/));
  expect(screen.getByText(item.detail)).toBeTruthy();
  await user.type(screen.getByPlaceholderText("搜索备份内容"), "123");
  expect(screen.getByText("备份中没有匹配内容。")).toBeTruthy();
  await user.click(screen.getByText("关闭备份"));
  expect(screen.getByText("每周总结")).toBeTruthy();
  expect(api.post).not.toHaveBeenCalled();
});

it("从经营简报选品，确认创建后只把商品资料带入员工草稿", async () => {
  const { start, chat } = setup("/workspace", "admin");
  const user = userEvent.setup();
  vi.mocked(api.post)
    .mockResolvedValueOnce({
      period: {
        start_date: "2026-12-18",
        end_date: "2026-12-18",
        shops: [
          {
            shop_id: "a",
            shop_name: "测试店铺",
            platform: "tmall",
            warnings: [],
            metrics_by_report: {
              orders: {
                complete: true,
                category: "orders",
                paid_amount: "5566.77",
                date_basis: "付款时间",
                top_products: [{ product: "榨汁杯", amount: "5566.77" }],
              },
              promotion: {
                complete: true,
                category: "promotion",
                top_products: [{ product: "推广计划" }],
              },
            },
          },
        ],
      },
      comparisons: [],
    })
    .mockResolvedValueOnce({ id: "producer", name: "短视频运营" });
  await user.click(await screen.findByText("选择店铺 ›"));
  await user.click(await screen.findByText("生成简报"));
  expect(screen.queryByText("推广计划")).toBeNull();
  await user.click(await screen.findByText("榨汁杯"));
  expect(screen.getByDisplayValue("榨汁杯")).toBeTruthy();
  expect(api.post).toHaveBeenCalledTimes(1);
  await user.selectOptions(screen.getByLabelText("视频时长"), "15");
  await user.type(screen.getByLabelText("目标人群"), "上班族");
  await user.click(screen.getByText("创建员工并打开草稿"));
  expect(api.post).toHaveBeenLastCalledWith(
    "/api/enterprise/agents",
    expect.objectContaining({ name: "短视频运营", tenant_id: "company", source_mode: "blank" }),
  );
  expect(chat.refreshAgents).toHaveBeenCalledWith("producer");
  const prompt = start.mock.calls[0][1];
  expect(prompt).toContain("榨汁杯");
  expect(prompt).toContain("15秒");
  expect(prompt).toContain("上班族");
  expect(prompt).not.toMatch(/5566|测试店铺/);
});
function mockVideo() {
  const time = new Date().toISOString();
  const fetcher = vi.fn(async (url: string) =>
    Response.json(
      url.endsWith("/project")
        ? [
            { id: "demo", name: "拍摄计划", status: "scripting", updatedAt: time },
            { id: "../other", name: "越界", updatedAt: time },
          ]
        : {
            works: [
              {
                id: "cut",
                projectId: "demo",
                projectName: "新品展示",
                createdAt: time,
                url: "/api/output/demo/test.mp4",
              },
              {
                id: "bad",
                projectId: "demo",
                projectName: "无效地址",
                createdAt: time,
                url: "https://example.org/test.mp4",
              },
            ],
          },
    ),
  );
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}
it("任务中心可筛选视频草稿，草稿不计入进行中", async () => {
  const fetcher = mockVideo();
  setup("/workspace/tasks", "admin", false, true);
  const user = userEvent.setup();
  await user.click(await screen.findByText("拍摄计划"));
  expect(screen.getByText("继续制作")).toBeTruthy();
  expect(screen.queryByText("越界")).toBeNull();
  await user.click(screen.getByText("进行中"));
  expect(screen.queryByText("拍摄计划")).toBeNull();
  await user.click(screen.getByText("视频创作"));
  expect(screen.getByText("拍摄计划")).toBeTruthy();
  expect(fetcher).toHaveBeenCalledWith(
    "http://127.0.0.1:51234/api/project",
    expect.objectContaining({
      credentials: "include",
      referrerPolicy: "no-referrer",
      redirect: "error",
    }),
  );
});
it("成果仅预览对应项目的本机成片，不请求外部视频", async () => {
  mockVideo();
  setup("/workspace/results", "admin", false, true);
  const user = userEvent.setup();
  await user.click(await screen.findByText("视频成片"));
  await user.click(await screen.findByText("新品展示"));
  expect(screen.getByLabelText("新品展示").getAttribute("crossorigin")).toBe("use-credentials");
  expect(screen.getByLabelText("新品展示").getAttribute("src")).toBe(
    "http://127.0.0.1:51234/api/output/demo/test.mp4",
  );
  await user.click(screen.getByText("无效地址"));
  expect(document.querySelector("video")).toBeNull();
  expect(screen.queryByText("转为视频脚本")).toBeNull();
});
it("普通成员不会读取共享视频库", async () => {
  const fetcher = mockVideo();
  setup("/workspace", "member", false, true);
  await screen.findAllByText("每周总结");
  expect(fetcher).not.toHaveBeenCalled();
  expect(screen.queryByText("商品短视频")).toBeNull();
  expect(vi.mocked(api.get).mock.calls.some(([url]) => url.includes("clipforge"))).toBe(false);
});

it("从工作台用已有口播进入本机分镜，未确认不建项、不创建员工", async () => {
  const { start } = setup("/workspace", "admin", false, true);
  const user = userEvent.setup();
  const fetcher = mockVideo();
  await user.click(await screen.findByText("商品短视频"));
  await user.type(screen.getByLabelText("商品名称"), "榨汁杯");
  await user.type(screen.getByLabelText("已核实卖点或现有口播"), "先放水果。再加水。");
  await user.click(screen.getByText("直接转分镜"));
  expect(await screen.findByDisplayValue("榨汁杯")).toBeTruthy();
  expect(screen.getByDisplayValue("先放水果。再加水。")).toBeTruthy();
  expect(api.post).not.toHaveBeenCalled();
  expect(start).not.toHaveBeenCalled();
  expect(
    fetcher.mock.calls.every(([url]) => url.endsWith("/project") || url.endsWith("/works")),
  ).toBe(true);
});
it("从任务中心回到原视频制作步骤", async () => {
  mockVideo();
  setup("/workspace/tasks", "admin", false, true);
  const user = userEvent.setup();
  await user.click(await screen.findByLabelText("打开拍摄计划"));
  expect((await screen.findByTitle("视频编辑器")).getAttribute("src")).toBe(
    "http://127.0.0.1:51234/project/demo/script",
  );
});

it("已有的短视频运营直接接手，不重复创建", async () => {
  const { agent, start } = setup("/workspace", "admin");
  agent.name = "短视频运营";
  const user = userEvent.setup();
  await user.click(await screen.findByText("商品短视频"));
  await user.type(screen.getByLabelText("商品名称"), "收纳包");
  await user.click(screen.getByText("交给短视频运营"));
  expect(start).toHaveBeenCalledWith(agent, expect.stringContaining("收纳包"));
  expect(api.post).not.toHaveBeenCalled();
});
it("创建员工失败后可带着商品名称继续写口播", async () => {
  setup("/workspace", "admin");
  vi.mocked(api.post).mockRejectedValueOnce(new Error("创建失败"));
  const user = userEvent.setup();
  await user.click(await screen.findByText("商品短视频"));
  await user.type(screen.getByLabelText("商品名称"), "SKU001");
  await user.click(screen.getByText("创建员工并打开草稿"));
  expect(await screen.findByText("创建失败")).toBeTruthy();
  await user.click(screen.getByText("自己写口播"));
  expect(await screen.findByDisplayValue("SKU001")).toBeTruthy();
  expect((screen.getByLabelText("旁白文案") as HTMLTextAreaElement).value).toBe("");
});
