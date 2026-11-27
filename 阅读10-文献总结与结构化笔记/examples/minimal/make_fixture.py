#!/usr/bin/env python3
"""Write the example's input PDF.

The example ships as source, not as a binary: this builds the same two-page
fixture paper the self-test uses ("Anchor Notes for Reading Papers"), so the run
in `run.sh` has something real to read and nothing in the repository is a
prepared answer for a real case.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "scripts"))

from selftest_notes import build_fixture  # noqa: E402

out = os.path.join(HERE, "fixture.pdf")
build_fixture(out)
print(f"wrote {out} ({os.path.getsize(out)} bytes)")
