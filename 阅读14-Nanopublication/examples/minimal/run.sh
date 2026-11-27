#!/usr/bin/env bash
# Minimal invocation of paper-nanopubs on the synthetic fixture paper.
# Outputs are illustrative: this is a smoke test, not a formal case result.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL="$(cd "$HERE/../.." && pwd)"
OUT="${1:-$HERE/out}"

python3 "$SKILL/scripts/nanopub.py" probe
python3 "$SKILL/scripts/nanopub.py" contract --input "$HERE/case.json"
python3 "$SKILL/scripts/nanopub.py" run --input "$HERE/case.json" --out "$OUT" \
    --now 2026-01-01T00:00:00+00:00
python3 "$SKILL/scripts/nanopub.py" verify --result "$OUT/result.json" \
    --input "$HERE/case.json" --out "$OUT"
echo
echo "wrote: $OUT"
ls -1 "$OUT"