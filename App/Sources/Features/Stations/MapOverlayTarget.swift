import Metal

/// An offscreen scene drawn into the map's command buffer and laid over the
/// map in its render pass: what the bay's water (`BayWaterLayer`) draws
/// into. Its own MSAA and depth (both memoryless, in tile
/// memory) resolve to a private texture at the map's drawable size; the
/// composite lays it over the map, premultiplied, at an opacity.
@MainActor
final class MapOverlayTarget {
    static let colourFormat = MTLPixelFormat.bgra8Unorm
    static let depthFormat = MTLPixelFormat.depth32Float

    let device: MTLDevice
    let sampleCount: Int
    /// The scene's pass: clears colour (to `clearColour`) and depth.
    let pass = MTLRenderPassDescriptor()
    private let library: MTLLibrary
    private let depthIgnore: MTLDepthStencilState
    private var textures: (colour: MTLTexture, resolved: MTLTexture, depth: MTLTexture)?
    /// For laying the scene over the map, by the map pass's formats.
    private var compositePipeline: (key: String, state: MTLRenderPipelineState)?

    init?(device: MTLDevice, library: MTLLibrary, sampleCount: Int, clearColour: MTLClearColor = MTLClearColor(red: 0, green: 0, blue: 0, alpha: 0)) {
        let d = MTLDepthStencilDescriptor()
        d.depthCompareFunction = .always
        d.isDepthWriteEnabled = false
        guard let ignore = device.makeDepthStencilState(descriptor: d) else { return nil }
        self.device = device
        self.library = library
        self.sampleCount = sampleCount
        depthIgnore = ignore
        pass.colorAttachments[0].loadAction = .clear
        pass.colorAttachments[0].clearColor = clearColour
        pass.colorAttachments[0].storeAction = sampleCount > 1 ? .multisampleResolve : .store
        pass.depthAttachment.loadAction = .clear
        pass.depthAttachment.clearDepth = 1
        pass.depthAttachment.storeAction = .dontCare
    }

    var clearColour: MTLClearColor {
        get { pass.colorAttachments[0].clearColor }
        set { pass.colorAttachments[0].clearColor = newValue }
    }

    /// Sizes the textures to the map's drawable. Returns nil if they can't be
    /// made, otherwise whether they were (re)made.
    func ensure(width: Int, height: Int) -> Bool? {
        if let t = textures, t.resolved.width == width, t.resolved.height == height { return false }
        guard width > 0, height > 0 else { return nil }
        func texture(_ format: MTLPixelFormat, samples: Int, usage: MTLTextureUsage, storage: MTLStorageMode) -> MTLTexture? {
            let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: format, width: width, height: height, mipmapped: false)
            d.textureType = samples > 1 ? .type2DMultisample : .type2D
            d.sampleCount = samples
            d.usage = usage
            d.storageMode = storage
            return device.makeTexture(descriptor: d)
        }
        guard let resolved = texture(Self.colourFormat, samples: 1, usage: [.renderTarget, .shaderRead], storage: .private),
              let depth = texture(Self.depthFormat, samples: sampleCount, usage: .renderTarget, storage: .memoryless) else { return nil }
        let colour = sampleCount > 1 ? texture(Self.colourFormat, samples: sampleCount, usage: .renderTarget, storage: .memoryless) : resolved
        guard let colour else { return nil }
        textures = (colour, resolved, depth)
        pass.colorAttachments[0].texture = colour
        pass.colorAttachments[0].resolveTexture = sampleCount > 1 ? resolved : nil
        pass.depthAttachment.texture = depth
        return true
    }

    /// Lays the offscreen scene over the map, inside the map's render pass.
    func composite(encoder enc: MTLRenderCommandEncoder, pass mapPass: MTLRenderPassDescriptor, opacity: Float, label: String) {
        guard let t = textures, let colour = mapPass.colorAttachments[0].texture else { return }
        let depth = mapPass.depthAttachment.texture?.pixelFormat ?? .invalid
        let stencil = mapPass.stencilAttachment.texture?.pixelFormat ?? .invalid
        let key = "\(colour.pixelFormat.rawValue)|\(colour.sampleCount)|\(depth.rawValue)|\(stencil.rawValue)"
        if compositePipeline?.key != key {
            let d = MTLRenderPipelineDescriptor()
            d.vertexFunction = library.makeFunction(name: "composite_vertex")
            d.fragmentFunction = library.makeFunction(name: "composite_fragment")
            d.colorAttachments[0].pixelFormat = colour.pixelFormat
            d.rasterSampleCount = colour.sampleCount
            d.depthAttachmentPixelFormat = depth
            d.stencilAttachmentPixelFormat = stencil
            let c = d.colorAttachments[0]!
            c.isBlendingEnabled = true
            c.sourceRGBBlendFactor = .one
            c.destinationRGBBlendFactor = .oneMinusSourceAlpha
            c.sourceAlphaBlendFactor = .one
            c.destinationAlphaBlendFactor = .oneMinusSourceAlpha
            guard let state = try? device.makeRenderPipelineState(descriptor: d) else { return }
            compositePipeline = (key, state)
        }
        guard let state = compositePipeline?.state else { return }
        var o = opacity
        enc.pushDebugGroup(label)
        enc.setRenderPipelineState(state)
        enc.setDepthStencilState(depthIgnore)
        enc.setCullMode(.none)
        enc.setFragmentTexture(t.resolved, index: 0)
        enc.setFragmentBytes(&o, length: 4, index: 0)
        enc.drawPrimitives(type: .triangle, vertexStart: 0, vertexCount: 3)
        enc.popDebugGroup()
    }
}
