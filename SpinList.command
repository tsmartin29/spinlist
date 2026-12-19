#!/bin/bash
# Double-click to launch SpinList. First run creates a private Python environment (needs internet once).
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "First-time setup…"
  PY=$(command -v python3.12 || command -v python3.11 || command -v python3.10 || command -v python3)
  if command -v uv >/dev/null 2>&1; then uv venv --python 3.11 .venv && uv pip install -r requirements.txt --python .venv/bin/python
  else "$PY" -m venv .venv && .venv/bin/pip install -q -r requirements.txt; fi
fi
command -v ffmpeg >/dev/null 2>&1 || echo "NOTE: install ffmpeg (brew install ffmpeg) for analysis and previews."
exec .venv/bin/python -m cratedeck
