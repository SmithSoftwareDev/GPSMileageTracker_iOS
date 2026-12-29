"""Synthetic PBX and product controls. These are not Xcode execution evidence."""
from pathlib import Path
import shutil
import tempfile
import unittest

from apple_policy import manifest, outputs
from evidence import EvidenceError
import graph as g


def fixture():
    objects = {}

    def add(isa, **kwargs):
        uid = "%024X" % (len(objects) + 1)
        objects[uid] = dict(isa=isa, **kwargs)
        return uid

    def configs(values):
        ids = [add("XCBuildConfiguration", name=name, buildSettings=values.copy()) for name in ("Debug", "Release")]
        if values.get("PRODUCT_NAME") == g.APP:
            objects[ids[0]]["buildSettings"].update(ENABLE_TESTABILITY="YES",
                                                    SWIFT_ACTIVE_COMPILATION_CONDITIONS="$(inherited) DEBUG")
            objects[ids[1]]["buildSettings"].update(ENABLE_TESTABILITY="NO")
        return add("XCConfigurationList", buildConfigurations=ids)

    files = []
    root = add("PBXGroup", children=files, sourceTree="<group>")
    settings = configs(dict(IPHONEOS_DEPLOYMENT_TARGET="16.0", TARGETED_DEVICE_FAMILY="1",
                            CODE_SIGNING_ALLOWED="NO", CODE_SIGNING_REQUIRED="NO", GENERATE_INFOPLIST_FILE="YES"))
    targets, phases = {}, {}
    for name, product in g.TYPES.items():
        bundle = add("PBXFileReference", sourceTree="BUILT_PRODUCTS_DIR", path=g.wrapper(name))
        files.append(bundle)
        local = dict(PRODUCT_NAME=name, PRODUCT_BUNDLE_IDENTIFIER=g.BUNDLES[name])
        if name == g.APP:
            local.update(GENERATE_INFOPLIST_FILE="NO", INFOPLIST_FILE=g.INFO)
        elif name == g.UNIT:
            local.update(TEST_HOST="$(BUILT_PRODUCTS_DIR)/GPSMileageTracker.app/GPSMileageTracker",
                         BUNDLE_LOADER="$(TEST_HOST)")
        else:
            local.update(TEST_TARGET_NAME=g.APP)
        membership = {}
        ids = []
        for kind, paths in [("Sources", sorted(g.SWIFT[name])), ("Resources", [g.PRIVACY] if name == g.APP else [])]:
            entries = []
            for path in paths:
                ref = add("PBXFileReference", path=path, sourceTree="<group>")
                files.append(ref)
                entries.append(add("PBXBuildFile", fileRef=ref))
            ids.append(add("PBX" + kind + "BuildPhase", files=entries))
            membership[kind] = entries
        targets[name] = add("PBXNativeTarget", productReference=bundle, name=name,
                            productType="com.apple.product-type." + product, buildPhases=ids,
                            buildConfigurationList=configs(local),
                            dependencies=[] if name == g.APP else [add("PBXTargetDependency", target=targets[g.APP])])
        phases[name] = membership
    project = add("PBXProject", mainGroup=root, targets=list(targets.values()), buildConfigurationList=settings)
    return dict(rootObject=project, objects=objects), objects, targets, phases


def resolved():
    return dict(PRODUCT_NAME=g.APP, PRODUCT_BUNDLE_IDENTIFIER=g.BUNDLE, FULL_PRODUCT_NAME="GPSMileageTracker.app",
                WRAPPER_NAME="GPSMileageTracker.app", EXECUTABLE_PATH="GPSMileageTracker.app/GPSMileageTracker",
                INFOPLIST_PATH="GPSMileageTracker.app/Info.plist", INFOPLIST_FILE=g.INFO,
                GENERATE_INFOPLIST_FILE="NO", UNLOCALIZED_RESOURCES_FOLDER_PATH="GPSMileageTracker.app",
                CONFIGURATION="Release", PLATFORM_NAME="iphoneos", TARGET_BUILD_DIR="/fixture/Release-iphoneos")


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.raw, self.obj, self.targets, self.phases = fixture()
        self.app = self.obj[self.targets[g.APP]]
        self.resources = self.phases[g.APP]["Resources"]
        self.sources = self.phases[g.APP]["Sources"]
        self.files = self.obj[self.obj[self.raw["rootObject"]]["mainGroup"]]["children"]

    def rejected(self):
        with self.assertRaises(EvidenceError) as raised:
            g.validate(self.raw)
        self.assertNotIn("Canary", str(raised.exception))

    def test_expected_inventory(self):
        g.validate(self.raw)
        self.assertEqual(len(g.SWIFT[g.APP]), 11)
        self.assertEqual({str(p) for folder in ("App", "Sources/MilesCore", "NativeTests", "UITests")
                          for p in Path(folder).glob("*.swift")}, set.union(*g.SWIFT.values()))

    def test_nested_group_and_optional_reference(self):
        ref = self.obj[self.resources[0]]["fileRef"]
        self.files.remove(ref)
        self.obj[ref]["path"] = "PrivacyInfo.xcprivacy"
        group, info = "A" * 24, "B" * 24
        self.obj[group] = dict(isa="PBXGroup", path="App", sourceTree="<group>", children=[ref, info])
        self.obj[info] = dict(isa="PBXFileReference", path=g.INFO, sourceTree="SOURCE_ROOT")
        self.files.append(group)
        g.validate(self.raw)

    def test_repeated_build_entry(self):
        self.resources *= 2
        self.rejected()

    def test_distinct_producers_same_resource(self):
        ref = "A" * 24
        self.obj[ref] = self.obj[self.resources[0]].copy()
        self.resources.append(ref)
        self.rejected()

    def test_duplicate_file_reference(self):
        ref = "A" * 24
        self.obj[ref] = self.obj[self.obj[self.resources[0]]["fileRef"]].copy()
        self.files.append(ref)
        for path in (g.PRIVACY, g.PRIVACY.lower(), "App/PrivacyInfo.xcprivacｙ", "Canary"):
            self.obj[ref]["path"] = path
            self.rejected()

    def test_missing_resource(self):
        self.resources.clear()
        self.rejected()

    def test_wrong_bundle(self):
        self.phases[g.UI]["Resources"].append(self.resources.pop())
        self.rejected()

    def test_accidental_plist_copy(self):
        self.obj[self.obj[self.resources[0]]["fileRef"]]["path"] = g.INFO
        self.rejected()

    def test_swapped_sources(self):
        unit, ui = self.phases[g.UNIT]["Sources"], self.phases[g.UI]["Sources"]
        unit[0], ui[0] = ui[0], unit[0]
        self.rejected()

    def test_unapproved_producer(self):
        for isa in ("PBXCopyFilesBuildPhase", "PBXShellScriptBuildPhase", "Canary"):
            self.obj[self.app["buildPhases"][0]]["isa"] = isa
            self.rejected()

    def test_extra_phase_or_target(self):
        self.app["buildPhases"].append(self.app["buildPhases"][0])
        self.rejected()
        self.app["buildPhases"].pop()
        self.obj[self.raw["rootObject"]]["targets"].pop()
        self.rejected()

    def test_product_output(self):
        for name in ("", ".app", g.UNIT + ".xctest", "../Canary", "$(TARGET_NAME).app"):
            self.obj[self.app["productReference"]]["path"] = name
            self.rejected()

    def test_conditional_path_override(self):
        for ref in self.obj[self.app["buildConfigurationList"]]["buildConfigurations"]:
            settings = self.obj[ref]["buildSettings"]
            for field in ("TARGET_BUILD_DIR", "PRODUCT_NAME[sdk=iphoneos*]", "INFOPLIST_PATH", "EXECUTABLE_NAME"):
                settings[field] = "Canary"
                self.rejected()
                del settings[field]

    def test_dangling_identifier(self):
        self.obj[self.sources[0]]["fileRef"] = "Canary"
        self.rejected()

    def test_resolved_outputs(self):
        data = resolved()
        outputs([dict(target=g.APP, buildSettings=data)])
        for field in data:
            for value in ("Canary", "", None, "/x/../Release-iphoneos"):
                with self.subTest(field=field, value=value), self.assertRaises(EvidenceError):
                    outputs([dict(target=g.APP, buildSettings={**data, field: value})])

    def test_one_packaged_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            app = Path(d)
            path = app / "PrivacyInfo.xcprivacy"
            shutil.copyfile(g.PRIVACY, path)
            manifest(app)
            nested = app / "Nested"
            nested.mkdir()
            shutil.copyfile(path, nested / "PRIVACYINFO.xcprivacy")
            with self.assertRaises(EvidenceError):
                manifest(app)
