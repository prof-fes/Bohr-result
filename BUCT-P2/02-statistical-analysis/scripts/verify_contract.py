#!/usr/bin/env python3
"""Structural verifier for a Harbor case result.

This tool is intentionally conservative: it checks required fields, basic JSON
Schema constraints, case identity, and referenced output files.  It never
judges the scientific wording or invents a value.  An output contract that
cannot be interpreted is reported as ``unverified`` rather than ``pass``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any


class ContractProblem(Exception):
    pass


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def find_key(value: Any, key: str) -> tuple[bool, Any]:
    if isinstance(value, dict):
        if key in value:
            return True, value[key]
        for child in value.values():
            found, result = find_key(child, key)
            if found:
                return True, result
    elif isinstance(value, list):
        for child in value:
            found, result = find_key(child, key)
            if found:
                return True, result
    return False, None


def resolve_pointer(value: Any, pointer: str) -> tuple[bool, Any]:
    if not pointer:
        return True, value
    text = pointer.strip()
    if text.startswith("#"):
        text = text[1:]
    if text.startswith("/"):
        parts = [p.replace("~1", "/").replace("~0", "~") for p in text.split("/")[1:]]
    else:
        parts = [p for p in text.replace("[", ".").replace("]", "").split(".") if p]
    current = value
    for part in parts:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def json_type_ok(value: Any, expected: Any) -> bool:
    names = expected if isinstance(expected, list) else [expected]
    for name in names:
        if not isinstance(name, str):
            continue
        if name == "null" and value is None:
            return True
        if name == "object" and isinstance(value, dict):
            return True
        if name == "array" and isinstance(value, list):
            return True
        if name == "string" and isinstance(value, str):
            return True
        if name == "boolean" and isinstance(value, bool):
            return True
        if name == "integer" and isinstance(value, int) and not isinstance(value, bool):
            return True
        if name == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
            return True
    return False


def validate_schema(value: Any, schema: Any, where: str="$") -> list[str]:
    """Validate the small JSON-Schema subset useful for result contracts."""
    errors: list[str] = []
    if schema is True or schema is None:
        return errors
    if schema is False:
        return [f"{where}: schema forbids this value"]
    if not isinstance(schema, dict):
        return errors
    if "type" in schema and not json_type_ok(value, schema["type"]):
        return [f"{where}: expected type {schema['type']}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{where}: value is not one of the allowed values")
    if "const" in schema and value != schema["const"]:
        errors.append(f"{where}: value does not match const")
    if "anyOf" in schema:
        branches = [validate_schema(value, branch, where) for branch in schema["anyOf"]]
        if all(branch for branch in branches):
            errors.append(f"{where}: no anyOf branch matched")
    if isinstance(value, dict):
        for key in schema.get("required", []) or []:
            if key not in value:
                errors.append(f"{where}.{key}: required field is missing")
        props = schema.get("properties", {}) if isinstance(schema.get("properties"), dict) else {}
        for key, sub in props.items():
            if key in value:
                errors.extend(validate_schema(value[key], sub, f"{where}.{key}"))
        add = schema.get("additionalProperties")
        if isinstance(add, dict):
            for key in value.keys() - props.keys():
                errors.extend(validate_schema(value[key], add, f"{where}.{key}"))
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{where}: fewer than minItems")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{where}: more than maxItems")
        if isinstance(schema.get("items"), dict):
            for i, item in enumerate(value):
                errors.extend(validate_schema(item, schema["items"], f"{where}[{i}]"))
    return errors


def required_names(contract: Any) -> tuple[list[str] | None, str]:
    """Return explicit required paths and a short mode name."""
    if contract is None:
        return None, "missing"
    if isinstance(contract, str):
        try:
            parsed = json.loads(contract)
        except Exception:
            return None, "text"
        return required_names(parsed)
    if isinstance(contract, list):
        if all(isinstance(x, str) for x in contract):
            return list(contract), "names"
        return None, "unparsed-list"
    if not isinstance(contract, dict):
        return None, "unparsed"
    if any(k in contract for k in ("$schema", "type", "properties", "allOf", "oneOf", "anyOf")):
        return None, "jsonschema"
    for key in ("required", "required_fields", "required_outputs", "mandatory_fields"):
        value = contract.get(key)
        if isinstance(value, list) and all(isinstance(x, str) for x in value):
            return value, "names"
    for key in ("schema", "result_schema", "json_schema", "output_schema"):
        if key in contract:
            return None, "jsonschema-wrapper"
    # A contract written as {field_name: {required/type/...}} is common.
    names = []
    for key, spec in contract.items():
        if isinstance(key, str) and not key.startswith("_") and key not in {
            "notes", "description", "version", "contract_version", "artifacts", "instructions"
        }:
            if isinstance(spec, dict) and any(k in spec for k in ("required", "type", "description", "path", "format")):
                names.append(key)
    if names:
        return names, "field-map"
    return None, "unparsed"


def verify(case: Any, result: Any, result_path: str) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    case_id = case.get("case_id") if isinstance(case, dict) else None
    if not isinstance(result, dict):
        return {"status": "fail", "errors": ["result root must be a JSON object"], "warnings": []}
    if case_id is None:
        found, nested = find_key(case, "case_id") if isinstance(case, dict) else (False, None)
        case_id = nested if found else None
    result_id = result.get("case_id")
    if result_id is None:
        errors.append("result.case_id is missing")
    if case_id is None:
        warnings.append("case.case_id is absent; identity can only be checked for presence")
    elif result_id is not None and str(result_id) != str(case_id):
        errors.append(f"case_id mismatch: result={result_id!r}, case={case_id!r}")

    found_contract, contract = find_key(case, "output_contract") if isinstance(case, dict) else (False, None)
    contract_status = "unverified"
    if not found_contract:
        missing_contract = True
        warnings.append("case has no output_contract; structural coverage is unverified")
    else:
        missing_contract = False
        if isinstance(contract, str):
            try:
                contract = json.loads(contract)
            except Exception:
                pass
        schema_candidate = contract
        if isinstance(contract, dict):
            for key in ("schema", "result_schema", "json_schema", "output_schema"):
                if key in contract:
                    schema_candidate = contract[key]
                    break
        names, mode = required_names(contract) if schema_candidate is contract else (None, "jsonschema-wrapper")
        if mode == "jsonschema" or mode == "jsonschema-wrapper":
            schema_errors = validate_schema(result, schema_candidate)
            errors.extend(schema_errors)
            if not schema_errors:
                contract_status = "pass"
        elif names is not None:
            for name in names:
                present, value = resolve_pointer(result, name)
                if not present:
                    errors.append(f"required output is missing: {name}")
                elif value is None or value == "" or value == [] or value == {}:
                    errors.append(f"required output is empty or null: {name}")
            if not any(e.startswith("required output") for e in errors):
                contract_status = "pass"
        else:
            warnings.append(f"output_contract could not be interpreted as a supported schema ({mode})")

    # Check local file references in explicit artifact/path fields.
    result_dir = Path(result_path).resolve().parent
    checked_files = 0
    def walk(node: Any, key: str = "") -> None:
        nonlocal checked_files
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, k)
        elif isinstance(node, list):
            for v in node:
                walk(v, key)
        elif isinstance(node, str) and key.lower() in {
            "path", "file", "file_path", "artifact_path", "output_path", "source_path"
        }:
            if node and not node.startswith(("http://", "https://", "data:", "inline:")):
                candidate = Path(node)
                if not candidate.is_absolute():
                    candidate = result_dir / candidate
                checked_files += 1
                if not candidate.exists():
                    errors.append(f"referenced output file does not exist: {node}")

    if isinstance(result, dict):
        walk(result)
    status = "fail" if errors else ("pass" if contract_status == "pass" else "unverified")
    return {
        "status": status,
        "case_id": str(case_id) if case_id is not None else None,
        "contract_status": contract_status,
        "checked_files": checked_files,
        "errors": errors,
        "warnings": warnings,
    }


def self_test() -> int:
    case = {
        "case_id": "synthetic-demo-001",
        "output_contract": {
            "type": "object",
            "required": ["case_id", "summary", "artifacts"],
            "properties": {
                "case_id": {"type": "string"},
                "summary": {"type": "string"},
                "artifacts": {"type": "array", "items": {"type": "string"}},
            },
        },
    }
    good = {"case_id": "synthetic-demo-001", "summary": "demo", "artifacts": ["a.csv"]}
    assert verify(case, good, "/tmp/result.json")["status"] == "pass"
    bad = {"case_id": "wrong", "summary": "", "artifacts": []}
    check = verify(case, bad, "/tmp/result.json")
    assert check["status"] == "fail" and len(check["errors"]) >= 1
    named_case = {"case_id": "x", "output_contract": {"required_outputs": ["result", "evidence"]}}
    assert verify(named_case, {"case_id": "x", "result": 1, "evidence": {"ok": True}}, "/tmp/r.json")["status"] == "pass"
    assert verify({"case_id": "x", "output_contract": "human prose"}, {"case_id": "x"}, "/tmp/r.json")["status"] == "unverified"
    print("verify_contract self-test: PASS (4 cases)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check result.json against the case identity and output_contract without inventing values."
    )
    parser.add_argument("--case", help="path to original case.json")
    parser.add_argument("--result", help="path to actual result.json")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--allow-unverified", action="store_true", help="exit 0 for an uninterpretable contract")
    parser.add_argument("--self-test", action="store_true", help="run built-in positive and negative checks")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if not args.case or not args.result:
        parser.error("--case and --result are required unless --self-test is used")
    try:
        report = verify(load_json(args.case), load_json(args.result), args.result)
    except Exception as exc:
        report = {"status": "fail", "errors": [f"could not read input: {type(exc).__name__}: {exc}"], "warnings": []}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"status={report['status']} contract={report.get('contract_status', 'unknown')} "
              f"checked_files={report.get('checked_files', 0)}")
        for warning in report.get("warnings", []):
            print(f"WARN: {warning}")
        for error in report.get("errors", []):
            print(f"ERROR: {error}")
    if report["status"] == "pass":
        return 0
    if report["status"] == "unverified" and args.allow_unverified:
        return 0
    return 2 if report["status"] == "fail" else 3


if __name__ == "__main__":
    sys.exit(main())
