#!/usr/bin/env bash
# Minimal end-to-end run of the skill on the bundled synthetic fixture.
#
#   ./run.sh            # uses /app/output as the output directory
#   ./run.sh ./out      # any other output directory
#
# The fixture is synthetic: it is not a paper and reports no experiment. The
# translation written in step 2 is an illustration of the file format, not an
# example of graded output quality.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL="$(cd "$HERE/../.." && pwd)"
OUT="${1:-/app/output}"

python3 "$SKILL/scripts/translate.py" probe
python3 "$SKILL/scripts/translate.py" prepare \
  --input "$HERE/case.json" --out "$OUT" --accept-terms --force

# 2. translate work/batches/*.json -> work/translations/*.json
#    (see README.md for the exact payload and the answer file shape)
python3 "$SKILL/scripts/translate.py" next --out "$OUT" --path-only

# 3. after the translation files exist
python3 "$SKILL/scripts/translate.py" ingest   --out "$OUT"
python3 "$SKILL/scripts/translate.py" assemble --out "$OUT"
echo "artifacts in $OUT: result.json bilingual.md bilingual.csv glossary.csv" \
     "qa_report.md review_queue.csv"
