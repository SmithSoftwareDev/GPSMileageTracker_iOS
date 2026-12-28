#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
swift --version
case "$1" in
  portable)
    python3 ci/test_results.py
    swift package show-dependencies --format json > "$RUNNER_TEMP/deps.json"
    python3 -c 'import json,sys; sys.exit(bool(json.load(open(sys.argv[1]))["dependencies"]))' "$RUNNER_TEMP/deps.json"
    swiftc -swift-version 6 -typecheck -warnings-as-errors Sources/MilesCore/*.swift
    if ! swift test --enable-code-coverage -j 4 --disable-swift-testing -Xswiftc -warnings-as-errors > "$RUNNER_TEMP/tests.log" 2>&1; then
      echo 'Portable build or XCTest failed'
      grep -E "^Test Case '[A-Za-z0-9_.]+' (failed|skipped) " "$RUNNER_TEMP/tests.log" | cut -d"'" -f2 || true
      exit 1
    fi
    python3 ci/results.py portable "$RUNNER_TEMP/tests.log"
    python3 ci/results.py coverage "$(swift test --show-codecov-path)"
    ;;
  scale)
    swiftc -O Sources/MilesCore/*.swift Benchmarks/Scale.swift -o "$RUNNER_TEMP/scale"
    for n in 100 1000 10000; do "$RUNNER_TEMP/scale" "$n"; done | tee "$RUNNER_TEMP/metrics.jsonl"
    python3 - "$RUNNER_TEMP/metrics.jsonl" <<'PY'
import json, sys

data = [json.loads(line) for line in open(sys.argv[1])]
if [row["trips"] for row in data] != [100, 1000, 10000]:
    sys.exit("missing scale")
for row in data:
    if (row["accepted"], row["writes"], row["batches"]) != (54, 18, 24):
        sys.exit("incorrect lifecycle")
    if row["gps_median_ms"] > 16.7 or max(row["load_ms"], row["restore_ms"]) > 1000 or \
            row["csv_ms"] > 2000 or row["peak_kib"] > 131072:
        sys.exit("investigate performance")
PY
    ;;
  *) exit 1 ;;
esac
