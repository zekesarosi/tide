import SwiftUI
import TideKit

/// A disc that fills with harbor blue from low water (empty) to high water
/// (full), with a small tick on top (rising) or bottom (falling), ringed in
/// swell amber at high water.
struct WaterDisc: View {
    let fraction: Double
    let rising: Bool
    let atHigh: Bool
    var size: CGFloat = 20
    var emphasized = false

    var body: some View {
        ZStack {
            Circle().fill(Theme.surface)
            Rectangle()
                .fill(Theme.harbor.opacity(0.85))
                .frame(height: size * CGFloat(0.12 + 0.88 * fraction))
                .frame(maxHeight: .infinity, alignment: .bottom)
                .clipShape(Circle())
            Circle().strokeBorder(atHigh ? Theme.swell : Theme.harbor, lineWidth: atHigh ? 2.5 : (emphasized ? 2 : 1.2))
        }
        .frame(width: size, height: size)
        .overlay(alignment: rising ? .top : .bottom) {
            Image(systemName: rising ? "arrowtriangle.up.fill" : "arrowtriangle.down.fill")
                .font(.system(size: 6))
                .foregroundStyle(Theme.ink.opacity(0.75))
                .offset(y: rising ? -6 : 6)
        }
        .background {
            if atHigh { Circle().fill(Theme.swell.opacity(0.22)).frame(width: size + 12, height: size + 12) }
        }
        .shadow(color: .black.opacity(0.12), radius: 1.5, y: 0.5)
    }
}

/// Spoken and readout phrasing for the bay screen.
enum BayText {
    static func state(row: BayDay.Row, at t: Date, start: Date, unit: LengthUnit) -> String {
        let tz = SFBay.timeZone
        var parts = [Fmt.length(row.value(at: t, start: start), unit), row.rising(at: t, start: start) ? "rising" : "falling"]
        if let e = row.extreme(near: t) {
            parts.append("\(Phrase.eventName(e.kind).lowercased()) water now")
        } else if let n = row.nextExtreme(after: t) {
            parts.append("\(Phrase.eventName(n.kind).lowercased()) at \(Fmt.time(n.date, in: tz))")
        }
        return parts.joined(separator: ", ")
    }
}
