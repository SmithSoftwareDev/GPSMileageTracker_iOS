"""Synthetic validator contracts. No Apple tool or native XCTest is run here."""
import contextlib
import copy
import io
import unittest

from evidence import load_json
from results import INVENTORY, native
from runner import eligible, select

ID = "11111111-2222-4333-8444-555555555555"
OS = "18.5"
MODEL = "iPhone SE (3rd generation)"
SCHEME = "GPSMileageTracker"
HEADING = 'Available destinations for the "GPSMileageTracker" scheme:'
ROW = "{ platform:iOS Simulator, arch:arm64, id:" + ID + ", OS:18.5, name:" + MODEL + " }"
LISTING = HEADING + "\n  " + ROW


def sample(group):
    """Single plan, bundle, class, device and configuration. All values synthetic."""
    bundle = SCHEME + ("Tests" if group == "unit" else "UITests")
    suite = "ApplicationTests" if group == "unit" else "MileageUITests"
    cases = [dict(nodeType="Test Case", name=name.split(".")[1] + "()",
                  nodeIdentifier=name.replace(".", "/") + "()", result="Passed")
             for name in INVENTORY[group]]
    parent = dict(nodeType="Test Suite", name=suite, result="Passed", children=cases)
    target = dict(nodeType="Test Bundle", name=bundle, result="Passed", children=[parent])
    plan = dict(nodeType="Test Plan", name=SCHEME, result="Passed", children=[target])
    device = dict(deviceName=MODEL, deviceId=ID, modelName=MODEL, platform="iOS Simulator",
                  architecture="arm64", osVersion=OS)
    config = dict(configurationId="1", configurationName="Test Scheme Action")
    tree = dict(testNodes=[plan], devices=[device], testPlanConfigurations=[config])
    totals = dict(passedTests=len(cases), failedTests=0, expectedFailures=0, skippedTests=0)
    run = dict(device=device.copy(), testPlanConfiguration=config.copy(), **totals)
    summary = dict(result="Passed", testFailures=[], totalTestCount=len(cases),
                   devicesAndConfigurations=[run], **totals)
    return tree, summary, [plan, target, parent, cases[0]]


class NativeEvidence(unittest.TestCase):
    def rejected(self, group, tree, summary, status=0):
        with contextlib.redirect_stdout(io.StringIO()) as output, self.assertRaises(ValueError):
            native(group, tree, summary, status, ID, OS)
        self.assertNotIn("PASS ", output.getvalue())
        return output.getvalue()

    def test_exact_groups_and_optional_identifiers(self):
        for group, count in (("unit", 13), ("ui", 12)):
            tree, summary, nodes = sample(group)
            self.assertEqual(len(INVENTORY[group]), count)
            path = []
            for node in nodes:
                path.append(node["name"])
                node.setdefault("nodeIdentifier", node["name"])
                node["nodeIdentifierURL"] = "test://com.apple.xcode/" + "/".join(path)
                node.update(duration="1s", durationInSeconds=1.0, tags=[])
            nodes[2]["children"].reverse()
            self.assertEqual(sorted(native(group, tree, summary, 0, ID, OS)), INVENTORY[group])
            self.rejected("ui" if group == "unit" else "unit", tree, summary)

    def test_no_flat_or_missing_evidence(self):
        for group in ("unit", "ui"):
            tree, summary, nodes = sample(group)
            self.rejected(group, tree, None)
            self.rejected(group, tree, summary, 65)
            self.rejected(group, tree, summary, False)
            self.rejected(group, tree, summary, None)
            self.rejected(group, dict(tree, testNodes=nodes[2]["children"]), summary)
            for bad in (None, [], {}, "", False, 1):
                self.rejected(group, bad, summary)
                self.rejected(group, tree, bad)
                self.rejected(group, dict(tree, testNodes=bad), summary)

    def test_each_hierarchy_level_requires_success(self):
        for group in ("unit", "ui"):
            for level in range(4):
                for state in ("Canceled", "Cancelled", "Interrupted", "Skipped", "Failed", "Expected Failure",
                              "Incomplete", "Running", "Unknown", "passed", "", None, {}, True):
                    with self.subTest(group=group, level=level, state=state):
                        tree, summary, nodes = sample(group)
                        nodes[level]["result"] = state
                        self.rejected(group, tree, summary)
                for key in ("result", "nodeType", "name"):
                    tree, summary, nodes = sample(group)
                    del nodes[level][key]
                    self.rejected(group, tree, summary)

    def test_misattribution(self):
        for group in ("unit", "ui"):
            for level in range(4):
                for key in ("name", "nodeType", "nodeIdentifier", "nodeIdentifierURL"):
                    tree, summary, nodes = sample(group)
                    nodes[level][key] = "Foreign"
                    self.rejected(group, tree, summary)
            tree, summary, nodes = sample(group)
            case = nodes[-1]
            original = case["nodeIdentifier"]
            for value in ("Other/" + original, "Other." + original, original + "/",
                          case["name"], original[:-2], None):
                case["nodeIdentifier"] = value
                self.rejected(group, tree, summary)
            del case["nodeIdentifier"]
            self.rejected(group, tree, summary)

    def test_unexpected_shape(self):
        for group in ("unit", "ui"):
            for level in range(4):
                for value in (None, [], {}, "text", 1, [None]):
                    tree, summary, nodes = sample(group)
                    nodes[level]["children"] = value
                    if level != 3 or value != []:
                        self.rejected(group, tree, summary)
                tree, summary, nodes = sample(group)
                parent, key = (nodes[level - 1], "children") if level else (tree, "testNodes")
                parent[key].append(copy.deepcopy(nodes[level]))
                self.rejected(group, tree, summary)
            tree, summary, nodes = sample(group)
            nodes[3]["children"] = [dict(nodeType="Repetition", result="Failed")]
            self.rejected(group, tree, summary)
            for level in range(3):
                tree, summary, nodes = sample(group)
                nodes[level]["children"] = [dict(name="Extra", nodeType="Test Suite",
                                                  children=nodes[level]["children"], result="Passed")]
                self.rejected(group, tree, summary)

    def test_summary_and_count_consistency(self):
        for group in ("unit", "ui"):
            for field in ("passedTests", "failedTests", "totalTestCount", "skippedTests", "expectedFailures"):
                for level in range(7):
                    for value in (None, False, -1, 3.0, "0", 42):
                        tree, summary, nodes = sample(group)
                        containers = [tree, summary, summary["devicesAndConfigurations"][0], *nodes]
                        containers[level][field] = value
                        self.rejected(group, tree, summary)
                tree, summary, _ = sample(group)
                del summary[field]
                self.rejected(group, tree, summary)
            for key in ("testFailures", "result", "devicesAndConfigurations"):
                tree, summary, _ = sample(group)
                del summary[key]
                self.rejected(group, tree, summary)
            for changes in (dict(testFailures=[{}]), dict(result="Cancelled"), dict(finishTime=1),
                            dict(startTime=3, finishTime=2), dict(interrupted=True)):
                tree, summary, _ = sample(group)
                self.rejected(group, tree, dict(summary, **changes))

    def test_run_binding(self):
        for group in ("unit", "ui"):
            for key in ("architecture", "osVersion", "deviceName", "modelName", "platform", "deviceId"):
                tree, summary, _ = sample(group)
                tree["devices"][0][key] = "Foreign"
                self.rejected(group, tree, summary)
                summary["devicesAndConfigurations"][0]["device"][key] = "Foreign"
                self.rejected(group, tree, summary)
            for key in ("testPlanConfigurations", "devices", "devicesAndConfigurations"):
                tree, summary, _ = sample(group)
                (tree if key in tree else summary)[key] *= 2
                self.rejected(group, tree, summary)
            tree, summary, _ = sample(group)
            tree["testPlanConfigurations"][0]["configurationId"] = "2"
            self.rejected(group, tree, summary)

    def test_failed_parent_lists_individual_failures_safely(self):
        for group in ("unit", "ui"):
            tree, summary, nodes = sample(group)
            for node in nodes:
                node["result"] = "Failed"
            nodes[2]["children"][1].update(result="Failed", children=[{"message": "do not print"}])
            nodes[2]["children"][2].update(name="testUntrusted()", result="Failed")
            expected = "".join("Failed " + name + "\n" for name in INVENTORY[group][:2])
            self.assertEqual(self.rejected(group, tree, summary, 65), expected)
            self.assertEqual(self.rejected(group, tree, None), expected)
            nodes[0]["children"].append(dict(nodeType="Failure Message", name="private"))
            self.assertEqual(self.rejected(group, tree, summary), expected)
            nodes[1]["name"] = "OtherTests"
            self.assertEqual(self.rejected(group, tree, summary), "")

    def test_nonstandard_json(self):
        for raw in ('{"result":"Failed","result":"Passed"}', '{"x":{"a":1,"a":2}}', '[1e999]',
                    'NaN', 'Infinity', '-Infinity', '{}{}', '{'):
            with self.assertRaises(ValueError):
                load_json(raw)


class SimulatorEvidence(unittest.TestCase):
    def test_eligible(self):
        for stage in ("compile", "unit", "ui"):
            eligible(stage, ID, OS, LISTING)
            eligible(stage, ID, OS, "Preamble\n" + LISTING + "\n" +
                     HEADING.replace("Available", "Ineligible") + "\n  { platform:iOS, error:unavailable }")
            eligible(stage, ID, OS, LISTING.replace("18.5", "18.5.0").replace("arch:arm64, ", ""))

    def test_ineligible_wrong_and_ambiguous(self):
        blocked = LISTING.replace("Available", "Ineligible")
        for text in ("", ROW, blocked, HEADING + "\n" + blocked, LISTING + "\n" + blocked,
                     HEADING + "\nerror: " + ID, LISTING + "\n" + ROW, LISTING + "\n" + LISTING,
                     LISTING.replace(SCHEME, "Other"), LISTING.replace(ID, "x" + ID),
                     LISTING.replace("arm64", "x86_64"), LISTING.replace("iOS Simulator", "iOS"),
                     LISTING.replace(OS, "18.6"), LISTING.replace(MODEL, "iPhone 16"),
                     LISTING.replace("id:", "error:"), LISTING.replace("name:", "name:Other, name:"),
                     LISTING.replace("id:", "error:unsupported, id:"), LISTING.replace("OS:", "variant:"),
                     LISTING[:-1], LISTING + "\nwarning " + ID):
            with self.subTest(text=text), self.assertRaises(ValueError):
                eligible("ui", ID, OS, text)

    def test_compact_selection_and_floors(self):
        device = dict(name=MODEL, isAvailable=True, udid=ID,
                      deviceTypeIdentifier="com.apple.CoreSimulator.SimDeviceType.iPhone-SE-3rd-generation")
        def listing(os, *items):
            return {"devices": {"com.apple.CoreSimulator.SimRuntime.iOS-" + os: list(items)}}
        self.assertEqual(select("unit", listing("16-0", device)), (ID, "16.0"))
        self.assertIsNone(select("ui", listing("16-6", device)))
        self.assertEqual(select("ui", listing("17-0", device)), (ID, "17.0"))
        for changes in (dict(isAvailable=False), dict(isAvailable=1), dict(name="Other"),
                        dict(deviceTypeIdentifier="Other"), dict(availabilityError="offline")):
            self.assertIsNone(select("compile", listing("18-5", dict(device, **changes))))
        for bad in (listing("18-5", device, device), listing("18-5", device, dict(device, udid=ID[::-1])),
                    listing("18-5", dict(device, udid="Other")), listing("18.5", device)):
            with self.assertRaises(ValueError):
                select("compile", bad)


if __name__ == "__main__":
    unittest.main()
