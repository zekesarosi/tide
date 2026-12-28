import MapLibre
import SwiftUI
import TideKit

/// What the map is showing, published to SwiftUI when the camera settles
/// (and, throttled, while it moves).
struct MapViewport: Equatable {
    var center = CLLocationCoordinate2D(latitude: 37.5, longitude: -96)
    var zoom = 3.0
    var bounds = MLNCoordinateBounds(sw: CLLocationCoordinate2D(latitude: 20, longitude: -130),
                                     ne: CLLocationCoordinate2D(latitude: 55, longitude: -60))

    static func == (a: MapViewport, b: MapViewport) -> Bool {
        a.center.latitude == b.center.latitude && a.center.longitude == b.center.longitude && a.zoom == b.zoom
    }

    /// Latitude shown top to bottom (approximately, ignoring pitch).
    var latitudeSpan: Double { bounds.ne.latitude - bounds.sw.latitude }

    func intersects(latitudes: ClosedRange<Double>, longitudes: ClosedRange<Double>) -> Bool {
        bounds.sw.latitude < latitudes.upperBound && bounds.ne.latitude > latitudes.lowerBound
            && bounds.sw.longitude < longitudes.upperBound && bounds.ne.longitude > longitudes.lowerBound
    }
}

/// A bay station's disc on the map, by NOAA code.
struct BayDiscState: Equatable {
    var code: String
    var name: String
    var latitude: Double
    var longitude: Double
    var fraction: Double
    var rising: Bool
    var atHigh: Bool
}

/// Drives the MapLibre map from SwiftUI: camera moves, the station and bay
/// layers, and the bay's water layer. Owned by the Map tab.
@MainActor
@Observable
final class TideMapController: NSObject, MLNMapViewDelegate {
    private(set) var viewport = MapViewport()
    private(set) var styleLoaded = false
    /// A station marker tapped (station id), a bay disc (NOAA code), or the water (scene metres, via `onWater`).
    var onStation: ((String) -> Void)?
    var onBayStation: ((String) -> Void)?
    var onWater: ((CLLocationCoordinate2D) -> Void)?
    var onEmptyTap: (() -> Void)?
    /// The ocean tapped while the ocean tide shows (latitude, longitude).
    var onOceanTide: ((Double, Double) -> Void)?

    @ObservationIgnored weak var mapView: MLNMapView?
    @ObservationIgnored private var waterLayer: BayWaterLayer?
    @ObservationIgnored private var stations: [Station] = []
    @ObservationIgnored private var bayDiscs: [BayDiscState] = []
    @ObservationIgnored private var selectedStation: String?
    @ObservationIgnored private var selectedBay: String?
    @ObservationIgnored private var dark = false
    @ObservationIgnored private var lastPublish: CFTimeInterval = 0
    @ObservationIgnored private var displayLink: CADisplayLink?
    @ObservationIgnored private var animating: () -> Bool = { false }
    @ObservationIgnored private var waterModel: BaySceneModel?
    @ObservationIgnored private var oceanLayer: OceanTideLayer?
    @ObservationIgnored private var oceanModel: OceanTideModel?
    @ObservationIgnored private var showsOceanTide = false
    @ObservationIgnored private var seaLayer: SeaHeightLayer?
    @ObservationIgnored private var seaHeight: PacificSeaHeight?
    @ObservationIgnored private var seaFrame = 0
    @ObservationIgnored private var showsSeaHeight = false

    static let lightStyle = URL(string: "https://tiles.openfreemap.org/styles/positron")!
    static let bayCodes = Set(SFBay.stations.map(\.code))
    /// From here in, the bay's stations are discs that follow the tide.
    static let discZoom = 7.0

    // MARK: Camera

    func fly(to c: CLLocationCoordinate2D, zoom: Double, pitch: Double = 0, heading: Double = 0, duration: TimeInterval = 1.2) {
        guard let m = mapView else { return }
        let altitude = MLNAltitudeForZoomLevel(zoom, pitch, c.latitude, m.bounds.size)
        let camera = MLNMapCamera(lookingAtCenter: c, altitude: altitude, pitch: pitch, heading: heading)
        if duration <= 0 { m.setCamera(camera, animated: false) } else { m.fly(to: camera, withDuration: duration, completionHandler: nil) }
    }

    /// Fits a region flat and north up, inside `padding` (points from each edge).
    /// Worked out here: MapLibre's own fit keeps the current tilt, which from
    /// the 3D water zooms far out.
    func show(region r: MLNCoordinateBounds, padding: UIEdgeInsets = .zero, duration: TimeInterval = 0.9) {
        guard let m = mapView, m.bounds.width > 0 else { return }
        func y(_ lat: Double) -> Double { BayProjection.mercatorY(lat) / (2 * .pi) } // world fraction
        let w = max(Double(m.bounds.width - padding.left - padding.right), 50)
        let h = max(Double(m.bounds.height - padding.top - padding.bottom), 50)
        let spanX = (r.ne.longitude - r.sw.longitude) / 360, spanY = y(r.ne.latitude) - y(r.sw.latitude)
        let zoom = log2(min(w / (512 * spanX), h / (512 * spanY)))
        // Centre the region in the padded rectangle: shift the map's centre by half the padding difference.
        let world = 512 * pow(2, zoom)
        let cx = (r.sw.longitude + r.ne.longitude) / 2 + Double(padding.right - padding.left) / 2 / world * 360
        let cyFrac = (y(r.ne.latitude) + y(r.sw.latitude)) / 2 - Double(padding.bottom - padding.top) / 2 / world
        let cy = atan(sinh(cyFrac * 2 * .pi)) * 180 / .pi
        fly(to: CLLocationCoordinate2D(latitude: cy, longitude: cx), zoom: zoom, duration: duration)
    }

    func followUser() {
        mapView?.setUserTrackingMode(.follow, animated: true, completionHandler: nil)
    }

    /// Moves the camera to where the bay scene's camera would be (the benchmark).
    func move(to camera: BayCamera, projection: BayProjection) {
        guard let m = mapView else { return }
        let c = projection.coordinate(camera.target)
        let cam = MLNMapCamera(lookingAtCenter: CLLocationCoordinate2D(latitude: c.latitude, longitude: c.longitude),
                               altitude: camera.distance * cos(camera.pitch), pitch: camera.pitch * 180 / .pi,
                               heading: camera.heading * 180 / .pi)
        m.setCamera(cam, animated: false)
    }

    // MARK: Content

    func setStations(_ s: [Station]) {
        guard s.count != stations.count || s.first?.id != stations.first?.id else { return }
        stations = s
        updateStationSource()
    }

    func select(station id: String?) {
        guard id != selectedStation else { return }
        selectedStation = id
        (mapView?.style?.layer(withIdentifier: "station-selected") as? MLNCircleStyleLayer)?.predicate =
            NSPredicate(format: "id == %@", id ?? "-")
    }

    func setBay(_ discs: [BayDiscState], selected: String?) {
        guard discs != bayDiscs || selected != selectedBay else { return }
        bayDiscs = discs
        selectedBay = selected
        updateBaySource()
    }

    func setDark(_ on: Bool) {
        guard on != dark else { return }
        dark = on
        oceanLayer?.palette = on ? .dark : .light
        // Reload rather than un-paint: `didFinishLoading` repaints and re-adds everything.
        if styleLoaded { mapView?.styleURL = Self.lightStyle }
    }

    /// Adds the bay's water layer once the 3D model is loaded.
    func attachWater(model: BaySceneModel, animating: @escaping () -> Bool) {
        self.animating = animating
        waterModel = model
        guard waterLayer == nil, model.phase == .ready, let style = mapView?.style else { return }
        let layer = BayWaterLayer(model: model)
        layer.dark = dark
        layer.moveCamera = { [weak self] cam in
            if let p = model.geometry?.projection { self?.move(to: cam, projection: p) }
        }
        if let water = style.layer(withIdentifier: "water") { style.insertLayer(layer, above: water) } else { style.addLayer(layer) }
        waterLayer = layer
        startDisplayLink()
    }

    // MARK: The ocean tide

    /// Adds the ocean tide over the map's water once the atlas is loaded.
    func attachOceanTide(model: OceanTideModel) {
        oceanModel = model
        guard oceanLayer == nil, model.phase == .ready, let atlas = model.atlas, let land = model.land,
              let style = mapView?.style else { return }
        let layer = OceanTideLayer(model: model, atlas: atlas, land: land)
        layer.palette = dark ? .dark : .light
        layer.isVisible = showsOceanTide
        if let water = style.layer(withIdentifier: "water") { style.insertLayer(layer, above: water) } else { style.addLayer(layer) }
        oceanLayer = layer
        startDisplayLink()
    }

    func setOceanTide(visible: Bool) {
        showsOceanTide = visible
        oceanLayer?.isVisible = visible
    }

    // MARK: Satellite sea height

    func attachSeaHeight(_ pacific: PacificSeaHeight) {
        seaHeight = pacific
        guard seaLayer == nil, let style = mapView?.style else { return }
        let layer = SeaHeightLayer(pacific: pacific, frame: seaFrame)
        layer.palette = dark ? .dark : .light
        layer.isVisible = showsSeaHeight
        if let water = style.layer(withIdentifier: "water") { style.insertLayer(layer, above: water) } else { style.addLayer(layer) }
        seaLayer = layer
    }

    func setSeaHeight(visible: Bool, frame: Int) {
        showsSeaHeight = visible
        seaFrame = frame
        seaLayer?.isVisible = visible
        seaLayer?.frame = frame
    }

    /// The ocean tide shows on screen (on, and not zoomed in past it).
    private var oceanTideShowing: Bool {
        guard showsOceanTide, oceanLayer != nil, let m = mapView else { return false }
        return OceanTideLayer.opacity(zoom: m.zoomLevel) > 0
    }

    /// Redraws the map each display frame while the water is on screen and moving.
    private func startDisplayLink() {
        guard displayLink == nil else { return }
        let link = CADisplayLink(target: self, selector: #selector(tick))
        link.preferredFrameRateRange = CAFrameRateRange(minimum: 30, maximum: 60, preferred: 60)
        link.add(to: .main, forMode: .common)
        displayLink = link
    }

    @objc private func tick() {
        guard let m = mapView else { return }
        if let layer = waterLayer {
            let visible = BayWaterLayer.opacity(zoom: m.zoomLevel) > 0 && BayWaterLayer.boxInView(m)
            if visible && animating() { layer.setNeedsDisplay() }
        }
        if let layer = oceanLayer, let model = oceanModel, model.playing, oceanTideShowing { layer.setNeedsDisplay() }
    }

    func stop() {
        displayLink?.invalidate()
        displayLink = nil
    }

    func resume() {
        if waterLayer != nil || oceanLayer != nil { startDisplayLink() }
    }

    // MARK: MLNMapViewDelegate

    // MapLibre calls its delegate on the main thread.
    nonisolated func mapView(_ mapView: MLNMapView, didFinishLoading style: MLNStyle) {
        MainActor.assumeIsolated { styleDidLoad(mapView, style: style) }
    }

    nonisolated func mapViewRegionIsChanging(_ mapView: MLNMapView) {
        MainActor.assumeIsolated { publish(mapView, force: false) }
    }

    nonisolated func mapView(_ mapView: MLNMapView, regionDidChangeAnimated animated: Bool) {
        MainActor.assumeIsolated { publish(mapView, force: true) }
    }

    private func styleDidLoad(_ mapView: MLNMapView, style: MLNStyle) {
        MapPalette.apply(dark ? .dark : .light, to: style)
        BayDiscImages.register(in: style)
        addStationLayers(to: style)
        addBayLayers(to: style)
        waterLayer = nil
        if let model = waterModel { attachWater(model: model, animating: animating) }
        // A reloaded style (dark mode) drops the ocean tide with everything else.
        oceanLayer = nil
        if let model = oceanModel { attachOceanTide(model: model) }
        seaLayer = nil
        if let p = seaHeight { attachSeaHeight(p) }
        styleLoaded = true
        publish(mapView, force: true)
    }


    private func publish(_ m: MLNMapView, force: Bool) {
        let now = CACurrentMediaTime()
        guard force || now - lastPublish > 0.25 else { return }
        lastPublish = now
        let v = MapViewport(center: m.centerCoordinate, zoom: m.zoomLevel, bounds: m.visibleCoordinateBounds)
        if v != viewport { viewport = v }
    }

    // MARK: Taps

    @objc func handleTap(_ g: UITapGestureRecognizer) {
        guard let m = mapView, g.state == .ended else { return }
        let p = g.location(in: m)
        let hit = CGRect(x: p.x - 22, y: p.y - 22, width: 44, height: 44)
        if let f = m.visibleFeatures(in: hit, styleLayerIdentifiers: ["bay-discs"]).first,
           let code = f.attribute(forKey: "code") as? String {
            onBayStation?(code)
            return
        }
        if let cluster = m.visibleFeatures(in: hit, styleLayerIdentifiers: ["station-clusters"]).first {
            fly(to: cluster.coordinate, zoom: m.zoomLevel + 2, pitch: m.camera.pitch, heading: m.direction, duration: 0.5)
            return
        }
        let ids: Set<String> = ["station-harbor", "station-table", "station-other", "station-harbor-bay", "station-table-bay", "station-other-bay"]
        if let f = m.visibleFeatures(in: hit, styleLayerIdentifiers: ids).first, let id = f.attribute(forKey: "id") as? String {
            onStation?(id)
            return
        }
        let c = m.convert(p, toCoordinateFrom: m)
        if BayWaterLayer.opacity(zoom: m.zoomLevel) > 0.5,
           BayCoverage.contains(latitude: c.latitude, longitude: c.longitude) {
            onWater?(c)
        } else if oceanTideShowing, OceanTideLayer.opacity(zoom: m.zoomLevel) > 0.5 {
            onOceanTide?(c.latitude, c.longitude)
        } else {
            onEmptyTap?()
        }
    }

    // MARK: Layers

    private func addStationLayers(to style: MLNStyle) {
        let source = MLNShapeSource(identifier: "stations", features: [], options: [
            .clustered: true, .clusterRadius: 34, .maximumZoomLevelForClustering: 7,
        ])
        style.addSource(source)
        // The bay's stations aren't clustered: below `discZoom` they're plain markers, then discs.
        let baySource = MLNShapeSource(identifier: "bay-stations", features: [], options: nil)
        style.addSource(baySource)
        let clusters = MLNCircleStyleLayer(identifier: "station-clusters", source: source)
        clusters.predicate = NSPredicate(format: "cluster == YES")
        clusters.circleColor = NSExpression(forConstantValue: UIColor(Theme.harbor).withAlphaComponent(0.85))
        clusters.circleRadius = NSExpression(format: "mgl_step:from:stops:(point_count, 11, %@)", [10: 14, 50: 18, 200: 22])
        clusters.circleStrokeColor = NSExpression(forConstantValue: UIColor.white)
        clusters.circleStrokeWidth = NSExpression(forConstantValue: 1.5)
        style.addLayer(clusters)
        let counts = MLNSymbolStyleLayer(identifier: "station-cluster-counts", source: source)
        counts.predicate = NSPredicate(format: "cluster == YES")
        counts.text = NSExpression(format: "CAST(point_count, 'NSString')")
        counts.textFontNames = NSExpression(forConstantValue: ["Noto Sans Bold"])
        counts.textFontSize = NSExpression(forConstantValue: 11)
        counts.textColor = NSExpression(forConstantValue: UIColor.white)
        counts.textAllowsOverlap = NSExpression(forConstantValue: true)
        style.addLayer(counts)

        // The bay's own stations are drawn as discs from zoom 7, so their plain markers stop there.
        func dots(_ id: String, kind: String, colour: Color) {
            for bay in [false, true] {
                let l = MLNCircleStyleLayer(identifier: bay ? id + "-bay" : id, source: bay ? baySource : source)
                l.predicate = NSPredicate(format: "cluster != YES AND kind == %@", kind)
                l.circleColor = NSExpression(forConstantValue: UIColor(colour))
                l.circleRadius = NSExpression(format: "mgl_interpolate:withCurveType:parameters:stops:($zoomLevel, 'linear', nil, %@)", [3: 3.5, 10: 6.5])
                l.circleStrokeColor = NSExpression(forConstantValue: UIColor.white)
                l.circleStrokeWidth = NSExpression(forConstantValue: 1.2)
                if bay { l.maximumZoomLevel = Float(Self.discZoom) }
                style.addLayer(l)
            }
        }
        dots("station-harbor", kind: "harbor", colour: Theme.harbor)
        dots("station-table", kind: "table", colour: Theme.tideTable)
        dots("station-other", kind: "other", colour: Theme.ink.opacity(0.7))
        let selected = MLNCircleStyleLayer(identifier: "station-selected", source: source)
        selected.predicate = NSPredicate(format: "id == %@", selectedStation ?? "-")
        selected.circleColor = NSExpression(forConstantValue: UIColor.clear)
        selected.circleRadius = NSExpression(forConstantValue: 11)
        selected.circleStrokeColor = NSExpression(forConstantValue: UIColor(Theme.swell))
        selected.circleStrokeWidth = NSExpression(forConstantValue: 3)
        style.addLayer(selected)
        let names = MLNSymbolStyleLayer(identifier: "station-names", source: source)
        names.predicate = NSPredicate(format: "cluster != YES")
        names.minimumZoomLevel = 9
        names.text = NSExpression(forKeyPath: "name")
        names.textFontNames = NSExpression(forConstantValue: ["Noto Sans Regular"])
        names.textFontSize = NSExpression(forConstantValue: 11)
        names.textOffset = NSExpression(forConstantValue: NSValue(cgVector: CGVector(dx: 0, dy: 1.1)))
        names.textAnchor = NSExpression(forConstantValue: "top")
        names.textColor = NSExpression(forConstantValue: dark ? UIColor(white: 0.88, alpha: 1) : UIColor(Theme.ink))
        names.textHaloColor = NSExpression(forConstantValue: dark ? UIColor(red: 0.04, green: 0.09, blue: 0.13, alpha: 0.9) : UIColor.white.withAlphaComponent(0.85))
        names.textHaloWidth = NSExpression(forConstantValue: 1.2)
        names.textOptional = NSExpression(forConstantValue: true)
        style.addLayer(names)
        updateStationSource()
    }

    private func addBayLayers(to style: MLNStyle) {
        let source = MLNShapeSource(identifier: "bay-discs", features: [], options: nil)
        style.addSource(source)
        let discs = MLNSymbolStyleLayer(identifier: "bay-discs", source: source)
        discs.minimumZoomLevel = Float(Self.discZoom)
        discs.iconImageName = NSExpression(forKeyPath: "icon")
        // Smaller with the whole bay in view, where they crowd; full size closer in.
        discs.iconScale = NSExpression(format: "mgl_interpolate:withCurveType:parameters:stops:($zoomLevel, 'linear', nil, %@)",
                                       [7: NSExpression(format: "TERNARY(selected == YES, 0.95, 0.72)"),
                                        10: NSExpression(format: "TERNARY(selected == YES, 1.25, 1.0)")])
        discs.iconAllowsOverlap = NSExpression(forConstantValue: true)
        discs.text = NSExpression(forKeyPath: "name")
        discs.textFontNames = NSExpression(forConstantValue: ["Noto Sans Bold"])
        discs.textFontSize = NSExpression(format: "mgl_interpolate:withCurveType:parameters:stops:($zoomLevel, 'linear', nil, %@)", [7: 10, 11: 12])
        discs.textOffset = NSExpression(forConstantValue: NSValue(cgVector: CGVector(dx: 0, dy: 1.3)))
        discs.textPadding = NSExpression(forConstantValue: 4)
        discs.textAnchor = NSExpression(forConstantValue: "top")
        discs.textColor = NSExpression(forConstantValue: dark ? UIColor(white: 0.9, alpha: 1) : UIColor(red: 0.13, green: 0.27, blue: 0.38, alpha: 1))
        discs.textHaloColor = NSExpression(forConstantValue: dark ? UIColor(red: 0.04, green: 0.09, blue: 0.13, alpha: 0.9) : UIColor.white.withAlphaComponent(0.9))
        discs.textHaloWidth = NSExpression(forConstantValue: 1.4)
        discs.textOptional = NSExpression(forConstantValue: true)
        style.addLayer(discs)
        updateBaySource()
    }

    private func updateStationSource() {
        guard let source = mapView?.style?.source(withIdentifier: "stations") as? MLNShapeSource,
              let baySource = mapView?.style?.source(withIdentifier: "bay-stations") as? MLNShapeSource else { return }
        func isBay(_ s: Station) -> Bool { s.source == .noaaCoops && Self.bayCodes.contains(s.code) }
        func features(_ list: [Station]) -> [MLNPointFeature] { list.map { s in
            let f = MLNPointFeature()
            f.coordinate = CLLocationCoordinate2D(latitude: s.latitude, longitude: s.longitude)
            let kind = switch s.source {
            case .noaaCoops: s.isTidal ? "harbor" : "table"
            case .dfoIWLS, .ukAdmiralty: "other"
            default: "table"
            }
            f.attributes = ["id": s.id, "name": s.name, "kind": kind]
            return f
        } }
        source.shape = MLNShapeCollectionFeature(shapes: features(stations.filter { !isBay($0) }))
        baySource.shape = MLNShapeCollectionFeature(shapes: features(stations.filter(isBay)))
    }

    private func updateBaySource() {
        guard let source = mapView?.style?.source(withIdentifier: "bay-discs") as? MLNShapeSource else { return }
        source.shape = MLNShapeCollectionFeature(shapes: bayDiscs.map { d in
            let f = MLNPointFeature()
            f.coordinate = CLLocationCoordinate2D(latitude: d.latitude, longitude: d.longitude)
            f.attributes = ["code": d.code, "name": d.name, "selected": d.code == selectedBay,
                            "icon": BayDiscImages.name(fraction: d.fraction, rising: d.rising, atHigh: d.atHigh)]
            return f
        })
    }
}

// MARK: - The view

/// MapLibre's map view in SwiftUI. Everything it shows is driven through `TideMapController`.
struct TideMap: UIViewRepresentable {
    let controller: TideMapController

    func makeUIView(context: Context) -> MLNMapView {
        let m = MLNMapView(frame: .zero, styleURL: TideMapController.lightStyle)
        m.delegate = controller
        m.showsUserLocation = true
        m.compassViewPosition = .topRight
        // The panels own the bottom of the screen: OpenStreetMap's credit sits
        // top left, opposite the compass, and MapLibre's logo (optional) goes.
        m.logoView.isHidden = true
        m.attributionButtonPosition = .topLeft
        m.attributionButton.tintColor = UIColor(Theme.inkSecondary)
        m.maximumPitch = 66
        m.setCenter(CLLocationCoordinate2D(latitude: 37.5, longitude: -96), zoomLevel: 2.6, animated: false)
        // Station and water taps; the map's own double-tap zoom still wins.
        let tap = UITapGestureRecognizer(target: controller, action: #selector(TideMapController.handleTap(_:)))
        for g in m.gestureRecognizers ?? [] where (g as? UITapGestureRecognizer)?.numberOfTapsRequired == 2 {
            tap.require(toFail: g)
        }
        m.addGestureRecognizer(tap)
        controller.mapView = m
        return m
    }

    func updateUIView(_ m: MLNMapView, context: Context) {}

    static func dismantleUIView(_ m: MLNMapView, coordinator: ()) {}
}

// MARK: - Bay disc icons

/// The map's bay discs as images: the app's `WaterDisc` at 11 fill levels,
/// rising or falling, and ringed at high water.
@MainActor
enum BayDiscImages {
    static let levels = 10

    static func name(fraction: Double, rising: Bool, atHigh: Bool) -> String {
        if atHigh { return "bay-disc-high-\(rising ? "r" : "f")" }
        return "bay-disc-\(Int((min(max(fraction, 0), 1) * Double(levels)).rounded()))-\(rising ? "r" : "f")"
    }

    static func register(in style: MLNStyle) {
        func render(_ v: some View) -> UIImage? {
            let r = ImageRenderer(content: v.environment(\.colorScheme, .light))
            r.scale = UIScreen.main.scale
            return r.uiImage
        }
        for rising in [true, false] {
            for i in 0...levels {
                let disc = WaterDisc(fraction: Double(i) / Double(levels), rising: rising, atHigh: false, size: 20).frame(width: 34, height: 34)
                if let img = render(disc) { style.setImage(img, forName: name(fraction: Double(i) / Double(levels), rising: rising, atHigh: false)) }
            }
            let high = WaterDisc(fraction: 1, rising: rising, atHigh: true, size: 20).frame(width: 34, height: 34)
            if let img = render(high) { style.setImage(img, forName: name(fraction: 1, rising: rising, atHigh: true)) }
        }
    }
}

// MARK: - Palette

/// The basemap's colours: OpenFreeMap Positron with its water tinted to sit
/// with the bay's 3D water, neighbourhood labels and shields off, and in dark
/// mode repainted to match the app's dark theme.
enum MapPalette {
    case light, dark

    /// The water fill, and the land under it (Positron's background, and ours in dark mode).
    static let lightWater: UInt32 = 0xBDD4E2, lightLand: UInt32 = 0xF2F3F0
    static let darkWater: UInt32 = 0x10293A, darkLand: UInt32 = 0x1A262E

    @MainActor
    static func apply(_ p: MapPalette, to style: MLNStyle) {
        for l in style.layers {
            let id = l.identifier
            if id.hasPrefix("station") || id.hasPrefix("bay-") { continue }
            if id == "airport" || id.hasPrefix("highway-shield") || id == "road_shield_us" || id == "label_other" {
                l.isVisible = false
            }
            func c(_ hex: UInt32) -> NSExpression {
                NSExpression(forConstantValue: UIColor(red: CGFloat(hex >> 16 & 0xFF) / 255, green: CGFloat(hex >> 8 & 0xFF) / 255,
                                                       blue: CGFloat(hex & 0xFF) / 255, alpha: 1))
            }
            guard p == .dark else {
                switch l {
                case let f as MLNFillStyleLayer where id == "water": f.fillColor = c(lightWater)
                case let line as MLNLineStyleLayer where id == "waterway": line.lineColor = c(0xAECBDC)
                case let s as MLNSymbolStyleLayer where id.hasPrefix("water"):
                    s.textColor = c(0x3F6A86)
                case let s as MLNSymbolStyleLayer where id.hasPrefix("label_"):
                    s.textColor = c(0x39434B)
                    s.textHaloColor = NSExpression(forConstantValue: UIColor.white.withAlphaComponent(0.9))
                default: break
                }
                continue
            }
            switch l {
            case let b as MLNBackgroundStyleLayer: b.backgroundColor = c(darkLand)
            case let f as MLNFillStyleLayer:
                if id.contains("water") { f.fillColor = c(darkWater) }
                else if id.contains("park") || id.contains("wood") || id.contains("landcover") { f.fillColor = c(0x1E2E2A) }
                else if id.contains("building") { f.fillColor = c(0x25323B) }
                else { f.fillColor = c(0x1D2A32) }
            case let line as MLNLineStyleLayer:
                if id.contains("water") { line.lineColor = c(0x10293A) }
                else if id.contains("boundary") { line.lineColor = c(0x3E5060) }
                else if id.contains("casing") { line.lineColor = c(0x1A262E) }
                else { line.lineColor = c(id.contains("motorway") ? 0x3A4C58 : 0x2E3D47) }
            case let s as MLNSymbolStyleLayer:
                s.textColor = c(id.contains("water") ? 0x7FA9C6 : 0xC9D6DE)
                s.textHaloColor = c(0x0B1820)
            default: break
            }
        }
    }
}
