"""Validate Apple build settings and the actual products without printing host details."""
from pathlib import Path
import plistlib
import re
import sys

from evidence import EvidenceError, load_json, require


def settings(records, platform, configuration):
    apps = [entry["buildSettings"] for entry in records if entry["target"] == "GPSMileageTracker"]
    require(len(apps) == 1, "expected one application")
    expected = {
        "IPHONEOS_DEPLOYMENT_TARGET": "16.0", "TARGETED_DEVICE_FAMILY": "1",
        "CODE_SIGNING_ALLOWED": "NO", "CODE_SIGNING_REQUIRED": "NO",
        "PLATFORM_NAME": platform, "CONFIGURATION": configuration
    }
    for name, value in expected.items():
        require(apps[0].get(name) == value, "unexpected " + name)
    require(not apps[0].get("DEVELOPMENT_TEAM"), "unexpected signing team")


def product(info, commands, platform):
    sdk, mach = {"iphoneos": ("iPhoneOS", "IOS"),
                 "iphonesimulator": ("iPhoneSimulator", "IOSSIMULATOR")}[platform]
    require(info["MinimumOSVersion"] == "16.0" and info["UIDeviceFamily"] == [1], "unexpected OS or family")
    require(info["CFBundleSupportedPlatforms"] == [sdk], "wrong product platform")
    require((info["CFBundleShortVersionString"], info["CFBundleVersion"]) == ("0.2.0", "2"), "wrong build")
    require(info["UIBackgroundModes"] == ["location"], "unexpected background capability")
    floors = re.findall(r"^\s*minos\s+(\S+)", commands, re.M)
    platforms = re.findall(r"^\s*platform\s+(\S+)", commands, re.M)
    require(floors and len(floors) == len(platforms) and set(floors) <= {"16.0", "16.0.0"}
            and set(platforms) == {mach}, "unexpected executable platform or minimum OS")


def main():
    mode, platform, path, extra = sys.argv[1:]
    if mode == "settings":
        settings(load_json(Path(path).read_bytes()), platform, extra)
        print("Checked iOS 16.0, iPhone only, signing disabled", platform, extra)
    elif mode == "product":
        app = Path(path)
        require(not (app / "embedded.mobileprovision").exists(), "unexpected provisioning profile")
        require(plistlib.loads((app / "PrivacyInfo.xcprivacy").read_bytes()) ==
                plistlib.loads(Path("App/PrivacyInfo.xcprivacy").read_bytes()), "privacy manifest drift")
        product(plistlib.loads((app / "Info.plist").read_bytes()), Path(extra).read_text(), platform)
        print("Checked product, manifest and executable", platform, "0.2.0 (2), iPhone, iOS 16.0")
    else:
        sys.exit("invalid check")


if __name__ == "__main__":
    try:
        main()
    except EvidenceError as error:
        sys.exit(f"Apple policy rejected: {error}")
    except (ValueError, OSError, TypeError, KeyError, RecursionError, plistlib.InvalidFileException):
        sys.exit("Unreadable Apple settings or product evidence")
