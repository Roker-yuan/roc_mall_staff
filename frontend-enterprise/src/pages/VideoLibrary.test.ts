// @vitest-environment jsdom
import "../../../shop-sync-electron/video-library.js";
import { expect, it } from "vitest";
import { screen, waitFor } from "@testing-library/dom";
import userEvent from "@testing-library/user-event";

it("项目阶段随搜索结果更新，切换作品后支持搜索和清除", async () => {
  history.replaceState({}, "", "/projects");
  document.body.innerHTML = `<div class="grid-bg"><main>
    <div>我的项目</div>
    <div><div><button>项目</button><button>作品</button></div><input aria-label="项目搜索"></div>
    <div class="grid"></div>
  </main></div>`;
  const card = (step: string, name: string) =>
    `<div class="glass-card" data-slot="card"><a href="/project/id/${step}">${name}</a></div>`;
  const grid = document.querySelector(".grid")!;
  grid.innerHTML = card("script", "脚本一") + card("export", "成片一");
  window.dispatchEvent(new Event("pageshow"));
  const user = userEvent.setup();
  const visible = () => grid.querySelectorAll(".glass-card:not([data-zh-filtered])");
  expect(screen.getByText("继续编辑 →").closest("a")?.pathname).toBe("/project/id/script");
  expect(screen.getByText("查看成片 →").closest("a")?.pathname).toBe("/project/id/export");
  await user.selectOptions(screen.getByLabelText("按制作阶段筛选"), "export");
  expect(visible()).toHaveLength(1);
  grid.innerHTML = card("assets", "商品二");
  await screen.findByText("没有匹配结果");
  expect(visible()).toHaveLength(0);
  await user.click(screen.getByText("清除筛选"));
  expect(visible()).toHaveLength(1);
  screen.getByLabelText("项目搜索").remove();
  grid.innerHTML = card("export", "夏季新品") + card("export", "春季新品");
  await waitFor(() => expect(screen.getByRole("searchbox")).toBeTruthy());
  await user.type(screen.getByRole("searchbox"), "夏季");
  expect(visible()).toHaveLength(1);
  expect(visible()[0].textContent).toBe("夏季新品");
  await user.click(screen.getByText("清除筛选"));
  expect(visible()).toHaveLength(2);
  window.dispatchEvent(new Event("pagehide"));
});
