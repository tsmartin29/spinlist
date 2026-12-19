#!/bin/bash
# Builds SpinList.app (native macOS shell + icon). Usage: app_build/build_app.sh [destination-dir]
set -e
cd "$(dirname "$0")/.."
PROJECT="$(pwd)"
DEST="${1:-$HOME/Applications}"
APP="$DEST/SpinList.app"
mkdir -p "$DEST"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
[ -f app_build/SpinList.icns ] || .venv/bin/python app_build/make_icon.py
swiftc -O -swift-version 5 app_build/main.swift app_build/Scripting.swift -o "$APP/Contents/MacOS/SpinList" -framework Cocoa -framework WebKit
# 1.2.0: the beat-tracking helper (Core ML; see cratedeck/beatgrid_ai.py) and its model. The model is compiled by Core ML on first use.
swiftc -O -swift-version 5 app_build/SpinListBeats.swift -o "$APP/Contents/MacOS/SpinListBeats" -framework CoreML -framework Foundation
cp -R app_build/SpinListBeats.mlpackage "$APP/Contents/Resources/SpinListBeats.mlpackage"
cp app_build/SpinList.icns "$APP/Contents/Resources/SpinListIcon2026.icns"
cp app_build/SpinList.sdef "$APP/Contents/Resources/SpinList.sdef"     # AppleScript dictionary (Scripting.swift)
echo -n "$PROJECT" > "$APP/Contents/Resources/project_path.txt"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>SpinList</string>
  <key>CFBundleDisplayName</key><string>SpinList</string>
  <key>CFBundleIdentifier</key><string>com.cratedeck.app</string>
  <key>CFBundleExecutable</key><string>SpinList</string>
  <key>CFBundleIconFile</key><string>SpinListIcon2026</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.music</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>NSRemovableVolumesUsageDescription</key><string>SpinList reads and writes your DJ USB drives.</string>
  <key>NSDesktopFolderUsageDescription</key><string>SpinList keeps its engine and library tools in your Desktop folder.</string>
  <key>NSDocumentsFolderUsageDescription</key><string>SpinList reads music you add from Documents.</string>
  <key>NSDownloadsFolderUsageDescription</key><string>SpinList reads music you add from Downloads.</string>
  <key>NSNetworkVolumesUsageDescription</key><string>SpinList reads music on network drives you choose.</string>
  <key>NSLocalNetworkUsageDescription</key><string>SpinList's LINK EXPORT lets CDJs on your network cable browse and load your library.</string>
  <key>NSAppleScriptEnabled</key><true/>
  <key>OSAScriptingDefinition</key><string>SpinList.sdef</string>
</dict></plist>
PLIST
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 && echo "signed (ad-hoc)"
touch "$APP"
echo "built: $APP"
