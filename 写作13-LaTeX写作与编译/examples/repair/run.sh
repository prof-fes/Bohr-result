#!/usr/bin/env bash
# Thin wrapper around run.py so the example works the same on Linux and Windows.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
exec python3 "$HERE/run.py" "$@"
