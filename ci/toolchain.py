"""Project a small, consistent public identity from private Apple tool probes."""
import os
from pathlib import Path
import re
import sys

from evidence import EvidenceError, load_json, require, version
from runner import XCODE

LIMIT = 65536
NUMBER = r"[1-9][0-9]?(?:\.(?:0|[1-9][0-9]?)){1,2}"
DRIVER = re.compile(r"swift-driver version:[ \t]+([1-9][0-9]?(?:\.[0-9]{1,5}){1,3})")
COMPILER = re.compile(r"Apple Swift version (" + NUMBER + r") "
                      r"\(swiftlang-([0-9]{1,5}(?:\.[0-9]{1,5}){1,6}) clang-[0-9]{1,5}(?:\.[0-9]{1,5}){1,6}\)")
HOST = re.compile(r"arm64-apple-macosx" + NUMBER)
COLOR = re.compile(r"\x1b\[(?:[0-9]{1,2}(?:;[0-9]{1,2}){0,3})?m")
COMPILER_PATH = "/Toolchains/XcodeDefault.xctoolchain/usr/bin/swiftc"


def read(folder, name, field):
    try:
        with (folder / name).open("rb") as stream:
            raw = stream.read(LIMIT + 1)
    except OSError:
        raise EvidenceError(field + " missing capture")
    require(len(raw) <= LIMIT, field + " capture too large")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeError:
        raise EvidenceError(field + " invalid encoding")


def lines(text, field):
    # Normalize record boundaries only. Never join fragments across streams
    # or remove controls embedded in numbers, words or paths.
    result = []
    for raw in re.split(r"\r\n?|\n", text):
        line = raw.strip(" \t")
        if not line:
            continue
        require(len(line) <= 512, field + " record too long")
        line = re.sub(r"^(?:" + COLOR.pattern + r")+|(?:" + COLOR.pattern + r")+$", "", line).strip(" \t")
        require(re.fullmatch(r"[\t -~]+", line), field + " unexpected characters or controls")
        result.append(line)
        require(len(result) <= 8, field + " too many records")
    return result


def one(items, field):
    require(items, field + " missing")
    require(len(items) == 1, field + " duplicate or conflicting records")
    return items[0]


def stdout(folder, name, field):
    require(not lines(read(folder, name + ".err", field), field), field + " unexpected stderr")
    return lines(read(folder, name + ".out", field), field)


def xcode(folder, developer):
    rows = stdout(folder, "xcode", "Xcode")
    releases = [row[6:] for row in rows if row.startswith("Xcode ")]
    builds = [row[14:] for row in rows if row.startswith("Build version ")]
    require(len(rows) == len(releases) + len(builds), "Xcode unexpected record")
    release = one(releases, "Xcode version")
    build = one(builds, "Xcode build")
    require(re.fullmatch(NUMBER, release), "Xcode malformed version")
    require(re.fullmatch(r"[1-9][0-9]{0,2}[A-Z][0-9]{1,5}[a-z]?", build), "Xcode malformed build")
    app = "Xcode_" + release + ".app"
    require(app in XCODE and developer == "/Applications/" + app + "/Contents/Developer",
            "Xcode version disagrees with selected developer directory")
    found = one(stdout(folder, "compiler-path", "Swift compiler path"), "Swift compiler path")
    require(found in {developer + COMPILER_PATH, str(Path(developer).resolve()) + COMPILER_PATH},
            "Swift compiler outside selected default toolchain")
    return release, build


def swift_json(folder):
    field = "Swift target info"
    stderr = lines(read(folder, "target-info.err", field), field)
    driver = None
    if stderr:
        driver = DRIVER.fullmatch(one(stderr, "Swift target info stderr"))
        require(driver, "Swift target info unexpected stderr")
    raw = read(folder, "target-info.out", field)
    require(raw.strip(), "Swift target info missing JSON")
    try:
        doc = load_json(raw)
    except (ValueError, RecursionError):
        raise EvidenceError("Swift target info invalid JSON or duplicate key")
    require(isinstance(doc, dict), "Swift target info expected object")
    compiler = doc.get("compilerVersion")
    require(isinstance(compiler, str) and compiler, "Swift target info missing compilerVersion")
    match = COMPILER.fullmatch(compiler)
    require(match, "Swift target info malformed Apple compiler identity")
    require(match[1].split(".")[:2] == match[2].split(".")[:2], "Swift compiler and swiftlang series disagree")
    target = doc.get("target")
    require(isinstance(target, dict) and isinstance(target.get("triple"), str), "Swift target info missing triple")
    triple = target["triple"]
    require(HOST.fullmatch(triple), "Swift target info expected arm64 macOS host")
    if "unversionedTriple" in target:
        require(target["unversionedTriple"] == "arm64-apple-macosx", "Swift unversioned triple disagrees")
    if "moduleTriple" in target:
        require(target["moduleTriple"] in ("arm64-apple-macos", "arm64-apple-macosx"),
                "Swift module triple disagrees")
    return compiler, match[1], triple, driver[1] if driver else None


def swift_text(folder):
    compilers, targets, drivers = [], [], []
    for stream in ("swift.out", "swift.err"):
        for row in lines(read(folder, stream, "Swift version"), "Swift version"):
            prefix = DRIVER.match(row)
            if prefix:
                drivers.append(prefix[1])
                row = row[prefix.end():].lstrip(" \t")
                if not row:
                    continue
                require(row.startswith("Apple Swift version "), "Swift malformed driver prefix")
            if row.startswith("Target: "):
                require(HOST.fullmatch(row[8:]), "Swift version expected arm64 macOS target")
                targets.append(row[8:])
            else:
                require(COMPILER.fullmatch(row), "Swift version malformed or unexpected compiler record")
                compilers.append(row)
    require(len(drivers) <= 1, "Swift duplicate or conflicting driver")
    return one(compilers, "Swift version"), one(targets, "Swift target"), drivers[0] if drivers else None


def sdk(folder, name, field):
    value = one(stdout(folder, name, field), field)
    require(re.fullmatch(NUMBER, value), field + " malformed version")
    return value


def identity(folder, developer, runtime):
    release, build = xcode(folder, developer)
    compiler, swift, host, driver = swift_json(folder)
    text, target, other_driver = swift_text(folder)
    require(text == compiler, "Swift version disagrees with target info")
    require(target == host, "Swift host target disagrees with target info")
    require(not driver or not other_driver or driver == other_driver, "Swift driver versions disagree")
    device = sdk(folder, "device-sdk", "iOS SDK")
    simulator = sdk(folder, "simulator-sdk", "simulator SDK")
    require(version(device) == version(simulator), "device and simulator SDK versions disagree")
    require(16 <= version(runtime)[0] and version(runtime)[:2] <= version(simulator)[:2],
            "simulator runtime outside deployment and SDK range")
    # Keep build tags private but bind later test stages to this exact compiler.
    return (release, build, swift, device, simulator, host, compiler)


def validate(folder, developer, runtime, stage, anchor):
    require(stage in ("compile", "unit", "ui"), "invalid qualification stage")
    if stage == "ui":
        require(version(runtime)[0] >= 17, "UI simulator runtime below accessibility floor")
    values = identity(folder, developer, runtime)
    release, build, swift, device, simulator, host, _ = values
    record = "\n".join(values) + "\n"
    try:
        if stage == "compile":
            with anchor.open("x", encoding="ascii") as f:
                f.write(record)
        else:
            require(not anchor.is_symlink() and anchor.is_file(), "missing compile toolchain record")
            with anchor.open("rb") as f:
                require(f.read(len(record) + 1) == record.encode("ascii"), "toolchain changed since compile")
    except OSError:
        raise EvidenceError("compile toolchain record unavailable or already exists")
    for label, value in zip(("Xcode", "Xcode build", "Swift", "iOS SDK", "simulator SDK", "Swift host"),
                            (release, build, swift, device, simulator, host)):
        print(label, value)


def main():
    folder = Path(sys.argv[1])
    if sys.argv[2:] == ["prepare"]:
        records = []
        for name in ("generator-version.out", "generator-version.err"):
            records.extend(lines(read(folder, name, "XcodeGen version"), "XcodeGen version"))
        reported = one(records, "XcodeGen version")
        require(re.fullmatch(r"(?:Version: |XcodeGen )?2\.44\.1", reported), "XcodeGen expected version 2.44.1")
    else:
        stage, runtime = sys.argv[2:]
        validate(folder, os.environ["DEVELOPER_DIR"], runtime, stage,
                 Path(os.environ["RUNNER_TEMP"]) / "mileage-compiler.txt")


if __name__ == "__main__":
    try:
        main()
    except EvidenceError as error:
        print("Toolchain version evidence rejected |", error)
        sys.exit(1)
    except Exception:
        print("Toolchain version evidence rejected | internal verifier or capture failure")
        sys.exit(1)
