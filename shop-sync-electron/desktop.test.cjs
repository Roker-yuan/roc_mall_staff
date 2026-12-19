const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

async function desktop({ lock = true, icon = true, route = "/chat/" } = {}) {
  const calls = [];
  const app = Object.assign(new EventEmitter(), {
    setName() {}, setAppUserModelId() {}, setPath() {},
    requestSingleInstanceLock: () => lock,
    whenReady: () => Promise.resolve(),
    quit: () => calls.push("quit"),
  });
  const child = Object.assign(new EventEmitter(), { pid: 42, exitCode: null });
  const state = { app, child, calls };
  class BrowserWindow extends EventEmitter {
    constructor() {
      super();
      state.window = this;
      this.webContents = Object.assign(new EventEmitter(), { setWindowOpenHandler() {} });
    }
    loadURL(url) { calls.push(url); }
    hide() { calls.push("hide"); }
    show() { calls.push("show"); }
    focus() { calls.push("focus"); }
    restore() { calls.push("restore"); }
    isDestroyed() { return false; }
    isMinimized() { return true; }
  }
  class Tray extends EventEmitter {
    constructor() { super(); state.tray = this; }
    setToolTip() {}
    setContextMenu(menu) { state.menu = menu; }
    destroy() { calls.push("destroy"); }
  }
  const modules = {
    electron: {
      app, BrowserWindow, Tray, Menu: { buildFromTemplate: (items) => items },
      nativeImage: { createFromPath: () => ({ isEmpty: () => !icon, resize() {} }) },
      dialog: { showErrorBox() { calls.push("error"); } },
    },
    "node:path": path,
    "node:os": { tmpdir: () => "tmp" },
    "node:timers/promises": {},
    "node:child_process": { spawn() { calls.push("spawn"); return child; } },
    "node:fs": {
      mkdirSync() {}, mkdtempSync: () => "test", unlinkSync() {}, rmdirSync() {},
      readFileSync: (file) => /\.(css|js)$/.test(file) ? readFileSync(file, "utf8") : JSON.stringify({ pid: child.pid, port: 9849 }),
      writeFileSync: (file) => calls.push(path.basename(file)),
    },
  };
  vm.runInNewContext(readFileSync(path.join(__dirname, "desktop.cjs"), "utf8"), {
    __dirname, require: (name) => modules[name], URL,
    process: { platform: "win32", argv: ["electron", "desktop.cjs", "test.exe", "data", route] },
    setTimeout: () => ({ unref() {} }),
  });
  await new Promise((resolve) => setImmediate(resolve));
  return state;
}

test("Windows tray restores the same window and shuts down the child before exit", async () => {
  const { window, tray, app, calls, child } = await desktop();
  window.emit("minimize");
  assert.equal(calls.at(-1), "hide");
  tray.emit("click");
  assert.deepEqual(calls.slice(-3), ["restore", "show", "focus"]);
  app.emit("second-instance");
  assert.equal(calls.filter((call) => call === "spawn").length, 1);
  app.emit("before-quit", { preventDefault() { calls.push("wait"); } });
  assert.deepEqual(calls.slice(-2), ["wait", "stop"]);
  child.exitCode = 0;
  child.emit("exit");
  app.emit("will-quit");
  assert.deepEqual(calls.slice(-2), ["quit", "destroy"]);
  assert.ok(!calls.includes("error"));
});

test("a second launch exits before starting another backend", async () => {
  assert.deepEqual((await desktop({ lock: false })).calls, ["quit"]);
});

test("a missing tray icon or collection-only client leaves minimize usable", async () => {
  for (const options of [{ icon: false }, { route: "/enterprise/shop-sync" }]) {
    const { window, calls } = await desktop(options);
    window.emit("minimize");
    assert.ok(!calls.includes("hide"));
  }
});

test("only the named local editor inside the video workspace gets the desktop stylesheet", async () => {
  const { window } = await desktop();
  const contents = window.webContents;
  const app = "http://127.0.0.1:9849";
  contents.mainFrame = { url: app + "/workspace/video" };
  const scripts = [];
  const frame = Object.assign(new EventEmitter(), {
    parent: contents.mainFrame,
    name: "zheron-video-editor",
    executeJavaScript: (code) => scripts.push(code),
  });
  contents.emit("frame-created", {}, { frame });
  for (const url of [app + "/projects", "https://example.org/", "http://127.0.0.1:1234@example.org/"]) {
    frame.url = url;
    frame.emit("dom-ready");
  }
  frame.url = "http://127.0.0.1:51234/projects";
  frame.name = "other";
  frame.emit("dom-ready");
  frame.name = "zheron-video-editor";
  contents.mainFrame.url = app + "/workspace/chat";
  frame.emit("dom-ready");
  assert.equal(scripts.length, 0);
  contents.mainFrame.url = app + "/workspace/video";
  frame.emit("dom-ready");
  assert.equal(scripts.length, 1);
  assert.match(scripts[0], /cf-shell-brand/);
  assert.match(scripts[0], /zh-library-controls/);
});
