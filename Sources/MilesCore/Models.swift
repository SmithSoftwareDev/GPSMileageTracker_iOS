import Foundation

public enum TripCategory: String, Codable, CaseIterable, Identifiable, Sendable {
    case business, personal, medical, charity, other
    public var id: String { rawValue }
    public var title: String { rawValue.capitalized }
}

public enum TripSource: String, Codable, Sendable {
    case manual, gps
}

public struct Coordinate: Codable, Equatable, Sendable {
    public var latitude: Double
    public var longitude: Double
    public init(latitude: Double, longitude: Double) {
        self.latitude = latitude
        self.longitude = longitude
    }
    public var isValid: Bool {
        latitude.isFinite && longitude.isFinite &&
        (-90...90).contains(latitude) && (-180...180).contains(longitude)
    }
}

public struct Vehicle: Codable, Identifiable, Equatable, Sendable {
    public var id: UUID
    public var name: String
    public init(id: UUID = UUID(), name: String) {
        self.id = id
        self.name = name
    }
}

public struct Trip: Codable, Identifiable, Equatable, Sendable {
    public var id: UUID
    public var vehicleID: UUID
    public var start: Date
    public var end: Date
    public var distanceMeters: Double
    public var category: TripCategory
    public var source: TripSource
    public var note: String
    public var startCoordinate: Coordinate?
    public var endCoordinate: Coordinate?

    public init(id: UUID = UUID(), vehicleID: UUID, start: Date, end: Date,
                distanceMeters: Double, category: TripCategory, source: TripSource,
                note: String = "", startCoordinate: Coordinate? = nil,
                endCoordinate: Coordinate? = nil) {
        self.id = id
        self.vehicleID = vehicleID
        self.start = start
        self.end = end
        self.distanceMeters = distanceMeters
        self.category = category
        self.source = source
        self.note = note
        self.startCoordinate = startCoordinate
        self.endCoordinate = endCoordinate
    }

    public var miles: Double { distanceMeters / 1_609.344 }
}

/// Durable aggregate, not a full route. Only committed fixes are recoverable.
public struct PendingGPS: Codable, Equatable, Sendable {
    public var id: UUID
    public var vehicleID: UUID
    public var category: TripCategory
    public var start: Date
    public var distanceMeters: Double = 0
    public var acceptedFixCount: Int = 0
    public var firstCoordinate: Coordinate?
    public var lastFix: GPSFix?

    public init(id: UUID = UUID(), vehicleID: UUID, category: TripCategory, start: Date) {
        self.id = id
        self.vehicleID = vehicleID
        self.category = category
        self.start = start
    }

    public func finish(end: Date, note: String = "") -> Trip? {
        guard acceptedFixCount > 0, let lastFix,
              ArchiveValidation.validDate(end), end.timeIntervalSince1970 > start.timeIntervalSince1970, end >= lastFix.time else { return nil }
        return Trip(id: id, vehicleID: vehicleID, start: start, end: end,
                    distanceMeters: distanceMeters, category: category, source: .gps,
                    note: note, startCoordinate: firstCoordinate, endCoordinate: lastFix.coordinate)
    }
}

public struct TripArchive: Codable, Equatable, Sendable {
    public static let currentSchema = 2
    public var schemaVersion: Int
    public var vehicles: [Vehicle]
    public var trips: [Trip]
    public var pendingGPS: PendingGPS?

    public init(schemaVersion: Int = TripArchive.currentSchema, vehicles: [Vehicle] = [],
                trips: [Trip] = [], pendingGPS: PendingGPS? = nil) {
        self.schemaVersion = schemaVersion
        self.vehicles = vehicles
        self.trips = trips
        self.pendingGPS = pendingGPS
    }
    public var isEmpty: Bool { vehicles.isEmpty && trips.isEmpty && pendingGPS == nil }
}

public enum ArchiveError: LocalizedError {
    case invalid(String)
    case unsupportedVersion(Int)
    case tooLarge
    case restoreRequiresEmptyArchive
    case changedOnDisk

    public var errorDescription: String? {
        switch self {
        case .invalid(let reason): return "Invalid archive: \(reason)"
        case .unsupportedVersion(let version): return "Unsupported archive version \(version)."
        case .tooLarge: return "Archive exceeds the supported size limit."
        case .changedOnDisk: return "The archive changed on disk. Reopen the app before editing."
        case .restoreRequiresEmptyArchive: return "Restore is available only into an empty archive."
        }
    }
}

public enum ArchiveValidation {
    public static let maxArchiveBytes = 32 * 1024 * 1024
    public static let maxDistanceMeters = 1_609_344_000.0
    public static let maxNoteBytes = 16_384

    public static func validate(_ archive: TripArchive) throws {
        guard archive.schemaVersion == TripArchive.currentSchema else {
            throw ArchiveError.unsupportedVersion(archive.schemaVersion)
        }
        let vehicleIDs = Set(archive.vehicles.map(\.id))
        let tripIDs = Set(archive.trips.map(\.id))
        guard vehicleIDs.count == archive.vehicles.count,
              tripIDs.count == archive.trips.count else { throw ArchiveError.invalid("duplicate identifier") }
        guard archive.vehicles.allSatisfy({
            !$0.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && $0.name.utf8.count <= 512
        }) else { throw ArchiveError.invalid("vehicle name") }
        for trip in archive.trips {
            guard vehicleIDs.contains(trip.vehicleID), validDate(trip.start), validDate(trip.end),
                  trip.end.timeIntervalSince1970 > trip.start.timeIntervalSince1970,
                  validDistance(trip.distanceMeters),
                  trip.note.utf8.count <= maxNoteBytes,
                  trip.startCoordinate?.isValid ?? true, trip.endCoordinate?.isValid ?? true else {
                throw ArchiveError.invalid("trip fields or vehicle reference")
            }
        }
        if let draft = archive.pendingGPS {
            guard vehicleIDs.contains(draft.vehicleID), !tripIDs.contains(draft.id) else {
                throw ArchiveError.invalid("GPS draft reference")
            }
            try validateDraft(draft)
        }
    }

    static func validateDraft(_ draft: PendingGPS) throws {
        guard validDate(draft.start), validDistance(draft.distanceMeters),
              draft.acceptedFixCount >= 0 else { throw ArchiveError.invalid("GPS draft") }
        if draft.acceptedFixCount == 0 {
            guard draft.firstCoordinate == nil, draft.lastFix == nil, draft.distanceMeters == 0 else {
                throw ArchiveError.invalid("empty GPS draft")
            }
            return
        }
        guard let first = draft.firstCoordinate, first.isValid, let last = draft.lastFix,
              last.isValid, last.time >= draft.start else { throw ArchiveError.invalid("GPS draft fix") }
        if draft.acceptedFixCount == 1 {
            guard first == last.coordinate, draft.distanceMeters == 0 else {
                throw ArchiveError.invalid("single GPS fix")
            }
        } else {
            try validateSegments(count: draft.acceptedFixCount - 1, distance: draft.distanceMeters,
                                 from: first, since: draft.start, to: last)
        }
    }

    // The archive retains endpoints only. A single segment is reconstructible,
    // while a longer path can legitimately return to its initial coordinate.
    static func validateSegments(count: Int, distance: Double, from first: Coordinate,
                                 since start: Date, to last: GPSFix) throws {
        let duration = last.time.timeIntervalSince(start)
        let displacement = TripRecorder.distance(from: first, to: last.coordinate)
        let tolerance = 0.001 // meters, including subtraction of cumulative values
        guard count > 0, duration > 0, Double(count) * 12 <= distance + tolerance,
              distance <= duration * 70 + tolerance,
              displacement <= distance + tolerance,
              count != 1 || abs(displacement - distance) <= tolerance
        else { throw ArchiveError.invalid("inconsistent GPS distance") }
    }

    static func validDistance(_ value: Double) -> Bool {
        value.isFinite && value >= 0 && value <= maxDistanceMeters
    }

    static func validDate(_ value: Date) -> Bool {
        // Bound imported dates to a practical, formatter-safe range (1900–2200).
        value.timeIntervalSince1970.isFinite &&
        (-2_208_988_800.0...7_258_118_400.0).contains(value.timeIntervalSince1970)
    }
}
