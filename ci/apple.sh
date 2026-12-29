#!/usr/bin/env bash
set -euo pipefail
umask 077
stage="$1"
case "$stage" in prepare|compile|unit|ui) ;; *) exit 1 ;; esac
machine=$(uname -m)
[[ "$machine" = arm64 ]] || { echo "$stage requires arm64"; exit 1; }
unset SDKROOT TOOLCHAINS SWIFT_EXEC SWIFT_DRIVER_SWIFT_FRONTEND_EXEC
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

# Version evidence has a narrower vocabulary than compiler errors. Keep
# machine output independent of buffering on the diagnostic descriptor.
probe() {
  local label="$1" rc=0
  shift
  "$@" > "$tmp/$label.out" 2> "$tmp/$label.err" || rc=$?
  if (( rc != 0 )); then
    echo "$stage/$label failed with exit $rc"
    python3 ci/diagnostics.py "$rc" "$tmp/$label.err" "$tmp/$label.out" 2> "$tmp/$label.analysis" ||
      echo "$stage/$label diagnostic check failed"
    return "$rc"
  fi
}
verify_probes() {
  local rc=0
  python3 ci/toolchain.py "$tmp" "$@" 2> "$tmp/verifier.err" || rc=$?
  if (( rc != 0 )); then
    echo "$stage/toolchain verifier failed with exit $rc"
    return "$rc"
  fi
}

if [[ "$stage" = prepare ]]; then
  [[ ! -e GPSMileageTracker.xcodeproj ]] || { echo "Unexpected existing project"; exit 1; }
  python3 ci/xcodegen.py "$tmp/xcodegen"
  probe generator-version "$tmp/xcodegen" --version
  verify_probes prepare
  capture generation "" "$tmp/xcodegen" generate
  [[ -d GPSMileageTracker.xcodeproj ]] || { echo "Missing generated project"; exit 1; }
  graph=GPSMileageTracker.xcodeproj/project.pbxproj
  [[ -f "$graph" && ! -L "$graph" && ! -L GPSMileageTracker.xcodeproj ]] || { echo "Invalid PBX project"; exit 1; }
  capture graph "$tmp/project.json" plutil -convert json -o - "$graph"
  python3 ci/graph.py "$tmp/project.json"
  echo "Generated project using XcodeGen 2.44.1"
  exit 0
fi
[[ -d GPSMileageTracker.xcodeproj ]] || { echo "Missing generated project"; exit 1; }
python3 ci/runner.py "$stage" > "$tmp/selection"
read -r DEVELOPER_DIR simulator os < "$tmp/selection" || { echo "Missing simulator selection"; exit 1; }
export DEVELOPER_DIR
probe xcode xcodebuild -version
probe compiler-path xcrun --find swiftc
probe target-info xcrun swiftc -print-target-info
probe swift xcrun swiftc -version
probe device-sdk xcrun --sdk iphoneos --show-sdk-version
probe simulator-sdk xcrun --sdk iphonesimulator --show-sdk-version
verify_probes "$stage" "$os"
echo "Compact simulator iPhone SE (3rd generation), iOS $os"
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
  case "$label" in
    device) echo "Build context device Release iphoneos" ;;
    simulator|unit|ui) echo "Build context $label Debug iphonesimulator" ;;
    *) return 1 ;;
  esac
  capture "$label" "" xcodebuild "${project[@]}" "${flags[@]}" "$@" || return $?
  echo "$label command completed"
}
if [[ "$stage" = compile ]]; then
  check_settings 'generic/platform=iOS' iphoneos Release
  check_product() {
    local platform="$1"
    local app="$tmp/Derived/Build/Products/$platform/GPSMileageTracker.app"
    if [[ ! -x "$app/GPSMileageTracker" || ! -f "$app/PrivacyInfo.xcprivacy" ]]; then
      echo "Missing executable or privacy manifest for $platform"
      return 1
    fi
    capture "product-$platform" "$tmp/commands" xcrun vtool -show-build "$app/GPSMileageTracker"
    python3 ci/apple_policy.py product "${platform#*-}" "$app" "$tmp/commands"
  }
  build device -configuration Release -destination 'generic/platform=iOS' build
  check_product Release-iphoneos
  check_settings "$target" iphonesimulator Debug
  build simulator -configuration Debug -destination "$target" build-for-testing
  check_product Debug-iphonesimulator
else
  check_settings "$target" iphonesimulator Debug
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
