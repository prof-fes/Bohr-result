#!/bin/sh
# Minimal invocation of paper-kg. Run from anywhere; paths are relative to this file.
#
#   sh examples/minimal/run.sh [OUT_DIR]
#
# Default OUT_DIR is ./example-output next to this script.
set -e

HERE=$(cd "$(dirname "$0")" && pwd)
SKILL=$(cd "$HERE/../.." && pwd)
OUT=${1:-"$HERE/example-output"}

echo "skill:  $SKILL"
echo "case:   $HERE/case.json"
echo "output: $OUT"
echo

python3 "$SKILL/scripts/paperkg.py" probe
echo
python3 "$SKILL/scripts/paperkg.py" contract --input "$HERE/case.json"
echo
python3 "$SKILL/scripts/paperkg.py" run --input "$HERE/case.json" --out "$OUT"
echo
echo "files written:"
ls -1 "$OUT"
echo
echo "ask something the case did not declare:"
python3 "$SKILL/scripts/paperkg.py" query --result "$OUT/result.json" \
    --query "What BLEU values are reported for SparseFormer on WMT 2014 English-to-German?"
