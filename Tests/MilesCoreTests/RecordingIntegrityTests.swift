import Foundation
import XCTest
@testable import MilesCore

final class RecordingIntegrityTests: XCTestCase {
    private let start = Date(timeIntervalSince1970: 1_000)
    private let vehicle = Vehicle(name: "Synthetic")

    private func fix(north: Double, second: Double, accuracy: Double = 5) -> GPSFix {
        GPSFix(latitude: north / 6_371_000 * 180 / .pi, longitude: 0,
               time: start.addingTimeInterval(second), horizontalAccuracyMeters: accuracy)
    }

    private var draft: PendingGPS { PendingGPS(vehicleID: vehicle.id, category: .other, start: start) }

    func testStationarySamplesWithOverlappingAccuracyDoNotAddMileage() throws {
        let session = try XCTUnwrap(RecordingSession(draft: draft))
        var commits = [PendingGPS]()
        for i in 0...100 {
            let sample = fix(north: i.isMultiple(of: 2) ? -18 : 18, second: Double(i) * 2, accuracy: 25)
            if let progress = session.receive([sample], now: sample.time, authorized: true) {
                commits.append(progress)
            }
        }
        XCTAssertEqual(commits.count, 1)
        XCTAssertEqual(commits.last?.distanceMeters, 0)
        XCTAssertEqual(commits.last?.acceptedFixCount, 1)
    }

    func testRejectedFixesDoNotShiftAnchorOrBreakContinuousTravel() throws {
        let session = try XCTUnwrap(RecordingSession(draft: draft))
        let first = fix(north: 0, second: 0, accuracy: 25)
        let weak = fix(north: 32, second: 4, accuracy: 20)
        let real = fix(north: 75, second: 10, accuracy: 10)
        let bad = fix(north: 1200, second: 11)
        let a = try XCTUnwrap(session.receive([first, first, weak, real, bad, weak, real],
                                             now: bad.time, authorized: true))
        XCTAssertEqual(a.acceptedFixCount, 2)
        XCTAssertEqual(a.distanceMeters, 75, accuracy: 0.001)
        XCTAssertEqual(a.firstCoordinate, first.coordinate)
        XCTAssertEqual(a.lastFix, real)
    }

    func testStraightTravelAccumulatesAcrossAccuracyThreshold() throws {
        let rec = TripRecorder(start: start)
        for index in 0...120 {
            let sample = fix(north: Double(index * 20), second: Double(index * 2), accuracy: 25)
            rec.add(sample)
            XCTAssertFalse(rec.add(sample))
        }
        XCTAssertEqual(rec.distanceMeters, 2400, accuracy: 0.001)
        let archive = TripArchive(vehicles: [vehicle], pendingGPS: rec.snapshot(into: draft))
        XCTAssertEqual(try ArchiveCodec.decode(ArchiveCodec.encode(archive)), archive)
    }

    func testOlderDraftWithOverlappingRadiiRemainsRecoverable() throws {
        var old = draft
        old.firstCoordinate = fix(north: 0, second: 1, accuracy: 25).coordinate
        old.lastFix = fix(north: 20, second: 5, accuracy: 25)
        old.distanceMeters = 20
        old.acceptedFixCount = 2
        let archive = TripArchive(vehicles: [vehicle], pendingGPS: old)
        let read = try ArchiveCodec.decode(ArchiveCodec.encode(archive))
        XCTAssertEqual(try XCTUnwrap(read.pendingGPS).finish(end: start.addingTimeInterval(6))?.distanceMeters, 20)
        XCTAssertNil(RecordingSession(draft: old))
    }

    func testFullPrecisionTwoFixDraftAndFalseDistance() throws {
        let rec = TripRecorder(start: start)
        XCTAssertTrue(rec.add(fix(north: 0, second: 1)))
        XCTAssertTrue(rec.add(fix(north: 100, second: 10)))
        var model = TripArchive(vehicles: [vehicle], pendingGPS: rec.snapshot(into: draft))
        XCTAssertEqual(try ArchiveCodec.decode(ArchiveCodec.encode(model)), model)
        model.pendingGPS?.distanceMeters = 600
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .secondsSince1970
        let malformed = try encoder.encode(model)
        XCTAssertThrowsError(try ArchiveCodec.decode(malformed))
        XCTAssertThrowsError(try ArchiveCodec.encode(model))
    }

    func testCorruptBatchCannotCommitOrDestroyLastGoodAnchor() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let repo = TripRepository(directory: dir)
        let original = draft
        try repo.save(TripArchive(vehicles: [vehicle], pendingGPS: original))
        let rec = TripRecorder(start: start)
        for i in 0...1 { XCTAssertTrue(rec.add(fix(north: Double(i * 100), second: Double(i * 10)))) }
        try repo.updateGPS(rec.snapshot(into: original))
        let before = try Data(contentsOf: repo.archiveURL)
        XCTAssertTrue(rec.add(fix(north: 0, second: 20)))
        let next = rec.snapshot(into: original)
        for wrong in [100.00001, 201, 1000] {
            var forged = next
            forged.distanceMeters = wrong
            XCTAssertThrowsError(try repo.updateGPS(forged))
            XCTAssertEqual(try Data(contentsOf: repo.archiveURL), before)
        }
        try repo.updateGPS(next)
        XCTAssertEqual(try repo.load().pendingGPS, next)
    }

    func testMultiFixBatchesAllowReturnToOrigin() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let repo = TripRepository(directory: dir)
        let original = draft
        try repo.save(TripArchive(vehicles: [vehicle], pendingGPS: original))
        let r = TripRecorder(start: start)
        XCTAssertTrue(r.add(fix(north: 0, second: 0)))
        try repo.updateGPS(r.snapshot(into: original))
        XCTAssertTrue(r.add(fix(north: 100, second: 10)))
        XCTAssertTrue(r.add(fix(north: 0, second: 20)))
        try repo.updateGPS(r.snapshot(into: original))
        XCTAssertEqual(try XCTUnwrap(repo.load().pendingGPS?.distanceMeters), 200, accuracy: 0.001)
    }

    func testFractionalSchemaAndFixCountMayNotRoundIntoIntegers() throws {
        let valid = #"{"schemaVersion":2,"vehicles":[],"trips":[]}"#
        for invalid in ["2.0000000000000000000001", "2.0", "2e0"] {
            let bad = valid.replacingOccurrences(of: ":2,", with: ":" + invalid + ",")
            XCTAssertThrowsError(try ArchiveCodec.decode(Data(bad.utf8)))
        }
        let escaped = #"{"schema\u0056ersion":2.0,"vehicles":[],"trips":[]}"#
        XCTAssertThrowsError(try ArchiveCodec.decode(Data(escaped.utf8)))
        let model = TripArchive(vehicles: [vehicle], pendingGPS: draft)
        let text = String(decoding: try ArchiveCodec.encode(model), as: UTF8.self)
        let forged = text.replacingOccurrences(of: #""acceptedFixCount":0"#, with: #""acceptedFixCount":0.0"#)
        XCTAssertNotEqual(text, forged)
        XCTAssertThrowsError(try ArchiveCodec.decode(Data(forged.utf8)))
        let spaced = valid.replacingOccurrences(of: ":2,", with: ": \n 2 \t,")
        XCTAssertTrue(try ArchiveCodec.decode(Data(spaced.utf8)).isEmpty)
    }
}
