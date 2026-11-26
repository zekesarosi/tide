import SwiftUI
import TideKit

/// The ocean tide's controls, at the bottom of the map while it's on: the
/// time and Moon, the colour key, a constituent to show alone, and playback.
/// A tapped point's tide sits above.
struct OceanTidePanel: View {
    @Bindable var model: OceanTideModel
    let unit: LengthUnit
    let openStation: (Station) -> Void
    let goTo: (Double, Double) -> Void
    let close: () -> Void
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var showingInfo = false

    var body: some View {
        VStack(spacing: 8) {
            if let p = model.probe {
                LiveProbeCard(model: model, probe: p, unit: unit) {
                    withAnimation(reduceMotion ? nil : .snappy) { model.probe = nil }
                } openStation: { s in
                    openStation(s)
                }
                .transition(.move(edge: .bottom).combined(with: .opacity))
            }
            VStack(spacing: 12) {
                HStack(alignment: .top) {
                    OceanTideTimeHeader(model: model)
                    Spacer(minLength: 0)
                    menu
                }
                legend
                choiceStrip
                transport
            }
            .padding(14)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
        }
        .sheet(isPresented: $showingInfo) { OceanTideInfoSheet().presentationDetents([.medium, .large]) }
    }

    private var menu: some View {
        Menu {
            Button("Go to the Moon's point", systemImage: "moon") {
                let p = Ephemeris.moon(model.time).subpoint(at: model.time)
                goTo(p.latitude, p.longitude)
            }
            Button("About the ocean tide", systemImage: "info.circle") { showingInfo = true }
            Button("Hide the ocean tide", systemImage: "eye.slash") { close() }
        } label: {
            Image(systemName: "ellipsis")
                .font(.body.weight(.semibold))
                .frame(width: 36, height: 36)
                .background(Color.primary.opacity(0.08), in: Circle())
        }
        .accessibilityLabel("Ocean tide options")
    }

    /// Slack water is the map's own water colour (`OceanTidePalette`).
    private var stillColour: Color {
        let c = colorScheme == .dark ? OceanTidePalette.dark.water : OceanTidePalette.light.water
        return Color(red: Double(c.x), green: Double(c.y), blue: Double(c.z))
    }

    private var crestColour: Color {
        let c = colorScheme == .dark ? OceanTidePalette.dark.crest : OceanTidePalette.light.crest
        return Color(red: Double(c.x), green: Double(c.y), blue: Double(c.z))
    }

    private var legend: some View {
        let s = Double(OceanTideLayer.colourScale)
        return VStack(spacing: 6) {
            LinearGradient(colors: [Color(red: 0.42, green: 0.70, blue: 0.95), Color(red: 0.20, green: 0.47, blue: 0.76),
                                    stillColour,
                                    Color(red: 0.92, green: 0.56, blue: 0.30), Color(red: 1, green: 0.88, blue: 0.72)],
                           startPoint: .leading, endPoint: .trailing)
                .frame(height: 6)
                .clipShape(Capsule())
            HStack {
                Text("Low " + Fmt.length(-s, unit, signed: true))
                Spacer()
                HStack(spacing: 4) {
                    Capsule().fill(crestColour).frame(width: 14, height: 2)
                    Text("high water now")
                }
                Spacer()
                Text("High " + Fmt.length(s, unit, signed: true))
            }
            .font(.caption2).monospacedDigit()
            .foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Colour shows the tide: blue below mean sea level, amber above, up to \(Fmt.length(s, unit)). A line marks high water now.")
    }

    private var choiceStrip: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(OceanTideModel.choices) { c in
                    let on = model.selection == c.name
                    Button {
                        withAnimation(.snappy) { model.selection = c.name }
                    } label: {
                        VStack(alignment: .leading, spacing: 1) {
                            Text(c.title).font(.subheadline.weight(.semibold))
                            Text(c.gloss).font(.caption2).foregroundStyle(on ? Color.black.opacity(0.7) : .secondary)
                        }
                        .padding(.horizontal, 12).padding(.vertical, 7)
                        .foregroundStyle(on ? Color.black : Color.primary)
                        .background(on ? Theme.swell : Color.primary.opacity(0.08), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(on ? .isSelected : [])
                }
            }
        }
    }

    private var transport: some View {
        HStack(spacing: 12) {
            Button {
                model.playing.toggle()
            } label: {
                Image(systemName: model.playing ? "pause.fill" : "play.fill")
                    .font(.title3)
                    .frame(width: 44, height: 44)
            }
            .accessibilityLabel(model.playing ? "Pause" : "Play")
            OceanTideScrubber(model: model)
            Menu {
                Picker("Speed", selection: $model.rate) {
                    Text("1 hour per second").tag(3_600.0)
                    Text("3 hours per second").tag(10_800.0)
                    Text("12 hours per second").tag(43_200.0)
                    Text("1 day per second").tag(86_400.0)
                }
                Button("Now", systemImage: "clock.arrow.circlepath") { model.jumpToNow() }
            } label: {
                Text(speedLabel)
                    .font(.caption.weight(.semibold)).monospacedDigit()
                    .padding(.horizontal, 10).frame(height: 32)
                    .background(Color.primary.opacity(0.08), in: Capsule())
            }
            .accessibilityLabel("Speed, \(speedLabel)")
        }
    }

    private var speedLabel: String {
        model.rate >= 86_400 ? "1 d/s" : "\(Int(model.rate / 3_600)) h/s"
    }
}

// MARK: - Views that follow the clock
//
// The map layer moves the clock every frame and publishes `model.time` about
// 15 times a second. Only these small views read it, so the rest of the
// screen (and its menus) stays put. A menu inside a view that redraws
// continuously is rebuilt under the finger and won't open.

extension OceanTideModel {
    var timeTitle: String {
        time.formatted(.dateTime.weekday(.abbreviated).day().month(.abbreviated).hour().minute())
    }
}

private struct OceanTideTimeHeader: View {
    let model: OceanTideModel

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text("OCEAN TIDE")
                .font(.caption.weight(.semibold)).tracking(1.2)
                .foregroundStyle(.secondary)
            Text(model.timeTitle)
                .font(.title3.weight(.light)).monospacedDigit()
            Text(moonLine)
                .font(.footnote).foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .combine)
    }

    private var moonLine: String {
        let e = Ephemeris.lunarElongation(model.time)
        let names = ["New Moon", "Waxing crescent", "First quarter", "Waxing gibbous", "Full Moon", "Waning gibbous", "Last quarter", "Waning crescent"]
        let name = names[Int(((e + 22.5).truncatingRemainder(dividingBy: 360)) / 45)]
        // Spring tides follow new and full Moon; the Moon gains 12.19° a day on the Sun.
        let toSpring = (180 - e.truncatingRemainder(dividingBy: 180)).truncatingRemainder(dividingBy: 180) / 12.19
        let springs: String
        if toSpring < 1 || toSpring > 13.8 { springs = "spring tides" }
        else if abs(toSpring - 7.4) < 1.2 { springs = "neap tides" }
        else { springs = "springs in \(Int(toSpring.rounded())) d" }
        return "\(name) · \(springs)"
    }
}

private struct OceanTideScrubber: View {
    @Bindable var model: OceanTideModel

    var body: some View {
        Slider(value: $model.offset, in: -OceanTideModel.window / 3_600...OceanTideModel.window / 3_600) { editing in
            if editing { model.playing = false }
        }
        .tint(Theme.swell)
        .accessibilityLabel("Time")
        .accessibilityValue(model.timeTitle)
    }
}

private struct LiveProbeCard: View {
    let model: OceanTideModel
    let probe: OceanTideProbe
    let unit: LengthUnit
    let close: () -> Void
    let openStation: (Station) -> Void

    var body: some View {
        ProbeCard(probe: probe, time: model.time, unit: unit, close: close, openStation: openStation)
    }
}

// MARK: - Probe

private struct ProbeCard: View {
    let probe: OceanTideProbe
    let time: Date
    let unit: LengthUnit
    let close: () -> Void
    let openStation: (Station) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                Text(coordinate).font(.subheadline.weight(.semibold)).monospacedDigit()
                Spacer()
                Button(action: close) {
                    Image(systemName: "xmark.circle.fill").font(.title3).foregroundStyle(.secondary)
                }
                .accessibilityLabel("Close reading")
            }
            if let p = probe.predictor {
                let h = p.height(at: time)
                let rising = p.height(at: time + 300) > h
                HStack(alignment: .lastTextBaseline, spacing: 10) {
                    Text(Fmt.length(h, unit, signed: true))
                        .font(Font.cardValue).monospacedDigit()
                        .contentTransition(.numericText())
                    Label(rising ? "Rising" : "Falling", systemImage: rising ? "arrow.up.right" : "arrow.down.right")
                        .font(.subheadline).foregroundStyle(rising ? Theme.swell : Theme.harbor)
                    Spacer()
                    VStack(alignment: .trailing, spacing: 2) {
                        ForEach(probe.nextEvents(after: time), id: \.date) { e in
                            Text("\(e.kind == .high ? "High" : "Low") \(e.date.formatted(date: .omitted, time: .shortened))")
                                .font(.caption).monospacedDigit().foregroundStyle(.secondary)
                        }
                    }
                }
                ProbeCurve(predictor: p, time: time)
                    .frame(height: 54)
                Text(character)
                    .font(.footnote).foregroundStyle(.secondary)
            } else {
                Text("That's land. Tap the ocean to read the tide.")
                    .font(.subheadline).foregroundStyle(.secondary)
            }
            if let n = probe.nearest, n.meters < 400_000 {
                Button { openStation(n.station) } label: {
                    HStack {
                        Image(systemName: "water.waves")
                        Text("\(n.station.name) · \(Fmt.distance(n.meters))").lineLimit(1)
                        Spacer()
                        Text("Forecast").fontWeight(.semibold)
                        Image(systemName: "chevron.right").font(.caption)
                    }
                    .font(.subheadline)
                    .foregroundStyle(Theme.harbor)
                }
                .accessibilityLabel("Open the forecast for \(n.station.name)")
            }
        }
        .padding(14)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
    }

    private var coordinate: String {
        let lat = String(format: "%.1f° %@", abs(probe.latitude), probe.latitude >= 0 ? "N" : "S")
        let lon = String(format: "%.1f° %@", abs(probe.longitude), probe.longitude >= 0 ? "E" : "W")
        return "\(lat)  \(lon)"
    }

    private var character: String {
        guard let d = probe.dominant else { return "" }
        let kind = d.name.hasSuffix("1") ? "once a day" : "twice a day"
        return "Mostly \(kind) (\(d.name)) · range up to \(Fmt.length(probe.range, unit)). Open-ocean model; harbours can differ."
    }
}

/// ±12 hours of the model tide at the probe, with "now" in the middle.
private struct ProbeCurve: View {
    let predictor: HarmonicPredictor
    let time: Date

    var body: some View {
        Canvas { ctx, size in
            let n = 96
            let values = (0...n).map { predictor.height(at: time + (Double($0) / Double(n) - 0.5) * 24 * 3_600) }
            let m = max(values.map(abs).max() ?? 1, 0.05)
            func y(_ v: Double) -> CGFloat { size.height / 2 - CGFloat(v / m) * (size.height / 2 - 3) }
            var zero = Path()
            zero.move(to: CGPoint(x: 0, y: size.height / 2)); zero.addLine(to: CGPoint(x: size.width, y: size.height / 2))
            ctx.stroke(zero, with: .color(.primary.opacity(0.15)), lineWidth: 1)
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

private struct OceanTideInfoSheet: View {
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text("The Moon and Sun pull the ocean into two bulges, but continents get in the way. So the tide becomes a set of huge waves, one per ocean basin, each wheeling around a point where the water barely moves. Those points are amphidromes.")
                    Text("Colour is the astronomical tide right now: amber above mean sea level, blue below. The bright line is high water, sweeping counter-clockwise around amphidromes in the north and clockwise in the south. The amber ring marks the point directly under the Moon, the pale one the Sun's. High water is rarely there.")
                    Text("Pick M2 to see the Moon's twice-daily tide alone. White lines join places that reach high water at the same time, an hour apart. Where they meet is an amphidrome.")
                    SectionLabel("Sources")
                    Text("Ocean tide: NASA Goddard GOT4.10c (R. Ray, 2013), 8 constituents on a 0.5° grid. Coastline: Natural Earth. Sun and Moon: Meeus.")
                        .foregroundStyle(.secondary)
                    Text("This is an open-ocean model. Tides in harbours and estuaries can be much larger and later; station forecasts use the local gauge. Not for navigation.")
                        .foregroundStyle(.secondary)
                }
                .font(.body)
                .padding(Theme.margin)
            }
            .navigationTitle("Ocean Tide")
            .navigationBarTitleDisplayMode(.inline)
        }
    }
}
