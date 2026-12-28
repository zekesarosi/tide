import Foundation

/// Satellite sea-surface height over the Pacific, above or below normal: one
/// frame every few days for about three months (`pacific-ssh.deflate`, format
/// in backend/jobs/pacific.py; NOAA CoastWatch blended altimetry).
public struct SeaHeightMap: Sendable {
    public enum LoadError: Error, Equatable { case badHeader, unsupportedVersion(Int), truncated }

    private struct Header: Decodable {
        let version: Int
        let west: Double, south: Double, step: Double
        let width: Int, height: Int
        let unit_m: Double
        let missing: Int
        let times: [Double]
    }

    /// Centre of the first cell, degrees east (0–360) and north.
    public let west: Double
    public let south: Double
    public let step: Double
    public let width: Int
    public let height: Int
    public let times: [Date]
    private let unit: Double
    private let missing: Int8
    private let cells: [Int8]

    /// Parses the decompressed file.
    public init(data: Data) throws {
        let b = [UInt8](data)
        guard b.count >= 4 else { throw LoadError.truncated }
        let n = Int(b[0]) | Int(b[1]) << 8 | Int(b[2]) << 16 | Int(b[3]) << 24
        guard n > 0, b.count >= 4 + n else { throw LoadError.truncated }
        guard let h = try? JSONDecoder().decode(Header.self, from: Data(b[4..<4 + n])) else { throw LoadError.badHeader }
        guard h.version == 1 else { throw LoadError.unsupportedVersion(h.version) }
        guard h.width > 1, h.height > 1, h.width <= 4_096, h.height <= 4_096, h.step > 0, !h.times.isEmpty, h.times.count <= 1_000,
              let gap = Int8(exactly: h.missing) else { throw LoadError.badHeader }
        guard b.count - 4 - n == h.width * h.height * h.times.count else { throw LoadError.truncated }
        west = h.west; south = h.south; step = h.step; width = h.width; height = h.height
        times = h.times.map { Date(timeIntervalSince1970: $0) }
        unit = h.unit_m
        missing = gap
        cells = b[(4 + n)...].map { Int8(bitPattern: $0) }
    }

    /// Height (m) in a cell, or nil over land and where there is no data. Row 0 is the south.
    public func value(frame: Int, column: Int, row: Int) -> Double? {
        let v = cells[(frame * height + row) * width + column]
        return v == missing ? nil : Double(v) * unit
    }

    /// Mean of the cells with data within `radius` degrees of a point.
    public func value(frame: Int, latitude: Double, longitude: Double, radius: Double = 1) -> Double? {
        let lon = longitude < 0 ? longitude + 360 : longitude
        let c = Int(((lon - west) / step).rounded()), r = Int(((latitude - south) / step).rounded()), k = Int((radius / step).rounded(.up))
        var sum = 0.0, n = 0.0
        for row in max(r - k, 0)...max(min(r + k, height - 1), 0) {
            for col in max(c - k, 0)...max(min(c + k, width - 1), 0) where row < height && col < width {
                if let v = value(frame: frame, column: col, row: row) { sum += v; n += 1 }
            }
        }
        return n > 0 ? sum / n : nil
    }

    /// A frame with its gaps filled from their neighbours, `passes` cells deep,
    /// so colour runs under the drawn coastline. NaN where still empty.
    public func filled(frame: Int, passes: Int = 4) -> [Float] {
        var g = (0..<width * height).map { i in value(frame: frame, column: i % width, row: i / width).map(Float.init) ?? .nan }
        for _ in 0..<passes {
            let old = g
            for row in 0..<height {
                for col in 0..<width where old[row * width + col].isNaN {
                    var sum: Float = 0, n: Float = 0
                    for r in max(row - 1, 0)...min(row + 1, height - 1) {
                        for c in max(col - 1, 0)...min(col + 1, width - 1) where !old[r * width + c].isNaN { sum += old[r * width + c]; n += 1 }
                    }
                    if n > 0 { g[row * width + col] = sum / n }
                }
            }
        }
        return g
    }
}
