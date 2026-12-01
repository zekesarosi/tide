import XCTest
@testable import TideKit

final class SurgeFeedTests: XCTestCase {
    let now = Date(timeIntervalSince1970: 1_793_570_400) // 2026-11-02T00:00Z
    let station = Station(source: .noaaCoops, code: "9414290", name: "San Francisco", latitude: 37.806, longitude: -122.465)

    var predictor: HarmonicPredictor {
        HarmonicPredictor(constituents: [
            HarmonicConstituent(name: "M2", amplitude: 0.58, phaseGMT: 200, speed: 28.984104),
            HarmonicConstituent(name: "K1", amplitude: 0.37, phaseGMT: 220, speed: 15.041069),
        ], meanLevel: 0.97)
    }

    /// 33 days of 6-minute readings: tide + `anomaly`.
    func observations(anomaly: Double = 0.10, until end: Date? = nil) -> TimeSeries {
        var pts: [TimeSeriesPoint] = []
        var t = now - 33 * 86_400
        let last = end ?? now
        while t <= last {
            pts.append(.init(date: t, value: predictor.height(at: t) + anomaly + 0.01 * sin(t.timeIntervalSince1970 / 30_000)))
            t += 360
        }
        return TimeSeries(points: pts)
    }

    func weather() -> [MetSample] {
        (0..<(43 * 24)).map { h in
            let t = now - 33 * 86_400 + Double(h) * 3_600
            return MetSample(date: t, pressure: 1014 + 4 * sin(Double(h) / 50), windSpeed: 5 + 3 * sin(Double(h) / 30), windDirection: 290)
        }
    }

    /// A feed issued at `issued` forecasting a constant `level` (NOAA basis), with σ = `sigma`.
    func feed(issued: Date, level: Double = 0.30, sigma: Double = 0.05, observedOffset: Double = -0.01,
              kernel: [[Double]]? = nil) -> SurgeFeed.StationForecast {
        let n = 168
        let z = 1.2816
        let obsStart = issued - 47 * 3_600
        // The feed's own residual for the past 48 h: ours plus `observedOffset` (a slightly different tide table).
        let obs: [Double?] = (0..<48).map { i in
            let t = obsStart + Double(i) * 3_600
            return 0.10 + 0.01 * sin(t.timeIntervalSince1970 / 30_000) + observedOffset
        }
        return SurgeFeed.StationForecast(
            station: station.id, name: "San Francisco", issued: issued, model: "ridge-main", forcing: "aifs",
            start: issued + 3_600, stepSeconds: 3_600,
            residual: ["p025": Array(repeating: level - 1.96 * sigma, count: n), "p100": Array(repeating: level - z * sigma, count: n),
                       "p500": Array(repeating: level, count: n), "p900": Array(repeating: level + z * sigma, count: n),
                       "p975": Array(repeating: level + 1.96 * sigma, count: n)],
            observedResidual: .init(start: obsStart, values: obs),
            nudgeKernel: kernel ?? Array(repeating: Array(repeating: 0, count: n), count: 12),
            verification: .init(windowDays: 60, issues: 240, leads: [6, 24, 72, 120, 168],
                                 rmseM: [0.027, 0.026, 0.044, 0.060, 0.069], rawRmseM: nil, biasM: nil, coverage80: 0.8))
    }

    func forecast(with feed: SurgeFeed.StationForecast?, obs: TimeSeries? = nil) -> WaterLevelForecast {
        TotalWaterLevelForecaster.forecast(ForecastInputs(
            station: station, datum: .mllw, issueTime: now, horizonHours: 14 * 24, astronomical: .harmonic(predictor),
            observations: obs ?? observations(), forcing: weather(), surgeFeed: feed))
    }

    func testDecodesPublishedFeed() throws {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "surge-feed", withExtension: "json", subdirectory: "Fixtures"))
        let feed = try SurgeFeed.decode(Data(contentsOf: url))
        let sf = try XCTUnwrap(feed.stations["noaa-coops:9414290"])
        XCTAssertEqual(sf.median.count, 168)
        XCTAssertEqual(sf.start, sf.issued + 3_600)
        XCTAssertEqual(sf.end, sf.issued + 168 * 3_600)
        XCTAssertEqual(sf.nudgeKernel?.count, 12)
        XCTAssertEqual(sf.observedPoints.count, 48, accuracy: 2)
        let v = try XCTUnwrap(sf.value(at: sf.issued + 24 * 3_600))
        XCTAssertEqual(v.mean, sf.median[23], accuracy: 1e-9)
        XCTAssertGreaterThan(v.sigma, 0.005)
        XCTAssertNotNil(sf.verifiedRMSE(nearLead: 24))
    }

    func testFeedReplacesTheSurgeThenHandsBackToTheDeviceModel() throws {
        let f = forecast(with: feed(issued: now))
        let info = try XCTUnwrap(f.surgeFeed)
        XCTAssertEqual(info.forcingName, "ECMWF AIFS")
        // Aligned: the feed's residual reads 1 cm low against ours.
        XCTAssertEqual(info.alignment, 0.01, accuracy: 0.002)
        XCTAssertTrue(f.notes.contains { $0.contains("Golden Gate model") }, "\(f.notes)")

        let inFeed = f.surge.filter { $0.date > now && $0.date <= info.end }
        XCTAssertEqual(inFeed.count, 168)
        for p in inFeed {
            XCTAssertEqual(p.surge, 0.30 + info.alignment, accuracy: 1e-6)
            XCTAssertEqual(p.sigma, 0.05, accuracy: 1e-3)
            XCTAssertEqual(p.feedWeight, 1)
            XCTAssertEqual(p.officialWeight, 0)
            XCTAssertNotNil(p.onDeviceSurge)
        }
        // After the feed: no jump, then back toward the on-device model.
        let after = f.surge.filter { $0.date > info.end }
        let first = try XCTUnwrap(after.first), lastFeed = try XCTUnwrap(inFeed.last)
        XCTAssertEqual(first.surge, lastFeed.surge, accuracy: 0.02)
        let later = try XCTUnwrap(after.first { $0.date >= info.end + 66 * 3_600 })
        XCTAssertLessThan(try XCTUnwrap(later.feedWeight), 0.1)
        XCTAssertEqual(later.surge, try XCTUnwrap(later.onDeviceSurge), accuracy: 0.02)
        // The total curve follows the feed.
        let t = now + 12 * 3_600
        let total = try XCTUnwrap(f.total.value(at: t, maxGap: 600))
        XCTAssertEqual(total, predictor.height(at: t) + 0.30 + info.alignment, accuracy: 0.002)
    }

    func testTheLatestReadingNudgesTheFeedByItsKernel() throws {
        // Issued 3 h ago; the water has since come in 21 cm under it (0.10 vs 0.31).
        var kernel = Array(repeating: Array(repeating: 0.0, count: 168), count: 12)
        kernel[2] = Array(repeating: 0.5, count: 168)
        let f = forecast(with: feed(issued: now - 3 * 3_600, kernel: kernel))
        let info = try XCTUnwrap(f.surgeFeed)
        let miss = try XCTUnwrap(info.latestMiss)
        XCTAssertEqual(miss, -0.21, accuracy: 0.01)
        let p = try XCTUnwrap(f.surge.first { $0.date == now + 6 * 3_600 })
        XCTAssertEqual(p.surge, 0.30 + info.alignment + 0.5 * miss, accuracy: 1e-6)
    }

    func testAStaleFeedIsIgnored() {
        let f = forecast(with: feed(issued: now - 13 * 3_600))
        XCTAssertNil(f.surgeFeed)
        XCTAssertTrue(f.surge.allSatisfy { $0.feedWeight == nil })
        XCTAssertTrue(f.notes.contains { $0.contains("out of date") }, "\(f.notes)")
    }

    func testWithoutAFeedNothingChanges() {
        let a = forecast(with: nil)
        XCTAssertNil(a.surgeFeed)
        XCTAssertFalse(a.notes.contains { $0.contains("Golden Gate") })
    }
}
