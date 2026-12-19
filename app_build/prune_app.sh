#!/bin/bash
# prune_app.sh — slim a finished SpinList.app so Apple notarisation has far fewer
# files/bytes to scan, WITHOUT removing anything SpinList imports or loads at runtime.
#
#   app_build/prune_app.sh /path/to/SpinList.app
#
# Called by app_build/build_release.sh after the runtime + libraries are staged and
# BEFORE compileall/signing, so every build is slim and the result is still signable.
#
# What SpinList actually imports (verified from cratedeck/ source, 2026-10-06):
#   numpy  PIL  pyrekordbox  tinytag  sqlcipher3  + the Python stdlib.
#   pyrekordbox pulls in sqlalchemy, construct, dateutil, bidict, packaging, psutil, six.
# None of those packages are removed — only build-/test-/doc-only cruft inside them,
# plus parts of the embedded CPython runtime the app never uses (pip, setuptools,
# Tcl/Tk, C headers, pydoc data). When unsure, it is kept.
set -e
APP="${1:?usage: prune_app.sh /path/to/SpinList.app}"
RES="$APP/Contents/Resources"
PY="$RES/python"
SP="$RES/site-packages"
[ -d "$RES" ] || { echo "prune: $RES not found (is this a SpinList.app?)"; exit 1; }

rmrf() { [ -e "$1" ] && rm -rf "$1"; return 0; }

echo "  prune: developer backup files (never ship source backups)"
# Dated .bak / *_before_* backups live next to source files in this repo (keep-dated-bak-before-overwrite).
# They must never ship — they can contain old plain-text source (e.g. the licence code). Nuitka already removes
# the live *.py, but backups are not *.py so they survive the rsync; sweep every one out of the whole bundle.
find "$APP" -type f \( -name '*.bak' -o -name '*.bak-*' -o -name '*_before_*' \
      -o -name '*.2025-*' -o -name '*.2026-*' -o -name '*.2027-*' \) -delete 2>/dev/null || true

echo "  prune: embedded CPython runtime"
# 1. pip + setuptools: the app never installs packages at runtime.
rmrf "$PY/lib/python3.11/site-packages/pip"
rmrf "$PY/lib/python3.11/site-packages/setuptools"
rmrf "$PY/lib/python3.11/site-packages/_distutils_hack"
rmrf "$PY/lib/python3.11/site-packages/pkg_resources"
rm -rf "$PY"/lib/python3.11/site-packages/pip-*.dist-info 2>/dev/null || true
rm -rf "$PY"/lib/python3.11/site-packages/setuptools-*.dist-info 2>/dev/null || true
rm -f  "$PY"/lib/python3.11/site-packages/distutils-precedence.pth 2>/dev/null || true
rm -f  "$PY"/lib/python3.11/site-packages/README.txt 2>/dev/null || true
# 2. Tcl/Tk shared libraries: no Tk GUI (tkinter is already excluded from the runtime).
rmrf "$PY/lib/libtcl9.0.dylib"
rmrf "$PY/lib/libtcl9tk9.0.dylib"
rmrf "$PY/lib/pkgconfig"
rm -f "$PY"/lib/libtk*.dylib 2>/dev/null || true
# 3. C headers / build artefacts — only needed to COMPILE against Python, never at runtime.
rmrf "$PY/include"
rmrf "$PY/lib/python3.11/config-3.11-darwin"
rmrf "$PY/BUILD"
# 4. Help/doc data and deprecated build-only stdlib.
rmrf "$PY/lib/python3.11/pydoc_data"
rmrf "$PY/lib/python3.11/distutils"
rmrf "$PY/lib/python3.11/lib2to3"
rmrf "$PY/lib/python3.11/ensurepip"
# 5. Dev launcher scripts in bin/ (keep python3.11 and the python/python3 symlinks).
for f in pip pip3 pip3.11 idle3 idle3.11 2to3 2to3-3.11 pydoc3 pydoc3.11 \
         python3.11-config python3-config; do
  rm -f "$PY/bin/$f" 2>/dev/null || true
done

echo "  prune: site-packages build/test/doc cruft"
# 6. numpy build-only subpackages (verified not imported by `import numpy`).
rmrf "$SP/numpy/distutils"
rmrf "$SP/numpy/f2py"
rmrf "$SP/numpy/_pyinstaller"
rmrf "$SP/numpy/doc"
rmrf "$SP/numpy/testing/tests"
rm -f "$SP/numpy/conftest.py" 2>/dev/null || true
# 7. Package-wide cruft across every site-package:
#    - test suites, __pycache__, *.dist-info / *.egg-info
#    - type stubs (*.pyi) and Cython/C headers (*.pxd, *.h) + bundled include/ dirs
#    - bundled docs/examples
find "$SP" \( -type d \( -name tests -o -name test -o -name '*.dist-info' \
      -o -name '*.egg-info' -o -name '__pycache__' -o -name include \) \) \
      -prune -exec rm -rf {} + 2>/dev/null || true
find "$SP" \( -name '*.pyi' -o -name '*.pxd' -o -name '*.pxi' -o -name '*.h' \
      -o -name '*.c' -o -name '*.pyx' \) -type f -delete 2>/dev/null || true

echo "  prune: strip debug symbols from native code"
# 8. Strip local/debug symbols from .so/.dylib (safe: keeps exported symbols, ~10 MB).
#    Stripping invalidates each binary's existing (python-build-standalone) signature,
#    so re-sign it ad-hoc immediately: that keeps the runtime runnable for the build's
#    smoke test, which runs after this step but before the real Developer ID signing.
#    build_release.sh's later signing pass (--force) overwrites these ad-hoc signatures.
while IFS= read -r -d '' bin; do
  strip -x -S "$bin" 2>/dev/null || true
  codesign --force -s - "$bin" 2>/dev/null || true
done < <(find "$RES" \( -name '*.so' -o -name '*.dylib' \) -type f -print0 2>/dev/null)

echo "  prune: done"
