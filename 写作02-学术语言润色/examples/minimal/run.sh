#!/usr/bin/env bash
# Minimal example: one input, one run, one verification.
#
#   bash examples/minimal/run.sh [OUT_DIR]
#
# Exits 0 on success. Nothing here is installed, downloaded or generated except
# the output directory.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL="$(cd "$HERE/../.." && pwd)"
OUT="${1:-/tmp/paper-polish-example}"

echo "== 0. what can this machine read? =="
python3 "$SKILL/scripts/paperpolish.py" probe

echo
echo "== 1. what does the case ask for? (nothing is changed) =="
python3 "$SKILL/scripts/paperpolish.py" contract --input "$HERE/case.json"

echo
echo "== 2. polish =="
python3 "$SKILL/scripts/paperpolish.py" run \
    --input "$HERE/case.json" \
    --out "$OUT" \
    --draft "$HERE/draft.json"

echo
echo "== 3. re-check the run from disk =="
python3 "$SKILL/scripts/paperpolish.py" verify \
    --result "$OUT/result.json" \
    --input "$HERE/case.json"

echo
echo "== 4. the review memo =="
echo "   $OUT/report.md"
sed -n '1,40p' "$OUT/report.md" || cat "$OUT/report.md"
