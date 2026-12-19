#!/bin/bash
# Try SpinList in Spanish (or English) without touching your real library.
#   tools/dev_spanish.sh            demo: a throwaway library with 7 made-up songs, fake drives, opens in your browser in Spanish
#   tools/dev_spanish.sh en         the same demo in English
#   tools/dev_spanish.sh empty      the real engine on an EMPTY throwaway library (port 8799), Spanish
# The demo and the empty library live in a temp folder and are removed when you press Ctrl+C. Your own library
# (~/Library/Application Support/BoothProof) is never opened. In the app: Preferences > Language switches it any time.
cd "$(dirname "$0")/.."
LANG_CODE=es; MODE=demo
case "$1" in en) LANG_CODE=en;; empty) MODE=empty;; esac
HOME_DIR=$(mktemp -d /tmp/sl_demo_home.XXXXXX)
cleanup() { case "$HOME_DIR" in /tmp/sl_demo_home.*) [ -d "$HOME_DIR" ] && rm -rf "$HOME_DIR";; esac; kill 0 2>/dev/null; }
trap cleanup EXIT
if [ "$MODE" = demo ]; then
  .venv/bin/python tests/i18n_server.py "$PWD" "$HOME_DIR" --seed > "$HOME_DIR/port.txt" &
  for i in $(seq 1 40); do grep -q PORT "$HOME_DIR/port.txt" 2>/dev/null && break; sleep 0.25; done
  PORT=$(awk '/PORT/ {print $2}' "$HOME_DIR/port.txt")
  open "http://127.0.0.1:$PORT/?lang=$LANG_CODE"; wait
else
  PORT=8799
  CRATEDECK_HOME="$HOME_DIR/home" CRATEDECK_NO_BROWSER=1 .venv/bin/python -m cratedeck $PORT &
  sleep 3; open "http://127.0.0.1:$PORT/?lang=es"; wait
fi
