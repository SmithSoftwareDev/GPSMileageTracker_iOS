# Native iOS qualification

The sole trigger is a push creating the exact branch `qualification/phase-1b-ci-r6`. The job requires the canonical public repository and owner IDs, a non-fork, the initial creation event, attempt one, unchanged main and the pinned application parent. The job checks the actual GitHub-hosted environment, macOS major version and ARM64 architecture before checkout. Independently confirm runner policy, public standard compute eligibility and routing before creating this branch. GitHub can suppress events created by the workflow token. There is no alternate trigger.

One standard `macos-15` job runs sequential steps. Each step requires prior success. Checkout uses anonymous HTTPS Git at the exact event SHA, depth four, with contents read permission. The verifier restricts the commit to the listed CI additions and checks both application revisions, the reviewed application tree and the complete test inventory. No third-party actions, credentials, caches or artifact uploads are needed.

## Local checks

From the repository root, run `python3 -B -m unittest discover -s ci -p 'test_*.py'` with Python 3.9 or later. These are synthetic infrastructure tests. The portable Swift driver and its coverage and performance checks remain available in `ci/portable.sh`. They have no dependency on the Apple evidence and are outside this workflow.

## Apple steps

1. Run `bash ci/apple.sh prepare` once in a clean workspace with a disposable `RUNNER_TEMP`. XcodeGen 2.44.1 (MIT, yonaskolb/XcodeGen) comes from Homebrew's arm64_sequoia package, formula revision bd6d48e155c7c5060a0ece35aec418728998924e. The OCI manifest SHA-256 is f868e01a19ccde32c332f8b5dd338ae08fc96d5b78ff768bccf92a65395e3d29. The installer verifies the pinned layer size and SHA-256 and extracts only the named binary. The tool generates one shared project and is never bundled with the app.
2. Run `bash ci/apple.sh compile` for the unsigned Release device and Debug simulator builds. Verify settings, version, platform, Mach-O minimum OS, privacy manifest and absence of provisioning.
3. Run `bash ci/apple.sh unit` and then `bash ci/apple.sh ui` in the same checkout with distinct output directories. Use only the selected test bundle, one destination and no parallel test execution. The deployment floor is iOS 16.0. The UI audit needs an installed iOS 17 or newer runtime.

Each build or test stage selects an approved Xcode and checks CoreSimulator availability, runtime, device type and name. The exact identifier must occur in one complete eligible iOS Simulator row for the GPSMileageTracker scheme. The version must match and any listed architecture must be arm64. Ambiguous, conflicting or unsupported destination listings block qualification.

The result reader checks a single GPSMileageTracker plan, bundle and XCTest suite. ApplicationTests belongs to GPSMileageTrackerTests and MileageUITests belongs to GPSMileageTrackerUITests. Each method must have the exact class/method identifier with parentheses. Optional identifier URLs are checked against the full path. Every node must pass. Repetitions and extra children are unsupported. The tests and summary views from one fresh result bundle must agree on the selected device and configuration. Summary totals and device counts must match all 13 or 12 identities with zero failed, skipped or expected failures. No pass lines are emitted on command or validation failure. Known failed identities can still be reported under failed parents. Keep raw messages and device IDs private.

Treat unfamiliar output schemas as unresolved. Review the actual host, toolchain, runtime, deployment settings, command status, case identities and counts before accepting a run. Simulator results alone cannot establish hardware GPS accuracy, background reliability, battery use or iPhone 8 performance.

## Failure handling

The Apple driver captures tool output under a new private runner directory for each stage. The public record gives the operation, exit status and a bounded classification. Source locations are limited to reviewed Swift basenames. Phase context refers to the last observed build command and may be interleaved. A separate line identifies command types from an explicit failed-command list. The filter scans to EOF, groups repeated causes and emits up to 16 diagnostic records of 220 characters each plus an omission notice. It does not copy arbitrary messages, paths, source excerpts, command lines, environment variables, test payloads or device identifiers. Host versions are projected separately from restricted formats. No logs are uploaded.

A nonzero tool status wins over subsequent reporting or extraction failures. A zero status with a recognized failure marker in the diagnostic stream also blocks qualification. Settings, products, destination, result tree and summary still require independent validation. An unclassified error, incomplete output, unfamiliar schema or reporter failure requires investigation. Never infer a successful build or credit a case solely from a diagnostic line.

## Compiler evidence

Use the same fresh job and private runner temporary directory for all stages. The selector supplies an approved developer directory to CoreSimulator and exports it for every subsequent tool invocation in that stage. The driver clears inherited SDK and toolchain overrides. The reported Xcode release must match that directory and the selected compiler must be the default toolchain's swiftc.

Each probe writes separate stdout and stderr captures. The verifier reads at most 64 KiB plus one overflow byte per stream. The authoritative compiler record comes from the JSON produced by 'xcrun swiftc -print-target-info' without a target override. Compare its full Apple compiler and build tags and arm64 macOS host triple with 'xcrun swiftc -version'. A driver version alone has no compiler identity. Both reports are mandatory. Accept a single optional driver record per query, including the precise driver prefix joined to the text banner. Check complete text records across the two streams without combining fragments. Allow a leading UTF-8 BOM on each stream, horizontal edge whitespace, CR, LF, CRLF and boundary SGR colors on text records. Unrecognized text, ambiguous identities, malformed JSON, unsupported encodings and contradictory evidence block qualification. JSON path metadata stays private.

Device and simulator SDK versions must agree. An older simulator may run against a newer SDK. A newer major or minor runtime requires review. The selected simulator still needs independent scheme and result checks. Each product's reported Mach-O SDK must match its probe. The private compiler record created during compile binds both later test stages to the same Xcode, Apple compiler, host target and SDK versions. A missing or changed record stops the job. This record establishes identity only. The build and test checks remain independent and mandatory.

A rejected probe gives a stage and command status or a field and fixed reason. No raw probe is printed. Retain unfamiliar formats for private review only. The synthetic contracts do not establish that any particular installed Apple toolchain or result schema passes.
