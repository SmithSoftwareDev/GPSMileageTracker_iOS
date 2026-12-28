"""Synthetic privacy and completeness controls. No real credentials or paths."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest

import diagnostics as d


class DiagnosticTests(unittest.TestCase):
    def render(self, text, failed=True):
        rows, conflict = d.summarize(io.BytesIO(text if isinstance(text, bytes) else text.encode()), failed)
        output = "\n".join(rows)
        self.assertTrue(output.isascii())
        self.assertLessEqual(len(rows), 17)
        self.assertLessEqual(len(output), 3700)
        for disallowed in ("Canary", "::", "/", "\\", "PASS ", "\x1b", "%", "@"):
            self.assertNotIn(disallowed, output)
        self.assertEqual(conflict or failed, bool(output))
        return output

    def test_swift_and_related_note(self):
        text = self.render("SwiftCompile normal arm64\n/a/LiveTripTracker.swift:29:92: "
                           "error: main actor-isolated property 'applicationState' Canary\n"
                           "/a/MilesStore.swift:3:1: note: Canary")
        self.assertIn("SwiftCompile | LiveTripTracker.swift:29:92 | actor isolation violation", text)
        self.assertIn("applicationState", text)
        self.assertIn("MilesStore.swift:3:1 | related compiler note", text)

    def test_known_sources_only(self):
        for src in d.SOURCES:
            self.assertIn(src + ".swift:2", self.render(src + ".swift:2: error: Canary"))
        for name in ("Canary", "CanaryLiveTripTracker", "Canary.MilesStore", "Canary-TripCSV"):
            self.assertNotIn(".swift", self.render(name + ".swift:1:3: error: Canary"))
        self.assertNotIn(".swift", self.render("TripCSV.swift:1234567:45: error: Canary"))

    def test_linker_and_command_context(self):
        text = self.render("Ld /Canary\nUndefined symbols for architecture arm64:\n"
                           "  _Canary, referenced from /Canary\nclang: error: linker command failed with exit code 1")
        self.assertIn("Ld | undefined linker symbols | arm64", text)
        self.assertIn("link command failed", text)

    def test_compiler_categories(self):
        for sample, reason in [
            ("no such module 'SwiftUI'", "module unavailable"),
            ("type 'Canary' does not conform to protocol", "protocol requirement"),
            ("cannot convert value of type", "incompatible types"),
            ("'Canary' is only available in iOS 17", "API availability"),
            ("ambiguous use of 'Canary'", "ambiguous"),
            ("generic parameter could not be inferred", "inference failed"),
            ("the compiler is unable to type-check this expression", "complexity limit"),
            ("compile command failed due to signal 9", "crash or signal"),
            ("missing argument for parameter", "argument mismatch"),
            ("non-Sendable type", "concurrency safety"),
        ]:
            with self.subTest(reason=reason):
                self.assertIn(reason, self.render("<unknown>:0: error: " + sample))

    def test_build_system_and_project_errors(self):
        for sample, reason in [
            ("Error: Invalid spec project.yml", "project specification"),
            ("xcodebuild: error: Unable to read project", "scheme or project"),
            ("error: Multiple commands produce /Canary/Info.plist", "multiple producers"),
            ("error: Build input file cannot be found", "missing build input"),
            ("error: Signing for Canary requires a development team", "signing"),
            ("error: invalid property list", "property list"),
            ("error: invalid PrivacyInfo.xcprivacy", "privacy manifest"),
            ("error: database is locked", "database failure"),
            ("error: Sandbox: deny file-read-data /Canary", "access denied"),
            ("error: No space left on device", "storage exhausted"),
            ("error: Unable to find a destination", "destination unavailable"),
            ("ld: framework 'Canary' not found", "link dependency missing"),
            ("ld: duplicate symbol _Canary", "duplicate linker symbols"),
            ("Testing failed: Canary", "test execution failed"),
        ]:
            with self.subTest(reason=reason):
                self.assertIn(reason, self.render(sample))

    def test_no_public_payload(self):
        for payload in ["Authorization: Bearer Canary", "Canary=Canary", "https:" + "//Canary:Canary@Canary",
                        "Canary" + chr(64) + "Canary.example", "Canary.swift:3:7: error:",
                        "-----BEGIN Canary-----", "Canary /tmp/Canary", "::error file=Canary::PASS Canary",
                        "\r::add-mask::Canary", "%0A::warning::Canary", "\u202eCanary", "\x00Canary"]:
            self.assertEqual("unclassified error", self.render("error: " + payload).splitlines()[0])

    def test_invalid_bytes_and_ansi(self):
        self.assertIn("module unavailable", self.render(b"\xfferror: no such module SwiftUI"))
        text = self.render(b"\xff\x1b[31mTripCSV.swift:1:5: error:\x1b[0m cannot find Canary in scope\x00")
        self.assertIn("TripCSV.swift:1:5 | unresolved declaration", text)

    def test_long_line_across_read_boundaries(self):
        for shift in range(1, 50, 4):
            text = self.render("x" * (d.WINDOW * 3 - shift) + "/TripCSV.swift:2:1: error: no such module SwiftUI")
            self.assertIn("TripCSV.swift:2:1 | module unavailable", text)

    def test_primary_after_cascade(self):
        text = self.render("** BUILD FAILED **\n" * 100 + "warning: Canary\n" * 500 +
                           "".join(f"TripCSV.swift:{n}: error: Canary\n" for n in range(1, 100)) +
                           "ld: Undefined symbols for architecture arm64:\n")
        self.assertTrue(text.startswith("undefined linker symbols"))
        self.assertIn("additional diagnostics omitted", text)
        self.assertIn("TripCSV.swift:1 ", text)

    def test_duplicates_and_primary_before_flood(self):
        text = self.render("error: no such module SwiftUI\n" * 200 +
                           "".join(f"TripCSV.swift:{n}: error: cannot assign\n" for n in range(1, 500)))
        self.assertEqual(1, text.count("module unavailable"))
        self.assertIn("TripCSV.swift:1 ", text)
        self.assertIn("TripCSV.swift:499 ", text)

    def test_empty_or_unfamiliar_failure(self):
        self.assertEqual(self.render(b""), "no recognized diagnostic")
        self.assertEqual(self.render("ProcessInfoPlistFile /Canary"), "no recognized diagnostic | last phase ProcessInfoPlistFile")
        self.assertEqual(self.render("error: Canary"), "unclassified error")

    def test_conflicting_success(self):
        for sample in ["error: Canary", "** BUILD FAILED **", "** TEST FAILED **", "** TEST CANCELLED **",
                       "xcodebuild: error: Canary", "Models.swift:1: error: Canary", "fatal error: Canary"]:
            self.assertTrue(self.render(sample, False))

    def test_success_is_silent(self):
        for sample in ["", "warning: Canary", "Executed 12 tests, 0 failures", "** BUILD SUCCEEDED **",
                       "SwiftCompile /Canary", "swift-driver version: 1.120.5", "no error: Canary"]:
            self.assertEqual(self.render(sample, False), "")

    def test_failed_command_list(self):
        message = ("The following build commands failed:\n"
                   " SwiftDriver Compilation Canary\n Ld /Canary\n Ld /Canary\n")
        self.assertIn("failed command types | SwiftDriver Ld", self.render(message, False))

    def test_separate_stdout_and_stderr(self):
        for streams in [(b"", b"error: cannot convert Canary"), (b"error: cannot convert Canary", b"")]:
            rows, _ = d.summarize(io.BytesIO(streams[0]), True, io.BytesIO(streams[1]))
            self.assertEqual(rows, ["incompatible types"])

    def test_version_projection(self):
        from test_toolchain import DEVELOPER, DRIVER, fixture
        from toolchain import validate, EvidenceError
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            fixture(folder)
            (folder / "swift.err").write_text(DRIVER)
            with contextlib.redirect_stdout(io.StringIO()) as output:
                validate(folder, DEVELOPER, "18.5", "compile", folder / "record")
            self.assertEqual(output.getvalue(), "Xcode 16.4\nXcode build 16F6\nSwift 6.1.2\niOS SDK 18.5\n"
                             "simulator SDK 18.5\nSwift host arm64-apple-macosx15.0\n")
            for bad in ["Canary", "18.5\n18.5", "18.5 Canary", "18.5\n17.5"]:
                (folder / "simulator-sdk.out").write_text(bad)
                with contextlib.redirect_stdout(io.StringIO()) as output, self.assertRaisesRegex(EvidenceError, "SDK"):
                    validate(folder, DEVELOPER, "18.5", "unit", folder / "record")
                self.assertEqual(output.getvalue(), "")
