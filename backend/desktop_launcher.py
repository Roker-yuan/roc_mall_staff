from __future__ import annotations

import importlib
import json
import logging
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

from app.branding import PRODUCT_CODE, WINDOW_TITLE

APP_NAME = PRODUCT_CODE
APP_ID = "ai.staffdeck.desktop"
DEFAULT_PORT_RANGE_START = 9826
DEFAULT_PORT_RANGE_END = 9852
_MACOS_DELEGATE_REF = None
_MACOS_INSTANCE_LOCK_HANDLE = None


def build_server_config() -> dict:
    host = os.environ.get("ULTRARAG_HOST", "127.0.0.1")
    return {
        "app": "single_port_app:app",
        "host": host,
        "port": find_available_port(host),
    }


def _redirect_logs_when_frozen() -> None:
    if not getattr(sys, "frozen", False):
        return
    try:
        from app.runtime_logging import configure_runtime_logging

        configure_runtime_logging()
    except Exception:
        pass


def apply_runtime_env(cfg: dict | None = None) -> None:
    # 时序契约：必须在任何 app.config 被 import 之前调用；仅 frozen 态断言，
    # 开发/测试进程通常已 import 过 app.config，无条件断言会误炸。
    if getattr(sys, "frozen", False):
        assert "app.config" not in sys.modules, "apply_runtime_env 必须在 import app.* 之前调用"

    cfg = cfg or build_server_config()
    origin = f"http://{cfg['host']}:{cfg['port']}"
    if cfg["host"] == "127.0.0.1":
        os.environ["STAFFDECK_MCP_LISTEN_PORT"] = str(cfg["port"])
    else:
        os.environ.pop("STAFFDECK_MCP_LISTEN_PORT", None)
    os.environ.setdefault("TOOL_BASE_URL", origin)
    existing_cors = os.environ.get("CORS_ORIGINS", "")
    if origin not in existing_cors:
        os.environ["CORS_ORIGINS"] = ",".join(filter(None, [existing_cors, origin]))

    # frozen 态把 .env 指向用户数据目录（不存在则 pydantic 不加载），避免误加载启动 cwd 的陌生 .env
    if getattr(sys, "frozen", False):
        from app import paths
        os.environ.setdefault("ULTRARAG_DOTENV", str(paths.user_data_dir() / ".env"))


def port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
            return False
        except OSError:
            return True


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} 必须是整数，当前值：{raw!r}") from exc


def _port_candidates() -> list[int]:
    start = _env_int("ULTRARAG_PORT_RANGE_START", DEFAULT_PORT_RANGE_START)
    end = _env_int("ULTRARAG_PORT_RANGE_END", DEFAULT_PORT_RANGE_END)
    if start > end:
        start, end = end, start
    if not 1 <= start <= end <= 65535:
        raise RuntimeError(f"{APP_NAME} 的端口范围必须在 1 到 65535 之间")

    candidates = list(range(start, end + 1))
    explicit = os.environ.get("ULTRARAG_PORT")
    if explicit:
        port = _env_int("ULTRARAG_PORT", DEFAULT_PORT_RANGE_START)
        if not 1 <= port <= 65535:
            raise RuntimeError("ULTRARAG_PORT 必须在 1 到 65535 之间")
        candidates = [port] + [candidate for candidate in candidates if candidate != port]
    return candidates


def find_available_port(host: str) -> int:
    candidates = _port_candidates()
    for port in candidates:
        if not port_in_use(host, port):
            return port
    first, last = candidates[0], candidates[-1]
    raise RuntimeError(f"{APP_NAME} 可用端口耗尽：{first}-{last} 都已被占用")


def _resource_path(*parts: str) -> str | None:
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass, *parts))

    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve()
        candidates.append(executable.parent.joinpath(*parts))
        if sys.platform == "darwin" and len(executable.parents) >= 2:
            candidates.append(executable.parents[1] / "Resources" / Path(*parts))

    candidates.append(Path(__file__).resolve().parent.parent.joinpath(*parts))
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None


def _health_ok(url: str) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(url + "/api/health", timeout=1) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return payload.get("status") == "ok" and payload.get("app") == APP_NAME
    except Exception:
        return False


def _find_existing_app_url(host: str) -> str | None:
    for port in _port_candidates():
        if not port_in_use(host, port):
            continue
        url = f"http://{host}:{port}"
        if _health_ok(url):
            return url
    return None


def _acquire_macos_instance_lock() -> bool:
    try:
        import fcntl
    except Exception:
        return True

    global _MACOS_INSTANCE_LOCK_HANDLE
    lock_path = Path(tempfile.gettempdir()) / f"{APP_ID}.lock"
    lock_file = open(lock_path, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock_file.close()
        return False
    lock_file.seek(0)
    lock_file.write(str(os.getpid()))
    lock_file.truncate()
    lock_file.flush()
    _MACOS_INSTANCE_LOCK_HANDLE = lock_file
    return True


def _wait_for_app_ready(url: str, attempts: int = 120, delay: float = 0.5) -> bool:
    for _ in range(attempts):
        if _health_ok(url):
            return True
        time.sleep(delay)
    return False


def _open_browser_when_ready(url: str) -> None:
    if _wait_for_app_ready(url):
        _open_browser(url + "/chat/")


def _open_browser(target: str) -> None:
    webbrowser.open(target)


def _four_char_code(value: str) -> int:
    result = 0
    for byte in value.encode("macroman"):
        result = (result << 8) | byte
    return result


def _use_macos_dock_app() -> bool:
    return sys.platform == "darwin" and getattr(sys, "frozen", False) and not _env_flag("STAFFDECK_HEADLESS")


def _activate_macos_instance() -> None:
    subprocess.run(["/usr/bin/open", "-b", APP_ID, "zheron://open"], check=False, timeout=10)


def _macos_desktop_origin_matches(target: str, origin: str, *, download: bool = False) -> bool:
    if download and target.startswith("blob:"):
        target = target.removeprefix("blob:")
    try:
        actual = urlsplit(target)
        expected = urlsplit(origin)
        return (actual.scheme, actual.hostname, actual.port) == (expected.scheme, expected.hostname, expected.port) and (
            actual.username is None and actual.password is None
        )
    except ValueError:
        return False


def _use_windows_desktop_app() -> bool:
    if _env_flag("STAFFDECK_HEADLESS"):
        return False
    return sys.platform == "win32" and getattr(sys, "frozen", False)


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _serve(cfg: dict) -> None:
    import uvicorn

    if getattr(sys, "frozen", False):
        logging.getLogger("staffdeck.runtime").info(
            "Server starting host=%s port=%s",
            cfg["host"],
            cfg["port"],
        )
        uvicorn.run(
            cfg["app"],
            host=cfg["host"],
            port=cfg["port"],
            log_level="info",
            log_config=None,
            access_log=False,
        )
        return
    uvicorn.run(cfg["app"], host=cfg["host"], port=cfg["port"], log_level="info")


def preload_server_app(cfg: dict) -> None:
    app_ref = cfg.get("app")
    if not isinstance(app_ref, str):
        return
    module_name, separator, attribute_name = app_ref.partition(":")
    if not separator or not module_name or not attribute_name:
        raise RuntimeError(f"Invalid ASGI application reference: {app_ref!r}")
    module = importlib.import_module(module_name)
    cfg["app"] = getattr(module, attribute_name)


def _run_macos_dock_app(cfg: dict, url: str) -> int:
    """Run the local service behind a native ZHERON window."""
    import AppKit
    import WebKit
    from Foundation import NSURL, NSURLRequest
    from PyObjCTools import AppHelper
    from app.desktop_release import desktop_build

    global _MACOS_DELEGATE_REF
    logger = logging.getLogger("staffdeck.runtime")
    version = desktop_build().version or "版本未知"

    def load_app_icon(filename: str):
        icon_path = _resource_path("packaging", "assets", filename)
        if not icon_path:
            return None
        return AppKit.NSImage.alloc().initWithContentsOfFile_(icon_path)

    # WebKit registers its block argument signatures on NSObject. Let PyObjC
    # infer them from that metadata when creating the delegate selectors.
    class AppDelegate(AppKit.NSObject):
        def applicationDidFinishLaunching_(self, _notification):  # noqa: N802
            self.dock_visible = True
            self.download_destinations = {}
            self._install_url_scheme_handler()
            self._install_status_menu()
            self._install_main_menu()
            self._create_window()
            self._start_server()
            self.showPermissions_(None)

        def showPermissions_(self, sender):
            try:
                from app.macos_permissions import PermissionGuide

                if not hasattr(self, "permission_guide"):
                    self.permission_guide = PermissionGuide(self.restartZHERON_)
                self.permission_guide.show(automatic=sender is None)
            except Exception:
                logger.exception("无法打开 Mac 采集权限引导")
                if sender is not None:
                    alert = AppKit.NSAlert.alloc().init()
                    alert.setMessageText_("请在系统设置的「隐私与安全性」中开启辅助功能和屏幕录制")
                    alert.runModal()

        def handleGetURLEvent_withReplyEvent_(self, _event, _reply_event):  # noqa: N802
            self._show_window()

        def applicationShouldHandleReopen_hasVisibleWindows_(self, _app, _flag):  # noqa: N802
            self._show_window()
            return True

        def applicationShouldTerminate_(self, _app):  # noqa: N802
            from app.shop_sync.worker import stop_packaged_worker

            stop_packaged_worker()
            return AppKit.NSTerminateNow

        def applicationDockMenu_(self, _sender):  # noqa: N802
            # 右键 Dock 图标时展示同一套控制入口。
            self.dock_context_menu, self.dock_context_dock_item = self._build_control_menu()
            return self.dock_context_menu

        def openZHERON_(self, _sender):  # noqa: N802
            self._show_window()

        def restartZHERON_(self, _sender):  # noqa: N802
            from app.shop_sync.worker import stop_packaged_worker

            stop_packaged_worker()
            os.execv(sys.executable, [sys.executable] + sys.argv[1:])

        def toggleDockIcon_(self, _sender):  # noqa: N802
            app = AppKit.NSApplication.sharedApplication()
            if self.dock_visible:
                app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
                self.dock_visible = False
                if hasattr(self, "status_dock_item"):
                    self.status_dock_item.setTitle_("显示 Dock 图标")
            else:
                app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
                app.activateIgnoringOtherApps_(True)
                self.dock_visible = True
                if hasattr(self, "status_dock_item"):
                    self.status_dock_item.setTitle_("隐藏 Dock 图标")

        def showAbout_(self, _sender):  # noqa: N802
            alert = AppKit.NSAlert.alloc().init()
            alert.setMessageText_(APP_NAME)
            alert.setInformativeText_(f"版本：{version}\n本地服务：{url}")
            alert.addButtonWithTitle_("好")
            alert.runModal()

        def quitZHERON_(self, _sender):  # noqa: N802
            AppKit.NSApplication.sharedApplication().terminate_(self)

        def _start_server(self) -> None:
            # AppKit handles windows on the main thread.
            threading.Thread(target=_serve, args=(cfg,), daemon=True).start()

            def load_when_ready():
                AppHelper.callAfter(self._load_main_page, _wait_for_app_ready(url))

            threading.Thread(target=load_when_ready, daemon=True).start()

        def _create_window(self) -> None:
            bounds = ((0, 0), (1280, 850))
            style = (
                AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
                | AppKit.NSWindowStyleMaskMiniaturizable | AppKit.NSWindowStyleMaskResizable
            )
            self.window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                bounds, style, AppKit.NSBackingStoreBuffered, False,
            )
            self.window.setReleasedWhenClosed_(False)
            self.window.setTitle_(WINDOW_TITLE)
            self.window.setContentMinSize_((760, 540))
            config = WebKit.WKWebViewConfiguration.alloc().init()
            self.web_view = WebKit.WKWebView.alloc().initWithFrame_configuration_(bounds, config)
            self.web_view.setNavigationDelegate_(self)
            self.web_view.setUIDelegate_(self)
            self.window.setContentView_(self.web_view)
            self.window.center()
            self._show_window()

        def _show_window(self) -> None:
            if not getattr(self, "window", None):
                return
            if self.window.isMiniaturized():
                self.window.deminiaturize_(self)
            self.window.makeKeyAndOrderFront_(self)
            AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)

        def _load_main_page(self, ready: bool) -> None:
            if ready:
                self.web_view.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(url + "/chat/")))
                return
            alert = AppKit.NSAlert.alloc().init()
            alert.setMessageText_("ZHERON 本地服务启动失败")
            alert.setInformativeText_("请退出重试，或在用户数据目录的 logs 中查看启动日志。")
            alert.runModal()

        def _navigation_allowed(self, target, *, download=False) -> bool:
            return target is not None and _macos_desktop_origin_matches(target.absoluteString(), url, download=download)

        def webView_decidePolicyForNavigationAction_decisionHandler_(self, _view, action, decision):  # noqa: N802
            if action.shouldPerformDownload() and self._navigation_allowed(action.request().URL(), download=True):
                decision(WebKit.WKNavigationActionPolicyDownload)
            elif self._navigation_allowed(action.request().URL()):
                decision(WebKit.WKNavigationActionPolicyAllow)
            else:
                decision(WebKit.WKNavigationActionPolicyCancel)

        def webView_decidePolicyForNavigationResponse_decisionHandler_(self, _view, response, decision):  # noqa: N802
            result = response.response()
            if not self._navigation_allowed(result.URL(), download=True):
                decision(WebKit.WKNavigationResponsePolicyCancel)
            else:
                disposition = result.valueForHTTPHeaderField_("Content-Disposition") if hasattr(
                    result, "valueForHTTPHeaderField_",
                ) else None
                attachment = (disposition or "").partition(";")[0].strip().casefold() == "attachment"
                if attachment or not response.canShowMIMEType():
                    decision(WebKit.WKNavigationResponsePolicyDownload)
                else:
                    decision(WebKit.WKNavigationResponsePolicyAllow)

        def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(  # noqa: N802
            self, view, _configuration, action, _features,
        ):
            if action.targetFrame() is None and self._navigation_allowed(action.request().URL()):
                view.loadRequest_(action.request())
            return None

        def webView_didFinishNavigation_(self, view, _navigation):  # noqa: N802
            if self._navigation_allowed(view.URL()):
                view.evaluateJavaScript_completionHandler_("Boolean(document.getElementById('root'))", self._record_page_load)

        def webView_didFailProvisionalNavigation_withError_(self, _view, _navigation, error):  # noqa: N802
            logger.warning("macOS desktop page load failed: %s (%s)", error.domain(), error.code())

        def _record_page_load(self, loaded, error):
            if loaded and error is None:
                logger.info("macOS desktop window loaded ZHERON")

        def webView_runOpenPanelWithParameters_initiatedByFrame_completionHandler_(  # noqa: N802
            self, _view, parameters, _frame, complete,
        ):
            panel = AppKit.NSOpenPanel.openPanel()
            panel.setAllowsMultipleSelection_(parameters.allowsMultipleSelection())
            panel.setCanChooseDirectories_(parameters.allowsDirectories())
            panel.setCanChooseFiles_(not parameters.allowsDirectories())
            complete(panel.URLs() if panel.runModal() == AppKit.NSModalResponseOK else None)

        def webView_navigationAction_didBecomeDownload_(self, _view, _action, download):  # noqa: N802
            download.setDelegate_(self)

        def webView_navigationResponse_didBecomeDownload_(self, _view, _response, download):  # noqa: N802
            download.setDelegate_(self)

        def download_decideDestinationUsingResponse_suggestedFilename_completionHandler_(  # noqa: N802
            self, download, _response, filename, complete,
        ):
            directory = Path.home() / "Downloads"
            name = Path(filename).name if filename else "ZHERON-download"
            if name in {"", ".", ".."}:
                name = "ZHERON-download"
            destination = directory / name
            counter = 1
            while destination.exists() or destination.is_symlink() or destination in self.download_destinations.values():
                destination = directory / f"{Path(name).stem} ({counter}){Path(name).suffix}"
                counter += 1
            try:
                directory.mkdir(exist_ok=True)
            except OSError:
                complete(None)
                return
            self.download_destinations[download] = destination
            complete(NSURL.fileURLWithPath_(str(destination)))

        def downloadDidFinish_(self, download):  # noqa: N802
            self.download_destinations.pop(download, None)

        def download_didFailWithError_resumeData_(self, download, _error, _resume_data):  # noqa: N802
            self.download_destinations.pop(download, None)
            alert = AppKit.NSAlert.alloc().init()
            alert.setMessageText_("下载失败，请重试")
            alert.runModal()

        def _install_main_menu(self) -> None:
            menu_bar = AppKit.NSMenu.alloc().init()
            app_menu_item = AppKit.NSMenuItem.alloc().init()
            app_menu = AppKit.NSMenu.alloc().initWithTitle_(APP_NAME)
            app_menu.addItem_(self._menu_item("采集权限…", "showPermissions:"))
            app_menu.addItemWithTitle_action_keyEquivalent_(f"退出 {APP_NAME}", "terminate:", "q")
            app_menu_item.setSubmenu_(app_menu)
            menu_bar.addItem_(app_menu_item)
            edit_item = AppKit.NSMenuItem.alloc().init()
            edit = AppKit.NSMenu.alloc().initWithTitle_("编辑")
            for title, action, key in (
                ("撤销", "undo:", "z"), ("剪切", "cut:", "x"), ("复制", "copy:", "c"),
                ("粘贴", "paste:", "v"), ("全选", "selectAll:", "a"),
            ):
                edit.addItemWithTitle_action_keyEquivalent_(title, action, key)
            edit_item.setSubmenu_(edit)
            menu_bar.addItem_(edit_item)
            AppKit.NSApplication.sharedApplication().setMainMenu_(menu_bar)

        def _install_url_scheme_handler(self) -> None:
            manager = AppKit.NSAppleEventManager.sharedAppleEventManager()
            manager.setEventHandler_andSelector_forEventClass_andEventID_(
                self,
                "handleGetURLEvent:withReplyEvent:",
                _four_char_code("GURL"),
                _four_char_code("GURL"),
            )

        def _menu_item(self, title: str, action: str | None = None, enabled: bool = True):
            item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, None, "")
            item.setEnabled_(enabled)
            if action:
                item.setTarget_(self)
                item.setAction_(action)
            return item

        def _dock_toggle_title(self) -> str:
            return "隐藏 Dock 图标" if self.dock_visible else "显示 Dock 图标"

        def _build_control_menu(self):
            menu = AppKit.NSMenu.alloc().initWithTitle_(APP_NAME)
            menu.addItem_(self._menu_item("状态：运行中", enabled=False))
            menu.addItem_(self._menu_item(f"版本：{version}", enabled=False))
            menu.addItem_(self._menu_item(f"端口：{cfg['port']}", enabled=False))
            menu.addItem_(AppKit.NSMenuItem.separatorItem())
            menu.addItem_(self._menu_item(f"打开 {APP_NAME}", "openZHERON:"))
            menu.addItem_(self._menu_item("采集权限…", "showPermissions:"))
            menu.addItem_(self._menu_item("重启服务", "restartZHERON:"))
            dock_item = self._menu_item(self._dock_toggle_title(), "toggleDockIcon:")
            menu.addItem_(dock_item)
            menu.addItem_(AppKit.NSMenuItem.separatorItem())
            menu.addItem_(self._menu_item(f"关于 {APP_NAME}", "showAbout:"))
            menu.addItem_(self._menu_item(f"退出 {APP_NAME}", "quitZHERON:"))
            return menu, dock_item

        def _install_status_menu(self) -> None:
            self.status_item = AppKit.NSStatusBar.systemStatusBar().statusItemWithLength_(
                AppKit.NSSquareStatusItemLength
            )
            button = self.status_item.button()
            if button is not None:
                status_icon = load_app_icon("zheron-status.png")
                if status_icon is not None:
                    status_icon.setSize_((18, 18))
                    status_icon.setTemplate_(False)
                    button.setImage_(status_icon)
                    button.setImagePosition_(AppKit.NSImageOnly)
                else:
                    button.setTitle_(APP_NAME)
                button.setToolTip_(APP_NAME)

            menu, self.status_dock_item = self._build_control_menu()
            self.status_item.setMenu_(menu)
            self.status_menu = menu

    app = AppKit.NSApplication.sharedApplication()
    # Regular：常规 GUI app，进 Dock、可激活
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
    # Packaged apps use the bundle icon directly, including before launch.
    if not getattr(sys, "frozen", False):
        dock_icon = load_app_icon("zheron-mac.icns")
        if dock_icon is not None:
            app.setApplicationIconImage_(dock_icon)
    delegate = AppDelegate.alloc().init()
    # PyObjC 不总是按 Python 预期保留 delegate，模块级引用保证菜单和事件代理常驻。
    _MACOS_DELEGATE_REF = delegate
    app.setDelegate_(delegate)
    app.activateIgnoringOtherApps_(True)
    AppHelper.runEventLoop()
    return 0


def _launch_windows_desktop() -> int:
    import ctypes

    from app.paths import compatible_data_directory, user_data_dir

    home = Path(sys.executable).parent
    electron = home / "shop-electron" / "electron.exe"
    shell = _resource_path("shop-sync-electron", "desktop.cjs")
    if not electron.is_file() or not shell:
        ctypes.windll.user32.MessageBoxW(
            None, "安装目录缺少桌面组件，请重新安装 ZHERON。", APP_NAME, 0x10,
        )
        return 1
    profile_file = home / "zheron-profile.txt"
    if not profile_file.is_file():
        profile_file = home / "staffdeck-profile.txt"
    if profile_file.is_file() and profile_file.read_text(encoding="utf-8").strip() in {"ZHERONShopSync", "StaffDeckShopSync"}:
        os.environ.setdefault("ULTRARAG_DATA_DIR", str(compatible_data_directory(user_data_dir().parent, shop_sync=True)))
    environment = os.environ.copy()
    environment.pop("ELECTRON_RUN_AS_NODE", None)
    desktop_route = "/enterprise/shop-sync" if profile_file.is_file() else "/chat/"
    ctypes.windll.kernel32.SetDllDirectoryW(None)
    subprocess.Popen([
        str(electron), shell, sys.executable, str(user_data_dir().resolve()), desktop_route,
    ], cwd=home, env=environment)
    return 0


def _run_windows_desktop_server(rendezvous: Path, parent_pid: int) -> int:
    import ctypes
    from ctypes import wintypes

    import uvicorn

    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    parent = kernel.OpenProcess(0x00100000, False, parent_pid)  # SYNCHRONIZE
    if not parent:
        return 1

    os.environ["ULTRARAG_HOST"] = "127.0.0.1"
    cfg = build_server_config()
    apply_runtime_env(cfg)
    preload_server_app(cfg)
    ready = rendezvous / "ready.json"
    stop = rendezvous / "stop"

    class DesktopServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                temporary = ready.with_suffix(".tmp")
                temporary.write_text(json.dumps({"port": cfg["port"], "pid": os.getpid()}), encoding="utf-8")
                temporary.replace(ready)

        async def on_tick(self, counter):
            if stop.exists() or kernel.WaitForSingleObject(parent, 0) == 0:
                self.should_exit = True
            return await super().on_tick(counter)

    try:
        config = uvicorn.Config(**cfg, log_config=None, access_log=False)
        DesktopServer(config).run()
    finally:
        kernel.CloseHandle(parent)
    return 0


def main(argv: list[str] | None = None) -> int:
    _redirect_logs_when_frozen()

    args = sys.argv[1:] if argv is None else argv
    if args == ["--check-video-engine"]:
        # Installer smoke check without starting the workbench, jobs or user library.
        from app.video_engine import VideoEngine
        engine = VideoEngine(import_existing=False)
        with tempfile.TemporaryDirectory(prefix="zheron-video-check-") as scratch:
            os.environ.update(ULTRARAG_DATA_DIR=scratch, APPDATA=scratch)
            try:
                result, _ = engine.connect("http://127.0.0.1", start=True)
                return 0 if result["state"] == "ready" else 1
            finally:
                engine.stop()
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        if args[:1] == ["--desktop-server"]:
            return _run_windows_desktop_server(Path(args[1]), int(args[2]))
        if _use_windows_desktop_app():
            return _launch_windows_desktop()

    macos_desktop = _use_macos_dock_app()
    if macos_desktop:
        if not _acquire_macos_instance_lock():
            _activate_macos_instance()
            return 0
        os.environ["ULTRARAG_HOST"] = "127.0.0.1"
    else:
        host = os.environ.get("ULTRARAG_HOST", "127.0.0.1")
        existing_url = _find_existing_app_url(host)
        if existing_url:
            print(f"{APP_NAME} 已在运行：{existing_url}/chat/")
            if not _env_flag("STAFFDECK_HEADLESS"):
                _open_browser(existing_url + "/chat/")
            return 0

    # 时序：先选定端口并设 env，再 import uvicorn / 触发 app.* import。
    cfg = build_server_config()
    apply_runtime_env(cfg)
    url = f"http://{cfg['host']}:{cfg['port']}"
    preload_server_app(cfg)

    if macos_desktop:
        return _run_macos_dock_app(cfg, url)

    if not _env_flag("STAFFDECK_HEADLESS"):
        print(f"{APP_NAME} 启动中，就绪后将打开：{url}/chat/")
        threading.Thread(target=_open_browser_when_ready, args=(url,), daemon=True).start()
    else:
        print(f"{APP_NAME} headless 启动中：{url}")
    _serve(cfg)
    return 0


def run_frozen_safe_main() -> int:
    import multiprocessing

    multiprocessing.freeze_support()
    return main()


if __name__ == "__main__":
    sys.exit(run_frozen_safe_main())
