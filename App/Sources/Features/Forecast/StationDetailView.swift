import SwiftUI
import TideKit

/// A station: the reading now and what the water will do next, with method
/// and sources one tap away.
@MainActor
struct StationDetailView: View {
    @Environment(AppEnvironment.self) private var env
    @Environment(AppSettings.self) private var settings
    @State private var model: ForecastViewModel
    /// Debug: `-ForecastMethodOpen YES` opens "How this forecast works" once the forecast loads.
    @State private var showMethod = false
    /// Debug: `-WhyOpen YES` opens "What is moving the water" once its data loads.
    @State private var showWhy = false
    @State private var openedWhy = false

    init(station: Station) {
        _model = State(initialValue: ForecastViewModel(station: station))
    }

    private var station: Station { model.station }
    private var tz: TimeZone { station.timeZone }
    private var unit: LengthUnit { settings.unit }

    var body: some View {
        // One clock for the whole screen: the forecast is evaluated at the
        // current minute, not at when it was fetched.
        TimelineView(.everyMinute) { context in
            screen(now: context.date)
                .environment(\.forecastNow, context.date)
        }
    }

    private func screen(now: Date) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                header
                if let f = model.forecast {
                    content(f, now: now)
                } else if case .failed(let message) = model.phase {
                    ContentUnavailableView {
                        Label("Forecast unavailable", systemImage: "wifi.exclamationmark")
                    } description: {
                        Text(message)
                    } actions: {
                        Button("Try again") { Task { await reload() } }
                            .buttonStyle(.bordered)
                    }
                    .padding(.top, 40)
                } else {
                    LoadingHero()
                }
            }
            .padding(.bottom, 32)
        }
        .background(Theme.surface)
        .navigationTitle(station.name)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .principal) {
                // The caps header below names the station; keep the bar quiet.
                Text(station.name).font(.subheadline.weight(.semibold)).opacity(0)
                    .accessibilityHidden(true)
            }
            ToolbarItem(placement: .topBarTrailing) {
                HStack(spacing: 4) {
                    if model.phase == .loading && model.forecast != nil {
                        ProgressView().controlSize(.small)
                    }
                    Button {
                        settings.toggleFavorite(station)
                    } label: {
                        Image(systemName: settings.isFavorite(station) ? "star.fill" : "star")
                    }
                    .accessibilityLabel(settings.isFavorite(station) ? "Remove from favorites" : "Add to favorites")
                }
            }
        }
        .refreshable { await reload() }
        .navigationDestination(isPresented: $showMethod) {
            if let result = model.result { ForecastDetailsView(result: result, unit: unit, tz: tz) }
        }
        .onChange(of: model.result != nil) { _, loaded in
            #if DEBUG
            if loaded, UserDefaults.standard.bool(forKey: "ForecastMethodOpen") { showMethod = true }
            #endif
        }
        .navigationDestination(isPresented: $showWhy) {
            if let d = drivers(now) { WhyView(drivers: d, metric: unit != .feet, tz: tz, now: now) }
        }
        .task {
            guard TideDrivers.covers(station) else { return }
            while !Task.isCancelled {
                await env.drivers.refresh()
                #if DEBUG
                if UserDefaults.standard.bool(forKey: "WhyOpen"), drivers(Date()) != nil, !openedWhy { openedWhy = true; showWhy = true }
                #endif
                try? await Task.sleep(for: .seconds(30 * 60))
            }
        }
        .task(id: settings.forecastOptions) {
            await model.keepCurrent(env.forecasts, options: settings.forecastOptions)
        }
    }

    private func reload() async {
        if TideDrivers.covers(station) { await env.drivers.refresh() }
        await model.refresh(env.forecasts, options: settings.forecastOptions)
    }

    // MARK: Header

    private var header: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(station.name.uppercased())
                .font(.caption.weight(.semibold))
                .tracking(1.4)
                .foregroundStyle(Theme.inkSecondary)
            Text(subtitle)
                .font(.footnote)
                .foregroundStyle(Theme.inkSecondary)
            if model.refreshError != nil {
                Label("Couldn't update; showing the last forecast. Pull to retry.", systemImage: "wifi.exclamationmark")
                    .font(.caption)
                    .foregroundStyle(Theme.warning)
                    .padding(.top, 2)
            }
        }
        .padding(.horizontal, Theme.margin)
        .padding(.top, 4)
        .accessibilityElement(children: .combine)
    }

    private var subtitle: String {
        var parts: [String] = []
        if let r = station.region, !r.isEmpty { parts.append(r) }
        if let d = DelayedStation.following(station) {
            parts.append("\(d.gaugeName) gauge + \(d.delayMinutes) min")
        } else if station.source == .noaaCoops { parts.append("NOAA \(station.code)") } else { parts.append(DataSourceInfo.info(station.source).agency) }
        if let f = model.forecast { parts.append("Updated \(Fmt.smartTime(f.issued, in: tz))") }
        return parts.joined(separator: " · ")
    }

    // MARK: Content

    @ViewBuilder
    private func content(_ f: WaterLevelForecast, now: Date) -> some View {
        if !f.nearbyStorms.isEmpty || !f.alerts.isEmpty {
            callouts(f)
                .padding(.horizontal, Theme.margin)
                .padding(.top, 14)
        }

        hero(f, now: now)
            .padding(.horizontal, Theme.margin)
            .padding(.top, 18)

        TideLineChart(forecast: f, unit: unit, tz: tz, now: now)
            .padding(.top, 14)

        if let d = drivers(now), let i = d.index(at: now) {
            NavigationLink {
                WhyView(drivers: d, metric: unit != .feet, tz: tz, now: now)
            } label: {
                DriverPanel(drivers: d, index: i, metric: unit != .feet, tz: tz, now: now)
            }
            .buttonStyle(.plain)
            .padding(.top, 18)
        }

        VStack(alignment: .leading, spacing: 12) {
            SectionLabel("Next tides")
            NextTidesGrid(events: f.events.filter { $0.date > now }, unit: unit, tz: tz, now: now)
            SectionLabel("Highest this week").padding(.top, 10)
            HighestWaterSection(forecast: f, peak: model.peakEvent(after: now, within: 6.5 * 86_400), unit: unit, tz: tz)
        }
        .padding(.horizontal, Theme.margin)
        .padding(.top, Theme.sectionGap)

        if drivers(now) == nil, let point = model.components(at: now) {
            VStack(alignment: .leading, spacing: 12) {
                SectionLabel((model.anomaly(at: now) ?? point.surge) >= 0 ? "Why the water is high" : "Why the water is low")
                if let sentence = model.driverSentence(at: now) {
                    Text(sentence).font(.subheadline).foregroundStyle(Theme.ink)
                }
                DriverBars(point: point, unit: unit)
            }
            .padding(.horizontal, Theme.margin)
            .padding(.top, Theme.sectionGap)
        }

        VStack(spacing: 0) {
            Hairline()
            NavigationLink { AllTidesView(forecast: f, unit: unit, tz: tz) } label: { LinkRow(title: "All tides") }
            Hairline()
            NavigationLink {
                ScrollView { TideCalendarView(forecast: f, unit: unit, tz: tz).padding(Theme.margin) }
                    .background(Theme.surface)
                    .navigationTitle("Tide calendar")
                    .navigationBarTitleDisplayMode(.inline)
            } label: { LinkRow(title: "Tide calendar") }
            Hairline()
            if SFBay.contains(station) {
                Button { env.router.showBay(code: station.code) } label: { LinkRow(title: "San Francisco Bay map", detail: bayText) }
                    .accessibilityHint("Shows the bay's tides on the map")
                Hairline()
            }
            if let result = model.result {
                NavigationLink { ForecastDetailsView(result: result, unit: unit, tz: tz) } label: {
                    LinkRow(title: "How this forecast works", detail: confidenceText(f))
                }
                Hairline()
            }
        }
        .buttonStyle(.plain)
        .padding(.horizontal, Theme.margin)
        .padding(.top, Theme.sectionGap)

        VStack(alignment: .leading, spacing: 4) {
            Text(sourceLine)
            Text("Guidance only. Not for navigation.")
        }
        .font(.caption)
        .foregroundStyle(Theme.inkSecondary)
        .padding(.horizontal, Theme.margin)
        .padding(.top, 24)
    }

    // MARK: Pieces

    /// The measured causes, where the station has them; else the on-device explanation stands in.
    private func drivers(_ now: Date) -> TideDrivers? { env.drivers.current(for: station, at: now) }

    private var bayText: String {
        guard station.code != SFBay.referenceCode, let lag = env.bay.highLag(code: station.code) else { return "Watch the tide move through the bay." }
        return "High water here comes \(Fmt.lagSpoken(lag)) than at San Francisco."
    }

    @ViewBuilder
    private func callouts(_ f: WaterLevelForecast) -> some View {
        VStack(spacing: 10) {
            ForEach(f.nearbyStorms) { s in
                RiskCallout(title: "\(s.classification) \(s.name) nearby",
                            message: "Statistical surge forecasts are unreliable in tropical cyclones. Follow NHC and local NWS forecasts.",
                            systemImage: "hurricane",
                            tint: Theme.alert, wash: Theme.alertWash)
            }
            ForEach(f.alerts) { a in
                RiskCallout(title: a.event, message: a.headline, systemImage: "exclamationmark.triangle.fill",
                            tint: Theme.alert, wash: Theme.alertWash)
            }
        }
    }

    private func hero(_ f: WaterLevelForecast, now: Date) -> some View {
        let rising = model.trendRising(at: now)
        return VStack(alignment: .leading, spacing: 10) {
            if let r = model.reading(at: now) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(number(r.value))
                        .font(.reading(92))
                        .tracking(-2)
                        .monospacedDigit()
                        .contentTransition(.numericText())
                        .minimumScaleFactor(0.6)
                    Text(unit.symbol).font(.title2.weight(.light)).foregroundStyle(Theme.inkSecondary)
                }
                .accessibilityElement(children: .combine)
                .accessibilityLabel("\(Fmt.length(r.value, unit)) \(r.observed ? "observed" : "predicted")")

                if let next = model.nextEvents(after: now).first {
                    HStack(spacing: 8) {
                        if let rising { TrendArrow(rising: rising) }
                        (Text("\(rising.map { $0 ? "Rising · " : "Falling · " } ?? "Next ")\(Phrase.eventName(next.kind).lowercased()) ")
                            + Text(Fmt.length(next.total, unit)).fontWeight(.semibold)
                            + Text(" at \(Fmt.smartTime(next.date, in: tz, relativeTo: now))"))
                            .font(.callout)
                    }
                }
                if !r.observed {
                    Text("Predicted: no live observations at this station.")
                        .font(.footnote).foregroundStyle(Theme.inkSecondary)
                }
            }
            if drivers(now) == nil, let a = model.anomaly(at: now) {
                Chip(text: Phrase.anomaly(a, unit), style: a >= 0.03 ? .swell : (a <= -0.03 ? .harbor : .neutral))
            }
        }
    }

    private func number(_ meters: Double) -> String {
        String(format: unit == .feet ? "%.1f" : "%.2f", unit.fromMeters(meters))
    }

    private func confidenceText(_ f: WaterLevelForecast) -> String {
        if let feed = f.surgeFeed, let rms = feed.verifiedRMSE(nearLead: 24) {
            let days = feed.verifiedDays.map { " over the last \($0) days" } ?? ""
            return "The Golden Gate model's forecast was within ±\(Fmt.length(rms * 1.2816, unit)) a day ahead\(days), 8 times in 10."
        }
        if let rms = f.model.hindcast24hRMS {
            return "In recent tests this station's forecast was within ±\(Fmt.length(rms * 1.2816, unit)) a day ahead, 8 times in 10."
        }
        switch f.method {
        case .calibrated: return "Not enough recent data to measure this station's accuracy yet."
        case .uncalibrated: return "No recent observations here, so this forecast is less certain than usual."
        case .persistenceOnly: return "Weather data is unavailable, so the forecast carries today's level forward."
        }
    }

    private var sourceLine: String {
        guard let r = model.result else { return DataSourceInfo.info(station.source).agency }
        let names = Set(r.sources.filter(\.ok).map(\.source)).map { id -> String in
            switch id {
            case .noaaCoops: return "NOAA"
            case .nwsAlerts, .nwps, .nhc: return "NWS"
            case .openMeteo: return "Open-Meteo"
            case .dfoIWLS: return "Fisheries and Oceans Canada"
            case .ukAdmiralty: return "UK Hydrographic Office"
            case .surgeFeed: return "Golden Gate model"
            }
        }
        return Array(Set(names)).sorted().joined(separator: " · ")
    }
}

/// Quiet placeholder while the first forecast builds.
private struct LoadingHero: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            RoundedRectangle(cornerRadius: 8).fill(Theme.neutralWash).frame(width: 120, height: 64)
            RoundedRectangle(cornerRadius: 6).fill(Theme.neutralWash).frame(width: 220, height: 16)
            RoundedRectangle(cornerRadius: 12).fill(Theme.neutralWash).frame(height: 200)
            HStack(spacing: 8) {
                ProgressView().controlSize(.small)
                Text("Reading the tide, the weather and the latest observations…")
                    .font(.footnote)
                    .foregroundStyle(Theme.inkSecondary)
            }
        }
        .padding(.horizontal, Theme.margin)
        .padding(.top, 24)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("Loading forecast")
    }
}

/// A full-width row that opens something.
private struct LinkRow: View {
    let title: String
    var detail: String?

    var body: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.body).foregroundStyle(Theme.ink)
                if let detail {
                    Text(detail).font(.footnote).foregroundStyle(Theme.inkSecondary)
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 0)
            Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(Theme.inkSecondary).accessibilityHidden(true)
        }
        .padding(.vertical, 10)
        .frame(minHeight: 50)
        .contentShape(Rectangle())
    }
}
