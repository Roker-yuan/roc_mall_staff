const { app, BrowserWindow, dialog, Menu, Tray, nativeImage } = require("electron");
const { spawn } = require("node:child_process");
const { mkdirSync, mkdtempSync, readFileSync, rmdirSync, unlinkSync, writeFileSync } = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { setTimeout: pause } = require("node:timers/promises");

const [backend, dataDir, entry] = process.argv.slice(2, 5);
const title = "知鹭 ZHERON · 数字员工工作台";
const userData = path.join(dataDir, "desktop-shell");
mkdirSync(userData, { recursive: true });
app.setName("ZHERON");
app.setAppUserModelId(entry === "/enterprise/shop-sync" ? "ai.staffdeck.shopsync" : "ai.staffdeck.desktop");
app.setPath("userData", userData);

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  run();
}

function focus(window) {
  if (!window || window.isDestroyed()) return;
  if (window.isMinimized()) window.restore();
  window.show();
  window.focus();
}

async function backendOrigin(ready, child) {
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline && child.exitCode === null) {
    try {
      const { pid, port } = JSON.parse(readFileSync(ready, "utf8"));
      if (pid === child.pid && Number.isInteger(port) && port > 0 && port <= 65535) {
        return `http://127.0.0.1:${port}`;
      }
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
    }
    await pause(250);
  }
  throw new Error("本地服务未就绪");
}

function run() {
  let window;
  let tray;
  let child;
  let rendezvous;
  let quitting = false;
  let backendError = false;

  function reportStartupError() {
    if (backendError || quitting) return;
    backendError = true;
    dialog.showErrorBox(title, `无法启动本地服务。请查看日志：${path.join(dataDir, "logs", "zheron.log")}`);
    app.quit();
  }

  app.on("second-instance", () => focus(window));
  app.on("window-all-closed", () => app.quit());
  app.on("before-quit", (event) => {
    if (!child || child.exitCode !== null || !child.pid || quitting) return;
    event.preventDefault();
    quitting = true;
    child.once("exit", () => app.quit());
    try {
      writeFileSync(path.join(rendezvous, "stop"), "");
    } catch {
      child.kill();
    }
    setTimeout(() => {
      if (child.exitCode === null) child.kill();
    }, 9000).unref();
  });
  app.on("will-quit", () => {
    tray?.destroy();
    if (!rendezvous) return;
    for (const name of ["ready.json", "ready.tmp", "stop"]) {
      try { unlinkSync(path.join(rendezvous, name)); } catch {}
    }
    try { rmdirSync(rendezvous); } catch {}
  });

  app.whenReady().then(async () => {
    rendezvous = mkdtempSync(path.join(os.tmpdir(), "staffdeck-desktop-"));
    child = spawn(backend, ["--desktop-server", rendezvous, String(process.pid)], {
      cwd: path.dirname(backend),
      env: { ...process.env, ULTRARAG_DATA_DIR: dataDir, PYINSTALLER_RESET_ENVIRONMENT: "1" },
      stdio: "ignore",
      windowsHide: true,
    });
    child.once("error", reportStartupError);
    child.once("exit", reportStartupError);
    const origin = await backendOrigin(path.join(rendezvous, "ready.json"), child);
    const webPreferences = { sandbox: true, contextIsolation: true, nodeIntegration: false };
    window = new BrowserWindow({
      title, width: 1360, height: 920, minWidth: 900, minHeight: 640,
      autoHideMenuBar: true, show: false, icon: path.join(__dirname, "..", "packaging", "assets", "zheron.png"),
      webPreferences,
    });
    const sameOrigin = (url) => URL.canParse(url) && new URL(url).origin === origin;
    // Keep the editor's own preferences and standalone window untouched.
    window.webContents.on("frame-created", (_, { frame }) => {
      if (frame.parent !== window.webContents.mainFrame) return;
      frame.on("dom-ready", async () => {
        try {
          if (frame.name !== "zheron-video-editor" || !sameOrigin(frame.parent.url)
            || new URL(frame.parent.url).pathname !== "/workspace/video"
            || !/^http:\/\/127\.0\.0\.1:\d+\//.test(frame.url) || sameOrigin(frame.url)) return;
          const css = readFileSync(path.join(__dirname, "video-editor.css"), "utf8");
          const library = readFileSync(path.join(__dirname, "video-library.js"), "utf8");
          await frame.executeJavaScript(`(() => {
            const style = document.createElement("style");
            style.textContent = ${JSON.stringify(css)};
            document.head.append(style);
            ${library}
          })()`);
        } catch {
          // Navigation may detach the frame while the stylesheet is loading.
        }
      });
    });
    window.webContents.on("will-navigate", (event, url) => {
      if (!sameOrigin(url)) event.preventDefault();
    });
    window.webContents.on("will-redirect", (event, url) => {
      if (event.isMainFrame !== false && !sameOrigin(url)) event.preventDefault();
    });
    window.webContents.setWindowOpenHandler(({ url }) => {
      if (sameOrigin(url)) void window.loadURL(url);
      return { action: "deny" };
    });
    // Keep the normal close action. Minimize only when a tray icon was created.
    if (process.platform === "win32" && entry === "/chat/") {
      try {
        const icon = nativeImage.createFromPath(path.join(__dirname, "..", "packaging", "assets", "zheron.png"));
        if (!icon.isEmpty()) {
          tray = new Tray(icon.resize({ width: 20, height: 20 }));
          tray.setToolTip(title);
          tray.setContextMenu(Menu.buildFromTemplate([
            { label: "打开知鹭", click: () => focus(window) },
            { type: "separator" },
            { label: "退出知鹭", click: () => app.quit() },
          ]));
          tray.on("click", () => focus(window));
          window.on("minimize", () => { if (!quitting && tray) window.hide(); });
        }
      } catch {
        tray?.destroy();
        tray = undefined;
      }
    }
    await window.loadURL(origin + entry);
    focus(window);
  }).catch(reportStartupError);
}
