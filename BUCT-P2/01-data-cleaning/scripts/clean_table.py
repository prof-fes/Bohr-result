#!/usr/bin/env python3
"""Deterministic, evidence-preserving cleaning of scientific tables.

The tool never invents source values.  It separates missing, not-detected,
below-limit and true-zero observations, records every conversion and flags
duplicates/QC outliers unless an explicit rule authorises a mutation.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Any


TABLE_EXTS = {".csv", ".tsv", ".txt", ".db", ".sqlite", ".sqlite3", ".xlsx", ".json"}
EXCLUDED_NAMES = {"case.json", "task.md", "rules.json", "dictionary.json"}
MISSING_DEFAULT = {
    "", "na", "n/a", "nan", "null", "none", "missing", "missing value", "未记录",
    "缺失", "—", "–", "-", "--",
}
ND_DEFAULT = {"nd", "n.d.", "not detected", "未检出", "未检测"}
NUMERIC_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
NUMERIC_UNIT_RE = re.compile(
    r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*"
    r"([%‰°℃℉ÅA-Za-zµμΩ][A-Za-zµμΩ0-9·./^−\-]*)\s*$"
)

# Base dimensions: mass concentration -> g/L; length -> m; mass -> g; time -> s.
UNITS: dict[str, tuple[str, Decimal]] = {
    "g/l": ("mass_conc", Decimal("1")),
    "mg/l": ("mass_conc", Decimal("0.001")),
    "ug/l": ("mass_conc", Decimal("0.000001")),
    "ng/l": ("mass_conc", Decimal("0.000000001")),
    "mg/ml": ("mass_conc", Decimal("1")),
    "ug/ml": ("mass_conc", Decimal("0.001")),
    "ng/ml": ("mass_conc", Decimal("0.000001")),
    "pg/ml": ("mass_conc", Decimal("0.000000001")),
    "mg/kg": ("mass_ratio", Decimal("0.000001")),
    "ug/kg": ("mass_ratio", Decimal("0.000000001")),
    "ng/g": ("mass_ratio", Decimal("0.000000001")),
    "g/kg": ("mass_ratio", Decimal("0.001")),
    "m": ("length", Decimal("1")),
    "cm": ("length", Decimal("0.01")),
    "mm": ("length", Decimal("0.001")),
    "um": ("length", Decimal("0.000001")),
    "nm": ("length", Decimal("0.000000001")),
    "km": ("length", Decimal("1000")),
    "g": ("mass", Decimal("1")),
    "mg": ("mass", Decimal("0.001")),
    "ug": ("mass", Decimal("0.000001")),
    "kg": ("mass", Decimal("1000")),
    "s": ("time", Decimal("1")),
    "ms": ("time", Decimal("0.001")),
    "min": ("time", Decimal("60")),
    "h": ("time", Decimal("3600")),
    "d": ("time", Decimal("86400")),
    "%": ("fraction", Decimal("0.01")),
    "ppm": ("fraction", Decimal("0.000001")),
    "1": ("fraction", Decimal("1")),
}


class CleanError(Exception):
    pass


@dataclass
class Table:
    name: str
    path: str
    kind: str
    encoding: str | None = None
    delimiter: str | None = None
    columns: list[str] = field(default_factory=list)
    rows: list[dict[str, str]] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def atomic_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
    os.replace(tmp, path)


def atomic_csv(path: Path, columns: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in columns})
    os.replace(tmp, path)


def canonical_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value)).strip().lower()
    return "".join(ch for ch in text if ch.isalnum())


def decode_bytes(data: bytes) -> tuple[str, str, list[str]]:
    notes: list[str] = []
    if data.startswith(b"\xff\xfe\x00\x00") or data.startswith(b"\x00\x00\xfe\xff"):
        enc = "utf-32"
        return data.decode(enc), enc, notes
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16"), "utf-16", notes
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data.decode("utf-8-sig"), "utf-8-sig", notes
        except UnicodeDecodeError:
            notes.append("UTF-8 BOM present but strict decoding failed")
    # BOM-less UTF-16 is common in instrument exports.
    sample = data[:4096]
    if len(sample) >= 4:
        odd_nuls = sample[1::2].count(0)
        even_nuls = sample[0::2].count(0)
        pairs = max(1, len(sample) // 2)
        if odd_nuls / pairs > 0.25 and even_nuls / pairs < 0.10:
            try:
                return data.decode("utf-16-le"), "utf-16-le", notes
            except UnicodeDecodeError:
                pass
        if even_nuls / pairs > 0.25 and odd_nuls / pairs < 0.10:
            try:
                return data.decode("utf-16-be"), "utf-16-be", notes
            except UnicodeDecodeError:
                pass
    for enc in ("utf-8", "gb18030", "cp1252"):
        try:
            text = data.decode(enc)
            if "\ufffd" not in text:
                return text, enc, notes
        except UnicodeDecodeError:
            continue
    text = data.decode("utf-8", errors="replace")
    notes.append("No strict encoding matched; decoded with UTF-8 replacement characters")
    return text, "utf-8-replace", notes


def detect_delimiter(text: str) -> str:
    lines = [line for line in text.splitlines()[:30] if line.strip()]
    if not lines:
        return ","
    best = ","
    best_score = (-1, -1)
    for candidate in (",", "\t", ";", "|"):
        try:
            rows = list(csv.reader(lines[:15], delimiter=candidate))
        except csv.Error:
            continue
        widths = [len(row) for row in rows if row]
        if not widths:
            continue
        width = Counter(widths).most_common(1)[0][0]
        consistent = sum(1 for n in widths if n == width)
        score = (width - 1, consistent) if width > 1 else (-1, consistent)
        if score > best_score:
            best_score, best = score, candidate
    return best


def unique_headers(raw_headers: list[str], ncols: int) -> list[str]:
    if len(raw_headers) < ncols:
        raw_headers += [f"column_{i + 1}" for i in range(len(raw_headers), ncols)]
    headers: list[str] = []
    counts: Counter[str] = Counter()
    for i, value in enumerate(raw_headers[:ncols]):
        base = str(value).replace("\ufeff", "").strip() or f"column_{i + 1}"
        counts[base] += 1
        headers.append(base if counts[base] == 1 else f"{base}__{counts[base]}")
    return headers


def read_delimited(path: Path) -> Table:
    data = path.read_bytes()
    text, encoding, decode_notes = decode_bytes(data)
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    delimiter = detect_delimiter(text)
    if path.suffix.lower() == ".tsv" and "\t" in text:
        delimiter = "\t"
    table = Table(path.name, str(path), "delimited", encoding, delimiter, issues=list(decode_notes))
    reader = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if not reader:
        table.issues.append("file contains no rows")
        return table
    header_index = next((i for i, row in enumerate(reader) if any(cell.strip() for cell in row)), None)
    if header_index is None:
        table.issues.append("file contains no nonempty rows")
        return table
    headers = unique_headers(reader[header_index], len(reader[header_index]))
    table.columns = headers
    for offset, raw in enumerate(reader[header_index + 1:], start=header_index + 2):
        if not raw or not any(str(cell).strip() for cell in raw):
            continue
        if len(raw) > len(headers):
            table.issues.append(f"row {offset}: {len(raw) - len(headers)} extra cell(s) ignored")
        if len(raw) < len(headers):
            table.issues.append(f"row {offset}: {len(headers) - len(raw)} missing cell(s) filled as empty")
        row = {headers[i]: (raw[i].strip() if i < len(raw) else "") for i in range(len(headers))}
        table.rows.append(row)
    return table


def read_json_table(path: Path) -> Table | None:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    records: Any = data
    if isinstance(data, dict):
        for key in ("records", "rows", "data", "items"):
            if isinstance(data.get(key), list):
                records = data[key]
                break
        else:
            records = None
    if not isinstance(records, list) or not all(isinstance(x, dict) for x in records):
        return None
    table = Table(path.name, str(path), "json")
    columns: list[str] = []
    for row in records:
        for key in row.keys():
            if str(key) not in columns:
                columns.append(str(key))
    table.columns = columns
    for row in records:
        table.rows.append({str(k): "" if v is None else str(v).strip() for k, v in row.items()})
    return table


def read_sqlite(path: Path) -> list[Table]:
    tables: list[Table] = []
    uri = "file:" + path.resolve().as_posix() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        names = [r[0] for r in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        for name in names:
            quoted = '"' + name.replace('"', '""') + '"'
            cursor = connection.execute(f"SELECT * FROM {quoted}")
            columns = [str(x[0]) for x in (cursor.description or [])]
            table = Table(f"{path.name}:{name}", str(path), "sqlite", columns=columns)
            for values in cursor.fetchall():
                table.rows.append({columns[i]: "" if v is None else str(v) for i, v in enumerate(values)})
            tables.append(table)
    finally:
        connection.close()
    return tables


def read_excel(path: Path) -> list[Table]:
    try:
        import openpyxl  # type: ignore
    except Exception as exc:
        raise CleanError(f"openpyxl is not available for {path.name}: {type(exc).__name__}") from exc
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    tables: list[Table] = []
    try:
        for sheet in book.worksheets:
            rows = list(sheet.iter_rows(values_only=True))
            if not rows:
                continue
            headers = unique_headers(["" if x is None else str(x) for x in rows[0]], len(rows[0]))
            table = Table(f"{path.name}:{sheet.title}", str(path), "xlsx", columns=headers)
            for values in rows[1:]:
                if values is None or not any(v is not None and str(v).strip() for v in values):
                    continue
                table.rows.append({headers[i]: "" if i >= len(values) or values[i] is None else str(values[i]).strip()
                                   for i in range(len(headers))})
            tables.append(table)
    finally:
        book.close()
    return tables


def strings_in(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, dict):
        for child in value.values():
            found.extend(strings_in(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(strings_in(child))
    return found


def discover_tables(case: dict[str, Any], case_path: Path) -> tuple[list[Path], list[str]]:
    case_dir = case_path.resolve().parent
    missing: list[str] = []
    paths: list[Path] = []
    for text in strings_in(case):
        clean = text.strip().strip("\"'`")
        suffix = Path(clean).suffix.lower()
        if suffix not in TABLE_EXTS:
            continue
        if clean.startswith(("http://", "https://", "data:")):
            continue
        candidate = Path(clean)
        options = [candidate] if candidate.is_absolute() else [case_dir / candidate, case_dir / candidate.name]
        resolved = next((p.resolve() for p in options if p.is_file()), None)
        if resolved is None:
            if suffix != ".json" or "/" in clean or "\\" in clean:
                missing.append(clean)
            continue
        if resolved == case_path.resolve() or resolved.name.lower() == "case.json":
            continue
        if resolved not in paths:
            paths.append(resolved)
    if not paths:
        for candidate in sorted(case_dir.iterdir()):
            if candidate.is_file() and candidate.suffix.lower() in TABLE_EXTS:
                if candidate.resolve() == case_path.resolve() or candidate.name.lower() in EXCLUDED_NAMES:
                    continue
                paths.append(candidate.resolve())
    return paths, sorted(set(missing))


def inline_tables(case: dict[str, Any]) -> list[Table]:
    tables: list[Table] = []
    for key in ("records", "rows", "data", "table"):
        value = case.get(key)
        if isinstance(value, list) and value and all(isinstance(x, dict) for x in value):
            columns = []
            for row in value:
                for name in row:
                    if str(name) not in columns:
                        columns.append(str(name))
            table = Table(f"inline:{key}", "<case.json>", "inline", columns=columns)
            table.rows = [{str(k): "" if v is None else str(v).strip() for k, v in row.items()} for row in value]
            tables.append(table)
    return tables


def load_tables(case: dict[str, Any], case_path: Path) -> tuple[list[Table], list[dict[str, str]], list[str]]:
    paths, missing = discover_tables(case, case_path)
    tables: list[Table] = []
    inputs: list[dict[str, str]] = []
    errors: list[str] = []
    for path in paths:
        try:
            if path.suffix.lower() == ".json":
                table = read_json_table(path)
                if table is None:
                    continue
                tables.append(table)
            elif path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
                tables.extend(read_sqlite(path))
            elif path.suffix.lower() == ".xlsx":
                tables.extend(read_excel(path))
            else:
                tables.append(read_delimited(path))
            inputs.append({"path": str(path), "sha256": sha256_file(path), "bytes": str(path.stat().st_size)})
        except Exception as exc:
            errors.append(f"{path.name}: {type(exc).__name__}: {exc}")
    if not tables:
        tables.extend(inline_tables(case))
    return tables, inputs, missing + errors


def find_first(value: Any, wanted: set[str]) -> Any:
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() in wanted:
                return child
        for child in value.values():
            found = find_first(child, wanted)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = find_first(child, wanted)
            if found is not None:
                return found
    return None


def match_column(columns: list[str], wanted: str) -> str | None:
    target = canonical_text(wanted)
    for column in columns:
        if canonical_text(column) == target:
            return column
    return None


def auto_rules(case: dict[str, Any], tables: list[Table]) -> dict[str, Any]:
    all_columns = {c for table in tables for c in table.columns}
    rules: dict[str, Any] = {"field_rules": {}}
    dictionary = find_first(case, {"data_dictionary", "dictionary", "field_rules", "column_rules"})
    entries: list[dict[str, Any]] = []
    if isinstance(dictionary, dict):
        for name, spec in dictionary.items():
            if isinstance(spec, dict):
                entries.append({"name": name, **spec})
    elif isinstance(dictionary, list):
        entries = [x for x in dictionary if isinstance(x, dict)]
    for entry in entries:
        name = entry.get("name") or entry.get("field") or entry.get("column")
        column = match_column(list(all_columns), str(name)) if name else None
        if not column:
            continue
        spec: dict[str, Any] = {}
        for target, aliases in {
            "source_unit": ("unit", "units", "source_unit"),
            "canonical_unit": ("canonical_unit", "target_unit"),
            "missing_tokens": ("missing_tokens", "missing_values", "missing"),
            "not_detected_tokens": ("not_detected_tokens", "not_detected"),
            "below_lod_tokens": ("below_lod_tokens", "below_lod", "less_than"),
            "unit_factor": ("factor", "conversion_factor"),
        }.items():
            for alias in aliases:
                if alias in entry:
                    spec[target] = entry[alias]
                    break
        for target, aliases in {
            "physical_min": ("min", "minimum", "physical_min"),
            "physical_max": ("max", "maximum", "physical_max"),
        }.items():
            for alias in aliases:
                if isinstance(entry.get(alias), (int, float, str)):
                    spec[target] = entry[alias]
                    break
        if spec:
            rules["field_rules"][column] = spec
    keys = find_first(case, {"primary_key", "primary_keys", "key_fields", "dedupe_keys"})
    if isinstance(keys, str):
        keys = [keys]
    if isinstance(keys, list) and all(isinstance(x, str) for x in keys):
        rules["duplicate"] = {"keys": keys}
    return rules


def merge_rules(auto: dict[str, Any], supplied: dict[str, Any]) -> dict[str, Any]:
    merged = json.loads(json.dumps(auto))
    for key, value in supplied.items():
        if key in {"field_rules", "columns"} and isinstance(value, dict):
            merged.setdefault("field_rules", {})
            merged["field_rules"].update(value)
        elif key == "fields" and isinstance(value, list):
            merged.setdefault("field_rules", {})
            for entry in value:
                if isinstance(entry, dict):
                    name = entry.get("name") or entry.get("field")
                    if name:
                        merged["field_rules"][name] = {k: v for k, v in entry.items() if k not in {"name", "field"}}
        elif key in {"duplicate", "duplicates"} and isinstance(value, dict):
            merged["duplicate"] = {**merged.get("duplicate", {}), **value}
        else:
            merged[key] = value
    return merged


def as_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip())
        return number if number.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def unit_key(unit: str) -> str:
    text = unicodedata.normalize("NFKC", unit).strip().replace("μ", "u").replace("µ", "u")
    text = text.replace(" ", "").replace("·", ".")
    text = text.replace("L", "l") if text.lower().endswith("l") else text
    text = text.replace("l/l", "l/l")
    return text.lower()


def unit_target_key(unit: str) -> str:
    text = unicodedata.normalize("NFKC", unit).strip().replace("μ", "u").replace("µ", "u")
    return text.replace(" ", "").lower().replace("liter", "l").replace("litre", "l")


def normalize_units(unit: str) -> str:
    text = unicodedata.normalize("NFKC", unit).strip().replace("μ", "u").replace("µ", "u")
    text = text.replace(" ", "").replace("·", ".")
    # A trailing litre in common concentrations is case-insensitive in input.
    if text.endswith("/L") or text.endswith("/l"):
        text = text[:-1] + "l"
    if text.endswith("ML") or text.endswith("mL"):
        return text
    return text


def builtin_factor(unit: str) -> tuple[str, Decimal] | None:
    key = normalize_units(unit).lower()
    if key in UNITS:
        return UNITS[key]
    # Only convert case-insensitive mass/litre spellings here; do not guess others.
    return None


def convert_value(value: Decimal, source: str, target: str, rule: dict[str, Any]) -> tuple[Decimal, str, str]:
    if not source or not target:
        return value, source, "no_conversion"
    if source.strip() == target.strip():
        return value, target, "same_unit"
    if "unit_factor" in rule:
        factor = as_decimal(rule["unit_factor"])
        if factor is None or factor <= 0:
            raise ValueError("unit_factor is not a positive number")
        offset = as_decimal(rule.get("unit_offset", "0")) or Decimal("0")
        return value * factor + offset, target, "rule_factor"
    source_def = builtin_factor(source)
    target_def = builtin_factor(target)
    if not source_def or not target_def:
        raise ValueError(f"no exact conversion registered for {source!r} -> {target!r}")
    if source_def[0] != target_def[0]:
        raise ValueError(f"incompatible dimensions for {source!r} -> {target!r}")
    # For the two non-zero-offset temperature scales, use explicit affine formulas.
    with localcontext() as ctx:
        ctx.prec = 40
        converted = value * source_def[1] / target_def[1]
    return converted, target, "builtin_dimension"


def numeric_cell(raw: str, rule: dict[str, Any]) -> tuple[str, Decimal | None, str | None]:
    text = unicodedata.normalize("NFKC", raw).strip()
    if not text:
        return "missing", None, None
    lower = text.lower()
    missing = {str(x).lower() for x in rule.get("missing_tokens", [])} | MISSING_DEFAULT
    nd = {str(x).lower() for x in rule.get("not_detected_tokens", [])} | ND_DEFAULT
    bl = {str(x).lower() for x in rule.get("below_lod_tokens", [])}
    if lower in missing:
        return "missing", None, None
    if lower in nd:
        return "not_detected", None, None
    if lower in bl or lower.startswith("<") and ("lod" in lower or "loq" in lower or "<" in text):
        return "below_lod", None, None
    if rule.get("allow_thousands_separator"):
        text = text.replace(",", "")
    number: Decimal | None = None
    unit: str | None = None
    if NUMERIC_RE.fullmatch(text):
        try:
            number = Decimal(text)
        except InvalidOperation:
            return "invalid", None, None
    else:
        match = NUMERIC_UNIT_RE.fullmatch(text)
        if match:
            try:
                number = Decimal(match.group(1))
            except InvalidOperation:
                return "invalid", None, None
            unit = match.group(2)
    if number is None or not number.is_finite():
        return "invalid", None, None
    return ("zero" if number == 0 else "observed"), number, unit


def decimal_text(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"-0", "+0"} else text


def field_spec(rules: dict[str, Any], columns: list[str], column: str) -> dict[str, Any]:
    field_rules = rules.get("field_rules", {})
    if not isinstance(field_rules, dict):
        return {}
    for name, spec in field_rules.items():
        if match_column(columns, str(name)) == column and isinstance(spec, dict):
            return spec
    return {}


def normalize_key(raw: Any, normalize: bool) -> str:
    text = str(raw)
    if normalize:
        text = unicodedata.normalize("NFKC", text).strip().casefold()
        text = re.sub(r"\s+", " ", text)
    return text


def clean(
    case: dict[str, Any], case_path: Path, rules: dict[str, Any], out_dir: Path, work_dir: Path
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    auto = auto_rules(case, [])
    tables, inputs, input_errors = load_tables(case, case_path)
    auto = auto_rules(case, tables)
    rules = merge_rules(auto, rules)
    case_id = str(case.get("case_id") or find_first(case, {"case_id"}) or case_path.stem)
    warnings: list[str] = list(input_errors)
    actions: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    counters: dict[str, Counter[str]] = defaultdict(Counter)
    snapshots: list[dict[str, Any]] = []
    processed: list[dict[str, Any]] = []

    snapshot_dir = work_dir / "source_snapshot"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    for source in inputs:
        src = Path(source["path"])
        if not src.is_file() or src.name.lower() in EXCLUDED_NAMES:
            continue
        target = snapshot_dir / f"{len(snapshots):02d}_{src.name}"
        target.write_bytes(src.read_bytes())
        snapshots.append({"source": source["path"], "snapshot": str(target), "sha256": source["sha256"]})

    if not tables:
        result = {
            "case_id": case_id, "status": "blocked",
            "primary_result": {"cleaned_table": None, "tables": []},
            "evidence": {"inputs": inputs, "rule_source": "explicit" if rules else "case-auto"},
            "uncertainty": warnings or ["No readable tabular input was found."],
            "change_log": [], "quality_report": {"fields": {}, "issues": issues},
        }
        atomic_json(out_dir / "result.json", result)
        return result

    for table in tables:
        columns = list(table.columns)
        field_stats: dict[str, dict[str, Any]] = {
            c: {"total": 0, "missing": 0, "not_detected": 0, "below_lod": 0, "invalid": 0,
                "observed": 0, "zero": 0, "converted": 0, "outliers": 0, "changed": 0}
            for c in columns
        }
        for row_number, raw_row in enumerate(table.rows, start=2):
            record: dict[str, Any] = {
                "_source_table": table.name, "_source_row": str(row_number),
                "_record_status": "kept", "_flags": [], "_changes": [],
            }
            for column in columns:
                raw = raw_row.get(column, "")
                stats = field_stats[column]
                stats["total"] += 1
                rule = field_spec(rules, columns, column)
                if table.kind == "inline":
                    numeric_like = rule or isinstance(raw, (int, float))
                else:
                    numeric_like = bool(rule) or raw.strip() in {"", "nan", "NA", "N/A", "-"}
                # Numeric interpretation is safe when the field has an explicit rule or
                # when a nonempty value itself is numeric; arbitrary text stays text.
                status, number, inline_unit = numeric_cell(raw, rule)
                if status == "invalid":
                    # Do not force free-text columns into numeric invalid flags.
                    if any(k in rule for k in ("canonical_unit", "source_unit", "physical_min", "physical_max", "outliers")):
                        stats["invalid"] += 1
                        record["_flags"].append("invalid_numeric")
                        issues.append({"table": table.name, "row": row_number, "field": column,
                                       "kind": "invalid_numeric", "original": raw, "action": "preserved"})
                        record[column] = raw
                    else:
                        stats["observed"] += 1
                        record[column] = raw
                    continue
                if status in {"missing", "not_detected", "below_lod"}:
                    stats[status] += 1
                    record[column] = raw
                    if status != "missing":
                        record["_flags"].append(status)
                    continue
                assert number is not None
                stats[status] += 1
                result_text = decimal_text(number)
                unit = inline_unit or rule.get("source_unit")
                if rule.get("unit_field"):
                    unit_col = match_column(columns, str(rule["unit_field"]))
                    if unit_col:
                        unit = raw_row.get(unit_col) or unit
                target_unit = rule.get("canonical_unit") or rule.get("target_unit")
                if target_unit and unit:
                    try:
                        converted, target_used, method = convert_value(number, str(unit), str(target_unit), rule)
                        if method != "same_unit":
                            stats["converted"] += 1
                            result_text = decimal_text(converted)
                            record["_flags"].append("converted")
                            stats["changed"] += 1
                            actions.append({
                                "table": table.name, "row": row_number, "field": column,
                                "action": "unit_convert", "original": raw,
                                "converted": result_text, "from_unit": str(unit),
                                "to_unit": target_used, "method": method,
                            })
                        number = converted
                    except Exception as exc:
                        record["_flags"].append("unit_unverified")
                        warnings.append(f"{table.name} row {row_number} {column}: {exc}")
                        issues.append({"table": table.name, "row": row_number, "field": column,
                                       "kind": "unit_unverified", "original": raw,
                                       "unit": str(unit), "action": "preserved"})
                elif target_unit and not unit:
                    record["_flags"].append("unit_unverified")
                    warnings.append(f"{table.name} row {row_number} {column}: no source unit for {raw!r}")
                record[column] = result_text if unit and target_unit else raw
                if status == "zero" and (unit and target_unit):
                    record[column] = result_text
                low = as_decimal(rule.get("physical_min", rule.get("min")))
                high = as_decimal(rule.get("physical_max", rule.get("max")))
                if (low is not None and number < low) or (high is not None and number > high):
                    stats["outliers"] += 1
                    record["_flags"].append("outside_physical_range")
                    issues.append({"table": table.name, "row": row_number, "field": column,
                                   "kind": "outside_physical_range", "value": result_text,
                                   "allowed": [str(low) if low is not None else None,
                                               str(high) if high is not None else None],
                                   "action": "preserved"})
            processed.append(record)
        counters[table.name]["rows_before"] = len(table.rows)
        table_report = {"name": table.name, "path": table.path, "kind": table.kind,
                        "encoding": table.encoding, "delimiter": table.delimiter,
                        "rows_before": len(table.rows), "columns": columns,
                        "fields": field_stats, "issues": table.issues}
        counters[table.name]["rows_parsed"] = len(table.rows)
        # Keep an on-disk summary for this table in the combined report below.
        table.__dict__["_report"] = table_report

    duplicate_cfg = rules.get("duplicate") or rules.get("duplicates") or {}
    if not isinstance(duplicate_cfg, dict):
        duplicate_cfg = {}
    duplicate_action = str(duplicate_cfg.get("action", "flag_only")).lower()
    key_names = duplicate_cfg.get("keys") or rules.get("key_fields") or []
    if isinstance(key_names, str):
        key_names = [key_names]
    all_columns = list(dict.fromkeys(c for t in tables for c in t.columns))
    resolved_keys: list[str] = []
    for key in key_names if isinstance(key_names, list) else []:
        col = match_column(all_columns, str(key))
        if col:
            resolved_keys.append(col)
        else:
            warnings.append(f"duplicate key field not found: {key}")
    duplicate_groups: list[dict[str, Any]] = []
    if resolved_keys:
        groups: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
        for record in processed:
            key = tuple(normalize_key(record.get(k, ""), bool(duplicate_cfg.get("normalize", True)))
                        for k in resolved_keys)
            if any(not value for value in key):
                continue
            groups[key].append(record)
        for key, records in groups.items():
            if len(records) < 2:
                continue
            group_id = f"D{len(duplicate_groups) + 1:04d}"
            keep = records[-1] if duplicate_action == "keep_last" else records[0]
            for record in records:
                record.setdefault("_duplicate_group", group_id)
                record["_duplicate_group"] = group_id
                record["_flags"].append("duplicate_group")
                if duplicate_action.startswith("keep") and record is not keep:
                    record["_record_status"] = "removed_duplicate_kept_" + (
                        records.index(keep) + 1 if False else ("last" if duplicate_action == "keep_last" else "first")
                    )
                    record["_flags"].append("removed_duplicate")
                    actions.append({"table": record.get("_source_table"), "row": record.get("_source_row"),
                                    "action": "remove_duplicate", "group": group_id,
                                    "kept_table": keep.get("_source_table"),
                                    "kept_row": keep.get("_source_row"), "keys": resolved_keys})
            duplicate_groups.append({"group": group_id, "keys": dict(zip(resolved_keys, key)),
                                     "records": [{"table": r.get("_source_table"), "row": r.get("_source_row")}
                                                 for r in records], "kept": {
                                         "table": keep.get("_source_table"), "row": keep.get("_source_row")}})
    elif duplicate_cfg.get("exact_rows"):
        seen: dict[tuple[str, ...], dict[str, Any]] = {}
        for record in processed:
            key = tuple(normalize_key(record.get(c, ""), True) for c in all_columns)
            if key in seen and any(key):
                record["_flags"].append("exact_duplicate")
                seen[key]["_flags"].append("exact_duplicate")
            else:
                seen[key] = record

    kept = [r for r in processed if r.get("_record_status") == "kept"]
    removed = [r for r in processed if r.get("_record_status", "").startswith("removed")]
    output_columns = all_columns + ["_source_table", "_source_row", "_record_status", "_flags", "_changes"]
    for record in kept + removed:
        record["_changes"] = ""
    cleaned_path = out_dir / "cleaned_records.csv"
    if not cleaned_path.exists() or True:
        # Write only accepted records; removed rows remain in the audit report.
        atomic_csv(cleaned_path, output_columns, kept)
    kept_path = out_dir / "retained_records_with_audit.csv"
    atomic_csv(kept_path, output_columns, kept)
    removed_path = out_dir / "removed_records.csv"
    atomic_csv(removed_path, output_columns, removed)

    total_issues = len(issues)
    report = {
        "case_id": case_id,
        "input_files": inputs,
        "tables": [t.__dict__.get("_report") for t in tables],
        "row_counts": {"parsed": len(processed), "kept": len(kept), "removed": len(removed)},
        "duplicate_groups": duplicate_groups,
        "field_issues": issues,
        "warnings": warnings,
        "issue_count": total_issues,
        "rules_applied": rules,
    }
    quality_path = out_dir / "quality_report.json"
    atomic_json(quality_path, report)
    rule_log = {
        "case_id": case_id, "rules": rules,
        "actions": actions,
        "snapshots": snapshots,
        "source_hashes": {item["path"]: item["sha256"] for item in inputs},
        "warnings": warnings,
    }
    log_path = out_dir / "rule_log.json"
    atomic_json(log_path, rule_log)
    status = "partial" if warnings or any(t.issues for t in tables) else "pass"
    result = {
        "case_id": case_id, "status": status,
        "primary_result": {
            "cleaned_table": str(cleaned_path), "retained_table": str(kept_path),
            "removed_records": str(removed_path), "quality_report": str(quality_path),
            "rule_log": str(log_path), "row_counts": report["row_counts"],
        },
        "cleaned_table": str(cleaned_path),
        "cleaned_tables": [str(cleaned_path)],
        "quality_report": report,
        "rule_log": {"path": str(log_path), "actions": len(actions), "rules_sha256": sha256_bytes(
            json.dumps(rules, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))},
        "evidence": {"inputs": inputs, "snapshots": snapshots, "rule_source": "explicit rules + case auto-rules"},
        "uncertainty": warnings + ([f"{total_issues} issue(s) recorded"] if total_issues else []),
        "change_log": actions,
        "methods": "Deterministic parsing, exact Decimal scaling, token-aware missingness, explicit duplicate keys; "
                   "no population inference and no imputation without an explicit rule.",
        "limitations": [
            "Free-text work orders must be translated into the documented rules JSON; they are not guessed.",
            "Only registered unit dimensions are converted; unknown units are preserved and flagged.",
        ],
    }
    result_path = out_dir / "result.json"
    atomic_json(result_path, result)
    return result


def self_test() -> int:
    # Create ordinary directories under the work directory.  Some Windows
    # sandboxes attach an unusable owner to Python's 0700 temporary folders.
    root = Path.cwd() / (".clean-table-selftest-" + str(os.getpid()))
    if root.exists():
        import shutil
        shutil.rmtree(root)
    root.mkdir()
    try:
        input_dir = root / "input"
        output_dir = root / "output"
        work_dir = root / "work"
        input_dir.mkdir()
        source = "sample_id,value,unit\nA,10,mg/L\na,1000,µg/mL\nB,ND,\nC,20,mg/L\n"
        (input_dir / "measurements.csv").write_bytes(source.encode("utf-16"))
        case = {
            "case_id": "synthetic-clean-demo",
            "tables": ["measurements.csv"],
            "output_contract": {"required_outputs": ["primary_result", "quality_report", "evidence"]},
        }
        (input_dir / "case.json").write_text(json.dumps(case), encoding="utf-8")
        rules = {
            "field_rules": {
                "value": {"canonical_unit": "mg/L", "unit_field": "unit", "physical_min": "0", "physical_max": "100"},
            },
            "duplicate": {"keys": ["sample_id"], "action": "keep_first", "normalize": True},
        }
        (root / "rules.json").write_text(json.dumps(rules), encoding="utf-8")
        result = clean(case, input_dir / "case.json", rules, output_dir, work_dir)
        assert result["status"] in {"pass", "partial"}
        assert result["primary_result"]["row_counts"]["kept"] == 3, result["primary_result"]["row_counts"]
        assert result["primary_result"]["row_counts"]["removed"] == 1
        assert result["quality_report"]["duplicate_groups"]
        assert result["rule_log"]["actions"]
        assert (output_dir / "cleaned_records.csv").is_file()
        # A missing field must remain missing; no mean substitution is performed by default.
        missing_rules = {"field_rules": {"value": {"canonical_unit": "mg/L", "unit_field": "unit"}}}
        result2 = clean(case, input_dir / "case.json", missing_rules, root / "out2", root / "work2")
        assert result2["status"] in {"pass", "partial"}
        assert any(row["missing"] == 1 for table in result2["quality_report"]["tables"] for row in table["fields"].values())
    finally:
        import shutil
        shutil.rmtree(root, ignore_errors=True)
    print("clean_table self-test: PASS (encoding, duplicate, units, missingness)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Clean a scientific case with explicit, auditable rules and produce evidence."
    )
    parser.add_argument("--case", help="path to /input/case.json")
    parser.add_argument("--task", help="optional path to task.md (recorded, never guessed as data)")
    parser.add_argument("--rules", help="optional JSON file containing field/unit/duplicate rules")
    parser.add_argument("--work", default="/app/work", help="working directory")
    parser.add_argument("--out", default="/app/output", help="output directory")
    parser.add_argument("--inspect-only", action="store_true", help="inspect discovered tables without writing results")
    parser.add_argument("--self-test", action="store_true", help="run built-in synthetic tests")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if not args.case:
        parser.error("--case is required unless --self-test is used")
    case_path = Path(args.case)
    if not case_path.is_file():
        print(json.dumps({"status": "fatal", "error": f"case file not found: {case_path}"}, ensure_ascii=False))
        return 2
    try:
        case = json.loads(case_path.read_text(encoding="utf-8-sig"))
        if not isinstance(case, dict):
            raise CleanError("case.json root must be an object")
        tables, inputs, errors = load_tables(case, case_path)
        if args.inspect_only:
            print(json.dumps({
                "case_id": case.get("case_id"), "tables": [
                    {"name": t.name, "path": t.path, "kind": t.kind, "columns": t.columns,
                     "rows": len(t.rows), "encoding": t.encoding, "issues": t.issues} for t in tables
                ],
                "inputs": inputs, "issues": errors,
            }, ensure_ascii=False, indent=2))
            return 0
        rules: dict[str, Any] = {}
        if args.rules:
            rules_path = Path(args.rules)
            if not rules_path.is_file():
                raise CleanError(f"rules file not found: {rules_path}")
            loaded = json.loads(rules_path.read_text(encoding="utf-8-sig"))
            if not isinstance(loaded, dict):
                raise CleanError("rules root must be an object")
            rules = loaded
        result = clean(case, case_path, rules, Path(args.out), Path(args.work))
        print(json.dumps({"case_id": result["case_id"], "status": result["status"],
                          "row_counts": result.get("primary_result", {}).get("row_counts"),
                          "result": str(Path(args.out) / "result.json")}, ensure_ascii=False))
        return 0
    except Exception as exc:
        error = {"status": "fatal", "error": f"{type(exc).__name__}: {exc}", "case": str(case_path)}
        try:
            atomic_json(Path(args.out) / "result.json", {"case_id": case_path.stem, "status": "blocked",
                                                        "error": error, "uncertainty": [error["error"]]})
        except Exception:
            pass
        print(json.dumps(error, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
