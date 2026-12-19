#!/bin/bash
# Builds a fully self-contained SpinList.app (embedded Python + libraries) and a DMG, for ONE chip at a time.
#   ARCH=arm64  app_build/build_release.sh [out-dir]     Apple Silicon   -> dist/arm64/SpinList-<ver>-arm64.dmg
#   ARCH=x86_64 app_build/build_release.sh [out-dir]     Intel           -> dist/intel/SpinList-<ver>-intel.dmg   (smoke-tested under Rosetta)
# Env: SIGN_ID="Developer ID Application: Your Name (TEAMID)"  -> real signing (hardened runtime) for notarization. Without it the app is ad-hoc
#      signed: it runs on the Mac that built it, but other people's Macs will show a warning. You need an Apple Developer ID to ship it.
#      VERSION=1.0.0   (default: read from cratedeck/server.py)
#      SKIP_COMPILE=1  ship the engine as readable Python (NO Nuitka native compile; development only, never for a release)
#      CHANNEL=beta    "SpinList Beta.app" (bundle id com.cratedeck.app.beta, engine port 8775, data in
#                      ~/Library/Application Support/SpinList-Beta, log ~/Library/Logs/SpinList-Beta.log, no auto-update, LINK EXPORT on and
#                      labelled beta). Installs and runs next to the released SpinList and never touches its library.
#      BRIDGE_EXPORT=1 bake the FORWARD Serato/rekordbox -> CDJ-USB bridge on in this build's engine copy ("Make a CDJ USB" + export
#                      preview). The reverse write-back stays OFF. The committed source default is off, so only a build launched with
#                      BRIDGE_EXPORT=1 ships the forward bridge; the normal product build is unchanged.
set -e
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
VERSION="${VERSION:-$(sed -n 's/^VERSION = "\(.*\)"/\1/p' cratedeck/server.py | head -1)}"
ARCH="${ARCH:-arm64}"
EDITION="free (open source)"
case "$ARCH" in
  arm64)  LABEL=arm64; TARGET=arm64-apple-macos12;  PLAT=aarch64-apple-darwin; PYSPEC=cpython-3.11-macos-aarch64-none; RUN="" ;;
  x86_64) LABEL=intel; TARGET=x86_64-apple-macos12; PLAT=x86_64-apple-darwin;  PYSPEC=cpython-3.11-macos-x86_64-none;  RUN="arch -x86_64" ;;
  *) echo "ARCH must be arm64 or x86_64"; exit 1 ;;
esac
OUT="${1:-$ROOT/dist/$LABEL}"
CHANNEL="${CHANNEL:-release}"
if [ "$CHANNEL" = beta ]; then
  APPNAME="SpinList Beta"; BUNDLE_ID="com.cratedeck.app.beta"; ENGINE_PORT=8775; DATA_DIR="SpinList-Beta"; LOG_NAME="SpinList-Beta.log"
elif [ "$CHANNEL" = release ]; then
  APPNAME="SpinList"; BUNDLE_ID="com.cratedeck.app"; ENGINE_PORT=8765; DATA_DIR=""; LOG_NAME="SpinList.log"
else
  echo "CHANNEL must be release or beta"; exit 1
fi
case "$OUT" in ""|"/"|"$HOME"|"$HOME/"|"$ROOT"|"$ROOT/") echo "Refusing to use $OUT as the output folder."; exit 1 ;; esac
APP="$OUT/$APPNAME.app"
uv python install "$PYSPEC" >/dev/null 2>&1 || true
PYHOME="$HOME/.local/share/uv/python/$PYSPEC"
[ -x "$PYHOME/bin/python3" ] || { echo "standalone python for $ARCH not found at $PYHOME"; exit 1; }
rm -rf "$OUT"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
echo "▸ building $LABEL ($ARCH) version $VERSION"
echo "▸ edition: $EDITION"

echo "▸ native shell"
SWDIR="$(mktemp -d)"; cp app_build/main.swift app_build/Scripting.swift app_build/SpinListBeats.swift "$SWDIR/"; cp -R app_build/SpinListBeats.mlpackage "$SWDIR/"
if [ "$CHANNEL" = beta ]; then
  # the beta's own port, data folder, log and window title, in a build copy of main.swift (the source keeps the release values)
  python3 - "$SWDIR/main.swift" "$ENGINE_PORT" "$DATA_DIR" "$LOG_NAME" "$APPNAME" <<'PYB' || { echo "could not make the beta shell"; exit 1; }
import sys
p, port, data, log, name = sys.argv[1:]
s = open(p).read()
def rep(old, new, least=1):
    global s
    n = s.count(old)
    assert n >= least, (old, n)
    s = s.replace(old, new)
rep('let port = 8765', f'let port = {port}')
rep('~/Library/Logs/SpinList.log', f'~/Library/Logs/{log}')
rep('logDir + "/SpinList.log"', f'logDir + "/{log}"')
rep('window.title = "SpinList"', f'window.title = "{name}"')
rep('env["CRATEDECK_NO_BROWSER"] = "1"', 'env["CRATEDECK_NO_BROWSER"] = "1"\n        env["CRATEDECK_HOME"] = (("~/Library/Application Support/' + data + '") as NSString).expandingTildeInPath')
open(p, "w").write(s)
PYB
fi
swiftc -O -swift-version 5 -target "$TARGET" "$SWDIR/main.swift" "$SWDIR/Scripting.swift" -o "$APP/Contents/MacOS/SpinList" -framework Cocoa -framework WebKit
# 1.2.0: beat-tracking helper (Core ML) + its model, next to the app binary; signed below like SpinList itself
swiftc -O -swift-version 5 -target "$TARGET" "$SWDIR/SpinListBeats.swift" -o "$APP/Contents/MacOS/SpinListBeats" -framework CoreML -framework Foundation
cp -R "$SWDIR/SpinListBeats.mlpackage" "$APP/Contents/Resources/SpinListBeats.mlpackage"
rm -rf "$SWDIR"
cp app_build/SpinList.icns "$APP/Contents/Resources/SpinListIcon2026.icns"
cp app_build/SpinList.sdef "$APP/Contents/Resources/SpinList.sdef"     # AppleScript dictionary (Scripting.swift)

echo "▸ embedded Python runtime ($ARCH)"
rsync -a --exclude 'test' --exclude 'tests' --exclude 'idlelib' --exclude 'tkinter' --exclude 'turtledemo' \
      --exclude 'lib2to3' --exclude 'ensurepip' --exclude '__pycache__' --exclude '*.a' --exclude 'share' \
      --exclude '/lib/tcl*' --exclude '/lib/tk*' --exclude '/lib/itcl*' --exclude '/lib/thread*' --exclude '/lib/Tix*' \
      "$PYHOME/" "$APP/Contents/Resources/python/"

echo "▸ libraries ($ARCH wheels)"
uv pip install --quiet --target "$APP/Contents/Resources/site-packages" --python-platform "$PLAT" --python-version 3.11 -r requirements.txt

echo "▸ engine"
mkdir -p "$APP/Contents/Resources/engine"
# Exclude developer backups (dated .bak / *_before_*): they are not *.py so Nuitka won't remove them, and some hold
# old plain-text source (e.g. the licence code). prune_app.sh sweeps the whole bundle again as a backstop.
rsync -a --exclude '__pycache__' --exclude '*.bak' --exclude '*.bak-*' --exclude '*_before_*' \
      --exclude '*.2025-*' --exclude '*.2026-*' --exclude '*.2027-*' cratedeck "$APP/Contents/Resources/engine/"
cp -R LICENSES "$APP/Contents/Resources/" 2>/dev/null || true
cp EULA.txt THIRD_PARTY_NOTICES.txt "$APP/Contents/Resources/" 2>/dev/null || true
if [ "$CHANNEL" = beta ]; then
  # beta engine copy: its own version string, LINK EXPORT on (labelled beta in the UI), no auto-update from the release channel
  E="$APP/Contents/Resources/engine/cratedeck"
  sed -i '' "s/^VERSION = \".*\"\$/VERSION = \"$VERSION\"/" "$E/server.py"
  sed -i '' 's/^LINK_EXPORT = .*$/LINK_EXPORT = True/' "$E/features.py"
  python3 - "$E/resources/update_config.json" <<'PYU'
import json, sys
p = sys.argv[1]; c = json.load(open(p)); c.update(manifest_url="", channel="beta"); json.dump(c, open(p, "w"), indent=2)
PYU
  grep -q "^VERSION = \"$VERSION\"\$" "$E/server.py" && grep -q '^LINK_EXPORT = True$' "$E/features.py" || { echo "could not set up the beta engine"; exit 1; }
fi

if [ -n "$BRIDGE_EXPORT" ]; then
  # Forward bridge on, reverse write-back off — baked into the engine copy before the Nuitka compile so it is in native code.
  BE="$APP/Contents/Resources/engine/cratedeck"
  sed -i '' 's/^BRIDGE_EXPORT = .*/BRIDGE_EXPORT = True/' "$BE/features.py"
  grep -q '^BRIDGE_EXPORT = True$' "$BE/features.py" || { echo "could not enable the forward bridge in the engine copy"; exit 1; }
  grep -q '^BRIDGE_WRITEBACK = True$' "$BE/features.py" && { echo "refusing: reverse write-back must stay off in this build"; exit 1; }
  EDITION="$EDITION + forward Serato/rekordbox->CDJ-USB bridge ON (reverse write-back OFF)"
  echo "▸ forward Serato/rekordbox -> CDJ-USB bridge: ON (reverse write-back stays off)"
fi

if [ -z "$SKIP_COMPILE" ]; then
  echo "▸ compile the WHOLE engine to native machine code ($ARCH) with Nuitka and remove its readable source"
  # Every cratedeck module is translated to C by Nuitka and built into a
  # native .so, so the shipped engine carries no decompilable Python of the SpinList logic — it is as opaque as the
  # C++ plug-ins. Only two package markers stay as source: the empty cratedeck/__init__.py and cratedeck/__main__.py,
  # the 4-line `python -m cratedeck <port>` launcher stub (no product logic; `-m` needs a real code object to run).
  # Nuitka --module does NOT bundle dependencies: numpy / PIL / pyrekordbox / tinytag / sqlcipher3 stay in
  # site-packages and are imported at runtime exactly as before, so behaviour is unchanged.
  ENG="$APP/Contents/Resources/engine/cratedeck"
  # Nuitka is pure Python (a source->C translator) and drives clang using the interpreter it runs under, so build it
  # in a throwaway venv created BY the SAME python-build-standalone runtime the app embeds ($PYHOME) — that makes the
  # produced .so match the shipped CPython's ABI/arch. For Intel the venv/pip/compile all run under Rosetta ($RUN) so
  # the .so come out x86_64. We use the interpreter's own venv+pip (not uv: the uv binary is arm64-only and cannot run
  # under `arch -x86_64`; and the standalone interpreter itself is "externally managed", so we never install into it).
  NKVENV="$(mktemp -d)/nkvenv"
  $RUN "$PYHOME/bin/python3" -m venv "$NKVENV" >/dev/null 2>&1 || { echo "could not create the Nuitka build venv"; exit 1; }
  $RUN "$NKVENV/bin/python" -m pip install --quiet nuitka >/dev/null 2>&1 || { echo "could not install Nuitka"; exit 1; }
  NB="$(mktemp -d)"
  # every module, sub-packages included (cratedeck/prolink/, LINK EXPORT): each .so goes next to the .py it replaces
  while IFS= read -r f; do
    m="$(basename "$f" .py)"
    case "$m" in __init__|__main__) continue ;; esac   # keep the package markers (docstring-only __init__.py) / launcher stub as source
    # PYTHONPATH makes the (arch-matched) deps importable for Nuitka's analysis; </dev/null keeps it non-interactive.
    PYTHONPATH="$APP/Contents/Resources/site-packages" $RUN "$NKVENV/bin/python" -m nuitka --module "$f" \
        --output-dir="$NB" --remove-output --quiet </dev/null \
      || { echo "Nuitka failed to compile cratedeck/$m.py"; exit 1; }
    [ -f "$NB/$m.cpython-311-darwin.so" ] || { echo "Nuitka produced no .so for cratedeck/$m.py"; exit 1; }
    cp "$NB/$m.cpython-311-darwin.so" "$(dirname "$f")/$m.cpython-311-darwin.so"
    rm -f "$NB/$m.cpython-311-darwin.so" "$f"
  done < <(find "$ENG" -name '*.py' -not -path '*/__pycache__/*' | sort)
  rm -rf "$NB" "$(dirname "$NKVENV")"
  find "$ENG" -name '__pycache__' -type d -prune -exec rm -rf {} +
  # Belt and braces, in every sub-package too: nothing but the package markers and the launcher stub may remain as readable
  # Python, a package marker may hold nothing but its docstring, and every sub-package module must have its native .so.
  leftover="$(find "$ENG" -name '*.py' ! -name '__init__.py' ! -name '__main__.py' -print -quit)"
  [ -z "$leftover" ] && [ -f "$ENG/updater.cpython-311-darwin.so" ] || { echo "readable engine source survived (e.g. $leftover) or updater not compiled"; exit 1; }
  while IFS= read -r init; do
    "$PYHOME/bin/python3" - "$init" <<'PYI' || { echo "package marker $init holds code; compile it or move the code into a module"; exit 1; }
import ast, sys
body = ast.parse(open(sys.argv[1]).read()).body
sys.exit(0 if all(isinstance(n, ast.Expr) and isinstance(getattr(n, "value", None), ast.Constant) for n in body) else 1)
PYI
  done < <(find "$ENG" -name '__init__.py')
  [ -d "$ENG/prolink" ] && { [ -f "$ENG/prolink/service.cpython-311-darwin.so" ] || { echo "LINK EXPORT (prolink) not compiled"; exit 1; }; }
fi

echo "▸ slim (prune) + precompile"
rm -rf "$APP/Contents/Resources/site-packages/bin"
# Slim the bundle so Apple notarisation has far fewer files/bytes to scan.
# prune_app.sh removes build/test/doc cruft from site-packages AND the parts of the
# embedded CPython runtime the app never uses (pip, setuptools, Tcl/Tk, C headers,
# pydoc data), then strips + ad-hoc re-signs the native code. It keeps everything
# SpinList imports at runtime. The exact exclusion list lives in app_build/prune_app.sh.
# Must run BEFORE compileall (so .pyc are regenerated only for surviving modules) and
# BEFORE signing (the signing pass below re-signs the stripped binaries).
app_build/prune_app.sh "$APP"
# Only site-packages needs byte-compiling: the engine is native .so now (just two tiny source markers remain),
# so compiling the engine would merely add __init__/__main__ .pyc — skip it to keep the engine tree clean.
python3.11 -m compileall -q -j 0 "$APP/Contents/Resources/site-packages" 2>/dev/null || \
  "$PYHOME/bin/python3" -m compileall -q "$APP/Contents/Resources/site-packages" 2>/dev/null || true

echo "▸ smoke test the finished app ($ARCH${RUN:+, under Rosetta})"
export CRATEDECK_HOME="$(mktemp -d)" PYTHONHOME="$APP/Contents/Resources/python" PYTHONPATH="$APP/Contents/Resources/site-packages:$APP/Contents/Resources/engine" BOOTHPROOF_NO_REVEAL=1
PYBIN="$APP/Contents/Resources/python/bin/python3"
cd "$(mktemp -d)"            # run from a neutral folder so Python can only see the code INSIDE the app, never the source tree
$RUN "$PYBIN" - <<PY
import platform, sys
from cratedeck import edition, ed25519, updater, db, analyze, exporter, removal, server, crashlog, tempomap, beatgrid_ai, gridupgrade
from cratedeck.prolink import service as prolink_service     # LINK EXPORT sub-package imports from inside the app
want = "$ARCH"
assert platform.machine() == want, (platform.machine(), want)
for m in (edition, ed25519, updater, server, analyze):
    assert m.__file__.startswith("$APP"), ("loaded code from OUTSIDE the app", m.__file__)
if "$SKIP_COMPILE" == "":
    # Nuitka sets __file__/__spec__.origin cosmetically to the old .py path, so prove "native" by the loader instead.
    for m in (edition, ed25519, updater, server, analyze, exporter, removal, db, tempomap, prolink_service, beatgrid_ai, gridupgrade):
        assert type(m.__loader__).__name__ == "nuitka_module_loader", ("engine module not native-compiled: " + m.__name__)
s = edition.status()
assert s["free"] is True and s["limit"] is None, s
_h = beatgrid_ai.helper_path()        # 1.2.0: the Core ML beat-tracking helper sits next to the app binary and its model in Resources
assert _h and _h.startswith("$APP") and (__import__("pathlib").Path("$APP") / "Contents/Resources/SpinListBeats.mlpackage").is_dir(), ("beat-tracking helper not found in the app", _h)
_native = "$SKIP_COMPILE" == "" and type(updater.__loader__).__name__ == "nuitka_module_loader"
print("  imports OK; arch", platform.machine(), "; engine code:", "native (Nuitka)" if _native else "python")
PY
PORT=$(env -u PYTHONHOME -u PYTHONPATH /usr/bin/python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')
$RUN "$PYBIN" -c "from cratedeck import server; assert server.__file__.startswith('$APP'); server.main($PORT, open_browser=False)" >/dev/null 2>&1 &
SP=$!; sleep 4
H=$(curl -s "http://127.0.0.1:$PORT/api/health"); kill $SP 2>/dev/null || true; wait $SP 2>/dev/null || true
echo "$H" | grep -q '"ok": true' || { echo "SMOKE TEST FAILED: engine did not answer ($H)"; exit 1; }
echo "  engine answers: $H"
unset CRATEDECK_HOME PYTHONHOME PYTHONPATH
cd "$ROOT"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>$APPNAME</string>
  <key>CFBundleDisplayName</key><string>$APPNAME</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleExecutable</key><string>SpinList</string>
  <key>CFBundleIconFile</key><string>SpinListIcon2026</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.music</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>NSRemovableVolumesUsageDescription</key><string>SpinList reads and writes your DJ USB drives.</string>
  <key>NSDesktopFolderUsageDescription</key><string>SpinList reads music you add from your Desktop.</string>
  <key>NSDocumentsFolderUsageDescription</key><string>SpinList reads music you add from Documents.</string>
  <key>NSDownloadsFolderUsageDescription</key><string>SpinList reads music you add from Downloads.</string>
  <key>NSNetworkVolumesUsageDescription</key><string>SpinList reads music on network drives you choose.</string>
  <key>NSLocalNetworkUsageDescription</key><string>SpinList's LINK EXPORT lets CDJs on your network cable browse and load your library.</string>
  <key>NSAppleScriptEnabled</key><true/>
  <key>OSAScriptingDefinition</key><string>SpinList.sdef</string>
</dict></plist>
PLIST

cat > "$OUT/entitlements.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>com.apple.security.cs.disable-library-validation</key><true/>
  <key>com.apple.security.cs.allow-unsigned-executable-memory</key><true/>
</dict></plist>
PLIST

echo "▸ signing"
# Strip extended attributes before signing. Some build environments tag every file with com.apple.provenance (and tools can
# leave resource forks / Finder info); codesign --options runtime refuses to sign a file carrying "detritus" like that. The
# xattrs are not part of the product, so clearing them is safe and keeps the signed bundle clean for notarisation.
xattr -cr "$APP"
if [ -n "$SIGN_ID" ]; then
  find "$APP" \( -name '*.so' -o -name '*.dylib' -o -perm -u+x -type f \) -not -path '*/Contents/MacOS/*' -exec codesign --force --timestamp --options runtime --entitlements "$OUT/entitlements.plist" -s "$SIGN_ID" {} \; 2>/dev/null
  codesign --force --timestamp --options runtime --entitlements "$OUT/entitlements.plist" -s "$SIGN_ID" "$APP/Contents/MacOS/SpinListBeats"   # 1.2.0: the Core ML helper, signed like the shell (notarisation refuses an unsigned one)
  codesign --force --timestamp --options runtime --entitlements "$OUT/entitlements.plist" -s "$SIGN_ID" "$APP/Contents/MacOS/SpinList"
  codesign --force --timestamp --options runtime --entitlements "$OUT/entitlements.plist" -s "$SIGN_ID" "$APP"
  echo "  signed with: $SIGN_ID"
else
  codesign --force --deep -s - "$APP" >/dev/null 2>&1 && echo "  ad-hoc signed (this Mac only). Set SIGN_ID for distribution."
fi

echo "▸ DMG"
STAGE="$OUT/dmg"; mkdir -p "$STAGE"; cp -R "$APP" "$STAGE/"; ln -s /Applications "$STAGE/Applications"
DMG="$OUT/SpinList-$VERSION-$LABEL.dmg"
hdiutil create -volname "$APPNAME $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
rm -rf "$STAGE"
( cd "$OUT" && shasum -a 256 "$(basename "$DMG")" > "$(basename "$DMG").sha256" )
du -sh "$APP" "$DMG"
echo "done: $DMG"
echo "edition: $EDITION"
