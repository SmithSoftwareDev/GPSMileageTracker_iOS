import Foundation
#if os(Linux)
import Glibc
#else
import Darwin
#endif

// Build with swiftc -O together with Sources/MilesCore. One independent process per size.
@main
struct Scale {
    static func measure<T>(_ run: () throws -> T) rethrows -> (T, Double) {
        let t = DispatchTime.now().uptimeNanoseconds
        let value = try run()
        return (value, Double(DispatchTime.now().uptimeNanoseconds - t) / 1e6)
    }

    static func main() throws {
        let n = Int(CommandLine.arguments[1])!
        precondition([100, 1000, 10000].contains(n))
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let repo = TripRepository(directory: dir)
        let car = Vehicle(name: "Synthetic")
        let start = Date(timeIntervalSince1970: 1_600_000_000)
        let trips = (0..<n).map { i -> Trip in
            let t = start.addingTimeInterval(Double(-120 * i))
            return Trip(vehicleID: car.id, start: t, end: t.addingTimeInterval(60),
                        distanceMeters: 250.125, category: .business, source: .manual, note: "Test, sample")
        }
        var value = TripArchive(vehicles: [car], trips: trips)
        let (_, save) = try measure { try repo.save(value) }
        let (loaded, load) = try measure { try repo.load() }
        precondition(loaded == value)
        let bytes = try Data(contentsOf: repo.archiveURL)
        let restored = TripRepository(directory: dir.appendingPathComponent("restore"))
        let (_, restore) = try measure {
            let empty = try restored.load()
            precondition(empty.isEmpty)
            try restored.save(ArchiveCodec.decode(bytes))
        }
        let copy = try restored.load()
        precondition(copy == value)
        let (csv, export) = try measure { try TripCSV.export(value) }
        precondition(csv.components(separatedBy: "\r\n").count == n + 2)
        var draft = PendingGPS(vehicleID: car.id, category: .business, start: start)
        value.pendingGPS = draft
        try repo.save(value)
        let recorder = TripRecorder(start: start)
        var times = [Double]()
        var writeBytes = 0
        var rejected = 0
        for batch in 0..<24 {
            var changed = false
            for j in 0..<3 {
                let i = batch * 3 + j
                let fix = GPSFix(latitude: Double(i) * 0.0002, longitude: 0,
                                 time: start.addingTimeInterval(Double(i * 2)),
                                 horizontalAccuracyMeters: batch.isMultiple(of: 4) ? 61 : 5)
                if recorder.add(fix) { changed = true } else { rejected += 1 }
            }
            guard changed else { continue }
            draft = recorder.snapshot(into: draft)
            value.pendingGPS = draft
            let (_, ms) = try measure {
                #if BASELINE
                try repo.save(value)
                #else
                try repo.updateGPS(draft)
                #endif
            }
            times.append(ms)
            writeBytes += try repo.archiveURL.resourceValues(forKeys: [.fileSizeKey]).fileSize!
            if batch == 11 {
                let snapshot = try TripRepository(directory: dir).load()
                precondition(snapshot == value)
            }
        }
        let after = try TripRepository(directory: dir).load()
        precondition(after == value && times.count == 18 && rejected == 18 && draft.acceptedFixCount == 54)
        times.sort()
        var usage = rusage()
        #if os(Linux)
        getrusage(Int32(RUSAGE_SELF.rawValue), &usage)
        let kib = usage.ru_maxrss
        #else
        getrusage(RUSAGE_SELF, &usage)
        let kib = usage.ru_maxrss / 1024
        #endif
        let metrics: [String: Any] = [
            "trips": n, "bytes": bytes.count, "save_ms": save, "load_ms": load,
            "restore_ms": restore, "csv_ms": export, "peak_kib": kib,
            "user_ms": Double(usage.ru_utime.tv_sec) * 1000 + Double(usage.ru_utime.tv_usec) / 1000,
            "system_ms": Double(usage.ru_stime.tv_sec) * 1000 + Double(usage.ru_stime.tv_usec) / 1000,
            "fixes": 72, "accepted": draft.acceptedFixCount, "batches": 24,
            "writes": times.count, "gps_bytes": writeBytes, "gps_median_ms": (times[8] + times[9]) / 2,
            "gps_max_ms": times.last!, "gps_min_ms": times.first!
        ]
        print(String(decoding: try JSONSerialization.data(withJSONObject: metrics, options: .sortedKeys), as: UTF8.self))
    }
}
