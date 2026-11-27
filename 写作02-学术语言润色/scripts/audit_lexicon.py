#!/usr/bin/env python3
"""Audit the extended rule pack against the preservation guard.

A rule marked `auto: true` makes a promise: applying it cannot change what the
sentence claims. The only honest way to test that promise is to apply it and then
measure the result the way a real run does -- substitute on the rule's own
`example_before`, hand the pair to `guard.verify_edit`, and report every rule the
guard would refuse.

    python3 scripts/audit_lexicon.py                  # audit the shipped pack
    python3 scripts/audit_lexicon.py --lexicon x.json # audit your own pack
    python3 scripts/audit_lexicon.py --strict         # non-zero exit on any finding

Findings this reports, and what to do with each:

  REJECTED   the guard refuses the edit on its own example. The rule can never
             apply, so it only adds noise to `blocked.json`. Set `auto: false`
             (keep the suggestion) or delete the entry.
  NO_EXAMPLE `auto: true` with no `example_before`. It is not wrong, but it is
             unaudited; adding an example is the cheapest way to make it
             checkable. Reported as a count, not as a failure.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from polish_core import guard  # noqa: E402

DEFAULT_LEXICON = Path(__file__).resolve().parent / "polish_core" / "lexicon_phrases.json"


def audit(lexicon: Path, content_drop: float = 0.60) -> dict:
    data = json.loads(lexicon.read_text(encoding="utf-8"))
    rejected: list[dict] = []
    no_example: list[str] = []
    clean: list[str] = []
    counts: dict[str, int] = {}
    auto_total = 0

    for group, entries in data.items():
        if not isinstance(entries, list):
            continue
        counts[group] = len(entries)
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            rule_id = "ext.%s.%03d" % (group, index)
            if not entry.get("auto"):
                continue
            auto_total += 1
            try:
                flags = re.IGNORECASE if "i" in str(entry.get("flags", "")) else 0
                pattern = re.compile(entry["pattern"], flags)
            except (KeyError, re.error) as exc:
                rejected.append({"rule": rule_id, "reason": "bad pattern: %s" % exc})
                continue
            before = entry.get("example_before") or ""
            if not before:
                no_example.append(rule_id)
                continue
            after = pattern.sub(entry["replacement"], before)
            if after == before:
                no_example.append(rule_id)
                continue
            verdict = guard.verify_edit(before, after, "en", allow_split=True,
                                        max_content_drop=content_drop)
            if verdict["ok"]:
                clean.append(rule_id)
            else:
                rejected.append({
                    "rule": rule_id,
                    "group": group,
                    "before": before,
                    "after": after,
                    "violations": [v["kind"] for v in verdict["violations"]
                                   if v["severity"] == "hard"],
                })

    return {
        "lexicon": str(lexicon),
        "entries": sum(counts.values()),
        "by_group": counts,
        "auto_rules": auto_total,
        "audited": len(clean),
        "rejected": rejected,
        "unaudited": len(no_example),
        "pass": not rejected,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lexicon", default=str(DEFAULT_LEXICON))
    parser.add_argument("--strict", action="store_true",
                        help="exit 1 when any auto rule is rejected by the guard")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--out", default="", help="write the report to this path")
    args = parser.parse_args(argv)

    path = Path(args.lexicon)
    if not path.exists():
        print("audit: lexicon not found: %s" % path, file=sys.stderr)
        return 2
    report = audit(path)

    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                  encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("lexicon : %s" % report["lexicon"])
        print("entries : %d  %s" % (report["entries"],
                                    ", ".join("%s=%d" % kv for kv in report["by_group"].items())))
        print("auto    : %d of %d" % (report["auto_rules"], report["entries"]))
        print("audited : %d auto rule(s) survive the guard on their own example"
              % report["audited"])
        print("unaudited: %d auto rule(s) without a usable example" % report["unaudited"])
        if report["rejected"]:
            print("\nrejected by the guard:")
            for item in report["rejected"]:
                print("  %-22s %s" % (item["rule"], ", ".join(item.get("violations", []))[:110]))
                if item.get("before"):
                    print("      %r -> %r" % (item["before"][:70], item["after"][:70]))
        print("\nresult  : %s" % ("PASS" if report["pass"] else "FINDINGS"))

    if report["rejected"] and args.strict:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
