#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

WITH_DATA=0
for arg in "$@"; do
  case "$arg" in
    --with-data) WITH_DATA=1 ;;
    -h|--help)
      echo "Usage: scripts/package_release.sh [--with-data]"
      echo "Default package excludes personal corpus and databases."
      echo "--with-data includes reports/raw_articles/metadata search artifacts for personal transfer."
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

mkdir -p dist
STAMP="$(date '+%Y%m%d-%H%M%S')"
NAME="wechat-favorites-kb-skill-${STAMP}"
OUT="dist/${NAME}.tar.gz"

BASE_ITEMS=(
  README.md
  AGENTS.md
  requirements.txt
  scripts
  docs
  skills
  tools/graphify
  tools/wx-favorites-report
)

DATA_ITEMS=()
if [[ "$WITH_DATA" -eq 1 ]]; then
  DATA_ITEMS=(
    reports
    raw_articles
    metadata/fulltext_fetch_status.json
    metadata/fulltext_fetch_report.json
    metadata/fulltext_search.sqlite
    metadata/fulltext_search_index_report.json
  )
fi

TAR_ARGS=(
  --exclude='.venv'
  --exclude='__pycache__'
  --exclude='.DS_Store'
  --exclude='logs'
  --exclude='dist'
  --exclude='raw'
  --exclude='*.pyc'
  --exclude='*.db'
  --exclude='*.db-*'
  --exclude='all_keys.json'
  --exclude='.env'
  --exclude='.env.*'
  --exclude='tools/wx-favorites-report/.git'
  --exclude='tools/graphify/.git'
  -czf "$OUT"
)

if [[ "$WITH_DATA" -eq 1 ]]; then
  tar "${TAR_ARGS[@]}" "${BASE_ITEMS[@]}" "${DATA_ITEMS[@]}"
else
  tar "${TAR_ARGS[@]}" "${BASE_ITEMS[@]}"
fi

echo "$OUT"
if [[ "$WITH_DATA" -eq 1 ]]; then
  echo "Personal-data package created. Do not share it publicly."
else
  echo "Code package created. It excludes raw databases, keys, logs, and personal corpus."
fi
