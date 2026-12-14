#!/bin/bash
# Runs the medgemma-switch-1214 deploy tests (localhost mocks + shims only; no docker, no network host, synthetic key).
#   bash tests/medgemma-switch-1214/run_tests_v1.sh [LOGDIR]     LOGDIR default /workspace/medgemma-switch-1214/logs ; writes test_run_<ts>.log with an END marker
#   PY=/workspace/m3m4-venv/bin/python (default)
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"; PY="${PY:-/workspace/m3m4-venv/bin/python}"
LOGDIR="${1:-/workspace/medgemma-switch-1214/logs}"; mkdir -p "$LOGDIR"
L="$LOGDIR/test_run_$(date +%Y%m%d-%H%M%S).log"
"$PY" -m pytest "$HERE" -q -p no:cacheprovider -W ignore::DeprecationWarning > "$L" 2>&1; rc=$?
echo "END rc=$rc" >> "$L"
tail -n 5 "$L"
exit "$rc"
