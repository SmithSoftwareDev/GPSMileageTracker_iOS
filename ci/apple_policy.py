"""Validate Apple build settings and the actual products without printing host details."""
from pathlib import Path
import plistlib
import re
import shlex
import sys

from evidence import EvidenceError, load_json, require, version
from graph import APP, BUNDLE, INFO, wrapper
from toolchain import NUMBER, sdk as read_sdk


def settings(records, platform, configuration):
    apps = [entry["buildSettings"] for entry in records if entry["target"] == "GPSMileageTracker"]
    require(len(apps) == 1, "expected one application")
    expected = {
        "IPHONEOS_DEPLOYMENT_TARGET": "16.0", "TARGETED_DEVICE_FAMILY": "1",
        "CODE_SIGNING_ALLOWED": "NO", "CODE_SIGNING_REQUIRED": "NO",
        "PLATFORM_NAME": platform, "CONFIGURATION": configuration,
        "ENABLE_TESTABILITY": "YES" if configuration == "Debug" else "NO",
    }
    for name, value in expected.items():
        require(apps[0].get(name) == value, "unexpected " + name)
    require(not apps[0].get("DEVELOPMENT_TEAM"), "unexpected signing team")
    require((platform, configuration) in (("iphoneos", "Release"), ("iphonesimulator", "Debug")),
            "unexpected SDK and configuration")
    require(apps[0].get("SWIFT_VERSION") in ("5", "5.0"), "unexpected Swift language mode")
    conditions = apps[0].get("SWIFT_ACTIVE_COMPILATION_CONDITIONS", "")
    flags = apps[0].get("OTHER_SWIFT_FLAGS", "")
    require(isinstance(conditions, str) and isinstance(flags, str), "malformed Swift settings")
    try:
        tokens = shlex.split(conditions)
        options = shlex.split(flags)
    except ValueError:
        raise EvidenceError("malformed Swift flags") from None
    debug = configuration == "Debug"
    require(all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", t) for t in tokens)
            and ("DEBUG" in tokens) == debug, "unexpected Debug fixture selection")
    require(not any(t in ("-enable-testing", "-disable-testing", "-disable-testable-attr-requires-testable-module",
                          "-DDEBUG", "-D", "-swift-version") for t in options),
            "unexpected Swift testability, language or condition override")


def outputs(records):
    """Check effective expansion, including settings not visible in PBX phase lists."""
    app = next(entry["buildSettings"] for entry in records if entry["target"] == APP)
    required = {
        "PRODUCT_NAME": APP, "PRODUCT_BUNDLE_IDENTIFIER": BUNDLE, "FULL_PRODUCT_NAME": wrapper(APP),
        "WRAPPER_NAME": wrapper(APP), "EXECUTABLE_PATH": wrapper(APP) + "/" + APP,
        "INFOPLIST_PATH": wrapper(APP) + "/Info.plist", "UNLOCALIZED_RESOURCES_FOLDER_PATH": wrapper(APP),
        "GENERATE_INFOPLIST_FILE": "NO", "INFOPLIST_FILE": INFO,
    }
    for field, expected in required.items():
        require(app.get(field) == expected, "unexpected resolved " + field)
    directory = app.get("TARGET_BUILD_DIR")
    require((app.get("CONFIGURATION"), app.get("PLATFORM_NAME")) in (
        ("Debug", "iphonesimulator"), ("Release", "iphoneos")), "unrecognized output configuration")
    suffix = app["CONFIGURATION"] + "-" + app["PLATFORM_NAME"]
    require(isinstance(directory, str) and directory.startswith("/") and directory.endswith("/" + suffix)
            and not any(x in directory for x in ("$", "/../", "//", "/./", "\\", "\n", "\r")),
            "ambiguous resolved output directory")


def manifest(app):
    matches = [p for p in app.rglob("*") if p.name.casefold() == "privacyinfo.xcprivacy"]
    expected = app / "PrivacyInfo.xcprivacy"
    require(matches == [expected] and expected.is_file() and not expected.is_symlink(),
            "missing, duplicate or indirect privacy manifest")
    require(plistlib.loads(expected.read_bytes()) ==
            plistlib.loads(Path("App/PrivacyInfo.xcprivacy").read_bytes()), "privacy manifest drift")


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


def product_sdk(commands, platform, folder):
    name = {"iphoneos": "device-sdk", "iphonesimulator": "simulator-sdk"}[platform]
    expected = version(read_sdk(folder, name, "product SDK"))
    records = [line.split() for line in commands.splitlines() if re.match(r"^\s*sdk\b", line)]
    floors = re.findall(r"^\s*minos\s+(\S+)", commands, re.M)
    require(records and len(records) == len(floors), "missing or ambiguous product SDK")
    for row in records:
        require(len(row) == 2 and re.fullmatch(NUMBER, row[1])
                and version(row[1]) == expected, "product SDK disagrees with selected SDK")


def main():
    mode, platform, path, extra = sys.argv[1:]
    if mode == "settings":
        records = load_json(Path(path).read_bytes())
        settings(records, platform, extra)
        outputs(records)
        print("Checked Swift 5, app testability and DEBUG condition", platform, extra)
        print("Checked product, executable, resources and plist paths", platform, extra)
        print("Checked iOS 16.0, iPhone only, signing disabled", platform, extra)
    elif mode == "product":
        app = Path(path)
        require(not (app / "embedded.mobileprovision").exists(), "unexpected provisioning profile")
        manifest(app)
        commands = Path(extra)
        output = commands.read_text()
        info = plistlib.loads((app / "Info.plist").read_bytes())
        product(info, output, platform)
        require(info["CFBundleExecutable"] == APP and info["CFBundleIdentifier"] == BUNDLE,
                "unexpected packaged identity")
        purpose = "NSLocationWhenInUseUsageDescription"
        require(info[purpose] == plistlib.loads(Path(INFO).read_bytes())[purpose],
                "unexpected location disclosure")
        product_sdk(output, platform, commands.parent)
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
