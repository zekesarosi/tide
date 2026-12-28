import SwiftUI
import TideKit

/// The satellite frames as images, with the land drawn over them.
struct PacificSeaHeight: @unchecked Sendable {
    struct Frame { let date: Date; let image: CGImage; let offSanFrancisco: Double? }

    /// What the picture shows, degrees east (0–360) and north.
    static let lon = 178.0 ... 288.0
    static let lat = -14.0 ... 56.0
    static var aspect: CGFloat { (lon.upperBound - lon.lowerBound) / (lat.upperBound - lat.lowerBound) }
    static let sanFrancisco = (latitude: 37.5, longitude: 236.5)

    let frames: [Frame]
    let land: CGImage?
    /// The whole grid for the Map tab's layer: RGBA per frame, south row first, clear where there is no data.
    let grid: (west: Double, south: Double, step: Double, width: Int, height: Int)
    let colours: [[UInt8]]

    enum BuildError: Error { case outside }

    init(map: SeaHeightMap) throws {
        let c0 = Int(((Self.lon.lowerBound - map.west) / map.step).rounded()), c1 = Int(((Self.lon.upperBound - map.west) / map.step).rounded())
        let r0 = Int(((Self.lat.lowerBound - map.south) / map.step).rounded()), r1 = Int(((Self.lat.upperBound - map.south) / map.step).rounded())
        guard c0 >= 0, r0 >= 0, c1 < map.width, r1 < map.height, c0 < c1, r0 < r1 else { throw BuildError.outside }
        let w = c1 - c0 + 1, h = r1 - r0 + 1
        grid = (map.west, map.south, map.step, map.width, map.height)
        let filled = map.times.indices.map { map.filled(frame: $0) }
        colours = filled.map { g in
            var px = [UInt8](repeating: 0, count: g.count * 4)
            for i in g.indices where g[i].isFinite {
                let c = SeaHeightRamp.colour(g[i])
                px[i * 4] = c.0; px[i * 4 + 1] = c.1; px[i * 4 + 2] = c.2; px[i * 4 + 3] = 255
            }
            return px
        }
        frames = map.times.indices.compactMap { k in
            let g = filled[k]
            var px = [UInt8](repeating: 0, count: w * h * 4)
            for y in 0..<h {
                for x in 0..<w {
                    let c = SeaHeightRamp.colour(g[(r1 - y) * map.width + c0 + x])
                    let o = (y * w + x) * 4
                    px[o] = c.0; px[o + 1] = c.1; px[o + 2] = c.2; px[o + 3] = 255
                }
            }
            guard let image = Self.image(px, width: w, height: h) else { return nil }
            return Frame(date: map.times[k], image: image,
                         offSanFrancisco: map.value(frame: k, latitude: Self.sanFrancisco.latitude, longitude: Self.sanFrancisco.longitude))
        }
        guard !frames.isEmpty else { throw BuildError.outside }
        land = Self.drawLand()
    }

    private static func image(_ px: [UInt8], width: Int, height: Int) -> CGImage? {
        guard let p = CGDataProvider(data: Data(px) as CFData) else { return nil }
        return CGImage(width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: width * 4,
                       space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue),
                       provider: p, decode: nil, shouldInterpolate: true, intent: .defaultIntent)
    }

    static func landMask() -> LandMask? {
        guard let url = Bundle.main.url(forResource: "land50m", withExtension: "rings")
                ?? Bundle.main.url(forResource: "land50m", withExtension: "rings", subdirectory: "Globe"),
              let data = try? Data(contentsOf: url) else { return nil }
        return try? LandMask(rings: data)
    }

    /// The same coastline as the ocean tide on the map.
    private static func drawLand() -> CGImage? {
        guard let mask = landMask() else { return nil }
        let per = Double(mask.width) / 360
        let w = Int((lon.upperBound - lon.lowerBound) * per), h = Int((lat.upperBound - lat.lowerBound) * per)
        var px = [UInt8](repeating: 0, count: w * h * 4)
        for y in 0..<h {
            let row = Int((lat.upperBound - Double(y) / per + 90) * per)
            for x in 0..<w {
                let col = (Int((lon.lowerBound + 180) * per) + x) % mask.width
                let a = Double(mask.pixels[min(max(row, 0), mask.height - 1) * mask.width + col]) / 255
                let o = (y * w + x) * 4
                px[o] = UInt8(11 * a); px[o + 1] = UInt8(36 * a); px[o + 2] = UInt8(58 * a); px[o + 3] = UInt8(255 * a)
            }
        }
        return image(px, width: w, height: h)
    }
}

/// Low water dark, normal harbor blue, high water bright.
enum SeaHeightRamp {
    static let stops: [(Float, SIMD3<Float>)] = [
        (-0.30, SIMD3(16, 48, 80)), (0, SIMD3(42, 107, 161)), (0.2, SIMD3(111, 179, 227)), (0.42, SIMD3(208, 236, 250)), (0.62, SIMD3(255, 255, 255)),
    ]

    static func colour(_ v: Float) -> (UInt8, UInt8, UInt8) {
        guard v.isFinite else { return (11, 36, 58) }
        let x = min(max(v, stops[0].0), stops[stops.count - 1].0)
        let i = max(stops.firstIndex { $0.0 >= x } ?? 1, 1)
        let (a, ca) = stops[i - 1], (b, cb) = stops[i]
        let c = ca + (cb - ca) * ((x - a) / (b - a))
        return (UInt8(c.x), UInt8(c.y), UInt8(c.z))
    }

    static var gradient: Gradient {
        let lo = stops[0].0, span = stops[stops.count - 1].0 - lo
        return Gradient(stops: stops.map { s in
            .init(color: Color(red: Double(s.1.x) / 255, green: Double(s.1.y) / 255, blue: Double(s.1.z) / 255), location: CGFloat((s.0 - lo) / span))
        })
    }
}

/// The Pacific from space, dragged through the past three months.
struct PacificSeaHeightView: View {
    let pacific: PacificSeaHeight
    let metric: Bool
    @State private var position: Double?

    var body: some View {
        let f = pacific.frame(at: position)
        VStack(alignment: .leading, spacing: 10) {
            GeometryReader { g in
                ZStack(alignment: .topLeading) {
                    Image(decorative: f.image, scale: 1).resizable().interpolation(.high)
                    if let land = pacific.land { Image(decorative: land, scale: 1).resizable().interpolation(.high) }
                    marker.position(point(in: g.size))
                }
            }
            .aspectRatio(PacificSeaHeight.aspect, contentMode: .fit)
            .clipped()
            .accessibilityElement()
            .accessibilityLabel("Satellite map of the Pacific, \(f.day)")
            .accessibilityValue(f.caption(metric: metric))

            SeaHeightControls(pacific: pacific, metric: metric, position: $position)
                .padding(.horizontal, Theme.margin)
        }
    }

    private var marker: some View {
        Circle().fill(.white).frame(width: 9, height: 9)
            .overlay(Circle().stroke(Color(light: 0x0D2230, dark: 0x0D2230), lineWidth: 2))
            .overlay(alignment: .leading) {
                Text("San Francisco").font(.caption.weight(.semibold)).fixedSize().offset(x: 14)
            }
    }

    private func point(in s: CGSize) -> CGPoint {
        let lon = PacificSeaHeight.lon, lat = PacificSeaHeight.lat
        return CGPoint(x: (237.5 - lon.lowerBound) / (lon.upperBound - lon.lowerBound) * s.width,
                       y: (lat.upperBound - 37.8) / (lat.upperBound - lat.lowerBound) * s.height)
    }
}

extension PacificSeaHeight {
    func index(at position: Double?) -> Int { min(max(Int((position ?? .infinity).clamped(to: 0...Double(frames.count - 1)).rounded()), 0), frames.count - 1) }
    /// nil: the latest.
    func frame(at position: Double?) -> Frame { frames[index(at: position)] }
}

private extension Double {
    func clamped(to r: ClosedRange<Double>) -> Double { Swift.min(Swift.max(self, r.lowerBound), r.upperBound) }
}

extension PacificSeaHeight.Frame {
    var day: String { date.formatted(Date.FormatStyle(timeZone: .gmt).month(.wide).day()) }

    func caption(metric: Bool) -> String {
        guard let v = offSanFrancisco else { return "No measurement off San Francisco that day." }
        return "Off San Francisco the sea was \(DriverUnit.spoken(abs(v), metric: metric)) \(v >= 0 ? "above" : "below") average."
    }
}

/// The date, the colour key and the slider, under either map.
struct SeaHeightControls: View {
    let pacific: PacificSeaHeight
    let metric: Bool
    @Binding var position: Double?
    var tint: Color = .white

    var body: some View {
        let f = pacific.frame(at: position), last = Double(pacific.frames.count - 1)
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(f.day).font(.subheadline.weight(.semibold)).monospacedDigit()
                Spacer()
                Text("Lower").font(.caption)
                LinearGradient(gradient: SeaHeightRamp.gradient, startPoint: .leading, endPoint: .trailing)
                    .frame(width: 84, height: 8).clipShape(Capsule()).accessibilityHidden(true)
                Text("Higher").font(.caption)
            }
            if last > 0 {
                Slider(value: Binding(get: { position ?? last }, set: { position = $0 }), in: 0...last, step: 1) { Text("Date") }
                    .tint(tint)
                    .accessibilityValue(f.day)
            }
            Text(f.caption(metric: metric)).font(.subheadline)
            Text("Measured by satellites, against the average of 1993 to 2012. It includes the season and sea-level rise, so it won’t match the tide gauge. NOAA CoastWatch.")
                .font(.caption).opacity(0.85)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}
