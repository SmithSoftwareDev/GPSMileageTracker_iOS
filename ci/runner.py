"""Select an installed SDK and compact simulator without printing simulator IDs."""
import json
import os
from pathlib import Path
import subprocess
import sys


def destination(stage):
    # Only explicit Xcode families with the xcresulttool interface used here.
    apps = ["Xcode_16.4.app", "Xcode_26.2.app", "Xcode_26.1.1.app", "Xcode_26.0.1.app"]
    for app in apps:
        developer = Path("/Applications") / app / "Contents/Developer"
        if not developer.is_dir():
            continue
        env = dict(os.environ, DEVELOPER_DIR=str(developer))
        devices = json.loads(subprocess.check_output(
            ["xcrun", "simctl", "list", "devices", "available", "-j"], env=env))["devices"]
        choices = []
        prefix = "com.apple.CoreSimulator.SimRuntime.iOS-"
        for runtime, instances in devices.items():
            if not runtime.startswith(prefix):
                continue
            version = tuple(map(int, runtime[len(prefix):].split("-")))
            if version[0] < (17 if stage == "ui" else 16):
                continue
            for device in instances:
                if device["name"] == "iPhone SE (3rd generation)" and device["isAvailable"]:
                    choices.append((version, device["udid"]))
        if choices:
            version, udid = min(choices)
            return str(developer), udid, ".".join(map(str, version))
    sys.exit("No approved Xcode and available compact simulator combination")


if __name__ == "__main__":
    print(*destination(sys.argv[1]))
