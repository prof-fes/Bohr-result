#!/usr/bin/env bash
# Minimal run of paper-intro.  Usage: bash run.sh [OUT_DIR]
set -eu

SKILL="${SKILL:-$(cd "$(dirname "$0")/../.." && pwd)}"
CASE="${CASE:-$(cd "$(dirname "$0")" && pwd)/case.json}"
OUT="${1:-/tmp/paper-intro-example}"

echo "skill : $SKILL"
echo "case  : $CASE"
echo "out   : $OUT"
echo

python3 "$SKILL/scripts/introforge.py" probe
python3 "$SKILL/scripts/introforge.py" contract --input "$CASE"
python3 "$SKILL/scripts/introforge.py" run      --input "$CASE" --out "$OUT"
python3 "$SKILL/scripts/introforge.py" verify   --result "$OUT/result.json" --input "$CASE"
echo
echo "written:"
ls -1 "$OUT"
