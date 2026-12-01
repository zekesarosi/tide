import Charts
import SwiftUI
import TideKit

// MARK: - How this forecast works

/// The method, step by step, drawn from this station's own forecast: the tide
/// as a sum of harmonic waves, the surge as a regression on the weather, the
/// model's memory of its own error, the blend with NWS, the uncertainty, the
/// flood odds and the track record.
struct ForecastDetailsView: View {
    let result: ForecastResult
    let unit: LengthUnit
    let tz: TimeZone
    @Environment(\.forecastNow) private var forecastNow
    private var now: Date { forecastNow ?? Date() }

    var body: some View {
        let f = result.forecast
        let steps = MethodStep.steps(for: f)
        ScrollViewReader { proxy in
        ScrollView {
            VStack(alignment: .leading, spacing: 40) {
                MethodIntro(forecast: f, unit: unit, tz: tz, now: now)
                StepOverview(steps: steps) { step in
                    withAnimation(.easeInOut) { proxy.scrollTo(step, anchor: .top) }
                }
                TideSection(forecast: f, unit: unit, tz: tz, now: now).id(MethodStep.tide)
                SurgeSection(forecast: f, unit: unit, tz: tz, now: now).id(MethodStep.surge)
                if steps.contains(.memory) {
                    MemorySection(forecast: f, unit: unit).id(MethodStep.memory)
                }
                if steps.contains(.feed) {
                    FeedSection(forecast: f, unit: unit, tz: tz, now: now).id(MethodStep.feed)
                }
                if steps.contains(.blend) {
                    BlendSection(forecast: f, unit: unit, tz: tz, now: now).id(MethodStep.blend)
                }
                UncertaintySection(forecast: f, unit: unit, now: now).id(MethodStep.uncertainty)
                FloodChanceSection(result: result, unit: unit, tz: tz, now: now).id(MethodStep.odds)
                if steps.contains(.record) {
                    TrackRecordSection(model: f.model, unit: unit).id(MethodStep.record)
                }
                VStack(alignment: .leading, spacing: 10) {
                    SectionLabel("Model details")
                    ModelDiagnosticsView(forecast: f, unit: unit)
                }
                VStack(alignment: .leading, spacing: 10) {
                    SectionLabel("Data sources")
                    SourcesView(result: result, notes: f.notes)
                }
                Text("Forecasts are guidance only and not for navigation. Always follow official warnings.")
                    .font(.caption)
                    .foregroundStyle(Theme.inkSecondary)
            }
            .padding(Theme.margin)
            .environment(\.methodSteps, steps)
        }
        #if DEBUG
        .task {
            // -ForecastMethodStep surge: open scrolled to a step.
            guard let raw = UserDefaults.standard.string(forKey: "ForecastMethodStep"),
                  let step = MethodStep(rawValue: raw) else { return }
            try? await Task.sleep(for: .milliseconds(500))
            proxy.scrollTo(step, anchor: .top)
        }
        #endif
        }
        .background(Theme.surface)
        .navigationTitle("How this forecast works")
        .navigationBarTitleDisplayMode(.inline)
    }
}

// MARK: - Overview

enum MethodStep: String, Hashable, CaseIterable {
    case tide, surge, memory, feed, blend, uncertainty, odds, record

    static func steps(for f: WaterLevelForecast) -> [MethodStep] {
        allCases.filter {
            switch $0 {
            case .memory: return f.method != .uncalibrated
            case .feed: return f.surgeFeed != nil
            case .blend: return f.surge.contains { $0.officialWeight > 0.01 }
            case .record: return f.model.hindcast24hRMS != nil || f.model.rSquared != nil
            default: return true
            }
        }
    }

    var symbol: String {
        switch self {
        case .tide: return "moon.stars"
        case .surge: return "wind"
        case .memory: return "arrow.uturn.backward"
        case .feed: return "brain"
        case .blend: return "arrow.triangle.merge"
        case .uncertainty: return "plusminus"
        case .odds: return "percent"
        case .record: return "checkmark.seal"
        }
    }

    var title: String {
        switch self {
        case .tide: return "The tide"
        case .surge: return "The surge"
        case .memory: return "Memory"
        case .feed: return "A trained model"
        case .blend: return "A second opinion"
        case .uncertainty: return "Uncertainty"
        case .odds: return "The odds"
        case .record: return "Track record"
        }
    }

    var summary: String {
        switch self {
        case .tide: return "Dozens of astronomical waves, added up"
        case .surge: return "Pressure and wind, fitted to this gauge"
        case .memory: return "Today's miss, carried forward and fading"
        case .feed: return "35 years of gauges take over the next 7 days"
        case .blend: return "Averaged with the NWS surge model"
        case .uncertainty: return "A spread that grows with lead time"
        case .odds: return "From the spread to a chance of flooding"
        case .record: return "Scored on the last month before use"
        }
    }
}

extension EnvironmentValues {
    @Entry var methodSteps: [MethodStep] = MethodStep.allCases
}

/// The steps as a tappable list that jumps to each section.
private struct StepOverview: View {
    let steps: [MethodStep]
    let jump: (MethodStep) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel("In \(steps.count) steps").padding(.bottom, 8)
            ForEach(Array(steps.enumerated()), id: \.element) { i, step in
                Button { jump(step) } label: {
                    HStack(spacing: 12) {
                        ZStack {
                            Circle().fill(Theme.neutralWash)
                            Image(systemName: step.symbol).font(.footnote.weight(.semibold)).foregroundStyle(Theme.harbor)
                        }
                        .frame(width: 32, height: 32)
                        VStack(alignment: .leading, spacing: 1) {
                            Text("\(i + 1). \(step.title)").font(.subheadline.weight(.semibold)).foregroundStyle(Theme.ink)
                            Text(step.summary).font(.footnote).foregroundStyle(Theme.inkSecondary)
                        }
                        Spacer(minLength: 0)
                        Image(systemName: "chevron.down").font(.caption.weight(.semibold)).foregroundStyle(Theme.inkSecondary.opacity(0.6))
                    }
                    .padding(.vertical, 8)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                if i < steps.count - 1 { Hairline().padding(.leading, 44) }
            }
        }
    }
}

// MARK: - Palette

/// Colours for the parts of the surge, used the same way on every chart here.
enum MethodPalette {
    static let pressure = Theme.harbor
    static let wind = Theme.swell
    static let tide = Color(light: 0x3E8E7E, dark: 0x7CC6B2)
    static let background = Theme.tideTable
    static let memory = Color(light: 0x7D62A8, dark: 0xB79EDD)
    static let nws = Color(light: 0x8C6D3F, dark: 0xD2B07E)
    static let waves: [Color] = [Theme.harbor, Theme.swell, tide, memory, nws]
}

// MARK: - Building blocks

/// A numbered step: kicker, title, then its content.
private struct MethodSection<Content: View>: View {
    let kicker: String
    let title: String
    let content: Content
    @Environment(\.methodSteps) private var steps

    init(kicker: String, title: String, @ViewBuilder content: () -> Content) {
        self.kicker = kicker
        self.title = title
        self.content = content()
    }

    init(step: MethodStep, title: String, @ViewBuilder content: () -> Content) {
        self.init(kicker: "", title: title, content: content)
        self.step = step
    }

    private var step: MethodStep?
    private var label: String {
        guard let step else { return kicker }
        let n = (steps.firstIndex(of: step) ?? 0) + 1
        return "Step \(n) · \(step.title)"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 4) {
                SectionLabel(label)
                Text(title).font(.title3.weight(.semibold)).foregroundStyle(Theme.ink)
                    .accessibilityAddTraits(.isHeader)
            }
            content
        }
        .font(.subheadline)
        .foregroundStyle(Theme.ink)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// A displayed equation with a "where" key below it.
struct Equation: View {
    let tex: String
    var terms: [(symbol: String, meaning: String)] = []

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            ScrollView(.horizontal, showsIndicators: false) {
                MathView(source: tex, size: 18)
                    .padding(.vertical, 2)
            }
            if !terms.isEmpty {
                Grid(alignment: .leadingFirstTextBaseline, horizontalSpacing: 12, verticalSpacing: 7) {
                    ForEach(terms.indices, id: \.self) { i in
                        GridRow {
                            MathView(source: terms[i].symbol, size: 15)
                            Text(terms[i].meaning).font(.footnote).foregroundStyle(Theme.inkSecondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
            }
        }
        .foregroundStyle(Theme.ink)
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.neutralWash, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .accessibilityElement(children: .combine)
    }
}

/// A labelled number: "Tide table / 4.3 ft".
private struct Figure: View {
    let label: String
    let value: String
    var color: Color = Theme.ink

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label).font(.caption).foregroundStyle(Theme.inkSecondary)
            Text(value).font(.rowValue).monospacedDigit().foregroundStyle(color)
        }
        .accessibilityElement(children: .combine)
    }
}

private struct BandPoint: Identifiable {
    var id: Date { date }
    let date: Date
    let mid: Double
    let low: Double
    let high: Double
}

/// A y domain around `values` with some headroom, never thinner than `minSpan`.
private func paddedDomain(_ values: [Double], minSpan: Double = 0.5, pad: Double = 0.12) -> ClosedRange<Double> {
    guard var lo = values.min(), var hi = values.max() else { return 0...1 }
    if hi - lo < minSpan { let c = (hi + lo) / 2; lo = c - minSpan / 2; hi = c + minSpan / 2 }
    let p = (hi - lo) * pad
    return (lo - p)...(hi + p)
}

/// "−0.93", with a real minus sign.
func signed(_ v: Double, _ format: String = "%.2f") -> String {
    String(format: format, v).replacingOccurrences(of: "-", with: "\u{2212}")
}

private func everyNth(_ points: [TimeSeriesPoint], _ n: Int) -> [TimeSeriesPoint] {
    guard n > 1 else { return points }
    return points.enumerated().compactMap { $0.offset % n == 0 ? $0.element : nil }
}

private func dayAxis(_ tz: TimeZone) -> some AxisContent {
    AxisMarks(values: .stride(by: .day)) { value in
        AxisGridLine().foregroundStyle(Theme.hairline)
        AxisValueLabel(anchor: .topLeading) {
            if let d = value.as(Date.self) { Text(d.formatted(Date.FormatStyle(timeZone: tz).weekday(.abbreviated))) }
        }
    }
}

// MARK: - 0. Tide + surge

private struct MethodIntro: View {
    let forecast: WaterLevelForecast
    let unit: LengthUnit
    let tz: TimeZone
    let now: Date

    var body: some View {
        MethodSection(kicker: "The idea", title: "Water level = tide + surge") {
            Text("Two kinds of physics set the water at the gauge. The **tide** is astronomy: the pull of the Moon and Sun, predictable years ahead. The **surge** is weather: wind and air pressure pushing on the sea, predictable a few days ahead. The forecast works each out on its own, then adds them.")
            Equation(tex: "η(t) = h(t) + r(t)", terms: [
                ("η", "water level at the gauge"),
                ("h", "tide table: the astronomical tide"),
                ("r", "surge: everything else, mostly weather"),
            ])
            if let obs = forecast.latestObservation, let r = forecast.currentResidual {
                HStack(alignment: .top, spacing: 0) {
                    Figure(label: "Tide table", value: Fmt.length(obs.value - r.value, unit), color: Theme.tideTable)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Text("+").font(.title3.weight(.light)).foregroundStyle(Theme.inkSecondary).padding(.top, 14)
                    Figure(label: "Surge", value: Fmt.length(r.value, unit, signed: true), color: Theme.swellText)
                        .frame(maxWidth: .infinity, alignment: .center)
                    Text("=").font(.title3.weight(.light)).foregroundStyle(Theme.inkSecondary).padding(.top, 14)
                    Figure(label: "At the gauge", value: Fmt.length(obs.value, unit), color: Theme.harbor)
                        .frame(maxWidth: .infinity, alignment: .trailing)
                }
                Text("Measured \(Fmt.smartTime(obs.date, in: tz, relativeTo: now)).").font(.caption).foregroundStyle(Theme.inkSecondary)
            }
            DecompositionChart(forecast: forecast, unit: unit, tz: tz, now: now)
        }
    }
}

/// Three strips on one time axis: tide table, plus surge, equals water level.
private struct DecompositionChart: View {
    let forecast: WaterLevelForecast
    let unit: LengthUnit
    let tz: TimeZone
    let now: Date

    var body: some View {
        let start = now - 36 * 3_600
        let end = min(forecast.weatherHorizon ?? now + 72 * 3_600, now + 72 * 3_600)
        let tide = everyNth(forecast.astronomical.sliced(from: start, to: end).points, 3)
        let observed = everyNth(forecast.observed.sliced(from: start, to: now).points, 5)
        let residual = forecast.observedResidual.sliced(from: start, to: now).points
        let surge = forecast.surge.filter { $0.date <= end }.map {
            BandPoint(date: $0.date, mid: $0.surge, low: $0.surge - 1.2816 * $0.sigma, high: $0.surge + 1.2816 * $0.sigma)
        }
        let total = zip(forecast.totalLower.points, forecast.totalUpper.points).enumerated().compactMap { i, pair -> BandPoint? in
            guard i % 3 == 0, pair.0.date <= end else { return nil }
            return BandPoint(date: pair.0.date, mid: (pair.0.value + pair.1.value) / 2, low: pair.0.value, high: pair.1.value)
        }
        let tideDomain = paddedDomain(tide.map { unit.fromMeters($0.value) })
        let surgeDomain = paddedDomain((surge.flatMap { [$0.low, $0.high] } + residual.map(\.value) + [0]).map(unit.fromMeters))
        let flood = forecast.thresholds?.minor.map(unit.fromMeters)
        let levels = (total.flatMap { [$0.low, $0.high] } + observed.map(\.value)).map(unit.fromMeters)
        let showFlood = flood.map { f in levels.contains { $0 > f - (tideDomain.upperBound - tideDomain.lowerBound) * 0.3 } } ?? false
        let totalDomain = paddedDomain(levels + (showFlood ? [flood!] : []))
        VStack(alignment: .leading, spacing: 4) {
            strip("Tide table", color: Theme.tideTable, height: 80) {
                Chart {
                    ForEach(tide, id: \.date) { p in
                        LineMark(x: .value("Time", p.date), y: .value("Tide", unit.fromMeters(p.value)))
                            .foregroundStyle(Theme.tideTable)
                    }
                    RuleMark(x: .value("Now", now)).foregroundStyle(Theme.ink.opacity(0.2))
                }
                .chartXScale(domain: start...end)
                .chartYScale(domain: tideDomain)
                .chartXAxis(.hidden)
                .chartYAxis { AxisMarks(position: .trailing, values: .automatic(desiredCount: 3)) }
            }
            strip("+ Surge", color: Theme.swellText, height: 70) {
                Chart {
                    ForEach(surge) { p in
                        AreaMark(x: .value("Time", p.date), yStart: .value("Low", unit.fromMeters(p.low)), yEnd: .value("High", unit.fromMeters(p.high)))
                            .foregroundStyle(Theme.swellBand.opacity(0.22))
                    }
                    ForEach(residual, id: \.date) { p in
                        LineMark(x: .value("Time", p.date), y: .value("Surge", unit.fromMeters(p.value)), series: .value("S", "obs"))
                            .foregroundStyle(Theme.harbor)
                    }
                    ForEach(surge) { p in
                        LineMark(x: .value("Time", p.date), y: .value("Surge", unit.fromMeters(p.mid)), series: .value("S", "fc"))
                            .foregroundStyle(Theme.swell)
                    }
                    RuleMark(y: .value("Zero", 0.0)).foregroundStyle(Theme.tideTable.opacity(0.5))
                    RuleMark(x: .value("Now", now)).foregroundStyle(Theme.ink.opacity(0.2))
                }
                .chartXScale(domain: start...end)
                .chartYScale(domain: surgeDomain)
                .chartXAxis(.hidden)
                .chartYAxis { AxisMarks(position: .trailing, values: .automatic(desiredCount: 3)) }
            }
            strip("= Water level", color: Theme.harbor, height: 120) {
                Chart {
                    ForEach(total) { p in
                        AreaMark(x: .value("Time", p.date), yStart: .value("Low", unit.fromMeters(p.low)), yEnd: .value("High", unit.fromMeters(p.high)))
                            .foregroundStyle(Theme.swellBand.opacity(0.22))
                    }
                    ForEach(total) { p in
                        LineMark(x: .value("Time", p.date), y: .value("Level", unit.fromMeters(p.mid)), series: .value("S", "fc"))
                            .foregroundStyle(Theme.swell)
                    }
                    ForEach(observed, id: \.date) { p in
                        LineMark(x: .value("Time", p.date), y: .value("Level", unit.fromMeters(p.value)), series: .value("S", "obs"))
                            .foregroundStyle(Theme.harbor)
                    }
                    if showFlood, let flood {
                        RuleMark(y: .value("Minor flooding", flood))
                            .foregroundStyle(Theme.alert.opacity(0.7))
                            .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
                            .annotation(position: .top, alignment: .leading, spacing: 2) {
                                Text("minor flooding").font(.caption2).foregroundStyle(Theme.alert)
                            }
                    }
                    RuleMark(x: .value("Now", now)).foregroundStyle(Theme.ink.opacity(0.2))
                }
                .chartXScale(domain: start...end)
                .chartYScale(domain: totalDomain)
                .chartXAxis { dayAxis(tz) }
                .chartYAxis { AxisMarks(position: .trailing, values: .automatic(desiredCount: 3)) }
            }
            HStack(spacing: 14) {
                LegendSwatch(color: Theme.harbor, label: "Measured")
                LegendSwatch(color: Theme.swell, label: "Forecast")
                LegendSwatch(color: Theme.swellBand.opacity(0.35), label: "80% range", wide: true)
            }
            .padding(.top, 4)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Chart: the tide table, plus the surge, equals the water level, from a day and a half ago to three days ahead.")
    }

    private func strip<C: View>(_ title: String, color: Color, height: CGFloat, @ViewBuilder chart: () -> C) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title).font(.caption.weight(.semibold)).foregroundStyle(color)
            chart().frame(height: height)
        }
    }
}

private struct LegendSwatch: View {
    let color: Color
    let label: String
    var wide = false

    var body: some View {
        HStack(spacing: 5) {
            RoundedRectangle(cornerRadius: 1.5).fill(color).frame(width: wide ? 14 : 12, height: wide ? 8 : 3)
            Text(label).font(.caption2).foregroundStyle(Theme.inkSecondary)
        }
    }
}

// MARK: - 1. The tide

private struct TideSection: View {
    let forecast: WaterLevelForecast
    let unit: LengthUnit
    let tz: TimeZone
    let now: Date

    var body: some View {
        MethodSection(step: .tide, title: "A sum of waves") {
            if let waves = forecast.tideWaves, !waves.isEmpty {
                Text("The Moon and Sun stretch the ocean into a set of slow waves whose periods are fixed by their orbits: 12.42 hours for the Moon's main pull, exactly 12 for the Sun's, about a day for the tilt of each. From years of records NOAA has measured how big each wave is at this station and how late it arrives. The phone adds all \(waves.count) of them together.")
                Equation(tex: "h(t) = Z_0 + \\sum_i f_i H_i cos(ω_i t + V_i + u_i − κ_i)", terms: [
                    ("H_i, κ_i", "the wave's height and lag here, from NOAA's harmonic constants"),
                    ("ω_i", "its speed, set by astronomy"),
                    ("V_i", "where the Moon and Sun are in their cycles"),
                    ("f_i, u_i", "the 18.6-year wobble of the Moon's orbit"),
                    ("Z_0", "mean sea level above the chart datum"),
                ])
                Text("The biggest waves here").font(.subheadline.weight(.semibold)).padding(.top, 4)
                ConstituentBars(waves: Array(waves.prefix(7)), unit: unit)
                Text("Added up, they make the tide").font(.subheadline.weight(.semibold)).padding(.top, 4)
                WaveSumChart(waves: waves, unit: unit, tz: tz, now: now)
                TideCharacter(waves: waves)
                Text("Over a month the waves drift in and out of step").font(.subheadline.weight(.semibold)).padding(.top, 4)
                SpringNeapChart(waves: waves, unit: unit, tz: tz, now: now)
                Text("This matches NOAA's published tide tables to within a millimetre.").font(.caption).foregroundStyle(Theme.inkSecondary)
            } else if forecast.notes.contains(where: { $0.hasPrefix("Non-tidal") }) {
                Text("This is a lake: it has no tide to speak of. In place of a tide table, the baseline is the gauge's mean level over the last 30 days, and everything else is surge: wind set-up and seiches sloshing the lake from end to end.")
            } else {
                Text("For this station the tide table comes from the agency's own published predictions, which are computed the same way: as a sum of harmonic waves fitted to years of the gauge's records.")
            }
        }
    }
}

enum Constituent {
    /// "M2" → "M_2", "NU2" → "ν_2", "SA" → "S_a".
    static func tex(_ name: String) -> String {
        let special = ["SA": "S_a", "SSA": "S_{sa}", "MM": "M_m", "MF": "M_f", "MSF": "MS_f", "RHO": "ρ_1", "RHO1": "ρ_1"]
        if let s = special[name.uppercased()] { return s }
        var letters = name
        var digits = ""
        while let last = letters.last, last.isNumber, letters.count > 1 { digits = String(last) + digits; letters.removeLast() }
        let greek = ["NU": "ν", "MU": "μ", "LAM": "λ", "LDA": "λ", "ALP": "α", "BET": "β", "TAU": "τ", "SIG": "σ", "THE": "θ", "CHI": "χ", "PHI": "φ", "PSI": "ψ"]
        let head = greek[letters.uppercased()] ?? letters
        return digits.isEmpty ? head : "\(head)_{\(digits)}"
    }

    static func meaning(_ name: String) -> String {
        let names: [String: String] = [
            "M2": "Moon, twice a day", "S2": "Sun, twice a day", "N2": "Moon's elliptical orbit",
            "K2": "Moon and Sun's tilt, twice a day", "K1": "Moon and Sun's tilt, daily", "O1": "Moon's tilt, daily",
            "P1": "Sun's tilt, daily", "Q1": "Moon's orbit, daily", "2N2": "Moon's orbit, second order",
            "NU2": "Moon's orbit, evection", "MU2": "Moon's variation", "L2": "Moon's orbit, smaller",
            "T2": "Sun's elliptical orbit", "LAM2": "Moon's evection, smaller", "J1": "Moon's orbit, daily",
            "OO1": "Moon's tilt, second order", "M1": "Moon's orbit, daily", "RHO": "Moon's evection, daily",
            "S1": "daily heating", "R2": "Sun's orbit, smaller", "2Q1": "Moon's orbit, daily",
            "M4": "shallow-water overtide of M2", "M6": "shallow-water overtide", "M8": "shallow-water overtide",
            "MS4": "shallow-water M2 + S2", "MN4": "shallow-water M2 + N2", "MK3": "shallow-water M2 + K1",
            "M3": "Moon, three times a day", "S4": "shallow-water overtide of S2", "S6": "shallow-water overtide",
            "2MK3": "shallow-water", "SA": "seasons: warming and winds", "SSA": "half-yearly seasons",
            "MM": "Moon's monthly distance", "MF": "Moon's fortnightly tilt",
        ]
        return names[name.uppercased()] ?? "harmonic constituent"
    }

    static func period(_ hours: Double) -> String {
        if hours < 48 { return String(format: "%.2f h", hours) }
        return String(format: "%.1f days", hours / 24)
    }
}

/// The largest constituents: name, what drives it, period, and a bar.
private struct ConstituentBars: View {
    let waves: [TideWave]
    let unit: LengthUnit

    var body: some View {
        let largest = max(waves.first?.amplitude ?? 1, 1e-6)
        VStack(spacing: 10) {
            ForEach(Array(waves.enumerated()), id: \.element.id) { i, w in
                HStack(alignment: .center, spacing: 10) {
                    Text(MathText.render(Constituent.tex(w.name), size: 17))
                        .frame(width: 44, alignment: .leading)
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(alignment: .firstTextBaseline) {
                            Text(Constituent.meaning(w.name)).font(.footnote)
                            Spacer(minLength: 4)
                            Text(Constituent.period(w.periodHours)).font(.caption.monospacedDigit()).foregroundStyle(Theme.inkSecondary)
                        }
                        GeometryReader { geo in
                            Capsule().fill(i < 4 ? MethodPalette.waves[i] : Theme.tideTable)
                                .frame(width: max(3, geo.size.width * w.amplitude / largest), height: 6)
                        }
                        .frame(height: 6)
                    }
                    Text(Fmt.length(w.amplitude, unit, digits: unit == .feet ? 2 : 3))
                        .font(.footnote.monospacedDigit())
                        .frame(width: 62, alignment: .trailing)
                }
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("\(w.name), \(Constituent.meaning(w.name)), period \(Constituent.period(w.periodHours)), \(Fmt.length(w.amplitude, unit))")
            }
        }
    }
}

/// The four largest waves over two days, and all of them summed.
private struct WaveSumChart: View {
    let waves: [TideWave]
    let unit: LengthUnit
    let tz: TimeZone
    let now: Date

    private struct Sample: Identifiable {
        var id: String { "\(series)-\(date.timeIntervalSince1970)" }
        let series: String
        let date: Date
        let value: Double
    }

    var body: some View {
        let top = Array(waves.prefix(4))
        let start = now
        let end = now + 48 * 3_600
        let dates = stride(from: 0.0, through: 48 * 3_600, by: 1_200).map { start + $0 }
        let sumName = "All \(waves.count)"
        var samples: [Sample] = []
        for w in top {
            samples += dates.map { Sample(series: w.name, date: $0, value: unit.fromMeters(w.height(at: $0))) }
        }
        samples += dates.map { d in Sample(series: sumName, date: d, value: unit.fromMeters(waves.reduce(0) { $0 + $1.height(at: d) })) }
        let domain = top.map(\.name) + [sumName]
        let colors = Array(MethodPalette.waves.prefix(top.count)) + [Theme.ink]
        return Chart(samples) { s in
            LineMark(x: .value("Time", s.date), y: .value("Height", s.value), series: .value("Wave", s.series))
                .foregroundStyle(by: .value("Wave", s.series))
                .lineStyle(StrokeStyle(lineWidth: s.series == sumName ? 2.5 : 1.2))
        }
        .chartForegroundStyleScale(domain: domain, range: colors)
        .chartXScale(domain: start...end)
        .chartXAxis {
            AxisMarks(values: .stride(by: .hour, count: 12)) { value in
                AxisGridLine().foregroundStyle(Theme.hairline)
                AxisValueLabel {
                    if let d = value.as(Date.self) { Text(d.formatted(Date.FormatStyle(timeZone: tz).hour())) }
                }
            }
        }
        .chartYAxis { AxisMarks(position: .trailing, values: .automatic(desiredCount: 4)) }
        .chartLegend(position: .bottom, spacing: 10)
        .frame(height: 210)
        .accessibilityLabel("Chart: the four largest tidal constituents over the next two days, and their sum.")
        .overlay(alignment: .topLeading) {
            Text("\(unit.symbol) from mean sea level").font(.caption2).foregroundStyle(Theme.inkSecondary).offset(y: -14)
        }
    }
}

/// Semidiurnal, mixed or diurnal, from the classic form factor.
private struct TideCharacter: View {
    let waves: [TideWave]

    var body: some View {
        let a = Dictionary(waves.map { ($0.name.uppercased(), $0.amplitude) }, uniquingKeysWith: { a, _ in a })
        let semi = (a["M2"] ?? 0) + (a["S2"] ?? 0)
        let daily = (a["K1"] ?? 0) + (a["O1"] ?? 0)
        if semi + daily > 0 {
            let F = semi > 0 ? daily / semi : .infinity
            VStack(alignment: .leading, spacing: 10) {
                Equation(tex: "F = \\frac{K_1 + O_1}{M_2 + S_2} = " + (F.isFinite ? String(format: "%.2f", F) : "∞"))
                Text(LocalizedStringKey(description(F)))
            }
        }
    }

    private func description(_ F: Double) -> String {
        switch F {
        case ..<0.25: return "That makes this a **semidiurnal** tide: two highs and two lows a day, of nearly equal height."
        case ..<1.5: return "That makes this a **mixed, mainly semidiurnal** tide: two highs and two lows a day, but the daily waves make one high higher and one low lower. That's why tide tables here list a higher high and a lower low."
        case ..<3: return "That makes this a **mixed, mainly diurnal** tide: the daily waves dominate, so some days have only one real high and low."
        default: return "That makes this a **diurnal** tide: one high and one low a day."
        }
    }
}

/// A month of the tide table as daily ranges, with the Moon's phases and
/// closest approach: springs, neaps and perigean "king" tides.
private struct SpringNeapChart: View {
    let waves: [TideWave]
    let unit: LengthUnit
    let tz: TimeZone
    let now: Date

    private struct Day: Identifiable {
        var id: Date { date }
        let date: Date
        let low: Double
        let high: Double
        var range: Double { high - low }
    }

    private struct MoonMark: Identifiable {
        var id: Date { date }
        let date: Date
        let symbol: String
    }

    var body: some View {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = tz
        let start = cal.startOfDay(for: now)
        let days: [Day] = (0..<30).map { i in
            let d0 = start + Double(i) * 86_400
            let hs = stride(from: 0.0, to: 86_400, by: 1_200).map { off in waves.reduce(0) { $0 + $1.height(at: d0 + off) } }
            return Day(date: d0 + 43_200, low: unit.fromMeters(hs.min() ?? 0), high: unit.fromMeters(hs.max() ?? 0))
        }
        let maxRange = days.map(\.range).max() ?? 1
        let minRange = days.map(\.range).min() ?? 0
        let marks = moonMarks(from: start, to: start + 30 * 86_400)
        let top = days.map(\.high).max() ?? 1
        let bottom = days.map(\.low).min() ?? -1
        let span = top - bottom
        let m2 = waves.first { $0.name.uppercased() == "M2" }
        let s2 = waves.first { $0.name.uppercased() == "S2" }
        return VStack(alignment: .leading, spacing: 8) {
            Chart {
                ForEach(days) { d in
                    BarMark(x: .value("Day", d.date, unit: .day), yStart: .value("Low", d.low), yEnd: .value("High", d.high), width: .ratio(0.62))
                        .foregroundStyle(Theme.harbor.opacity(shade(d.range, minRange, maxRange)))
                        .clipShape(Capsule())
                }
                ForEach(marks) { m in
                    PointMark(x: .value("Day", m.date, unit: .day), y: .value("Moon", top + span * 0.16))
                        .symbol {
                            Image(systemName: m.symbol).font(.system(size: 13)).foregroundStyle(Theme.ink.opacity(0.75))
                        }
                }
            }
            .chartYScale(domain: (bottom - span * 0.05)...(top + span * 0.26))
            .chartXAxis {
                AxisMarks(values: .stride(by: .day, count: 7)) { value in
                    AxisGridLine().foregroundStyle(Theme.hairline)
                    AxisValueLabel {
                        if let d = value.as(Date.self) { Text(d.formatted(Date.FormatStyle(timeZone: tz).month(.abbreviated).day())) }
                    }
                }
            }
            .chartYAxis { AxisMarks(position: .trailing, values: .automatic(desiredCount: 3)) }
            .frame(height: 170)
            .accessibilityLabel("Chart: each day's tidal range for the next 30 days, swelling at new and full moon and shrinking at the half moons.")
            HStack(spacing: 12) {
                legend("moonphase.new.moon", "new")
                legend("moonphase.first.quarter", "half")
                legend("moonphase.full.moon", "full moon")
                legend("arrow.down.to.line.compact", "Moon closest")
            }
            Text("Each bar spans a day's lowest low to highest high, from mean sea level.").font(.caption).foregroundStyle(Theme.inkSecondary)
            if let m2, let s2, s2.speed != m2.speed {
                let beat = 360 / abs(s2.speed - m2.speed) / 24
                Text("The Sun's wave runs slightly faster than the Moon's, so the two line up and then cancel every \(String(format: "%.1f", beat)) days (")
                    + Text(MathText.render("2π / (ω_{S2} − ω_{M2})", size: 14))
                    + Text("). Lined up, near new and full moon, they make big **spring** tides; cancelling, at the half moons, small **neap** tides. A spring tide near the Moon's closest approach, when the ")
                    + Text(MathText.render("N_2", size: 14))
                    + Text(" wave joins in, makes the year's biggest: **king tides**.")
            }
        }
    }

    private func shade(_ r: Double, _ lo: Double, _ hi: Double) -> Double {
        hi > lo ? 0.3 + 0.7 * (r - lo) / (hi - lo) : 1
    }

    private func legend(_ symbol: String, _ label: String) -> some View {
        HStack(spacing: 4) {
            Image(systemName: symbol).font(.caption2)
            Text(label).font(.caption2)
        }
        .foregroundStyle(Theme.inkSecondary)
    }

    /// New, quarter and full moons from the lunar elongation, and perigees
    /// from the Moon's distance, sampled every 3 hours.
    private func moonMarks(from: Date, to: Date) -> [MoonMark] {
        let phases: [(Double, String)] = [(0, "moonphase.new.moon"), (90, "moonphase.first.quarter"),
                                          (180, "moonphase.full.moon"), (270, "moonphase.last.quarter")]
        var out: [MoonMark] = []
        let step = 3.0 * 3_600
        var t = from
        var prevE = Ephemeris.lunarElongation(t)
        var prevD = Ephemeris.moon(t).distance
        var falling = false
        while t < to {
            let t1 = t + step
            let e = Ephemeris.lunarElongation(t1)
            for (target, symbol) in phases {
                let a = (prevE - target + 540).truncatingRemainder(dividingBy: 360) - 180
                let b = (e - target + 540).truncatingRemainder(dividingBy: 360) - 180
                if a < 0 && b >= 0 { out.append(MoonMark(date: t1, symbol: symbol)) }
            }
            let d = Ephemeris.moon(t1).distance
            if falling && d > prevD { out.append(MoonMark(date: t, symbol: "arrow.down.to.line.compact")) }
            falling = d < prevD
            prevE = e
            prevD = d
            t = t1
        }
        return out
    }
}

// MARK: - 2. The surge

private struct SurgeSection: View {
    let forecast: WaterLevelForecast
    let unit: LengthUnit
    let tz: TimeZone
    let now: Date

    private var d: SurgeModelDiagnostics { forecast.model }
    private var isLake: Bool { forecast.notes.contains { $0.hasPrefix("Non-tidal") } }

    var body: some View {
        MethodSection(step: .surge, title: "What the weather adds") {
            Text("The surge is what's left when the tide table is subtracted from the gauge." + (d.residualRMS.map { " Over the last 30 days here its typical size (root-mean-square) was \(Fmt.length($0, unit))." } ?? ""))
            switch forecast.method {
            case .calibrated:
                Text("Every forecast the app relearns, from this station's last \(d.trainingHours / 24) days, how the surge here responds to the weather: a ridge regression of the hourly surge on air pressure, wind and the tide.")
                Equation(tex: "r(t) = β_0 + β_P ΔP̃ + \\sum_k (β_{x,k} τ̃_{x,k} + β_{y,k} τ̃_{y,k})\n+ β_h h + β_ḣ ḣ + ε", terms: [
                    ("ΔP̃", "air pressure minus 1013 hPa, smoothed over 3 hours"),
                    ("τ̃_{x}, τ̃_{y}", "wind stress |U|u and |U|v, smoothed over 3 h (local set-up) and 18 h (the shelf responding)"),
                    ("h, ḣ", "the tide's height and rate: in shallow water the tide and surge interact"),
                    ("β_0", "background sea level against the datum"),
                    ("ε", "what the weather can't explain (step 3)"),
                ])
                PressureResponse(fitted: d.inverseBarometerCmPerHPa, isLake: forecast.tideWaves == nil && isLake)
                if let c = d.coefficients {
                    WindResponse(coefficients: c, unit: unit)
                }
            case .uncalibrated:
                Text("There aren't enough recent readings to learn this station's response to wind, so the surge is the inverse barometer alone: about 1 cm of water for every hPa the air pressure falls below normal.")
                PressureResponse(fitted: d.inverseBarometerCmPerHPa, isLake: isLake)
            case .persistenceOnly:
                Text("No weather forecast is available right now, so the surge forecast is the anomaly measured at the gauge, fading the way it has here in the past (step 3).")
            }
            if forecast.method != .persistenceOnly {
                Text("What each part adds, hour by hour").font(.subheadline.weight(.semibold)).padding(.top, 4)
                ComponentChart(forecast: forecast, unit: unit, tz: tz, now: now)
            }
        }
    }
}

/// Fitted inverse-barometer response against hydrostatic theory.
private struct PressureResponse: View {
    let fitted: Double?
    var isLake = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Air pressure").font(.subheadline.weight(.semibold)).padding(.top, 4)
            Text("Where the air presses less, the sea bulges up. Balancing the weight of water against the drop in pressure gives the **inverse barometer**:")
            Equation(tex: "Δη = −\\frac{Δp}{ρ g} ≈ −0.99 cm/hPa", terms: [
                ("ρ g", "seawater's density × gravity, 1025 kg/m³ × 9.81\u{00A0}m/\u{2060}s²"),
            ])
            if let fitted {
                PressureScale(fitted: fitted)
                Text(sentence(fitted)).font(.footnote).foregroundStyle(Theme.inkSecondary)
            }
        }
    }

    private func sentence(_ v: Double) -> String {
        let ratio = v / -0.99
        if isLake {
            return "Fitted here: \(signed(v)) cm per hPa. A lake is small next to a weather system, so its whole surface sits under nearly the same pressure and there is little to push water from one end to the other: on lakes the inverse barometer barely registers, and wind does the work."
        }
        let base = "Fitted here: \(signed(v)) cm per hPa, " + String(format: "%.0f%% of theory.", ratio * 100)
        if ratio < 0.6 { return base + " Enclosed bays and shallow shelves often respond less than the open sea, and wind that arrives with a low can take some of the credit." }
        if ratio > 1.4 { return base + " Lows here tend to bring onshore wind too, so pressure picks up some of the wind's effect." }
        return base + " Close to the textbook value."
    }
}

private struct PressureScale: View {
    let fitted: Double
    private let maxV = 2.0

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            GeometryReader { geo in
                let w = geo.size.width
                let x: (Double) -> CGFloat = { CGFloat(min(max(-$0, 0), maxV) / maxV) * w }
                ZStack(alignment: .leading) {
                    Capsule().fill(Theme.hairline).frame(height: 6)
                    Capsule().fill(MethodPalette.pressure.opacity(0.35)).frame(width: x(fitted), height: 6)
                    Rectangle().fill(Theme.ink).frame(width: 2, height: 18).offset(x: x(-0.99) - 1)
                    Circle().fill(MethodPalette.pressure).frame(width: 14, height: 14).offset(x: x(fitted) - 7)
                }
                .frame(height: 18)
            }
            .frame(height: 18)
            HStack {
                Text("0").font(.caption2.monospacedDigit())
                Spacer()
                Text("theory −0.99").font(.caption2)
                Spacer()
                Text("−2 cm/hPa").font(.caption2.monospacedDigit())
            }
            .foregroundStyle(Theme.inkSecondary)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(String(format: "Fitted pressure response %.2f centimetres per hectopascal; theory is minus 0.99.", fitted))
    }
}

/// Steady-state set-up for a 10 m/s wind from each direction: a polar
/// "rose" whose two lobes show which winds raise and lower the water.
private struct WindResponse: View {
    let coefficients: [String: Double]
    let unit: LengthUnit

    /// Sum of fast and slow coefficients: the response to a steady wind.
    private var bx: Double { coefficients.filter { $0.key.hasPrefix("windX@") }.values.reduce(0, +) }
    private var by: Double { coefficients.filter { $0.key.hasPrefix("windY@") }.values.reduce(0, +) }

    var body: some View {
        let amplitude = (bx * bx + by * by).squareRoot()
        // Set-up ∝ bx·u + by·v, largest for wind blowing *toward* (bx, by).
        let from = (atan2(bx, by) * 180 / .pi + 180).truncatingRemainder(dividingBy: 360)
        let setup10 = amplitude * 100 // metres for (10 m/s)² = 100
        VStack(alignment: .leading, spacing: 10) {
            Text("Wind").font(.subheadline.weight(.semibold)).padding(.top, 4)
            Text("Wind drags the sea surface with a stress that grows as the square of its speed, and the Earth's spin turns the moving water to the right. Which winds pile water up depends on how the coast lies, so the model learns it from the gauge.")
            if amplitude > 1e-7 {
                HStack(alignment: .center, spacing: 16) {
                    WindRose(fromDegrees: from)
                        .frame(width: 150, height: 150)
                    VStack(alignment: .leading, spacing: 6) {
                        Text("A steady 20-knot wind (10 m/s)").font(.footnote).foregroundStyle(Theme.inkSecondary)
                        Text("from the **\(Fmt.compass(from))** raises the water **\(Fmt.length(setup10, unit))**")
                        Text("from the **\(Fmt.compass((from + 180).truncatingRemainder(dividingBy: 360)))** lowers it as much")
                        Text("Double the speed: four times the effect.").font(.footnote).foregroundStyle(Theme.inkSecondary)
                    }
                    .font(.footnote)
                }
            }
        }
    }
}

private struct WindRose: View {
    let fromDegrees: Double

    var body: some View {
        Canvas { ctx, size in
            let c = CGPoint(x: size.width / 2, y: size.height / 2)
            let R = min(size.width, size.height) / 2 - 14
            // Compass ring.
            ctx.stroke(Path(ellipseIn: CGRect(x: c.x - R, y: c.y - R, width: 2 * R, height: 2 * R)), with: .color(Theme.hairline), lineWidth: 1)
            for deg in stride(from: 0.0, to: 360, by: 45) {
                let a = CGFloat(deg) * .pi / 180
                var p = Path()
                p.move(to: CGPoint(x: c.x + sin(a) * R * 0.92, y: c.y - cos(a) * R * 0.92))
                p.addLine(to: CGPoint(x: c.x + sin(a) * R, y: c.y - cos(a) * R))
                ctx.stroke(p, with: .color(Theme.inkSecondary.opacity(0.6)), lineWidth: 1)
            }
            for (label, deg) in [("N", 0.0), ("E", 90.0), ("S", 180.0), ("W", 270.0)] {
                let a = CGFloat(deg) * .pi / 180
                ctx.draw(Text(label).font(.caption2.weight(.semibold)).foregroundStyle(Theme.inkSecondary),
                         at: CGPoint(x: c.x + sin(a) * (R + 9), y: c.y - cos(a) * (R + 9)))
            }
            // Response r(θ) = A cos(θ − θ*): two circles through the centre.
            func lobe(_ deg: Double) -> Path {
                let a = CGFloat(deg) * .pi / 180
                let r: CGFloat = R * 0.45
                let centre = CGPoint(x: c.x + sin(a) * r, y: c.y - cos(a) * r)
                return Path(ellipseIn: CGRect(x: centre.x - r, y: centre.y - r, width: 2 * r, height: 2 * r))
            }
            let raise = lobe(fromDegrees)
            let lower = lobe(fromDegrees + 180)
            ctx.fill(raise, with: .color(Theme.swellBand.opacity(0.35)))
            ctx.stroke(raise, with: .color(Theme.swell), lineWidth: 1.5)
            ctx.fill(lower, with: .color(Theme.harbor.opacity(0.18)))
            ctx.stroke(lower, with: .color(Theme.harbor), lineWidth: 1.5)
            // Arrow: wind blowing in from `fromDegrees`.
            let a = CGFloat(fromDegrees) * .pi / 180
            let tail = CGPoint(x: c.x + sin(a) * R * 0.98, y: c.y - cos(a) * R * 0.98)
            let tip = CGPoint(x: c.x + sin(a) * R * 0.2, y: c.y - cos(a) * R * 0.2)
            var arrow = Path()
            arrow.move(to: tail)
            arrow.addLine(to: tip)
            ctx.stroke(arrow, with: .color(Theme.ink), style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
            let back = a + .pi
            for side: CGFloat in [-0.45, 0.45] {
                var h = Path()
                h.move(to: tip)
                h.addLine(to: CGPoint(x: tip.x - sin(back + side) * -8, y: tip.y + cos(back + side) * -8))
                ctx.stroke(h, with: .color(Theme.ink), style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
            }
        }
        .accessibilityLabel("Wind rose: wind from \(Fmt.compass(fromDegrees)) raises the water most.")
    }
}

/// One small chart per part of the surge, on a shared scale, then their sum.
private struct ComponentChart: View {
    let forecast: WaterLevelForecast
    let unit: LengthUnit
    let tz: TimeZone
    let now: Date

    private struct Sample {
        let date: Date
        let value: Double
    }

    private struct Row: Identifiable {
        var id: String { name }
        let name: String
        let note: String
        let color: Color
        let values: [Sample]
    }

    var body: some View {
        let end = min(forecast.weatherHorizon ?? now + 96 * 3_600, now + 96 * 3_600)
        let points = forecast.surge.filter { $0.date > now && $0.date <= end }
        let hasNWS = points.contains { $0.officialWeight > 0.05 }
        let series: ((SurgeForecastPoint) -> Double) -> [Sample] = { f in points.map { Sample(date: $0.date, value: unit.fromMeters(f($0))) } }
        var rows = [
            Row(name: "Air pressure", note: "inverse barometer", color: MethodPalette.pressure, values: series { $0.pressureComponent }),
            Row(name: "Wind", note: "set-up, set-down", color: MethodPalette.wind, values: series { $0.windComponent }),
            Row(name: "Tide interaction", note: "β_h h + β_ḣ ḣ", color: MethodPalette.tide, values: series { $0.tideInteractionComponent }),
            Row(name: "Background", note: "sea level now", color: MethodPalette.background, values: series { $0.offsetComponent }),
            Row(name: "Memory", note: "step 3", color: MethodPalette.memory, values: series { $0.persistenceComponent }),
        ]
        if hasNWS {
            rows.append(Row(name: "NWS adjustment", note: "step 4", color: MethodPalette.nws, values: series {
                $0.surge - ($0.offsetComponent + $0.persistenceComponent + $0.tideInteractionComponent + $0.windComponent + $0.pressureComponent)
            }))
        }
        // Drop parts the model doesn't have here (e.g. tide interaction on a lake).
        rows.removeAll { r in r.values.allSatisfy { abs($0.value) < 1e-6 } }
        let total = Row(name: "Surge", note: "the sum", color: Theme.ink, values: series { $0.surge })
        var all: [Double] = [0]
        for r in rows + [total] { all += r.values.map { $0.value } }
        let lo = all.min() ?? -1
        let hi = all.max() ?? 1
        let domain = (lo - (hi - lo) * 0.08)...(hi + (hi - lo) * 0.08)
        let dayCount = max(1, Int(end.timeIntervalSince(now) / 86_400))
        return VStack(alignment: .leading, spacing: 0) {
            ForEach(rows) { r in row(r, domain: domain, end: end, bold: false) }
            Hairline().padding(.vertical, 4)
            row(total, domain: domain, end: end, bold: true)
            HStack(spacing: 8) {
                Spacer().frame(width: 120)
                HStack(spacing: 0) {
                    ForEach(0..<dayCount, id: \.self) { i in
                        Text((now + Double(i) * 86_400).formatted(Date.FormatStyle(timeZone: tz).weekday(.abbreviated)))
                            .font(.caption2).foregroundStyle(Theme.inkSecondary)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                Spacer().frame(width: 58)
            }
            .padding(.top, 4)
            Text("Every row shares one scale, so equal heights mean equal water. Values at the right are for the next hour.")
                .font(.caption).foregroundStyle(Theme.inkSecondary).padding(.top, 8)
        }
    }

    private func row(_ r: Row, domain: ClosedRange<Double>, end: Date, bold: Bool) -> some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 5) {
                    Circle().fill(r.color).frame(width: 7, height: 7)
                    Text(r.name).font(.footnote.weight(bold ? .semibold : .regular))
                }
                Group {
                    if r.note.contains("_") { Text(MathText.render(r.note, size: 12)) } else { Text(r.note).font(.caption2) }
                }
                .foregroundStyle(Theme.inkSecondary).lineLimit(1)
            }
            .frame(width: 120, alignment: .leading)
            Chart {
                RuleMark(y: .value("Zero", 0.0)).foregroundStyle(Theme.hairline)
                ForEach(r.values, id: \.date) { p in
                    AreaMark(x: .value("Time", p.date), yStart: .value("Zero", 0.0), yEnd: .value("Value", p.value))
                        .foregroundStyle(r.color.opacity(bold ? 0.12 : 0.22))
                    LineMark(x: .value("Time", p.date), y: .value("Value", p.value))
                        .foregroundStyle(r.color)
                        .lineStyle(StrokeStyle(lineWidth: bold ? 2 : 1.3))
                }
            }
            .chartXScale(domain: now...end)
            .chartYScale(domain: domain)
            .chartXAxis(.hidden)
            .chartYAxis(.hidden)
            .frame(height: bold ? 44 : 34)
            Text(Fmt.length(unit.toMeters(r.values.first?.value ?? 0), unit, signed: true))
                .font(.caption.monospacedDigit().weight(bold ? .semibold : .regular))
                .frame(width: 58, alignment: .trailing)
        }
        .padding(.vertical, 3)
        .accessibilityElement(children: .combine)
    }
}

// MARK: - 3. Memory

private struct MemorySection: View {
    let forecast: WaterLevelForecast
    let unit: LengthUnit

    var body: some View {
        let d = forecast.model
        let phi = d.persistencePhi ?? (d.persistenceEFoldingHours > 0 && d.persistenceEFoldingHours.isFinite ? exp(-1 / d.persistenceEFoldingHours) : 0)
        let anchor = d.anchorHours ?? 3
        MethodSection(step: .memory, title: "Learning from its own misses") {
            Text("No regression captures everything: seiches, river runoff, ocean eddies, a storm that arrives early. But the model's miss right now says a lot about its miss in a few hours. So the forecast measures its own error at the gauge over the last \(anchor == 1 ? "hour" : "\(anchor) hours"), e₀, and carries it forward, fading by a factor φ every hour:")
            Equation(tex: "e(t_0 + k) = e_0 φ^k\nτ = −\\frac{1}{ln φ}", terms: [
                ("e_0", "the model's miss over the last \(anchor == 1 ? "hour" : "\(anchor) hours"), measured at the gauge"),
                ("φ", "how much of it survives each hour, learned from the last month"),
                ("τ", "e-folding time: when 37% is left"),
            ])
            if phi > 0 && phi < 1 {
                DecayChart(phi: phi)
                let tau = -1 / log(phi)
                let half = log(0.5) / log(phi)
                Text("Here φ = \(String(format: "%.3f", phi)): half of the current miss is gone after \(hours(half)), and by \(hours(tau)) only 37% is left." + correction)
            } else if phi >= 1 {
                Text("Here the misses don't fade: the best forecast keeps today's correction for the whole forecast." + correction)
            } else {
                Text("Here the misses don't last: the best forecast drops today's correction straight away.")
            }
            if d.modelWeight < 0.99 {
                Text("The month's tests also showed that simply holding today's anomaly steady beats the regression part of the time here, so the forecast is \(Fmt.percent(d.modelWeight)) regression, \(Fmt.percent(1 - d.modelWeight)) steady anomaly.")
            }
        }
    }

    private var correction: String {
        guard let first = forecast.surge.first, abs(first.persistenceComponent) >= 0.005 else { return "" }
        return " Right now the correction is \(Fmt.length(first.persistenceComponent, unit, signed: true))."
    }

    private func hours(_ h: Double) -> String { h < 48 ? String(format: "%.0f hours", h) : String(format: "%.1f days", h / 24) }
}

private struct DecayChart: View {
    let phi: Double

    var body: some View {
        let tau = -1 / log(phi)
        let span = min(max(tau * 4, 24), 120)
        let pts = stride(from: 0.0, through: span, by: span / 60).map { (k: $0, v: 100 * pow(phi, $0)) }
        Chart {
            ForEach(pts, id: \.k) { p in
                AreaMark(x: .value("Hours ahead", p.k), y: .value("Left", p.v))
                    .foregroundStyle(MethodPalette.memory.opacity(0.18))
                LineMark(x: .value("Hours ahead", p.k), y: .value("Left", p.v))
                    .foregroundStyle(MethodPalette.memory)
            }
            RuleMark(x: .value("τ", tau))
                .foregroundStyle(Theme.ink.opacity(0.35))
                .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
                .annotation(position: .top, alignment: .leading) {
                    Text("τ = \(String(format: "%.0f", tau)) h").font(.caption2).foregroundStyle(Theme.inkSecondary)
                }
        }
        .chartYScale(domain: 0...105)
        .chartYAxis {
            AxisMarks(position: .trailing, values: [0, 37, 100]) { v in
                AxisGridLine().foregroundStyle(Theme.hairline)
                AxisValueLabel { if let n = v.as(Int.self) { Text("\(n)%") } }
            }
        }
        .chartXAxisLabel("hours ahead")
        .frame(height: 140)
        .accessibilityLabel(String(format: "Chart: the correction fades to 37 percent after %.0f hours.", tau))
    }
}

// MARK: - 4. Blend

private struct FeedSection: View {
    let forecast: WaterLevelForecast
    let unit: LengthUnit
    let tz: TimeZone
    let now: Date

    var body: some View {
        if let feed = forecast.surgeFeed {
            MethodSection(step: .feed, title: "The Golden Gate model") {
                Text("At San Francisco the steps above are the backup. For the next 7 days the surge comes from a model trained on 35 years of hourly records (1980–2014) from 20 tide gauges between San Diego, Seattle and Honolulu, with the weather at six points off the coast, and tested on 2020–26, where it was about 30% more accurate than the on-device fit.")
                Text("A server reruns it every few hours with \(feed.forcingName)'s weather forecast and subtracts its own average miss of the last 90 days. On this phone the forecast is then nudged by its miss at the latest reading, which mostly fades within hours but tends to come back a day later.")
                HStack(spacing: 24) {
                    Figure(label: "Issued", value: Fmt.time(feed.issued, in: tz))
                    if let rms = feed.verifiedRMSE(nearLead: 24) {
                        Figure(label: "A day ahead, 8 in 10", value: "±" + Fmt.length(rms * 1.2816, unit))
                    }
                    if let miss = feed.latestMiss {
                        Figure(label: "Latest miss", value: Fmt.length(miss, unit, signed: true))
                    }
                }
                // The feed's 7 days and the first two of the hand-over (the on-device forecast can run for months).
                FeedCurves(points: forecast.surge.filter { $0.date > now && $0.date <= feed.end + 2 * 86_400 && $0.onDeviceSurge != nil },
                           unit: unit, tz: tz)
                Text("After \(feed.end.formatted(Date.FormatStyle(date: .abbreviated, time: .shortened, timeZone: tz))) the on-device model takes over again, eased in over a day.")
                    .font(.footnote)
                    .foregroundStyle(Theme.inkSecondary)
            }
        }
    }
}

/// The Golden Gate model's surge against the on-device model's.
private struct FeedCurves: View {
    let points: [SurgeForecastPoint]
    let unit: LengthUnit
    let tz: TimeZone

    private struct Sample: Identifiable {
        var id: String { "\(series)-\(date.timeIntervalSince1970)" }
        let series: String
        let date: Date
        let value: Double
    }

    var body: some View {
        var samples: [Sample] = []
        for p in points {
            guard let device = p.onDeviceSurge else { continue }
            samples.append(Sample(series: "On-device", date: p.date, value: unit.fromMeters(device)))
            samples.append(Sample(series: "Golden Gate model", date: p.date, value: unit.fromMeters(p.surge)))
        }
        return Chart(samples) { s in
            LineMark(x: .value("Time", s.date), y: .value("Surge", s.value), series: .value("Forecast", s.series))
                .foregroundStyle(by: .value("Forecast", s.series))
                .lineStyle(StrokeStyle(lineWidth: s.series == "On-device" ? 1.3 : 2.5, dash: s.series == "On-device" ? [4, 3] : []))
        }
        .chartForegroundStyleScale(domain: ["On-device", "Golden Gate model"], range: [Theme.swell, Theme.ink])
        .chartXAxis { dayAxis(tz) }
        .chartYAxis { AxisMarks(position: .trailing, values: .automatic(desiredCount: 4)) }
        .chartLegend(position: .top, alignment: .leading)
        .frame(height: 170)
        .accessibilityLabel("Chart: the Golden Gate model's surge forecast and the on-device model's.")
    }
}

private struct BlendSection: View {
    let forecast: WaterLevelForecast
    let unit: LengthUnit
    let tz: TimeZone
    let now: Date

    var body: some View {
        let pts = forecast.surge.filter { $0.officialSurge != nil }
        MethodSection(step: .blend, title: "Blending with the NWS") {
            Text("The National Weather Service runs its own coastal surge model for this station. The two forecasts are averaged, each weighted by the inverse of its error variance, so whichever has been closer to the gauge counts for more:")
            Equation(tex: "r̂ = (1 − w) r_{app} + w r_{NWS}\nw = \\frac{σ^2_{app}}{σ^2_{app} + σ^2_{NWS}}", terms: [
                ("σ_{NWS}", "how far NWS's last forecast was from the gauge, growing with lead"),
                ("σ_{app}", "this model's error at that lead (step 5)"),
            ])
            BlendCurves(points: pts, unit: unit, tz: tz)
            Text("The weight on NWS, w, hour by hour:").font(.caption).foregroundStyle(Theme.inkSecondary)
            Chart(pts) { p in
                AreaMark(x: .value("Time", p.date), y: .value("NWS weight", p.officialWeight * 100))
                    .foregroundStyle(MethodPalette.nws.opacity(0.25))
                LineMark(x: .value("Time", p.date), y: .value("NWS weight", p.officialWeight * 100))
                    .foregroundStyle(MethodPalette.nws)
            }
            .chartYScale(domain: 0...100)
            .chartYAxis {
                AxisMarks(position: .trailing, values: [0, 50, 100]) { v in
                    AxisGridLine().foregroundStyle(Theme.hairline)
                    AxisValueLabel { if let n = v.as(Int.self) { Text("\(n)%") } }
                }
            }
            .chartXAxis { dayAxis(tz) }
            .frame(height: 80)
        }
    }
}

/// The app's own surge, NWS's, and the blend of the two.
private struct BlendCurves: View {
    let points: [SurgeForecastPoint]
    let unit: LengthUnit
    let tz: TimeZone

    private struct Sample: Identifiable {
        var id: String { "\(series)-\(date.timeIntervalSince1970)" }
        let series: String
        let date: Date
        let value: Double
    }

    var body: some View {
        var samples: [Sample] = []
        for p in points {
            guard let o = p.officialSurge else { continue }
            let w = p.officialWeight
            // r̂ = (1 − w)·app + w·NWS, so app = (r̂ − w·NWS) / (1 − w).
            if w < 0.98 { samples.append(Sample(series: "This app", date: p.date, value: unit.fromMeters((p.surge - w * o) / (1 - w)))) }
            samples.append(Sample(series: "NWS", date: p.date, value: unit.fromMeters(o)))
            samples.append(Sample(series: "Blend", date: p.date, value: unit.fromMeters(p.surge)))
        }
        return Chart(samples) { s in
            LineMark(x: .value("Time", s.date), y: .value("Surge", s.value), series: .value("Forecast", s.series))
                .foregroundStyle(by: .value("Forecast", s.series))
                .lineStyle(StrokeStyle(lineWidth: s.series == "Blend" ? 2.5 : 1.3, dash: s.series == "Blend" ? [] : [4, 3]))
        }
        .chartForegroundStyleScale(domain: ["This app", "NWS", "Blend"], range: [Theme.swell, MethodPalette.nws, Theme.ink])
        .chartXAxis { dayAxis(tz) }
        .chartYAxis { AxisMarks(position: .trailing, values: .automatic(desiredCount: 4)) }
        .chartLegend(position: .top, alignment: .leading)
        .frame(height: 170)
        .accessibilityLabel("Chart: this app's surge forecast, the NWS surge forecast, and their weighted blend.")
    }
}

// MARK: - 5. Uncertainty

private struct UncertaintySection: View {
    let forecast: WaterLevelForecast
    let unit: LengthUnit
    let now: Date

    var body: some View {
        let days = forecast.weatherHorizon.map { Int(($0.timeIntervalSince(now) / 86_400).rounded()) }
        MethodSection(step: .uncertainty, title: "How sure, and how that fades") {
            Text("Every forecast hour carries a spread σ, built from three independent sources of error added in quadrature:")
            Equation(tex: "σ^2(k) = σ^2_{fit}(k) + σ^2_{wx}(k) + [(1 − s(k)) w(k)]^2", terms: [
                ("σ_{fit}", "how wrong the model was k hours ahead, tested on its own month (dots below)"),
                ("σ_{wx}", "weather-forecast error, growing to the size of the weather's effect by day 5"),
                ("s(k)", "trust in the weather forecast: full for 2 days, then fading with a 5-day e-folding time"),
                ("w(k)", "the weather-driven surge"),
            ])
            UncertaintyFan(forecast: forecast, unit: unit, now: now)
            Text("The band on every chart is the 80% range, ±1.28σ: the water should land inside it four times in five." + (days.map { " After day \($0), when the weather forecast ends, the surge relaxes over two days to this station's typical value and the band to its typical spread." } ?? ""))
        }
    }
}

private struct UncertaintyFan: View {
    let forecast: WaterLevelForecast
    let unit: LengthUnit
    let now: Date

    var body: some View {
        let maxLead = 240.0
        let fan = forecast.surge.compactMap { p -> (k: Double, s: Double)? in
            let k = p.date.timeIntervalSince(now) / 3_600
            return k >= 0 && k <= maxLead ? (k, unit.fromMeters(1.2816 * p.sigma)) : nil
        }
        let dots = (forecast.model.leadErrors ?? []).filter { Double($0.lead) <= maxLead }
        let horizon = forecast.weatherHorizon.map { $0.timeIntervalSince(now) / 3_600 }
        VStack(alignment: .leading, spacing: 6) {
            Chart {
                ForEach(fan, id: \.k) { p in
                    AreaMark(x: .value("Lead", p.k), yStart: .value("Low", -p.s), yEnd: .value("High", p.s))
                        .foregroundStyle(Theme.swellBand.opacity(0.25))
                }
                ForEach(dots, id: \.lead) { e in
                    PointMark(x: .value("Lead", Double(e.lead)), y: .value("Tested", unit.fromMeters(1.2816 * e.rms)))
                        .foregroundStyle(Theme.harbor)
                        .symbolSize(28)
                    PointMark(x: .value("Lead", Double(e.lead)), y: .value("Tested", -unit.fromMeters(1.2816 * e.rms)))
                        .foregroundStyle(Theme.harbor)
                        .symbolSize(28)
                }
                RuleMark(y: .value("Zero", 0.0)).foregroundStyle(Theme.swell)
                if let horizon, horizon < maxLead {
                    RuleMark(x: .value("Weather ends", horizon))
                        .foregroundStyle(Theme.ink.opacity(0.35))
                        .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
                        .annotation(position: .top, alignment: .trailing) {
                            Text("weather forecast ends").font(.caption2).foregroundStyle(Theme.inkSecondary)
                        }
                }
            }
            .chartXScale(domain: 0...maxLead)
            .chartXAxis {
                AxisMarks(values: Array(stride(from: 0.0, through: maxLead, by: 48))) { v in
                    AxisGridLine().foregroundStyle(Theme.hairline)
                    AxisValueLabel { if let h = v.as(Double.self) { Text(h == 0 ? "now" : "\(Int(h / 24)) d") } }
                }
            }
            .chartYAxis { AxisMarks(position: .trailing, values: .automatic(desiredCount: 4)) }
            .frame(height: 170)
            HStack(spacing: 14) {
                LegendSwatch(color: Theme.swellBand.opacity(0.35), label: "80% range of this forecast", wide: true)
                HStack(spacing: 5) {
                    Circle().fill(Theme.harbor).frame(width: 6, height: 6)
                    Text("tested on the last month").font(.caption2).foregroundStyle(Theme.inkSecondary)
                }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Chart: the forecast's 80 percent range widens with lead time.")
    }
}

// MARK: - 6. Flood odds

private struct FloodChanceSection: View {
    let result: ForecastResult
    let unit: LengthUnit
    let tz: TimeZone
    let now: Date

    private var f: WaterLevelForecast { result.forecast }

    /// The highest high within the weather forecast (or the first week).
    private var peak: ForecastEvent? {
        let end = f.weatherHorizon ?? now + 7 * 86_400
        return f.events.filter { $0.kind == .high && $0.date > now && $0.date <= end }.max { $0.total < $1.total }
    }

    /// The level to show odds for: the lowest flood threshold, else MHHW.
    private var line: (level: Double, name: String)? {
        if let t = f.thresholds {
            if let v = t.minor { return (v, "minor flooding") }
            if let v = t.action { return (v, "action stage") }
            if let v = t.moderate { return (v, "moderate flooding") }
        }
        if let v = result.datums?.offset(of: .mhhw, relativeTo: f.datum) { return (v, "an average high tide (MHHW)") }
        return nil
    }

    var body: some View {
        if let peak {
            MethodSection(step: .odds, title: "From a forecast to a chance") {
                Text("With a forecast level μ and spread σ, the errors are close to normally distributed, so the chance of reaching any level L is the area of the bell curve above it:")
                Equation(tex: "P(η ≥ L) = 1 − Φ(z)\nz = \\frac{L − μ}{σ}", terms: [
                    ("z", "how many σ the flood line sits above the forecast μ"),
                    ("Φ", "the standard normal cumulative distribution"),
                ])
                BellCurve(mu: peak.total, sigma: peak.sigma, line: line, unit: unit)
                let p = line.map { 1 - normalCDF(($0.level - peak.total) / max(peak.sigma, 1e-6)) }
                Text("The highest tide in the forecast, \(Fmt.dayName(peak.date, in: tz, relativeTo: now).lowercasedIfDay) at \(Fmt.time(peak.date, in: tz)): μ = \(Fmt.length(peak.total, unit)), σ = \(Fmt.length(peak.sigma, unit, digits: unit == .feet ? 2 : 3)).")
                    + Text(LocalizedStringKey(line.flatMap { l in p.map { " Chance of reaching \(l.name) at \(Fmt.length(l.level, unit)): **\(Fmt.percent($0))**." } } ?? ""))
            }
        }
    }

    private func normalCDF(_ z: Double) -> Double { 0.5 * erfc(-z / 2.0.squareRoot()) }
}

private extension String {
    var lowercasedIfDay: String { self == "Today" || self == "Tomorrow" ? lowercased() : self }
}

private struct BellCurve: View {
    let mu: Double
    let sigma: Double
    let line: (level: Double, name: String)?
    let unit: LengthUnit

    private struct P: Identifiable {
        var id: Double { x }
        let x: Double
        let y: Double
    }

    var body: some View {
        let s = max(sigma, 0.01)
        let lo = min(mu - 3.5 * s, line.map { $0.level - 0.5 * s } ?? .infinity)
        let hi = max(mu + 3.5 * s, line.map { $0.level + 0.5 * s } ?? -.infinity)
        let pts = stride(from: lo, through: hi, by: (hi - lo) / 120).map { x in
            P(x: unit.fromMeters(x), y: exp(-0.5 * pow((x - mu) / s, 2)))
        }
        let level = line.map { unit.fromMeters($0.level) }
        let tail = level.map { L in pts.filter { $0.x >= L } } ?? []
        Chart {
            ForEach(pts) { p in
                AreaMark(x: .value("Level", p.x), yStart: .value("Base", 0.0), yEnd: .value("Density", p.y), series: .value("S", "all"))
                    .foregroundStyle(Theme.harbor.opacity(0.12))
                LineMark(x: .value("Level", p.x), y: .value("Density", p.y), series: .value("S", "line"))
                    .foregroundStyle(Theme.harbor)
            }
            ForEach(tail) { p in
                AreaMark(x: .value("Level", p.x), yStart: .value("Base", 0.0), yEnd: .value("Density", p.y), series: .value("S", "tail"))
                    .foregroundStyle(Theme.swellBand.opacity(0.55))
            }
            RuleMark(x: .value("μ", unit.fromMeters(mu)))
                .foregroundStyle(Theme.harbor.opacity(0.6))
                .annotation(position: .top) { Text("μ").font(.system(.caption, design: .serif).italic()).foregroundStyle(Theme.inkSecondary) }
            if let level, let line {
                RuleMark(x: .value("L", level))
                    .foregroundStyle(Theme.swellText)
                    .lineStyle(StrokeStyle(lineWidth: 1.5, dash: [4, 3]))
                    .annotation(position: .top, alignment: .trailing) {
                        Text(line.name.components(separatedBy: " (").first ?? line.name).font(.caption2).foregroundStyle(Theme.swellText)
                    }
            }
        }
        .chartYAxis(.hidden)
        .chartYScale(domain: 0...1.15)
        .chartXScale(domain: unit.fromMeters(lo)...unit.fromMeters(hi))
        .chartXAxisLabel("water level, \(unit.symbol)")
        .frame(height: 150)
        .accessibilityLabel("Bell curve of the forecast peak level, with the flood threshold marked.")
    }
}

// MARK: - 7. Track record

private struct TrackRecordSection: View {
    let model: SurgeModelDiagnostics
    let unit: LengthUnit

    var body: some View {
        MethodSection(step: .record, title: "Tested before it's trusted") {
            Text("Each time, before using the model, the app tests it: it fits on the first 70% of the month, then forecasts the last 30% every 3 hours as if live, and scores those forecasts against the gauge.")
            if let m = model.hindcast24hRMS, let p = model.persistence24hRMS {
                let rows: [(String, Double, Color)] = [
                    ("Tide table alone", model.residualRMS ?? 0, Theme.tideTable),
                    ("Today's anomaly held steady", p, Theme.inkSecondary),
                    ("This forecast", m, Theme.swell),
                ].filter { $0.1 > 0 }
                let scale = max(rows.map(\.1).max() ?? 1, 1e-6)
                VStack(alignment: .leading, spacing: 10) {
                    Text("Typical error a day ahead (RMS)").font(.footnote).foregroundStyle(Theme.inkSecondary)
                    ForEach(rows, id: \.0) { r in
                        VStack(alignment: .leading, spacing: 3) {
                            HStack {
                                Text(r.0).font(.footnote)
                                Spacer()
                                Text(Fmt.length(r.1, unit, digits: unit == .feet ? 2 : 3)).font(.footnote.monospacedDigit())
                            }
                            GeometryReader { geo in
                                Capsule().fill(r.2).frame(width: max(3, geo.size.width * r.1 / scale), height: 8)
                            }
                            .frame(height: 8)
                        }
                        .accessibilityElement(children: .combine)
                    }
                }
                if let skill = model.skillVsPersistence {
                    Equation(tex: "skill = 1 − \\frac{RMSE^2_{model}}{RMSE^2_{steady}} = " + String(format: "%.0f%%", skill * 100))
                    Text(skill > 0 ? "Positive skill: the forecast beats simply holding today's anomaly steady." : "No skill over holding today's anomaly steady at this station this month; the forecast leans on persistence accordingly.")
                }
            }
            if let r2 = model.rSquared {
                Text("The regression explains \(Fmt.percent(max(r2, 0))) of the hour-to-hour variance of the surge (R²) in the training month.")
            }
            Text("These tests use the weather as it happened, not as it was forecast, so real errors run somewhat higher, especially beyond a day.").font(.caption).foregroundStyle(Theme.inkSecondary)
        }
    }
}
