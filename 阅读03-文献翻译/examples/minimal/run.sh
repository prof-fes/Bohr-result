#!/usr/bin/env bash
# Minimal run of paper-translate on the bundled fixture.
#
#   bash run.sh /tmp/pt-example
#
# Paths are relative to this directory so the example works from anywhere.
# The output is an ILLUSTRATIVE example, not a formal case result.

set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
SKILL="${SKILL:-$(cd "$HERE/../.." && pwd)}"
OUT="${1:-/tmp/pt-example}"
TP="python3 $SKILL/scripts/translate_paper.py"

rm -rf "$OUT"
mkdir -p "$OUT"

# 1. read the case, segment the paper, build the glossary, plan the batches
$TP prepare --input "$HERE/case.json" --out "$OUT"

# 2. translate batch-001 by hand (a real run writes this file per batch)
mkdir -p "$OUT/work/translations"
cp "$HERE/example_output/work/translations/batch-001.json" "$OUT/work/translations/"

# 3. merge, repair terms left in English, rebuild, verify
$TP apply    --out "$OUT" --repair --no-docx
$TP verify   --out "$OUT"

echo
echo "written to $OUT:"
ls -1 "$OUT"
