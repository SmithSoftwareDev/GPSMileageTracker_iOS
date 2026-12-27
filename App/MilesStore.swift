import Foundation
import SwiftUI

@MainActor
final class MilesStore: ObservableObject {
    @Published private(set) var archive = TripArchive()
    @Published private(set) var orderedTrips: [Trip] = []
    @Published private(set) var readOnly = true
    @Published private(set) var loading = true
    @Published private(set) var outstanding = 0
    @Published var errorMessage: String?
    private let ledger: Ledger
    private var last: Task<Void, Never>?
    var busy: Bool { loading || outstanding > 0 }

    init(repository: TripRepository) {
        ledger = Ledger(repository: repository)
        last = Task {
            do {
                publish(try await ledger.open())
                readOnly = false
            } catch {
                errorMessage = "Unable to read your archive. Changes and exports are disabled. Existing files were left in place."
            }
            loading = false
        }
    }

    private func publish(_ snapshot: Ledger.Snapshot) {
        archive = snapshot.archive
        orderedTrips = snapshot.newestFirst
    }

    // Chain callbacks in submission order, including the final GPS batch before Stop.
    func submit(_ change: Ledger.Change, completion: @escaping (Bool) -> Void = { _ in }) {
        guard !readOnly else {
            errorMessage = "Archive unavailable. Changes are disabled."
            completion(false)
            return
        }
        outstanding += 1
        let previous = last
        last = Task {
            await previous?.value
            defer { outstanding -= 1 }
            do {
                guard !readOnly else { throw ArchiveError.changedOnDisk }
                publish(try await ledger.apply(change))
                completion(true)
            } catch {
                if case ArchiveError.changedOnDisk = error { readOnly = true }
                errorMessage = (error as? ArchiveError)?.errorDescription ??
                    "Changes were not saved. Check available storage and access, then retry."
                completion(false)
            }
        }
    }

    func waitForPendingWrites() async { await last?.value }
}
