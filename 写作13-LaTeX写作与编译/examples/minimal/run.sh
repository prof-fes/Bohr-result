#!/usr/bin/env bash
# Minimal invocation. $SKILL is where the evaluator installs this skill.
#
#   SKILL=/skills/weekly-skill
#   OUT=/app/output
#   bash run.sh
set -u
SKILL="${SKILL:-/skills/weekly-skill}"
OUT="${OUT:-/app/output}"
CASE_DIR="$(cd "$(dirname "$0")" && pwd)"

# 0. what can this machine typeset with?
python3 "$SKILL/scripts/latexforge.py" probe

# 1. what does the case ask for, and can the material satisfy it?
python3 "$SKILL/scripts/latexforge.py" contract --input "$CASE_DIR"

# 2. static preflight only (no TeX): every predictable error with file:line
python3 "$SKILL/scripts/latexforge.py" analyze --input "$CASE_DIR" --out /app/work/analysis

# 3. the real thing: repair -> compile -> verify -> deliver
python3 "$SKILL/scripts/latexforge.py" run --input "$CASE_DIR" --out "$OUT"

# 4. re-read the deliverables from disk and audit the claims
python3 "$SKILL/scripts/latexforge.py" verify --result "$OUT/result.json"
