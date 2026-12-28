import SwiftUI
import TideKit
import UIKit

/// The whole story of why the water is above or below the tide table: a
/// full-screen section through its causes, dragged from two weeks ago to a
/// week ahead, then each cause in turn.
struct WhyView: View {
    @Environment(DriversStore.self) private var store
    let drivers: TideDrivers
    let metric: Bool
    let tz: TimeZone

    /// The hour under the finger; nil: now.
    @State private var picked: Int?
    /// Scrolled off the picture, the bar needs a background to be read.
    @State private var pastStrata = false
    private let nowIndex: Int

    init(drivers: TideDrivers, metric: Bool, tz: TimeZone, now: Date) {
        self.drivers = drivers
        self.metric = metric
        self.tz = tz
        nowIndex = drivers.index(at: now) ?? drivers.nowIndex
    }

    private var index: Int { picked ?? nowIndex }
    private var sample: TideDrivers.Sample { drivers.hourly[index] }

    var body: some View {
        ScrollView {
            VStack(spacing: 0) {
                strata.containerRelativeFrame(.vertical)
                weather
                ocean
                seaLevel
                rest
            }
        }
        .clearTopEdge(!pastStrata)
        .onScrollGeometryChange(for: Bool.self) { $0.contentOffset.y > $0.containerSize.height * 0.7 } action: { _, past in pastStrata = past }
        .ignoresSafeArea(edges: .top)
        .background(Theme.surface)
        .navigationTitle("What is moving the water")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .principal) {
                Text(when).font(.subheadline.weight(.semibold)).foregroundStyle(StrataColour.ink)
            }
            if picked != nil {
                ToolbarItem(placement: .topBarTrailing) { Button("Now") { picked = nil } }
            }
        }
        .toolbarBackground(pastStrata ? .visible : .hidden, for: .navigationBar)
        .toolbar(.hidden, for: .tabBar)
        .task { await store.loadPacific() }
    }

    // MARK: The section through the water

    private var strata: some View {
        ZStack(alignment: .topLeading) {
            StrataView(drivers: drivers, nowIndex: nowIndex, index: index, metric: metric, tz: tz) { picked = $0 }
                .accessibilityElement()
                .accessibilityLabel("What is moving the water, \(when)")
                .accessibilityValue("\(signed(sample.level)) \(DriverUnit.name(metric: metric)). \(sentence)")
                .accessibilityAdjustableAction { d in
                    picked = min(max(index + (d == .increment ? 6 : -6), 0), drivers.hourly.count - 1)
                }
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(DriverUnit.number(sample.level, metric: metric))
                        .font(.reading(88)).tracking(-2).monospacedDigit()
                    Text(DriverUnit.name(metric: metric)).font(.title2.weight(.light))
                }
                Text(sentence)
                    .font(.title3.weight(.semibold))
                    .fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 16) {
                    key(StrataColour.lift, "Weather lifts it")
                    key(StrataColour.held, "Weather holds it down")
                }
                .font(.footnote)
            }
            .foregroundStyle(StrataColour.ink)
            .padding(.horizontal, Theme.margin)
            .padding(.top, 100)
            .dynamicTypeSize(...DynamicTypeSize.xLarge)
            .allowsHitTesting(false)
            .accessibilityHidden(true)
        }
    }

    private func key(_ c: Color, _ s: String) -> some View {
        HStack(spacing: 6) {
            Rectangle().fill(c).frame(width: 12, height: 12).overlay(Rectangle().stroke(StrataColour.ink.opacity(0.35), lineWidth: 0.5))
            Text(s)
        }
    }

    private var when: String {
        if picked == nil || index == nowIndex { return "Now" }
        let s = sample.date.formatted(Date.FormatStyle(timeZone: tz).weekday(.abbreviated).month(.abbreviated).day().hour())
        return index > nowIndex ? s + ", forecast" : s
    }

    private var sentence: String {
        let v = DriverUnit.value(sample.level, metric: metric)
        let side = abs(v) < (metric ? 1.5 : 0.75) ? "Close to the tide table." : v > 0 ? "Above the tide table." : "Below the tide table."
        return side + " " + drivers.reason(at: index)
    }

    private func signed(_ m: Double) -> String { DriverUnit.signed(m, metric: metric) }

    // MARK: Causes

    private var weather: some View {
        CauseSection(title: "Weather", value: signed(sample.weather), background: DriverColour.weather, ink: DriverColour.ink) {
            Text("Changes by the day. \(weatherText)")
            HStack(alignment: .top, spacing: 20) {
                fact("Air pressure \(signed(sample.pressure))",
                     "\(Int(drivers.pressureHPa[index].rounded()).formatted()) hPa. " + (metric ? "About 1 cm of sea for each hPa." : "About an inch of sea for every 2 to 3 hPa."))
                fact("Wind \(signed(sample.wind))", "South wind piles water on the coast. North wind draws it away.")
            }
            .padding(.top, 8)
            Text("Weather’s push, next seven days, \(DriverUnit.name(metric: metric))").font(.subheadline.weight(.semibold)).padding(.top, 10)
            WeekBars(days: week, metric: metric)
        }
    }

    private func fact(_ title: String, _ text: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Rectangle().fill(DriverColour.ink).frame(height: 2).padding(.bottom, 4)
            Text(title).font(.callout.weight(.semibold))
            Text(text).font(.subheadline).fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }

    private var weatherText: String {
        let w = sample.weather
        if abs(w) < TideDrivers.calmWeather { return "It has little effect at this moment." }
        return "It is \(w < 0 ? "holding the water down" : "lifting the water") by \(DriverUnit.number(w, metric: metric)) \(DriverUnit.name(metric: metric)) at this moment."
    }

    /// Mean push of the weather on each of the next seven station days.
    private var week: [WeekBars.Day] {
        var cal = Calendar.current
        cal.timeZone = tz
        let ahead = drivers.hourly[nowIndex...]
        return Dictionary(grouping: ahead) { cal.startOfDay(for: $0.date) }
            .sorted { $0.key < $1.key }.prefix(7)
            .map { day, s in WeekBars.Day(date: day, name: day.formatted(Date.FormatStyle(timeZone: tz).weekday(.abbreviated)),
                                          value: s.reduce(0) { $0 + $1.weather } / Double(s.count)) }
    }

    private var ocean: some View {
        CauseSection(title: sample.ocean < 0 ? "Low ocean" : "High ocean", value: signed(sample.ocean), background: DriverColour.ocean, ink: .white) {
            Text(oceanText)
            Text("The ocean’s part, past 90 days, \(DriverUnit.name(metric: metric))").font(.subheadline.weight(.semibold)).padding(.top, 10)
            OceanLine(days: drivers.daily, metric: metric, tz: tz)
        } wide: {
            if let p = store.pacific {
                Text("The Pacific from space").font(.title3.weight(.semibold))
                    .padding(.horizontal, Theme.margin).padding(.top, 26)
                PacificSeaHeightView(pacific: p, metric: metric).padding(.top, 10)
            } else if store.hasPacificFeed {
                Group {
                    if store.pacificFailed {
                        Text("The satellite map couldn’t be loaded.")
                    } else {
                        HStack(spacing: 8) { ProgressView().tint(.white); Text("Loading the satellite map…") }
                    }
                }
                .font(.subheadline).padding(.horizontal, Theme.margin).padding(.top, 20)
            }
        }
    }

    private var oceanText: String {
        let n = drivers.nino34, degrees = String(format: "%.1f", abs(n))
        let middle = "The central Pacific is \(degrees) °C \(n < 0 ? "cooler" : "warmer") than normal."
        if n >= 0.5 { return "Changes by the month. El Niño has warmed the Pacific, and the high water spreads from the equator up the American coast. \(middle)" }
        if n <= -0.5 { return "Changes by the month. La Niña has cooled the eastern Pacific, which lowers the water along the American coast. \(middle)" }
        return "Changes by the month, as warm and cool water moves along the coast. \(middle)"
    }

    private var seaLevel: some View {
        CauseSection(title: "Sea-level rise", value: signed(sample.seaLevel), background: DriverColour.deep, ink: .white) {
            Text("Changes by the decade, and stays. NOAA’s tide table is set to the average sea level of 1983 to 2001. The sea here has risen since then, so every tide starts from higher water.")
        }
    }

    private var rest: some View {
        VStack(alignment: .leading, spacing: 0) {
            row("River flow", signed(sample.river),
                "The rivers bring about \(flow) into the Delta. More flow raises the bay a little, and less lowers it.")
            Hairline()
            row("Not explained", sample.other.map(signed) ?? "–", "What is left after every cause above.")
            Hairline()
            Text("Values are averaged over a full tide day, so the tide itself drops out. The split is a statistical estimate from NOAA gauges, weather models and Pacific temperatures. Not for navigation.")
                .font(.footnote).foregroundStyle(Theme.inkSecondary).padding(.top, 14)
        }
        .padding(.horizontal, Theme.margin)
        .padding(.top, 16)
        .padding(.bottom, 40)
    }

    private var flow: String {
        let v = metric ? drivers.inflow : drivers.inflow * 35.3147, step = metric ? 10.0 : 100
        return "\(Int((v / step).rounded() * step).formatted()) cubic \(metric ? "metres" : "feet") a second"
    }

    private func row(_ title: String, _ value: String, _ text: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 16) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.body.weight(.semibold))
                Text(text).font(.subheadline).foregroundStyle(Theme.inkSecondary).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
            Text(value).font(.system(size: 26, weight: .light, design: .rounded)).monospacedDigit()
        }
        .padding(.vertical, 12)
        .accessibilityElement(children: .combine)
    }
}

private extension View {
    /// The picture runs up behind the bar: no blur over it (iOS 26 and later add one).
    @ViewBuilder func clearTopEdge(_ clear: Bool) -> some View {
        #if compiler(>=6.2)
        if #available(iOS 26, *) { scrollEdgeEffectHidden(clear, for: .top) } else { self }
        #else
        self
        #endif
    }
}

extension TideDrivers.Sample {
    /// The total, or the sum of the known causes where the gauge had a gap.
    var level: Double { total ?? calm + weather }
}

// MARK: - Pieces

private struct CauseSection<Content: View, Wide: View>: View {
    let title: String
    let value: String
    let background: Color
    let ink: Color
    @ViewBuilder let content: Content
    /// Edge to edge, below the text.
    @ViewBuilder let wide: Wide

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .firstTextBaseline) {
                    Text(title).font(.title.weight(.semibold)).tracking(-0.5)
                    Spacer()
                    Text(value).font(.system(size: 44, weight: .light, design: .rounded)).monospacedDigit()
                }
                .accessibilityElement(children: .combine)
                .accessibilityAddTraits(.isHeader)
                content.font(.callout)
            }
            .padding(.horizontal, Theme.margin)
            wide
        }
        .padding(.top, 26)
        .padding(.bottom, 32)
        .frame(maxWidth: .infinity, alignment: .leading)
        .foregroundStyle(ink)
        .background(background)
    }
}

extension CauseSection where Wide == EmptyView {
    init(title: String, value: String, background: Color, ink: Color, @ViewBuilder content: () -> Content) {
        self.init(title: title, value: value, background: background, ink: ink, content: content) { EmptyView() }
    }
}

/// Seven bars about a zero line.
private struct WeekBars: View {
    struct Day: Identifiable { let date: Date; let name: String; let value: Double; var id: Date { date } }
    let days: [Day]
    let metric: Bool

    var body: some View {
        let up = max(days.map(\.value).max() ?? 0, 0), down = max(-(days.map(\.value).min() ?? 0), 0)
        let u = 96 / max(up + down, 0.04)
        HStack(alignment: .top, spacing: 6) {
            ForEach(days) { d in
                VStack(spacing: 6) {
                    VStack(spacing: 3) {
                        Spacer(minLength: 0)
                        Text(DriverUnit.signed(d.value, metric: metric)).font(.footnote.weight(.semibold)).monospacedDigit().lineLimit(1).minimumScaleFactor(0.7)
                        Rectangle().fill(DriverColour.ink).frame(height: max(d.value, 0) * u)
                    }
                    .frame(height: up * u + 20)
                    .overlay(alignment: .bottom) { Rectangle().fill(DriverColour.ink).frame(height: 1.5) }
                    Rectangle().fill(DriverColour.ink.opacity(0.45)).frame(height: max(-d.value, 0) * u)
                        .frame(height: down * u, alignment: .top).padding(.top, -6)
                    Text(d.name).font(.footnote)
                }
                .frame(maxWidth: .infinity)
                .accessibilityElement(children: .combine)
            }
        }
        .dynamicTypeSize(...DynamicTypeSize.xLarge)
    }
}

/// The ocean's part by the day.
private struct OceanLine: View {
    let days: [TideDrivers.Sample]
    let metric: Bool
    let tz: TimeZone

    /// Five-day means: the ocean moves slowly, the estimate less so.
    private var smooth: [Double] {
        days.indices.map { i in
            let s = days[max(i - 2, 0)...min(i + 2, days.count - 1)]
            return s.reduce(0) { $0 + $1.ocean } / Double(s.count)
        }
    }

    var body: some View {
        let v = smooth, lo = min(v.min() ?? 0, 0), hi = max(v.max() ?? 0, 0.02)
        VStack(spacing: 6) {
            Canvas { ctx, size in
                guard v.count > 1 else { return }
                func p(_ i: Int) -> CGPoint {
                    CGPoint(x: CGFloat(i) / CGFloat(v.count - 1) * size.width, y: 3 + (hi - v[i]) / (hi - lo) * (size.height - 6))
                }
                let zero = 3 + hi / (hi - lo) * (size.height - 6)
                var line = Path()
                line.move(to: p(0))
                for i in 1..<v.count { line.addLine(to: p(i)) }
                var area = line
                area.addLine(to: CGPoint(x: size.width, y: zero))
                area.addLine(to: CGPoint(x: 0, y: zero))
                area.closeSubpath()
                ctx.fill(area, with: .color(DriverColour.rest.opacity(0.55)))
                ctx.stroke(line, with: .color(.white), style: StrokeStyle(lineWidth: 2.5, lineJoin: .round))
            }
            .frame(height: 96)
            HStack {
                Text("\(DriverUnit.signed(v.first ?? 0, metric: metric)) on \(days.first.map { $0.date.formatted(Date.FormatStyle(timeZone: tz).month(.abbreviated).day()) } ?? "")")
                Spacer()
                Text("\(DriverUnit.signed(v.last ?? 0, metric: metric)) yesterday")
            }
            .font(.footnote.weight(.semibold))
        }
        .accessibilityElement(children: .combine)
    }
}

// MARK: - Strata

enum StrataColour {
    static let ink = Color(light: 0x0D2230, dark: 0xE8F0F4)
    static let sky = Color(light: 0xDCEAF4, dark: 0x0B1820)
    static let sea = Color(light: 0x123F66, dark: 0x174A72)
    static let ocean = Color(light: 0x2A6BA1, dark: 0x2F73AB)
    static let rest = DriverColour.rest
    static let lift = Color(light: 0xE08A3C, dark: 0xF0A266)
    static let held = Color(light: 0xF6FAFC, dark: 0x223A48)
    static let line = Color(light: 0x0D2230, dark: 0xFFFFFF)
    static let floor = Color(light: 0x0D2230, dark: 0x06121A)
}

/// The causes stacked on the tide table, bottom to top: what changes slowest is deepest.
private struct StrataView: View {
    let drivers: TideDrivers
    let nowIndex: Int
    let index: Int
    let metric: Bool
    let tz: TimeZone
    let pick: (Int) -> Void
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var visible = true

    static let floorHeight: CGFloat = 92

    var body: some View {
        GeometryReader { g in
            TimelineView(.animation(minimumInterval: 1.0 / 30, paused: reduceMotion || !visible)) { t in
                Canvas { ctx, size in
                    draw(ctx, size, reduceMotion ? 0 : t.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 3_600))
                }
            }
            .background(StrataColour.sky)
            .contentShape(Rectangle())
            .gesture(HorizontalPan { x in pick(hour(x, g.size.width)) })
            .simultaneousGesture(SpatialTapGesture().onEnded { pick(hour($0.location.x, g.size.width)) })
        }
        .onScrollVisibilityChange(threshold: 0.02) { visible = $0 }
    }

    private func hour(_ x: CGFloat, _ width: CGFloat) -> Int {
        let last = drivers.hourly.count - 1
        return min(max(Int((x / max(width, 1) * CGFloat(last)).rounded()), 0), last)
    }

    private func draw(_ ctx: GraphicsContext, _ size: CGSize, _ time: Double) {
        let s = drivers.hourly, w = size.width, floor = size.height - Self.floorHeight
        let top = max(size.height * 0.44, 330)
        let peak = max(s.map { max($0.level, $0.calm) }.max() ?? 0, 0.1)
        let u = (floor - top) / peak
        func X(_ i: Int) -> CGFloat { CGFloat(i) / CGFloat(s.count - 1) * w }
        func Y(_ v: Double) -> CGFloat { floor - v * u }
        /// A slow swell, so the layers read as water.
        func wave(_ i: Int, _ a: Double, _ l: Double, _ speed: Double) -> CGFloat { a * sin(Double(X(i)) / l + time * speed) }

        let at = Array(stride(from: 0, to: s.count, by: 3))
        let level: [CGFloat] = at.map { Y(s[$0].level) + wave($0, 1.6, 14, 1.6) }
        let calm: [CGFloat] = at.map { Y(s[$0].level - s[$0].weather) }
        let ocean: [CGFloat] = at.map { Y(s[$0].seaLevel + s[$0].ocean) + wave($0, 2.2, 44, 0.5) }
        let sea: [CGFloat] = at.map { Y(s[$0].seaLevel) + wave($0, 1, 60, 0.25) }
        func line(_ y: [CGFloat]) -> Path {
            var p = Path()
            p.addLines(zip(at, y).map { CGPoint(x: X($0), y: $1) })
            return p
        }
        /// Each layer is filled down to the tide table over the one behind it, no higher than the water above it.
        func fill(_ y: [CGFloat], _ c: Color) {
            var p = line(y)
            p.addLine(to: CGPoint(x: w, y: floor))
            p.addLine(to: CGPoint(x: 0, y: floor))
            p.closeSubpath()
            ctx.fill(p, with: .color(c))
        }
        func lower(_ a: [CGFloat], _ b: [CGFloat]) -> [CGFloat] { zip(a, b).map { max($0, $1) } }
        let rest = lower(calm, level), sheet = lower(ocean, rest), base = lower(sea, sheet)
        fill(calm, StrataColour.held)
        fill(level, StrataColour.lift)
        fill(rest, StrataColour.rest)
        fill(sheet, StrataColour.ocean)
        fill(base, StrataColour.sea)

        // The forecast, paler.
        ctx.fill(Path(CGRect(x: X(nowIndex), y: top - 40, width: w - X(nowIndex), height: floor - top + 40)), with: .color(StrataColour.sky.opacity(0.18)))
        ctx.stroke(line(calm), with: .color(StrataColour.ink), style: StrokeStyle(lineWidth: 1.5, dash: [2, 4]))
        ctx.stroke(line(level), with: .color(StrataColour.line), style: StrokeStyle(lineWidth: 3, lineJoin: .round))

        // The floor: the tide table.
        ctx.fill(Path(CGRect(x: 0, y: floor, width: w, height: size.height - floor)), with: .color(StrataColour.floor))
        for (i, name) in ticks {
            let t = ctx.resolve(Text(name).font(.footnote.weight(.semibold)).foregroundStyle(.white))
            let half = t.measure(in: size).width / 2
            ctx.draw(t, at: CGPoint(x: min(max(X(i), half + 8), w - half - 8), y: floor + 18))
        }
        ctx.draw(Text("Above this line is extra water, on top of the tide table").font(.caption).foregroundStyle(DriverColour.mist),
                 at: CGPoint(x: Theme.margin, y: floor + 42), anchor: .leading)

        // Names, where the layer is thick enough to hold one.
        let v = s[index]
        func name(_ text: String, _ font: Font, under top: [CGFloat], over bottom: [CGFloat]) {
            let t = ctx.resolve(Text(text).font(font.weight(.semibold)).foregroundStyle(.white)), box = t.measure(in: size)
            let n = min(Int((Theme.margin + box.width + 8) / w * CGFloat(at.count)) + 1, at.count)
            guard let hi = top[..<n].max(), let lo = bottom[..<n].min(), lo - hi > box.height else { return }
            ctx.draw(t, at: CGPoint(x: Theme.margin, y: (lo + hi) / 2), anchor: .leading)
        }
        name("Sea-level rise \(DriverUnit.signed(v.seaLevel, metric: metric))", .callout, under: base, over: at.map { _ in floor })
        name("High ocean \(DriverUnit.signed(v.ocean, metric: metric))", .title3, under: sheet, over: base)

        // The hour being read.
        let c = CGPoint(x: X(index), y: min(Y(v.level), floor))
        var rule = Path()
        rule.move(to: c)
        rule.addLine(to: CGPoint(x: c.x, y: floor))
        ctx.stroke(rule, with: .color(StrataColour.line), lineWidth: 1.5)
        let dot = Path(ellipseIn: CGRect(x: c.x - 9, y: c.y - 9, width: 18, height: 18))
        ctx.fill(dot, with: .color(StrataColour.sky))
        ctx.stroke(dot, with: .color(StrataColour.line), lineWidth: 3)
    }

    /// Now, and a date every five days clear of it.
    private var ticks: [(Int, String)] {
        [nowIndex - 288, nowIndex - 168, nowIndex, nowIndex + 120].filter { drivers.hourly.indices.contains($0) }.map { i in
            (i, i == nowIndex ? "Now" : drivers.hourly[i].date.formatted(Date.FormatStyle(timeZone: tz).month(.abbreviated).day()))
        }
    }
}

/// Drags along the page's width only, leaving vertical scrolling and the edge swipe back alone.
private struct HorizontalPan: UIGestureRecognizerRepresentable {
    let moved: (CGFloat) -> Void

    final class Coordinator: NSObject, UIGestureRecognizerDelegate {
        func gestureRecognizerShouldBegin(_ g: UIGestureRecognizer) -> Bool {
            guard let pan = g as? UIPanGestureRecognizer, let view = pan.view else { return true }
            let v = pan.velocity(in: view)
            return abs(v.x) > abs(v.y) && pan.location(in: view.window).x - pan.translation(in: view).x > 24
        }
    }

    func makeCoordinator(converter: CoordinateSpaceConverter) -> Coordinator { Coordinator() }

    func makeUIGestureRecognizer(context: Context) -> UIPanGestureRecognizer {
        let g = UIPanGestureRecognizer()
        g.maximumNumberOfTouches = 1
        g.delegate = context.coordinator
        return g
    }

    func handleUIGestureRecognizerAction(_ g: UIPanGestureRecognizer, context: Context) {
        if g.state == .began || g.state == .changed { moved(context.converter.localLocation.x) }
    }
}
