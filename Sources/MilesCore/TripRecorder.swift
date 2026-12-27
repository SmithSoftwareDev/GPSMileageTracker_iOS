import Foundation

public struct GPSFix: Codable, Equatable, Sendable {
    public var coordinate: Coordinate
    public var time: Date
    public var horizontalAccuracyMeters: Double

    public init(latitude: Double, longitude: Double, time: Date,
                horizontalAccuracyMeters: Double) {
        self.coordinate = Coordinate(latitude: latitude, longitude: longitude)
        self.time = time
        self.horizontalAccuracyMeters = horizontalAccuracyMeters
    }

    public var isValid: Bool {
        coordinate.isValid && ArchiveValidation.validDate(time) &&
        horizontalAccuracyMeters.isFinite && (0...60).contains(horizontalAccuracyMeters)
    }
}

/// A conservative distance estimator, not a navigation or map-matching engine.
public final class TripRecorder {
    public let start: Date
    public private(set) var distanceMeters: Double = 0
    public private(set) var acceptedFixCount: Int = 0
    public private(set) var firstCoordinate: Coordinate?
    public var lastCoordinate: Coordinate? { previous?.coordinate }
    public var lastFix: GPSFix? { previous }
    private var previous: GPSFix?

    public init(start: Date = Date()) { self.start = start }

    @discardableResult
    public func add(_ fix: GPSFix) -> Bool {
        guard fix.isValid, fix.time >= start else { return false }
        guard let previous else {
            self.previous = fix
            firstCoordinate = fix.coordinate
            acceptedFixCount += 1
            return true
        }

        let deltaSeconds = fix.time.timeIntervalSince(previous.time)
        guard deltaSeconds > 0 else { return false }
        let segment = Self.distance(from: previous.coordinate, to: fix.coordinate)
        // Keep the last accepted anchor while the two uncertainty circles overlap.
        let uncertainty = previous.horizontalAccuracyMeters + fix.horizontalAccuracyMeters
        guard segment >= 12, segment > uncertainty, segment / deltaSeconds <= 70,
              ArchiveValidation.validDistance(distanceMeters + segment),
              acceptedFixCount < Int.max else { return false }
        distanceMeters += segment
        self.previous = fix
        acceptedFixCount += 1
        return true
    }

    public func snapshot(into draft: PendingGPS) -> PendingGPS {
        var result = draft
        result.distanceMeters = distanceMeters
        result.acceptedFixCount = acceptedFixCount
        result.firstCoordinate = firstCoordinate
        result.lastFix = previous
        return result
    }

    public func finish(vehicleID: UUID, end: Date = Date(),
                       category: TripCategory = .business) -> Trip? {
        snapshot(into: PendingGPS(vehicleID: vehicleID, category: category, start: start)).finish(end: end)
    }

    public static func distance(from a: Coordinate, to b: Coordinate) -> Double {
        let radius = 6_371_000.0
        let toRadians = Double.pi / 180
        let lat1 = a.latitude * toRadians
        let lat2 = b.latitude * toRadians
        let deltaLat = (b.latitude - a.latitude) * toRadians
        let deltaLon = (b.longitude - a.longitude) * toRadians
        let sinLat = sin(deltaLat / 2)
        let sinLon = sin(deltaLon / 2)
        let haversine = sinLat * sinLat + cos(lat1) * cos(lat2) * sinLon * sinLon
        return 2 * radius * asin(min(1, sqrt(max(0, haversine))))
    }
}

/// A session exists only after the initial empty draft was committed.
/// Restored drafts are never used to construct sessions.
final class RecordingSession {
    private let recorder: TripRecorder
    private let draft: PendingGPS
    private(set) var active = true

    init?(draft: PendingGPS) {
        guard draft.acceptedFixCount == 0, draft.lastFix == nil,
              draft.firstCoordinate == nil, draft.distanceMeters == 0 else { return nil }
        self.draft = draft
        recorder = TripRecorder(start: draft.start)
    }

    func stop() { active = false }

    func receive(_ fixes: [GPSFix], now: Date, authorized: Bool) -> PendingGPS? {
        if !authorized { stop() }
        guard active else { return nil }
        var changed = false
        for fix in fixes where fix.time <= now {
            if recorder.add(fix) { changed = true }
        }
        return changed ? recorder.snapshot(into: draft) : nil
    }
}
