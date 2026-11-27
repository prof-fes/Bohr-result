#!/usr/bin/env bash
# Minimal example: run the skill on this directory and print what changed.
# Requires Python 3.8+ only.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL="$(cd "$HERE/../.." && pwd)"
OUT="${1:-/tmp/citefix-minimal}"

python3 "$SKILL/scripts/citefix.py" run --input "$HERE" --out "$OUT"
python3 "$SKILL/scripts/citefix.py" verify --result "$OUT/result.json"

echo
echo "--- marker changes (before -> after) ---"
python3 - "$OUT" <<'PY'
import json, sys
d = json.load(open(sys.argv[1] + "/result.json", encoding="utf-8"))
for row in d["citation_map"]:
    if row["raw"] != row["rewritten"]:
        print("  %-24s -> %-8s  %s" % (row["raw"], row["rewritten"],
                                       ", ".join(r["title"][:40] for r in row["records"])))
print("\n--- reference list ---")
print(d["reference_list_text"])
PY
