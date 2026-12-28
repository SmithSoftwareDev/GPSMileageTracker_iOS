"""Privacy-preserving projections for synthetic multi-producer failures."""
import io
import unittest
import diagnostics as d

PATH = "/Canary/Release-iphoneos/GPSMileageTracker.app/Info.plist"
ERROR = "error: Multiple commands produce '" + PATH + "'\n"
TARGET = "note: Target 'GPSMileageTracker' (project 'GPSMileageTracker') has "
COPY = TARGET + "copy command from '/Canary/Info.plist' to '" + PATH + "'\n"
PROCESS = TARGET + "process command with output '" + PATH + "'\n"


class Conflicts(unittest.TestCase):
    def project(self, text):
        rows, conflict = d.summarize(io.BytesIO(text.encode()), False)
        self.assertTrue(conflict)
        self.assertLessEqual(len(rows), 17)
        out = "\n".join(rows)
        for private in ("Canary", "::", "PASS ", "Bearer", "/", "@", "\x1b", "%", "password"):
            self.assertNotIn(private, out)
        return out

    def test_copy_and_process(self):
        result = self.project(ERROR + COPY + PROCESS)
        self.assertIn("Release-iphoneos | Info.plist", result)
        self.assertIn("adjacent producer 1 | GPSMileageTracker | Copy | input Info.plist", result)
        self.assertIn("adjacent producer 2 | GPSMileageTracker | Process", result)

    def test_duplicate_at_zero_status(self):
        for label in ("Multiple commands produce", "duplicate output file", "warning: duplicate output"):
            self.assertIn("multiple producers", self.project(label + " '/Canary/PrivacyInfo.xcprivacy'"))

    def test_no_note_guessing(self):
        for text in ("", "noise\n" + COPY, "error: no such module SwiftUI\n" + PROCESS):
            self.assertIn("no adjacent producer notes recognized", self.project(ERROR + text))

    def test_unknown_target_or_output(self):
        self.assertIn("unrecognized target", self.project(ERROR + COPY.replace("GPSMileageTracker", "Canary")))
        self.assertIn("different output", self.project(ERROR + PROCESS.replace("Info.plist", "Canary")))

    def test_malformed_and_hostile(self):
        for extra in ("::error::Canary", "\x1b[31mBearer Canary", "PASS Canary", "@password", "Canary" * 8000):
            self.assertIn("multiple producers", self.project(ERROR.replace(PATH, extra) + TARGET + extra))

    def test_directory_and_object(self):
        for leaf, expected in [("", "products directory"), (".app/", "empty product stem"),
                               ("Ledger.o", "Ledger.o"), ("Canary.o", "unrecognized o")]:
            self.assertIn(expected, self.project(ERROR.replace(PATH, "/Canary/Release-iphoneos/" + leaf)))

    def test_multi_block_limit(self):
        result = self.project((ERROR + COPY + PROCESS) * 30 + "error: no such module SwiftUI")
        self.assertIn("additional diagnostics omitted", result)
        self.assertIn("module unavailable", result)

    def test_identical_producers_remain_visible(self):
        self.assertEqual(self.project(ERROR + COPY * 2).count(" | Copy"), 2)

    def test_explicit_task(self):
        note = "note: Target 'GPSMileageTracker' (project 'GPSMileageTracker'): "
        for command in ("MkDir", "Ld", "SwiftCompile", "CpResource", "ProcessInfoPlistFile"):
            result = self.project(ERROR + note + command + " /Canary")
            self.assertIn("GPSMileageTracker | " + command, result)
