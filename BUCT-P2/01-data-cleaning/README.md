# Scientific Data Cleaning Skill

`clean_table.py` is a deterministic, standard-library-only cleaner for scientific
tables. It is designed for published aggregate tables with storage/encoding faults,
field dictionaries and per-metric unit/QC rules; it is not a raw-experiment
simulator and does not estimate population parameters.

## What it does

- Detects UTF-8/UTF-16/GB18030/CP1252 input, common delimiters, JSON row arrays,
  SQLite tables and in-case record arrays.
- Keeps the original snapshot and SHA-256, source table/row identifiers and a
  field-level action ledger.
- Separates ordinary missing values from not-detected, below-LOD, true zero,
  invalid numeric text and out-of-range observations.
- Converts only registered exact unit dimensions with `Decimal`; unknown units
  are preserved and flagged. No header-level DPI or value guessing is involved.
- Identifies duplicate groups only by explicitly supplied real keys; default is
  `flag_only`, not deletion.
- Produces `cleaned_records.csv`, `retained_records_with_audit.csv`,
  `removed_records.csv`, `quality_report.json`, `rule_log.json` and `result.json`.

## Rules

See the JSON shape in `SKILL.md`. A rule belongs to a field identifier; units can
come from `source_unit` or `unit_field` and can be converted to `canonical_unit`.
Use `unit_factor` only when the work order supplies a field-specific factor.
Duplicate policy and keys must be explicit. Without an explicit policy the tool
never imputes missing values.

## Self-check

```sh
python -B scripts/clean_table.py --self-test
python -B scripts/verify_contract.py --self-test
```

The synthetic test exercises a UTF-16 table, a case-folded duplicate key, exact
unit equivalence, a preserved missing token and an out-of-range observation.
It is a unit smoke test, not a formal case result or a score.

## Limits

Free-text work orders must be mapped to the documented rule JSON by the agent.
Only known units in the table are converted; unknown or dimension-ambiguous units
remain original with an `unit_unverified` flag. Excel support requires an optional
reader at runtime. Complex SQL joins, domain-specific adjudication and population
inference are outside this skill's scope.
