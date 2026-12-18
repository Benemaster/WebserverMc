#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [[ ! -f wsgi.py || ! -f requirements.txt || ! -f data/server_editions.json ]]; then
  echo "ERROR: Required project files are missing. Run this script from the project root." >&2
  exit 1
fi

if [[ ! -x .venv/bin/python ]]; then
  echo "Creating a Linux Python environment..."
  python3 -m venv .venv
fi

echo "Installing or updating website requirements..."
.venv/bin/python -m pip install -r requirements.txt

echo "Starting website at http://127.0.0.1:8000"
exec .venv/bin/python -m waitress --listen=127.0.0.1:8000 wsgi:app
