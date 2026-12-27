import Foundation
import SwiftUI
import UniformTypeIdentifiers

enum BackupTransfer {
    static func export(_ value: TripArchive, csv: Bool) throws -> Data {
        if csv { return Data(try TripCSV.export(value).utf8) }
        return try ArchiveCodec.encode(value)
    }

    static func read(_ url: URL) throws -> TripArchive {
        guard url.isFileURL else { throw ArchiveError.invalid("local file required") }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        var coordinationError: NSError?
        var result: Result<TripArchive, Error>?
        NSFileCoordinator().coordinate(readingItemAt: url, options: .withoutChanges,
                                       error: &coordinationError) { coordinated in
            result = Result { try ArchiveCodec.decode(TripRepository.readBounded(coordinated)) }
        }
        if let coordinationError { throw coordinationError }
        guard let result else { throw CocoaError(.fileReadUnknown) }
        return try result.get()
    }

    static func exportCompletion(_ result: Result<URL, Error>, document: inout ArchiveDocument?) -> String? {
        document = nil
        if case .failure(let error) = result, (error as? CocoaError)?.code != .userCancelled {
            return "Export failed. Check the destination and available storage."
        }
        return nil
    }
}

struct ArchiveDocument: FileDocument {
    static var readableContentTypes: [UTType] { [.json, .commaSeparatedText] }
    let data: Data
    init(data: Data) { self.data = data }
    init(configuration: ReadConfiguration) throws {
        guard let contents = configuration.file.regularFileContents else { throw CocoaError(.fileReadCorruptFile) }
        data = contents
    }
    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
        FileWrapper(regularFileWithContents: data)
    }
}
