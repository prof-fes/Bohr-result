#!/usr/bin/env python3
"""Copy the materials into a case directory, compose, compile and verify."""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.environ.get("SKILL") or os.path.abspath(os.path.join(HERE, "..", ".."))
TEXWRIGHT = os.path.join(SKILL, "scripts", "texwright.py")
MATERIALS = ("notes.md", "results.csv", "refs.bib")


def main():
    work = sys.argv[1] if len(sys.argv) > 1 else os.path.join(tempfile.gettempdir(),
                                                              "tw-example-compose")
    case = os.path.join(work, "case")
    out = os.path.join(work, "out")
    build_work = os.path.join(work, "work")
    for d in (case, out, build_work):
        os.makedirs(d, exist_ok=True)
    with open(os.path.join(HERE, "case.json"), encoding="utf-8") as fh:
        case_json = json.load(fh)
    with open(os.path.join(case, "case.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(case_json, fh, ensure_ascii=False, indent=2)
    for name in MATERIALS:
        with open(os.path.join(HERE, name), encoding="utf-8") as fh:
            text = fh.read()
        with open(os.path.join(case, name), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    rc = subprocess.call([sys.executable, TEXWRIGHT, "build", "--input", case,
                          "--out", out, "--work", build_work])
    if rc == 2:
        print("build returned failed", file=sys.stderr)
        return 2
    verify = subprocess.call([sys.executable, TEXWRIGHT, "verify",
                              "--result", os.path.join(out, "result.json")])
    print()
    print("report : %s" % os.path.join(out, "compile_report.md"))
    print("source : %s" % os.path.join(out, "main.tex"))
    print("pdf    : %s (when a TeX engine is installed)" % os.path.join(out, "main.pdf"))
    return verify


if __name__ == "__main__":
    sys.exit(main())
