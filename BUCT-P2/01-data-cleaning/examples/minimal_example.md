# Synthetic minimal example (not a formal case answer)

Suppose `/input/measurements.csv` contains a UTF-16 table:

```text
sample_id,value,unit
A,10,mg/L
a,1000,µg/mL
B,ND,
C,12,mg/L
```

The corresponding synthetic work order makes `sample_id` a case-insensitive
key, `value` has canonical unit `mg/L`, and `unit` is its unit column:

```json
{
  "field_rules": {"value": {"canonical_unit": "mg/L", "unit_field": "unit"}},
  "duplicate": {"keys": ["sample_id"], "action": "keep_first", "normalize": true}
}
```

Invocation:

```sh
python -B /skills/weekly-skill/scripts/clean_table.py --case /input/case.json --rules /app/work/clean_rules.json --work /app/work --out /app/output
```

**Illustrative output only:** the first `A` is retained; the equivalent `a` row is
recorded in the duplicate group and removed only because the example work order
explicitly says `keep_first`. The `ND` cell is counted as not detected and kept as
non-numeric; the true zero/non-detected distinction is never collapsed. The
synthetic self-test checks these mechanics. Real cases, contracts and values must
come from `/input` and are never embedded in this submission.
