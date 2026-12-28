"""Strict single-plan XCTest evidence for the two current XcodeGen targets."""
import math

from evidence import MODEL, SCHEME, EvidenceError, check_selection, require, version

TARGETS = {
    "unit": ("GPSMileageTrackerTests", "ApplicationTests", 13),
    "ui": ("GPSMileageTrackerUITests", "MileageUITests", 12),
}
COUNTS = {"totalTestCount", "passedTests", "failedTests", "skippedTests", "expectedFailures"}
NODE_KEYS = {"name", "nodeType", "result", "nodeIdentifier", "nodeIdentifierURL",
             "children", "duration", "durationInSeconds", "tags"} | COUNTS
SUMMARY_KEYS = {"result", "devicesAndConfigurations", "testFailures", "startTime", "finishTime",
                "environmentDescription", "title", "statistics", "topInsights"} | COUNTS


def single(items):
    require(isinstance(items, list) and len(items) == 1, "expected one result")
    return items[0]


def fields(obj, allowed):
    require(isinstance(obj, dict) and obj.keys() <= allowed, "unexpected result structure")


def counts(obj, size, required=()):
    for key in COUNTS:
        if key in required or key in obj:
            expected = size if key in ("totalTestCount", "passedTests") else 0
            require(type(obj.get(key)) is int and obj[key] == expected, "inconsistent test counts")


def identity(node, kind, name, identifier, path):
    require(isinstance(node, dict) and node.get("nodeType") == kind and node.get("name") == name,
            "wrong test hierarchy or name")
    if kind == "Test Case" or "nodeIdentifier" in node:
        require(node.get("nodeIdentifier") == identifier, "wrong test identifier")
    if "nodeIdentifierURL" in node:
        require(node["nodeIdentifierURL"] == "test://com.apple.xcode/" + "/".join(path),
                "wrong test identifier URL")


def case_identity(case, bundle, suite, expected):
    require(isinstance(case, dict) and isinstance(case.get("name"), str), "missing method")
    name = case["name"]
    full = suite + "." + name.removesuffix("()")
    require(name.endswith("()") and full in expected, "unexpected method")
    identity(case, "Test Case", name, suite + "/" + name, [SCHEME, bundle, suite, name])
    return full


def hierarchy(group, data, diagnostics=False):
    def parent_node(nodes):
        if diagnostics and isinstance(nodes, list):
            # Failure messages may sit alongside a failed suite or bundle.
            nodes = [node for node in nodes if not (
                isinstance(node, dict) and node.get("nodeType") == "Failure Message")]
        return single(nodes)

    bundle, suite, _ = TARGETS[group]
    plan = parent_node(data["testNodes"])
    identity(plan, "Test Plan", SCHEME, SCHEME, [SCHEME])
    target = parent_node(plan["children"])
    identity(target, "Test Bundle", bundle, bundle, [SCHEME, bundle])
    parent = parent_node(target["children"])
    identity(parent, "Test Suite", suite, suite, [SCHEME, bundle, suite])
    require(isinstance(parent.get("children"), list), "missing test cases")
    return plan, target, parent


def report_failures(group, data, expected):
    # Inspect children before evaluating any parent status or aggregate count.
    # Publish only known, unambiguously attributed identities, never issue text.
    try:
        _, _, parent = hierarchy(group, data, diagnostics=True)
    except (ValueError, TypeError, KeyError):
        return
    bundle, suite, _ = TARGETS[group]
    seen = set()
    for case in parent["children"]:
        try:
            name = case_identity(case, bundle, suite, expected)
        except (ValueError, TypeError, KeyError):
            continue
        state = case.get("result")
        if state in ("Failed", "Skipped", "Expected Failure", "Canceled", "Cancelled", "Interrupted"):
            if (name, state) not in seen:
                print(state, name)
                seen.add((name, state))


def successful(node, size):
    fields(node, NODE_KEYS)
    require(node.get("result") == "Passed", "unsuccessful or incomplete node")
    counts(node, size)
    if "durationInSeconds" in node:
        number = node["durationInSeconds"]
        require(type(number) in (int, float) and math.isfinite(number) and number >= 0, "invalid duration")
    if "duration" in node:
        require(isinstance(node["duration"], str) and node["duration"].strip(), "invalid duration")
    if "tags" in node:
        require(isinstance(node["tags"], list) and all(isinstance(tag, str) for tag in node["tags"]),
                "invalid test tags")


def check_run(data, summary, identifier, os_version, size):
    fields(summary, SUMMARY_KEYS)
    require(summary.get("result") == "Passed" and summary.get("testFailures") == [],
            "unsuccessful test summary")
    counts(summary, size, COUNTS)
    if "title" in summary:
        require(summary["title"] == "Test - " + SCHEME, "wrong test action")
    for key in ("statistics", "topInsights"):
        if key in summary:
            require(isinstance(summary[key], list), "invalid summary metadata")
    if "startTime" in summary or "finishTime" in summary:
        start, finish = summary.get("startTime"), summary.get("finishTime")
        require(all(type(v) in (int, float) and math.isfinite(v) for v in (start, finish))
                and 0 < start <= finish, "invalid run interval")
    run = single(summary.get("devicesAndConfigurations"))
    fields(run, {"device", "testPlanConfiguration", "result"} | COUNTS)
    require(run.get("result", "Passed") == "Passed", "device run failed")
    counts(run, size, COUNTS - {"totalTestCount"})
    device = single(data.get("devices"))
    fields(device, {"deviceId", "deviceName", "modelName", "osVersion", "architecture", "platform",
                    "osBuildNumber"})
    if "osBuildNumber" in device:
        require(isinstance(device["osBuildNumber"], str) and device["osBuildNumber"].strip(),
                "invalid OS build")
    require(run.get("device") == device and isinstance(device.get("deviceId"), str)
            and device["deviceId"].upper() == identifier.upper()
            and device.get("platform") == "iOS Simulator" and device.get("architecture") == "arm64"
            and device.get("deviceName") == device.get("modelName") == MODEL
            and version(device.get("osVersion")) == version(os_version), "wrong test device")
    config = single(data.get("testPlanConfigurations"))
    fields(config, {"configurationId", "configurationName"})
    require(all(isinstance(config.get(key), str) and config[key].strip()
                for key in ("configurationId", "configurationName"))
            and config == run.get("testPlanConfiguration"), "inconsistent test configuration")


def validate(group, data, summary, status, identifier, os_version, expected):
    require(group in TARGETS, "invalid test group")
    report_failures(group, data, expected)
    require(type(status) is int and status == 0, "unsuccessful test command")
    check_selection(group, identifier, os_version)
    bundle, suite, size = TARGETS[group]
    require(len(set(expected)) == len(expected) == size, "invalid native inventory")
    fields(data, {"testNodes", "devices", "testPlanConfigurations", "result"} | COUNTS)
    require(data.get("result", "Passed") == "Passed", "failed run")
    counts(data, size)
    try:
        parents = hierarchy(group, data)
    except KeyError:
        raise EvidenceError("incomplete hierarchy") from None
    for parent in parents:
        successful(parent, size)
    names = []
    for case in parents[-1]["children"]:
        names.append(case_identity(case, bundle, suite, expected))
        successful(case, 1)
        require(case.get("children", []) == [], "unexpected test child or repetition")
    require(sorted(names) == sorted(expected), "incomplete, duplicated or unexpected methods")
    check_run(data, summary, identifier, os_version, size)
    return names
