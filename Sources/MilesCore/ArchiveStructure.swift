import Foundation

/// JSONDecoder ignores unknown fields and can silently choose one of two
/// identically named keys. Check object keys before converting to value types.
/// The decoder still owns JSON syntax, scalar types and required fields.
enum ArchiveStructure {
    private enum Shape {
        case archive, vehicles, trips, vehicle, trip, draft, fix, point

        var keys: Set<Substring> {
            switch self {
            case .archive: return ["vehicles", "trips", "schemaVersion", "pendingGPS"]
            case .vehicle: return ["id", "name"]
            case .trip: return ["id", "vehicleID", "start", "end", "category", "source", "distanceMeters",
                                "note", "startCoordinate", "endCoordinate"]
            case .draft: return ["id", "vehicleID", "start", "category", "distanceMeters",
                                 "acceptedFixCount", "firstCoordinate", "lastFix"]
            case .fix: return ["coordinate", "time", "horizontalAccuracyMeters"]
            case .point: return ["latitude", "longitude"]
            case .vehicles, .trips: return []
            }
        }
    }

    private struct Frame {
        let shape: Shape
        var remaining: Set<Substring>
        var key: Substring?
        init(_ shape: Shape) {
            self.shape = shape
            remaining = shape.keys
        }
    }

    static func check(_ data: Data) throws {
        let bad = ArchiveError.invalid("ambiguous or unexpected JSON structure")
        try data.withUnsafeBytes { (raw: UnsafeRawBufferPointer) in
            let bytes = raw.bindMemory(to: UInt8.self)
            var stack = [Frame]()
            var i = 0
            func space(_ c: UInt8) -> Bool { c == 32 || c == 9 || c == 10 || c == 13 }
            while i < bytes.count {
                let c = bytes[i]
                i += 1
                switch c {
                case 123: // {
                    let shape: Shape
                    switch stack.last?.shape {
                    case nil: shape = .archive
                    case .vehicles: shape = .vehicle
                    case .trips: shape = .trip
                    default:
                        switch stack.last?.key {
                        case "pendingGPS": shape = .draft
                        case "lastFix": shape = .fix
                        case "firstCoordinate", "coordinate", "startCoordinate", "endCoordinate": shape = .point
                        default: throw bad
                        }
                    }
                    guard stack.count < 5 else { throw bad }
                    stack.append(Frame(shape))
                case 91: // [
                    guard stack.count == 1 else { throw bad }
                    switch stack.last?.key {
                    case "vehicles": stack.append(Frame(.vehicles))
                    case "trips": stack.append(Frame(.trips))
                    default: throw bad
                    }
                case 125, 93:
                    guard stack.popLast() != nil else { throw bad }
                case 34:
                    let start = i
                    while i < bytes.count, bytes[i] != 34 {
                        if bytes[i] == 92 { i += 1 }
                        i += 1
                    }
                    guard i < bytes.count else { throw bad }
                    let end = i
                    i += 1
                    while i < bytes.count && space(bytes[i]) { i += 1 }
                    if i < bytes.count, bytes[i] == 58 {
                        guard !stack.isEmpty, end - start <= 64 else { throw bad }
                        let name = bytes[start..<end]
                        let key: Substring
                        if name.contains(92) {
                            key = try JSONDecoder().decode(String.self, from: Data(bytes[(start-1)...end]))[...]
                        } else {
                            key = String(decoding: name, as: UTF8.self)[...]
                        }
                        let index = stack.count - 1
                        guard stack[index].remaining.remove(key) != nil else { throw bad }
                        // Reject fractional or exponent tokens before floating-point
                        // conversion can round them into a supported version or count.
                        if key == "schemaVersion" || key == "acceptedFixCount" {
                            var j = i + 1
                            while j < bytes.count && space(bytes[j]) { j += 1 }
                            let digits = j
                            while j < bytes.count && (48...57).contains(bytes[j]) { j += 1 }
                            guard j > digits, j < bytes.count,
                                  space(bytes[j]) || bytes[j] == 44 || bytes[j] == 125 else { throw bad }
                        }
                        stack[index].key = key
                    }
                case 44:
                    while i < bytes.count && space(bytes[i]) { i += 1 }
                    guard i < bytes.count, bytes[i] != 125, bytes[i] != 93 else { throw bad }
                case 0: throw bad // UTF-8 only
                default: break
                }
            }
            guard stack.isEmpty else { throw bad }
        }
    }
}
