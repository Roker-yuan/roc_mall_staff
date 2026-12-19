# packaging/ultrarag.spec
# 运行：cd backend && pyinstaller ../packaging/ultrarag.spec --noconfirm
import json
import os
import re
import runpy
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

BACKEND = Path.cwd()                      # 约定在 backend/ 下执行
REPO = BACKEND.parent
DIST = REPO / "frontend-enterprise" / "dist"
ASSETS = REPO / "packaging" / "assets"
ICNS = ASSETS / "zheron-mac.icns"
ICO = ASSETS / "zheron.ico"
assert DIST.exists(), "先构建前端：npm --prefix frontend-enterprise run build"

# 将公开配置编译进程序，桌面端不需要随包分发 .env。
cloud_settings = runpy.run_path(str(REPO / "packaging" / "cloud_settings.py"))
cloud_settings["write_module"](Path(workpath), os.environ)

RAW_VERSION = os.environ.get("VERSION", "0.1.0").strip() or "0.1.0"
BUNDLE_VERSION = re.match(r"^[vV]?(\d+(?:\.\d+){0,2})", RAW_VERSION)
BUNDLE_VERSION = BUNDLE_VERSION[1] if BUNDLE_VERSION else "0.1.0"
release_metadata = Path(workpath) / "zheron-release.json"
release_metadata.write_text(json.dumps({
    "version": RAW_VERSION,
    "edition": {"darwin": "macos", "win32": os.environ.get("STAFFDECK_BUILD_EDITION", "windows")}.get(sys.platform, "unsupported"),
}), encoding="utf-8")

# 平台图标：macOS 用 .icns，Windows 用 .ico，Linux(EXE) 不用
_exe_icon = None
if sys.platform == "win32" and ICO.exists():
    _exe_icon = str(ICO)

datas = [
    (str(release_metadata), "."),
    (str(BACKEND / "app" / "shop_sync" / "mcp_stdio.py"), "shop-sync-mcp"),
    (str(DIST), "frontend-enterprise/dist"),
    (str(ASSETS / "zheron.png"), "packaging/assets"),
    (str(BACKEND / "app" / "llm" / "prompts"), "app/llm/prompts"),
    (str(BACKEND / "app" / "db" / "seed_fixtures"), "app/db/seed_fixtures"),
    (str(BACKEND / "mock_servers"), "mock_servers"),
] + collect_data_files("tzdata")

if sys.platform == "darwin":
    datas.append((str(ASSETS / "zheron-status.png"), "packaging/assets"))

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("sqlmodel")
    + collect_submodules("lark_channel")
    + collect_submodules("app")
    + [
        # 顶层单文件模块：uvicorn 用字符串 "single_port_app:app" 运行时动态 import
        "_zheron_distribution",
        "single_port_app",
        "feishu_connector_worker",
        "cryptography", "certifi", "python_multipart", "docx", "pypdf", "bs4", "openai",
        "anthropic",
        # 动态导入补充：pydantic/starlette/anyio 等
        "pydantic", "pydantic_settings", "pydantic.deprecated.decorator",
        "starlette", "anyio", "email_validator", "sqlalchemy",
        # 企微渠道适配器在函数内懒导入（PyInstaller 静态分析检测不到）
        "aibot", "websockets", "aiohttp", "pyee", "dotenv",
    ]
)

# macOS native window and local web view.
if sys.platform == "darwin":
    hiddenimports = hiddenimports + collect_submodules("objc") + [
        "AppKit", "Foundation", "PyObjCTools", "PyObjCTools.AppHelper", "WebKit", "Security",
        "ApplicationServices", "HIServices", "CoreText", "Quartz", "Quartz.CoreGraphics", "Vision",
    ]

if sys.platform == "win32":
    shop_sync = REPO / "shop-sync-electron"
    for name in ("package.json", "desktop.cjs", "video-editor.css", "video-library.js", "entry.cjs", "account-login.cjs", "main.cjs", "tmall.example.json",
                 "douyin.cjs", "douyin-orders.cjs", "douyin.example.json", "jd.cjs", "jd-orders.cjs", "jd-shangzhi.cjs", "jd.example.json",
                 "pinduoduo.cjs", "pinduoduo.example.json"):
        datas.append((str(shop_sync / name), "shop-sync-electron"))

if sys.platform == "win32":
    hiddenimports += ["openpyxl", "xlrd", "uiautomation"]

a = Analysis(
    [str(BACKEND / "desktop_launcher.py")],
    pathex=[str(BACKEND), str(workpath)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)
# console=False：作为 GUI app 常驻 Dock（console=True 会加 LSBackgroundOnly 变纯后台不进 Dock）。
# 日志由 launcher 重定向到用户数据目录，启动问题可查文件。
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="zheron",
          console=False, disable_windowed_traceback=False, icon=_exe_icon)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="zheron")

# macOS：额外产出标准 .app bundle（PyInstaller 正确处理 Contents/Frameworks 布局）。
# 附带 python runtime 由 build 脚本在打包后拷进 .app/Contents/MacOS/runtime。
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="ZHERON.app",
        icon=str(ICNS) if ICNS.exists() else None,
        bundle_identifier="ai.staffdeck.desktop",
        info_plist={
            "CFBundleName": "ZHERON",
            "CFBundleDisplayName": "知鹭 ZHERON",
            "NSScreenCaptureUsageDescription": "用于在本机识别并自动操作所选店铺的千牛窗口，完成报表采集。画面不上传。",
            # 可执行名保持 zheron（COLLECT/EXE 名 + build 脚本按此路径拷 runtime）
            "CFBundleExecutable": "zheron",
            "CFBundleShortVersionString": BUNDLE_VERSION,
            "CFBundleVersion": BUNDLE_VERSION,
            "CFBundleURLTypes": [
                {
                    "CFBundleURLName": "ZHERON URL",
                    "CFBundleURLSchemes": ["zheron", "staffdeck"],
                },
            ],
            "NSAppTransportSecurity": {
                "NSExceptionDomains": {
                    "127.0.0.1": {"NSExceptionAllowsInsecureHTTPLoads": True},
                },
            },
            "NSHighResolutionCapable": True,
            # 显式声明为常规 GUI app：进 Dock、可激活（非后台/非 agent）
            "LSBackgroundOnly": False,
            "LSUIElement": False,
        },
    )
