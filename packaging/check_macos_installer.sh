#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DMG="${1:-$REPO/packaging/out/ZHERON-macos-$(uname -m).dmg}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/zheron-mac-installer.XXXXXX")"
MOUNT="$WORK/mount"
INSTALLED="$WORK/ZHERON 安装验证/ZHERON.app"

cleanup() {
  if [ -f "$MOUNT/ZHERON.app/Contents/Info.plist" ]; then
    hdiutil detach -quiet "$MOUNT" || return
  fi
  rm -rf "$WORK"
}
trap cleanup EXIT

mkdir -p "$MOUNT" "$(dirname "$INSTALLED")"
hdiutil attach -quiet -readonly -nobrowse -mountpoint "$MOUNT" "$DMG"
ditto "$MOUNT/ZHERON.app" "$INSTALLED"
codesign --verify --deep --strict "$INSTALLED"
bash "$REPO/packaging/check_macos_collector_signatures.sh" "$INSTALLED"
bash "$REPO/packaging/smoke_macos_app.sh" "$INSTALLED"
