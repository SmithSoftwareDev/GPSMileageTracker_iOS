import unittest
import contextlib
import io

from results import INVENTORY, coverage, native, portable
from apple_policy import product, settings
from pathlib import Path


class EvidenceTest(unittest.TestCase):
    def test_portable(self):
        cases = INVENTORY["portable"]
        log = "".join(f"Test Case '{name}' started at 00:00\nTest Case '{name}' passed (0.1 seconds)\n"
                      for name in cases)
        log += f"Test Suite 'All tests' passed at 00:01\nExecuted {len(cases)} tests, with 0 failures (0 unexpected)"
        self.assertEqual(portable(log), cases)
        for bad in [log[:-50], log + log, log.replace("passed", "failed", 1),
                    log.replace("passed", "skipped", 1), log.replace(cases[0], cases[1]),
                    log.replace(cases[0], "Unknown.testExample"), log.replace("started", "other", 1)]:
            with self.assertRaises(ValueError):
                portable(bad)

    def test_apple_settings_and_products(self):
        for platform, mode, sdk, mach in [("iphoneos", "Release", "iPhoneOS", "IOS"),
                                          ("iphonesimulator", "Debug", "iPhoneSimulator", "IOSSIMULATOR")]:
            data = dict(IPHONEOS_DEPLOYMENT_TARGET="16.0", TARGETED_DEVICE_FAMILY="1", PLATFORM_NAME=platform,
                        CONFIGURATION=mode, CODE_SIGNING_ALLOWED="NO", CODE_SIGNING_REQUIRED="NO",
                        ENABLE_TESTABILITY="YES" if mode == "Debug" else "NO", SWIFT_VERSION="5.0")
            if mode == "Debug":
                data["SWIFT_ACTIVE_COMPILATION_CONDITIONS"] = "DEBUG"
            def record(values):
                return [{"target": "GPSMileageTracker", "buildSettings": values}]
            settings(record(data), platform, mode)
            for key in list(data) + ["DEVELOPMENT_TEAM"]:
                with self.assertRaises(ValueError):
                    settings(record(dict(data, **{key: "unexpected"})), platform, mode)
            info = dict(MinimumOSVersion="16.0", UIDeviceFamily=[1], CFBundleSupportedPlatforms=[sdk],
                        CFBundleShortVersionString="0.2.0", CFBundleVersion="2", UIBackgroundModes=["location"])
            text = f"  platform {mach}\n    minos 16.0\n      sdk 18.5\n"
            product(info, text, platform)
            for key in info:
                with self.assertRaises(ValueError):
                    product(dict(info, **{key: None}), text, platform)
            for bad in ["", text.replace(mach, "MACOS"), text.replace("16.0", "17.0"),
                        text + "  platform IOS\n    minos 18.0\n"]:
                with self.assertRaises(ValueError):
                    product(info, bad, platform)

    def test_coverage(self):
        files = [{"filename": str(path.resolve()), "summary": {"lines": {"count": 2, "covered": 1}}}
                 for path in Path("Sources/MilesCore").glob("*.swift")]
        self.assertEqual(coverage({"data": [{"files": files}]}), (len(files), len(files) * 2))
        for bad in [files[1:], files + files, []]:
            with self.assertRaises(ValueError):
                coverage({"data": [{"files": bad}]})

    def test_native(self):
        from test_native import sample, ID, OS

        for group in ("unit", "ui"):
            tree, summary, parents = sample(group)

            def validate(items):
                parents[2]["children"] = items
                return native(group, tree, summary, 0, ID, OS)

            nodes = [{"nodeType": "Test Case", "nodeIdentifier": name.replace(".", "/") + "()",
                      "name": name.split(".")[1] + "()", "result": "Passed"} for name in INVENTORY[group]]
            self.assertEqual(validate(nodes), INVENTORY[group])
            for bad in [nodes[:-1], [], nodes + nodes, [nodes[1]] + nodes[1:],
                        [dict(nodes[0], name="testUnknown()")] + nodes[1:]]:
                with self.assertRaises(ValueError):
                    validate(bad)
            for state in ["Skipped", "Failed", "Expected Failure", ""]:
                nodes[0]["result"] = state
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
                    validate(nodes)


if __name__ == "__main__":
    unittest.main()
