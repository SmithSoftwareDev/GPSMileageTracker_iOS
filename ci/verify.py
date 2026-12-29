"""Check the exact parent, permitted CI-only changes and target policy before building."""
from hashlib import sha256
from pathlib import Path
import plistlib
import re
import subprocess

from results import INVENTORY, require

BASE = "ee09d4fd320e442eb13f45d120ca9aceea06385c"
PARENT = "55154c4955b11f1694d3bd3794445698f2e87775"
CONFIG = "29fcef352eb0bfbea93c35b2e7cef267d83ec081"
CONFIG_TREE = "f71899427def0e924c931fd15cc769b6f2e4e675"
SOURCE = "c34124a1a5c99505377bda103a8d54d738a5116c"
TREE = "25cb0307afc6dcb74b3c53aff7be524d8f41af4b"
PUBLISHED = "4ce4c34293d308211ebfe96502a40b2214d6cd6d"
PUBLISHED_TREE = "bfac819d5ab913e84cceb49283499b7e009d7e99"
DEBUG_CONFIG = "18ba7b00bcd5b9f07ec15b35ec69d0a978762010"
DEBUG_TREE = "24df14dfba3d139cc69e4394c96fe6f4c7a1d8ea"
ASSERTION = "6e4be7f89c8827aa45b06200b220d867c168ae56"
ASSERTION_TREE = "5dc66ad551c74e63e7ae9154ca48abd714c0774c"


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def verify():
    for child, parent, tree in (("HEAD", ASSERTION, ASSERTION_TREE),
                                (ASSERTION, DEBUG_CONFIG, DEBUG_TREE),
                                (DEBUG_CONFIG, PUBLISHED, PUBLISHED_TREE),
                                (PUBLISHED, CONFIG, CONFIG_TREE)):
        require(git("show", "-s", "--format=%P", child) == parent, "unexpected or additional parent")
        require(git("rev-parse", parent + "^{tree}") == tree, "parent tree mismatch")
    require(git("diff", "--name-only", PUBLISHED, DEBUG_CONFIG) == "project.yml", "unexpected project edit")
    require(git("diff", "--name-only", DEBUG_CONFIG, ASSERTION) == "NativeTests/ApplicationTests.swift",
            "unexpected test edit")
    changes = [".github/workflows/qualify.yml", "ci/README.md", "ci/apple.sh", "ci/apple_policy.py",
               "ci/diagnostics.py", "ci/graph.py", "ci/test_debug.py", "ci/test_graph.py",
               "ci/test_results.py", "ci/verify.py"]
    require(git("diff", "--name-only", ASSERTION, "HEAD").splitlines() == changes, "unexpected CI diff")
    require(git("show", "-s", "--format=%P", CONFIG) == SOURCE, "unexpected configuration parent")
    require(git("rev-parse", SOURCE + "^{tree}") == TREE, "unexpected application tree")
    require(git("diff", "--name-only", SOURCE, CONFIG) == "project.yml", "unexpected source edit")
    require(git("show", "-s", "--format=%P", SOURCE) == PARENT, "unexpected source parent")
    require(git("show", "-s", "--format=%P", PARENT) == BASE, "unexpected baseline parent")
    require(git("diff", "--name-only", PARENT, SOURCE) == "App/LiveTripTracker.swift", "unexpected app change")
    additions = sorted(["ci/apple_policy.py", ".github/workflows/qualify.yml", "ci/README.md", "ci/verify.py", "ci/inventory.json",
                        "ci/results.py", "ci/test_results.py", "ci/apple.sh", "ci/runner.py",
                        "ci/portable.sh", "ci/xcodegen.py", "ci/evidence.py", "ci/xcresult.py", "ci/test_native.py",
                        "ci/diagnostics.py", "ci/test_diagnostics.py", "ci/toolchain.py", "ci/test_toolchain.py",
                        "ci/graph.py", "ci/test_graph.py", "ci/test_conflicts.py"])
    require(git("diff", "--name-only", CONFIG, PUBLISHED).splitlines() == additions, "unexpected diff")
    require(not git("status", "--porcelain"), "unclean checkout")
    require(all(
        row.startswith("100644 ") for row in git("ls-files", "-s").splitlines()), "unexpected mode")
    require(sha256(Path("ci/inventory.json").read_bytes()).hexdigest() ==
            "4e180ca5db8a324074331dd2a3f9d67239e50203235486ca03dacc927f0daca7", "inventory drift")
    for group, folder in [("portable", "Tests/MilesCoreTests"), ("unit", "NativeTests"), ("ui", "UITests")]:
        ids = []
        for path in Path(folder).glob("*.swift"):
            src = path.read_text()
            cls = re.search(r"final class (\w+): XCTestCase", src).group(1)
            ids.extend(cls + "." + name for name in re.findall(r"^    func (test\w+)\(", src, re.M))
        require(sorted(ids) == INVENTORY[group], "test contract changed")
    original = set(re.findall(r"^- (test\w+)", Path("docs/QUALIFICATION.md").read_text(), re.M))
    require(len(original) == 15 and original <= {x.split(".")[1] for x in INVENTORY["portable"]}, "lost coverage")
    info = plistlib.loads(Path("App/Info.plist").read_bytes())
    require(info["UIBackgroundModes"] == ["location"] and
            {key for key in info if key.endswith("UsageDescription")} == {"NSLocationWhenInUseUsageDescription"},
            "unexpected permissions")
    require((info["CFBundleShortVersionString"], info["CFBundleVersion"]) == ("0.2.0", "2"), "version")
    privacy = plistlib.loads(Path("App/PrivacyInfo.xcprivacy").read_bytes())
    require(privacy["NSPrivacyTracking"] is False and not privacy["NSPrivacyTrackingDomains"] and
            not privacy["NSPrivacyCollectedDataTypes"], "review privacy manifest")
    require(not re.search(r"\.(package|binaryTarget|plugin)\s*\(", Path("Package.swift").read_text()), "dependency")
    for folder in ("App", "Sources"):
        for file in Path(folder).rglob("*.swift"):
            require(not re.search(r"URLSession|URLRequest|WKWebView|CloudKit|requestAlwaysAuthorization|"
                                  r"\b(print|NSLog|os_log)\(", file.read_text()), "review external data flows")
    print("source", SOURCE, TREE, "configuration", DEBUG_CONFIG, DEBUG_TREE, "assertion", ASSERTION, ASSERTION_TREE)
    print("qualification", git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}"))


if __name__ == "__main__":
    verify()
