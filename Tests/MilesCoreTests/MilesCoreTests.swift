import Foundation
import XCTest
@testable import MilesCore

final class MilesCoreTests: XCTestCase {
    func testDistanceForDegreeOfLatitude() {
        let a = Coordinate(latitude: 0, longitude: 0)
        let b = Coordinate(latitude: 1, longitude: 0)
        XCTAssertEqual(TripRecorder.distance(from: a, to: b), 111_195, accuracy: 100)
    }

    func testRejectsNoisyGPSAndImpossibleJump() {
        let start = Date(timeIntervalSince1970: 1_000)
        let recorder = TripRecorder(start: start)
        XCTAssertTrue(recorder.add(GPSFix(latitude: 30, longitude: -91, time: start,
                                           horizontalAccuracyMeters: 10)))
        XCTAssertFalse(recorder.add(GPSFix(latitude: 30.00001, longitude: -91, time: start.addingTimeInterval(2),
                                            horizontalAccuracyMeters: 10)))
        XCTAssertFalse(recorder.add(GPSFix(latitude: 35, longitude: -91, time: start.addingTimeInterval(3),
                                            horizontalAccuracyMeters: 10)))
        XCTAssertEqual(recorder.distanceMeters, 0)
        XCTAssertTrue(recorder.add(GPSFix(latitude: 30.001, longitude: -91, time: start.addingTimeInterval(20),
                                           horizontalAccuracyMeters: 10)))
        XCTAssertGreaterThan(recorder.distanceMeters, 100)
    }

    func testJsonRoundTrip() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let repo = TripRepository(directory: directory)
        let vehicle = Vehicle(name: "Test car")
        let trip = Trip(vehicleID: vehicle.id, start: Date(timeIntervalSince1970: 1_000),
                        end: Date(timeIntervalSince1970: 1_200), distanceMeters: 3_000,
                        category: .business, source: .manual)
        let archive = TripArchive(vehicles: [vehicle], trips: [trip])
        try repo.save(archive)
        XCTAssertEqual(try repo.load(), archive)
    }

    func testCsvQuotesNotes() throws {
        let car = Vehicle(name: "Car, work")
        let trip = Trip(vehicleID: car.id, start: Date(timeIntervalSince1970: 1_000),
                        end: Date(timeIntervalSince1970: 1_001), distanceMeters: 1_609.344,
                        category: .business, source: .manual, note: "Quoted \"value\"")
        let csv = try TripCSV.export(TripArchive(vehicles: [car], trips: [trip]))
        XCTAssertTrue(csv.contains("\"Car, work\""))
        XCTAssertTrue(csv.contains("\"Quoted \"\"value\"\"\""))
        XCTAssertTrue(csv.contains("1.000"))
    }

    func testUnsupportedVersionDoesNotOverwrite() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let repo = TripRepository(directory: directory)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let bytes = Data(#"{"schemaVersion":9,"vehicles":[],"trips":[]}"#.utf8)
        try bytes.write(to: repo.archiveURL)
        XCTAssertThrowsError(try repo.load())
        XCTAssertEqual(try Data(contentsOf: repo.archiveURL), bytes)
    }
}
