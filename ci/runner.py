"""Select a compact simulator, then independently check scheme eligibility."""
import os
from pathlib import Path
import re
import subprocess
import sys

from evidence import DEVICE_TYPE, MODEL, SCHEME, EvidenceError, check_selection, load_json, require, version

XCODE = ("Xcode_16.4.app", "Xcode_26.2.app", "Xcode_26.1.1.app", "Xcode_26.0.1.app")
PREFIX = "com.apple.CoreSimulator.SimRuntime.iOS-"


def select(stage, data):
    require(stage in ("compile", "unit", "ui"), "unknown stage")
    devices = data["devices"]
    choices = []
    seen = set()
    for runtime, instances in devices.items():
        require(isinstance(instances, list), "invalid simulator list")
        for device in instances:
            identifier = device["udid"].upper()
            require(identifier not in seen, "duplicate simulator identity")
            seen.add(identifier)
            if not runtime.startswith(PREFIX):
                continue
            os_version = runtime[len(PREFIX):].replace("-", ".")
            require(runtime == PREFIX + os_version.replace(".", "-"), "invalid iOS runtime")
            number = version(os_version)
            if number[0] < (17 if stage == "ui" else 16):
                continue
            if (device.get("name") == MODEL and device.get("deviceTypeIdentifier") == DEVICE_TYPE
                    and device.get("isAvailable") is True and not device.get("availabilityError")):
                check_selection(stage, identifier, os_version)
                choices.append((number, identifier, os_version))
    if choices:
        choices.sort()
        require(len(choices) == 1 or choices[0][0] != choices[1][0], "ambiguous compact simulator")
        return choices[0][1:]
    return None


def destination(stage):
    for app in XCODE:
        developer = Path("/Applications") / app / "Contents/Developer"
        if not developer.is_dir():
            continue
        raw = subprocess.check_output(
            ["xcrun", "simctl", "list", "devices", "available", "-j"],
            env=dict(os.environ, DEVELOPER_DIR=str(developer)), stderr=subprocess.DEVNULL)
        choice = select(stage, load_json(raw))
        if choice:
            return str(developer), *choice
    raise EvidenceError("no approved Xcode and compact simulator")


def eligible(stage, identifier, os_version, text):
    """Accept one complete row in the selected scheme's Available section only."""
    check_selection(stage, identifier, os_version)
    heading = f'Available destinations for the "{SCHEME}" scheme:'
    ineligible = f'Ineligible destinations for the "{SCHEME}" scheme:'
    section = None
    found = False
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line == heading:
            require(section is None, "duplicate destination section")
            section = "available"
            continue
        if line == ineligible:
            require(section == "available", "unexpected ineligible section")
            section = "ineligible"
            continue
        require("destinations for the" not in line and "xcodebuild: error:" not in line,
                "unexpected scheme or error")
        if identifier.upper() not in line.upper():
            # Allow Xcode's preamble, placeholders and other device records.
            if section == "available":
                require(re.fullmatch(r"\{[^{}]+\}", line), "unexpected destination text")
            continue
        require(section == "available" and not found and line.upper().count(identifier.upper()) == 1,
                "ambiguous or ineligible simulator")
        require(re.fullmatch(r"\{[^{}]+\}", line), "malformed destination row")
        fields = {}
        for part in line[1:-1].split(","):
            key, sep, value = part.partition(":")
            key, value = key.strip(), value.strip()
            require(sep and key and value and key not in fields, "invalid destination fields")
            fields[key] = value
        require(set(fields) in ({"id", "name", "OS", "platform"},
                                {"id", "name", "OS", "platform", "arch"}), "unexpected destination fields")
        require(fields["id"].upper() == identifier.upper() and fields["platform"] == "iOS Simulator"
                and fields["name"] == MODEL and fields.get("arch", "arm64") == "arm64"
                and version(fields["OS"]) == version(os_version), "wrong simulator destination")
        found = True
    require(found, "no matching eligible destination")


if __name__ == "__main__":
    try:
        if len(sys.argv) == 2:
            print(*destination(sys.argv[1]))
        else:
            stage, identifier, os_version, path = sys.argv[1:]
            eligible(stage, identifier, os_version, Path(path).read_text())
            print("Verified eligible", SCHEME, "iOS Simulator", MODEL, os_version)
    except subprocess.CalledProcessError as error:
        code = error.returncode if error.returncode > 0 else 128 - error.returncode
        print("Simulator enumeration failed with exit", code, file=sys.stderr)
        sys.exit(code)
    except EvidenceError as error:
        sys.exit(f"Simulator evidence rejected: {error}")
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError, OSError, subprocess.SubprocessError):
        sys.exit("Compact simulator selection or scheme eligibility failed")
