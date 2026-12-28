import Foundation

/// What pushes San Francisco's water above or below the tide table, by cause:
/// 14 days back to 7 ahead by the hour, and 90 days by the day
/// (`drivers-9414290.json`, format in backend/jobs/drivers.py).
///
/// Every level is a 25-hour mean, so the tide's own swing is out of it, and the
/// causes add up to the total. The split is a regression, not a measurement.
public struct TideDrivers: Sendable, Equatable {
    /// Metres above (+) or below (−) the tide table. `total` and `other` are nil where the gauge had a gap.
    public struct Sample: Sendable, Equatable {
        public var date: Date
        public var total: Double?
        /// Sea-level rise since the tide table's epoch.
        public var seaLevel: Double
        /// El Niño and the coast-wide ocean signal.
        public var ocean: Double
        public var river: Double
        public var wind: Double
        public var pressure: Double
        /// What the causes above don't explain.
        public var other: Double?

        public var weather: Double { wind + pressure }
        /// The level without today's weather.
        public var calm: Double { seaLevel + ocean + river + (other ?? 0) }
    }

    public let station: String
    public let issued: Date
    public let hourly: [Sample]
    public let daily: [Sample]
    /// Index in `hourly` of the hour the file calls now.
    public let nowIndex: Int
    /// Sea-level pressure (hPa) outside the Golden Gate, on the hours of `hourly`.
    public let pressureHPa: [Double]
    /// Central Pacific (Niño 3.4) temperature above normal, °C.
    public let nino34: Double
    /// Sacramento and San Joaquin flow into the Delta, m³/s.
    public let inflow: Double
    public let notes: [String]

    public enum LoadError: Error, Equatable { case malformed(String) }

    /// Older than this, the file no longer says why the water is where it is now.
    public static let maximumAge: TimeInterval = 12 * 3_600

    public func isCurrent(at now: Date) -> Bool { now.timeIntervalSince(issued) < Self.maximumAge && index(at: now) != nil }

    /// Index in `hourly` nearest `date`, or nil outside it.
    public func index(at date: Date) -> Int? {
        guard let first = hourly.first else { return nil }
        let i = Int((date.timeIntervalSince(first.date) / 3_600).rounded())
        return hourly.indices.contains(i) ? i : nil
    }

    /// The stations this file explains: the gauge, and places that follow it.
    public static func covers(_ station: Station) -> Bool {
        guard station.source == .noaaCoops else { return false }
        return station.code == SFBay.referenceCode || DelayedStation.following(station)?.gaugeCode == SFBay.referenceCode
    }

    // MARK: Decoding

    private struct File: Decodable {
        struct Now: Decodable { let t: Double }
        struct Grid: Decodable {
            let start: Double, step: Double
            let total: [Double?]
            let parts: [String: [Double?]]
        }
        struct Context: Decodable {
            let pressure_hpa: [Double]
            let nino34: Double
            let outflow_m3s: Double
        }
        let station: String, issued: Double, unit: String
        let now: Now, hourly: Grid, daily: Grid, context: Context
        let notes: [String]?
    }

    public init(data: Data) throws {
        let f = try JSONDecoder().decode(File.self, from: data)
        guard f.unit == "m" else { throw LoadError.malformed("unit \(f.unit)") }
        station = f.station
        issued = Date(timeIntervalSince1970: f.issued)
        hourly = try Self.samples(f.hourly, step: 3_600)
        // A day's value sits at its middle, so a clock change can't move it to another date.
        daily = try Self.samples(f.daily, step: 86_400, offset: 43_200)
        nowIndex = Int(((f.now.t - f.hourly.start) / 3_600).rounded())
        guard hourly.indices.contains(nowIndex), hourly[nowIndex].total != nil else { throw LoadError.malformed("now") }
        guard f.context.pressure_hpa.count == hourly.count else { throw LoadError.malformed("pressure") }
        pressureHPa = f.context.pressure_hpa
        nino34 = f.context.nino34
        inflow = f.context.outflow_m3s
        notes = f.notes ?? []
    }

    private static func samples(_ g: File.Grid, step: Double, offset: Double = 0) throws -> [Sample] {
        guard g.step == step, !g.total.isEmpty else { throw LoadError.malformed("grid") }
        func part(_ id: String) throws -> [Double?] {
            guard let v = g.parts[id], v.count == g.total.count else { throw LoadError.malformed(id) }
            return v
        }
        func whole(_ id: String) throws -> [Double] {
            try part(id).map { v in
                guard let v else { throw LoadError.malformed(id) }
                return v
            }
        }
        let sea = try whole("sealevel"), ocean = try whole("ocean"), river = try whole("river")
        let wind = try whole("wind"), pressure = try whole("pressure"), other = try part("other")
        return g.total.indices.map { i in
            Sample(date: Date(timeIntervalSince1970: g.start + Double(i) * step + offset), total: g.total[i], seaLevel: sea[i],
                   ocean: ocean[i], river: river[i], wind: wind[i], pressure: pressure[i], other: other[i])
        }
    }
}

// MARK: - In words

extension TideDrivers {
    /// Below this (m), weather is as good as calm.
    public static let calmWeather = 0.013

    /// Is the ocean's part El Niño's (or La Niña's) doing?
    private var oceanCause: String {
        if nino34 >= 0.5, hourly[nowIndex].ocean > 0 { return " from El Niño" }
        if nino34 <= -0.5, hourly[nowIndex].ocean < 0 { return " from La Niña" }
        return ""
    }

    /// The largest lift from weather still to come, if it adds clearly to what weather does at `i`.
    public func comingLift(after i: Int) -> Sample? {
        guard let m = hourly.dropFirst(i + 1).max(by: { $0.weather < $1.weather }), m.weather - hourly[i].weather >= 0.08, m.weather >= 0.05 else { return nil }
        return m
    }

    /// Why the water is where it is at hour `i`, in a sentence or two.
    public func reason(at i: Int) -> String {
        let s = hourly[i], w = s.weather
        let ocean = abs(s.ocean) < 0.03 ? nil : (s.ocean > 0 ? "a high ocean" : "a low ocean") + oceanCause
        let effect = abs(w) < Self.calmWeather ? "Weather is barely moving it."
            : w < 0 ? "Weather is holding it down." : "Weather is lifting it."
        guard let ocean else { return effect }
        if w > 0, w > s.ocean { return "Mostly weather, on top of \(ocean)." }
        return "Mostly \(ocean). \(effect)"
    }
}

/// Fetches the drivers file (Info.plist `TideDriversURL`).
public struct TideDriversClient: Sendable {
    public let api: APIClient
    public let url: URL

    public init(api: APIClient, url: URL) {
        self.api = api
        self.url = url
    }

    public func drivers() async throws -> TideDrivers {
        var e = Endpoint(source: .surgeFeed, url: url, cacheTTL: 30 * 60)
        e.staleIfError = TideDrivers.maximumAge
        let data = try await api.data(for: e)
        do { return try TideDrivers(data: data) } catch { throw APIError.decoding(source: .surgeFeed, message: "\(error)") }
    }
}
