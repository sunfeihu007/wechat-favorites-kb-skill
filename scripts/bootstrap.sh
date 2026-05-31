#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if [[ ! -x ".venv/bin/python" ]]; then
  "$PYTHON_BIN" -m venv .venv
fi

".venv/bin/python" -m pip install --upgrade pip
".venv/bin/python" -m pip install -r requirements.txt

echo "Bootstrap complete."
echo "Python: $ROOT_DIR/.venv/bin/python"
echo "Next:"
echo "  scripts/wxfav doctor"
echo "  scripts/wxfav refresh-source --decrypt-current"
echo "  scripts/wxfav sync --recent-days 3 --limit 5 --dry-run"
