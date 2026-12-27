import Foundation
import XCTest
@testable import MilesCore

final class ArchiveSafetyTests: XCTestCase {
    private let start = Date(timeIntervalSince1970: 1_000)
    private func archive() -> TripArchive {
        let car = Vehicle(name: "Test")
        return TripArchive(vehicles: [car], trips: [
            Trip(vehicleID: car.id, start: start, end: start.addingTimeInterval(120),
                 distanceMeters: 100, category: .business, source: .manual)
        ])
    }

    func testEmptyRepositoryAndInvalidSavePreservesArchive() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let repo = TripRepository(directory: directory)
        XCTAssertTrue(try repo.load().isEmpty)
        let original = archive()
        try repo.save(original)
        let bytes = try Data(contentsOf: repo.archiveURL)
        var invalid = original
        invalid.trips[0].distanceMeters = -.infinity
        XCTAssertThrowsError(try repo.save(invalid))
        XCTAssertEqual(try Data(contentsOf: repo.archiveURL), bytes)
        XCTAssertEqual(try repo.load(), original)
    }

    func testMalformedArchivePreserved() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let repo = TripRepository(directory: directory)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let bytes = Data("{broken".utf8)
        try bytes.write(to: repo.archiveURL)
        XCTAssertThrowsError(try repo.load())
        XCTAssertEqual(try Data(contentsOf: repo.archiveURL), bytes)
    }

    func testVersionOneMigrationDoesNotChangeOriginalBytes() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let repo = TripRepository(directory: directory)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        var legacy = archive()
        legacy.schemaVersion = 1
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        let bytes = try encoder.encode(legacy)
        try bytes.write(to: repo.archiveURL)
        let migrated = try repo.load()
        XCTAssertEqual(migrated.schemaVersion, 2)
        XCTAssertEqual(migrated.trips, legacy.trips)
        XCTAssertEqual(try Data(contentsOf: repo.archiveURL), bytes)
        try repo.save(migrated)
        XCTAssertEqual(try repo.load(), migrated)
    }

    func testDuplicateIDsAndDanglingReferencesRejected() throws {
        let original = archive()
        var duplicate = original
        duplicate.vehicles.append(duplicate.vehicles[0])
        XCTAssertThrowsError(try ArchiveCodec.encode(duplicate))
        XCTAssertThrowsError(try TripCSV.export(duplicate))
        duplicate = original
        duplicate.trips.append(duplicate.trips[0])
        XCTAssertThrowsError(try ArchiveCodec.encode(duplicate))
        duplicate = original
        duplicate.trips[0].vehicleID = UUID()
        XCTAssertThrowsError(try ArchiveCodec.encode(duplicate))
    }

    func testRoundTripPrecisionAndUnsupportedVersion() throws {
        var value = archive()
        value.trips[0].start = start.addingTimeInterval(0.25)
        XCTAssertEqual(try ArchiveCodec.decode(ArchiveCodec.encode(value)), value)
        XCTAssertThrowsError(try ArchiveCodec.decode(Data(#"{"schemaVersion":3,"vehicles":[],"trips":[]}"#.utf8)))
    }

    func testGPSDraftSurvivesArchiveRoundTripAndRetainsIdentity() throws {
        var value = archive()
        let draft = PendingGPS(vehicleID: value.vehicles[0].id, category: .personal, start: start)
        let recorder = TripRecorder(start: start)
        XCTAssertNil(draft.finish(end: start.addingTimeInterval(60)))
        XCTAssertTrue(recorder.add(GPSFix(latitude: 30, longitude: -91, time: start, horizontalAccuracyMeters: 10)))
        XCTAssertTrue(recorder.add(GPSFix(latitude: 30.001, longitude: -91, time: start.addingTimeInterval(20), horizontalAccuracyMeters: 10)))
        value.pendingGPS = recorder.snapshot(into: draft)
        let recovered = try ArchiveCodec.decode(ArchiveCodec.encode(value))
        XCTAssertEqual(recovered, value)
        let finished = try XCTUnwrap(recovered.pendingGPS?.finish(end: start.addingTimeInterval(20)))
        XCTAssertEqual(finished.id, draft.id)
        XCTAssertEqual(finished.vehicleID, draft.vehicleID)
        XCTAssertGreaterThan(finished.distanceMeters, 100)
        XCTAssertNil(recovered.pendingGPS?.finish(end: start.addingTimeInterval(19)))
        var duplicate = recovered
        duplicate.trips.append(finished)
        XCTAssertThrowsError(try ArchiveCodec.encode(duplicate))
    }

    func testRejectsMalformedDraftAndCoordinate() throws {
        var value = archive()
        var draft = PendingGPS(vehicleID: value.vehicles[0].id, category: .business, start: start)
        draft.distanceMeters = 1
        value.pendingGPS = draft
        XCTAssertThrowsError(try ArchiveCodec.encode(value))
        value.pendingGPS = nil
        value.trips[0].startCoordinate = Coordinate(latitude: 91, longitude: 0)
        XCTAssertThrowsError(try ArchiveCodec.encode(value))
    }

    func testGPSRejectsInvalidAccuracyStaleAndReverseTime() {
        let recorder = TripRecorder(start: start)
        XCTAssertFalse(recorder.add(GPSFix(latitude: 0, longitude: 0, time: start.addingTimeInterval(-1), horizontalAccuracyMeters: 10)))
        XCTAssertFalse(recorder.add(GPSFix(latitude: 0, longitude: 0, time: start, horizontalAccuracyMeters: .nan)))
        XCTAssertTrue(recorder.add(GPSFix(latitude: 0, longitude: 0, time: start, horizontalAccuracyMeters: 10)))
        XCTAssertFalse(recorder.add(GPSFix(latitude: 0.001, longitude: 0, time: start, horizontalAccuracyMeters: 10)))
    }

    func testCSVFormulaEscapingPreservesCanonicalArchive() throws {
        var value = archive()
        value.vehicles[0].name = "=example"
        value.trips[0].note = " @example"
        let csv = try TripCSV.export(value)
        XCTAssertTrue(csv.contains("'=example"))
        XCTAssertTrue(csv.contains("' @example"))
        XCTAssertEqual(value.trips[0].note, " @example")
        XCTAssertEqual(value.vehicles[0].name, "=example")
    }

    func testSizeLimit() throws {
        let oversized = Data(repeating: 32, count: ArchiveValidation.maxArchiveBytes + 1)
        XCTAssertThrowsError(try ArchiveCodec.decode(oversized))
    }
}
