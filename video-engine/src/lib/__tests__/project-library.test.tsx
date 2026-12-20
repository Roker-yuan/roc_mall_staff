import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import ProjectsPage from "@/app/projects/page";

vi.mock("next/link", () => ({
  default: ({ children, href }: { children: React.ReactNode; href: string }) => <a href={href}>{children}</a>,
}));
vi.mock("@/lib/i18n", () => ({ useT: () => (key: string) => key, useLocale: () => "zh" }));

it("filters project stages and searches finished work without host DOM injection", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", async (url: string) => Response.json(url === "/api/project" ? [
    { id: "a", name: "脚本一", status: "script" }, { id: "b", name: "成片一", status: "done" },
  ] : { works: [
    { id: "1", projectId: "b", projectName: "夏季新品" },
    { id: "2", projectId: "c", projectName: "春季新品" },
  ] }));
  const container = document.createElement("div");
  const root = createRoot(container);
  const button = (text: string) => Array.from(container.querySelectorAll("button")).find(b => b.textContent?.includes(text))!;
  function change(el: HTMLInputElement | HTMLSelectElement, value: string) {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value")!.set!.call(el, value);
    el.dispatchEvent(new Event(el.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  }
  try {
    await act(async () => { root.render(<ProjectsPage />); });
    expect(container.querySelector('a[href="/project/a/script"]')?.textContent).toContain("继续编辑");
    expect(container.querySelector('a[href="/project/b/export"]')?.textContent).toContain("查看成片");
    act(() => change(container.querySelector("select")!, "export"));
    expect(container.textContent).not.toContain("脚本一");
    act(() => change(container.querySelector("input")!, "脚本"));
    expect(container.textContent).toContain("没有匹配结果");
    act(() => button("清除筛选").click());
    expect(container.textContent).toContain("脚本一");
    act(() => button("tabWorks").click());
    act(() => change(container.querySelector("input")!, "夏季"));
    expect(container.textContent).toContain("夏季新品");
    expect(container.textContent).not.toContain("春季新品");
    act(() => button("清除筛选").click());
    expect(container.textContent).toContain("春季新品");
  } finally {
    act(() => root.unmount());
    vi.unstubAllGlobals();
  }
});
