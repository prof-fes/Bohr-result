#!/bin/sh
# Minimal invocation, from the skill root.
#
#   sh examples/minimal/run.sh
#
# Builds the example paper, runs the skill on it, and prints the summary.
# No network, no third-party packages.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
SKILL=$(cd "$HERE/../.." && pwd)

python3 "$HERE/make_fixture.py"
python3 "$SKILL/scripts/notes_builder.py" run \
    --input "$HERE/case.json" \
    --task "$HERE/task.md" \
    --out "$HERE/out"
python3 - "$HERE/out/result.json" <<'PY'
import json, sys
r = json.load(open(sys.argv[1], encoding="utf-8"))
print("case_id      :", r["case_id"])
print("status       :", r["status"], r["status_reasons"])
print("sections     :", len(r["sections"]))
print("anchors      :", r["verification"]["anchor_total"],
      "ok", r["verification"]["anchor_ok"],
      "precision", r["verification"]["anchor_precision"])
print("card status  :", {k: v["status"] for k, v in r["paper_card"]["fields"].items()})
print("missing      :", r["output_contract"]["missing"])
PY
