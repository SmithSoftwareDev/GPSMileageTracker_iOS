# GPS Mileage Tracker & Log qualification

## Test contract

Run the complete MilesCoreTests XCTest target. Verify the class and method of every expected case, including the original inventory below. Any missing, skipped, failed, duplicated or unexpected case requires investigation. Use synthetic data only. The schema-1 fixture was produced by the original Swift writer. Preserve the original bytes through read and failed writes. Conversion to schema 2 occurs on the next successful transaction. A downgrade needs an original backup. Both versions use a single file in Application Support/LibreMiles/trips.json.

Archive inputs must be regular, bounded UTF-8 JSON files (32 MiB maximum) using the defined keys. Duplicate, unknown and structurally ambiguous fields are rejected. Schema version and accepted fix count use unsigned decimal integer tokens. Version 1 uses ISO dates and version 2 uses epoch seconds. Dates with a duration that collapses in the stored representation cannot be saved. Validate references, IDs, text bounds, GPS state and coordinates before mutation. Check disk-full, denied access, corrupt data, interruption, stale writers and failed edits or deletions. The app assumes one in-process writer in a private sandbox. Atomic replacement is not a guarantee against power loss, storage failure or concurrent external writers.

## Recording checks

Keep the previous accepted fix when a sample is rejected. Require at least 12 m of displacement, nonoverlapping reported accuracy radii and a speed of at most 70 m/s. Compare a stationary trace, a line, a loop and repeated or delayed callbacks. The threshold can miss distance near turns and at the end of a trip. Validate single-segment distance against its endpoints and bound multi-segment progress by displacement, count and elapsed time. Previously recorded drafts retain the original acceptance policy. No saved route is available to verify intermediate points.

## Native qualification

Generate the project from project.yml and verify iOS 16.0 build settings and unsigned links for both a simulator and generic device. Run GPSMileageTrackerTests and GPSMileageTrackerUITests in the shared scheme with isolated synthetic data. App tests use a location driver double. The UI harness is limited to debug simulator builds with an explicit test UUID. Do not skip missing test destinations. Use a 375 × 667 point iPhone SE (3rd generation) for compact layout. Run the automated accessibility audit on iOS 17 or later. Check first launch, editing, deletion, archive access errors, permission changes, no fix, interruption and recovery. Manually verify VoiceOver order, focus, spoken values, large text, system file picker, cloud-provider cancellation, privacy shielding and permission prompts separately.

## Scale and lifecycle

On Linux, compile `swiftc -O Sources/MilesCore/*.swift Benchmarks/Scale.swift -o /tmp/mileage-scale`. Run it with each of 100, 1000 and 10000 as its only argument in separate processes. Record load, commit, restore, CSV, CPU and peak RSS. Each run checks 24 three-fix batches with six fully rejected batches, 54 accepted fixes, 18 writes, and intermediate and final reloads. GPS commits reuse the validated trip data and still atomically replace the entire file. Measure total written bytes separately from latency. Investigate a desktop median above 16.7 ms per GPS write, load or restore above one second, CSV above two seconds or peak RSS above 128 MiB at 10,000 trips. These are regression screens, not mobile performance guarantees.

## Outstanding device checks

The deployment floor and iPhone 8 performance target require separate iOS 16.x hardware evidence. Verify actual file protection under lock, backup behavior, cold and warm fixes, permission changes, sustained background use, route accuracy against an independent measurement, battery, flash writes, low storage, screen layout and recovery. A newer simulator cannot establish these results. Signing, installation and distribution are separate steps.

## Original portable cases
- testCSVFormulaEscapingPreservesCanonicalArchive
- testCsvQuotesNotes
- testDistanceForDegreeOfLatitude
- testDuplicateIDsAndDanglingReferencesRejected
- testEmptyRepositoryAndInvalidSavePreservesArchive
- testGPSDraftSurvivesArchiveRoundTripAndRetainsIdentity
- testGPSRejectsInvalidAccuracyStaleAndReverseTime
- testJsonRoundTrip
- testMalformedArchivePreserved
- testRejectsMalformedDraftAndCoordinate
- testRejectsNoisyGPSAndImpossibleJump
- testRoundTripPrecisionAndUnsupportedVersion
- testSizeLimit
- testUnsupportedVersionDoesNotOverwrite
- testVersionOneMigrationDoesNotChangeOriginalBytes
