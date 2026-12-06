const { app, BrowserWindow, dialog } = require("electron");
const { spawn } = require("node:child_process");
const { mkdirSync, mkdtempSync, readFileSync, rmdirSync, unlinkSync, writeFileSync } = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { setTimeout: pause } = require("node:timers/promises");

const [backend, dataDir, entry] = process.argv.slice(2, 5);
const title = "StaffDeck 数字员工运营台";
const userData = path.join(dataDir, "desktop-shell");
mkdirSync(userData, { recursive: true });
app.setName("StaffDeck");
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
  let child;
  let rendezvous;
  let quitting = false;
  let backendError = false;

  function reportStartupError() {
    if (backendError || quitting) return;
    backendError = true;
    dialog.showErrorBox(title, `无法启动本地服务。请查看日志：${path.join(dataDir, "logs", "staffdeck.log")}`);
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
      autoHideMenuBar: true, show: false, icon: path.join(__dirname, "..", "packaging", "assets", "staffdeck.png"),
      webPreferences,
    });
    const sameOrigin = (url) => URL.canParse(url) && new URL(url).origin === origin;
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
    await window.loadURL(origin + entry);
    focus(window);
  }).catch(reportStartupError);
}
