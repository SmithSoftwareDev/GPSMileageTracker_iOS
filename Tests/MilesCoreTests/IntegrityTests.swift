import Foundation
import XCTest
@testable import MilesCore

final class IntegrityTests: XCTestCase {
    private let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    private let car = Vehicle(name: "Synthetic")
    private let t = Date(timeIntervalSince1970: 1_000)

    override func tearDownWithError() throws {
        if FileManager.default.fileExists(atPath: directory.path) {
            try FileManager.default.removeItem(at: directory)
        }
    }

    private func original() throws -> Data {
        let fixture = try XCTUnwrap(Bundle.module.url(forResource: "starter-v1", withExtension: "json",
                                                       subdirectory: "Fixtures"))
        return try Data(contentsOf: fixture)
    }

    private func put(_ bytes: Data) throws -> URL {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let file = directory.appendingPathComponent("trips.json")
        try bytes.write(to: file)
        return file
    }

    func testActualStarterBytesMigrateOnlyOnSuccessfulWrite() throws {
        let bytes = try original()
        let file = try put(bytes)
        let repo = TripRepository(directory: directory)
        let model = try repo.load()
        XCTAssertEqual(model.trips.first?.note, "synthetic, é")
        XCTAssertEqual(model.trips.first?.distanceMeters, 55.625)
        XCTAssertEqual(model.trips.first?.start, t)
        XCTAssertEqual(model.trips.first?.endCoordinate?.latitude, 0.0005)
        XCTAssertEqual(model.schemaVersion, 2)
        XCTAssertEqual(try Data(contentsOf: file), bytes)
        try repo.save(model)
        XCTAssertEqual(try Data(contentsOf: file), try ArchiveCodec.encode(model))
        XCTAssertEqual(try TripRepository(directory: directory).load(), model)
    }

    private func failedMigration(_ code: POSIXErrorCode, partial: Bool = false) throws {
        let bytes = try original()
        let file = try put(bytes)
        let repo = TripRepository(directory: directory) { data, url in
            if partial { try data.prefix(20).write(to: url.appendingPathExtension("tmp")) }
            throw POSIXError(code)
        }
        let model = try repo.load()
        XCTAssertThrowsError(try repo.save(model)) { XCTAssertEqual(($0 as? POSIXError)?.code, code) }
        XCTAssertEqual(try Data(contentsOf: file), bytes)
        let retry = TripRepository(directory: directory)
        XCTAssertEqual(try retry.load(), model)
        try retry.save(model)
        XCTAssertEqual(try retry.load(), model)
    }

    func testDiskFullDuringMigration() throws { try failedMigration(.ENOSPC) }
    func testInterruptedTemporaryWriteDuringMigration() throws { try failedMigration(.EINTR, partial: true) }
    func testProtectedWriteDuringMigration() throws { try failedMigration(.EACCES) }
    func testUnavailableStorageDuringMigration() throws { try failedMigration(.EROFS) }

    func testStaleWriterCannotOverwriteChangedOrRemovedFile() throws {
        let a = TripRepository(directory: directory)
        let b = TripRepository(directory: directory)
        _ = try a.load()
        try b.save(TripArchive(vehicles: [car]))
        XCTAssertThrowsError(try a.save(TripArchive()))
        XCTAssertEqual(try b.load().vehicles, [car])
        let corrupt = Data("{broken".utf8)
        try corrupt.write(to: a.archiveURL)
        XCTAssertThrowsError(try b.save(TripArchive()))
        XCTAssertThrowsError(try b.load())
        XCTAssertThrowsError(try b.save(TripArchive()))
        XCTAssertEqual(try Data(contentsOf: a.archiveURL), corrupt)
        try FileManager.default.removeItem(at: a.archiveURL)
        XCTAssertThrowsError(try b.save(TripArchive()))
        XCTAssertFalse(FileManager.default.fileExists(atPath: a.archiveURL.path))
    }

    func testExistingFileRequiresValidatedReadBeforeWrite() throws {
        for bytes in [Data(), Data("x".utf8), Data(#"{"schemaVersion":99,"vehicles":[],"trips":[]}"#.utf8)] {
            let url = try put(bytes)
            let repo = TripRepository(directory: directory)
            XCTAssertThrowsError(try repo.save(TripArchive()))
            XCTAssertThrowsError(try repo.load())
            XCTAssertThrowsError(try repo.save(TripArchive()))
            XCTAssertEqual(try Data(contentsOf: url), bytes)
        }
    }

    func testNonregularSymbolicAndOversizedSources() throws {
        let file = try put(original())
        XCTAssertThrowsError(try TripRepository.readBounded(directory))
        XCTAssertThrowsError(try TripRepository.readBounded(URL(string: "data:application/json,1")!))
        let link = directory.appendingPathComponent("alias")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: file)
        XCTAssertThrowsError(try TripRepository.readBounded(link))
        let handle = try FileHandle(forWritingTo: file)
        try handle.truncate(atOffset: UInt64(ArchiveValidation.maxArchiveBytes + 1))
        try handle.close()
        XCTAssertThrowsError(try TripRepository.readBounded(file))
    }

    func testAmbiguousAndUnknownFieldsFailClosed() throws {
        for doc in [
            #"{"schemaVersion":2,"schemaVersion":9,"trips":[],"vehicles":[]}"#,
            #"{"schemaVersion":2,"trips":[],"\u0074rips":[],"vehicles":[]}"#,
            #"{"schemaVersion":2,"trips":[],"vehicles":[],"other":[1]}"#,
            #"{"schemaVersion":2,"trips":[],"vehicles":[],}"#,
            #"{"schemaVersion":2,"trips":[],"vehicles":[{"id":"00000000-0000-4000-8000-000000000001","name":"A","name":"B"}]}"#,
            #"{"schemaVersion":1,"trips":[],"vehicles":[],"pendingGPS":{}}"#,
            #"{"schemaVersion":2,"trips":[],"vehicles":[],"pendingGPS":{"lastFix":{}}}"#,
            #"{"schemaVersion":2,"trips":[],"vehicles":[[[[]]]]}"#
        ] {
            XCTAssertThrowsError(try ArchiveCodec.decode(Data(doc.utf8)))
        }
    }

    func testAllTruncationsOfStarterRejected() throws {
        let data = try original()
        for i in 0..<data.count {
            XCTAssertThrowsError(try ArchiveCodec.decode(data.prefix(i)), "truncation at \(i)")
        }
    }

    func testUnrepresentableTimestampCannotPoisonArchive() throws {
        var model = try ArchiveCodec.decode(original())
        let seconds = 700_000_000.0
        model.trips[0].start = Date(timeIntervalSinceReferenceDate: seconds)
        model.trips[0].end = Date(timeIntervalSinceReferenceDate: seconds.nextUp)
        XCTAssertGreaterThan(model.trips[0].end, model.trips[0].start)
        XCTAssertThrowsError(try ArchiveCodec.encode(model))
        model.trips[0].end = model.trips[0].start.addingTimeInterval(0.125)
        XCTAssertEqual(try ArchiveCodec.decode(ArchiveCodec.encode(model)), model)
    }

    func testUnicodeByteBoundsAndEscapedJSONStringRoundTrip() throws {
        var model = try ArchiveCodec.decode(original())
        model.vehicles[0].name = String(repeating: "é", count: 256)
        model.trips[0].note = String(repeating: "🚙", count: 4096)
        XCTAssertEqual(try ArchiveCodec.decode(ArchiveCodec.encode(model)), model)
        model.trips[0].note += "a"
        XCTAssertThrowsError(try ArchiveCodec.encode(model))
        model.trips[0].note = #""},\"vehicles\":[]": {"nested":"👍"}"#
        XCTAssertEqual(try ArchiveCodec.decode(ArchiveCodec.encode(model)), model)
        model.vehicles[0].name += "a"
        XCTAssertThrowsError(try ArchiveCodec.encode(model))
    }

    func testCSVUnicodeFormulasQuotesAndControlCharacters() throws {
        var model = try ArchiveCodec.decode(original())
        for text in ["=\u{301}1", "\u{feff}@cmd", " \u{200b}-5", "＝1", "\ttext", "+1", "\r\nmore"] {
            model.vehicles[0].name = text
            model.trips[0].note = text
            let csv = try TripCSV.export(model)
            XCTAssertEqual(csv.components(separatedBy: "'" + text).count, 3)
            XCTAssertEqual(try ArchiveCodec.decode(ArchiveCodec.encode(model)), model)
        }
        model.trips[0].note = "first, \"quote\"\r\nsecond"
        XCTAssertTrue(try TripCSV.export(model).hasSuffix("\"first, \"\"quote\"\"\r\nsecond\"\r\n"))
    }

    func testCSVCombiningMarkCannotHideQuoteOrComma() throws {
        var model = try ArchiveCodec.decode(original())
        model.trips[0].note = "\"\u{301}quoted"
        XCTAssertTrue(try TripCSV.export(model).hasSuffix("\"\"\"\u{301}quoted\"\r\n"))
        model.trips[0].note = ",\u{301}field"
        XCTAssertTrue(try TripCSV.export(model).hasSuffix("\",\u{301}field\"\r\n"))
    }

    func testLocaleParsingAndNoteOnlyDistancePrecision() throws {
        XCTAssertEqual(try XCTUnwrap(ManualDistance.meters(" 1,25 ", separator: ",", original: nil)), 2011.68, accuracy: 0.00001)
        for input in ["", ".", "NaN", "-1", "1e4", "1,2.3", "1000000.1", "inf"] {
            XCTAssertNil(ManualDistance.meters(input, separator: ",", original: nil))
        }
        let trip = try ArchiveCodec.decode(original()).trips[0]
        XCTAssertEqual(ManualDistance.meters(String(trip.miles), separator: ",", original: trip),
                       trip.distanceMeters)
    }
}
