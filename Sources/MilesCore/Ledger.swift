import Foundation

/// Serializes validation, ordering and disk I/O away from the main actor.
/// A failed transaction never publishes its tentative state.
actor Ledger {
    struct Snapshot: Sendable {
        let archive: TripArchive
        let newestFirst: [Trip]
    }

    enum Change: Sendable {
        case addVehicle(String)
        case saveTrip(Trip, editing: Bool)
        case delete(Set<UUID>)
        case begin(PendingGPS)
        case progress(PendingGPS)
        case finish(UUID, end: Date, interrupted: Bool)
        case discard(UUID)
        case restore(TripArchive)
    }

    private let repository: TripRepository
    private var snapshot: Snapshot?
    private var liveID: UUID?

    init(repository: TripRepository) { self.repository = repository }

    func open() throws -> Snapshot {
        snapshot = nil
        liveID = nil
        let archive = try repository.load()
        let result = Snapshot(archive: archive, newestFirst: ordered(archive))
        snapshot = result
        return result
    }

    private func ordered(_ archive: TripArchive) -> [Trip] {
        archive.trips.sorted { $0.start > $1.start }
    }

    func apply(_ change: Change) throws -> Snapshot {
        guard let previous = snapshot else { throw ArchiveError.invalid("unavailable archive") }
        var archive = previous.archive
        var reorder = false
        var nextID = liveID
        switch change {
        case .addVehicle(let name):
            archive.vehicles.append(Vehicle(name: name.trimmingCharacters(in: .whitespacesAndNewlines)))
        case .saveTrip(let trip, let editing):
            if editing {
                guard let index = archive.trips.firstIndex(where: { $0.id == trip.id }) else {
                    throw ArchiveError.invalid("trip no longer exists")
                }
                let old = archive.trips[index]
                guard old.source == trip.source, old.startCoordinate == trip.startCoordinate,
                      old.endCoordinate == trip.endCoordinate,
                      old.source == .manual || (old.distanceMeters == trip.distanceMeters &&
                        old.start == trip.start && old.end == trip.end) else {
                    throw ArchiveError.invalid("recorded fields cannot be edited")
                }
                archive.trips[index] = trip
            } else {
                guard trip.source == .manual else { throw ArchiveError.invalid("manual trip required") }
                archive.trips.append(trip)
            }
            reorder = true
        case .delete(let ids):
            guard !ids.isEmpty, ids.isSubset(of: Set(archive.trips.map(\.id))) else {
                throw ArchiveError.invalid("selection changed")
            }
            archive.trips.removeAll { ids.contains($0.id) }
            reorder = true
        case .begin(let draft):
            guard archive.pendingGPS == nil, draft.acceptedFixCount == 0 else {
                throw ArchiveError.invalid("unfinished GPS trip")
            }
            archive.pendingGPS = draft
            nextID = draft.id
        case .progress(let draft):
            guard liveID == draft.id, archive.pendingGPS?.id == draft.id else {
                throw ArchiveError.invalid("recording is not active")
            }
            do { try repository.updateGPS(draft) }
            catch { liveID = nil; throw error }
            archive.pendingGPS = draft
            let result = Snapshot(archive: archive, newestFirst: previous.newestFirst)
            snapshot = result
            return result
        case .finish(let id, let end, let interrupted):
            guard let draft = archive.pendingGPS, draft.id == id, interrupted || id == liveID,
                  let trip = draft.finish(end: end, note: interrupted ?
                    "Recovered partial GPS trip. Distance may be incomplete." : "") else {
                throw ArchiveError.invalid("no usable GPS fix or invalid ending time")
            }
            archive.trips.append(trip)
            archive.pendingGPS = nil
            nextID = nil
            reorder = true
        case .discard(let id):
            guard archive.pendingGPS?.id == id else { throw ArchiveError.invalid("GPS trip changed") }
            archive.pendingGPS = nil
            nextID = nil
        case .restore(let imported):
            guard archive.isEmpty else { throw ArchiveError.restoreRequiresEmptyArchive }
            archive = imported
            nextID = nil
            reorder = true
        }
        try repository.save(archive)
        let result = Snapshot(archive: archive, newestFirst: reorder ? ordered(archive) : previous.newestFirst)
        liveID = nextID
        snapshot = result
        return result
    }
}

enum ManualDistance {
    static func meters(_ text: String, separator: String, original: Trip?) -> Double? {
        // A note-only edit must not round-trip the original distance through miles.
        if let original, text == String(original.miles) { return original.distanceMeters }
        let input = text.trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: separator, with: ".")
        guard input.utf8.allSatisfy({ (48...57).contains($0) || $0 == 46 }),
              let miles = Double(input), miles.isFinite, (0...1_000_000).contains(miles) else { return nil }
        return miles * 1_609.344
    }
}
