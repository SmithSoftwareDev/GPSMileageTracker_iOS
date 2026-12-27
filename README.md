# GPS Mileage Tracker & Log

An offline SwiftUI mileage log for iPhone, targeting iOS 16.0 and later. The home screen label is **Mileage Tracker**. This is development software (0.2.0, build 2). Use disposable test data until validation is complete.

## Keeping a log

Add a vehicle, then add a manual trip with dates, mileage, category and notes. Tap a saved trip to edit it. Swipe and confirm to delete. Edits to recorded trips preserve their measured fields. GPS starts only on request. After the permission prompt, tap Start GPS again. An active recording can continue in the background. iOS can suspend or terminate it.

Stop and save to finish, or stop to leave an unfinished trip. Only committed progress is recoverable. A recovered draft stays stopped until you save the partial trip or confirm discard. If no usable fix arrives, use manual entry. Estimated distance and endpoints are saved, not a route. There is no automatic detection, map service or tax calculation. Results are estimates with no guarantee of accuracy or compliance. To limit drift while stationary, the recorder waits until the new position clears the last accepted position’s accuracy radius plus its own. Weak signals, short journeys and tight turns can lead to missed distance.

## Privacy and recovery

* No account, ads, analytics, third-party runtime packages, cloud synchronization or application network client. The app uses Apple's location service.
* App records request iOS file protection until first authentication and directory exclusion from backup. Records can remain accessible after relocking. There is no separate app-managed encryption. Neither deletion nor replacing the local file revokes external copies or guarantees secure erasure.
* User-directed exports are plaintext. A file provider may transfer them to the cloud. Full JSON includes notes, identifiers, GPS endpoints and unfinished progress. CSV covers saved trips only. Spreadsheet formula mitigation is best effort. Import CSV as text. Keep a separate trusted JSON backup.
* Restore accepts a validated backup only into an empty, readable archive after confirmation. There is no automatic repair, merge or overwrite. Keep original backups before migration. Older versions cannot read upgraded files. If an archive fails to open, preserve it and investigate before reinstalling or clearing data.

## Development

Run `swift test` with a Swift 5.9 or later toolchain. On macOS use XcodeGen 2.44.1 with `xcodegen generate` followed by `xcodebuild -list -project GPSMileageTracker.xcodeproj`. The shared GPSMileageTracker scheme includes unit and UI test targets. The existing application identifier is provisional. Signing is disabled. See [qualification](docs/QUALIFICATION.md) for the test contract and limitations.

## License

The application, test code and documentation are available under the GNU Affero General Public License version 3 only (`AGPL-3.0-only`), without warranty. See [LICENSE](LICENSE).
