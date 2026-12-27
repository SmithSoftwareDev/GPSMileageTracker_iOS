import Foundation
import CoreLocation
import SwiftUI
import UniformTypeIdentifiers

@main
@MainActor
struct GPSMileageTrackerApp: App {
    @StateObject private var store = MilesStore(repository: AppEnvironment.repository())
    @StateObject private var tracker = LiveTripTracker(driver: AppEnvironment.location())
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            Group {
                if store.loading { ProgressView("Opening trips") }
                else { RootView() }
            }
            .environmentObject(store)
            .environmentObject(tracker)
            .overlay {
                if phase != .active {
                    Color(uiColor: .systemBackground).ignoresSafeArea()
                        .overlay(Text("Mileage Tracker").font(.headline))
                }
            }
            .onChange(of: store.readOnly) { blocked in
                if blocked && (tracker.isRecording || tracker.starting) { tracker.stop() }
            }
            .onChange(of: phase) { value in
                if value == .active { tracker.authorizationChanged() }
                if value == .background && tracker.starting { tracker.stop() }
            }
        }
    }
}

private struct RootView: View {
    @EnvironmentObject var store: MilesStore

    var body: some View {
        TabView {
            TripsView().tabItem { Label("Trips", systemImage: "car.fill") }
            VehiclesView().tabItem { Label("Vehicles", systemImage: "car.side") }
            DataView().tabItem { Label("Data", systemImage: "externaldrive") }
        }
        .alert("GPS Mileage Tracker & Log", isPresented: Binding(
            get: { store.errorMessage != nil },
            set: { if !$0 { store.errorMessage = nil } }
        )) {
            Button("OK", role: .cancel) { store.errorMessage = nil }
        } message: { Text(store.errorMessage ?? "") }
    }
}

private struct EditorRoute: Identifiable {
    let id = UUID()
    var trip: Trip?
}

private struct TripsView: View {
    @EnvironmentObject var store: MilesStore
    @EnvironmentObject var tracker: LiveTripTracker
    @State private var editor: EditorRoute?
    @State private var selectedVehicle: UUID?
    @State private var category: TripCategory = .business
    @State private var discardID: UUID?
    @State private var deletionIDs: Set<UUID> = []

    private var orderedTrips: [Trip] { store.orderedTrips }

    var body: some View {
        NavigationStack {
            List {
                if store.readOnly {
                    Section { Text("Archive unavailable. No changes or exports allowed.").foregroundStyle(.secondary) }
                }
                Section("GPS trip") {
                    if let pending = store.archive.pendingGPS {
                        Text("\(pending.distanceMeters / 1_609.344, specifier: "%.2f") mi saved")
                            .font(.title2.monospacedDigit())
                        Text(tracker.isRecording ? tracker.status : "Unfinished trip — recording is not active.")
                            .accessibilityIdentifier("recordingState")
                            .foregroundStyle(.secondary)
                        if pending.acceptedFixCount == 1 {
                            Text("No movement measured yet. Short trips or weak GPS can show zero miles.")
                                .font(.caption)
                                .accessibilityIdentifier("noMovement")
                        }
                        if !tracker.isRecording && tracker.status != "GPS is off" {
                            Text(tracker.status).font(.caption)
                        }
                        if tracker.isRecording {
                            Button("Stop GPS") { tracker.stop() }
                        } else {
                            Text("Only saved fixes are included. Review the distance before using it.")
                                .font(.caption)
                            if let fix = pending.lastFix, fix.time > pending.start {
                                Button("Save partial trip") {
                                    store.submit(.finish(pending.id, end: fix.time, interrupted: true))
                                }.disabled(store.readOnly || store.busy)
                            } else {
                                Text("No usable trip duration yet. Discard and enter mileage manually if needed.")
                                    .font(.caption)
                            }
                            Button("Discard unfinished trip", role: .destructive) { discardID = pending.id }
                                .disabled(store.readOnly || store.busy)
                        }
                        if tracker.isRecording {
                            Button("Stop & save") {
                                tracker.stop()
                                store.submit(.finish(pending.id, end: Date(), interrupted: false))
                            }.disabled(pending.acceptedFixCount == 0 || store.readOnly)
                        }
                    } else if let first = store.archive.vehicles.first {
                        Picker("Vehicle", selection: Binding(
                            get: { selectedVehicle ?? first.id },
                            set: { selectedVehicle = $0 }
                        )) {
                            ForEach(store.archive.vehicles) { Text($0.name).tag($0.id) }
                        }
                        Picker("Type", selection: $category) {
                            ForEach(TripCategory.allCases) { Text($0.title).tag($0) }
                        }
                        Text("Records estimated mileage and endpoints, including in the background until you stop. You can also enter trips manually.")
                            .font(.caption)
                        Button("Start GPS") {
                            tracker.start(store: store, vehicleID: selectedVehicle ?? first.id, category: category)
                        }.disabled(store.readOnly || tracker.starting || store.busy)
                        Text(tracker.status).font(.caption).foregroundStyle(.secondary)
                    } else {
                        Text("Add a vehicle first.").foregroundStyle(.secondary)
                    }
                }
                Section("Saved trips") {
                    if orderedTrips.isEmpty { Text("No trips yet").foregroundStyle(.secondary) }
                    ForEach(orderedTrips) { trip in
                        Button {
                            editor = EditorRoute(trip: trip)
                        } label: {
                            VStack(alignment: .leading, spacing: 4) {
                                VStack(alignment: .leading) {
                                    Text("\(trip.miles, specifier: "%.2f") mi").bold()
                                    Text(trip.category.title).font(.caption)
                                }
                                Text(trip.start.formatted(date: .abbreviated, time: .shortened))
                                    .font(.subheadline)
                                Text(store.archive.vehicles.first(where: { $0.id == trip.vehicleID })?.name ?? "Unknown vehicle")
                                    .font(.caption)
                                if !trip.note.isEmpty { Text(trip.note).font(.caption).lineLimit(2) }
                            }
                            .foregroundStyle(.primary)
                            .padding(.vertical, 4)
                            .accessibilityElement(children: .combine)
                        }
                        .accessibilityHint("Edit trip")
                        .accessibilityIdentifier("savedTrip")
                        .disabled(store.readOnly)
                    }
                    .onDelete { offsets in
                        let snapshot = orderedTrips
                        deletionIDs = Set(offsets.compactMap { snapshot.indices.contains($0) ? snapshot[$0].id : nil })
                    }
                    .deleteDisabled(store.readOnly)
                }
            }
            .navigationTitle("Mileage Tracker")
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button { editor = EditorRoute(trip: nil) } label: {
                        Label("Add trip", systemImage: "plus")
                    }
                    .disabled(store.archive.vehicles.isEmpty || store.readOnly)
                }
            }
            .sheet(item: $editor) { ManualTripView(trip: $0.trip) }
            .confirmationDialog("Discard unfinished GPS trip?", isPresented: Binding(
                get: { discardID != nil }, set: { if !$0 { discardID = nil } }
            ), titleVisibility: .visible, presenting: discardID) { id in
                Button("Discard", role: .destructive) { store.submit(.discard(id)) }
                Button("Cancel", role: .cancel) {}
            } message: { _ in Text("Its saved distance will be lost.") }
            .confirmationDialog("Delete selected trips?", isPresented: Binding(
                get: { !deletionIDs.isEmpty }, set: { if !$0 { deletionIDs = [] } }
            ), titleVisibility: .visible, presenting: deletionIDs) { selection in
                Button("Delete trips", role: .destructive) {
                    store.submit(.delete(selection))
                    deletionIDs = []
                }
                Button("Cancel", role: .cancel) { deletionIDs = [] }
            }
        }
    }
}

private struct ManualTripView: View {
    @EnvironmentObject var store: MilesStore
    @Environment(\.dismiss) var dismiss
    @Environment(\.scenePhase) private var phase
    let trip: Trip?
    @State private var start: Date
    @State private var end: Date
    @State private var milesText: String
    @State private var note: String
    @State private var category: TripCategory
    @State private var vehicleID: UUID?
    @State private var saving = false
    @State private var showInvalid = false
    @State private var saveError: String?

    init(trip: Trip?) {
        self.trip = trip
        let now = Date()
        _start = State(initialValue: trip?.start ?? now.addingTimeInterval(-60))
        _end = State(initialValue: trip?.end ?? now)
        _milesText = State(initialValue: trip.map { String($0.miles) } ?? "")
        _note = State(initialValue: trip?.note ?? "")
        _category = State(initialValue: trip?.category ?? .business)
        _vehicleID = State(initialValue: trip?.vehicleID)
    }

    var body: some View {
        NavigationStack {
            Form {
                Picker("Vehicle", selection: $vehicleID) {
                    Text("Choose vehicle").tag(Optional<UUID>.none)
                    ForEach(store.archive.vehicles) { Text($0.name).tag(Optional($0.id)) }
                }
                .pickerStyle(.menu)
                .accessibilityIdentifier("tripVehicle")
                if trip?.source == .gps {
                    LabeledContent("Recorded distance", value: String(format: "%.2f mi", trip?.miles ?? 0))
                    LabeledContent("Start", value: start.formatted(date: .abbreviated, time: .shortened))
                    LabeledContent("End", value: end.formatted(date: .abbreviated, time: .shortened))
                } else {
                    DatePicker("Start", selection: $start)
                    DatePicker("End", selection: $end)
                    TextField("Miles", text: $milesText).keyboardType(.decimalPad).accessibilityIdentifier("miles")
                }
                Picker("Type", selection: $category) {
                    ForEach(TripCategory.allCases) { Text($0.title).tag($0) }
                }
                .pickerStyle(.menu)
                .accessibilityIdentifier("tripCategory")
                TextField("Notes (optional)", text: $note, axis: .vertical).lineLimit(2...4)
                    .autocorrectionDisabled()
                    .accessibilityIdentifier("notes")
            }
            .navigationTitle(trip == nil ? "Manual Trip" : "Edit Trip")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) { Button("Save") { save() } }
            }
            .privacySensitive()
            .opacity(phase == .active ? 1 : 0)
            .disabled(saving)
            .interactiveDismissDisabled(saving)
            .onAppear { if vehicleID == nil { vehicleID = store.archive.vehicles.first?.id } }
            .alert("Check trip details", isPresented: $showInvalid) {
                Button("OK", role: .cancel) { saveError = nil }
            } message: { Text(saveError ?? "Enter a valid distance, choose a vehicle, and ensure end is after start.") }
        }
    }

    private func save() {
        guard let vehicleID else { showInvalid = true; return }
        var updated: Trip
        if let trip, trip.source == .gps {
            updated = trip
            updated.vehicleID = vehicleID
            updated.category = category
            updated.note = note
        } else {
            let decimalSeparator = Locale.current.decimalSeparator ?? "."
            guard let meters = ManualDistance.meters(milesText, separator: decimalSeparator, original: trip),
                  end > start else { showInvalid = true; return }
            updated = Trip(id: trip?.id ?? UUID(), vehicleID: vehicleID, start: start, end: end,
                           distanceMeters: meters, category: category, source: .manual, note: note,
                           startCoordinate: trip?.startCoordinate, endCoordinate: trip?.endCoordinate)
        }
        guard !saving else { return }
        saving = true
        store.submit(.saveTrip(updated, editing: trip != nil)) { success in
            saving = false
            if success { dismiss(); return }
            saveError = store.errorMessage ?? "Your changes were not saved."
            store.errorMessage = nil
            showInvalid = true
        }
    }
}

private struct VehiclesView: View {
    @EnvironmentObject var store: MilesStore
    @State private var newVehicle = ""

    var body: some View {
        NavigationStack {
            Form {
                Section("Add vehicle") {
                    TextField("Vehicle name", text: $newVehicle).autocorrectionDisabled()
                    Button("Add") {
                        let name = newVehicle
                        store.submit(.addVehicle(name)) { success in
                            if success && name == newVehicle { newVehicle = "" }
                        }
                    }.disabled(newVehicle.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || store.readOnly || store.busy)
                }
                Section("Vehicles") {
                    if store.archive.vehicles.isEmpty { Text("No vehicles yet").foregroundStyle(.secondary) }
                    ForEach(store.archive.vehicles) { Text($0.name) }
                }
            }
            .navigationTitle("Vehicles")
        }
    }
}

private struct DataView: View {
    @EnvironmentObject var store: MilesStore
    @State private var exportDocument: ArchiveDocument?
    @State private var exportType: UTType = .json
    @State private var exportName = "mileage-backup"
    @State private var working = false
    @State private var exporting = false
    @State private var importing = false
    @State private var imported: TripArchive?

    var body: some View {
        NavigationStack {
            Form {
                Section("Local records") {
                    LabeledContent("Trips", value: String(store.archive.trips.count))
                    LabeledContent("Vehicles", value: String(store.archive.vehicles.count))
                    Button("Export CSV") { export(csv: true) }.disabled(store.readOnly)
                    Button("Export full JSON backup") { export(csv: false) }.disabled(store.readOnly)
                    Button("Restore JSON backup") { importing = true }
                        .disabled(store.readOnly || !store.archive.isEmpty)
                    if working { ProgressView("Preparing file") }
                    Text("Restore requires an empty archive. Plaintext exports may be copied to cloud services. JSON includes GPS endpoints and any unfinished trip. CSV contains saved trips only. Open as text to avoid spreadsheet formulas.")
                        .font(.caption)
                }
                Section("Privacy") {
                    Text("GPS Mileage Tracker & Log").font(.headline)
                    Text("No account, analytics, cloud sync, maps or network services are implemented. In-app records use device file protection; exports are not app-encrypted.")
                    Text("The app requests backup exclusion for its archive. After your first unlock, the archive can remain accessible while locked. Removing a trip does not erase previously exported copies.")
                }
                Section("GPS") {
                    Text("GPS is an estimate. Only manually started recording is implemented. Automatic trip detection, full routes and offline maps are not included.")
                }
            }
            .disabled(working || store.busy)
            .navigationTitle("Data & Privacy")
            .fileExporter(isPresented: $exporting, document: exportDocument,
                          contentType: exportType, defaultFilename: exportName) { result in
                if let message = BackupTransfer.exportCompletion(result, document: &exportDocument) {
                    store.errorMessage = message
                }
            }
            .onChange(of: exporting) { active in
                if !active { exportDocument = nil }
            }
            .fileImporter(isPresented: $importing, allowedContentTypes: [.json]) { result in
                guard !store.readOnly, store.archive.isEmpty else { return }
                imported = nil
                working = true
                Task { @MainActor in
                    defer { working = false }
                    do {
                        let url = try result.get()
                        imported = try await Task.detached { try BackupTransfer.read(url) }.value
                    } catch {
                        if (error as? CocoaError)?.code != .userCancelled {
                            store.errorMessage = "Unable to read this backup. Check the file and archive version."
                        }
                    }
                }
            }
            .confirmationDialog("Restore backup?", isPresented: Binding(
                get: { imported != nil }, set: { if !$0 { imported = nil } }
            ), titleVisibility: .visible, presenting: imported) { backup in
                Button("Restore") {
                    store.submit(.restore(backup))
                    imported = nil
                }
                Button("Cancel", role: .cancel) { imported = nil }
            } message: { backup in
                Text("Restore \(backup.trips.count) trips and \(backup.vehicles.count) vehicles. An unfinished GPS trip, if present, will remain stopped.")
            }
        }
    }

    private func export(csv: Bool) {
        guard !working, !store.readOnly else { return }
        let value = store.archive
        working = true
        Task { @MainActor in
            defer { working = false }
            do {
                let data = try await Task.detached { try BackupTransfer.export(value, csv: csv) }.value
                guard !store.readOnly else { return }
                exportType = csv ? .commaSeparatedText : .json
                exportName = csv ? "mileage-trips" : "mileage-backup"
                exportDocument = ArchiveDocument(data: data)
                exporting = true
            } catch {
                store.errorMessage = "Unable to prepare export. Check the archive and file size."
            }
        }
    }
}
