import MapLibre
import Metal
import SwiftUI
import TideKit

/// The satellites' sea height as a layer of the map, over the map's own water
/// (drawn the way `OceanTideLayer` draws the tide, and faded out at the same zooms).
@MainActor
final class SeaHeightLayer: MLNCustomStyleLayer {
    static let identifier = "sea-height"

    private let pacific: PacificSeaHeight
    var palette = OceanTidePalette.light
    /// Which frame is shown.
    var frame: Int { didSet { if frame != oldValue { setNeedsDisplay() } } }

    private var device: MTLDevice?
    private var pipeline: WaterPassPipeline?
    private var depthIgnore: MTLDepthStencilState?
    private var sampler: MTLSamplerState?
    private var texture: (frame: Int, texture: MTLTexture)?
    private var landTexture: MTLTexture?

    init(pacific: PacificSeaHeight, frame: Int) {
        self.pacific = pacific
        self.frame = frame
        super.init(identifier: Self.identifier)
    }

    override func didMove(to mapView: MLNMapView) {
        guard device == nil, let device = mapView.backendResource().device ?? MTLCreateSystemDefaultDevice(),
              let library = device.makeDefaultLibrary() else { return }
        let d = MTLDepthStencilDescriptor()
        d.depthCompareFunction = .always
        d.isDepthWriteEnabled = false
        let s = MTLSamplerDescriptor()
        s.minFilter = .linear
        s.magFilter = .linear
        self.device = device
        depthIgnore = device.makeDepthStencilState(descriptor: d)
        sampler = device.makeSamplerState(descriptor: s)
        pipeline = WaterPassPipeline(device: device, library: library, label: "Sea height", fragment: "seaheight_fragment")
    }

    override func willMove(from mapView: MLNMapView) {
        device = nil
        pipeline = nil
        texture = nil
        landTexture = nil
    }

    override func draw(in mapView: MLNMapView, with context: MLNStyleLayerDrawingContext) {
        let opacity = OceanTideLayer.opacity(zoom: context.zoomLevel)
        guard opacity > 0, let enc = renderEncoder, let pass = renderPassDesc, let state = pipeline?.state(for: pass),
              let depthIgnore, let sampler, let heights = heights() else { return }
        if !state.reads {
            if landTexture == nil, let device, let mask = PacificSeaHeight.landMask() { landTexture = OceanTideLayer.makeLandTexture(device: device, land: mask) }
            guard landTexture != nil else { return }
        }
        var U = OceanTideUniforms()
        let m = context.projectionMatrix
        let proj = simd_double4x4(columns: (SIMD4(m.m00, m.m01, m.m02, m.m03), SIMD4(m.m10, m.m11, m.m12, m.m13),
                                            SIMD4(m.m20, m.m21, m.m22, m.m23), SIMD4(m.m30, m.m31, m.m32, m.m33)))
        U.proj = OceanTideLayer.float(proj)
        U.invProj = OceanTideLayer.float(proj.inverse)
        U.params = SIMD4(Float(512 * pow(2, context.zoomLevel)), 0, 0, opacity)
        let colour = pass.colorAttachments[0].texture
        U.viewport = SIMD4(Float(colour?.width ?? 1), Float(colour?.height ?? 1), 0, 0)
        let g = pacific.grid
        U.grid = SIMD4(Float(g.west), Float(g.step), Float(g.south), Float(g.step))
        U.gridN = SIMD4(Float(g.width), Float(g.height), 0, 0)
        U.water = SIMD4(OceanTideLayer.asDrawn(palette.water, pass), simd_distance(palette.water, palette.land))
        enc.pushDebugGroup("Sea height")
        enc.setRenderPipelineState(state.state)
        enc.setDepthStencilState(depthIgnore)
        enc.setCullMode(.none)
        enc.setFragmentBytes(&U, length: MemoryLayout<OceanTideUniforms>.stride, index: 1)
        enc.setFragmentTexture(heights, index: 0)
        if !state.reads { enc.setFragmentTexture(landTexture, index: 2) }
        enc.setFragmentSamplerState(sampler, index: 0)
        enc.drawPrimitives(type: .triangle, vertexStart: 0, vertexCount: 3)
        enc.popDebugGroup()
    }

    /// The shown frame as a texture; a new one per frame, since the last may still be drawing.
    private func heights() -> MTLTexture? {
        if let t = texture, t.frame == frame { return t.texture }
        guard let device, pacific.colours.indices.contains(frame) else { return nil }
        let g = pacific.grid
        let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .rgba8Unorm, width: g.width, height: g.height, mipmapped: false)
        d.usage = .shaderRead
        guard let t = device.makeTexture(descriptor: d) else { return nil }
        pacific.colours[frame].withUnsafeBytes { raw in
            t.replace(region: MTLRegionMake2D(0, 0, g.width, g.height), mipmapLevel: 0, withBytes: raw.baseAddress!, bytesPerRow: g.width * 4)
        }
        texture = (frame, t)
        return t
    }
}

/// The sea height's controls, at the bottom of the map while it's on.
struct SeaHeightPanel: View {
    let store: DriversStore
    let metric: Bool
    @Binding var position: Double?
    let close: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("Sea height").font(.headline)
                Spacer()
                Button(action: close) {
                    Image(systemName: "xmark").font(.footnote.weight(.bold))
                        .frame(width: 32, height: 32).background(Color.primary.opacity(0.08), in: Circle())
                        .frame(width: 44, height: 44).contentShape(Rectangle())
                }
                .accessibilityLabel("Hide the sea height")
            }
            if let p = store.pacific {
                SeaHeightControls(pacific: p, metric: metric, position: $position, tint: Theme.harbor)
            } else if store.pacificFailed {
                HStack {
                    Text("The satellite map couldn’t be loaded.").font(.subheadline)
                    Spacer()
                    Button("Try again") { Task { await store.loadPacific() } }.frame(minHeight: 44)
                }
            } else {
                HStack(spacing: 8) { ProgressView(); Text("Loading the satellite map…").font(.subheadline) }
            }
        }
        .foregroundStyle(Theme.ink)
        .padding(14)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
    }
}
