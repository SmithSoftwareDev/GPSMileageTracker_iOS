import XCTest
import CoreLocation
@testable import GPSMileageTracker

@MainActor
private final class FakeLocation: LocationDriver {
    var authorizationStatus: CLAuthorizationStatus = .authorizedWhenInUse
    weak var delegate: CLLocationManagerDelegate?
    var allowsBackgroundLocationUpdates = false
    var showsBackgroundLocationIndicator = false
    var requests = 0
    var starts = 0
    var stops = 0
    func requestWhenInUseAuthorization() { requests += 1 }
    func startUpdatingLocation() { starts += 1 }
    func stopUpdatingLocation() { stops += 1 }
}

final class ApplicationTests: XCTestCase {
    private let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    private let t = Date(timeIntervalSince1970: 10_000)
    private var fixes: [GPSFix] {
        [GPSFix(latitude: 0, longitude: 0, time: t, horizontalAccuracyMeters: 10),
         GPSFix(latitude: 0.001, longitude: 0, time: t.addingTimeInterval(10), horizontalAccuracyMeters: 10)]
    }

    override func tearDownWithError() throws {
        if FileManager.default.fileExists(atPath: dir.path) { try FileManager.default.removeItem(at: dir) }
    }

    @MainActor
    private func makeStore(_ repo: TripRepository? = nil) async throws -> (MilesStore, UUID) {
        let store = MilesStore(repository: repo ?? TripRepository(directory: dir))
        await store.waitForPendingWrites()
        XCTAssertFalse(store.readOnly)
        store.submit(.addVehicle("Synthetic"))
        await store.waitForPendingWrites()
        return (store, try XCTUnwrap(store.archive.vehicles.first?.id))
    }

    @MainActor
    func testPermissionPromptRequiresSecondTapAndDenialNeverStarts() async throws {
        let (store, id) = try await makeStore()
        let driver = FakeLocation()
        driver.authorizationStatus = .notDetermined
        let tracker = LiveTripTracker(driver: driver, foreground: { true })
        XCTAssertEqual(driver.requests, 0)
        tracker.start(store: store, vehicleID: id, category: .medical)
        XCTAssertEqual(driver.requests, 1)
        driver.authorizationStatus = .authorizedWhenInUse
        tracker.authorizationChanged()
        XCTAssertEqual(driver.starts, 0)
        for status in [CLAuthorizationStatus.denied, .restricted] {
            driver.authorizationStatus = status
            tracker.start(store: store, vehicleID: id, category: .medical)
            XCTAssertEqual(driver.starts, 0)
            XCTAssertNil(store.archive.pendingGPS)
        }
    }

    @MainActor
    func testRevocationDuringInitialWriteNeverStarts() async throws {
        let (store, id) = try await makeStore()
        let driver = FakeLocation()
        let tracker = LiveTripTracker(driver: driver, foreground: { true })
        tracker.start(store: store, vehicleID: id, category: .business)
        driver.authorizationStatus = .denied
        tracker.authorizationChanged()
        await store.waitForPendingWrites()
        XCTAssertEqual(driver.starts, 0)
        XCTAssertFalse(tracker.isRecording)
        XCTAssertNotNil(store.archive.pendingGPS)
    }

    @MainActor
    func testBackgroundStartRefusedAndNoFixStaysRecoverable() async throws {
        let (store, id) = try await makeStore()
        let driver = FakeLocation()
        var active = false
        let tracker = LiveTripTracker(driver: driver, foreground: { active })
        tracker.start(store: store, vehicleID: id, category: .other)
        XCTAssertEqual(driver.starts, 0)
        active = true
        tracker.start(store: store, vehicleID: id, category: .other)
        await store.waitForPendingWrites()
        tracker.failure(denied: false)
        XCTAssertTrue(tracker.isRecording)
        XCTAssertTrue(driver.showsBackgroundLocationIndicator)
        tracker.failure(denied: true)
        XCTAssertFalse(driver.allowsBackgroundLocationUpdates)
        XCTAssertFalse(tracker.isRecording)
        XCTAssertEqual(store.archive.pendingGPS?.acceptedFixCount, 0)
        XCTAssertTrue(store.archive.trips.isEmpty)
    }

    @MainActor
    func testRevocationStopsAndIgnoresLateFixes() async throws {
        let (store, id) = try await makeStore()
        let driver = FakeLocation()
        let tracker = LiveTripTracker(driver: driver, foreground: { true })
        tracker.start(store: store, vehicleID: id, category: .business, now: t)
        await store.waitForPendingWrites()
        tracker.receive([fixes[0]], now: t)
        await store.waitForPendingWrites()
        driver.authorizationStatus = .denied
        tracker.receive(fixes, now: t.addingTimeInterval(11))
        XCTAssertEqual(driver.stops, 1)
        XCTAssertFalse(driver.allowsBackgroundLocationUpdates)
        XCTAssertEqual(store.archive.pendingGPS?.acceptedFixCount, 1)
        XCTAssertFalse(tracker.isRecording)
    }

    @MainActor
    func testStopSaveWaitsForQueuedFixAndReopen() async throws {
        let (store, id) = try await makeStore()
        let driver = FakeLocation()
        let tracker = LiveTripTracker(driver: driver, foreground: { true })
        tracker.start(store: store, vehicleID: id, category: .medical, now: t)
        await store.waitForPendingWrites()
        let draftID = try XCTUnwrap(store.archive.pendingGPS?.id)
        tracker.receive(fixes, now: t.addingTimeInterval(12))
        tracker.stop()
        store.submit(.finish(draftID, end: t.addingTimeInterval(12), interrupted: false))
        await store.waitForPendingWrites()
        let fresh = MilesStore(repository: TripRepository(directory: dir))
        await fresh.waitForPendingWrites()
        XCTAssertEqual(fresh.archive.trips.first?.id, draftID)
        XCTAssertGreaterThan(try XCTUnwrap(fresh.archive.trips.first?.distanceMeters), 100)
        XCTAssertNil(fresh.archive.pendingGPS)
        XCTAssertEqual(driver.starts, 1)
        XCTAssertEqual(driver.stops, 1)
    }

    @MainActor
    func testGPSWriteFailureStopsAndPreservesCommittedDraft() async throws {
        var fail = false
        let repo = TripRepository(directory: dir) { data, url in
            if fail { throw POSIXError(.ENOSPC) }
            try TripRepository.writeAtomic(data, to: url)
        }
        let (store, id) = try await makeStore(repo)
        let driver = FakeLocation()
        let tracker = LiveTripTracker(driver: driver, foreground: { true })
        tracker.start(store: store, vehicleID: id, category: .medical, now: t)
        await store.waitForPendingWrites()
        fail = true
        tracker.receive(fixes, now: t.addingTimeInterval(12))
        await store.waitForPendingWrites()
        XCTAssertNotNil(store.errorMessage)
        XCTAssertFalse(tracker.isRecording)
        XCTAssertEqual(try repo.load().pendingGPS?.acceptedFixCount, 0)
    }

    @MainActor
    func testRestoredPermissionCannotRestartInterruptedSession() async throws {
        let (store, id) = try await makeStore()
        let driver = FakeLocation()
        let tracker = LiveTripTracker(driver: driver, foreground: { true })
        tracker.start(store: store, vehicleID: id, category: .business, now: t)
        await store.waitForPendingWrites()
        tracker.receive(fixes, now: t.addingTimeInterval(12))
        driver.authorizationStatus = .restricted
        tracker.authorizationChanged()
        driver.authorizationStatus = .authorizedWhenInUse
        tracker.authorizationChanged()
        await store.waitForPendingWrites()
        let pending = try XCTUnwrap(store.archive.pendingGPS)
        XCTAssertEqual(pending.acceptedFixCount, 2)
        tracker.start(store: store, vehicleID: id, category: .business, now: t.addingTimeInterval(15))
        tracker.receive(fixes, now: t.addingTimeInterval(20))
        await store.waitForPendingWrites()
        XCTAssertFalse(driver.allowsBackgroundLocationUpdates)
        XCTAssertFalse(driver.showsBackgroundLocationIndicator)
        XCTAssertFalse(tracker.isRecording)
        XCTAssertEqual(driver.starts, 1)
        XCTAssertEqual(driver.stops, 1)
        XCTAssertEqual(try TripRepository(directory: dir).load().pendingGPS, pending)
    }

    @MainActor
    func testStationaryNoiseDoesNotWriteAndMovementSurvivesBackground() async throws {
        let (store, id) = try await makeStore()
        let driver = FakeLocation()
        var active = true
        let tracker = LiveTripTracker(driver: driver, foreground: { active })
        tracker.start(store: store, vehicleID: id, category: .other, now: t)
        await store.waitForPendingWrites()
        active = false
        let origin = GPSFix(latitude: 0, longitude: 0, time: t, horizontalAccuracyMeters: 25)
        tracker.receive([origin], now: t)
        await store.waitForPendingWrites()
        let noisy = GPSFix(latitude: 0.0003, longitude: 0, time: t.addingTimeInterval(5),
                           horizontalAccuracyMeters: 25)
        tracker.receive([origin, noisy], now: noisy.time)
        XCTAssertEqual(store.outstanding, 0)
        XCTAssertEqual(store.archive.pendingGPS?.acceptedFixCount, 1)
        tracker.receive([noisy, fixes[1], fixes[1]], now: t.addingTimeInterval(11))
        tracker.stop()
        await store.waitForPendingWrites()
        let pending = try XCTUnwrap(TripRepository(directory: dir).load().pendingGPS)
        XCTAssertEqual(pending.acceptedFixCount, 2)
        XCTAssertEqual(pending.distanceMeters, 111.195, accuracy: 0.01)
        XCTAssertEqual(pending.lastFix, fixes[1])
        XCTAssertFalse(driver.showsBackgroundLocationIndicator)
    }

    @MainActor
    func testForegroundLossDuringInitialCommitLeavesStoppedDraft() async throws {
        let (store, id) = try await makeStore()
        let driver = FakeLocation()
        var active = true
        let tracker = LiveTripTracker(driver: driver, foreground: { active })
        tracker.start(store: store, vehicleID: id, category: .other, now: t)
        active = false
        await store.waitForPendingWrites()
        active = true
        tracker.authorizationChanged()
        XCTAssertFalse(tracker.isRecording)
        XCTAssertFalse(tracker.starting)
        XCTAssertEqual(driver.starts, 0)
        XCTAssertFalse(driver.allowsBackgroundLocationUpdates)
        XCTAssertEqual(try TripRepository(directory: dir).load().pendingGPS?.acceptedFixCount, 0)
    }

    func testBackupExclusionAndProtectionAfterAtomicReplacement() throws {
        let repo = TripRepository(directory: dir)
        for name in ["First", "Second"] {
            try repo.save(TripArchive(vehicles: [Vehicle(name: name)]))
            let flag = try dir.resourceValues(forKeys: [.isExcludedFromBackupKey])
            XCTAssertEqual(flag.isExcludedFromBackup, true)
            let attributes = try FileManager.default.attributesOfItem(atPath: repo.archiveURL.path)
            let protection = try XCTUnwrap(attributes[.protectionKey] as? FileProtectionType)
            XCTAssertEqual(protection.rawValue, FileProtectionType.completeUntilFirstUserAuthentication.rawValue)
        }
    }

    func testMalformedCoordinatedReadAndCanonicalBackup() throws {
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let url = dir.appendingPathComponent("fixture.json")
        try Data("corrupt".utf8).write(to: url)
        XCTAssertThrowsError(try BackupTransfer.read(url))
        let archive = TripArchive(vehicles: [Vehicle(name: "Synthetic")])
        try BackupTransfer.export(archive, csv: false).write(to: url)
        XCTAssertEqual(try BackupTransfer.read(url), archive)
    }

    func testExportCancellationFailureAndSuccessDropDocument() throws {
        var document: ArchiveDocument?
        let data = try BackupTransfer.export(TripArchive(), csv: true)
        document = ArchiveDocument(data: data)
        XCTAssertNil(BackupTransfer.exportCompletion(.failure(CocoaError(.userCancelled)), document: &document))
        XCTAssertNil(document)
        document = ArchiveDocument(data: data)
        XCTAssertNotNil(BackupTransfer.exportCompletion(.failure(POSIXError(.ENOSPC)), document: &document))
        XCTAssertNil(document)
        document = ArchiveDocument(data: data)
        XCTAssertNil(BackupTransfer.exportCompletion(.success(dir), document: &document))
        XCTAssertNil(document)
    }

    @MainActor
    func testEmptyOnlyRestoreThroughApplicationStore() async throws {
        let store = MilesStore(repository: TripRepository(directory: dir))
        await store.waitForPendingWrites()
        let imported = TripArchive(vehicles: [Vehicle(name: "Restored")])
        store.submit(.restore(imported))
        store.submit(.restore(TripArchive()))
        await store.waitForPendingWrites()
        XCTAssertEqual(store.archive, imported)
        XCTAssertNotNil(store.errorMessage)
    }
}
