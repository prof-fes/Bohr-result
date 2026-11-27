#!/usr/bin/env bash
# Minimal invocation. Run from this directory; writes into ./out
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$HERE/../../scripts/parse_documents.py" run \
    --input "$HERE/case.json" \
    --task  "$HERE/task.md" \
    --out   "$HERE/out"
