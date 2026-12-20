import { defineConfig } from "vitest/config";
import path from "path";
import { createRequire } from "node:module";

const load = createRequire(import.meta.url);

export default defineConfig({
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  test: {
    environment: "jsdom",
    env: {
      FFMPEG_PATH: process.env.FFMPEG_PATH || load("ffmpeg-static"),
      FFPROBE_PATH: process.env.FFPROBE_PATH || load("@ffprobe-installer/ffprobe").path,
    },
    // exclude node_modules, build artifacts (.next/standalone copies e2e in), and the Playwright e2e directory
    exclude: ["**/node_modules/**", "**/.next/**", "**/dist/**", "**/e2e/**"],
  },
});
