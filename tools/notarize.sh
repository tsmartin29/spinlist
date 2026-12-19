#!/bin/bash
# Sign, notarize and staple SpinList for distribution outside the App Store. YOU run this; it uses YOUR Apple account.
#
# One-time setup (needs an Apple Developer Program membership, $99/yr):
#   1. Create a "Developer ID Application" certificate in Xcode > Settings > Accounts > Manage Certificates.
#   2. Create an app-specific password at appleid.apple.com, then store credentials in your keychain:
#        xcrun notarytool store-credentials "boothproof-notary" --apple-id YOU@EXAMPLE.COM --team-id TEAMID
#      (it prompts for the app-specific password: never paste it into a chat or a file).
#
# Usage:
#   SIGN_ID="Developer ID Application: Your Name (TEAMID)" VERSION=1.0.0 tools/notarize.sh
set -e
cd "$(dirname "$0")/.."
[ -n "$SIGN_ID" ] || { echo "Set SIGN_ID to your 'Developer ID Application: ...' identity"; exit 1; }
PROFILE="${NOTARY_PROFILE:-boothproof-notary}"
VERSION="${VERSION:-1.0.0}"
.venv/bin/python tools/collect_licenses.py >/dev/null
for ARCH in arm64 x86_64; do
  LABEL=$([ "$ARCH" = arm64 ] && echo arm64 || echo intel)
  echo "════ $LABEL ════"
  ARCH="$ARCH" SIGN_ID="$SIGN_ID" VERSION="$VERSION" app_build/build_release.sh
  DMG="dist/$LABEL/SpinList-$VERSION-$LABEL.dmg"
  xattr -c "$DMG" 2>/dev/null || true   # drop com.apple.provenance etc. so codesign doesn't refuse the DMG
  codesign --force --timestamp --sign "$SIGN_ID" "$DMG"
  echo "▸ submitting $LABEL to Apple (takes a few minutes)"
  xcrun notarytool submit "$DMG" --keychain-profile "$PROFILE" --wait
  xcrun stapler staple "$DMG"
  xcrun stapler validate "$DMG"
  spctl --assess --type open --context context:primary-signature -v "$DMG" && echo "✓ ready to distribute: $DMG"
  ( cd "dist/$LABEL" && shasum -a 256 "$(basename "$DMG")" > "$(basename "$DMG").sha256" )     # checksum AFTER stapling: this is the one to publish
done
echo
echo "Next: python3 tools/publish_update.py publish --version $VERSION --arm64 dist/arm64/SpinList-$VERSION-arm64.dmg --x86_64 dist/intel/SpinList-$VERSION-intel.dmg --base-url https://downloads.getspinlist.com/"
