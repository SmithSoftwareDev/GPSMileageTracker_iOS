import Foundation

public enum TripCSV {
    public static func export(_ archive: TripArchive) throws -> String {
        try ArchiveValidation.validate(archive)
        let vehicles = Dictionary(uniqueKeysWithValues: archive.vehicles.map { ($0.id, $0.name) })
        var result = "id,start,end,vehicle,category,source,miles,note\r\n"
        let iso = ISO8601DateFormatter()
        for trip in archive.trips.sorted(by: { $0.start < $1.start }) {
            let columns = [trip.id.uuidString, iso.string(from: trip.start),
                           iso.string(from: trip.end), spreadsheetSafe(vehicles[trip.vehicleID] ?? ""),
                           trip.category.rawValue, trip.source.rawValue,
                           String(format: "%.3f", locale: Locale(identifier: "en_US_POSIX"), trip.miles),
                           spreadsheetSafe(trip.note)]
            let row = columns.map(escape).joined(separator: ",") + "\r\n"
            guard row.utf8.count <= ArchiveValidation.maxArchiveBytes - result.utf8.count else {
                throw ArchiveError.tooLarge
            }
            result += row
        }
        return result
    }

    // Quoting alone does not prevent formula interpretation by spreadsheets.
    private static func spreadsheetSafe(_ value: String) -> String {
        for scalar in value.unicodeScalars {
            if scalar == "\t" || scalar == "\r" || scalar == "\n" { return "'" + value }
            if scalar.properties.isWhitespace || scalar.properties.isDefaultIgnorableCodePoint ||
               scalar.properties.generalCategory == .control || scalar.properties.generalCategory == .format {
                continue
            }
            if "=+-@＝＋－＠".unicodeScalars.contains(scalar) { return "'" + value }
            break
        }
        return value
    }

    private static func escape(_ field: String) -> String {
        // Delimiters are scalars even when joined to a combining mark.
        guard field.utf8.contains(where: { $0 == 44 || $0 == 34 || $0 == 13 || $0 == 10 }) else {
            return field
        }
        var result = "\""
        for scalar in field.unicodeScalars {
            if scalar == "\"" { result += "\"" }
            result.unicodeScalars.append(scalar)
        }
        result += "\""
        return result
    }
}
