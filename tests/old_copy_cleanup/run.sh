#!/bin/bash
# Tests SpinList's launch-time old-copy cleanup (app_build/main.swift oldCopies) on a scratch tree. Never touches real folders.
set -e; cd "$(dirname "$0")"; W=$(mktemp -d)
{ echo "import Foundation"; awk '/^let spinlistBundleID/,/^func cleanUpOldCopies/' ../../app_build/main.swift | sed '$d'; } > "$W/lib.swift"
cp test_main.swift "$W/main.swift"; swiftc -O "$W/lib.swift" "$W/main.swift" -o "$W/t"
OUT=$("$W/t" "$W/tree"); echo "$OUT"; rm -rf -- "$W"; ! echo "$OUT" | grep -q FAIL
