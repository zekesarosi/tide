import SwiftUI
import TideKit

// MARK: - Scale

/// One scale for every range bar in a forecast, so bar widths compare down
/// the list and the band visibly widens with lead time.
///
/// Each bar is centred on its own forecast and plots deviation from it (±),
/// not absolute height: highs and lows sit metres apart and spring/neap
/// heights wander, so an absolute axis would spend its width on the tide and
/// leave the uncertainty a sliver. Centred, the band's width is the only
/// thing that changes from row to row, and it means the same in highs and lows.
struct TideRangeScale {
    /// Metres from the centre of a bar to either end.
    let halfRange: Double
    /// Events after this are the long-range outlook (tide table plus typical surge).
    let weatherHorizon: Date?
    /// Minor flood level, in the forecast's datum.
    let floodLevel: Double?
    /// No highs or lows to draw (a non-tidal station such as the Great Lakes).
    let isEmpty: Bool

    init(_ forecast: WaterLevelForecast) {
        let band = forecast.events.map { TideRangeBar.z80 * $0.sigma }.max() ?? 0
        let surge = forecast.events.map { abs($0.surge) }.max() ?? 0
        // Fit the widest band; let a large surge widen the axis a little so the
        // tide-table tick usually stays on it (beyond that it pins to the end).
        halfRange = max(band, min(surge, 1.5 * band), 0.05) * 1.1
        weatherHorizon = forecast.weatherHorizon
        floodLevel = forecast.thresholds?.minor
        isEmpty = forecast.events.isEmpty
    }

    func isOutlook(_ e: ForecastEvent) -> Bool { weatherHorizon.map { e.date > $0 } ?? false }
}

// MARK: - Bar

/// The 80 % range of one high or low: "4.9–5.6" beside a small bar where the
/// band is the likely range, the dot the forecast and the grey tick the tide
/// table. Outlook rows are dashed and hollow. A high with a real chance of
/// minor flooding adds that chance underneath.
struct TideRangeBar: View {
    let event: ForecastEvent
    let scale: TideRangeScale
    let unit: LengthUnit

    static let z80 = 1.2816
    static let size = CGSize(width: 68, height: 14)

    private var outlook: Bool { scale.isOutlook(event) }

    private var floodChance: Double? {
        guard event.kind == .high, let p = event.exceedance[.minor], p >= 0.05 else { return nil }
        return p
    }

    var body: some View {
        VStack(alignment: .trailing, spacing: 2) {
            HStack(spacing: 6) {
                Text("\(number(event.lower80))–\(number(event.upper80))")
                    .font(.caption2).monospacedDigit()
                    .foregroundStyle(Theme.inkSecondary)
                TideRangeGlyph(halfBand: Self.z80 * event.sigma, surge: event.surge,
                               floodOffset: event.kind == .high ? scale.floodLevel.map { $0 - event.total } : nil,
                               halfRange: scale.halfRange, outlook: outlook)
                    .frame(width: Self.size.width, height: Self.size.height)
            }
            if let p = floodChance {
                Text("\(Fmt.percent(p)) chance of flooding")
                    .font(.caption2.weight(.medium))
                    .foregroundStyle(Theme.swellText)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(accessibilityText)
    }

    /// The bound without its unit: the forecast above it carries the unit.
    private func number(_ meters: Double) -> String {
        let digits = unit == .feet ? 1 : 2
        let step = pow(10, Double(digits))
        let v = (unit.fromMeters(meters) * step).rounded() / step + 0 // + 0 turns −0 into 0
        return String(format: "%.\(digits)f", v).replacingOccurrences(of: "-", with: "\u{2212}")
    }

    private var accessibilityText: String {
        var s = "likely between \(Fmt.length(event.lower80, unit)) and \(Fmt.length(event.upper80, unit))"
        if outlook { s += ", long-range outlook" }
        if let p = floodChance { s += ", \(Fmt.percent(p)) chance of flooding" }
        return s
    }
}

/// The drawing itself: hairline axis, band, flood tick, tide-table tick, dot.
/// All values in metres relative to the forecast.
private struct TideRangeGlyph: View {
    /// Half the 80 % band.
    let halfBand: Double
    /// Forecast minus tide table.
    let surge: Double
    /// Minor flood level minus forecast, if it should be marked.
    let floodOffset: Double?
    /// Metres from the centre to either end of the axis.
    let halfRange: Double
    let outlook: Bool

    var body: some View {
        Canvas { ctx, size in
            let mid = size.width / 2, cy = size.height / 2
            // Leave room for a tick pinned to either end.
            let px = (mid - 1) / max(halfRange, 1e-6)

            ctx.fill(Path(CGRect(x: 0, y: cy - 0.5, width: size.width, height: 1)), with: .color(Theme.hairline))

            // 80 % band; never narrower than the dot so it reads as a band.
            let half = min(max(halfBand * px, 5), mid)
            let band = Path(roundedRect: CGRect(x: mid - half, y: cy - 4, width: 2 * half, height: 8), cornerRadius: 4)
            if outlook {
                ctx.fill(band, with: .color(Theme.swellBand.opacity(0.14)))
                ctx.stroke(band, with: .color(Theme.swellBand.opacity(0.85)),
                           style: StrokeStyle(lineWidth: 1, dash: [2.5, 2]))
            } else {
                ctx.fill(band, with: .color(Theme.swellBand.opacity(0.42)))
            }

            // Minor flood level, when it falls on the axis.
            if let floodOffset {
                let x = mid + floodOffset * px
                if x >= 0, x <= size.width {
                    ctx.fill(Path(CGRect(x: x - 0.75, y: 0, width: 1.5, height: size.height)),
                             with: .color(Theme.alert.opacity(0.85)))
                }
            }

            // Tide table: the forecast less the surge. Pinned to the end if off the axis.
            let tx = min(max(mid - surge * px, 0.75), size.width - 0.75)
            ctx.fill(Path(CGRect(x: tx - 0.75, y: cy - 6, width: 1.5, height: 12)), with: .color(Theme.tideTable))

            // Forecast.
            let dot = CGRect(x: mid - 3, y: cy - 3, width: 6, height: 6)
            if outlook {
                ctx.stroke(Path(ellipseIn: dot.insetBy(dx: 0.75, dy: 0.75)), with: .color(Theme.swell), lineWidth: 1.5)
            } else {
                ctx.fill(Path(ellipseIn: dot), with: .color(Theme.swell))
            }
        }
        .accessibilityHidden(true)
    }
}

// MARK: - Legend

/// Info button for the "All tides" toolbar: what the bars mean.
struct TideRangeLegendButton: View {
    let scale: TideRangeScale
    let unit: LengthUnit
    @State private var showing = false

    var body: some View {
        if !scale.isEmpty { button }
    }

    private var button: some View {
        Button { showing = true } label: {
            Image(systemName: "info.circle")
        }
        .accessibilityLabel("About the ranges")
        .popover(isPresented: $showing) {
            TideRangeLegend(scale: scale, unit: unit)
                .presentationCompactAdaptation(.popover)
        }
    }
}

private struct TideRangeLegend: View {
    let scale: TideRangeScale
    let unit: LengthUnit

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Likely range").font(.subheadline.weight(.semibold))
            item(sample(outlook: false, surge: 0.4 * scale.halfRange),
                 "The water will most likely (8 times in 10) land inside the band. The dot is the forecast, the grey tick the tide table.")
            item(sample(outlook: true, surge: 0),
                 "Dashed: past the weather forecast, the outlook is the tide table plus this station's typical surge, with its usual spread.")
            if scale.floodLevel != nil {
                item(floodSwatch, "Red tick: the minor flood level, when it's within reach.")
            }
            Text("Every bar is centred on its forecast and drawn to the same scale (each end is \(Fmt.length(scale.halfRange, unit)) away), so a wider band is a less certain tide.")
                .font(.footnote).foregroundStyle(Theme.inkSecondary)
        }
        .padding(16)
        .frame(width: 300)
        .fixedSize(horizontal: false, vertical: true)
    }

    private func item(_ swatch: some View, _ text: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            swatch.frame(width: TideRangeBar.size.width, height: TideRangeBar.size.height)
                .alignmentGuide(.firstTextBaseline) { $0[VerticalAlignment.center] + 4 }
            Text(text).font(.footnote).fixedSize(horizontal: false, vertical: true)
        }
    }

    private func sample(outlook: Bool, surge: Double) -> some View {
        TideRangeGlyph(halfBand: (outlook ? 0.9 : 0.45) * scale.halfRange, surge: surge, floodOffset: nil,
                       halfRange: scale.halfRange, outlook: outlook)
    }

    private var floodSwatch: some View {
        Canvas { ctx, size in
            ctx.fill(Path(CGRect(x: 0, y: size.height / 2 - 0.5, width: size.width, height: 1)), with: .color(Theme.hairline))
            ctx.fill(Path(CGRect(x: size.width * 0.8 - 0.75, y: 0, width: 1.5, height: size.height)),
                     with: .color(Theme.alert.opacity(0.85)))
        }
    }
}
