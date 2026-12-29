"""Synthetic controls for app configuration, product sequencing and Swift diagnostic projection."""
import io
import unittest
from pathlib import Path

from apple_policy import settings
from diagnostics import summarize
from evidence import EvidenceError
import graph
from test_graph import fixture


class DebugPolicy(unittest.TestCase):
    def generated(self, name="Debug"):
        raw, objects, targets, _ = fixture()
        def config(owner):
            refs = objects[owner["buildConfigurationList"]]["buildConfigurations"]
            return next(objects[r]["buildSettings"] for r in refs if objects[r]["name"] == name)
        return raw, config(objects[targets[graph.APP]]), config(objects[raw["rootObject"]])

    def test_explicit_testability_even_if_preset_matches(self):
        for name, flag in (("Debug", "YES"), ("Release", "NO")):
            raw, app, project = self.generated(name)
            project["ENABLE_TESTABILITY"] = flag
            del app["ENABLE_TESTABILITY"]
            with self.assertRaisesRegex(EvidenceError, "target testability"):
                graph.validate(raw)

    def test_overrides_take_precedence(self):
        for name, flag in (("Debug", "NO"), ("Release", "YES")):
            raw, _, project = self.generated(name)
            project["ENABLE_TESTABILITY"] = flag
            graph.validate(raw)

    def test_conditional_testability_rejected(self):
        for field in ("SWIFT_ACTIVE_COMPILATION_CONDITIONS", "ENABLE_TESTABILITY", "OTHER_SWIFT_FLAGS"):
            raw, app, _ = self.generated()
            app[field + "[sdk=iphonesimulator*]"] = "NO"
            with self.assertRaisesRegex(EvidenceError, "conditional"):
                graph.validate(raw)

    def test_flag_representations(self):
        for value in ("DEBUG", ["DEBUG"], "$(inherited) DEBUG", ["$(inherited)", "DEBUG"]):
            raw, app, _ = self.generated()
            app["SWIFT_ACTIVE_COMPILATION_CONDITIONS"] = value
            graph.validate(raw)

    def test_fixture_mode_is_explicit(self):
        for value in ("", "NOT_DEBUG", None, "$(inherited)", ["DEBUG", 1]):
            raw, app, project = self.generated()
            app["SWIFT_ACTIVE_COMPILATION_CONDITIONS"] = value
            project["SWIFT_ACTIVE_COMPILATION_CONDITIONS"] = "DEBUG"
            with self.assertRaisesRegex(EvidenceError, "fixture condition"):
                graph.validate(raw)
        raw, app, _ = self.generated("Release")
        app["SWIFT_ACTIVE_COMPILATION_CONDITIONS"] = "DEBUG"
        with self.assertRaisesRegex(EvidenceError, "fixture condition"):
            graph.validate(raw)

    def check_resolved(self, debug=True, **changes):
        config, sdk = ("Debug", "iphonesimulator") if debug else ("Release", "iphoneos")
        values = dict(IPHONEOS_DEPLOYMENT_TARGET="16.0", TARGETED_DEVICE_FAMILY="1",
                      CODE_SIGNING_ALLOWED="NO", CODE_SIGNING_REQUIRED="NO",
                      CONFIGURATION=config, PLATFORM_NAME=sdk, SWIFT_VERSION="5.0",
                      ENABLE_TESTABILITY="YES" if debug else "NO")
        if debug:
            values["SWIFT_ACTIVE_COMPILATION_CONDITIONS"] = "DEBUG"
        values.update(changes)
        settings([{"target": graph.APP, "buildSettings": values}], sdk, config)

    def test_effective_debug_release(self):
        self.check_resolved(SWIFT_ACTIVE_COMPILATION_CONDITIONS="DEBUG DEBUG")
        self.check_resolved(False)
        for debug in (True, False):
            for value in (None, False, "NO" if debug else "YES", "YES NO"):
                with self.assertRaisesRegex(EvidenceError, "ENABLE_TESTABILITY"):
                    self.check_resolved(debug, ENABLE_TESTABILITY=value)

    def test_resolved_condition_and_language(self):
        for flags in ("NOTDEBUG", "$(inherited)", "", "DEBUG '", ["DEBUG"], "DEBUG=0"):
            with self.assertRaises(EvidenceError):
                self.check_resolved(SWIFT_ACTIVE_COMPILATION_CONDITIONS=flags)
        with self.assertRaises(EvidenceError):
            self.check_resolved(False, SWIFT_ACTIVE_COMPILATION_CONDITIONS="DEBUG")
        with self.assertRaises(EvidenceError):
            self.check_resolved(SWIFT_VERSION="6.0")

    def test_no_hidden_testability_switch(self):
        for option in ("-enable-testing", "-disable-testing", "-DDEBUG", "-D DEBUG",
                       "-disable-testable-attr-requires-testable-module", "-swift-version 6"):
            with self.assertRaises(EvidenceError):
                self.check_resolved(False, OTHER_SWIFT_FLAGS=option)

    def test_product_validation_precedes_next_build(self):
        script = Path("ci/apple.sh").read_text()
        markers = ["build device -configuration", "check_product Release-iphoneos",
                   "check_settings \"$target\" iphonesimulator Debug", "build simulator -configuration",
                   "check_product Debug-iphonesimulator"]
        indexes = [script.index(marker) for marker in markers]
        self.assertEqual(indexes, sorted(indexes))


class CompilerDiagnostics(unittest.TestCase):
    def review(self, text, failed=True):
        rows, contradiction = summarize(io.BytesIO(text.encode()), failed)
        result = "\n".join(rows)
        self.assertLessEqual(len(rows), 17)
        for marker in ("Canary", "/", "@", "::", "PASS ", "token=", "\x1b"):
            self.assertNotIn(marker, result)
        self.assertEqual(bool(result), failed or contradiction)
        return result

    def test_testability_specific(self):
        for text in ("module 'GPSMileageTracker' was not compiled for testing",
                     "module Canary built without -enable-testing"):
            out = self.review("/Canary/ApplicationTests.swift:3:18: error: " + text, False)
            self.assertIn("ApplicationTests.swift:3:18 | module not compiled for testing", out)

    def test_import_failure_does_not_assume_testability(self):
        for text in ("no such module 'GPSMileageTracker'", "Canary", "@testable import rejected"):
            out = self.review("ApplicationTests.swift:3:18: error: " + text)
            self.assertIn("testable import failed - check upstream module", out)
            self.assertNotIn("not compiled for testing", out)

    def test_upstream_module(self):
        self.assertIn("module dependency failed", self.review("error: could not build module 'Canary'"))
        self.assertIn("module unavailable", self.review("error: no such module CoreLocation"))
        self.assertIn("SDK or compiler module incompatibility",
                      self.review("error: module compiled with Swift Canary cannot be imported"))

    def test_witness_severities(self):
        issue = "main actor-isolated method cannot be used to satisfy nonisolated protocol requirement"
        for kind, reason in (("error", "actor isolation conformance error"),
                             ("warning", "actor conformance warning"),
                             ("note", "related compiler note - actor isolation")):
            msg = "LiveTripTracker.swift:124:10: " + kind + ": " + issue
            self.assertIn(reason, self.review(msg))
            self.assertEqual(bool(self.review(msg, False)), kind == "error")

    def test_context_only_note(self):
        for text in ("add @preconcurrency to the CLLocationManagerDelegate conformance",
                     "add nonisolated to locationManager"):
            note = self.review("LiveTripTracker.swift:20:58: note: " + text)
            self.assertIn("related compiler note - actor isolation", note)
            self.assertNotIn("conformance error", note)

    def test_source_echo_is_not_an_error(self):
        line = "func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {"
        for prefix in ("", "131 |   ", " 5 |  "):
            out = self.review("SwiftCompile normal arm64\n" + prefix + line)
            self.assertNotIn("unclassified error", out)
            self.assertNotIn("CLLocationManager", out)
        self.assertIn("unclassified error", self.review("LiveTripTracker.swift:131:10: error: Canary"))

    def test_sdk_declaration_is_not_an_actor_error(self):
        out = self.review("/Canary/CoreLocation.swiftinterface:4:8: error: "
                          "type 'CLLocationManager' does not conform to protocol 'LocationDriver'", False)
        self.assertIn("SDK declaration or protocol mismatch", out)
        self.assertNotIn("actor", out)
        self.assertIn("API availability", self.review("error: CLLocationManager is only available in iOS 18"))
        self.assertIn("SDK declaration or protocol mismatch",
                      self.review("error: requires that FileProtectionType conform to Equatable"))

    def test_privacy_and_budget_under_cascades(self):
        text = "LiveTripTracker.swift:135:10: note: add nonisolated /Canary\n" * 250
        text += "".join("Models.swift:%d:1: error: cannot convert /Canary\n" % i for i in range(1, 160))
        text += ("SwiftEmitModule normal arm64\n/Canary/ApplicationTests.swift:3:18: error: "
                 "module 'GPSMileageTracker' was not compiled for testing token=Canary ::error::PASS Canary")
        out = self.review(text)
        self.assertTrue(out.startswith("SwiftEmitModule | ApplicationTests.swift:3:18 | module not compiled for testing"))
        self.assertIn("additional diagnostics omitted", out)
