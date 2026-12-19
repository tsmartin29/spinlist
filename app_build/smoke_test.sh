#!/bin/bash
# Smoke-test a FINISHED SpinList.app (or a DMG): proves the app runs from its own embedded Python, on the chip it claims, with the
# engine compiled, and that the engine answers. Usage: app_build/smoke_test.sh /path/SpinList.app|/path/file.dmg [arm64|x86_64]
# The arch is detected from the app if not given. Intel apps run under Rosetta on Apple Silicon.
set -e
SRC="$1"; [ -n "$SRC" ] || { echo "usage: $0 App-or-DMG [arm64|x86_64]"; exit 2; }
MNT=""
if [[ "$SRC" == *.dmg ]]; then MNT="$(mktemp -d)"; hdiutil attach -readonly -nobrowse -mountpoint "$MNT" "$SRC" >/dev/null; APP="$MNT/SpinList.app"; trap 'hdiutil detach "$MNT" >/dev/null 2>&1 || true' EXIT; else APP="$SRC"; fi
R="$APP/Contents/Resources"; PYBIN="$R/python/bin/python3"
[ -x "$PYBIN" ] || { echo "FAIL: no embedded python in $APP"; exit 1; }
ARCH="${2:-}"; if [ -z "$ARCH" ]; then file "$PYBIN" | grep -q x86_64 && ARCH=x86_64 || ARCH=arm64; fi
RUN=""; [ "$ARCH" = x86_64 ] && [ "$(uname -m)" = arm64 ] && RUN="arch -x86_64"
export CRATEDECK_HOME="$(mktemp -d)" PYTHONHOME="$R/python" PYTHONPATH="$R/site-packages:$R/engine" BOOTHPROOF_NO_REVEAL=1
cd "$(mktemp -d)"
echo "smoke test: $(basename "$SRC") as $ARCH"
file "$APP/Contents/MacOS/SpinList" | grep -q "$ARCH" || { echo "FAIL: the app shell is not $ARCH"; exit 1; }
$RUN "$PYBIN" - <<PY
import platform
from cratedeck import edition, ed25519, updater, db, analyze, exporter, removal, server, crashlog
assert platform.machine() == "$ARCH", (platform.machine(), "$ARCH")
for m in (edition, ed25519, updater, server, analyze, removal, crashlog):
    assert m.__file__.startswith("$APP") or "$MNT" and m.__file__.startswith("$MNT"), ("code loaded from OUTSIDE the app", m.__file__)
assert edition.status()["free"] is True and edition.status()["limit"] is None
assert hasattr(removal, "remove") and hasattr(analyze, "analyze_many") and hasattr(updater, "check")
print("  imports OK, arch", platform.machine(), ", delete/parallel-analysis/updater present")
PY
PORT=$(env -u PYTHONHOME -u PYTHONPATH /usr/bin/python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')
$RUN "$PYBIN" -c "from cratedeck import server; server.main($PORT, open_browser=False)" >/dev/null 2>&1 &
SP=$!; for i in 1 2 3 4 5 6 7 8; do sleep 1; H=$(curl -s "http://127.0.0.1:$PORT/api/health" || true); [ -n "$H" ] && break; done
L=$(curl -s "http://127.0.0.1:$PORT/api/library" | head -c 60); kill $SP 2>/dev/null || true; wait $SP 2>/dev/null || true
echo "$H" | grep -q '"ok": true' || { echo "FAIL: engine did not answer ($H)"; exit 1; }
echo "  engine answers: $H"; echo "  library endpoint: $L..."; echo "PASS"
