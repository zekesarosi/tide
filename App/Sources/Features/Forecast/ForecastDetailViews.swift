import SwiftUI
import TideKit

// MARK: - Next tides

/// Four columns of upcoming highs and lows between hairlines.
struct NextTidesGrid: View {
    let events: [ForecastEvent]
    let unit: LengthUnit
    let tz: TimeZone
    let now: Date

    var body: some View {
        VStack(spacing: 0) {
            Hairline()
            HStack(alignment: .top, spacing: 0) {
                ForEach(Array(events.prefix(4).enumerated()), id: \.element.id) { index, e in
                    HStack(spacing: 0) {
                        if index > 0 { Rectangle().fill(Theme.hairline).frame(width: 1) }
                        VStack(alignment: .leading, spacing: 3) {
                            Text(label(e)).font(.caption).foregroundStyle(Theme.inkSecondary)
                            Text(Fmt.time(e.date, in: tz)).font(.subheadline.weight(.semibold))
                            Text(Fmt.length(e.total, unit)).font(.rowValue).monospacedDigit()
                        }
                        .padding(.leading, index > 0 ? 10 : 0)
                        .padding(.vertical, 12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .accessibilityElement(children: .combine)
                }
            }
            .fixedSize(horizontal: false, vertical: true)
            Hairline()
        }
    }

    private func label(_ e: ForecastEvent) -> String {
        var cal = Calendar.current
        cal.timeZone = tz
        let name = Phrase.eventName(e.kind)
        return cal.isDate(e.date, inSameDayAs: now) ? name : "\(name) · \(e.date.formatted(Date.FormatStyle(timeZone: tz).weekday(.abbreviated)))"
    }
}

// MARK: - Highest water

/// "Highest water X on Saturday at 6:27 AM."
struct HighestWaterSection: View {
    let forecast: WaterLevelForecast
    let peak: ForecastEvent?
    let unit: LengthUnit
    let tz: TimeZone
    @Environment(\.forecastNow) private var forecastNow
    private var now: Date { forecastNow ?? Date() }

    var body: some View {
        if let peak {
            (Text("Highest water ") + Text(Fmt.length(peak.total, unit)).fontWeight(.semibold)
                + Text(" \(Fmt.dayName(peak.date, in: tz, relativeTo: now).lowercasedIfToday) at \(Fmt.time(peak.date, in: tz))")
                + Text(", likely \(Fmt.length(peak.lower80, unit))–\(Fmt.length(peak.upper80, unit)).")
                + Text(forecast.weatherHorizon.map { peak.date > $0 } == true ? " Long-range outlook: tide table plus typical surge." : ""))
                .font(.body)
        }
    }
}

private extension String {
    /// "Today" reads better lower-cased mid-sentence.
    var lowercasedIfToday: String { self == "Today" || self == "Tomorrow" ? lowercased() : "on \(self)" }
}

// MARK: - Why the water is high

/// Diverging bars: what pushes the water above or below the tide table.
struct DriverBars: View {
    let point: SurgeForecastPoint
    let unit: LengthUnit

    private struct Row: Identifiable {
        var id: String { label }
        let label: String
        let value: Double
    }

    private var rows: [Row] {
        var out = [
            Row(label: "Background sea level", value: point.offsetComponent),
            Row(label: "Recent trend", value: point.persistenceComponent),
            Row(label: "Tide–surge interaction", value: point.tideInteractionComponent),
            Row(label: "Wind", value: point.windComponent),
            Row(label: "Air pressure", value: point.pressureComponent),
        ]
        let modelSum = out.reduce(0) { $0 + $1.value }
        if (point.feedWeight ?? 0) > 0.05 {
            // The rows above explain the on-device model; the Golden Gate model's surge differs by this.
            out.append(Row(label: "Golden Gate model adjustment", value: point.surge - modelSum))
        } else if point.officialWeight > 0.05 {
            out.append(Row(label: "NWS forecast adjustment", value: point.surge - modelSum))
        }
        return out.filter { abs($0.value) >= 0.005 }
    }

    var body: some View {
        let scale = max(rows.map { abs($0.value) }.max() ?? 0.1, 0.1)
        VStack(spacing: 10) {
            ForEach(rows) { r in
                HStack(spacing: 10) {
                    Text(r.label).font(.subheadline).frame(maxWidth: .infinity, alignment: .leading)
                    DivergingBar(fraction: r.value / scale, color: r.value >= 0 ? Theme.swellDot : Theme.harbor)
                        .frame(width: 120, height: 14)
                    Text(Fmt.length(r.value, unit, signed: true))
                        .font(.subheadline.monospacedDigit())
                        .frame(width: 72, alignment: .trailing)
                }
                .accessibilityElement(children: .combine)
            }
            Hairline()
            HStack {
                Text(point.surge >= 0 ? "Above the tide table" : "Below the tide table").font(.subheadline.weight(.semibold))
                Spacer()
                Text(Fmt.length(point.surge, unit, signed: true)).font(.subheadline.weight(.semibold).monospacedDigit())
            }
        }
    }
}

private struct DivergingBar: View {
    let fraction: Double
    let color: Color

    var body: some View {
        GeometryReader { geo in
            let half = geo.size.width / 2
            let len = half * min(abs(fraction), 1)
            ZStack(alignment: .leading) {
                Rectangle().fill(Theme.hairline).frame(width: 1, height: geo.size.height).offset(x: half)
                Capsule().fill(color)
                    .frame(width: max(len, 2), height: 6)
                    .offset(x: fraction >= 0 ? half : half - len)
            }
        }
        .accessibilityHidden(true)
    }
}

// MARK: - All tides

struct AllTidesView: View {
    let forecast: WaterLevelForecast
    let unit: LengthUnit
    let tz: TimeZone
    @Environment(\.forecastNow) private var forecastNow
    private var now: Date { forecastNow ?? Date() }

    /// Measured highs and lows of the last two days, then the forecast ones.
    private var days: [(day: Date, title: String, recorded: [RecordedTide], events: [ForecastEvent])] {
        var cal = Calendar.current
        cal.timeZone = tz
        let past = Dictionary(grouping: forecast.recordedTides) { cal.startOfDay(for: $0.table.date) }
        let groups = Dictionary(grouping: forecast.events) { cal.startOfDay(for: $0.date) }
        return Set(past.keys).union(groups.keys).sorted().map { key in
            let title = Fmt.dayName(key, in: tz, relativeTo: now) + ", "
                + key.formatted(Date.FormatStyle(timeZone: tz).month(.abbreviated).day())
            return (key, title, past[key] ?? [], (groups[key] ?? []).sorted { $0.date < $1.date })
        }
    }

    private var rangeScale: TideRangeScale { TideRangeScale(forecast) }

    var body: some View {
        let days = days
        ScrollViewReader { proxy in
            List {
                ForEach(days, id: \.day) { group in
                    Section(group.title) {
                        ForEach(group.recorded) { r in
                            RecordedTideRow(tide: r, unit: unit, tz: tz).id(r.id)
                        }
                        ForEach(group.events) { e in
                            HStack(spacing: 12) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("\(Phrase.eventName(e.kind)) \(Fmt.time(e.date, in: tz))").font(.body.weight(.semibold))
                                    Text("Tide table \(Fmt.length(e.astronomical, unit)) · \(Fmt.length(e.surge, unit, signed: true))")
                                        .font(.caption).foregroundStyle(Theme.inkSecondary)
                                }
                                Spacer()
                                VStack(alignment: .trailing, spacing: 2) {
                                    Text(Fmt.length(e.total, unit)).font(.rowValue).monospacedDigit()
                                    TideRangeBar(event: e, scale: rangeScale, unit: unit)
                                }
                            }
                            .accessibilityElement(children: .combine)
                            .id(e.id)
                        }
                    }
                }
            }
            .listStyle(.insetGrouped)
            .scrollContentBackground(.hidden)
            .background(Theme.mist)
            .navigationTitle("Tides")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { TideRangeLegendButton(scale: rangeScale, unit: unit) }
            .onAppear {
                // Open at today; the measured tides of the days before are a scroll up.
                // The day before's last row goes under the navigation bar, leaving
                // today's header as the first thing in view.
                var cal = Calendar.current
                cal.timeZone = tz
                let today = cal.startOfDay(for: now)
                guard let i = days.firstIndex(where: { $0.day >= today }), i > 0,
                      let last = days[i - 1].events.last?.id ?? days[i - 1].recorded.last?.id else { return }
                proxy.scrollTo(last, anchor: .top)
            }
        }
    }
}

/// A past high or low as measured: when it peaked, how high, and how far
/// it ran from the tide table (the recorded surge).
private struct RecordedTideRow: View {
    let tide: RecordedTide
    let unit: LengthUnit
    let tz: TimeZone

    var body: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text("\(Phrase.eventName(tide.kind)) \(Fmt.time(tide.observed.date, in: tz))").font(.body.weight(.semibold))
                (Text("Tide table \(Fmt.length(tide.table.height, unit)) · ")
                    + Text(Fmt.length(tide.surge, unit, signed: true)).foregroundStyle(Theme.harbor).fontWeight(.semibold)
                    + Text(" measured"))
                    .font(.caption).foregroundStyle(Theme.inkSecondary)
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 2) {
                Text(Fmt.length(tide.observed.height, unit)).font(.rowValue).monospacedDigit()
                    .foregroundStyle(Theme.harbor)
                Text("Observed").font(.caption2).foregroundStyle(Theme.harbor)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(Phrase.eventName(tide.kind)) \(Fmt.time(tide.observed.date, in: tz)), observed \(Fmt.length(tide.observed.height, unit)), "
            + "\(Fmt.length(tide.surge, unit, signed: true)) versus the tide table's \(Fmt.length(tide.table.height, unit))")
    }
}

// MARK: - Model details (the method itself is in ForecastMethodView)

struct ModelDiagnosticsView: View {
    let forecast: WaterLevelForecast
    let unit: LengthUnit

    var body: some View {
        let d = forecast.model
        VStack(alignment: .leading, spacing: 10) {
            if let feed = forecast.surgeFeed {
                Label("Golden Gate model, driven by \(feed.forcingName)", systemImage: "checkmark.seal")
                    .font(.subheadline)
                    .foregroundStyle(Theme.ink)
                Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 6) {
                    item("Issued", feed.issued.formatted(date: .abbreviated, time: .shortened))
                    ForEach(Array(zip(feed.verifiedLeads, feed.verifiedRMSE)), id: \.0) { lead, rms in
                        item(lead < 24 ? "\(lead) h error" : "\(lead / 24)-day error",
                             Fmt.length(rms, unit) + (feed.verifiedDays.map { ", last \($0) days" } ?? ""))
                    }
                    item("Used until", feed.end.formatted(date: .abbreviated, time: .shortened))
                }
                Text("On-device model (used after that, and if the Golden Gate model is unavailable):")
                    .font(.footnote)
                    .foregroundStyle(Theme.inkSecondary)
            }
            Label(methodDescription, systemImage: d.calibrated ? "checkmark.seal" : "exclamationmark.triangle")
                .font(.subheadline)
                .foregroundStyle(d.calibrated ? Theme.ink : Theme.warning)
            Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 6) {
                if let m = d.hindcast24hRMS, let p = d.persistence24hRMS {
                    item("24 h error (out of sample)", "\(Fmt.length(m, unit)) vs \(Fmt.length(p, unit)) persistence")
                }
                if let r2 = d.rSquared { item("Variance explained", Fmt.percent(max(r2, 0))) }
                if let ib = d.inverseBarometerCmPerHPa { item("Pressure response", String(format: "%.2f cm per hPa (theory −0.99)", ib)) }
                if let dir = d.dominantWindDirection { item("Wind raising water most", "from \(Fmt.compass(dir)) (\(Int(dir))°)") }
                if d.persistenceEFoldingHours.isFinite && d.persistenceEFoldingHours > 0 {
                    item("Anomaly memory", String(format: "%.0f h", d.persistenceEFoldingHours))
                }
                if d.modelWeight < 1 { item("Weight on regression", Fmt.percent(d.modelWeight)) }
                if let s = d.trainingStart, let e = d.trainingEnd {
                    item("Calibrated on", "\(s.formatted(date: .abbreviated, time: .omitted)) – \(e.formatted(date: .abbreviated, time: .omitted))")
                }
            }
        }
    }

    private var methodDescription: String {
        switch forecast.method {
        case .calibrated: return "Calibrated to this station" + (forecast.model.usesTideInteraction ? ", with tide interaction" : "")
        case .uncalibrated: return "Uncalibrated: no recent observations"
        case .persistenceOnly: return "Persistence only: no weather data"
        }
    }

    private func item(_ label: String, _ value: String) -> some View {
        GridRow {
            Text(label).font(.footnote).foregroundStyle(Theme.inkSecondary)
            Text(value).font(.footnote)
        }
    }
}

struct SourcesView: View {
    let result: ForecastResult?
    let notes: [String]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(notes, id: \.self) { n in
                Label(n, systemImage: "info.circle").font(.footnote).foregroundStyle(Theme.ink)
            }
            if let result {
                ForEach(result.sources) { s in
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: s.ok ? "checkmark.circle" : "exclamationmark.circle")
                            .foregroundStyle(s.ok ? Theme.harbor : Theme.alert)
                        VStack(alignment: .leading, spacing: 1) {
                            Text("\(DataSourceInfo.info(s.source).name), \(s.component)").font(.footnote)
                            if let m = s.message { Text(m).font(.caption2).foregroundStyle(Theme.inkSecondary) }
                        }
                    }
                    .accessibilityElement(children: .combine)
                }
                let used = Set(result.sources.filter(\.ok).map(\.source))
                ForEach(DataSourceInfo.all.filter { used.contains($0.id) }) { info in
                    Text(info.attribution).font(.caption2).foregroundStyle(Theme.inkSecondary)
                }
            }
        }
    }
}
