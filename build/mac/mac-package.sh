#!/usr/bin/env bash
# Signs a finished .app, zips it, and makes a "drag to Applications" disk image (.dmg).
#   mac-package.sh <path/to/App.app> <entitlements.plist> <output base name, e.g. dist/Tool-1.0-mac-Apple-Silicon>
# Writes <base>.zip and <base>.dmg.
#
# With MAC_SIGN_IDENTITY set (a "Developer ID Application" identity in the keychain) every program and library
# inside the app is signed with the hardened runtime, and with APPLE_ID / APPLE_APP_PASSWORD / APPLE_TEAM_ID also
# set the app and the .dmg are notarized by Apple and stapled, so they open on any Mac without a warning.
# Without them the app is ad-hoc signed and macOS asks once before opening it (right-click > Open).
set -euo pipefail
APP=$1; ENT=$2; BASE=$3
[ -d "$APP" ] || { echo "no app at $APP"; exit 1; }
NAME=$(basename "$APP")
mkdir -p "$(dirname "$BASE")"
NOTARIZE=0
if [ -n "${MAC_SIGN_IDENTITY:-}" ] && [ -n "${APPLE_ID:-}" ] && [ -n "${APPLE_APP_PASSWORD:-}" ] && [ -n "${APPLE_TEAM_ID:-}" ]; then
  NOTARIZE=1
fi

notarize() {   # notarize <file to submit>
  local out; out=$(mktemp)
  xcrun notarytool submit "$1" --apple-id "$APPLE_ID" --password "$APPLE_APP_PASSWORD" --team-id "$APPLE_TEAM_ID" \
    --wait --timeout 30m --output-format json | tee "$out"
  if ! grep -q '"status" *: *"Accepted"' "$out"; then
    id=$(grep -o '"id" *: *"[^"]*"' "$out" | head -1 | cut -d'"' -f4)
    [ -n "$id" ] && xcrun notarytool log "$id" --apple-id "$APPLE_ID" --password "$APPLE_APP_PASSWORD" --team-id "$APPLE_TEAM_ID" || true
    echo "NOTARIZATION FAILED for $1"; exit 1
  fi
  rm -f "$out"
}

xattr -cr "$APP"
if [ -n "${MAC_SIGN_IDENTITY:-}" ]; then
  # Inside out: every Mach-O file (libraries, helper programs such as ffmpeg) first, then nested bundles, then the app.
  while IFS= read -r -d '' f; do
    if file -b "$f" | grep -q "Mach-O"; then
      codesign --force --timestamp --options runtime --entitlements "$ENT" -s "$MAC_SIGN_IDENTITY" "$f"
    fi
  done < <(find "$APP/Contents" -type f ! -path "*/Contents/MacOS/${NAME%.app}" -print0)
  while IFS= read -r -d '' b; do
    codesign --force --timestamp --options runtime --entitlements "$ENT" -s "$MAC_SIGN_IDENTITY" "$b"
  done < <(find "$APP/Contents" -depth -type d \( -name "*.framework" -o -name "*.app" -o -name "*.bundle" \) -print0)
  codesign --force --timestamp --options runtime --entitlements "$ENT" -s "$MAC_SIGN_IDENTITY" "$APP"
  codesign --verify --deep --strict --verbose=2 "$APP"
  echo "signed with: $MAC_SIGN_IDENTITY"
  if [ $NOTARIZE = 1 ]; then
    ditto -c -k --keepParent "$APP" "$BASE.notarize.zip"
    notarize "$BASE.notarize.zip"
    rm -f "$BASE.notarize.zip"
    xcrun stapler staple "$APP" && xcrun stapler validate "$APP"
    spctl --assess --type execute --verbose=2 "$APP"
    echo "notarized and stapled"
  else
    echo "not notarized (APPLE_ID / APPLE_APP_PASSWORD / APPLE_TEAM_ID missing)"
  fi
else
  codesign --force --deep -s - "$APP"
  echo "ad-hoc signed (no Developer ID certificate): macOS asks once before opening it"
fi

rm -f "$BASE.zip"
ditto -c -k --keepParent "$APP" "$BASE.zip"   # ditto keeps the signature and stapled ticket intact

# Disk image: the app plus a link to /Applications
STAGE=$(mktemp -d)
ditto "$APP" "$STAGE/$NAME"
ln -s /Applications "$STAGE/Applications"
rm -f "$BASE.dmg"
# hdiutil sometimes fails with "Resource busy" on build machines: try a few times
for try in 1 2 3 4 5; do
  if hdiutil create -volname "${NAME%.app}" -srcfolder "$STAGE" -fs HFS+ -format UDZO -imagekey zlib-level=9 -ov "$BASE.dmg" >/dev/null; then break; fi
  [ $try = 5 ] && { echo "hdiutil create failed 5 times"; exit 1; }
  echo "hdiutil create failed (try $try), retrying"; sleep $((try * 5))
done
rm -rf "$STAGE"
if [ -n "${MAC_SIGN_IDENTITY:-}" ]; then
  codesign --force --timestamp -s "$MAC_SIGN_IDENTITY" "$BASE.dmg"
  if [ $NOTARIZE = 1 ]; then
    notarize "$BASE.dmg"
    xcrun stapler staple "$BASE.dmg" && xcrun stapler validate "$BASE.dmg"
  fi
fi
MNT=$(mktemp -d)
hdiutil attach -nobrowse -readonly -mountpoint "$MNT" "$BASE.dmg" >/dev/null
codesign --verify --deep --strict "$MNT/$NAME"
hdiutil detach "$MNT" >/dev/null
echo "Built $BASE.zip ($(du -h "$BASE.zip" | cut -f1)) and $BASE.dmg ($(du -h "$BASE.dmg" | cut -f1))"
