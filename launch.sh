#!/usr/bin/env bash
# One-command launcher for the desktop app. Installs what's missing, builds the interface once, then opens the window.
# Required packages must install. OCR is optional: if it cannot install on this Python, the app still runs.
set -euo pipefail
cd "$(dirname "$0")"
say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mNote:\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null \
  || die "Python 3.11 or newer is required (https://www.python.org/downloads/)."
mkdir -p backend/data
VENV=backend/.venv
if [[ ! -x "$VENV/bin/python" ]]; then
  say "Creating Python environment (first run only)…"
  python3 -m venv "$VENV"
fi

# Install markers: changing the name forces a fresh install (used after dependency changes).
if [[ ! -f "$VENV/deps-v2.ok" ]]; then
  say "Installing required packages…"
  "$VENV/bin/python" -m pip install -q --upgrade pip
  "$VENV/bin/python" -m pip install -q -r backend/requirements.txt \
    || die "Package install failed. Read the messages above; they name the package that could not be installed."
  touch "$VENV/deps-v2.ok"
fi
if [[ ! -f "$VENV/ocr-v1.ok" ]]; then
  say "Installing optional OCR for scanned PDFs and images…"
  if "$VENV/bin/python" -m pip install -q -r backend/requirements-ocr.txt; then
    touch "$VENV/ocr-v1.ok"
  else
    warn "OCR could not be installed on this Python version. The app will run; scanned files are flagged for review instead."
    touch "$VENV/ocr-v1.ok"
  fi
fi

if [[ ! -f frontend/dist/index.html ]] || [[ -n "$(find frontend/src -newer frontend/dist/index.html -print -quit)" ]]; then
  command -v npm >/dev/null || die "Node.js 20 or newer is required once, to build the interface (https://nodejs.org)."
  say "Building the interface (first run takes a minute)…"
  (cd frontend && { [[ -d node_modules ]] || npm ci --no-audit --no-fund; } && npm run build --silent)
fi
say "Opening Client Intelligence Platform…"
exec "$VENV/bin/python" backend/desktop.py
