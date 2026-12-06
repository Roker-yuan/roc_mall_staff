#!/usr/bin/env bash
set -euo pipefail

APP="$1"
COLLECTOR="$APP/Contents/Helpers/Electron.app"
FRAMEWORKS="$COLLECTOR/Contents/Frameworks"

signature_details() {
  codesign --display --verbose=4 "$1" 2>&1
}

signature_team() {
  sed -n -e 's/^TeamIdentifier=(not set)$/TeamIdentifier=not set/' -e 's/^TeamIdentifier=//p' <<<"$1"
}

app_signature="$(signature_details "$APP")"
expected_team="$(signature_team "$app_signature")"
if [ -z "$expected_team" ]; then
  echo "Unable to read the StaffDeck signing team" >&2
  exit 1
fi

for binary in "$COLLECTOR/Contents/MacOS/Electron" \
    "$FRAMEWORKS/Electron Framework.framework/Versions/Current/Electron Framework" \
    "$FRAMEWORKS"/Electron\ Helper*.app; do
  details="$(signature_details "$binary")"
  team="$(signature_team "$details")"
  flags="$(sed -nE 's/^CodeDirectory .* flags=(0x[0-9a-fA-F]+).*/\1/p' <<<"$details")"
  if [ "$team" != "$expected_team" ] || [[ ! "$flags" =~ ^0x[0-9a-fA-F]+$ ]]; then
    echo "Unexpected signing team or missing code signature flags: $binary" >&2
    exit 1
  fi
  hardened_runtime=$((flags & 0x10000))
  if [ "$expected_team" = 'not set' ] && ((hardened_runtime)); then
    echo "Ad-hoc Electron code has hardened runtime enabled: $binary" >&2
    exit 1
  fi
  if [ "$expected_team" != 'not set' ] && ((!hardened_runtime)); then
    echo "Developer ID Electron code is missing hardened runtime: $binary" >&2
    exit 1
  fi
done

echo "OK: Electron executable, framework, and helpers use the expected signing profile"
