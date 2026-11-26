import SwiftUI
import TideKit

/// A bay tide station's reading at the scene's instant, from its own
/// harmonic predictions (so it works anywhere in the scene's two weeks).
struct BayGaugeReading {
    let height: Double
    /// 0 at the last low water, 1 at the next high (and back down on the ebb).
    let fraction: Double
    let rising: Bool
    let atHigh: Bool
    let next: TideExtreme?

    init(_ a: BayStationAnalysis, at t: Date) {
        let h = a.predictor.height(at: t)
        height = h
        rising = a.predictor.height(at: t + 120) >= a.predictor.height(at: t - 120)
        let ex = a.extremes
        let i = ex.firstIndex { $0.date > t }
        next = i.map { ex[$0] }
        let prev = i.map { $0 > 0 ? ex[$0 - 1] : nil } ?? ex.last
        if let p = prev, let n = next, abs(n.height - p.height) > 1e-6 {
            let lo = min(p.height, n.height), hi = max(p.height, n.height)
            fraction = min(1, max(0, (h - lo) / (hi - lo)))
        } else {
            fraction = 0.5
        }
        atHigh = ex.contains { $0.kind == .high && abs($0.date.timeIntervalSince(t)) <= 12 * 60 }
    }

    func spoken(unit: LengthUnit) -> String {
        var parts = [Fmt.length(height, unit), rising ? "rising" : "falling"]
        if atHigh { parts.append("high water now") }
        else if let n = next { parts.append("\(Phrase.eventName(n.kind).lowercased()) at \(Fmt.time(n.date, in: SFBay.timeZone))") }
        return parts.joined(separator: ", ")
    }
}

/// The selected station over the scene: its tide now, its timing against
/// San Francisco, and the way into its forecast.
struct BaySceneStationCard: View {
    let model: BaySceneModel
    let station: BayStationAnalysis
    let analysis: BayAnalysis
    let unit: LengthUnit
    let close: () -> Void

    @Environment(StationStore.self) private var store

    var body: some View {
        let s = station.station
        let r = BayGaugeReading(station, at: model.time)
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                Text(s.name).font(.subheadline.weight(.semibold))
                Spacer()
                Button(action: close) {
                    Image(systemName: "xmark.circle.fill").font(.title3).foregroundStyle(.secondary)
                }
                .accessibilityLabel("Close station")
            }
            HStack(alignment: .lastTextBaseline, spacing: 10) {
                Text(Fmt.length(r.height, unit))
                    .font(Font.cardValue).monospacedDigit()
                Label(r.rising ? "Rising" : "Falling", systemImage: r.rising ? "arrow.up.right" : "arrow.down.right")
                    .font(.subheadline).foregroundStyle(r.rising ? Theme.swell : Theme.harbor)
                Spacer()
                if r.atHigh {
                    Text("High water now").font(.caption).foregroundStyle(Theme.swell)
                } else if let n = r.next {
                    Text("\(Phrase.eventName(n.kind)) \(Fmt.time(n.date, in: SFBay.timeZone))")
                        .font(.caption).monospacedDigit().foregroundStyle(.secondary)
                }
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(r.spoken(unit: unit))
            HStack(spacing: 6) {
                Group {
                    if s.code == analysis.referenceCode {
                        Text("The reference gauge")
                    } else if let lag = station.offsets?.high?.mean {
                        Text("High water ") + Text(Fmt.lag(lag)).fontWeight(.semibold).foregroundStyle(Theme.harbor) + Text(" vs San Francisco")
                    } else {
                        Text("Tide table")
                    }
                }
                .font(.footnote).foregroundStyle(.secondary)
                .lineLimit(1).minimumScaleFactor(0.85)
                Spacer(minLength: 4)
                if let st = store.station(id: "\(DataSourceID.noaaCoops.rawValue):\(s.code)") {
                    NavigationLink(value: st) {
                        HStack(spacing: 3) {
                            Text("Forecast")
                            Image(systemName: "chevron.right").font(.caption2.weight(.bold))
                        }
                        .font(.footnote.weight(.semibold))
                        .frame(minHeight: 30)
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(Theme.harbor)
                }
            }
            Text("From the station's NOAA tide table. Not for navigation.")
                .font(.caption2).foregroundStyle(.secondary)
        }
        .padding(14)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
    }
}
