import MapLibre
import Metal
import QuartzCore
import simd
import TideKit

/// Mirrors `OceanTideUniforms` in OceanTideShaders.metal.
struct OceanTideUniforms {
    var invProj = matrix_identity_float4x4
    var proj = matrix_identity_float4x4
    var sunDir = SIMD4<Float>()
    var moonDir = SIMD4<Float>()
    var probe = SIMD4<Float>()
    var phasors: (SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>,
                  SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>) =
        (.zero, .zero, .zero, .zero, .zero, .zero, .zero, .zero)
    var params = SIMD4<Float>()
    var viewport = SIMD4<Float>()
    var grid = SIMD4<Float>()
    var gridN = SIMD4<Float>()
    var water = SIMD4<Float>()
    var still = SIMD4<Float>()
    var crest = SIMD4<Float>()
}

/// The map's colours the tide is drawn in.
struct OceanTidePalette: Equatable {
    /// The map's water fill (slack water), and its land.
    var water: SIMD3<Float>
    var land: SIMD3<Float>
    var crest: SIMD3<Float>
    var light: Bool

    static func hex(_ v: UInt32) -> SIMD3<Float> {
        SIMD3(Float(v >> 16 & 0xFF), Float(v >> 8 & 0xFF), Float(v & 0xFF)) / 255
    }

    static let light = OceanTidePalette(water: hex(MapPalette.lightWater), land: hex(MapPalette.lightLand),
                                        crest: SIMD3(1, 1, 1), light: true)
    static let dark = OceanTidePalette(water: hex(MapPalette.darkWater), land: hex(MapPalette.darkLand),
                                       crest: SIMD3(1.0, 0.95, 0.88), light: false)
}

/// The ocean's tide, worldwide, as a layer of the map: the GOT4.10c atlas
/// summed for the moment on the clock, coloured over the map's own water.
///
/// `preDraw` sums the atlas into a tide field (once per grid cell) in the
/// map's command buffer; `draw` then runs one full-screen pass inside the
/// map's own render pass, just above its water fill. Each pixel works out
/// where on Earth it is from the map's matrix and, reading the map's pixel
/// underneath, recolours only the map's water: the tide keeps to the map's
/// coastlines at every zoom. It fades out as the map zooms in past what the
/// half-degree atlas can show.
@MainActor
final class OceanTideLayer: MLNCustomStyleLayer {
    static let identifier = "ocean-tide"
    /// Fades out over these zooms.
    static let fadeZooms = 7.5 ... 9.5
    static let maxConstituents = 8
    /// Colour ramp saturates at this height (m).
    static let colourScale: Float = 1.4

    let model: OceanTideModel
    private let atlas: TideAtlas
    private let land: LandMask
    var palette = OceanTidePalette.light
    private var opacity: Float = 0
    private var lastFrame: CFTimeInterval?

    private var device: MTLDevice?
    private var fieldPipeline: MTLComputePipelineState?
    private var drawPipeline: WaterPassPipeline?
    private var depthIgnore: MTLDepthStencilState?
    private var sampler: MTLSamplerState?
    private var atlasTexture: MTLTexture?
    private var fieldTexture: MTLTexture?
    private var landTexture: MTLTexture?
    private var uniforms = OceanTideUniforms()

    init(model: OceanTideModel, atlas: TideAtlas, land: LandMask) {
        self.model = model
        self.atlas = atlas
        self.land = land
        super.init(identifier: Self.identifier)
    }

    static func opacity(zoom: Double) -> Float {
        let t = (fadeZooms.upperBound - zoom) / (fadeZooms.upperBound - fadeZooms.lowerBound)
        let c = min(max(t, 0), 1)
        return Float(c * c * (3 - 2 * c))
    }

    override func didMove(to mapView: MLNMapView) {
        guard device == nil else { return }
        guard let device = mapView.backendResource().device ?? MTLCreateSystemDefaultDevice(),
              let library = device.makeDefaultLibrary(),
              let kernel = library.makeFunction(name: "tide_field"),
              let fp = try? device.makeComputePipelineState(function: kernel) else { return }
        let d = MTLDepthStencilDescriptor()
        d.depthCompareFunction = .always
        d.isDepthWriteEnabled = false
        let sd = MTLSamplerDescriptor()
        sd.minFilter = .linear
        sd.magFilter = .linear
        sd.sAddressMode = .repeat
        sd.tAddressMode = .clampToEdge
        self.device = device
        drawPipeline = WaterPassPipeline(device: device, library: library, label: "Ocean tide", fragment: "oceantide_fragment")
        fieldPipeline = fp
        depthIgnore = device.makeDepthStencilState(descriptor: d)
        sampler = device.makeSamplerState(descriptor: sd)
        atlasTexture = Self.makeAtlasTexture(device: device, atlas: atlas)
        fieldTexture = Self.makeFieldTexture(device: device, atlas: atlas)
    }

    override func willMove(from mapView: MLNMapView) {
        device = nil
        drawPipeline = nil
    }

    override func preDraw(in mapView: MLNMapView, with context: MLNStyleLayerDrawingContext) {
        let now = CACurrentMediaTime()
        let raw: Double = lastFrame.map { now - $0 } ?? 1.0 / 60   // split up so Xcode 16 can type-check it
        let dt: Double = min(max(raw, 1.0 / 240), 1.0 / 15)
        lastFrame = now
        model.advance(dt)
        opacity = Self.opacity(zoom: context.zoomLevel)
        guard opacity > 0, let cmd = commandBuffer, let fieldPipeline, let atlasTexture, let fieldTexture else { return }
        uniforms = makeUniforms(context)
        // The tide, once per atlas cell.
        guard let ce = cmd.makeComputeCommandEncoder() else { return }
        ce.label = "Ocean tide field"
        ce.setComputePipelineState(fieldPipeline)
        ce.setTexture(atlasTexture, index: 0)
        ce.setTexture(fieldTexture, index: 1)
        ce.setBytes(&uniforms, length: MemoryLayout<OceanTideUniforms>.stride, index: 1)
        ce.dispatchThreads(MTLSize(width: fieldTexture.width, height: fieldTexture.height, depth: 1),
                           threadsPerThreadgroup: MTLSize(width: 16, height: 16, depth: 1))
        ce.endEncoding()
    }

    override func draw(in mapView: MLNMapView, with context: MLNStyleLayerDrawingContext) {
        guard opacity > 0, let enc = renderEncoder, let pass = renderPassDesc, let state = pipeline(for: pass),
              let depthIgnore, let sampler, let atlasTexture, let fieldTexture else { return }
        if !state.reads && landTexture == nil { return }
        uniforms.water = SIMD4(Self.asDrawn(palette.water, pass), simd_distance(palette.water, palette.land))
        enc.pushDebugGroup("Ocean tide")
        enc.setRenderPipelineState(state.state)
        enc.setDepthStencilState(depthIgnore)
        enc.setCullMode(.none)
        enc.setFragmentBytes(&uniforms, length: MemoryLayout<OceanTideUniforms>.stride, index: 1)
        enc.setFragmentTexture(fieldTexture, index: 0)
        enc.setFragmentTexture(atlasTexture, index: 1)
        if !state.reads { enc.setFragmentTexture(landTexture, index: 2) }
        enc.setFragmentSamplerState(sampler, index: 0)
        enc.drawPrimitives(type: .triangle, vertexStart: 0, vertexCount: 3)
        enc.popDebugGroup()
    }

    // MARK: Frame state

    private func makeUniforms(_ c: MLNStyleLayerDrawingContext) -> OceanTideUniforms {
        var U = OceanTideUniforms()
        let m = c.projectionMatrix
        let proj = simd_double4x4(columns: (SIMD4(m.m00, m.m01, m.m02, m.m03), SIMD4(m.m10, m.m11, m.m12, m.m13),
                                            SIMD4(m.m20, m.m21, m.m22, m.m23), SIMD4(m.m30, m.m31, m.m32, m.m33)))
        U.proj = Self.float(proj)
        U.invProj = Self.float(proj.inverse)
        let date = model.liveTime
        let sun = Ephemeris.sun(date).subpoint(at: date)
        let moon = Ephemeris.moon(date).subpoint(at: date)
        U.sunDir = SIMD4(Self.unit(latitude: sun.latitude, longitude: sun.longitude), 0)
        U.moonDir = SIMD4(Self.unit(latitude: moon.latitude, longitude: moon.longitude), 0)
        if let p = model.probe { U.probe = SIMD4(Self.unit(latitude: p.latitude, longitude: p.longitude), 1) }
        let ph = atlas.phasors(at: date)
        let cons = atlas.constituents
        var list = [SIMD4<Float>](repeating: .zero, count: Self.maxConstituents)
        var selected: Float = -1
        for i in 0..<min(ph.count, Self.maxConstituents) {
            let on = model.selection == nil || model.selection == cons[i].name
            if model.selection == cons[i].name { selected = Float(i) }
            list[i] = SIMD4(Float(ph[i].cos), Float(ph[i].sin), Float(cons[i].speed * .pi / 180), on ? 1 : 0)
        }
        U.phasors = (list[0], list[1], list[2], list[3], list[4], list[5], list[6], list[7])
        U.params = SIMD4(Float(512 * pow(2, c.zoomLevel)), Self.colourScale, selected, opacity)
        let colour = renderPassDesc?.colorAttachments[0].texture
        U.viewport = SIMD4(Float(colour?.width ?? 1), Float(colour?.height ?? 1), 0, 0)
        U.grid = SIMD4(Float(atlas.longitudeStart), Float(atlas.longitudeStep), Float(atlas.latitudeStart), Float(atlas.latitudeStep))
        U.gridN = SIMD4(Float(atlas.longitudeCount), Float(atlas.latitudeCount),
                        Float(min(atlas.constituents.count, Self.maxConstituents)), palette.light ? 1 : 0)
        U.still = SIMD4(palette.water, 0)
        U.crest = SIMD4(palette.crest, 0)
        return U
    }

    /// The draw pipeline for the map's pass.
    private func pipeline(for pass: MTLRenderPassDescriptor) -> (state: MTLRenderPipelineState, reads: Bool)? {
        guard let device, let p = drawPipeline?.state(for: pass) else { return nil }
        if !p.reads, landTexture == nil { landTexture = Self.makeLandTexture(device: device, land: land) }
        return p
    }

    /// A colour as the map's pass holds it (linear, if the drawable is sRGB).
    static func asDrawn(_ c: SIMD3<Float>, _ pass: MTLRenderPassDescriptor) -> SIMD3<Float> {
        let f = pass.colorAttachments[0].texture?.pixelFormat
        guard f == .bgra8Unorm_srgb || f == .rgba8Unorm_srgb else { return c }
        func lin(_ v: Float) -> Float { v <= 0.04045 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4) }
        return SIMD3(lin(c.x), lin(c.y), lin(c.z))
    }

    static func float(_ m: simd_double4x4) -> simd_float4x4 {
        simd_float4x4(columns: (SIMD4<Float>(m.columns.0), SIMD4<Float>(m.columns.1),
                                SIMD4<Float>(m.columns.2), SIMD4<Float>(m.columns.3)))
    }

    /// Earth-fixed unit vector (+y the north pole, longitude 0 is +x, 90°E is −z).
    static func unit(latitude: Double, longitude: Double) -> SIMD3<Float> {
        let la = latitude * .pi / 180, lo = longitude * .pi / 180
        return SIMD3(Float(cos(la) * cos(lo)), Float(sin(la)), Float(-cos(la) * sin(lo)))
    }

    // MARK: Textures

    static func makeAtlasTexture(device: MTLDevice, atlas: TideAtlas) -> MTLTexture? {
        let d = MTLTextureDescriptor()
        d.textureType = .type2DArray
        d.pixelFormat = .rg16Float
        d.width = atlas.longitudeCount
        d.height = atlas.latitudeCount
        d.arrayLength = min(atlas.constituents.count, maxConstituents)
        d.usage = .shaderRead
        guard let t = device.makeTexture(descriptor: d) else { return nil }
        for i in 0..<d.arrayLength {
            let data = atlas.halfFloatGrid(i)
            data.withUnsafeBytes { raw in
                t.replace(region: MTLRegionMake2D(0, 0, d.width, d.height), mipmapLevel: 0, slice: i,
                          withBytes: raw.baseAddress!, bytesPerRow: d.width * 4, bytesPerImage: data.count)
            }
        }
        return t
    }

    /// The tide evaluated per atlas cell each frame: (η, dη/dt, Σ amplitude, mean speed).
    static func makeFieldTexture(device: MTLDevice, atlas: TideAtlas) -> MTLTexture? {
        let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .rgba16Float, width: atlas.longitudeCount,
                                                         height: atlas.latitudeCount, mipmapped: false)
        d.usage = [.shaderRead, .shaderWrite]
        d.storageMode = .private
        return device.makeTexture(descriptor: d)
    }

    static func makeLandTexture(device: MTLDevice, land: LandMask) -> MTLTexture? {
        let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .r8Unorm, width: land.width, height: land.height, mipmapped: false)
        d.usage = .shaderRead
        guard let t = device.makeTexture(descriptor: d) else { return nil }
        land.pixels.withUnsafeBytes { raw in
            t.replace(region: MTLRegionMake2D(0, 0, land.width, land.height), mipmapLevel: 0, withBytes: raw.baseAddress!, bytesPerRow: land.width)
        }
        return t
    }
}

/// The pipeline of a full-screen pass that recolours the map's water, in the
/// formats of the map's own pass (they can change with the drawable). Apple
/// GPUs read the map's pixel in the shader; elsewhere (an older simulator) the
/// `_masked` function goes by the land mask instead, and is blended.
@MainActor
final class WaterPassPipeline {
    private let device: MTLDevice, library: MTLLibrary, label: String, fragment: String
    private var made: (key: String, state: MTLRenderPipelineState, reads: Bool)?
    private var readsFramebuffer: Bool

    init(device: MTLDevice, library: MTLLibrary, label: String, fragment: String) {
        self.device = device
        self.library = library
        self.label = label
        self.fragment = fragment
        readsFramebuffer = device.supportsFamily(.apple4)
    }

    func state(for pass: MTLRenderPassDescriptor) -> (state: MTLRenderPipelineState, reads: Bool)? {
        guard let colour = pass.colorAttachments[0].texture else { return nil }
        let depth = pass.depthAttachment.texture?.pixelFormat ?? .invalid
        let stencil = pass.stencilAttachment.texture?.pixelFormat ?? .invalid
        let key = "\(colour.pixelFormat.rawValue)|\(colour.sampleCount)|\(depth.rawValue)|\(stencil.rawValue)"
        if let p = made, p.key == key { return (p.state, p.reads) }
        func make(reads: Bool) -> MTLRenderPipelineState? {
            let d = MTLRenderPipelineDescriptor()
            d.label = label
            d.vertexFunction = library.makeFunction(name: "oceantide_vertex")
            d.fragmentFunction = library.makeFunction(name: reads ? fragment : fragment + "_masked")
            d.colorAttachments[0].pixelFormat = colour.pixelFormat
            d.rasterSampleCount = colour.sampleCount
            d.depthAttachmentPixelFormat = depth
            d.stencilAttachmentPixelFormat = stencil
            if !reads {
                let c = d.colorAttachments[0]!
                c.isBlendingEnabled = true
                c.sourceRGBBlendFactor = .one
                c.destinationRGBBlendFactor = .oneMinusSourceAlpha
                c.sourceAlphaBlendFactor = .zero
                c.destinationAlphaBlendFactor = .one
            }
            return try? device.makeRenderPipelineState(descriptor: d)
        }
        if readsFramebuffer, let s = make(reads: true) {
            made = (key, s, true)
        } else if let s = make(reads: false) {
            made = (key, s, false)
        } else {
            return nil
        }
        return made.map { ($0.state, $0.reads) }
    }
}
