#!/usr/bin/env bash
set -euo pipefail
stage="$1"
case "$stage" in prepare|compile|unit|ui) ;; *) exit 1 ;; esac
test "$(uname -m)" = arm64
export PYTHONDONTWRITEBYTECODE=1
tmp="$(mktemp -d "$RUNNER_TEMP/qualification.XXXXXX")"
if [[ "$stage" = prepare ]]; then
  test ! -e GPSMileageTracker.xcodeproj
  python3 ci/xcodegen.py "$tmp/xcodegen"
  "$tmp/xcodegen" --version | grep -Ex '(Version: |XcodeGen )?2[.]44[.]1'
  if ! "$tmp/xcodegen" generate > "$tmp/generation.log" 2>&1; then
    echo "Project generation failed"
    exit 1
  fi
  test -d GPSMileageTracker.xcodeproj
  exit 0
fi
test -d GPSMileageTracker.xcodeproj
python3 ci/runner.py "$stage" > "$tmp/selection"
read -r DEVELOPER_DIR simulator os < "$tmp/selection"
export DEVELOPER_DIR
echo "Compact simulator iPhone SE (3rd generation), iOS $os"
xcodebuild -version
xcrun swift --version
xcrun --sdk iphoneos --show-sdk-version
xcrun --sdk iphonesimulator --show-sdk-version
project=(-project GPSMileageTracker.xcodeproj -scheme GPSMileageTracker)
flags=(-derivedDataPath "$tmp/Derived" CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY= DEVELOPMENT_TEAM=)
xcodebuild "${project[@]}" -showdestinations > "$tmp/destinations" 2>&1
python3 ci/runner.py "$stage" "$simulator" "$os" "$tmp/destinations"
target="platform=iOS Simulator,id=$simulator"
check_settings() {
  xcodebuild "${project[@]}" -destination "$1" -configuration "$3" "${flags[@]}" -showBuildSettings -json > "$tmp/settings.json" 2>"$tmp/settings.err"
  python3 ci/apple_policy.py settings "$2" "$tmp/settings.json" "$3"
}
build() {
  label=$1
  shift
  local rc=0
  xcodebuild "${project[@]}" "${flags[@]}" "$@" > "$tmp/$label.log" 2>&1 || rc=$?
  if (( rc != 0 )); then
    echo "$label failed with exit $rc"
    # Only file and line identifiers from reviewed source are public diagnostics.
    grep -Eo '[A-Za-z0-9_]+\.swift:[0-9]+:[0-9]+: error:' "$tmp/$label.log" | sort -u | head -20 || true
    return "$rc"
  fi
  echo "$label completed"
}
check_settings "$target" iphonesimulator Debug
if [[ "$stage" = compile ]]; then
  check_settings 'generic/platform=iOS' iphoneos Release
  build device -configuration Release -destination 'generic/platform=iOS' build
  build simulator -configuration Debug -destination "$target" build-for-testing
  for platform in Release-iphoneos Debug-iphonesimulator; do
    app="$tmp/Derived/Build/Products/$platform/GPSMileageTracker.app"
    test -x "$app/GPSMileageTracker"
    test -f "$app/PrivacyInfo.xcprivacy"
    xcrun vtool -show-build "$app/GPSMileageTracker" > "$tmp/commands"
    python3 ci/apple_policy.py product "${platform#*-}" "$app" "$tmp/commands"
    grep -E 'platform|minos|sdk' "$tmp/commands"
  done
else
  bundle=GPSMileageTrackerTests
  if [[ "$stage" = ui ]]; then bundle=GPSMileageTrackerUITests; fi
  result="$tmp/results.xcresult"
  status=0
  build "$stage" -configuration Debug -destination "$target" -parallel-testing-enabled NO \
    "-only-testing:$bundle" -resultBundlePath "$result" test || status=$?
  if [[ ! -d "$result" || -L "$result" ]]; then
    echo "Missing or invalid result bundle"
    exit 1
  fi
  # Both views must come from this invocation's fresh bundle. Even on failure
  # inspect the case tree for allowlisted diagnostics, without crediting passes.
  for view in tests summary; do
    if ! xcrun xcresulttool get test-results "$view" --path "$result" > "$tmp/$view.json" 2>"$tmp/$view.err"; then
      echo "Could not extract XCTest $view"
      status=1
    fi
  done
  python3 ci/results.py "$stage" "$tmp/tests.json" "$tmp/summary.json" "$status" "$simulator" "$os"
fi
