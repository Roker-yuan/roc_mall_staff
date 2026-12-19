// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "@/api/client";
import { I18nProvider } from "@/i18n";
import ModelSetupDialog from "./ModelSetupDialog";

vi.mock("@/api/client", () => ({ api: { get: vi.fn(), post: vi.fn() } }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
const model = {
  tenant_id: "demo",
  id: "relay_test",
  name: "套餐 · 示例",
  provider: "zheron_relay",
  model: "example",
  base_url: "https://example.com/v1",
};
function setup(state: string, admin = true) {
  const ready = vi.fn(),
    close = vi.fn();
  vi.mocked(api.get).mockImplementation(async (url) =>
    url.includes("/protocols") ? { protocols: ["openai_chat_completions"] } : { state },
  );
  render(
    <MemoryRouter>
      <I18nProvider>
        <ModelSetupDialog
          open
          tenantId="demo"
          canConfigure={admin}
          onOpenChange={close}
          onConfigured={ready}
        />
      </I18nProvider>
    </MemoryRouter>,
  );
  return { ready, close, user: userEvent.setup() };
}
it("企业套餐先同步，再单独确认测试和启用，测试请求不携带对话", async () => {
  const { ready, close, user } = setup("active");
  vi.mocked(api.post)
    .mockResolvedValueOnce(model)
    .mockResolvedValueOnce({
      success: true,
      model: { ...model, enabled: true, trust_status: "verified" },
    });
  const sync = await screen.findByText("同步套餐模型");
  expect(api.post).not.toHaveBeenCalled();
  await user.click(sync);
  await screen.findByText(model.base_url);
  expect(screen.getByText(/消耗额度/)).toBeTruthy();
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith("/api/enterprise/model-configs/relay?tenant_id=demo");
  expect(ready).not.toHaveBeenCalled();
  await user.click(screen.getByText("测试并启用"));
  await waitFor(() => expect(ready).toHaveBeenCalledTimes(1));
  expect(api.post).toHaveBeenLastCalledWith(
    "/api/enterprise/model-configs/relay_test/test?tenant_id=demo&activate_if_initial=true",
  );
  expect(close).toHaveBeenCalledWith(false);
});
it("到期时保留会员入口和自备选项，不请求套餐模型", async () => {
  const { user } = setup("expired");
  expect((await screen.findByText("前往会员中心")).getAttribute("href")).toBe(
    "/enterprise/membership",
  );
  expect(screen.queryByText("同步套餐模型")).toBeNull();
  await user.click(screen.getByText("自备模型"));
  expect(await screen.findByText("配置名称")).toBeTruthy();
  expect(api.post).not.toHaveBeenCalled();
});
it("成员没有同步入口且不读取订阅", async () => {
  setup("active", false);
  expect(screen.getByText(/当前账号没有模型管理权限/)).toBeTruthy();
  expect(api.get).not.toHaveBeenCalled();
  expect(api.post).not.toHaveBeenCalled();
});
it("模型测试结果与已确认的服务地址不一致时不选用", async () => {
  const { user, ready } = setup("active");
  vi.mocked(api.post)
    .mockResolvedValueOnce(model)
    .mockResolvedValueOnce({
      success: true,
      model: {
        ...model,
        enabled: true,
        trust_status: "verified",
        base_url: "https://other.example/v1",
      },
    });
  await user.click(await screen.findByText("同步套餐模型"));
  await user.click(await screen.findByText("测试并启用"));
  expect(await screen.findByText(/未确认模型已启用/)).toBeTruthy();
  expect(ready).not.toHaveBeenCalled();
});
