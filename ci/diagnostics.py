"""Project public build diagnostics from private logs. Never echo unmatched text."""
from itertools import chain
import re
import sys
from pathlib import Path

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
LOCATION = re.compile(r"(?<![\w.-])([a-zA-Z0-9_]{1,40})\.swift:([1-9][0-9]{0,3})(?::([1-9][0-9]{0,3}))?:\s*(?:fatal )?(?:error|note):")
ERROR = re.compile(r"(?:^|:\s*|\s)(?:fatal )?error:|^\s*(?:fatal |internal )?error\b", re.I)
CLEAR = re.compile(r"^\s*(?:(?:xcodebuild|clang|ld|swift(?:c|-frontend)?|<unknown>(?::0)?|[^\n]{1,500}\.swift(?::\d+){1,2}):\s*)?"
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


def describe(line, phase):
    match = LOCATION.search(line)
    location = ""
    if match and match[1] in SOURCES:
        location = match[1] + ".swift:" + match[2] + (":" + match[3] if match[3] else "")
    terms = []
    for token in re.findall(r"[a-zA-Z0-9_]+(?:\.(?:plist|xcprivacy|yml))?", line):
        if token in TERMS and token not in terms:
            terms.append(token)
            if len(terms) == 4:
                break
    reason = next((msg for rule, msg in RULES if rule.search(line)), None)
    if ": note:" in line and not ERROR.search(line):
        reason = "related compiler note"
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
    for line in chain(records(stream), records(extra) if extra is not None else ()):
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
        if not line or ("warning:" in line.lower() and not ERROR.search(line)):
            continue
        if not (ERROR.search(line) or ": note:" in line or re.search(
                r"failed|failure|undefined symbols?|duplicate symbols?|^ld:|not found|"
                r"multiple commands produce|stack dump|signal [0-9]|sandbox:|segmentation fault|"
                r"timed out|cancelled|canceled|invalid spec|no space left|abort trap|spec validation|cycle inside", line, re.I)):
            continue
        reason, record = describe(line, phase)
        group = residual if reason in {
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
    rows = [b[0] for group in (primary, residual) for b in group.values()]
    if reported:
        rows.insert(1, "failed command types | " + " ".join(reported[:6]))
    rows += [item for group in (primary, residual) for b in group.values() for item in b[1:]]
    if not rows:
        rows = ["no recognized diagnostic" + (" | last phase " + phase if phase else "")]
    if len(rows) > LIMIT or last:
        rows = rows[:LIMIT-1] + [last or rows[-1]] + ["additional diagnostics omitted"]
    return rows, contradictory


def versions(paths):
    formats = [
        ("Xcode", r"^Xcode (\d{1,2}(?:\.\d{1,3}){0,2})\s*$"),
        ("Xcode build", r"^Build version ([0-9]{1,3}[A-Z][0-9]{1,5}[a-z]?)\s*$"),
        ("Swift", r"^(?:Apple )?Swift version (\d{1,2}(?:\.\d{1,3}){1,2})\b"),
        ("iOS SDK", r"^(\d{1,2}(?:\.\d{1,3}){1,2})\s*$"),
        ("simulator SDK", r"^(\d{1,2}(?:\.\d{1,3}){1,2})\s*$"),
    ]
    for (label, pattern), path in zip(formats, [paths[0], *paths]):
        matches = re.findall(pattern, Path(path).read_text(encoding="utf-8", errors="replace"), re.M | re.ASCII)
        if len(matches) != 1:
            sys.exit("Missing or ambiguous " + label + " version")
        print(label, matches[0])


def main():
    if sys.argv[1] == "versions":
        if len(sys.argv) != 6:
            sys.exit("Incomplete version inputs")
        versions(sys.argv[2:])
        return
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
