#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKILL_SRC="$ROOT_DIR/skills/wechat-favorites-kb/SKILL.md"
SKILL_DIR="$ROOT_DIR/skills/wechat-favorites-kb"
BUILD_DIR="$ROOT_DIR/.agent-skill-build/wechat-favorites-kb"
TARGET_ROOT="${WECHAT_FAVORITES_KB_ROOT:-$ROOT_DIR}"

INSTALL_HERMES=1
INSTALL_OPENCLAW=1

while [[ $# -gt 0 ]]; do
  arg="$1"
  case "$arg" in
    --hermes-only)
      INSTALL_OPENCLAW=0
      shift
      ;;
    --openclaw-only)
      INSTALL_HERMES=0
      shift
      ;;
    --root)
      if [[ $# -lt 2 ]]; then
        echo "--root requires a path" >&2
        exit 2
      fi
      TARGET_ROOT="$2"
      shift 2
      ;;
    -h|--help)
      echo "Usage: scripts/install_agent_skill.sh [--root /path/to/kb] [--hermes-only|--openclaw-only]"
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR"
python3 - "$TARGET_ROOT" "$SKILL_SRC" "$BUILD_DIR/SKILL.md" <<'PY'
from pathlib import Path
import sys

root = sys.argv[1]
src = Path(sys.argv[2])
dst = Path(sys.argv[3])
text = src.read_text(encoding="utf-8")
text = text.replace("__WECHAT_FAVORITES_KB_ROOT__", root)
dst.write_text(text, encoding="utf-8")
PY

if [[ -d "$SKILL_DIR/references" ]]; then
  cp -R "$SKILL_DIR/references" "$BUILD_DIR/references"
fi

if [[ "$INSTALL_HERMES" -eq 1 ]]; then
  if command -v hermes >/dev/null 2>&1 || [[ -d "$HOME/.hermes" ]]; then
    rm -rf "$HOME/.hermes/skills/wechat-favorites-kb"
    mkdir -p "$HOME/.hermes/skills"
    cp -R "$BUILD_DIR" "$HOME/.hermes/skills/wechat-favorites-kb"
    echo "Installed Hermes skill: $HOME/.hermes/skills/wechat-favorites-kb"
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

echo "Skill KB root: $TARGET_ROOT"
echo "Done."
