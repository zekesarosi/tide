import XCTest
@testable import TideKit

final class DelayedStationTests: XCTestCase {
    let now = Date(timeIntervalSince1970: 1_793_570_400) // 2026-11-02T00:00Z
    let delay = DelayedStation.sausalito.delay
    let sf = Station(source: .noaaCoops, code: "9414290", name: "San Francisco", region: "CA", latitude: 37.8063, longitude: -122.4659,
                     timeZoneIdentifier: "America/Los_Angeles", nwsLID: "FTPC1", capabilities: [.harmonics, .observations, .predictions])

    func testCatalogueGainsSausalitoOnce() throws {
        let once = DelayedStation.adding(to: [sf])
        XCTAssertEqual(once.map(\.code), ["9414290", "9414806"])
        XCTAssertEqual(DelayedStation.adding(to: once), once)
        XCTAssertEqual(once[1].name, "Sausalito")
        XCTAssertEqual(once[1].timeZoneIdentifier, sf.timeZoneIdentifier)
        XCTAssertEqual(DelayedStation.sausalito.gauge(for: once[1]).id, sf.id)
        // No gauge in the list (e.g. NOAA failed): nothing to follow.
        XCTAssertTrue(DelayedStation.adding(to: []).isEmpty)
        XCTAssertNil(DelayedStation.following(sf))
    }

    /// The widget and the app read the same cached list, which may be from before Sausalito.
    func testOldCachedListGainsSausalitoInOrder() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".json")
        defer { try? FileManager.default.removeItem(at: url) }
        let cache = StationCatalogCache(url: url)
        var seattle = sf
        (seattle.code, seattle.name, seattle.region) = ("9447130", "Seattle", "WA")
        try cache.save([sf, seattle])
        XCTAssertEqual(cache.load()?.stations.map(\.name), ["San Francisco", "Sausalito", "Seattle"])
    }

    /// Shifting the phases is shifting the clock, to well under a millimetre.
    func testDelayedTideIsTheSameCurveLater() throws {
        let c = try NOAACoopsDecoding.harmonicConstituents(from: Fixtures.data("harcon_9414290"))
        let a = HarmonicPredictor(constituents: c, meanLevel: 0.95)
        let b = HarmonicPredictor(constituents: c.map { $0.delayed(by: delay) }, meanLevel: 0.95)
        for h in stride(from: 0.0, to: 24 * 60, by: 5) {
            let t = now + h * 3_600
            XCTAssertEqual(b.height(at: t + delay), a.height(at: t), accuracy: 0.0005)
        }
    }

    /// End to end: Sausalito fetches only San Francisco's data, and its forecast is San Francisco's, 12 minutes later.
    func testForecastFollowsSanFrancisco() async throws {
        let c = try NOAACoopsDecoding.harmonicConstituents(from: Fixtures.data("harcon_9414290"))
        let datums = try NOAACoopsDecoding.datums(from: Fixtures.data("datums_9414290"))
        let tide = HarmonicPredictor(constituents: c, meanLevel: try XCTUnwrap(datums.offset(of: .msl, relativeTo: .mllw)))
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(identifier: "UTC")
        f.dateFormat = "yyyy-MM-dd HH:mm"
        // Readings up to now, 20 cm above the tide.
        let rows = (0...(33 * 240)).map { i -> [String: String] in
            let t = now - Double(i) * 360
            return ["t": f.string(from: t), "v": String(format: "%.3f", tide.height(at: t) + 0.2), "s": "0", "f": "0,0,0,0", "q": "p"]
        }
        let api = APIClient(identity: AppIdentity(appName: "Test", version: "1", contact: "t@example.com"),
                            credentials: InMemoryCredentialStore([:]), transport: RoutingTransport([
                                "9414290/harcon": try Fixtures.data("harcon_9414290"),
                                "9414290/datums": try Fixtures.data("datums_9414290"),
                                "datagetter": try JSONSerialization.data(withJSONObject: ["data": rows]),
                            ]), maxAttempts: 1, baseBackoff: 0.01, hostSpacing: [:])
        let service = ForecastService(api: api)
        let options = ForecastOptions(horizonHours: 48)
        let sausalito = DelayedStation.adding(to: [sf])[1]
        let a = try await service.forecast(for: sf, options: options, now: now).forecast
        let b = try await service.forecast(for: sausalito, options: options, now: now).forecast

        XCTAssertEqual(b.station.name, "Sausalito")
        XCTAssertTrue(b.notes.first?.contains("12 minutes later") == true)
        XCTAssertFalse(a.notes.contains { $0.contains("minutes later") })

        XCTAssertFalse(b.observed.isEmpty)
        XCTAssertLessThanOrEqual(try XCTUnwrap(b.observed.last).date, now)
        for p in b.observed.points.suffix(50) {
            XCTAssertEqual(p.value, try XCTUnwrap(a.observed.value(at: p.date - delay)), accuracy: 0.002)
        }
        XCTAssertFalse(b.total.isEmpty)
        for p in b.total.points where p.date > now + 3_600 {
            guard let v = a.total.value(at: p.date - delay) else { continue }
            XCTAssertEqual(p.value, v, accuracy: 0.02)
        }

        // Every forecast high and low is the one event for its line in the tide table, so all surfaces give one time.
        let table = b.astronomical.extrema().filter { $0.date > now && $0.date < b.horizon }
        XCTAssertGreaterThan(table.count, 5)
        XCTAssertEqual(table.compactMap { b.event(for: $0) }, b.events)
        let past = try XCTUnwrap(b.astronomical.extrema().first { $0.date < now - 6 * 3_600 })
        XCTAssertNil(b.event(for: past))
    }
}
