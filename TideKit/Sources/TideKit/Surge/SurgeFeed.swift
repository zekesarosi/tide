import Foundation

/// The Golden Gate model's published surge forecast (`surge-feed.json`).
///
/// Written every few hours by `.github/workflows/surge-feed.yml`
/// (`research/tide-models/scripts/surge_feed.py`): a model trained on 1980–2014
/// hourly data from 20 West Coast gauges and weather at 6 points, driven by
/// ECMWF AIFS, with an online bias correction. It forecasts the non-tidal
/// residual (observed − NOAA tide prediction) for 1–168 h. In tests on
/// 2025–26 it was about 30 % more accurate than the on-device model.
public struct SurgeFeed: Sendable, Codable, Hashable {
    public var version: Int
    public var generated: Date
    /// Keyed by station id, e.g. `noaa-coops:9414290`.
    public var stations: [String: StationForecast]

    public struct StationForecast: Sendable, Codable, Hashable {
        public var station: String
        public var name: String
        /// Time of the latest observation the forecast starts from.
        public var issued: Date
        public var model: String
        /// Weather model that drove it (`aifs` or `gfs`).
        public var forcing: String
        /// First forecast hour (issued + 1 h).
        public var start: Date
        public var stepSeconds: Double
        /// Residual quantiles (m), one value per step: p025, p100, p500, p900, p975.
        public var residual: [String: [Double]]
        /// Observed residual (NOAA basis) for the 48 h up to `issued`, hourly.
        public var observedResidual: ObservedSeries
        /// Expected later miss per unit of the miss seen k hours after issue (row k − 1).
        public var nudgeKernel: [[Double]]?
        public var verification: Verification?

        public struct ObservedSeries: Sendable, Codable, Hashable {
            public var start: Date
            public var values: [Double?]
        }

        public struct Verification: Sendable, Codable, Hashable {
            public var windowDays: Int
            public var issues: Int
            public var leads: [Int]
            public var rmseM: [Double]
            public var rawRmseM: [Double]?
            public var biasM: [Double]?
            public var coverage80: Double?
        }

        public var median: [Double] { residual["p500"] ?? [] }
        public var end: Date { start + Double(max(median.count - 1, 0)) * stepSeconds }

        /// Median and σ (from the 80 % interval) at `date`, linearly interpolated.
        public func value(at date: Date) -> (mean: Double, sigma: Double)? {
            guard let p50 = residual["p500"], let p10 = residual["p100"], let p90 = residual["p900"],
                  !p50.isEmpty, p10.count == p50.count, p90.count == p50.count else { return nil }
            let x = date.timeIntervalSince(start) / stepSeconds
            guard x >= 0, x <= Double(p50.count - 1) else { return nil }
            let i = Int(x.rounded(.down)), f = x - Double(i)
            let j = min(i + 1, p50.count - 1)
            func lerp(_ a: [Double]) -> Double { a[i] + (a[j] - a[i]) * f }
            return (lerp(p50), max((lerp(p90) - lerp(p10)) / (2 * 1.2816), 0.005))
        }

        /// Hourly observed residual points (NOAA basis).
        public var observedPoints: [TimeSeriesPoint] {
            observedResidual.values.enumerated().compactMap { i, v in
                v.map { TimeSeriesPoint(date: observedResidual.start + Double(i) * 3_600, value: $0) }
            }
        }

        /// RMSE (m) at the verified lead nearest `hours`.
        public func verifiedRMSE(nearLead hours: Int) -> Double? {
            guard let v = verification, !v.leads.isEmpty, v.leads.count == v.rmseM.count else { return nil }
            let k = v.leads.indices.min { abs(v.leads[$0] - hours) < abs(v.leads[$1] - hours) }!
            return v.rmseM[k]
        }
    }

    public static func decode(_ data: Data) throws -> SurgeFeed {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        d.dateDecodingStrategy = .iso8601
        return try d.decode(SurgeFeed.self, from: data)
    }
}

/// What the forecast says about the feed it used (nil: on-device model only).
public struct SurgeFeedInfo: Sendable, Codable, Hashable {
    public var modelName: String
    public var forcing: String
    public var issued: Date
    /// Last hour the feed covers; the on-device model takes over after it.
    public var end: Date
    /// Offset added to put the feed on this app's tide basis (m).
    public var alignment: Double
    /// Miss of the feed at the latest reading after it was issued (m), if any.
    public var latestMiss: Double?
    /// Verified accuracy over the last weeks (leads in hours, RMSE in m).
    public var verifiedLeads: [Int]
    public var verifiedRMSE: [Double]
    public var verifiedDays: Int?

    /// Human-readable weather model name.
    public var forcingName: String {
        switch forcing {
        case "aifs": return "ECMWF AIFS"
        case "gfs": return "NOAA GFS"
        default: return forcing.uppercased()
        }
    }

    public func verifiedRMSE(nearLead hours: Int) -> Double? {
        guard !verifiedLeads.isEmpty, verifiedLeads.count == verifiedRMSE.count else { return nil }
        let k = verifiedLeads.indices.min { abs(verifiedLeads[$0] - hours) < abs(verifiedLeads[$1] - hours) }!
        return verifiedRMSE[k]
    }
}

/// Fetches `surge-feed.json` from the configured URL (Info.plist `TideSurgeFeedURL`).
public struct SurgeFeedClient: Sendable {
    public let api: APIClient
    public let url: URL

    public init(api: APIClient, url: URL) {
        self.api = api
        self.url = url
    }

    /// Stations the published feed covers (a failed fetch is reported only for these).
    public static let coveredStations: Set<String> = ["noaa-coops:9414290"]

    /// The feed is republished every few hours; a short cache keeps app and
    /// widget refreshes from refetching it.
    public static let cacheTTL: TimeInterval = 15 * 60

    public func feed() async throws -> SurgeFeed {
        let data = try await api.data(for: Endpoint(source: .surgeFeed, url: url, cacheTTL: Self.cacheTTL))
        do {
            return try SurgeFeed.decode(data)
        } catch {
            throw APIError.decoding(source: .surgeFeed, message: "\(error)")
        }
    }

    /// This station's forecast, or nil if the feed doesn't cover it.
    public func forecast(for station: Station) async throws -> SurgeFeed.StationForecast? {
        try await feed().stations[station.id]
    }
}

/// Puts the feed's forecast in place of the on-device surge where it applies.
/// Pure, like the rest of `TotalWaterLevelForecaster`.
enum SurgeFeedBlend {
    /// A feed older than this is ignored (the nudge kernel covers 12 h).
    static let maxAge: TimeInterval = 12 * 3_600
    /// e-folding of the hand-over from the feed's last hour back to the on-device model.
    static let handoverHours = 24.0

    /// Mean residual of the readings in the last half hour before the newest one.
    static func latestResidual(_ observations: TimeSeries, astronomical: (Date) -> Double?) -> TimeSeriesPoint? {
        guard let end = observations.last?.date else { return nil }
        var sum = 0.0, t = 0.0, n = 0.0
        for p in observations.points.reversed() {
            guard end.timeIntervalSince(p.date) <= 30 * 60 else { break }
            guard let a = astronomical(p.date) else { continue }
            sum += p.value - a
            t += p.date.timeIntervalSince1970
            n += 1
        }
        return n > 0 ? TimeSeriesPoint(date: Date(timeIntervalSince1970: t / n), value: sum / n) : nil
    }

    struct Result {
        var points: [SurgeForecastPoint]
        var info: SurgeFeedInfo
    }

    /// - Parameters:
    ///   - device: the on-device model's hourly surge (already including the official blend, if any).
    ///   - residuals: hourly observed residuals on this app's tide basis.
    ///   - latest: the latest reading's residual (raw readings minus the tide at their own
    ///     times, averaged over the last half hour): an hourly mean of a part-hour is biased
    ///     by the tide moving within it.
    static func apply(_ feed: SurgeFeed.StationForecast, device: [SurgeForecastPoint], residuals: TimeSeries,
                      latest: TimeSeriesPoint?, now: Date, sigmaInflation: Double = 1) -> Result? {
        guard now.timeIntervalSince(feed.issued) <= maxAge, now >= feed.issued - 3_600,
              feed.end > now + 24 * 3_600, feed.value(at: feed.start) != nil else { return nil }

        // 1. Alignment: the feed's residual is observed − NOAA prediction; ours is
        //    observed − our harmonic prediction. Their median difference over the hours
        //    both cover is the (small) difference between the two tide predictions.
        var diffs: [Double] = []
        for p in feed.observedPoints {
            if let r = residuals.value(at: p.date, maxGap: 900) { diffs.append(r - p.value) }
        }
        let alignment = diffs.count >= 6 ? Stats.median(diffs) : 0

        // 2. Nudge: once the forecast is k hours old its miss at lead k is known; carry it
        //    forward with the kernel the feed ships (fitted on 2015–19 validation forecasts).
        var miss: Double?
        var missRow: [Double] = []
        if let kernel = feed.nudgeKernel, let last = latest, last.date <= now,
           last.date > feed.issued, now.timeIntervalSince(last.date) < 3 * 3_600 {
            let k = Int((last.date.timeIntervalSince(feed.issued) / 3_600).rounded())
            if k >= 1, k <= kernel.count, let f = feed.value(at: last.date) {
                miss = last.value - (f.mean + alignment)
                missRow = kernel[k - 1]
            }
        }
        func nudge(at date: Date) -> Double {
            guard let m = miss else { return 0 }
            let lead = Int((date.timeIntervalSince(feed.issued) / 3_600).rounded())
            guard lead >= 1, lead <= missRow.count else { return 0 }
            return m * missRow[lead - 1]
        }

        // 3. The feed in place of the on-device surge, then a hand-over at its end.
        var out: [SurgeForecastPoint] = []
        var lastFeed: (date: Date, delta: Double)?
        let inflation = sigmaInflation
        for var p in device {
            let onDevice = p.surge
            if p.date <= feed.end, let f = feed.value(at: p.date) {
                p.surge = f.mean + alignment + nudge(at: p.date)
                p.sigma = f.sigma * inflation
                p.officialWeight = 0
                p.feedWeight = 1
                p.onDeviceSurge = onDevice
                lastFeed = (p.date, p.surge - onDevice)
            } else if let lf = lastFeed, p.date > lf.date {
                let w = exp(-p.date.timeIntervalSince(lf.date) / 3_600 / handoverHours)
                p.surge = onDevice + lf.delta * w
                p.feedWeight = w
                p.onDeviceSurge = onDevice
            }
            out.append(p)
        }
        guard lastFeed != nil else { return nil }
        let v = feed.verification
        let info = SurgeFeedInfo(modelName: "Golden Gate model", forcing: feed.forcing, issued: feed.issued, end: feed.end,
                                 alignment: alignment, latestMiss: miss,
                                 verifiedLeads: v?.leads ?? [], verifiedRMSE: v?.rmseM ?? [], verifiedDays: v?.windowDays)
        return Result(points: out, info: info)
    }
}
