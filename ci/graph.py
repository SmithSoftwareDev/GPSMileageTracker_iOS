"""Validate the generated, project-specific PBX graph before invoking xcodebuild.

The input is plutil's JSON conversion of project.pbxproj, never the YAML spec.
Only public constants may enter diagnostics. No path from evidence is echoed.
"""
from pathlib import Path
import re
import sys
import unicodedata

from evidence import EvidenceError, SCHEME, load_json, require

APP = SCHEME
UNIT, UI = APP + "Tests", APP + "UITests"
TYPES = {APP: "application", UNIT: "bundle.unit-test", UI: "bundle.ui-testing"}
BUNDLE = "com.wiz3rdlibre.libremiles"
BUNDLES = {APP: BUNDLE, UNIT: BUNDLE + ".tests", UI: BUNDLE + ".uitests"}
PRIVACY, INFO = "App/PrivacyInfo.xcprivacy", "App/Info.plist"
SWIFT = {
    APP: {"App/" + n + ".swift" for n in (
        "AppEnvironment", "BackupTransfer", "GPSMileageTrackerApp", "LiveTripTracker", "MilesStore"
    )} | {"Sources/MilesCore/" + n + ".swift" for n in (
        "ArchiveStructure", "Ledger", "Models", "TripCSV", "TripRecorder", "TripRepository"
    )},
    UNIT: {"NativeTests/ApplicationTests.swift"},
    UI: {"UITests/MileageUITests.swift"},
}
INPUTS = set.union(*SWIFT.values()) | {PRIVACY, INFO}
PHASES = {"PBXSourcesBuildPhase": "Sources", "PBXResourcesBuildPhase": "Resources",
          "PBXFrameworksBuildPhase": "Frameworks"}
# This project does not redirect output locations or override derived paths.
REDIRECTS = set("""
CONFIGURATION_BUILD_DIR BUILT_PRODUCTS_DIR TARGET_BUILD_DIR BUILD_DIR SYMROOT OBJROOT
CONFIGURATION_TEMP_DIR PROJECT_TEMP_DIR TARGET_TEMP_DIR OBJECT_FILE_DIR OBJECT_FILE_DIR_normal
DERIVED_FILE_DIR DERIVED_FILES_DIR TEMP_DIR EXECUTABLE_NAME EXECUTABLE_PATH EXECUTABLE_PREFIX
EXECUTABLE_SUFFIX FULL_PRODUCT_NAME WRAPPER_NAME WRAPPER_EXTENSION INFOPLIST_PATH
UNLOCALIZED_RESOURCES_FOLDER_PATH CONTENTS_FOLDER_PATH PRODUCT_MODULE_NAME
INCLUDED_SOURCE_FILE_NAMES EXCLUDED_SOURCE_FILE_NAMES INSTALL_PATH DSTROOT
""".split())
PROTECTED = REDIRECTS | set("""
PRODUCT_NAME PRODUCT_BUNDLE_IDENTIFIER GENERATE_INFOPLIST_FILE INFOPLIST_FILE
TEST_HOST BUNDLE_LOADER TEST_TARGET_NAME IPHONEOS_DEPLOYMENT_TARGET TARGETED_DEVICE_FAMILY
CODE_SIGNING_ALLOWED CODE_SIGNING_REQUIRED ENABLE_TESTABILITY SWIFT_ACTIVE_COMPILATION_CONDITIONS SWIFT_VERSION OTHER_SWIFT_FLAGS
""".split())


def key(path):
    return unicodedata.normalize("NFKC", path).casefold()


def sequence(value, reason):
    require(isinstance(value, list) and all(isinstance(i, str) for i in value)
            and len(value) == len(set(value)), reason)
    return value


def wrapper(name):
    return name + (".app" if name == APP else ".xctest")


class Project:
    def __init__(self, raw):
        self.objects = raw["objects"]
        require(isinstance(self.objects, dict) and 0 < len(self.objects) < 2000, "object inventory")
        for ref, obj in self.objects.items():
            require(re.fullmatch("[A-Fa-f0-9]{24}", ref) and isinstance(obj, dict)
                    and isinstance(obj.get("isa"), str), "malformed project object")
        self.root = self.obj(raw["rootObject"], "PBXProject")
        require(self.ids("PBXProject") == {raw["rootObject"]} and
                not self.root.get("projectDirPath") and not self.root.get("projectRoot")
                and not self.root.get("packageReferences"), "ambiguous project root")
        self.files = {}
        self.visited = set()
        self.used = set()
        self.phases = set()

    def obj(self, ref, kind):
        require(isinstance(ref, str) and ref in self.objects and self.objects[ref]["isa"] == kind,
                "invalid " + kind + " reference")
        return self.objects[ref]

    def ids(self, kind):
        return {i for i, obj in self.objects.items() if obj["isa"] == kind}

    def group(self, ref, parent="", depth=0):
        require(depth < 32 and ref not in self.visited, "repeated or cyclic group member")
        self.visited.add(ref)
        item = self.objects[ref]
        tree = item["sourceTree"]
        if tree in ("BUILT_PRODUCTS_DIR", "SDKROOT", "DEVELOPER_DIR"):
            self.obj(ref, "PBXFileReference")
            return
        require(tree in ("<group>", "SOURCE_ROOT"), "unknown input root")
        folder = parent if tree == "<group>" else ""
        part = item.get("path", "")
        require(isinstance(part, str) and (not part or all(
            re.fullmatch("[A-Za-z0-9_.-]+", x) and x not in (".", "..") for x in part.split("/")
        )), "ambiguous project-relative path")
        path = "/".join(filter(None, (folder, part)))
        if item["isa"] == "PBXGroup":
            for child in sequence(item["children"], "duplicate group entry"):
                self.group(child, path, depth + 1)
        else:
            self.obj(ref, "PBXFileReference")
            require(part and key(path) not in {key(p) for p in self.files.values()}, "duplicate file path")
            require(path in INPUTS, "unapproved project input")
            self.files[ref] = path

    def configs(self, owner):
        listing = self.obj(owner["buildConfigurationList"], "XCConfigurationList")
        configs = {}
        for ref in sequence(listing["buildConfigurations"], "repeated configuration"):
            item = self.obj(ref, "XCBuildConfiguration")
            name = item["name"]
            require(name in ("Debug", "Release") and name not in configs and
                    not item.get("baseConfigurationReference") and not item.get("baseConfigurationReferenceAnchor"),
                    "unknown configuration or external settings")
            values = item["buildSettings"]
            require(isinstance(values, dict), "malformed settings")
            for setting in values:
                base = setting.split("[", 1)[0].strip()
                require(base not in REDIRECTS and (base not in PROTECTED or base == setting),
                        "output override or conditional build setting")
            configs[name] = values
        require(set(configs) == {"Debug", "Release"}, "missing build configuration")
        return configs

    def check_settings(self, name, owner, project):
        for config, local in self.configs(owner).items():
            inherited = {**project[config], **local}
            expected = {"PRODUCT_NAME": name, "PRODUCT_BUNDLE_IDENTIFIER": BUNDLES[name],
                        "GENERATE_INFOPLIST_FILE": "NO" if name == APP else "YES",
                        "IPHONEOS_DEPLOYMENT_TARGET": "16.0", "TARGETED_DEVICE_FAMILY": "1",
                        "CODE_SIGNING_ALLOWED": "NO", "CODE_SIGNING_REQUIRED": "NO"}
            if name == APP:
                expected["INFOPLIST_FILE"] = INFO
                debug = config == "Debug"
                require(local.get("ENABLE_TESTABILITY") == ("YES" if debug else "NO"),
                        config + " target testability mismatch")
                flags = local.get("SWIFT_ACTIVE_COMPILATION_CONDITIONS", "")
                if isinstance(flags, str):
                    flags = flags.split()
                require(isinstance(flags, list) and all(isinstance(x, str) for x in flags)
                        and ("DEBUG" in flags) == debug, config + " target fixture condition mismatch")
            else:
                require("INFOPLIST_FILE" not in inherited, name + " unexpected plist input")
            if name == UNIT:
                expected.update(TEST_HOST="$(BUILT_PRODUCTS_DIR)/GPSMileageTracker.app/GPSMileageTracker",
                                BUNDLE_LOADER="$(TEST_HOST)")
            if name == UI:
                expected["TEST_TARGET_NAME"] = APP
            for field, value in expected.items():
                require(inherited.get(field) == value, " ".join((name, config, field, "mismatch")))

    def check_phases(self, name, owner):
        seen = set()
        files = {"Sources": set(), "Resources": set(), "Frameworks": set()}
        for ref in sequence(owner["buildPhases"], name + " repeated build phase"):
            phase = self.objects[ref]
            kind = phase["isa"]
            require(kind in PHASES and kind not in seen and ref not in self.phases,
                    name + " duplicate or unsupported producer phase")
            self.phases.add(ref)
            seen.add(kind)
            label = PHASES[kind]
            context = name + " " + label
            require(str(phase.get("runOnlyForDeploymentPostprocessing", "0")) == "0"
                    and str(phase.get("buildActionMask", "2147483647")) == "2147483647",
                    context + " conditional phase")
            for ident in sequence(phase["files"], context + " duplicate phase entry"):
                build = self.obj(ident, "PBXBuildFile")
                require(ident not in self.used and not any(build.get(k) for k in (
                    "platformFilter", "platformFilters", "settings", "productRef")), context + " ambiguous input")
                self.used.add(ident)
                file = self.obj(build["fileRef"], "PBXFileReference")
                if label == "Frameworks":
                    require(file["sourceTree"] in ("SDKROOT", "DEVELOPER_DIR")
                            and re.fullmatch(r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.framework", file["path"]),
                            context + " unexpected link input")
                    path = file["path"]
                else:
                    path = self.files.get(build["fileRef"])
                    require(path in INPUTS, context + " unresolved input")
                    require(path != INFO, context + " Info.plist conflicts with processing")
                    require(path != PRIVACY or (name == APP and label == "Resources"),
                            context + " misplaced PrivacyInfo.xcprivacy")
                    require(not any(k in file for k in ("explicitFileType", "lastKnownFileType"))
                            or label != "Sources"
                            or file.get("explicitFileType", file.get("lastKnownFileType")) == "sourcecode.swift",
                            context + " unexpected Swift file type")
                basename = key(path.rsplit("/", 1)[-1])
                require(basename not in {key(p.rsplit("/", 1)[-1]) for p in files[label]},
                        context + " duplicate output " + (basename if path in INPUTS else "framework"))
                files[label].add(path)
        require(files["Sources"] == SWIFT[name], name + " Sources membership mismatch")
        require(files["Resources"] == ({PRIVACY} if name == APP else set()), name + " Resources manifest mismatch")

    def validate(self):
        self.group(self.root["mainGroup"])
        require(set(self.files.values()) in (INPUTS, INPUTS - {INFO}), "unresolved project file inventory")
        ids = sequence(self.root["targets"], "duplicate target")
        require(len(ids) == 3 and set(ids) == self.ids("PBXNativeTarget"), "target inventory")
        targets = {self.obj(i, "PBXNativeTarget")["name"]: i for i in ids}
        require(set(targets) == set(TYPES), "target identity")
        configs = self.configs(self.root)
        for name, ref in targets.items():
            owner = self.objects[ref]
            require(owner["productType"] == "com.apple.product-type." + TYPES[name] and
                    not any(owner.get(k) for k in ("buildRules", "fileSystemSynchronizedGroups",
                                                  "packageProductDependencies")), name + " target rules")
            product = self.obj(owner["productReference"], "PBXFileReference")
            require(product["sourceTree"] == "BUILT_PRODUCTS_DIR" and product["path"] == wrapper(name),
                    name + " product output mismatch")
            deps = sequence(owner.get("dependencies", []), name + " repeated dependency")
            require([self.obj(i, "PBXTargetDependency").get("target") for i in deps] ==
                    ([] if name == APP else [targets[APP]]), name + " host dependency mismatch")
            self.check_settings(name, owner, configs)
            self.check_phases(name, owner)
        require(self.used == self.ids("PBXBuildFile"), "orphan build file")
        require(self.phases == {i for i, obj in self.objects.items() if obj["isa"].endswith("BuildPhase")},
                "unowned producer phase")
        require(self.ids("PBXFileReference") <= self.visited, "unowned file reference")


def validate(raw):
    try:
        Project(raw).validate()
    except (KeyError, TypeError, IndexError, AttributeError, RecursionError):
        raise EvidenceError("malformed object graph") from None


if __name__ == "__main__":
    try:
        validate(load_json(Path(sys.argv[1]).read_bytes()))
    except EvidenceError as error:
        sys.exit("Generated project rejected: " + str(error))
    except (OSError, ValueError, IndexError, RecursionError):
        sys.exit("Unreadable generated project")
    print("Application target testability enabled for Debug only. Debug fixture condition present.")
    print("Generated graph checked for Debug and Release. Swift sources 11 app, 1 unit, 1 UI.")
    print("GPSMileageTracker Resources 1 PrivacyInfo.xcprivacy. Info.plist processing only. Three distinct products.")
