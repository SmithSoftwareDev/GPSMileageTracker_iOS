"""Accept exactly one complete, successful XCTest run for a locked inventory."""
import json
from pathlib import Path
import re
import sys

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


def native(group, data):
    require(group in ("unit", "ui"), "bad target")
    results = []

    def visit(node, parent=""):
        kind = node.get("nodeType", "")
        if kind == "Test Case":
            path = node.get("nodeIdentifier", "").rstrip("/").split("/")
            if len(path) > 1:
                owner, method = path[-2:]
            else:
                owner, method = parent, node["name"]
            name = owner.split(".")[-1] + "." + method.removesuffix("()")
            require(name.split(".")[-1] == node["name"].removesuffix("()"), "inconsistent name")
            if name in INVENTORY[group] and node["result"] in ("Failed", "Skipped", "Expected Failure"):
                print(node["result"], name)
            require(node["result"] == "Passed", "test failed or skipped")
            results.append(name)
        else:
            require(node.get("result") not in ("Failed", "Skipped", "Expected Failure"), "suite incomplete")
        for child in node.get("children", []):
            visit(child, node.get("name", ""))

    for node in data["testNodes"]:
        visit(node)
    return verify(group, results)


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
    group, path = sys.argv[1:]
    raw = Path(path).read_text()
    if group == "coverage":
        covered, total = coverage(json.loads(raw))
        print(f"Core line coverage {covered}/{total} ({100 * covered / total:.2f}%)")
        sys.exit(0)
    for name in sorted(portable(raw) if group == "portable" else native(group, json.loads(raw))):
        print("PASS", name)
