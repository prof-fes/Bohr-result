#!/usr/bin/env bash
# 最小示例：写章节并复核（示意输出，不是正式案例结果）
set -euo pipefail

SKILL="${SKILL:-$(cd "$(dirname "$0")/../.." && pwd)}"
CASE="${1:-$SKILL/examples/minimal/case.json}"
OUT="${2:-/tmp/paper-methods-example}"

python3 "$SKILL/scripts/methforge.py" probe
python3 "$SKILL/scripts/methforge.py" run --input "$CASE" --out "$OUT"
python3 "$SKILL/scripts/methforge.py" verify --result "$OUT/result.json" --input "$CASE"
echo "written: $OUT"
