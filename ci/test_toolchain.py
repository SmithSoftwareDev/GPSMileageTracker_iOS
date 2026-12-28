"""Synthetic command captures, including the observed Apple compiler banner."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import toolchain as t
from evidence import EvidenceError

DEVELOPER = "/Applications/Xcode_16.4.app/Contents/Developer"
BANNER = "Apple Swift version 6.1.2 (swiftlang-6.1.2.1.2 clang-1700.0.13.5)"
DRIVER = "swift-driver version: 1.120.5"
TRIPLE = "arm64-apple-macosx15.0"
TARGET = "Target: " + TRIPLE
JSON = json.dumps(dict(compilerVersion=BANNER, target=dict(triple=TRIPLE, unversionedTriple="arm64-apple-macosx"),
                       paths=dict(runtimeResourcePath="/Canary")))


def fixture(folder):
    for command, value in {
        "compiler-path": DEVELOPER + "/Toolchains/XcodeDefault.xctoolchain/usr/bin/swiftc",
        "xcode": "Xcode 16.4\nBuild version 16F6", "swift": BANNER + "\n" + TARGET,
        "target-info": JSON, "device-sdk": "18.5", "simulator-sdk": "18.5"
    }.items():
        (folder / (command + ".out")).write_text(value + "\n")
        (folder / (command + ".err")).write_bytes(b"")


class ToolchainTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.anchor = self.folder / "record"
        fixture(self.folder)

    def put(self, name, text):
        (self.folder / name).write_bytes(text if isinstance(text, bytes) else text.encode())

    def identity(self, developer=DEVELOPER, runtime="18.5"):
        return t.identity(self.folder, developer, runtime)

    def rejected(self, name, values, field):
        for value in values:
            with self.subTest(stream=name), self.assertRaisesRegex(EvidenceError, field) as error:
                self.put(name, value)
                self.identity()
            self.assertNotIn("Canary", str(error.exception))
        fixture(self.folder)

    def test_banner_formats(self):
        for lead in ("", DRIVER, DRIVER + " ", DRIVER + "\r\n"):
            for eol in ("\r", "\r\n", "\n"):
                self.put("swift.out", "\ufeff\t \x1b[32m" + lead + BANNER + "\x1b[0m" + eol + TARGET)
                self.assertEqual(self.identity()[2], "6.1.2")

    def test_driver_and_channels(self):
        for out, err in [(BANNER, TARGET), (BANNER + "\n" + TARGET, DRIVER),
                         ("", DRIVER + "\n" + BANNER + "\n" + TARGET), (TARGET, DRIVER + BANNER)]:
            self.put("swift.out", out)
            self.put("swift.err", err)
            self.assertEqual(self.identity()[-1], BANNER)

    def test_no_fixed_swift_version(self):
        for name in ("swift.out", "target-info.out"):
            self.put(name, (self.folder / name).read_text().replace("6.1.2", "6.3.1"))
        self.assertEqual(self.identity()[2], "6.3.1")

    def test_no_partial_compiler_identity(self):
        self.rejected("swift.out", [TARGET, BANNER, DRIVER, "", BANNER + "\n" + BANNER + "\n" + TARGET,
                      BANNER + "\n " + BANNER.replace("6.1", "6.2") + "\n" + TARGET,
                      BANNER + "\n" + TARGET + "\n" + TARGET, BANNER + BANNER + "\n" + TARGET,
                      BANNER.replace("6.1.2 ", "6.1.2.3 ") + "\n" + TARGET], "Swift")
        self.rejected("swift.err", [BANNER, DRIVER + "\n" + DRIVER, TARGET, "Canary"], "Swift")

    def test_reject_unsafe_transforms(self):
        self.rejected("swift.out", [marker + BANNER + "\n" + TARGET for marker in
                      ("::error::Canary", "\u202e", "\x1b[2J", "\x00", "\ufeff\ufeff", "Canary ")], "Swift")
        self.rejected("swift.err", [b"\xff", b" " * (t.LIMIT + 1), DRIVER + " Canary"], "Swift")

    def test_cross_check_identity(self):
        self.rejected("target-info.out", [JSON.replace("6.1.2", "6.2.1"), JSON.replace("1700", "1701"),
                      JSON.replace("15.0", "14.0"), JSON.replace("arm64", "x86_64"),
                      JSON.replace("swiftlang-6", "swiftlang-5")], "Swift")
        self.put("swift.err", DRIVER)
        self.rejected("target-info.err", ["swift-driver version: 1.123.4", "error: Canary"], "Swift")

    def test_invalid_structured_evidence(self):
        self.rejected("target-info.out", ["", "null", "{}", "[]", JSON + JSON, JSON[:-1], '{"a":1,"a":2}',
                      '{"compilerVersion":"Canary",' + JSON[1:], '{"value":NaN,' + JSON[1:],
                      JSON.replace('"triple":', '"moduleTriple":"x86_64-apple-macos","triple":'),
                      JSON.replace("triple", "Triple"), JSON.replace("compilerVersion", "CompilerVersion")], "Swift")

    def test_developer_directory(self):
        for wrong in ("", DEVELOPER.replace("16.4", "26.2"), "/Canary", DEVELOPER + "/.."):
            with self.assertRaisesRegex(EvidenceError, "Xcode"):
                self.identity(developer=wrong)
        self.rejected("compiler-path.out", ["", "/Canary/swiftc", DEVELOPER + "/usr/bin/swiftc",
                      DEVELOPER + t.COMPILER_PATH + "\n" + DEVELOPER + t.COMPILER_PATH], "Swift")

    def test_xcode_fields(self):
        self.rejected("xcode.out", ["", "Xcode 16.4", "Build version 16F6", "Xcode 16.4\nBuild version 16F6 Canary",
                      "Xcode 16.4\nBuild version 16F6\nXcode 16.4", "Xcode 26.2\nBuild version 16F6"], "Xcode")
        self.rejected("xcode.err", ["Build version 16F6", "error: Canary"], "Xcode")

    def test_sdk_alignment(self):
        self.assertEqual(self.identity(runtime="16.0")[3:5], ("18.5", "18.5"))
        for os in ("15.5", "19.0", "18.6", "018.5", "18.5 Canary"):
            with self.assertRaisesRegex(EvidenceError, "simulator"):
                self.identity(runtime=os)
        self.rejected("device-sdk.out", ["", "18.5 Canary", "18.5\n18.5", "18.4"], "SDK")
        self.rejected("simulator-sdk.err", ["18.5", "Canary"], "SDK")

    def test_product_sdk(self):
        from apple_policy import product_sdk
        text = "  platform IOS\n   minos 16.0\n     sdk 18.5\n"
        for platform in ("iphoneos", "iphonesimulator"):
            product_sdk(text, platform, self.folder)
            product_sdk(text.replace("18.5", "18.5.0") * 2, platform, self.folder)
            for bad in [text.replace("18.5", "17.5"), text.replace("sdk", "other"), text + "sdk 18.5\n",
                        text.replace("18.5", "18.5 Canary"), text.replace("18.5", "Canary")]:
                with self.assertRaisesRegex(EvidenceError, "SDK"):
                    product_sdk(bad, platform, self.folder)

    def test_stage_continuity(self):
        def check(stage):
            with contextlib.redirect_stdout(io.StringIO()):
                t.validate(self.folder, DEVELOPER, "18.5", stage, self.anchor)
        with self.assertRaisesRegex(EvidenceError, "missing compile"):
            check("unit")
        check("compile")
        check("unit")
        check("ui")
        with self.assertRaisesRegex(EvidenceError, "already exists"):
            check("compile")
        for name in ("swift.out", "target-info.out"):
            self.put(name, (self.folder / name).read_text().replace("1700", "1701"))
        with self.assertRaisesRegex(EvidenceError, "changed"):
            check("ui")
