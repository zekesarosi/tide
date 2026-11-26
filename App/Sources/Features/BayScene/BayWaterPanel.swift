import SwiftUI
import TideKit

/// The bay's water on the map: the panel that replaces the bay panel once the
/// 3D water is on screen (`BayWaterLayer`). Colour mode and legend, the clock
/// and its transport, and a card for whatever was tapped: a point on the
/// water (the probe) or one of the bay's tide stations.
struct BayWaterPanel: View {
    @Bindable var model: BaySceneModel
    let analysis: BayAnalysis?
    /// Live forecast status line, when it's loading or failed.
    let liveStatus: String?
    @Binding var selected: String
    @Binding var showsStation: Bool

    @Environment(AppSettings.self) private var settings
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        VStack(spacing: 10) {
            if let p = model.probe {
                BayProbeCard(model: model, probe: p, unit: settings.unit) {
                    withAnimation(reduceMotion ? nil : .snappy) { model.probe = nil }
                }
                .transition(.move(edge: .bottom).combined(with: .opacity))
            } else if showsStation, let a = analysis?.station(code: selected), let analysis {
                BaySceneStationCard(model: model, station: a, analysis: analysis, unit: settings.unit) {
                    withAnimation(reduceMotion ? nil : .snappy) { showsStation = false }
                }
                .transition(.move(edge: .bottom).combined(with: .opacity))
            }
            VStack(alignment: .leading, spacing: 12) {
                BaySceneClock(model: model, liveStatus: liveStatus)
                legend
                transport
            }
            .padding(14)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
        }
    }

    private var legend: some View {
        VStack(spacing: 6) {
            HStack(spacing: 8) {
                Picker("Colour", selection: $model.colourMode) {
                    Text("Speed").tag(BaySceneModel.ColourMode.speed)
                    Text("Level").tag(BaySceneModel.ColourMode.level)
                    Text("Depth").tag(BaySceneModel.ColourMode.depth)
                }
                .pickerStyle(.segmented)
                .frame(width: 168)
                VStack(spacing: 3) {
                    LinearGradient(colors: model.colourMode == .level ? Self.levelColours : model.colourMode == .speed ? Self.speedColours : Self.depthColours,
                                   startPoint: .leading, endPoint: .trailing)
                        .frame(height: 6)
                        .clipShape(Capsule())
                    HStack {
                        if model.colourMode == .level {
                            Text(Fmt.length(-Double(BaySceneRenderer.levelScale), settings.unit, signed: true))
                            Spacer()
                            Text("MSL")
                            Spacer()
                            Text(Fmt.length(Double(BaySceneRenderer.levelScale), settings.unit, signed: true))
                        } else if model.colourMode == .depth {
                            Text(Fmt.length(0, settings.unit, digits: 0))
                            Spacer()
                            Text(Fmt.length(20, settings.unit, digits: 0))
                            Spacer()
                            Text(Fmt.length(100, settings.unit, digits: 0) + " deep")
                        } else {
                            Text("0 kn")
                            Spacer()
                            Text(String(format: "%.1f kn", Double(BaySceneRenderer.speedScale) * Self.knots / 2))
                            Spacer()
                            Text(String(format: "%.0f+ kn", Double(BaySceneRenderer.speedScale) * Self.knots))
                        }
                    }
                    .font(.caption2).monospacedDigit()
                    .foregroundStyle(.secondary)
                }
            }
            .accessibilityElement(children: .contain)
            if model.showsFlow {
                BayFlowLegend(overlay: model.overlay)
            }
        }
    }

    static let knots = 1.943_844
    static let levelColours = [Color(red: 0.42, green: 0.70, blue: 0.95), Color(red: 0.16, green: 0.42, blue: 0.72),
                               Color(red: 0.10, green: 0.25, blue: 0.34),
                               Color(red: 0.92, green: 0.56, blue: 0.30), Color(red: 1, green: 0.86, blue: 0.66)]
    /// Matches `bathyColour` at 0, 8, 20, 50 and 110 m, spaced by depth up to ~100 m.
    static let depthColours = [Color(red: 0.58, green: 0.55, blue: 0.42), Color(red: 0.30, green: 0.50, blue: 0.47),
                               Color(red: 0.13, green: 0.36, blue: 0.50), Color(red: 0.06, green: 0.17, blue: 0.36),
                               Color(red: 0.05, green: 0.06, blue: 0.20)]
    static let speedColours = [Color(red: 0.09, green: 0.24, blue: 0.34), Color(red: 0.14, green: 0.45, blue: 0.66),
                               Color(red: 0.44, green: 0.75, blue: 0.86), Color(red: 1, green: 0.86, blue: 0.55)]

    private var transport: some View {
        HStack(spacing: 10) {
            Button {
                model.playing.toggle()
            } label: {
                Image(systemName: model.playing ? "pause.fill" : "play.fill")
                    .font(.title3)
                    .frame(width: 44, height: 44)
            }
            .accessibilityLabel(model.playing ? "Pause" : "Play")
            BaySceneScrubber(model: model)
            Menu {
                Picker("Speed", selection: $model.rate) {
                    ForEach(BaySceneModel.rates, id: \.0) { r in
                        Text(r.1).tag(r.0)
                    }
                }
            } label: {
                Text(model.rateLabel)
                    .font(.caption.weight(.semibold)).monospacedDigit()
                    .padding(.horizontal, 10).frame(height: 32)
                    .background(Color.primary.opacity(0.08), in: Capsule())
            }
            .accessibilityLabel("Playback speed, \(model.rateLabel)")
            Button("Now") { model.jumpToNow() }
                .font(.caption.weight(.semibold))
                .padding(.horizontal, 10).frame(height: 32)
                .background(Color.primary.opacity(0.08), in: Capsule())
                .buttonStyle(.plain)
                .accessibilityLabel("Jump to now")
        }
    }
}

/// The water's options, for the map's toolbar while the water is on screen.
struct BayWaterMenu: View {
    @Bindable var model: BaySceneModel
    @State private var showingInfo = false

    var body: some View {
        Menu {
            Picker("Colour", selection: $model.colourMode) {
                ForEach(BaySceneModel.ColourMode.allCases) { Text($0.title).tag($0) }
            }
            Picker("Currents", selection: $model.surfaceCurrents) {
                Text("Surface currents").tag(true)
                Text("Depth-averaged currents").tag(false)
            }
            Toggle("Moving water", systemImage: "wind", isOn: $model.showsFlow)
            Picker("Relief", selection: $model.relief) {
                ForEach(BaySceneModel.Relief.allCases) { Text($0.title).tag($0) }
            }
            Button("About this model", systemImage: "info.circle") { showingInfo = true }
        } label: {
            Label("Water options", systemImage: "slider.horizontal.3")
        }
        .sheet(isPresented: $showingInfo) { BaySceneInfoSheet().presentationDetents([.medium, .large]) }
    }
}

// MARK: - Views that follow the clock or the camera
//
// The renderer moves the clock every frame and publishes `model.time` about
// 15 times a second, and the overlay ~30 times a second. Only these small
// views read them, so the rest of the screen (and its menus) stays put.

extension BaySceneModel {
    static let zone = TimeZone(identifier: "America/Los_Angeles") ?? .current

    var timeTitle: String {
        var style = Date.FormatStyle.dateTime.weekday(.abbreviated).day().month(.abbreviated).hour().minute()
        style.timeZone = Self.zone
        return time.formatted(style)
    }
}

struct BaySceneClock: View {
    let model: BaySceneModel
    let liveStatus: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text("SAN FRANCISCO BAY")
                .font(.caption.weight(.semibold)).tracking(1.2)
                .foregroundStyle(.secondary)
            Text(model.timeTitle)
                .font(.title3.weight(.light)).monospacedDigit()
            HStack(spacing: 5) {
                Circle()
                    .fill(model.isLive(at: model.time) ? Theme.swell : Color.white.opacity(0.4))
                    .frame(width: 6, height: 6)
                Text(sourceLine)
                    .lineLimit(1).minimumScaleFactor(0.8)
            }
            .font(.footnote).foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .combine)
    }

    private var sourceLine: String {
        if let r = model.residual {
            if model.isLive(at: model.time) {
                // Cycles are named by their UTC hour (03/09/15/21Z). Format it
                // directly: locale date styles would give a 12-hour "09" for 21Z.
                var utc = Calendar(identifier: .gregorian)
                utc.timeZone = TimeZone(identifier: "UTC") ?? .gmt
                let hour = utc.component(.hour, from: r.cycle)
                return "Live forecast (SFBOFS \(String(format: "%02d", hour))Z run)"
            }
            // Scrubbed past (or before) the forecast: say where it ends, as a
            // clock time, since "in 2 days" reads oddly from a scrubbed instant.
            var style = Date.FormatStyle.dateTime.weekday(.abbreviated).hour().minute()
            style.timeZone = BaySceneModel.zone
            let after = model.time > r.end
            let edge = (after ? r.end : r.start).formatted(style)
            if model.liveWeight(at: model.time) > 0 {
                return after ? "Live forecast ended \(edge) · fading out" : "Live forecast starts \(edge) · fading in"
            }
            return after ? "Tide only · live forecast ended \(edge)" : "Tide only · live forecast starts \(edge)"
        }
        return "Tide only (harmonic model)"
    }
}

private struct BaySceneScrubber: View {
    @Bindable var model: BaySceneModel

    var body: some View {
        Slider(value: $model.offset, in: -BaySceneModel.window / 3_600...BaySceneModel.window / 3_600) { editing in
            if editing { model.playing = false }
        }
        .tint(Theme.swell)
        .accessibilityLabel("Time")
        .accessibilityValue(model.timeTitle)
    }
}

private struct BayFlowLegend: View {
    let overlay: BaySceneOverlay

    var body: some View {
        HStack(spacing: 6) {
            LinearGradient(colors: [Color(red: 0.55, green: 0.78, blue: 0.92).opacity(0.5), .white, Color(red: 1, green: 0.84, blue: 0.5)],
                           startPoint: .leading, endPoint: .trailing)
                .frame(width: 34, height: 3)
                .clipShape(Capsule())
            Text("Drift trails: 0 → \(String(format: "%.0f", Double(BaySceneRenderer.speedScale) * BayWaterPanel.knots)) kn · 1 s shows \(driftText) of flow")
                .lineLimit(1).minimumScaleFactor(0.75)
            Spacer(minLength: 0)
        }
        .font(.caption2).monospacedDigit()
        .foregroundStyle(.secondary)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Moving trails follow the current, brighter and warmer where it's faster; slack water has fewer. Each second shows \(driftText) of drift.")
    }

    private var driftText: String {
        let s = overlay.driftFactor
        if s < 90 { return "\(Int(s.rounded())) s" }
        if s < 5_400 { return "\(Int((s / 60).rounded())) min" }
        return String(format: "%.1f h", s / 3_600)
    }
}

// MARK: - Probe

private struct BayProbeCard: View {
    let model: BaySceneModel
    let probe: BayProbe
    let unit: LengthUnit
    let close: () -> Void

    var body: some View {
        let t = model.time
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                Text(coordinate).font(.subheadline.weight(.semibold)).monospacedDigit()
                Spacer()
                Button(action: close) {
                    Image(systemName: "xmark.circle.fill").font(.title3).foregroundStyle(.secondary)
                }
                .accessibilityLabel("Close reading")
            }
            switch probe.place {
            case .water:
                if let h = model.waterLevel(probe, at: t) {
                    let rising = (model.waterLevel(probe, at: t + 300) ?? h) > h
                    HStack(alignment: .lastTextBaseline, spacing: 10) {
                        Text(Fmt.length(h, unit))
                            .font(Font.cardValue).monospacedDigit()
                        Label(rising ? "Rising" : "Falling", systemImage: rising ? "arrow.up.right" : "arrow.down.right")
                            .font(.subheadline).foregroundStyle(rising ? Theme.swell : Theme.harbor)
                        Spacer()
                        VStack(alignment: .trailing, spacing: 2) {
                            ForEach(probe.nextEvents(after: t), id: \.date) { e in
                                Text("\(e.kind == .high ? "High" : "Low") \(Self.clock(e.date)) · \(Fmt.length(e.height, unit))")
                                    .font(.caption).monospacedDigit().foregroundStyle(.secondary)
                            }
                        }
                    }
                }
                if let c = model.current(probe, at: t) {
                    currentLine(c)
                }
                if probe.predictor != nil {
                    BayProbeCurve(probe: probe, time: t)
                        .frame(height: 50)
                }
                Text(caption(at: t))
                    .font(.caption2).foregroundStyle(.secondary)
            case .land:
                Text("That's land. Tap the water to read the tide and current there.")
                    .font(.subheadline).foregroundStyle(.secondary)
            case .outside:
                Text("That's the open Pacific, past the edge of this bay model.")
                    .font(.subheadline).foregroundStyle(.secondary)
            }
        }
        .padding(14)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
    }

    @ViewBuilder
    private func currentLine(_ c: (east: Double, north: Double)) -> some View {
        let speed = (c.east * c.east + c.north * c.north).squareRoot()
        let kn = speed * BayWaterPanel.knots
        let toward = (atan2(c.east, c.north) * 180 / .pi + 360).truncatingRemainder(dividingBy: 360)
        HStack(spacing: 8) {
            Image(systemName: "location.north.fill")
                .rotationEffect(.degrees(toward))
                .foregroundStyle(Theme.harbor)
                .opacity(kn < 0.1 ? 0.3 : 1)
            if kn < 0.1 {
                Text("Slack water").font(.subheadline.weight(.semibold))
            } else {
                Text(String(format: "%.1f kn", kn)).font(.subheadline.weight(.semibold)).monospacedDigit()
                Text("toward \(Fmt.compass(toward)) (\(String(format: "%03.0f", toward))°)")
                    .font(.subheadline).foregroundStyle(.secondary)
            }
            Spacer()
            Text(model.surfaceCurrents ? "surface" : "depth-averaged")
                .font(.caption).foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .combine)
    }

    private func caption(at t: Date) -> String {
        if model.isLive(at: t) { return "Height above MLLW (chart datum, approximate), with NOAA's live forecast." }
        if model.liveWeight(at: t) > 0 {
            return "Height above MLLW (chart datum, approximate). Past the live forecast: its surge is faded out over a day or so."
        }
        return "Height above MLLW (chart datum, approximate). Tide only; weather and river flow not included."
    }

    static func clock(_ d: Date) -> String {
        var style = Date.FormatStyle.dateTime.hour().minute()
        style.timeZone = BaySceneModel.zone
        return d.formatted(style)
    }

    private var coordinate: String {
        String(format: "%.4f° N  %.4f° W", probe.latitude, abs(probe.longitude))
    }
}

/// ±12 hours of the level at the probe (above MLLW, live layer included,
/// like the reading above it), with the scene's instant in the middle.
private struct BayProbeCurve: View {
    let probe: BayProbe
    let time: Date

    var body: some View {
        Canvas { ctx, size in
            let n = 96
            let values = (0...n).map { probe.level(at: time + (Double($0) / Double(n) - 0.5) * 24 * 3_600) ?? 0 }
            let lo = values.min() ?? 0, hi = values.max() ?? 1
            let span = max(hi - lo, 0.05)
            func y(_ v: Double) -> CGFloat { size.height - 3 - CGFloat((v - lo) / span) * (size.height - 6) }
            if lo < 0, hi > 0 { // MLLW, when the curve crosses it
                var zero = Path()
                zero.move(to: CGPoint(x: 0, y: y(0))); zero.addLine(to: CGPoint(x: size.width, y: y(0)))
                ctx.stroke(zero, with: .color(.white.opacity(0.15)), lineWidth: 1)
            }
            var line = Path()
            for (i, v) in values.enumerated() {
                let p = CGPoint(x: size.width * CGFloat(i) / CGFloat(n), y: y(v))
                i == 0 ? line.move(to: p) : line.addLine(to: p)
            }
            var fill = line
            fill.addLine(to: CGPoint(x: size.width, y: size.height)); fill.addLine(to: CGPoint(x: 0, y: size.height)); fill.closeSubpath()
            ctx.fill(fill, with: .color(Theme.harbor.opacity(0.18)))
            ctx.stroke(line, with: .color(Theme.harbor), lineWidth: 1.5)
            let now = CGPoint(x: size.width / 2, y: y(values[n / 2]))
            ctx.fill(Path(ellipseIn: CGRect(x: now.x - 4, y: now.y - 4, width: 8, height: 8)), with: .color(Theme.swell))
        }
        .accessibilityHidden(true)
    }
}

// MARK: - Info

struct BaySceneInfoSheet: View {
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text("Twice a day the Pacific pours in through the Golden Gate and drains out again. The channel under the bridge is over 100 m deep and only 1.6 km wide, so the current there runs at 3 to 5 knots: the flood fans out across the Central Bay and through Raccoon Strait; the ebb shoots out past Point Bonita as a jet.")
                    Text("Colour is the water level (or the current's speed). The drifting trails follow the current: brighter and warmer where it's faster. They are sped up so you can see them move; the legend says by how much. Depth and water level are exaggerated vertically so you can see them.")
                    SectionLabel("Method")
                    Text("NOAA's San Francisco Bay Operational Forecast System (SFBOFS, an FVCOM model) was run back over months of hourly output; at every one of its mesh nodes the tide and the currents were fitted as harmonic constituents. Your phone evaluates those constants for any instant, on the GPU, at every node. When the live forecast is available, the model's latest run (minus the tide) is added for the next two days, so wind, river flow and surge show too. Its water level is first corrected to the San Francisco tide gauge: over the last four and a half days, how far the model ran above or below the gauge, and how much too large or small its tide was; beyond it, that surge fades out over a day or so rather than vanishing at once.")
                    SectionLabel("Sources")
                    Text("NOAA CO-OPS SFBOFS (FVCOM), via NOAA NCEI and CO-OPS THREDDS; NOAA CO-OPS water levels at San Francisco (9414290). Harmonic analysis and the 3D scene: this app.")
                        .foregroundStyle(.secondary)
                    Text("A model, not a measurement. Colours show the level above or below mean sea level; readings are heights above MLLW (chart datum), converted with NOAA's datums at nearby stations, so they're approximate. Not for navigation.")
                        .foregroundStyle(.secondary)
                }
                .font(.body)
                .padding(Theme.margin)
            }
            .navigationTitle("Bay in 3D")
            .navigationBarTitleDisplayMode(.inline)
        }
    }
}

