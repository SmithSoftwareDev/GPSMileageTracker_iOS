"""Shared checks for the Apple qualification commands. Never echo raw evidence."""
import json
import math
import re

SCHEME = "GPSMileageTracker"
MODEL = "iPhone SE (3rd generation)"
DEVICE_TYPE = "com.apple.CoreSimulator.SimDeviceType.iPhone-SE-3rd-generation"


class EvidenceError(ValueError):
    """A fixed public diagnostic that cannot contain raw runner data."""


def require(ok, reason):
    if not ok:
        raise EvidenceError(reason)


def load_json(raw):
    def unique(entries):
        obj = dict(entries)
        require(len(obj) == len(entries), "duplicate JSON key")
        return obj

    def finite(value):
        number = float(value)
        require(math.isfinite(number), "non-finite JSON value")
        return number

    return json.loads(raw, object_pairs_hook=unique, parse_constant=finite, parse_float=finite)


def version(os):
    require(isinstance(os, str) and re.fullmatch(r"[1-9][0-9]?(?:\.(?:0|[1-9][0-9]?)){1,2}", os),
            "invalid simulator version")
    parts = tuple(map(int, os.split(".")))
    return parts + (0,) * (3 - len(parts))


def check_selection(stage, identifier, os):
    require(stage in ("compile", "unit", "ui"), "unknown stage")
    require(isinstance(identifier, str) and re.fullmatch(
        r"[A-Fa-f0-9]{8}(?:-[A-Fa-f0-9]{4}){3}-[A-Fa-f0-9]{12}", identifier)
        and int(identifier.replace("-", ""), 16), "invalid simulator identifier")
    require(version(os)[0] >= (17 if stage == "ui" else 16), "simulator OS too old")
