---
name: scientific-data-cleaning
description: Clean real scientific tables with field dictionaries, unit/QC rules and an explicit work order; preserve a reversible action ledger and never invent missing source values.
---

# Scientific data cleaning with a reviewable ledger

Use this skill when a case asks to clean tabular scientific data: identify
missing/not-detected/below-limit values, abnormal values, duplicate records,
encoding or unit faults, and produce a quality report plus reproducible evidence.
The source may be an aggregate table transcription rather than raw experiment data.
Do not turn it into raw observations or infer population statistics.

## Runtime and guardrails

- Installed skill: `/skills/weekly-skill`; inputs: `/input/case.json` and `task.md`.
- Work in `/app/work`; write final files and `/app/output/result.json`.
- Budget: 64 model requests, 900 seconds, 16384 tokens per response. Save an honest
  partial result early instead of exhausting the budget on retries.
- The tool is standard-library Python and does not need network access.
- Never guess a unit, key, work-order rule, or missing value. When a judgment is not
  explicitly authorised, preserve the value, flag the issue, and explain it.

## Procedure

1. Read `/input/case.json`, the actual task text, dictionaries and any attached files.
   Check the case's `output_contract` before writing the final result.
2. Inspect discovered tables without changing them:

   ```sh
   python -B /skills/weekly-skill/scripts/clean_table.py --case /input/case.json --inspect-only
   ```

   Review columns, encodings, row counts, warnings and input hashes. If a declared
   input is missing, say so; do not replace it with invented rows.
3. Translate the case's field dictionary and work order into
   `/app/work/clean_rules.json`. Use only rules that the input actually states.
   The accepted form is:

   ```json
   {
     "field_rules": {
       "value": {
         "canonical_unit": "mg/L",
         "unit_field": "unit",
         "physical_min": "0",
         "physical_max": "100",
         "missing_tokens": ["NA"],
         "not_detected_tokens": ["ND"],
         "below_lod_tokens": ["<LOD"]
       }
     },
     "duplicate": {"keys": ["sample_id"], "action": "flag_only", "normalize": true}
   }
   ```

   `duplicate.action` is `flag_only` unless the work order explicitly authorises
   `keep_first` or `keep_last`. Never put a mean/median imputation instruction in
   the plan unless the work order explicitly requires it; this implementation does
   not silently fill missing, non-detected or below-limit values. Rules may define
   `source_unit`, `target_unit`/`canonical_unit`, `unit_factor`, `unit_offset`,
   `unit_field`, `allow_thousands_separator`, and physical limits. Columns named
   under `field_rules` are matched after Unicode/case/punctuation normalisation.
4. Run the deterministic cleaner, writing only under the allowed work/output dirs:

   ```sh
   python -B /skills/weekly-skill/scripts/clean_table.py --case /input/case.json --task /input/task.md --rules /app/work/clean_rules.json --work /app/work --out /app/output
   ```

5. Inspect `quality_report.json` and `rule_log.json` together. Confirm that row
   counts reconcile (`parsed = kept + removed`), every mutation names its record,
   field and rule, missing kinds remain distinct, unknown units are flagged, and
   duplicate groups use real key fields. Read `uncertainty` and `limitations`.
   If the report contradicts the source or work order, correct the rules and rerun;
   do not edit output tables by hand to make counts agree.
6. Make `/app/output/result.json` satisfy every original `output_contract` field.
   Keep the generated `case_id`, actual artifact paths, evidence, status,
   uncertainty and change record. If a required field has another name, add an
   alias or mapping that points to the real generated value/file; never replace
   an unverifiable field with a made-up value. A partial or blocked result must
   state what is missing.
7. Finish with the structural contract check:

   ```sh
   python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
   ```

   Exit 0 is a machine pass. Exit 3 means the contract was prose-only or could not
   be interpreted: inspect it manually, record that its coverage is unverified,
   and do not claim a pass. Exit 2 lists concrete missing/mismatched fields to fix.

## Failure handling

- Unreadable/unsupported inputs are reported in `uncertainty`; a blocked result
  still includes the source manifest and hashes already known.
- For an unknown unit, encoding or ambiguous duplicate key, preserve the original
  and mark it for human confirmation. Never coerce it to a convenient value.
- If an optional Excel reader is unavailable, use the supplied CSV/TSV/JSON/SQLite
  source or report the limitation; do not fabricate its contents.
- Always keep raw snapshots and `rule_log.json` separate from cleaned tables.
