import Foundation

public enum ArchiveCodec {
    private struct Header: Decodable { let schemaVersion: Int }

    public static func decode(_ data: Data) throws -> TripArchive {
        guard data.count <= ArchiveValidation.maxArchiveBytes else { throw ArchiveError.tooLarge }
        try ArchiveStructure.check(data)
        let version = try JSONDecoder().decode(Header.self, from: data).schemaVersion
        let decoder = JSONDecoder()
        switch version {
        case 1: decoder.dateDecodingStrategy = .iso8601
        case TripArchive.currentSchema: decoder.dateDecodingStrategy = .secondsSince1970
        default: throw ArchiveError.unsupportedVersion(version)
        }
        var archive = try decoder.decode(TripArchive.self, from: data)
        // The previous format did not define pending GPS records.
        if version == 1 {
            guard archive.pendingGPS == nil else { throw ArchiveError.invalid("unexpected legacy GPS draft") }
            archive.schemaVersion = TripArchive.currentSchema
        }
        try ArchiveValidation.validate(archive)
        return archive
    }

    public static func encode(_ archive: TripArchive) throws -> Data {
        try ArchiveValidation.validate(archive)
        return try encodeValue(archive)
    }

    static func encodeValue<T: Encodable>(_ archive: T) throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        encoder.dateEncodingStrategy = .secondsSince1970
        let data = try encoder.encode(archive)
        guard data.count <= ArchiveValidation.maxArchiveBytes else { throw ArchiveError.tooLarge }
        return data
    }
}

/// Single-process repository. A writer must have loaded the current bytes or
/// be creating a new file. The app never shares its directory with providers.
public final class TripRepository {
    public let directory: URL
    public var archiveURL: URL { directory.appendingPathComponent("trips.json") }

    private static let lock = NSLock()
    private let write: (Data, URL) throws -> Void
    private var lastBytes: Data?
    private var blocked = false
    private var draftCache: (body: Data, draft: PendingGPS)?

    public convenience init(directory: URL) {
        self.init(directory: directory, write: Self.writeAtomic)
    }

    init(directory: URL, write: @escaping (Data, URL) throws -> Void) {
        self.directory = directory
        self.write = write
    }

    static func writeAtomic(_ data: Data, to url: URL) throws {
        #if os(iOS)
        var dir = url.deletingLastPathComponent()
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try dir.setResourceValues(values)
        try data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        #else
        try data.write(to: url, options: .atomic)
        #endif
    }

    public func load() throws -> TripArchive {
        Self.lock.lock()
        defer { Self.lock.unlock() }
        blocked = true
        let data = try currentBytes()
        if lastBytes != nil && data == nil { throw ArchiveError.changedOnDisk }
        let archive = try data.map(ArchiveCodec.decode) ?? TripArchive()
        lastBytes = data
        draftCache = nil
        blocked = false
        return archive
    }

    private func currentBytes() throws -> Data? {
        do { return try Self.readBounded(archiveURL) }
        catch let error as POSIXError where error.code == .ENOENT { return nil }
    }

    public static func readBounded(_ url: URL) throws -> Data {
        guard url.isFileURL else { throw ArchiveError.invalid("local file required") }
        let fd = url.withUnsafeFileSystemRepresentation { path -> Int32 in
            guard let path else { return -1 }
            return open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        }
        guard fd >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else {
            throw ArchiveError.invalid("regular file required")
        }
        guard info.st_size <= ArchiveValidation.maxArchiveBytes else { throw ArchiveError.tooLarge }
        var result = Data()
        while let chunk = try handle.read(upToCount: 64 * 1024), !chunk.isEmpty {
            guard chunk.count <= ArchiveValidation.maxArchiveBytes - result.count else {
                throw ArchiveError.tooLarge
            }
            result.append(chunk)
        }
        return result
    }

    private func commit(_ data: Data) throws {
        guard !blocked, try currentBytes() == lastBytes else { throw ArchiveError.changedOnDisk }
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try write(data, archiveURL)
        lastBytes = data
    }

    public func save(_ archive: TripArchive) throws {
        Self.lock.lock()
        defer { Self.lock.unlock() }
        if let draft = archive.pendingGPS {
            try ArchiveValidation.validate(archive)
            var body = archive
            body.pendingGPS = nil
            let bytes = try ArchiveCodec.encodeValue(body)
            try commit(Self.join(bytes, draft))
            draftCache = (bytes, draft)
        } else {
            try commit(ArchiveCodec.encode(archive))
            draftCache = nil
        }
    }

    /// Reuse the validated, unchanged trip array. Each batch still replaces
    /// a complete standalone schema-2 archive in one atomic write.
    public func updateGPS(_ draft: PendingGPS) throws {
        Self.lock.lock()
        defer { Self.lock.unlock() }
        guard let (body, old) = draftCache,
              draft.id == old.id, draft.vehicleID == old.vehicleID,
              draft.start == old.start, draft.category == old.category,
              draft.acceptedFixCount > old.acceptedFixCount,
              draft.distanceMeters >= old.distanceMeters,
              old.firstCoordinate == nil || old.firstCoordinate == draft.firstCoordinate,
              let next = draft.lastFix, old.lastFix.map({ next.time > $0.time }) ?? true
        else { throw ArchiveError.invalid("stale GPS update") }
        try ArchiveValidation.validateDraft(draft)
        if let previous = old.lastFix {
            try ArchiveValidation.validateSegments(count: draft.acceptedFixCount - old.acceptedFixCount,
                                                   distance: draft.distanceMeters - old.distanceMeters,
                                                   from: previous.coordinate, since: previous.time, to: next)
        }
        try commit(Self.join(body, draft))
        draftCache = (body, draft)
    }

    // Both fragments are generated internally by JSONEncoder, never taken
    // from an import. Avoid interpolating any user-controlled strings.
    private static func join(_ body: Data, _ draft: PendingGPS) throws -> Data {
        var result = Data(#"{"pendingGPS":"#.utf8)
        result.append(try ArchiveCodec.encodeValue(draft))
        result.append(44)
        guard body.first == 123, body.count - 1 <= ArchiveValidation.maxArchiveBytes - result.count else {
            throw ArchiveError.tooLarge
        }
        result.append(body.dropFirst())
        return result
    }
}
