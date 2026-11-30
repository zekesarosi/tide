import Foundation

/// A past high or low as it was measured: the tide-table extreme and the
/// observed extreme it became.
public struct RecordedTide: Sendable, Hashable, Identifiable {
    public var id: Date { table.date }
    /// The tide-table (astronomical) high or low.
    public var table: TideExtreme
    /// The measured extreme: when it happened and how high the water got.
    public var observed: TideExtreme

    public var kind: TideExtremeKind { table.kind }
    /// The recorded surge: how far the measured extreme beat the tide table.
    public var surge: Double { observed.height - table.height }
}

extension WaterLevelForecast {
    /// Every tide-table high and low before the forecast was issued, paired
    /// with the observed extreme within ±3 h. An extreme on the edge of that
    /// window is just a slope (or a gap in the record), so it's left out.
    public var recordedTides: [RecordedTide] {
        guard let first = observed.first?.date else { return [] }
        let window: TimeInterval = 3 * 3_600
        let pts = observed.points
        return astronomical.extrema().compactMap { t in
            guard t.date < issued, t.date - window >= first else { return nil }
            let lo = pts.partitioningIndex { $0.date >= t.date - window }
            let hi = pts.partitioningIndex { $0.date > t.date + window }
            guard hi - lo >= 3 else { return nil }
            var best = lo
            for i in lo..<hi where t.kind == .high ? pts[i].value > pts[best].value : pts[i].value < pts[best].value {
                best = i
            }
            guard best != lo, best != hi - 1 else { return nil }
            return RecordedTide(table: t, observed: Self.refined(pts[best - 1], pts[best], pts[best + 1], kind: t.kind))
        }
    }

    /// The turn between three evenly spaced samples, by parabolic fit, so an
    /// hourly record doesn't put every high and low on the hour.
    static func refined(_ a: TimeSeriesPoint, _ b: TimeSeriesPoint, _ c: TimeSeriesPoint, kind: TideExtremeKind) -> TideExtreme {
        let h = b.date.timeIntervalSince(a.date)
        let denom = a.value - 2 * b.value + c.value
        guard denom != 0, abs(c.date.timeIntervalSince(b.date) - h) < 1 else {
            return TideExtreme(date: b.date, height: b.value, kind: kind)
        }
        let x = Swift.min(Swift.max(0.5 * (a.value - c.value) / denom, -0.5), 0.5)
        return TideExtreme(date: b.date + x * h, height: b.value - 0.25 * (a.value - c.value) * x, kind: kind)
    }
}

private extension Array {
    /// The first index whose element satisfies `predicate` (which must be
    /// false then true along the array).
    func partitioningIndex(where predicate: (Element) -> Bool) -> Int {
        var lo = 0, hi = count
        while lo < hi {
            let m = (lo + hi) / 2
            if predicate(self[m]) { hi = m } else { lo = m + 1 }
        }
        return lo
    }
}
