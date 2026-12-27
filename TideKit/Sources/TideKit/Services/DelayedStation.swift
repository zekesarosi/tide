import Foundation

/// A place without its own live gauge that follows a nearby one: the same
/// readings, tide and forecast, a fixed time later.
public struct DelayedStation: Sendable, Hashable {
    /// NOAA code of the place itself (a predictions-only station).
    public let code: String
    public let name: String
    public let latitude: Double
    public let longitude: Double
    /// NOAA code and short name of the gauge it follows.
    public let gaugeCode: String
    public let gaugeName: String
    /// How much later the water arrives than at the gauge, seconds.
    public let delay: TimeInterval

    public var delayMinutes: Int { Int((delay / 60).rounded()) }

    /// Sausalito follows San Francisco 12 minutes later. Checked against Marin
    /// County's radar sensor at Waldo Point Harbor, 3–26 Dec 2026 (5,483
    /// six-minute readings): 12 min fits best, with a mean difference of
    /// 0.3 cm and an RMS of 2.8 cm. NOAA's own offsets for Sausalito are
    /// +10 min (high) and +14 min (low).
    public static let sausalito = DelayedStation(
        code: "9414806", name: "Sausalito", latitude: 37.8467, longitude: -122.4770,
        gaugeCode: SFBay.referenceCode, gaugeName: "San Francisco", delay: 12 * 60)

    public static let all: [DelayedStation] = [sausalito]

    public static func following(_ station: Station) -> DelayedStation? {
        guard station.source == .noaaCoops else { return nil }
        return all.first { $0.code == station.code }
    }

    /// `stations` plus each delayed station whose gauge is in the list. Safe to repeat.
    public static func adding(to stations: [Station]) -> [Station] {
        stations + all.compactMap { d in
            guard !stations.contains(where: { $0.source == .noaaCoops && $0.code == d.code }),
                  var s = stations.first(where: { $0.source == .noaaCoops && $0.code == d.gaugeCode }) else { return nil }
            s.code = d.code
            s.name = d.name
            s.latitude = d.latitude
            s.longitude = d.longitude
            return s
        }
    }

    /// The gauge to fetch for `station`, which carries the gauge's time zone and NWS id.
    func gauge(for station: Station) -> Station {
        var g = station
        g.code = gaugeCode
        g.name = gaugeName
        if let b = SFBay.station(code: gaugeCode) {
            g.latitude = b.latitude
            g.longitude = b.longitude
        }
        return g
    }

    var note: String {
        "\(name) has no live NOAA gauge: readings, tide and forecast are the \(gaugeName) gauge's, \(delayMinutes) minutes later."
    }
}

extension HarmonicConstituent {
    /// The same wave arriving `delay` seconds later.
    func delayed(by delay: TimeInterval) -> HarmonicConstituent {
        var c = self
        c.phaseGMT = (phaseGMT + speed * delay / 3_600).truncatingRemainder(dividingBy: 360)
        return c
    }
}

extension TimeSeries {
    func delayed(by delay: TimeInterval) -> TimeSeries {
        TimeSeries(points: points.map { TimeSeriesPoint(date: $0.date + delay, value: $0.value) })
    }
}
