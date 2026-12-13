#!/bin/bash
# Local Computer Use preview. Give macOS an unambiguous permission target.
# The preview still shares the single-instance lock and local reports with ZHERON.
set -euo pipefail
source_app="${1:?Pass the path to the packaged ZHERON.app}"
preview="$(dirname "$source_app")/ZHERON Preview.app"
[[ -x "$source_app/Contents/MacOS/zheron" && ! -e "$preview" ]] || {
  echo "Expected a ZHERON build and an unused preview path" >&2
  exit 1
}
/usr/bin/ditto "$source_app" "$preview"
plist="$preview/Contents/Info.plist"
/usr/bin/plutil -replace CFBundleIdentifier -string ai.staffdeck.desktop.preview "$plist"
/usr/bin/plutil -replace CFBundleName -string 'ZHERON Preview' "$plist"
/usr/bin/plutil -replace CFBundleDisplayName -string 'ZHERON Preview' "$plist"
/usr/bin/plutil -remove CFBundleURLTypes "$plist"
/usr/bin/codesign --force --timestamp=none --sign - "$preview"
/usr/bin/codesign --verify --deep --strict "$preview"
echo "$preview"
