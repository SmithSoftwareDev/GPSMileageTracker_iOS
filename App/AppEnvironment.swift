import CoreLocation
import Foundation

@MainActor
enum AppEnvironment {
    static func repository() -> TripRepository {
        #if DEBUG && targetEnvironment(simulator)
        if let id = UUID(uuidString: ProcessInfo.processInfo.environment["MILEAGE_TEST_ID"] ?? "") {
            let url = FileManager.default.temporaryDirectory.appendingPathComponent(id.uuidString, isDirectory: true)
            return SimulatorFixtures.repository(at: url)
        }
        #endif
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return TripRepository(directory: base.appendingPathComponent("LibreMiles", isDirectory: true))
    }

    static func location() -> LocationDriver {
        #if DEBUG && targetEnvironment(simulator)
        if UUID(uuidString: ProcessInfo.processInfo.environment["MILEAGE_TEST_ID"] ?? "") != nil {
            return SimulatorFixtures()
        }
        #endif
        return CLLocationManager()
    }
}

#if DEBUG && targetEnvironment(simulator)
/// UI tests never contact the physical location provider or open the application ledger.
@MainActor
private final class SimulatorFixtures: LocationDriver {
    private static var scenario: String { ProcessInfo.processInfo.environment["MILEAGE_SCENARIO"] ?? "" }
    var authorizationStatus: CLAuthorizationStatus { Self.scenario == "denied" ? .denied : .authorizedWhenInUse }
    weak var delegate: CLLocationManagerDelegate?
    var allowsBackgroundLocationUpdates = false
    var showsBackgroundLocationIndicator = false
    func requestWhenInUseAuthorization() {}
    func stopUpdatingLocation() {}

    func startUpdatingLocation() {
        guard ["record", "stationary"].contains(Self.scenario) else { return }
        Task {
            let first = GPSFix(latitude: 0, longitude: 0, time: Date(), horizontalAccuracyMeters: 5)
            try? await Task.sleep(nanoseconds: 1_200_000_000)
            guard allowsBackgroundLocationUpdates else { return }
            let now = Date()
            let last = GPSFix(latitude: Self.scenario == "record" ? 0.0006 : 0, longitude: 0,
                              time: now, horizontalAccuracyMeters: 5)
            (delegate as? LiveTripTracker)?.receive([first, last], now: now)
        }
    }

    static func repository(at url: URL) -> TripRepository {
        let repo = TripRepository(directory: url)
        if !FileManager.default.fileExists(atPath: repo.archiveURL.path) {
            if scenario == "corrupt" {
                try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
                try? Data("{broken".utf8).write(to: repo.archiveURL)
            } else if ["denied", "noFix", "record", "full", "vehicle", "stationary", "choices"].contains(scenario) {
                var vehicles = [Vehicle(name: "Fixture")]
                if scenario == "choices" { vehicles.append(Vehicle(name: "Second")) }
                try? repo.save(TripArchive(vehicles: vehicles))
            }
        }
        if scenario == "full" {
            return TripRepository(directory: url) { _, _ in throw POSIXError(.ENOSPC) }
        }
        return repo
    }
}
#endif
