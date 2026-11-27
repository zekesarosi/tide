import SwiftUI

/// Displayed maths from a small TeX-like source, laid out as in print:
///
/// - `x_i`, `x^2`, `x_{ab}`, `x^{ab}`; a superscript and subscript on one
///   base stack over each other (`σ^2_{app}`).
/// - `\frac{a}{b}`: a stacked fraction, its bar on the maths axis.
/// - `\sum_{i}`: a large Σ with its index underneath.
/// - `\,` is a thin space.
/// - `\\` or a newline starts a new line. A line that starts with `+`, `−`
///   or `=` continues the one above, indented past its `=`.
///
/// Single letters are italic (variables); words, digits, operators and
/// capital Greek are upright.
struct MathView: View {
    let source: String
    var size: CGFloat = 18

    var body: some View {
        let lines = source.replacingOccurrences(of: "\\\\", with: "\n")
            .split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }
        let lead = lines.first.flatMap { l in l.range(of: "= ").map { String(l[..<$0.upperBound]) } }
        VStack(alignment: .leading, spacing: size * 0.55) {
            ForEach(lines.indices, id: \.self) { i in
                let line = lines[i]
                let continues = i > 0 && ["+", "−", "-", "="].contains(where: line.hasPrefix)
                HStack(alignment: .firstTextBaseline, spacing: 0) {
                    if continues, let lead {
                        Text(MathText.render(lead, size: size)).hidden()
                    }
                    MathNodes(nodes: MathParser.parse(line), size: size)
                }
            }
        }
        .fixedSize()
        .accessibilityElement()
        .accessibilityLabel(MathParser.spoken(source))
    }
}

// MARK: - Inline

/// Inline maths for running text, as one string: `_x` / `_{xy}` subscripts, `^x` / `^{xy}`
/// superscripts. Single letters are italic (variables); words, digits,
/// operators and capital Greek are upright, as in printed maths.
enum MathText {
    static func render(_ source: String, size: CGFloat) -> AttributedString {
        var out = AttributedString()
        let chars = Array(source)
        var plain = ""
        var i = 0
        while i < chars.count {
            let c = chars[i]
            if c == "_" || c == "^", i + 1 < chars.count {
                out += styled(plain, size: size, offset: 0)
                plain = ""
                var group = ""
                var j = i + 1
                if chars[j] == "{" {
                    j += 1
                    while j < chars.count, chars[j] != "}" { group.append(chars[j]); j += 1 }
                } else {
                    group = String(chars[j])
                }
                i = j + 1
                out += styled(group, size: size * 0.68, offset: c == "_" ? -size * 0.2 : size * 0.42)
            } else {
                plain.append(c)
                i += 1
            }
        }
        out += styled(plain, size: size, offset: 0)
        return out
    }

    private static let upright: Set<Character> = ["Σ", "Δ", "Φ", "Ω", "Π"]

    private static func styled(_ s: String, size: CGFloat, offset: CGFloat) -> AttributedString {
        var out = AttributedString()
        var word = ""
        func run(_ text: String, italic: Bool, kern: CGFloat = 0) {
            var a = AttributedString(text)
            a.font = italic ? .system(size: size, design: .serif).italic() : .system(size: size, design: .serif)
            a.baselineOffset = offset
            if kern != 0 { a.kern = kern }
            out += a
        }
        func flush(before next: Character?) {
            guard !word.isEmpty else { return }
            // Italic correction: a lone slanted letter leans into a bracket.
            let lean = word.count == 1 && next.map { "()[]|".contains($0) } == true
            run(word, italic: word.count == 1, kern: lean ? size * 0.07 : 0)
            word = ""
        }
        for ch in s {
            if ch.isLetter && !upright.contains(ch) {
                word.append(ch)
            } else {
                flush(before: ch)
                run(String(ch), italic: false)
            }
        }
        flush(before: nil)
        return out
    }
}

// MARK: - Parsing

indirect enum MathNode {
    case text(String)
    case scripts(base: [MathNode], sub: [MathNode]?, sup: [MathNode]?)
    case frac([MathNode], [MathNode])
    case sum(under: [MathNode]?)
}

enum MathParser {
    static func parse(_ source: String) -> [MathNode] {
        var chars = Array(source)[...]
        return parseList(&chars, until: nil)
    }

    /// Plain text for VoiceOver.
    static func spoken(_ source: String) -> String {
        source.replacingOccurrences(of: "\\frac", with: "")
            .replacingOccurrences(of: "\\sum", with: "Σ")
            .replacingOccurrences(of: "\\\\", with: ", ")
            .replacingOccurrences(of: "}{", with: " over ")
            .filter { !"{}_^\\".contains($0) }
    }

    private static func parseList(_ s: inout ArraySlice<Character>, until end: Character?) -> [MathNode] {
        var nodes: [MathNode] = []
        var text = ""
        func flush() {
            if !text.isEmpty { nodes.append(.text(text)); text = "" }
        }
        while let c = s.first {
            if c == end { s.removeFirst(); break }
            if c == "\\" {
                let name = String(s.dropFirst().prefix { $0.isLetter })
                if name == "frac" {
                    flush()
                    s.removeFirst(5)
                    let num = parseArgument(&s)
                    let den = parseArgument(&s)
                    nodes.append(.frac(num, den))
                    continue
                }
                if name == "sum" {
                    flush()
                    s.removeFirst(4)
                    var under: [MathNode]?
                    if s.first == "_" { s.removeFirst(); under = parseArgument(&s) }
                    nodes.append(.sum(under: under))
                    continue
                }
                if s.dropFirst().first == "," {
                    text.append("\u{2009}")
                    s.removeFirst(2)
                    continue
                }
                text.append(c)
                s.removeFirst()
                continue
            }
            if c == "_" || c == "^" {
                s.removeFirst()
                let arg = parseArgument(&s)
                // The base: the previous script node (to stack σ^2_{x}), or
                // the trailing word or character of the text so far.
                var base: [MathNode]
                var sub: [MathNode]?
                var sup: [MathNode]?
                if text.isEmpty, case let .scripts(b, s0, s1)? = nodes.last {
                    nodes.removeLast()
                    base = b; sub = s0; sup = s1
                } else if text.isEmpty, let last = nodes.popLast() {
                    base = [last]
                } else {
                    let word = String(text.reversed().prefix { $0.isLetter }.reversed())
                    let head = word.count > 1 && !word.contains(where: { $0.isLowercase }) ? word : String(text.last ?? " ")
                    text.removeLast(head.count)
                    flush()
                    base = [.text(head)]
                }
                if c == "_" { sub = arg } else { sup = arg }
                nodes.append(.scripts(base: base, sub: sub, sup: sup))
                continue
            }
            text.append(c)
            s.removeFirst()
        }
        flush()
        return nodes
    }

    private static func parseArgument(_ s: inout ArraySlice<Character>) -> [MathNode] {
        guard let c = s.first else { return [] }
        s.removeFirst()
        if c == "{" { return parseList(&s, until: "}") }
        return [.text(String(c))]
    }
}

// MARK: - Layout

private struct MathNodes: View {
    let nodes: [MathNode]
    let size: CGFloat

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 0) {
            ForEach(nodes.indices, id: \.self) { i in
                MathNodeView(node: nodes[i], size: size)
            }
        }
    }
}

private struct MathNodeView: View {
    let node: MathNode
    let size: CGFloat

    var body: some View {
        switch node {
        case let .text(t):
            Text(MathText.render(t, size: size)).fixedSize()
        case let .scripts(base, sub, sup):
            ScriptLayout(size: size, hasSub: sub != nil, hasSup: sup != nil) {
                MathNodes(nodes: base, size: size)
                if let sup { MathNodes(nodes: sup, size: size * 0.7) }
                if let sub { MathNodes(nodes: sub, size: size * 0.7) }
            }
        case let .frac(num, den):
            FractionLayout(size: size) {
                MathNodes(nodes: num, size: size * 0.9)
                Rectangle().frame(height: max(1, size / 18))
                MathNodes(nodes: den, size: size * 0.9)
            }
        case let .sum(under):
            UnderLayout(size: size) {
                Text("\u{2211}").font(.system(size: size * UnderLayout.scale, design: .serif)).fixedSize()
                if let under { MathNodes(nodes: under, size: size * 0.7) }
            }
        }
    }
}

/// Base, then a superscript raised and a subscript lowered, stacked in one
/// column after the base.
private struct ScriptLayout: Layout {
    let size: CGFloat
    let hasSub: Bool
    let hasSup: Bool

    private struct Frame { var base: CGPoint; var sup: CGPoint?; var sub: CGPoint?; var size: CGSize; var baseline: CGFloat }

    private func frame(_ subviews: Subviews) -> Frame {
        let b = subviews[0].dimensions(in: .unspecified)
        let sup = hasSup ? subviews[1].dimensions(in: .unspecified) : nil
        let sub = hasSub ? subviews[hasSup ? 2 : 1].dimensions(in: .unspecified) : nil
        let x = b.width + size * 0.04
        // Baseline-relative positions (y down, base baseline at 0).
        let supShift = -max(size * 0.42, b[.firstTextBaseline] - size * 0.55)
        let subShift = size * (hasSup ? 0.3 : 0.22)
        var top = -b[.firstTextBaseline]
        var bottom = b.height - b[.firstTextBaseline]
        if let sup { top = min(top, supShift - sup[.firstTextBaseline]) }
        if let sub { bottom = max(bottom, subShift + sub.height - sub[.firstTextBaseline]) }
        let baseline = -top
        let width = x + max(sup?.width ?? 0, sub?.width ?? 0)
        return Frame(
            base: CGPoint(x: 0, y: baseline - b[.firstTextBaseline]),
            sup: sup.map { CGPoint(x: x, y: baseline + supShift - $0[.firstTextBaseline]) },
            sub: sub.map { CGPoint(x: x, y: baseline + subShift - $0[.firstTextBaseline]) },
            size: CGSize(width: width, height: bottom - top), baseline: baseline)
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize { frame(subviews).size }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let f = frame(subviews)
        func put(_ i: Int, _ p: CGPoint) { subviews[i].place(at: CGPoint(x: bounds.minX + p.x, y: bounds.minY + p.y), proposal: .unspecified) }
        put(0, f.base)
        if let p = f.sup { put(1, p) }
        if let p = f.sub { put(hasSup ? 2 : 1, p) }
    }

    func explicitAlignment(of guide: VerticalAlignment, in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGFloat? {
        guide == .firstTextBaseline || guide == .lastTextBaseline ? frame(subviews).baseline : nil
    }
}

/// Numerator over a bar over denominator, the bar on the maths axis (the
/// height of a minus sign above the baseline), with a little space either
/// side so it never runs into a neighbouring minus or equals sign.
private struct FractionLayout: Layout {
    let size: CGFloat

    private var gap: CGFloat { size * 0.16 }
    private var overhang: CGFloat { size * 0.08 }
    private var margin: CGFloat { size * 0.17 }
    private var axis: CGFloat { size * 0.27 }
    private var rule: CGFloat { max(1, size / 18) }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let n = subviews[0].sizeThatFits(.unspecified)
        let d = subviews[2].sizeThatFits(.unspecified)
        return CGSize(width: max(n.width, d.width) + 2 * (overhang + margin), height: n.height + d.height + rule + 2 * gap)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let n = subviews[0].sizeThatFits(.unspecified)
        let d = subviews[2].sizeThatFits(.unspecified)
        subviews[0].place(at: CGPoint(x: bounds.midX - n.width / 2, y: bounds.minY), proposal: .unspecified)
        subviews[1].place(at: CGPoint(x: bounds.minX + margin, y: bounds.minY + n.height + gap),
                          proposal: ProposedViewSize(width: bounds.width - 2 * margin, height: rule))
        subviews[2].place(at: CGPoint(x: bounds.midX - d.width / 2, y: bounds.minY + n.height + rule + 2 * gap), proposal: .unspecified)
    }

    func explicitAlignment(of guide: VerticalAlignment, in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGFloat? {
        guard guide == .firstTextBaseline || guide == .lastTextBaseline else { return nil }
        let n = subviews[0].sizeThatFits(.unspecified)
        return n.height + gap + rule / 2 + axis
    }
}

/// A large operator, centred on the maths axis, with its limit centred
/// underneath.
private struct UnderLayout: Layout {
    let size: CGFloat
    static let scale: CGFloat = 1.6

    private struct Frame { var op: CGPoint; var limit: CGPoint?; var size: CGSize; var baseline: CGFloat }

    private func frame(_ subviews: Subviews) -> Frame {
        let o = subviews[0].dimensions(in: .unspecified)
        let u = subviews.count > 1 ? subviews[1].dimensions(in: .unspecified) : nil
        let width = max(o.width, u?.width ?? 0) + size * 0.16
        // The operator's own baseline drops below the line's so that its
        // middle sits on the axis.
        let drop = size * Self.scale * 0.35 - size * 0.27
        var bottom = o.height
        var limit: CGPoint?
        if let u {
            let y = o[.firstTextBaseline] + size * 0.88 - u[.firstTextBaseline]
            limit = CGPoint(x: (width - u.width) / 2, y: y)
            bottom = max(bottom, y + u.height)
        }
        return Frame(op: CGPoint(x: (width - o.width) / 2, y: 0), limit: limit,
                     size: CGSize(width: width, height: bottom), baseline: o[.firstTextBaseline] - drop)
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize { frame(subviews).size }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let f = frame(subviews)
        subviews[0].place(at: CGPoint(x: bounds.minX + f.op.x, y: bounds.minY + f.op.y), proposal: .unspecified)
        if let p = f.limit { subviews[1].place(at: CGPoint(x: bounds.minX + p.x, y: bounds.minY + p.y), proposal: .unspecified) }
    }

    func explicitAlignment(of guide: VerticalAlignment, in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGFloat? {
        guide == .firstTextBaseline || guide == .lastTextBaseline ? frame(subviews).baseline : nil
    }
}
