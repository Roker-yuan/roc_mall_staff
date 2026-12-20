import { afterEach, expect, it, vi } from "vitest";
import { createPersistentStorage, persistentStorage } from "../persistent-storage";
afterEach(() => vi.unstubAllGlobals());

it("serializes changes and restores dates across engine restarts", async () => {
  const disk = new Map<string, string>();
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    if (init.method === "PUT") disk.set(url, String(init.body));
    if (init.method === "DELETE") disk.delete(url);
    return disk.has(url) ? new Response(disk.get(url)) : new Response(null, { status: 204 });
  });
  const storage = createPersistentStorage<{ createdAt: Date }>()!;
  const value = { state: { createdAt: new Date("2026-10-01T00:00:00Z") }, version: 1 };
  storage.setItem("products", value);
  expect(await storage.getItem("products")).toEqual(value);
  storage.removeItem("products");
  expect(await storage.getItem("products")).toBeNull();
});

it("surfaces disk failures and does not silently save keys to the browser", async () => {
  vi.stubGlobal("fetch", async () => new Response(null, { status: 500 }));
  await expect(persistentStorage.setItem("settings", "{}")).rejects.toThrow();
  expect(localStorage.getItem("settings")).toBeNull();
});
