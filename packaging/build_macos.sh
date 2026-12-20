#!/usr/bin/env bash
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"
export VERSION="${VERSION:-0.1.0}"
ARCH="$(uname -m)"
MAC_SIGN_ID="${MAC_SIGN_ID:-}"
NOTARY_PROFILE="${NOTARY_PROFILE:-}"
NOTARY_KEYCHAIN="${NOTARY_KEYCHAIN:-}"

sign_code() {
  local target="$1"
  if [ -n "$MAC_SIGN_ID" ]; then
    codesign --force --timestamp --options runtime --sign "$MAC_SIGN_ID" "$target"
  else
    codesign --force --timestamp=none --sign - "$target" 2>/dev/null || true
  fi
}

sign_app_bundle() {
  local app="$1"
  xattr -cr "$app" 2>/dev/null || true
  if [ -n "$MAC_SIGN_ID" ]; then
    echo "使用 Developer ID 签名"
    python3 - "$app" <<'PY' | while IFS= read -r item; do
import subprocess
import sys
from pathlib import Path

app = Path(sys.argv[1])
collector = app / "Contents" / "Helpers" / "Electron.app"
items = []
for path in app.rglob("*"):
    if path.is_relative_to(collector) or not path.is_file() or path.is_symlink():
        continue
    try:
        desc = subprocess.check_output(["file", str(path)], text=True, stderr=subprocess.DEVNULL)
    except Exception:
        continue
    if "Mach-O" in desc:
        items.append(path)

for path in sorted(items, key=lambda p: len(p.parts), reverse=True):
    print(path)
PY
      sign_code "$item"
    done
  else
    echo "未配置 MAC_SIGN_ID，使用 ad-hoc 签名"
    find "$app/Contents/Frameworks" -type f -name "*.dylib" 2>/dev/null \
      -exec codesign --force --timestamp=none --sign - {} \; 2>/dev/null || true
    codesign --force --timestamp=none --sign - "$app/Contents/MacOS/zheron" 2>/dev/null || true
  fi
  sign_code "$app"
}

echo "==> [1/5] 构建前端"
npm --prefix frontend-enterprise run build

echo "==> [2/5] 后端 venv + 运行依赖 + 打包工具"
cd backend
if [ ! -x ".venv/bin/python" ]; then
  python3 -m venv .venv
  .venv/bin/python -m ensurepip --upgrade 2>/dev/null || true
fi
# 每次打包都重新对齐 pyproject 约束。仅在 pyinstaller 缺失时安装会让旧
# .venv 绕过 cryptography/OpenSSL 兼容修复，产出不可重现的发布包。
DEPS="$(.venv/bin/python -c "import tomllib,pathlib; print(' '.join(tomllib.loads(pathlib.Path('pyproject.toml').read_text())['project']['dependencies']))")"
MAC_DEPS=('pyinstaller>=6.6.0' 'certifi>=2024.2.2' 'pyobjc-framework-WebKit>=10.0' 'pyobjc-framework-Security>=10.0' 'pyobjc-framework-ApplicationServices>=10.0' 'pyobjc-framework-Quartz>=10.0' 'pyobjc-framework-Vision>=10.0' 'openpyxl>=3.1,<4' 'xlrd>=2,<3')
if .venv/bin/python -m pip --version >/dev/null 2>&1; then
  .venv/bin/python -m pip install -U pip
  # DEPS 由 pyproject 的依赖数组生成，需要按 shell 参数拆分。
  # shellcheck disable=SC2086
  .venv/bin/python -m pip install $DEPS "${MAC_DEPS[@]}"
elif command -v uv >/dev/null 2>&1; then
  # shellcheck disable=SC2086
  VIRTUAL_ENV="$(pwd)/.venv" uv pip install $DEPS "${MAC_DEPS[@]}"
else
  echo "无法安装打包依赖：venv 既无 pip 也无 uv" >&2
  exit 1
fi

echo "==> [3/5] PyInstaller 打包（spec 在 macOS 下同时产出 ZHERON.app）"
.venv/bin/pyinstaller ../packaging/ultrarag.spec --noconfirm \
  --distpath ../packaging/out --workpath ../packaging/build
cd "$REPO"
APP="packaging/out/ZHERON.app"
test -d "$APP" || { echo "PyInstaller 未产出 $APP"; exit 1; }
(
  cd video-engine
  export NEXT_TELEMETRY_DISABLED=1
  if [[ ! -d node_modules/next ]]; then npx --yes pnpm@10.33.0 install --frozen-lockfile; fi
  npm run build
  node bundle.cjs "../$APP/Contents/Resources/video-engine"
)

echo "==> [4/5] 附带 Python 运行时和抖店采集器"
# 注意：runtime 必须放 Resources 而非 MacOS。放 MacOS 时 codesign 会把 runtime 里
# 每个文件都当作需签名的代码，附带 python 有大量脚本/符号链接/畸形目录（如 itcl4.2.2），
# 导致顶层签名失败、密封无效（"a sealed resource is missing or invalid"）→ 无法双击打开。
# 放 Resources 后按数据资源密封，顶层签名可通过，app 能正常启动。
python3 packaging/fetch_runtime_python.py packaging/runtime_dl --expect-arch "$ARCH"
rm -rf "$APP/Contents/Resources/runtime" "$APP/Contents/MacOS/runtime"
cp -R packaging/runtime_dl/python "$APP/Contents/Resources/runtime"

# Bundle Electron as nested code and sign its helpers before sealing ZHERON.
(
  cd shop-sync-electron
  npm install --no-save --no-package-lock --no-audit --no-fund @electron/osx-sign@2.7.2
  node node_modules/electron/install.js
)
COLLECTOR="$APP/Contents/Helpers/Electron.app"
mkdir -p "$APP/Contents/Helpers"
ditto shop-sync-electron/node_modules/electron/dist/Electron.app "$COLLECTOR"
COLLECTOR="$REPO/$COLLECTOR"
lipo "$COLLECTOR/Contents/MacOS/Electron" -verify_arch "$ARCH"
COLLECTOR_RESOURCES="$COLLECTOR/Contents/Resources"
mkdir -p "$COLLECTOR_RESOURCES/app"
for name in package.json entry.cjs account-login.cjs main.cjs douyin.cjs douyin-orders.cjs jd.cjs jd-orders.cjs jd-shangzhi.cjs quick-accountant.cjs tmall.example.json douyin.example.json jd.example.json pinduoduo.cjs pinduoduo.example.json; do
  cp "shop-sync-electron/$name" "$COLLECTOR_RESOURCES/app/$name"
done
rm -f "$COLLECTOR_RESOURCES/default_app.asar"
(
  cd shop-sync-electron
  node --input-type=module - "$COLLECTOR" "$MAC_SIGN_ID" "$NOTARY_KEYCHAIN" <<'JS'
import { sign } from '@electron/osx-sign';

const [, , app, identity, keychain] = process.argv;
await sign({
  app,
  identity: identity || '-',
  ...(keychain && { keychain }),
  identityValidation: Boolean(identity),
  // osx-sign reads these settings from optionsForFile for every Mach-O.
  optionsForFile: () => identity
    ? { hardenedRuntime: true }
    : { hardenedRuntime: false, timestamp: 'none' },
  preAutoEntitlements: false,
  preEmbedProvisioningProfile: false,
});
JS
)
codesign --verify --deep --strict "$COLLECTOR"

echo "==> [5/5] 签名 + 打 dmg"
clang -fobjc-arc -framework AppKit packaging/macos_updater.m -o "$APP/Contents/Helpers/ZheronUpdater"
sign_code "$APP/Contents/Helpers/ZheronUpdater"
sign_app_bundle "$APP"

codesign --verify --deep --strict "$APP"
echo "✓ 签名密封验证通过"

DMG="packaging/out/ZHERON-macos-${ARCH}.dmg"
DMG_ROOT="packaging/out/dmg-root"
DMG_BACKGROUND="packaging/build/zheron-dmg-background.png"
rm -f "$DMG"
rm -f "packaging/out/rw."*"ZHERON-macos-${ARCH}.dmg" 2>/dev/null || true
rm -rf "$DMG_ROOT"
mkdir -p "$DMG_ROOT"
ditto "$APP" "$DMG_ROOT/ZHERON.app"
python3 packaging/make_dmg_background.py "$DMG_BACKGROUND"

if command -v create-dmg >/dev/null 2>&1; then
  LC_ALL=en_US.UTF-8 LANG=en_US.UTF-8 create-dmg --volname "ZHERON" \
    --window-pos 120 100 --window-size 840 360 \
    --background "$DMG_BACKGROUND" \
    --icon-size 96 --text-size 13 \
    --icon "ZHERON.app" 230 180 \
    --hide-extension "ZHERON.app" \
    --app-drop-link 610 175 \
    --app-drop-link-name "Applications" \
    --volicon "packaging/assets/zheron-mac.icns" \
    --no-internet-enable --overwrite \
    "$DMG" "$DMG_ROOT" \
    || { ln -s /Applications "$DMG_ROOT/Applications"; hdiutil create -volname ZHERON -srcfolder "$DMG_ROOT" -ov -format UDZO "$DMG"; }
else
  ln -s /Applications "$DMG_ROOT/Applications"
  hdiutil create -volname ZHERON -srcfolder "$DMG_ROOT" -ov -format UDZO "$DMG"
fi
rm -rf "$DMG_ROOT"
rm -f "packaging/out/rw."*"ZHERON-macos-${ARCH}.dmg" 2>/dev/null || true

if [ -n "$MAC_SIGN_ID" ]; then
  codesign --force --timestamp --sign "$MAC_SIGN_ID" "$DMG"
  codesign --verify --strict "$DMG"
fi

if [ -n "$NOTARY_PROFILE" ]; then
  if [ -z "$MAC_SIGN_ID" ]; then
    echo "配置 NOTARY_PROFILE 时也必须配置 MAC_SIGN_ID" >&2
    exit 1
  fi
  NOTARY_ARGS=(--keychain-profile "$NOTARY_PROFILE")
  if [ -n "$NOTARY_KEYCHAIN" ]; then
    NOTARY_ARGS+=(--keychain "$NOTARY_KEYCHAIN")
  fi
  xcrun notarytool submit "$DMG" "${NOTARY_ARGS[@]}" --wait
  xcrun stapler staple "$DMG"
  xcrun stapler validate "$DMG"
  spctl -a -vvv -t open --context context:primary-signature "$DMG"
fi

bash packaging/check_macos_installer.sh "$DMG"
echo "built $DMG"
ls -lh "$DMG"
