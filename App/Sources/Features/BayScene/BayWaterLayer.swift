import MapLibre
import Metal
import QuartzCore
import simd
import TideKit

/// The bay in 3D as a layer of the map: MapLibre owns the camera, the
/// gestures and the frame; this layer draws `BaySceneRenderer` inside it.
///
/// Each frame `preDraw` (before MapLibre's own commands) rebuilds the scene's
/// camera from the map's, and encodes the tide, the particles and the scene
/// offscreen into the map's command buffer; `draw` then lays the result over
/// the map in the map's pass, below the labels. The water fades in with zoom.
@MainActor
final class BayWaterLayer: MLNCustomStyleLayer {
    static let identifier = "bay-water"
    /// The water fades in over these zoom levels.
    static let fadeZooms = 9.8 ... 11.0

    private let model: BaySceneModel
    private var renderer: BaySceneRenderer?
    private var opacity: Float = 0
    private var benchmark: BaySceneBenchmark?
    /// The map is in its dark palette.
    var dark = false
    /// Moves the map's camera (for the benchmark).
    var moveCamera: ((BayCamera) -> Void)?

    init(model: BaySceneModel) {
        self.model = model
        super.init(identifier: Self.identifier)
    }

    static func opacity(zoom: Double) -> Float {
        let t = (zoom - fadeZooms.lowerBound) / (fadeZooms.upperBound - fadeZooms.lowerBound)
        let c = min(max(t, 0), 1)
        return Float(c * c * (3 - 2 * c))
    }

    override func didMove(to mapView: MLNMapView) {
        guard renderer == nil, let mesh = model.mesh, let geometry = model.geometry else { return }
        let device = mapView.backendResource().device ?? MTLCreateSystemDefaultDevice()
        guard let device else { return }
        renderer = BaySceneRenderer(device: device, model: model, mesh: mesh, geometry: geometry)
        if BaySceneBenchmark.isEnabled {
            let b = BaySceneBenchmark(config: "MapLibre · \(mesh.nodeCount) nodes · \(mesh.triangleCount) triangles · \(BaySceneRenderer.particleCount) particles · \(UIDevice.current.model)")
            benchmark = b
            renderer?.benchmark = b
        }
    }

    override func willMove(from mapView: MLNMapView) {
        renderer = nil
    }

    override func preDraw(in mapView: MLNMapView, with context: MLNStyleLayerDrawingContext) {
        opacity = Self.opacity(zoom: context.zoomLevel)
        guard let renderer, let geometry = model.geometry, let cmd = commandBuffer,
              let colour = renderPassDesc?.colorAttachments[0].texture else { opacity = 0; return }
        if let benchmark {
            var c = renderer.camera
            benchmark.step(model: model, camera: &c, now: CACurrentMediaTime(), dt: 1.0 / 60, geometry: geometry)
            if c != renderer.camera { moveCamera?(c) }
        }
        guard opacity > 0, Self.boxInView(mapView) else { opacity = 0; return }
        renderer.dark = dark
        renderer.camera = Self.camera(context, projection: geometry.projection)
        renderer.render(cmd: cmd, viewProjection: Self.viewProjection(context, projection: geometry.projection),
                        size: context.size, pixels: CGSize(width: colour.width, height: colour.height))
    }

    override func draw(in mapView: MLNMapView, with context: MLNStyleLayerDrawingContext) {
        guard opacity > 0, let renderer, let enc = renderEncoder, let pass = renderPassDesc else { return }
        renderer.composite(encoder: enc, pass: pass, opacity: opacity)
    }

    // MARK: The map's camera in scene terms

    /// Whether any of the model's box is on screen.
    static func boxInView(_ mapView: MLNMapView) -> Bool {
        let v = mapView.visibleCoordinateBounds
        return v.sw.latitude < BayCoverage.latitudes.upperBound && v.ne.latitude > BayCoverage.latitudes.lowerBound
            && v.sw.longitude < BayCoverage.longitudes.upperBound && v.ne.longitude > BayCoverage.longitudes.lowerBound
    }

    /// MapLibre's angles arrive in radians (pitch, field of view), whatever the header says.
    private static func radians(_ v: Double, limit: Double) -> Double { v > limit ? v * .pi / 180 : v }

    /// Metres per map point at a latitude and zoom (512-point tiles).
    static func metresPerPoint(latitude: Double, zoom: Double) -> Double {
        cos(latitude * .pi / 180) * 2 * .pi * BayProjection.earthRadius / (512 * pow(2, zoom))
    }

    static func camera(_ c: MLNStyleLayerDrawingContext, projection: BayProjection) -> BayCamera {
        var cam = BayCamera()
        let fov = radians(Double(c.fieldOfView), limit: .pi)
        let pitch = radians(Double(c.pitch), limit: 1.6)
        let toCentre = 0.5 * Double(c.size.height) / tan(fov / 2)
        cam.target = projection.point(latitude: c.centerCoordinate.latitude, longitude: c.centerCoordinate.longitude)
        cam.distance = toCentre * metresPerPoint(latitude: c.centerCoordinate.latitude, zoom: c.zoomLevel)
        cam.pitch = pitch
        cam.fieldOfView = fov
        cam.heading = c.direction * .pi / 180
        return cam
    }

    /// Scene metres (Mercator about the model's centre, +y north, z up in
    /// metres) to the map's clip space. The map's matrix takes world points at
    /// the current zoom (x east, y south from the north-west corner) and z in
    /// metres; it's composed in Double so it holds at street zoom.
    static func viewProjection(_ c: MLNStyleLayerDrawingContext, projection p: BayProjection) -> simd_float4x4 {
        let m = c.projectionMatrix
        let proj = simd_double4x4(columns: (SIMD4(m.m00, m.m01, m.m02, m.m03), SIMD4(m.m10, m.m11, m.m12, m.m13),
                                            SIMD4(m.m20, m.m21, m.m22, m.m23), SIMD4(m.m30, m.m31, m.m32, m.m33)))
        let world = 512 * pow(2, c.zoomLevel)
        let ox = (p.longitude0 + 180) / 360 * world
        let oy = (1 - BayProjection.mercatorY(p.latitude0) / .pi) / 2 * world
        let k = world / (2 * .pi * p.metresPerRadian)
        let model = simd_double4x4(columns: (SIMD4(k, 0, 0, 0), SIMD4(0, -k, 0, 0), SIMD4(0, 0, 1, 0), SIMD4(ox, oy, 0, 1)))
        let m2 = proj * model
        return simd_float4x4(columns: (SIMD4<Float>(m2.columns.0), SIMD4<Float>(m2.columns.1),
                                       SIMD4<Float>(m2.columns.2), SIMD4<Float>(m2.columns.3)))
    }
}
