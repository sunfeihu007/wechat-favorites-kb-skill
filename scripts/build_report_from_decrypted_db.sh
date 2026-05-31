#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 /path/to/favorite_decrypted.db [output_dir]" >&2
  exit 2
fi

DB_PATH="$1"
OUT_DIR="${2:-reports}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WX_REPORT_DIR="${WX_FAVORITES_REPORT_DIR:-$ROOT_DIR/tools/wx-favorites-report}"

if [[ ! -f "$DB_PATH" ]]; then
  echo "Decrypted database not found: $DB_PATH" >&2
  exit 1
fi

if [[ ! -f "$WX_REPORT_DIR/scripts/parse_favorites.py" ]]; then
  echo "wx-favorites-report not found at: $WX_REPORT_DIR" >&2
  echo "Clone it with: git clone https://github.com/zhuyansen/wx-favorites-report.git tools/wx-favorites-report" >&2
  exit 1
fi

mkdir -p "$ROOT_DIR/$OUT_DIR" "$ROOT_DIR/wiki"

python3 "$WX_REPORT_DIR/scripts/parse_favorites.py" \
  --input "$DB_PATH" \
  --output "$ROOT_DIR/$OUT_DIR/data.json"

python3 "$WX_REPORT_DIR/scripts/generate_report.py" \
  --input "$ROOT_DIR/$OUT_DIR/data.json" \
  --output "$ROOT_DIR/$OUT_DIR/report.html"

python3 "$ROOT_DIR/scripts/build_wiki_from_report_data.py" \
  --input "$ROOT_DIR/$OUT_DIR/data.json" \
  --output "$ROOT_DIR/wiki"

echo "Done:"
echo "  $ROOT_DIR/$OUT_DIR/data.json"
echo "  $ROOT_DIR/$OUT_DIR/report.html"
echo "  $ROOT_DIR/wiki"
