#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKILL_SRC="$ROOT_DIR/skills/wechat-favorites-kb/SKILL.md"
BUILD_DIR="$ROOT_DIR/.agent-skill-build/wechat-favorites-kb"

INSTALL_HERMES=1
INSTALL_OPENCLAW=1

for arg in "$@"; do
  case "$arg" in
    --hermes-only)
      INSTALL_OPENCLAW=0
      ;;
    --openclaw-only)
      INSTALL_HERMES=0
      ;;
    -h|--help)
      echo "Usage: scripts/install_agent_skill.sh [--hermes-only|--openclaw-only]"
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

mkdir -p "$BUILD_DIR"
python3 - "$ROOT_DIR" "$SKILL_SRC" "$BUILD_DIR/SKILL.md" <<'PY'
from pathlib import Path
import sys

root = sys.argv[1]
src = Path(sys.argv[2])
dst = Path(sys.argv[3])
text = src.read_text(encoding="utf-8")
text = text.replace("__WECHAT_FAVORITES_KB_ROOT__", root)
dst.write_text(text, encoding="utf-8")
PY

if [[ "$INSTALL_HERMES" -eq 1 ]]; then
  if command -v hermes >/dev/null 2>&1; then
    mkdir -p "$HOME/.hermes/skills/wechat-favorites-kb"
    cp "$BUILD_DIR/SKILL.md" "$HOME/.hermes/skills/wechat-favorites-kb/SKILL.md"
    echo "Installed Hermes skill: $HOME/.hermes/skills/wechat-favorites-kb/SKILL.md"
  else
    echo "Hermes CLI not found, skipped Hermes skill install."
  fi
fi

if [[ "$INSTALL_OPENCLAW" -eq 1 ]]; then
  if command -v openclaw >/dev/null 2>&1; then
    openclaw skills install "$BUILD_DIR" --as wechat-favorites-kb --global --force
  else
    echo "OpenClaw CLI not found, skipped OpenClaw skill install."
  fi
fi

echo "Done."
