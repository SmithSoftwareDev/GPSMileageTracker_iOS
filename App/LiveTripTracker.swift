import Foundation
import CoreLocation
import SwiftUI
import UIKit

@MainActor
protocol LocationDriver: AnyObject {
    var authorizationStatus: CLAuthorizationStatus { get }
    var delegate: CLLocationManagerDelegate? { get set }
    var allowsBackgroundLocationUpdates: Bool { get set }
    var showsBackgroundLocationIndicator: Bool { get set }
    func requestWhenInUseAuthorization()
    func startUpdatingLocation()
    func stopUpdatingLocation()
}

extension CLLocationManager: LocationDriver {}

@MainActor
final class LiveTripTracker: NSObject, ObservableObject, CLLocationManagerDelegate {
    @Published private(set) var isRecording = false
    @Published private(set) var starting = false
    @Published private(set) var status = "GPS is off"
    private let driver: LocationDriver
    private let foreground: @MainActor () -> Bool
    private var session: RecordingSession?
    private weak var store: MilesStore?

    init(driver: LocationDriver, foreground: @escaping @MainActor () -> Bool = { UIApplication.shared.applicationState == .active }) {
        self.driver = driver
        self.foreground = foreground
        super.init()
        driver.delegate = self
        if let manager = driver as? CLLocationManager {
            manager.activityType = .automotiveNavigation
            manager.desiredAccuracy = kCLLocationAccuracyBest
            manager.distanceFilter = 12
            manager.pausesLocationUpdatesAutomatically = false
        }
    }

    private var authorized: Bool {
        driver.authorizationStatus == .authorizedAlways || driver.authorizationStatus == .authorizedWhenInUse
    }

    func start(store: MilesStore, vehicleID: UUID, category: TripCategory, now: Date = Date()) {
        guard foreground(), !starting, !isRecording, !store.busy, !store.readOnly,
              store.archive.pendingGPS == nil else { return }
        if driver.authorizationStatus == .notDetermined {
            status = "Allow location access, then tap Start GPS again."
            driver.requestWhenInUseAuthorization()
            return
        }
        guard authorized else {
            status = "Location access is disabled. Enable it in Settings or enter mileage manually."
            return
        }
        let draft = PendingGPS(vehicleID: vehicleID, category: category, start: now)
        starting = true
        self.store = store
        store.submit(.begin(draft)) { [weak self] saved in
            guard let self else { return }
            defer { self.starting = false }
            guard saved, self.starting, self.authorized, self.foreground(),
                  let session = RecordingSession(draft: draft) else {
                self.status = "GPS did not start."
                return
            }
            self.session = session
            self.status = "Waiting for a GPS fix. Without a fix, use manual entry."
            self.isRecording = true
            self.driver.showsBackgroundLocationIndicator = true
            self.driver.allowsBackgroundLocationUpdates = true
            self.driver.startUpdatingLocation()
        }
    }

    func stop() {
        starting = false
        if isRecording {
            driver.stopUpdatingLocation()
            driver.allowsBackgroundLocationUpdates = false
            driver.showsBackgroundLocationIndicator = false
        }
        session?.stop()
        session = nil
        isRecording = false
        status = "GPS stopped"
    }

    func receive(_ fixes: [GPSFix], now: Date) {
        guard isRecording, let session, let store else { return }
        guard authorized else { authorizationChanged(); return }
        guard let next = session.receive(fixes, now: now, authorized: authorized) else { return }
        store.submit(.progress(next)) { [weak self] saved in
            guard let self else { return }
            if !saved {
                self.stop()
                self.status = "Stopped after a save error. Only previously saved progress is available."
            } else if self.isRecording {
                self.status = "Recording locally"
            }
        }
    }

    func authorizationChanged() {
        guard !authorized else { return }
        if isRecording || starting { stop() }
        if driver.authorizationStatus != .notDetermined {
            status = "Location access is disabled in Settings."
        }
    }

    func failure(denied: Bool) {
        guard isRecording || starting else { return }
        if denied {
            stop()
            status = "Location permission denied. Last saved progress is available."
        } else {
            status = "GPS temporarily unavailable. Distance may be incomplete."
        }
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        receive(locations.map {
            GPSFix(latitude: $0.coordinate.latitude, longitude: $0.coordinate.longitude,
                   time: $0.timestamp, horizontalAccuracyMeters: $0.horizontalAccuracy)
        }, now: Date())
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        failure(denied: (error as? CLError)?.code == .denied)
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) { authorizationChanged() }
}
