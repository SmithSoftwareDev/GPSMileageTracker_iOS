#!/usr/bin/env bash
set -euo pipefail
umask 077
stage="$1"
case "$stage" in prepare|compile|unit|ui) ;; *) exit 1 ;; esac
test "$(uname -m)" = arm64
export PYTHONDONTWRITEBYTECODE=1
tmp="$(mktemp -d "$RUNNER_TEMP/qualification.XXXXXX")"

# Capture combined text or separate machine-readable stdout from diagnostics.
# Do not rely on errexit inside functions called in an OR-list. Never replace
# a failed tool's status with the status of its reporter.
capture() {
  local label="$1" output="$2" rc=0 analysis=0
  local log="$tmp/$1.log"
  shift 2
  if [[ -z "$output" ]]; then
    "$@" > "$log" 2>&1 || rc=$?
  else
    "$@" > "$output" 2> "$log" || rc=$?
  fi
  if (( rc != 0 )); then
    echo "$stage/$label failed with exit $rc"
  fi
  python3 ci/diagnostics.py "$rc" "$log" "$output" 2> "$tmp/$label.analysis" || analysis=$?
  if (( analysis != 0 )); then
    echo "$stage/$label rejected by diagnostic check"
  fi
  if (( rc != 0 )); then return "$rc"; fi
  return "$analysis"
}

if [[ "$stage" = prepare ]]; then
  test ! -e GPSMileageTracker.xcodeproj
  python3 ci/xcodegen.py "$tmp/xcodegen"
  capture generator-version "" "$tmp/xcodegen" --version
  grep -Exq '(Version: |XcodeGen )?2[.]44[.]1' "$tmp/generator-version.log"
  capture generation "" "$tmp/xcodegen" generate
  test -d GPSMileageTracker.xcodeproj
  echo "Generated project using XcodeGen 2.44.1"
  exit 0
fi
test -d GPSMileageTracker.xcodeproj
python3 ci/runner.py "$stage" > "$tmp/selection"
read -r DEVELOPER_DIR simulator os < "$tmp/selection"
export DEVELOPER_DIR
echo "Compact simulator iPhone SE (3rd generation), iOS $os"
capture xcode "" xcodebuild -version
capture swift "" xcrun swift --version
capture device-sdk "" xcrun --sdk iphoneos --show-sdk-version
capture simulator-sdk "" xcrun --sdk iphonesimulator --show-sdk-version
python3 ci/diagnostics.py versions "$tmp/xcode.log" "$tmp/swift.log" "$tmp/device-sdk.log" "$tmp/simulator-sdk.log" \
  2> "$tmp/versions.err" || { echo "Toolchain version evidence rejected"; exit 1; }
project=(-project GPSMileageTracker.xcodeproj -scheme GPSMileageTracker)
flags=(-derivedDataPath "$tmp/Derived" CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY= DEVELOPMENT_TEAM=)
capture destinations "" xcodebuild "${project[@]}" -showdestinations
python3 ci/runner.py "$stage" "$simulator" "$os" "$tmp/destinations.log"
target="platform=iOS Simulator,id=$simulator"
check_settings() {
  capture "settings-$2" "$tmp/settings.json" xcodebuild "${project[@]}" -destination "$1" \
    -configuration "$3" "${flags[@]}" -showBuildSettings -json
  python3 ci/apple_policy.py settings "$2" "$tmp/settings.json" "$3"
}
build() {
  local label="$1"
  shift
  capture "$label" "" xcodebuild "${project[@]}" "${flags[@]}" "$@" || return $?
  echo "$label command completed"
}
check_settings "$target" iphonesimulator Debug
if [[ "$stage" = compile ]]; then
  check_settings 'generic/platform=iOS' iphoneos Release
  build device -configuration Release -destination 'generic/platform=iOS' build
  build simulator -configuration Debug -destination "$target" build-for-testing
  for platform in Release-iphoneos Debug-iphonesimulator; do
    app="$tmp/Derived/Build/Products/$platform/GPSMileageTracker.app"
    if [[ ! -x "$app/GPSMileageTracker" || ! -f "$app/PrivacyInfo.xcprivacy" ]]; then
      echo "Missing executable or privacy manifest for $platform"
      exit 1
    fi
    capture "product-$platform" "$tmp/commands" xcrun vtool -show-build "$app/GPSMileageTracker"
    python3 ci/apple_policy.py product "${platform#*-}" "$app" "$tmp/commands"
  done
else
  bundle=GPSMileageTrackerTests
  if [[ "$stage" = ui ]]; then bundle=GPSMileageTrackerUITests; fi
  result="$tmp/results.xcresult"
  status=0
  build "$stage" -configuration Debug -destination "$target" -parallel-testing-enabled NO \
    "-only-testing:$bundle" -resultBundlePath "$result" test || status=$?
  if [[ ! -d "$result" || -L "$result" ]]; then
    echo "$stage missing or invalid result bundle"
    if (( status != 0 )); then exit "$status"; fi
    exit 1
  fi
  # Inspect both views even after a test failure. Preserve the first nonzero
  # status and pass it to the validator so it can only report failed identities.
  for view in tests summary; do
    rc=0
    capture "extract-$view" "$tmp/$view.json" xcrun xcresulttool get test-results "$view" --path "$result" || rc=$?
    if (( rc != 0 && status == 0 )); then status=$rc; fi
  done
  validation=0
  python3 ci/results.py "$stage" "$tmp/tests.json" "$tmp/summary.json" "$status" "$simulator" "$os" || validation=$?
  if (( status != 0 )); then exit "$status"; fi
  exit "$validation"
fi
