import XCTest
@testable import TideKit

final class BayDatumTests: XCTestCase {
    func testExactAtBenchmarks() {
        for b in BayDatum.benchmarks {
            XCTAssertEqual(BayDatum.mslAboveMLLW(latitude: b.latitude, longitude: b.longitude), b.mslAboveMLLW, accuracy: 1e-9, b.code)
        }
    }

    func testStaysWithinTheBenchmarksRange() {
        let values = BayDatum.benchmarks.map(\.mslAboveMLLW)
        let lo = values.min()!, hi = values.max()!
        // The model's box, on a grid.
        for lat in stride(from: 37.70, through: 37.95, by: 0.025) {
            for lon in stride(from: -122.80, through: -122.30, by: 0.025) {
                let v = BayDatum.mslAboveMLLW(latitude: lat, longitude: lon)
                XCTAssertTrue(v >= lo - 1e-9 && v <= hi + 1e-9, "\(lat), \(lon): \(v)")
            }
        }
        // Between the Gate (0.951) and Alameda (1.051), the range grows into the bay.
        let mid = BayDatum.mslAboveMLLW(latitude: 37.79, longitude: -122.38)
        XCTAssertGreaterThan(mid, 0.951)
        XCTAssertLessThan(mid, 1.051)
    }
}
