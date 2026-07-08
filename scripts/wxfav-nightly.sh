#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

ENV_FILE="$ROOT_DIR/.env.llm"
if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
fi

mkdir -p logs metadata/sync_runs

STAMP="$(date '+%Y%m%d-%H%M%S')"
RUN_JSON="metadata/sync_runs/${STAMP}.json"
LATEST_JSON="metadata/sync_runs/latest.json"
RECENT_DAYS="${WXFAV_RECENT_DAYS:-14}"
WORKERS="${WXFAV_WORKERS:-4}"
SLEEP_SECONDS="${WXFAV_SLEEP:-0.15}"
JITTER_SECONDS="${WXFAV_JITTER:-0.05}"
COMPILE_KB="${WXFAV_COMPILE_KB:-1}"
BACKFILL_IMAGES="${WXFAV_BACKFILL_IMAGES:-1}"
IMAGE_WORKERS="${WXFAV_IMAGE_WORKERS:-4}"
EXTRACT_LLM="${WXFAV_EXTRACT_LLM:-0}"
LLM_WORKERS="${WXFAV_LLM_WORKERS:-3}"
BACKFILL_IMAGES_RAN=0
LLM_EXTRACT_RAN=0

{
  echo "=== wxfav nightly start: $(date '+%Y-%m-%d %H:%M:%S') ==="
  scripts/wxfav doctor
  scripts/wxfav refresh-source --decrypt-current
  scripts/wxfav sync \
    --recent-days "$RECENT_DAYS" \
    --workers "$WORKERS" \
    --sleep "$SLEEP_SECONDS" \
    --jitter "$JITTER_SECONDS"
  if [ "$BACKFILL_IMAGES" = "1" ]; then
    scripts/wxfav image-backfill \
      --recent-days "$RECENT_DAYS" \
      --workers "$IMAGE_WORKERS"
    BACKFILL_IMAGES_RAN=1
    scripts/wxfav index
  fi
  if [ "$EXTRACT_LLM" = "1" ]; then
    scripts/wxfav extract-llm \
      --recent-days "$RECENT_DAYS" \
      --workers "$LLM_WORKERS"
    scripts/wxfav build-entity-registry
    LLM_EXTRACT_RAN=1
  fi
  if [ "$COMPILE_KB" = "1" ]; then
    if [ "$BACKFILL_IMAGES_RAN" = "1" ] || [ "$LLM_EXTRACT_RAN" = "1" ]; then
      scripts/wxfav compile-kb --full
    else
      scripts/wxfav compile-kb
    fi
  fi
  scripts/wxfav status --json | tee "$RUN_JSON" > "$LATEST_JSON"
  echo "=== wxfav nightly done: $(date '+%Y-%m-%d %H:%M:%S') ==="
} 2>&1 | tee -a "logs/wxfav-nightly.log"
