// @vitest-environment node
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { GET, PUT, DELETE } from "@/app/api/preferences/route";

let directory: string;
beforeEach(() => {
  directory = mkdtempSync(join(tmpdir(), "zheron-settings-"));
  vi.stubEnv("APP_DATA_DIR", directory);
});
afterEach(() => {
  vi.unstubAllEnvs();
  rmSync(directory, { recursive: true, force: true });
});
function req(key: string, body?: string) {
  return new Request("http://localhost/api/preferences?key=" + key, body ? { body, method: "PUT" } : {});
}
it("keeps settings and library records across sessions", async () => {
  for (const store of ["settings", "brand", "characters", "products", "templates"]) {
    const key = "daihuo-jianshou-" + store;
    expect(GET(req(key)).status).toBe(204);
    const raw = JSON.stringify({ state: { value: store }, version: 5 });
    expect((await PUT(req(key, raw))).status).toBe(204);
    expect(await GET(req(key)).text()).toEqual(raw);
    expect(DELETE(req(key)).status).toBe(204);
    expect(GET(req(key)).status).toBe(204);
  }
});
it("rejects invalid keys and corrupt data without overwriting", async () => {
  const key = "daihuo-jianshou-settings";
  const raw = '{"state":{"value":1}}';
  await PUT(req(key, raw));
  await expect(PUT(req(key, "invalid"))).rejects.toThrow();
  expect((await PUT(req("../../escape", raw))).status).toBe(400);
  expect(await GET(req(key)).text()).toBe(raw);
});
