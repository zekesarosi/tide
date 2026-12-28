import SwiftUI
import TideKit

/// Causes are tenths of a foot, so they read in inches (or centimetres).
enum DriverUnit {
    static func value(_ m: Double, metric: Bool) -> Double { metric ? m * 100 : m / 0.0254 }

    /// "+7.8", "−1.5", "0.0".
    static func signed(_ m: Double, metric: Bool) -> String {
        let v = value(m, metric: metric), a = String(format: metric ? "%.0f" : "%.1f", abs(v))
        if Double(a) == 0 { return a }
        return (v > 0 ? "+" : "\u{2212}") + a
    }

    static func number(_ m: Double, metric: Bool) -> String { String(format: metric ? "%.0f" : "%.1f", abs(value(m, metric: metric))) }
    static func name(metric: Bool) -> String { metric ? "cm" : "inches" }

    /// "9 inches", "1 inch", "23 cm".
    static func spoken(_ m: Double, metric: Bool) -> String {
        let n = Int(abs(value(m, metric: metric)).rounded())
        return metric ? "\(n) cm" : "\(n) \(n == 1 ? "inch" : "inches")"
    }
}

/// Fixed colours: these blocks are pictures of water and weather, the same in light and dark.
enum DriverColour {
    static let ink = Color(light: 0x0D2230, dark: 0x0D2230)
    static let deep = Color(light: 0x123F66, dark: 0x123F66)
    static let ocean = Color(light: 0x2A6BA1, dark: 0x2A6BA1)
    static let oceanLight = Color(light: 0x4890C4, dark: 0x4890C4)
    static let rest = Color(light: 0x8DBBDD, dark: 0x8DBBDD)
    static let mist = Color(light: 0xDCEAF4, dark: 0xDCEAF4)
    static let weather = Color(light: 0xE08A3C, dark: 0xE08A3C)
    static let weatherLight = Color(light: 0xF0A266, dark: 0xF0A266)
}

/// "The water is 9 inches higher than the tide table", why, and the way to the whole story.
struct DriverPanel: View {
    let drivers: TideDrivers
    let index: Int
    let metric: Bool
    let tz: TimeZone
    let now: Date

    private var sample: TideDrivers.Sample { drivers.hourly[index] }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(headline).font(.title.weight(.semibold)).tracking(-0.5).fixedSize(horizontal: false, vertical: true)
            Text(reason).font(.callout).foregroundStyle(DriverColour.mist).fixedSize(horizontal: false, vertical: true).padding(.top, 8)
            CauseBar(sample: sample, metric: metric).padding(.top, 16)
            HStack {
                Text("See what is moving the water").font(.body.weight(.semibold))
                Spacer()
                Image(systemName: "chevron.right").font(.body.weight(.semibold)).accessibilityHidden(true)
            }
            .frame(minHeight: 44)
            .padding(.top, 6)
        }
        .multilineTextAlignment(.leading)
        .foregroundStyle(.white)
        .padding(.horizontal, Theme.margin)
        .padding(.top, 22)
        .padding(.bottom, 14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DriverColour.deep)
        .contentShape(Rectangle())
    }

    private var headline: String {
        let t = sample.total ?? sample.calm + sample.weather
        if abs(DriverUnit.value(t, metric: metric)) < (metric ? 1.5 : 0.75) { return "The water is close to the tide table" }
        return "The water is running \(DriverUnit.spoken(t, metric: metric)) \(t > 0 ? "higher" : "lower") than the tide table"
    }

    private var reason: String {
        var s = drivers.reason(at: index)
        if let next = drivers.comingLift(after: index) {
            let day = Fmt.dayName(next.date, in: tz, relativeTo: now)
            s += " \(day == "Today" ? "Later today" : "By \(day == "Tomorrow" ? "tomorrow" : day)"), weather could add \(DriverUnit.spoken(next.weather, metric: metric))."
        }
        return s
    }
}

/// What adds to the level end to end, and under it what takes away.
struct CauseBar: View {
    let sample: TideDrivers.Sample
    let metric: Bool

    private struct Part: Identifiable { let id: String; let value: Double; let colour: Color }

    var body: some View {
        let all = [Part(id: "Sea level", value: sample.seaLevel, colour: DriverColour.rest),
                   Part(id: "High ocean", value: sample.ocean, colour: DriverColour.oceanLight),
                   Part(id: "Weather", value: sample.weather, colour: DriverColour.weatherLight),
                   Part(id: "River and other", value: sample.river + (sample.other ?? 0), colour: DriverColour.mist)]
        let up = all.filter { $0.value > 0 }, down = all.filter { $0.value < 0 }
        let sumUp = up.reduce(0) { $0 + $1.value }, sumDown = -down.reduce(0) { $0 + $1.value }
        let full = max(sumUp, sumDown, 0.01)
        GeometryReader { g in
            let u = g.size.width / full
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 0) {
                    ForEach(up) { p in
                        let w = p.value * u
                        VStack(alignment: .leading, spacing: 5) {
                            Text(w > 66 ? p.id : " ").font(.footnote.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.8)
                            ZStack(alignment: .leading) {
                                Rectangle().fill(p.colour)
                                if w > 44 { Text(DriverUnit.signed(p.value, metric: metric)).font(.callout.weight(.semibold)).foregroundStyle(DriverColour.ink).padding(.leading, 8) }
                            }
                            .frame(height: 34)
                            .padding(.trailing, 2)
                        }
                        .frame(width: w)
                    }
                }
                if !down.isEmpty {
                    HStack(spacing: 8) {
                        Spacer(minLength: 0)
                        Text("\(down.map { $0.id == "High ocean" ? "Low ocean" : $0.id }.joined(separator: ", ")) \(DriverUnit.signed(-sumDown, metric: metric))").font(.footnote)
                        Rectangle().fill(DriverColour.weatherLight).frame(width: max(sumDown * u - 2, 2), height: 12).padding(.trailing, 2)
                    }
                    .frame(width: sumUp * u > 200 ? sumUp * u : nil)
                }
            }
        }
        .frame(height: down.isEmpty ? 58 : 80)
        .dynamicTypeSize(...DynamicTypeSize.xLarge)
        .accessibilityElement()
        .accessibilityLabel("Causes, in \(DriverUnit.name(metric: metric)): " + all.map { "\($0.id) \(DriverUnit.signed($0.value, metric: metric))" }.joined(separator: ", "))
    }
}
