import XCTest
@testable import TideKit

final class TideDriversTests: XCTestCase {
    private func edited(_ change: (inout [String: Any]) -> Void) throws -> Data {
        var o = try XCTUnwrap(JSONSerialization.jsonObject(with: Fixtures.data("drivers-9414290")) as? [String: Any])
        change(&o)
        return try JSONSerialization.data(withJSONObject: o)
    }

    func testDecodesAndAddsUp() throws {
        let d = try TideDrivers(data: Fixtures.data("drivers-9414290"))
        XCTAssertEqual(d.hourly.count, 505)
        XCTAssertEqual(d.nowIndex, 336)
        XCTAssertEqual(d.daily.count, 90)
        for s in d.hourly + d.daily {
            XCTAssertEqual(s.calm + s.weather, try XCTUnwrap(s.total), accuracy: 0.001)
        }
        XCTAssertTrue(d.isCurrent(at: d.issued + 3_600))
        XCTAssertFalse(d.isCurrent(at: d.issued + 13 * 3_600))
        XCTAssertNil(d.index(at: d.issued + 30 * 86_400))
    }

    func testSaysWhy() throws {
        let d = try TideDrivers(data: Fixtures.data("drivers-9414290"))
        XCTAssertEqual(d.reason(at: d.nowIndex), "Mostly a high ocean from El Niño. Weather is holding it down.")
        let lift = try XCTUnwrap(d.comingLift(after: d.nowIndex))
        XCTAssertEqual(d.reason(at: try XCTUnwrap(d.index(at: lift.date))), "Mostly weather, on top of a high ocean from El Niño.")
        XCTAssertNil(d.comingLift(after: d.hourly.count - 1))
    }

    func testGaugeGapIsAllowedButABrokenPartIsNot() throws {
        let gap = try edited { o in
            var h = o["hourly"] as! [String: Any], p = h["parts"] as! [String: Any]
            var t = h["total"] as! [Any], x = p["other"] as! [Any]
            t[5] = NSNull(); x[5] = NSNull()
            h["total"] = t; p["other"] = x; h["parts"] = p; o["hourly"] = h
        }
        XCTAssertNil(try TideDrivers(data: gap).hourly[5].total)
        let short = try edited { o in
            var h = o["hourly"] as! [String: Any], p = h["parts"] as! [String: Any]
            p["wind"] = [0.1]; h["parts"] = p; o["hourly"] = h
        }
        XCTAssertThrowsError(try TideDrivers(data: short))
        XCTAssertThrowsError(try TideDrivers(data: edited { $0["unit"] = "ft" }))
    }

    func testCoversTheGaugeAndItsFollowers() {
        func s(_ code: String) -> Station {
            Station(source: .noaaCoops, code: code, name: "", latitude: 0, longitude: 0)
        }
        XCTAssertTrue(TideDrivers.covers(s("9414290")))
        XCTAssertTrue(TideDrivers.covers(s("9414806")))
        XCTAssertFalse(TideDrivers.covers(s("8518750")))
    }

    func testSeaHeightMap() throws {
        func file(_ cells: [Int8], version: Int = 1) -> Data {
            let h = Data(#"{"version":\#(version),"west":236,"south":37,"step":0.5,"width":3,"height":2,"unit_m":0.005,"missing":-128,"times":[0,86400]}"#.utf8)
            let n = UInt32(h.count)
            return Data([UInt8(n & 255), UInt8(n >> 8 & 255), 0, 0]) + h + Data(cells.map { UInt8(bitPattern: $0) })
        }
        let m = try SeaHeightMap(data: file([10, 20, -128, 30, 40, -128, -10, 0, 0, 0, 0, 0]))
        XCTAssertEqual(m.times.count, 2)
        XCTAssertEqual(m.value(frame: 0, column: 1, row: 1), 0.2)
        XCTAssertNil(m.value(frame: 0, column: 2, row: 0))
        XCTAssertEqual(try XCTUnwrap(m.value(frame: 1, latitude: 37, longitude: -124, radius: 0)), -0.05, accuracy: 1e-9)
        XCTAssertEqual(m.filled(frame: 0, passes: 1)[2], 0.15, accuracy: 1e-6) // mean of its neighbours 0.1 and 0.2
        XCTAssertThrowsError(try SeaHeightMap(data: file([1, 2, 3])))
        XCTAssertThrowsError(try SeaHeightMap(data: file([10, 20, -128, 30, 40, -128, -10, 0, 0, 0, 0, 0], version: 2)))
    }
}
