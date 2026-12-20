import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";
import { proxy } from "@/proxy";

const host = "127.0.0.1:3457";
const owner = "http://127.0.0.1:9849";
const cookie = "zh_video_3457=fixture";
function check(headers: Record<string, string>, method = "GET") {
  return proxy(new NextRequest("http://" + host + "/api/project", { method, headers: { host, ...headers } }));
}
beforeEach(() => {
  vi.stubEnv("PORT", "3457");
  vi.stubEnv("ZHERON_OWNER", owner);
  vi.stubEnv("ZHERON_SESSION", "fixture");
});
afterEach(() => { vi.unstubAllEnvs(); });

it("allows credentialed workbench requests and preflights only for the exact owner", () => {
  expect(check({ origin: owner }, "OPTIONS").status).toBe(204);
  const response = check({ origin: owner, cookie });
  expect(response.headers.get("access-control-allow-origin")).toBe(owner);
  expect(response.headers.get("access-control-allow-credentials")).toBe("true");
  expect(response.headers.get("content-security-policy")).toBe("frame-ancestors " + owner);
});
it("requires the current session, including for other loopback applications", () => {
  expect(check({}).status).toBe(403);
  expect(check({ origin: owner }).status).toBe(403);
  expect(check({ cookie, host: "example.org" }).status).toBe(403);
  expect(check({ cookie, origin: "http://localhost:3800" }).status).toBe(403);
  expect(check({ cookie, origin: "https://example.org" }).status).toBe(403);
  expect(check({ cookie }).status).toBe(200);
});
