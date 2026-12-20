// @vitest-environment node
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { expect, it } from "vitest";
import { ffmpegBin, ffprobeBin } from "@/lib/ffmpeg-path";
import { vi } from "vitest";

it("runs the exact media tools staged by the desktop bundler", () => {
  const require = createRequire(import.meta.url);
  vi.stubEnv("FFMPEG_PATH", require("ffmpeg-static"));
  vi.stubEnv("FFPROBE_PATH", require("@ffprobe-installer/ffprobe").path);
  try {
    for (const binary of [ffmpegBin(), ffprobeBin()]) {
      expect(execFileSync(binary, ["-version"], { windowsHide: true, encoding: "utf8" })).toMatch(/^ff(mpeg|probe) version/);
    }
  } finally {
    vi.unstubAllEnvs();
  }
});
