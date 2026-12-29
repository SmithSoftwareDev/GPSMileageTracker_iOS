"""Project public build diagnostics from private logs. Never echo unmatched text."""
from itertools import chain
import re
import sys

# Only the reviewed vocabulary, stage names from apple.sh, and normalized numeric
# locations/versions may cross this boundary. Even a quoted compiler argument,
# filename, test message, or otherwise ordinary word can be a credential.
SOURCES = set("""
AppEnvironment BackupTransfer GPSMileageTrackerApp LiveTripTracker MilesStore
ArchiveStructure Ledger Models TripCSV TripRecorder TripRepository
ApplicationTests MileageUITests
""".split())
TERMS = set("""
GPSMileageTracker GPSMileageTrackerTests GPSMileageTrackerUITests
Swift SwiftUI CoreLocation UIKit Foundation UniformTypeIdentifiers XCTest
CLLocationManagerDelegate CLLocationManager LocationDriver LiveTripTracker
UIApplication applicationState foreground shared MainActor ObservableObject
AppEnvironment MilesStore BackupTransfer ArchiveDocument FileDocument
TripRecorder TripRepository GPSFix RecordingSession Ledger Trip TripArchive
View ViewBuilder StateObject EnvironmentObject Binding Sendable Task
NavigationStack LabeledContent performAccessibilityAudit PrivacyInfo.xcprivacy
Info.plist project.yml arm64 x86_64 iphoneos iphonesimulator
CLAuthorizationStatus CLLocation CLError CLLocationCoordinate2D
GPSMileageTrackerApp RootView TripsView ManualTripView DataView VehiclesView
S_IFMT S_IFREG mode_t Int32 UInt16 Darwin FileWrapper NSFileCoordinator
SwiftDriver swiftc clang xcodebuild XcodeGen xcresulttool CoreSimulator UIKitCore
SwiftCompile SwiftEmitModule ProcessInfoPlistFile CompileAssetCatalog
""".split())
# Rules are ordered by specificity. Labels are constant, including for errors
# originating in arbitrary build scripts or third-party tools.
RULES = [(re.compile(pattern, re.I), message) for pattern, message in [
    (r"\bmodule\b.{0,120}\bnot (?:compiled|built) (?:for|with) testing\b|"
     r"\bmodule\b.{0,120}\b(?:compiled|built) without (?:-enable-testing|testing support)\b",
     "module not compiled for testing"),
    (r"@testable\b|testable import|cannot import .{1,100} for testing", "testable import failed"),
    (r"compiled (?:with|by) .{1,100}cannot be imported|incompatible (?:swift |compiler )?version|"
     r"module compiled with swift|failed to build module .{1,90}SDK", "SDK or compiler module incompatibility"),
    (r"main actor.isolated|actor.isolated|nonisolated|global actor", "actor isolation violation"),
    (r"does not conform|cannot be used to satisfy|protocol requires", "protocol requirement mismatch"),
    (r"sendable|data race|concurrency.safe", "concurrency safety violation"),
    (r"only available in|unavailable in|not available in|introduced in iOS", "API availability mismatch"),
    (r"unable to type.check|expression too complex", "type checker complexity limit"),
    (r"cannot infer|could not be inferred|requires explicit type", "type inference failed"),
    (r"ambiguous|no exact matches", "ambiguous or unmatched overload"),
    (r"cannot convert|cannot assign|incompatible type|cannot be applied", "incompatible types"),
    (r"argument label|extra argument|missing argument|incorrect argument", "argument mismatch"),
    (r"no such module|module .{0,90}not found|unable to find module|missing required module|could not build module", "module unavailable"),
    (r"has no member|cannot find|use of unresolved|unknown attribute", "unresolved declaration"),
    (r"invalid redeclaration|filename .{0,160} used twice|defined multiple times", "duplicate declaration or input"),
    (r"undefined symbols?|symbol\(s\) not found", "undefined linker symbols"),
    (r"duplicate symbols?", "duplicate linker symbols"),
    (r"framework .{0,120}not found|library .{0,120}not found|could not find or use auto.linked", "link dependency missing"),
    (r"building for .{0,120}(?:linking|built for)|unsupported architecture|incompatible architecture", "platform or architecture mismatch"),
    (r"multiple commands produce|duplicate output", "multiple producers for build output"),
    (r"build input files? cannot be found|no such file|file not found|missing file|does not exist", "missing build input"),
    (r"cannot use .{0,90}mutating|immutable value", "mutation of immutable value"),
    (r"extra tokens|expected (?:expression|declaration|identifier)|unterminated", "Swift syntax error"),
    (r"dependency cycle|cycle inside|cycle in dependencies", "target dependency cycle"),
    (r"failed to (?:parse|read|load)|malformed", "invalid or unreadable input"),
    (r"property list|invalid plist|infoplist|info\.plist", "property list processing failed"),
    (r"privacyinfo|privacy manifest", "privacy manifest processing failed"),
    (r"provisioning|signing for|code ?sign|development team|requires a provisioning", "signing or provisioning conflict"),
    (r"no such (?:sdk|destination)|sdk .{0,100}not found|unable to find a destination|runtime is not available", "SDK or destination unavailable"),
    (r"does not contain a scheme|scheme .{0,100}not|unable to read project", "scheme or project unavailable"),
    (r"decoding failed|invalid spec|spec validation|yaml|parsing project|parse error", "project specification invalid"),
    (r"database is locked|build database|build service|build system|internal inconsistency", "build service or database failure"),
    (r"permission denied|operation not permitted|sandbox:.*deny", "access denied"),
    (r"no space left|disk full", "storage exhausted"),
    (r"signal [0-9]+|segmentation fault|stack dump|please submit a bug|compiler crash|abort trap", "process crash or signal"),
    (r"timed out|timeout|failed to boot|failed to launch", "timeout or launch failure"),
    (r"test failed|testing failed|XCT\w+ failed|failed to load test", "test execution failed"),
    (r"failed to emit|emit.module command failed", "module emission failed"),
    (r"linker command failed", "link command failed"),
    (r"command .{1,100} failed|compile command failed|nonzero exit code", "build command failed"),
    (r"\*\* (?:build|test|testing) (?:failed|cancell?ed) \*\*|following build commands failed", "unsuccessful build summary"),
]]
PHASE = re.compile(r"^\s*(SwiftCompile|SwiftEmitModule|SwiftDriver|CompileSwiftSources|CompileSwift|"
                   r"ProcessInfoPlistFile|CpResource|CompileAssetCatalog|Ld|CodeSign|"
                   r"PhaseScriptExecution|CopySwiftLibs|Validate|LinkStoryboards|CompileC|ExtractAppIntentsMetadata)\b")
LOCATION = re.compile(r"(?<![\w.-])([a-zA-Z0-9_]{1,40})\.swift:([1-9][0-9]{0,3})(?::([1-9][0-9]{0,3}))?:\s*(?:fatal )?(?:error|note|warning):", re.I)
ERROR = re.compile(r"(?:^|:\s*|\s)(?:fatal )?error:|^\s*(?:fatal |internal )?error\b", re.I)
CLEAR = re.compile(r"^\s*(?:(?:xcodebuild|clang|ld|swift(?:c|-frontend)?|<unknown>(?::0)?|[^\n]{1,500}\.(?:swift|swiftinterface|h|m|mm)(?::\d+){1,2}):\s*)?"
                   r"(?:fatal )?error:|^\s*\*\* (?:BUILD|TEST|TESTING) (?:FAILED|CANCELLED|CANCELED) \*\*", re.I)
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
WINDOW = 16384
LIMIT = 16


def records(stream):
    # Scan to EOF even after overflow. Keep overlap for patterns on long lines.
    tail = ""
    while True:
        block = stream.readline(WINDOW)
        if not block:
            return
        text = tail + block.decode("utf-8", "replace").replace("\ufffd", " ")
        tail = "" if block.endswith(b"\n") else text[-512:]
        for line in ANSI.sub("", text).splitlines():
            yield line.strip()


# Reconstruct only the closed vocabulary of an adjacent conflict block. A
# target in a path is not evidence of which target scheduled the command.
DUPLICATE = re.compile(
    r"\b(?:multiple\s+commands\s+produce|duplicate\s+output(?:\s+file)?)\b", re.I)
NOTE = re.compile(
    r"^(?:\d+[.)]\s*)?(?:note:\s*)?Target '([^']{1,80})'"
    r"(?: \(project '([^']{1,80})'\))?(?: has (?:a |an )?|:\s+)(.+)$", re.I)
TARGETS = {"GPSMileageTracker", "GPSMileageTrackerTests", "GPSMileageTrackerUITests"}
PRODUCTS = {"GPSMileageTracker.app", "GPSMileageTracker", "Info.plist", "PrivacyInfo.xcprivacy",
            "GPSMileageTrackerTests.xctest", "GPSMileageTrackerUITests.xctest",
            "Assets.car", "PkgInfo", "embedded.mobileprovision", "CodeResources",
            "GPSMileageTracker.swiftmodule", "GPSMileageTracker-Swift.h", "GPSMileageTracker.app.dSYM"}
PRODUCTS.update(s + ext for s in SOURCES for ext in (".swift", ".o", ".stringsdata", ".swiftdeps", ".d"))
OPERATIONS = (
    ("copy command", "Copy"), ("process command", "Process"), ("create directory command", "MkDir"),
    ("link command", "Link"), ("compile command", "Compile"), ("swift compiler", "SwiftCompile"),
    ("write command", "WriteAuxiliaryFile"), ("shell script command", "Script"),
    ("command processinfoplistfile", "ProcessInfoPlistFile"), ("command cpresource", "CpResource"),
    ("command swiftcompile", "SwiftCompile"), ("command compileassetcatalog", "CompileAssetCatalog"),
    ("command mkdir", "MkDir"), ("command ld", "Ld"),
)


def safe_leaf(path):
    leaf = path.rstrip("/").rsplit("/", 1)[-1]
    if leaf in PRODUCTS:
        return leaf
    if leaf in (".app", ".xctest", "."):
        return "empty product stem or dot"
    for ext in ("o", "stringsdata", "swiftmodule", "plist", "xcprivacy", "app", "xctest", "dSYM"):
        if leaf.endswith("." + ext):
            return "unrecognized " + ext
    return "unrecognized output"


def conflict(text):
    match = re.match(r"""^\s*:?\s*(?:'([^']+)'|"([^"]+)"|([^\s'"]+))""", text)
    path = next(filter(None, match.groups())) if match else ""
    fields = ["multiple producers for build output"]
    for product in ("Release-iphoneos", "Debug-iphonesimulator"):
        if product in path.split("/"):
            fields.append(product)
    if path.rstrip("/").rsplit("/", 1)[-1] in ("Release-iphoneos", "Debug-iphonesimulator"):
        fields.append("products directory")
    else:
        fields.append(safe_leaf(path))
    return path, " | ".join(fields)


def producer(line, path):
    note = NOTE.fullmatch(line)
    if not note:
        return None
    if note[1] not in TARGETS or note[2] not in (None, "GPSMileageTracker"):
        return "unrecognized target or project"
    details = note[3]
    dest = re.search(r"""(?:with output| to) (?:'([^']*)'|"([^"]*)")""", details, re.I)
    if dest and path and (dest[1] or dest[2]) != path:
        return "different output in adjacent note"
    task = re.match(r"(MkDir|CpResource|ProcessInfoPlistFile|Ld|CompileAssetCatalog|SwiftCompile|"
                    r"WriteAuxiliaryFile|CopyStringsFile|CopyPlistFile|ExtractAppIntentsMetadata)\b", details)
    kind = task[1] if task else next((label for word, label in OPERATIONS
                 if re.match(re.escape(word) + r"\b", details, re.I)), "unrecognized command")
    fields = [note[1], kind]
    source = re.search(r"""from (?:'([^']+)'|"([^"]+)")""", details, re.I)
    if source and kind == "Copy":
        fields.append("input " + safe_leaf(source[1] or source[2]))
    return " | ".join(fields)


# The Swift renderer repeats source text below the diagnostic. For example,
# a delegate parameter named "error: Error" is not another compiler error.
EXCERPT = re.compile(r"^(?:\d+\s*\||(?:\|\s*)+(?:[|^~\x60-]|$)|"
                     r"func locationManager\(.{1,160}didFailWithError error:\s*(?:any )?Error\))")
SEVERITY = re.compile(r"(?:^|:\s*)(?:fatal )?(error|warning|note):\s*", re.I)
ISOLATION = re.compile(r"actor.isolated|nonisolated|global actor|mainactor", re.I)
WITNESS = re.compile(r"conform|protocol|requirement|witness", re.I)
SDK_SYMBOL = re.compile(r"\b(?:CLLocationManager(?:Delegate)?|CLLocation|CLAuthorizationStatus|"
                        r"CoreLocation|LocationDriver|UIApplication|FileProtectionType)\b")
DECLARATION = re.compile(r"does not conform|non.matching type|requires that|incompatible|"
                         r"has no member|cannot override|is unavailable|protocol requires|"
                         r"cannot be used to satisfy|conflicts with|different type|incorrect argument label", re.I)


def describe(line, phase):
    match = LOCATION.search(line)
    location = ""
    if match and match[1] in SOURCES:
        location = match[1] + ".swift:" + match[2] + (":" + match[3] if match[3] else "")
    prefix = SEVERITY.search(line)
    severity = prefix[1].lower() if prefix else None
    message = line[prefix.end():] if prefix else line
    terms = []
    for token in re.findall(r"[a-zA-Z0-9_]+(?:\.(?:plist|xcprivacy|yml))?", message):
        if token in TERMS and token not in terms:
            terms.append(token)
            if len(terms) == 4:
                break
    reason = next((msg for rule, msg in RULES if rule.search(message)), None)
    actor = ISOLATION.search(message)
    sdk = SDK_SYMBOL.search(message)
    if severity == "note":
        reason = "related compiler note"
        if actor or "preconcurrency" in message.lower():
            reason += " - actor isolation"
        elif sdk or WITNESS.search(message):
            reason += " - declaration or conformance"
        elif re.search(r"import|module|dependency", message, re.I):
            reason += " - module dependency"
    elif severity == "warning":
        if not actor:
            return None, None
        reason = "actor conformance warning" if WITNESS.search(message) else "actor isolation warning"
    elif severity == "error":
        if actor and WITNESS.search(message):
            reason = "actor isolation conformance error"
        elif (location.startswith("ApplicationTests.swift:3:") or location == "ApplicationTests.swift:3") and reason != "module not compiled for testing":
            # This is the pinned testable import site. A missing or rejected
            # dependency here can be downstream of a failed app compilation.
            if reason in (None, "module unavailable", "testable import failed", "unresolved declaration"):
                reason = "testable import failed - check upstream module"
        elif sdk and DECLARATION.search(message) and reason != "API availability mismatch":
            reason = "SDK declaration or protocol mismatch"
        elif re.search(r"(?:unable to find|missing) module dependency|failed to build module|"
                       r"could not build (?:Objective-C |Swift )?module|failed to import", message, re.I):
            reason = "module dependency failed - check upstream build"
    if not reason:
        reason = "unclassified error" if ERROR.search(line) else "unclassified failure"
    return reason, " | ".join(filter(None, [phase, location, reason, " ".join(terms)]))


def summarize(stream, failed, extra=None):
    # Give each distinct cause a slot before repeating it. Summary lines,
    # generic wrappers and notes cannot displace the first actionable error.
    primary, residual = {}, {}
    phase = ""
    contradictory = False
    last = ""
    failed_commands = False
    reported = []
    blocks = []
    pending = None
    omitted = False
    for line in chain(records(stream), records(extra) if extra is not None else ()):
        duplicate = DUPLICATE.search(line)
        if duplicate:
            contradictory = True
            path, header = conflict(line[duplicate.end():])
            pending = None
            if len(blocks) < 3:
                pending = [header]
                blocks.append(pending)
            else:
                omitted = True
            continue
        if pending is not None and line:
            detail = producer(line, path)
            if detail is None:
                pending = None
            elif len(pending) <= 3:
                pending.append("adjacent producer " + str(len(pending)) + " | " + detail)
                continue
            else:
                omitted = True
                pending = None
        if line == "The following build commands failed:":
            failed_commands = True
            contradictory = True
            phase = ""
        command = PHASE.match(line)
        if command:
            phase = command[1]
            if failed_commands and phase not in reported:
                reported.append(phase)
        if CLEAR.search(line):
            contradictory = True
        if not (failed or contradictory):
            continue
        if not line or (EXCERPT.match(line) and not CLEAR.search(line)):
            continue
        if not (ERROR.search(line) or SEVERITY.search(line) or re.search(
                r"failed|failure|undefined symbols?|duplicate symbols?|^ld:|not found|"
                r"multiple commands produce|stack dump|signal [0-9]|sandbox:|segmentation fault|"
                r"timed out|cancelled|canceled|invalid spec|no space left|abort trap|spec validation|cycle inside", line, re.I)):
            continue
        reason, record = describe(line, phase)
        if not reason:
            continue
        group = residual if reason.startswith("related compiler note") or reason.endswith(" warning") or reason in {
            "related compiler note", "unclassified failure", "unclassified error",
            "build command failed", "link command failed", "unsuccessful build summary"
        } else primary
        bucket = group.setdefault(reason, [])
        if record not in bucket:
            if len(bucket) < LIMIT:
                bucket.append(record)
            else:
                last = record
    if not (failed or contradictory):
        return [], False
    # Give the specific failure classes a slot even after unrelated cascades.
    priority = ("module not compiled for testing", "actor isolation conformance error",
                "SDK declaration or protocol mismatch", "SDK or compiler module incompatibility",
                "testable import failed", "testable import failed - check upstream module",
                "module dependency failed - check upstream build")
    first = [reason for reason in priority if reason in primary]
    rows = [primary[k][0] for k in first]
    rows += [b[0] for k, b in primary.items() if k not in first]
    rows += [b[0] for b in residual.values()]
    if reported:
        rows.insert(1, "failed command types | " + " ".join(reported[:6]))
    rows += [item for group in (primary, residual) for b in group.values() for item in b[1:]]
    rows = [row for block in blocks for row in (
        block if len(block) > 1 else block + ["no adjacent producer notes recognized"]
    )] + rows
    if not rows:
        rows = ["no recognized diagnostic" + (" | last phase " + phase if phase else "")]
    if len(rows) > LIMIT or last:
        rows = rows[:LIMIT-1] + [last or rows[-1]] + ["additional diagnostics omitted"]
    elif omitted:
        rows.append("additional diagnostics omitted")
    return rows, contradictory


def main():
    if len(sys.argv) not in (3, 4) or not re.fullmatch(r"0|[1-9][0-9]{0,2}", sys.argv[1]) or int(sys.argv[1]) > 255:
        sys.exit("Expected command exit status and capture. Use toolchain.py for version evidence.")
    failed = sys.argv[1] != "0"
    with open(sys.argv[2], "rb") as stream:
        if failed and len(sys.argv) == 4 and sys.argv[3]:
            with open(sys.argv[3], "rb") as extra:
                rows, contradictory = summarize(stream, failed, extra)
        else:
            rows, contradictory = summarize(stream, failed)
    for record in rows:
        print("Diagnostic |", record[:220])
    if not failed and contradictory:
        sys.exit("Command returned zero with a failure diagnostic")


if __name__ == "__main__":
    main()
