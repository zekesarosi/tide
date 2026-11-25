import Foundation

/// Chart datum for the San Francisco Bay mesh model, so its levels read on the
/// same scale as the station screens (metres above MLLW).
///
/// SFBOFS's `zeta` is a level above mean sea level: the tidemesh's mean Z0 at
/// the gauges (+0.17 to +0.20 m) is close to how far the observed mean of the
/// fit year (Nov 2025 – Oct 2026) stood above the 1983–2001 MSL (+0.12 to
/// +0.15 m). So a model level η (Z0 included) plus MSL − MLLW at that spot is
/// its height above MLLW. MSL − MLLW comes from the CO-OPS datums of the
/// stations below, inverse-distance weighted; it varies from 0.93 m at the
/// Gate to 1.15 m in the South Bay. Approximate: VDatum would do better.
public enum BayDatum {
    public struct Benchmark: Sendable, Hashable {
        public let code: String
        public let latitude: Double
        public let longitude: Double
        /// MSL above MLLW, metres (NTDE 1983–2001).
        public let mslAboveMLLW: Double
    }

    /// CO-OPS stations in and around the model's box with published MSL and
    /// MLLW (`datums.json`), checked 2026-11-25. Bolinas Lagoon (0.68 m) is
    /// left out: a lagoon's truncated lows don't speak for the open water
    /// around it.
    public static let benchmarks: [Benchmark] = [
        .init(code: "9414131", latitude: 37.5025, longitude: -122.4822, mslAboveMLLW: 0.911), // Pillar Point Harbor
        .init(code: "9414290", latitude: 37.8063, longitude: -122.4659, mslAboveMLLW: 0.951), // San Francisco (Golden Gate)
        .init(code: "9414317", latitude: 37.7900, longitude: -122.3870, mslAboveMLLW: 0.995), // Rincon Point, Pier 22 1/2
        .init(code: "9414358", latitude: 37.7300, longitude: -122.3570, mslAboveMLLW: 1.085), // Hunters Point
        .init(code: "9414392", latitude: 37.6650, longitude: -122.3770, mslAboveMLLW: 1.150), // Oyster Point Marina
        .init(code: "9414750", latitude: 37.7720, longitude: -122.3003, mslAboveMLLW: 1.051), // Alameda
        .init(code: "9414764", latitude: 37.7950, longitude: -122.2820, mslAboveMLLW: 1.014), // Oakland Inner Harbor
        .init(code: "9414767", latitude: 37.7933, longitude: -122.3150, mslAboveMLLW: 1.028), // Alameda Naval Air Station
        .init(code: "9414777", latitude: 37.8050, longitude: -122.3380, mslAboveMLLW: 0.997), // Oakland Middle Harbor
        .init(code: "9414782", latitude: 37.8100, longitude: -122.3600, mslAboveMLLW: 1.008), // Yerba Buena Island
        .init(code: "9414806", latitude: 37.8467, longitude: -122.4770, mslAboveMLLW: 0.935), // Sausalito
        .init(code: "9414816", latitude: 37.8650, longitude: -122.3070, mslAboveMLLW: 1.000), // Berkeley
        .init(code: "9414818", latitude: 37.8633, longitude: -122.4200, mslAboveMLLW: 0.972), // Angel Island, East Garrison
        .init(code: "9414819", latitude: 37.8650, longitude: -122.4930, mslAboveMLLW: 0.944), // Sausalito, Corps of Engineers Dock
        .init(code: "9414837", latitude: 37.8917, longitude: -122.4430, mslAboveMLLW: 0.933), // Point Chauncey
        .init(code: "9414849", latitude: 37.9100, longitude: -122.3580, mslAboveMLLW: 0.990), // Richmond Inner Harbor
        .init(code: "9414863", latitude: 37.9283, longitude: -122.4000, mslAboveMLLW: 0.991), // Richmond
        .init(code: "9414873", latitude: 37.9450, longitude: -122.4750, mslAboveMLLW: 0.937), // Point San Quentin
        .init(code: "9414874", latitude: 37.9433, longitude: -122.5130, mslAboveMLLW: 0.946), // Corte Madera Creek
        .init(code: "9415009", latitude: 37.9933, longitude: -122.4470, mslAboveMLLW: 0.936), // Point San Pedro
        .init(code: "9415020", latitude: 37.9942, longitude: -122.9736, mslAboveMLLW: 0.946), // Point Reyes
    ]

    /// MSL above MLLW (m) at a point: inverse-square-distance weighting of
    /// `benchmarks`, exact at a benchmark.
    public static func mslAboveMLLW(latitude: Double, longitude: Double) -> Double {
        let k = cos(latitude * .pi / 180)
        var sw = 0.0, sv = 0.0
        for b in benchmarks {
            let dy = (b.latitude - latitude) * 111.2, dx = (b.longitude - longitude) * 111.2 * k // km
            let d2 = dx * dx + dy * dy
            if d2 < 1e-4 { return b.mslAboveMLLW } // within 10 m
            sw += 1 / d2
            sv += b.mslAboveMLLW / d2
        }
        return sv / sw
    }
}
