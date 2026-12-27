import Foundation
import XCTest
@testable import MilesCore

final class LifecycleTests: XCTestCase {
    private let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    private let t = Date(timeIntervalSince1970: 1000)
    private let car = Vehicle(name: "Fixture")

    override func tearDownWithError() throws {
        if FileManager.default.fileExists(atPath: directory.path) {
            try FileManager.default.removeItem(at: directory)
        }
    }

    private var draft: PendingGPS { PendingGPS(vehicleID: car.id, category: .medical, start: t) }
    private var now: Date { t.addingTimeInterval(120) }
    private var fixes: [GPSFix] {
        (0...3).map {
            GPSFix(latitude: Double($0) * 0.001, longitude: 0, time: t.addingTimeInterval(Double($0 * 10)),
                   horizontalAccuracyMeters: 5)
        }
    }
    private func open(_ repo: TripRepository? = nil) async throws -> Ledger {
        let ledger = Ledger(repository: repo ?? TripRepository(directory: directory))
        _ = try await ledger.open()
        _ = try await ledger.apply(.restore(TripArchive(vehicles: [car])))
        return ledger
    }

    private func rejected(_ ledger: Ledger, _ change: Ledger.Change,
                          file: StaticString = #filePath, line: UInt = #line) async {
        do {
            _ = try await ledger.apply(change)
            XCTFail("Unexpected success", file: file, line: line)
        } catch {}
    }

    func testEmptyOnlyRestoreAndInvalidImportLeaveStateIntact() async throws {
        let repo = TripRepository(directory: directory)
        let ledger = Ledger(repository: repo)
        _ = try await ledger.open()
        await rejected(ledger, .restore(TripArchive(vehicles: [car, car])))
        XCTAssertFalse(FileManager.default.fileExists(atPath: repo.archiveURL.path))
        let a = TripArchive(vehicles: [car], pendingGPS: draft)
        _ = try await ledger.apply(.restore(a))
        await rejected(ledger, .restore(TripArchive()))
        await rejected(ledger, .begin(draft))
        await rejected(ledger, .progress(a.pendingGPS!))
        XCTAssertEqual(try repo.load(), a)
    }

    func testUnreadableArchiveBlocksAllMutations() async throws {
        let repo = TripRepository(directory: directory)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let bad = Data("invalid".utf8)
        try bad.write(to: repo.archiveURL)
        let ledger = Ledger(repository: repo)
        do { _ = try await ledger.open(); XCTFail("Unexpectedly opened corrupt archive") } catch {}
        await rejected(ledger, .addVehicle("Car"))
        await rejected(ledger, .restore(TripArchive()))
        XCTAssertEqual(try Data(contentsOf: repo.archiveURL), bad)
    }

    func testManualEditingCategoryVehicleOrderAndDeletion() async throws {
        let ledger = try await open()
        let a = try await ledger.apply(.addVehicle(" Other "))
        let other = a.archive.vehicles[1]
        XCTAssertEqual(other.name, "Other")
        var trip = Trip(vehicleID: car.id, start: t, end: now, distanceMeters: 2, category: .other, source: .manual)
        let second = Trip(vehicleID: car.id, start: now, end: now.addingTimeInterval(1),
                          distanceMeters: 1, category: .charity, source: .manual)
        _ = try await ledger.apply(.saveTrip(trip, editing: false))
        let ordered = try await ledger.apply(.saveTrip(second, editing: false))
        XCTAssertEqual(ordered.newestFirst, [second, trip])
        trip.vehicleID = other.id
        trip.note = "updated"
        trip.category = .business
        _ = try await ledger.apply(.saveTrip(trip, editing: true))
        await rejected(ledger, .delete([trip.id, UUID()]))
        let remaining = try await ledger.apply(.delete([second.id]))
        XCTAssertEqual(remaining.archive.trips, [trip])
        await rejected(ledger, .saveTrip(second, editing: true))
        XCTAssertEqual(try TripRepository(directory: directory).load(), remaining.archive)
    }

    func testDeleteAndEditFailuresKeepOriginal() async throws {
        var fail = false
        let repo = TripRepository(directory: directory) { data, url in
            if fail { throw POSIXError(.ENOSPC) }
            try TripRepository.writeAtomic(data, to: url)
        }
        let ledger = try await open(repo)
        var trip = Trip(vehicleID: car.id, start: t, end: now, distanceMeters: 2, category: .other, source: .manual)
        let saved = try await ledger.apply(.saveTrip(trip, editing: false))
        fail = true
        trip.note = "unsaved"
        await rejected(ledger, .saveTrip(trip, editing: true))
        await rejected(ledger, .delete([trip.id]))
        XCTAssertEqual(try TripRepository(directory: directory).load(), saved.archive)
        fail = false
        let retry = try await ledger.apply(.addVehicle("Retry"))
        XCTAssertEqual(retry.archive.trips, saved.archive.trips)
    }

    func testNoFixFutureRevocationAndLateCallbacksDoNotAdvance() throws {
        let session = try XCTUnwrap(RecordingSession(draft: draft))
        XCTAssertNil(session.receive([], now: now, authorized: true))
        XCTAssertNil(session.receive([fixes[1]], now: t, authorized: true))
        XCTAssertNil(session.receive(fixes, now: now, authorized: false))
        XCTAssertFalse(session.active)
        XCTAssertNil(session.receive(fixes, now: now, authorized: true))
        let another = try XCTUnwrap(RecordingSession(draft: draft))
        another.stop()
        XCTAssertNil(another.receive(fixes, now: now, authorized: true))
    }

    func testInterruptedBatchRecoveryNeverAutoResumes() async throws {
        let ledger = try await open()
        let initial = draft
        _ = try await ledger.apply(.begin(initial))
        let session = try XCTUnwrap(RecordingSession(draft: initial))
        let progress = try XCTUnwrap(session.receive(fixes, now: now, authorized: true))
        _ = try await ledger.apply(.progress(progress))
        let fresh = Ledger(repository: TripRepository(directory: directory))
        let recovered = try await fresh.open()
        XCTAssertEqual(recovered.archive.pendingGPS, progress)
        XCTAssertNil(RecordingSession(draft: progress))
        await rejected(fresh, .progress(progress))
        await rejected(fresh, .finish(progress.id, end: now, interrupted: false))
        let saved = try await fresh.apply(.finish(progress.id, end: fixes[3].time, interrupted: true))
        XCTAssertNil(saved.archive.pendingGPS)
        XCTAssertEqual(saved.archive.trips.first?.id, progress.id)
        XCTAssertEqual(saved.archive.trips.first?.distanceMeters, progress.distanceMeters)
        XCTAssertEqual(saved.archive.trips.first?.endCoordinate, fixes[3].coordinate)
        XCTAssertFalse(saved.archive.trips[0].note.isEmpty)
    }

    func testNoFixCannotFinishOrDiscardWrongDraft() async throws {
        let ledger = try await open()
        let a = draft
        _ = try await ledger.apply(.begin(a))
        await rejected(ledger, .finish(a.id, end: now, interrupted: false))
        await rejected(ledger, .discard(UUID()))
        XCTAssertEqual(try TripRepository(directory: directory).load().pendingGPS, a)
        let result = try await ledger.apply(.discard(a.id))
        XCTAssertNil(result.archive.pendingGPS)
    }

    func testGPSBatchFrequencyAndEditingRecordedTrip() async throws {
        var writes = 0
        let repo = TripRepository(directory: directory) { data, url in
            writes += 1
            try TripRepository.writeAtomic(data, to: url)
        }
        let ledger = try await open(repo)
        let a = draft
        _ = try await ledger.apply(.begin(a))
        let session = try XCTUnwrap(RecordingSession(draft: a))
        let progress = try XCTUnwrap(session.receive(fixes, now: now, authorized: true))
        XCTAssertEqual(progress.acceptedFixCount, 4)
        _ = try await ledger.apply(.progress(progress))
        XCTAssertNil(session.receive(fixes, now: now, authorized: true))
        XCTAssertEqual(writes, 3)
        session.stop()
        let result = try await ledger.apply(.finish(a.id, end: now, interrupted: false))
        var trip = result.archive.trips[0]
        trip.note = "updated"
        trip.category = .personal
        _ = try await ledger.apply(.saveTrip(trip, editing: true))
        var changed = trip
        changed.distanceMeters += 1
        await rejected(ledger, .saveTrip(changed, editing: true))
        XCTAssertEqual(try repo.load().trips, [trip])
    }

    func testFailedGPSBatchStopsFurtherProgressAndKeepsLastWrite() async throws {
        var fail = false
        let repo = TripRepository(directory: directory) { data, url in
            if fail { throw POSIXError(.ENOSPC) }
            try TripRepository.writeAtomic(data, to: url)
        }
        let ledger = try await open(repo)
        let a = draft
        _ = try await ledger.apply(.begin(a))
        let session = try XCTUnwrap(RecordingSession(draft: a))
        let p = try XCTUnwrap(session.receive(Array(fixes.prefix(2)), now: now, authorized: true))
        _ = try await ledger.apply(.progress(p))
        _ = try await ledger.apply(.addVehicle("Additional"))
        fail = true
        let q = try XCTUnwrap(session.receive(Array(fixes.suffix(2)), now: now, authorized: true))
        await rejected(ledger, .progress(q))
        fail = false
        await rejected(ledger, .progress(q))
        await rejected(ledger, .finish(q.id, end: now, interrupted: false))
        let disk = try TripRepository(directory: directory).load()
        XCTAssertEqual(disk.pendingGPS, p)
        XCTAssertEqual(disk.vehicles.count, 2)
        let saved = try await ledger.apply(.finish(p.id, end: fixes[1].time, interrupted: true))
        XCTAssertEqual(saved.archive.trips[0].distanceMeters, p.distanceMeters)
    }

    func testGPSCacheRebasesOnEditAndNeverRegresses() throws {
        let repo = TripRepository(directory: directory)
        let a = draft
        var value = TripArchive(vehicles: [car], pendingGPS: a)
        try repo.save(value)
        let session = try XCTUnwrap(RecordingSession(draft: a))
        let p = try XCTUnwrap(session.receive(Array(fixes.prefix(2)), now: now, authorized: true))
        try repo.updateGPS(p)
        value.pendingGPS = p
        value.vehicles.append(Vehicle(name: "Extra"))
        try repo.save(value)
        let q = try XCTUnwrap(session.receive(Array(fixes.suffix(2)), now: now, authorized: true))
        try repo.updateGPS(q)
        value.pendingGPS = q
        XCTAssertThrowsError(try repo.updateGPS(p))
        XCTAssertThrowsError(try repo.updateGPS(q))
        XCTAssertEqual(try Data(contentsOf: repo.archiveURL), try ArchiveCodec.encode(value))
        XCTAssertEqual(try repo.load(), value)
    }

    func testImpossibleDraftCountsDistancesAndReferencesRejected() throws {
        var p = draft
        p.acceptedFixCount = 1
        p.lastFix = fixes[1]
        p.firstCoordinate = fixes[0].coordinate
        func check(_ bad: PendingGPS) {
            XCTAssertThrowsError(try ArchiveCodec.encode(TripArchive(vehicles: [car], pendingGPS: bad)))
        }
        check(p)
        p.acceptedFixCount = 2
        p.distanceMeters = 12
        check(p)
        p.distanceMeters = 701
        check(p)
        p.distanceMeters = 150
        p.acceptedFixCount = Int.max
        check(p)
        p.acceptedFixCount = 2
        p.vehicleID = UUID()
        check(p)
    }

    func testAntimeridianDistanceAndBoundaryFilters() {
        let r = TripRecorder(start: t)
        XCTAssertTrue(r.add(GPSFix(latitude: 0, longitude: 179.999, time: t, horizontalAccuracyMeters: 60)))
        XCTAssertFalse(r.add(GPSFix(latitude: 0, longitude: -179.999, time: now, horizontalAccuracyMeters: 60.01)))
        XCTAssertTrue(r.add(GPSFix(latitude: 0, longitude: -179.999, time: now, horizontalAccuracyMeters: 1)))
        XCTAssertEqual(r.distanceMeters, 222.39, accuracy: 0.1)
    }
}
