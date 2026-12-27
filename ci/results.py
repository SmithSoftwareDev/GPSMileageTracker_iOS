"""Accept exactly one complete, successful XCTest run for a locked inventory."""
import json
from pathlib import Path
import re
import sys

from evidence import EvidenceError, load_json
from xcresult import validate

INVENTORY = json.loads(Path(__file__).with_name("inventory.json").read_text())


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def verify(group, results):
    expected = INVENTORY[group]
    require(expected and len(set(expected)) == len(expected), "invalid inventory")
    require(sorted(results) == sorted(expected), "missing, duplicated or unexpected test")
    return results


def portable(log):
    starts, passes = [], []
    for line in log.splitlines():
        if not line.startswith("Test Case "):
            continue
        case = re.fullmatch(r"Test Case '(\w+\.test\w+)' (started|passed|failed|skipped) (.*)", line)
        require(case is not None, "unknown XCTest record")
        name, status, detail = case.groups()
        require(status in ("started", "passed"), "test failed or skipped")
        if status == "passed":
            require(re.fullmatch(r"\(\d+(?:\.\d+)? seconds\)", detail), "missing duration")
            passes.append(name)
        else:
            starts.append(name)
    require("Test Suite 'All tests' passed at " in log, "incomplete run")
    require(f"Executed {len(passes)} tests, with 0 failures (0 unexpected)" in log, "bad count")
    require(not re.search(r"Test Suite .* (failed|skipped) ", log), "suite failed")
    verify("portable", starts)
    return verify("portable", passes)


def native(group, data, summary=None, status=None, identifier=None, os_version=None):
    require(group in ("unit", "ui"), "bad target")
    return validate(group, data, summary, status, identifier, os_version, INVENTORY[group])


def native_cli(group, tests_path, summary_path, status, identifier, os_version):
    # A missing/broken summary must not obscure known individual failures.
    try:
        summary = load_json(Path(summary_path).read_bytes())
    except (OSError, ValueError, RecursionError):
        summary = None
    data = load_json(Path(tests_path).read_bytes())
    return native(group, data, summary, 0 if status == "0" else 1, identifier, os_version)


def coverage(data):
    expected = {path.name for path in Path("Sources/MilesCore").glob("*.swift")}
    seen = set()
    total = covered = 0
    for entry in data["data"]:
        for source in entry["files"]:
            path = Path(source["filename"])
            if path.parent != Path("Sources/MilesCore").resolve():
                continue
            require(path.name in expected - seen, "unexpected core file or duplicate coverage")
            seen.add(path.name)
            lines = source["summary"]["lines"]
            require(0 <= lines["covered"] <= lines["count"] and lines["count"] > 0, "invalid line count")
            covered += lines["covered"]
            total += lines["count"]
    require(expected and expected == seen and covered > 0, "missing core coverage")
    return covered, total


if __name__ == "__main__":
    if sys.argv[1] in ("unit", "ui"):
        try:
            names = native_cli(*sys.argv[1:])
        except EvidenceError as error:
            sys.exit(f"Native evidence rejected: {error}")
        except (ValueError, KeyError, OSError, TypeError, OverflowError, RecursionError):
            sys.exit("Native execution or XCTest evidence rejected")
        print("Verified", sys.argv[1], len(names), "unique passes, zero failed, skipped or expected failures")
    else:
        group, path = sys.argv[1:]
        raw = Path(path).read_text()
        if group == "coverage":
            covered, total = coverage(json.loads(raw))
            print(f"Core line coverage {covered}/{total} ({100 * covered / total:.2f}%)")
            sys.exit(0)
        require(group == "portable", "invalid group")
        names = portable(raw)
    for name in sorted(names):
        print("PASS", name)
