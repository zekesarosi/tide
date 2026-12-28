import MapLibre
import SwiftUI
import TideKit

/// Every station on one map (MapLibre, OpenFreeMap tiles). Zoomed in on San
/// Francisco Bay, the bay's stations become discs that fill and drain with the
/// tide, and a panel plays the tidal day. Zoomed in further, over the Golden
/// Gate and the Central Bay, the bay's water itself grows out of the map in 3D
/// (`BayWaterLayer`): the seafloor, the tide's level and the currents drifting,
/// under the map's own camera and gestures. With the ocean tide on, the map's
/// water worldwide shows the tide on the clock (`OceanTideLayer`), and a panel
/// plays it.
struct StationMapView: View {
    @Environment(AppEnvironment.self) private var env
    @Environment(AppSettings.self) private var settings
    @Environment(StationStore.self) private var store
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var colorScheme

    @State private var map = TideMapController()
    @State private var selectedID: String?
    @State private var onScreen = false
    @State private var placedOnUser = false

    // The bay
    @State private var baySelected = SFBay.defaultComparisonCode
    @State private var clock = BayClock(time: Date())
    @State private var showingBayDetails = false
    // The bay's water
    @State private var scene = BaySceneModel()
    @State private var live = BayLiveStore()
    @State private var sceneStation = false
    // The ocean tide, worldwide
    @State private var ocean = OceanTideModel()
    @AppStorage("showsOceanTide") private var oceanTideOn = false
    // The satellites' sea height over the Pacific
    @AppStorage("showsSeaHeight") private var seaHeightOn = false
    /// The frame shown; nil: the latest.
    @State private var seaPosition: Double?

    private var bay: BayModel { env.bay }
    private var viewport: MapViewport { map.viewport }

    /// The whole bay, Point Reyes to Carquinez and the South Bay.
    static let bayRegion = MLNCoordinateBounds(sw: CLLocationCoordinate2D(latitude: 37.135, longitude: -123.075),
                                               ne: CLLocationCoordinate2D(latitude: 38.185, longitude: -121.925))

    /// What "SF Bay" frames: the water itself, Golden Gate to Carquinez and the South Bay.
    static let bayFrame = MLNCoordinateBounds(sw: CLLocationCoordinate2D(latitude: 37.44, longitude: -122.53),
                                              ne: CLLocationCoordinate2D(latitude: 38.09, longitude: -121.93))

    /// The bay panel shows when the map is on the bay, closely enough for its
    /// stations to read as separate discs.
    private var inBay: Bool {
        let b = Self.bayRegion, c = viewport.center
        return (b.sw.latitude ... b.ne.latitude).contains(c.latitude) && (b.sw.longitude ... b.ne.longitude).contains(c.longitude)
            && viewport.zoom >= TideMapController.discZoom
    }

    /// The water's panel takes over once the 3D water has faded in.
    private var waterOn: Bool {
        BayWaterLayer.opacity(zoom: viewport.zoom) > 0.5
            && viewport.intersects(latitudes: BayCoverage.latitudes, longitudes: BayCoverage.longitudes)
    }

    /// The ocean tide's panel shows while the tide is on screen and the bay's own panels aren't.
    private var oceanPanelOn: Bool {
        oceanTideOn && !inBay && !waterOn && OceanTideLayer.opacity(zoom: viewport.zoom) > 0.5
    }

    private var seaPanelOn: Bool {
        seaHeightOn && !inBay && !waterOn && OceanTideLayer.opacity(zoom: viewport.zoom) > 0.5
    }

    private func showSeaHeight() {
        map.setSeaHeight(visible: seaHeightOn, frame: env.drivers.pacific?.index(at: seaPosition) ?? 0)
    }

    var body: some View {
        TideMap(controller: map)
            .ignoresSafeArea()
            .navigationTitle("Map")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar(removing: .title) // the tab bar names it; the map reads cleaner without
            .toolbar { toolbar }
            .safeAreaInset(edge: .bottom) {
                VStack(spacing: 8) {
                    if let id = selectedID, let s = store.station(id: id) {
                        stationCard(s)
                    }
                    if waterOn {
                        BayWaterPanel(model: scene, analysis: bay.analysis, liveStatus: live.statusText,
                                      selected: $baySelected, showsStation: $sceneStation)
                            .transition(.move(edge: .bottom).combined(with: .opacity))
                    } else if inBay {
                        bayPanel
                    } else if oceanPanelOn {
                        OceanTidePanel(model: ocean, unit: settings.unit) { s in
                            env.router.openStationID = s.id
                        } goTo: { lat, lon in
                            map.fly(to: CLLocationCoordinate2D(latitude: lat, longitude: lon), zoom: min(viewport.zoom, 3),
                                    duration: reduceMotion ? 0 : 1.2)
                        } close: {
                            oceanTideOn = false
                        }
                        .transition(.move(edge: .bottom).combined(with: .opacity))
                    } else if seaPanelOn {
                        SeaHeightPanel(store: env.drivers, metric: settings.unit != .feet, position: $seaPosition) { seaHeightOn = false }
                            .transition(.move(edge: .bottom).combined(with: .opacity))
                    }
                }
                .padding(.horizontal)
                .padding(.bottom, 8)
                .animation(reduceMotion ? nil : .snappy, value: inBay)
                .animation(reduceMotion ? nil : .snappy, value: waterOn)
                .animation(reduceMotion ? nil : .snappy, value: oceanPanelOn)
                .animation(reduceMotion ? nil : .snappy, value: seaPanelOn)
            }
            .sheet(isPresented: $showingBayDetails) {
                if let a = bay.analysis, let day = bay.day {
                    BayDetailsSheet(analysis: a, day: day, clock: clock, selected: $baySelected, unit: settings.unit)
                        .presentationDetents([.medium, .large])
                        .presentationBackgroundInteraction(.enabled(upThrough: .medium))
                        .presentationDragIndicator(.visible)
                }
            }
            .onAppear {
                onScreen = true
                wireMap()
                map.resume()
                consumeBayFocus()
                consumeSceneRequest()
                consumeOceanTideRequest()
            }
            .onDisappear {
                onScreen = false
                clock.playing = false
                scene.playing = false
                ocean.playing = false
                map.stop()
            }
            .onChange(of: colorScheme, initial: true) { map.setDark(colorScheme == .dark) }
            .onChange(of: store.stations.count, initial: true) { map.setStations(store.stations) }
            .onChange(of: map.styleLoaded) {
                map.setStations(store.stations)
                consumeBayFocus()
                consumeSceneRequest()
                consumeOceanTideRequest()
                placeOnUserOnce()
            }
            .onChange(of: env.router.oceanTideRequest) { consumeOceanTideRequest() }
            .onChange(of: oceanTideOn, initial: true) {
                map.setOceanTide(visible: oceanTideOn)
                if oceanTideOn { seaHeightOn = false }
            }
            .modifier(SeaHeightOnMap(on: seaHeightOn, position: seaPosition, store: env.drivers, map: map) {
                showSeaHeight()
                if seaHeightOn { oceanTideOn = false }
            })
            .onChange(of: oceanPanelOn, initial: true) {
                // The tide plays while its panel is up.
                ocean.playing = oceanPanelOn && !reduceMotion
                if !oceanPanelOn { ocean.probe = nil }
            }
            .onChange(of: selectedID) { map.select(station: selectedID) }
            .onChange(of: env.router.bayFocus) { consumeBayFocus() }
            .onChange(of: env.router.baySceneRequest) { consumeSceneRequest() }
            .onChange(of: waterOn) { waterChanged() }
            .onChange(of: live.residual?.cycle, initial: true) { scene.residual = live.residual }
            .onChange(of: reduceMotion, initial: true) { scene.calmFlow = reduceMotion }
            // The bay's data, while the bay is on screen.
            .task(id: inBay || waterOn) {
                guard inBay || waterOn else { clock.playing = false; return }
                await bay.loadIfNeeded(service: env.service)
                if let d = bay.day, !clock.playing { clock.time = d.clamp(Date()) }
            }
            // The 3D model, read while the bay is on screen so the water is ready by the time it's zoomed to.
            .task(id: inBay || waterOn) {
                if inBay || waterOn { await scene.load() }
            }
            .task(id: scene.phase == .ready && map.styleLoaded) {
                guard scene.phase == .ready, map.styleLoaded else { return }
                // The benchmark keeps frames coming even through its idle phase, to time them.
                map.attachWater(model: scene) { [scene] in scene.playing || scene.showsFlow || BaySceneBenchmark.isEnabled }
                if let mesh = scene.mesh, !BaySceneBenchmark.isEnabled { await live.refresh(mesh: mesh) }
            }
            // The tide atlas, read once the ocean tide is turned on.
            .task(id: oceanTideOn) {
                if oceanTideOn { await ocean.load() }
            }
            .task(id: ocean.phase == .ready && map.styleLoaded) {
                guard ocean.phase == .ready, map.styleLoaded else { return }
                map.attachOceanTide(model: ocean)
            }
            .task(id: clock.playing) {
                if let d = bay.day { await clock.run(day: d) }
            }
            // The discs follow whichever clock is on screen.
            .task(id: inBay || waterOn) {
                while !Task.isCancelled, inBay || waterOn {
                    updateDiscs()
                    try? await Task.sleep(for: .milliseconds(100))
                }
            }
            .navigationDestination(for: Station.self) { StationDetailView(station: $0).id($0.id) }
    }

    // MARK: Toolbar

    @ToolbarContentBuilder
    private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .topBarLeading) {
            if env.drivers.hasPacificFeed {
                Menu {
                    Toggle("Tide", systemImage: "moon", isOn: Binding(get: { oceanTideOn }, set: { oceanTideOn = $0; if $0 { zoomToOcean() } }))
                    Toggle("Sea height", systemImage: "globe.americas", isOn: Binding(get: { seaHeightOn }, set: { on in
                        seaHeightOn = on
                        if on { zoomToOcean(pacific: true) }
                    }))
                } label: {
                    Label("Ocean", systemImage: oceanTideOn || seaHeightOn ? "globe.americas.fill" : "globe.americas")
                        .labelStyle(.titleAndIcon)
                        .font(.subheadline.weight(.semibold))
                }
                .accessibilityLabel("Ocean layers")
            } else {
                Button {
                    oceanTideOn.toggle()
                    if oceanTideOn { zoomToOcean() }
                } label: {
                    Label("Ocean tide", systemImage: oceanTideOn ? "moon.circle.fill" : "moon.circle")
                        .labelStyle(.titleAndIcon)
                        .font(.subheadline.weight(.semibold))
                }
                .accessibilityLabel(oceanTideOn ? "Hide the ocean tide" : "Show the ocean tide worldwide")
            }
        }
        ToolbarItemGroup(placement: .topBarTrailing) {
            if waterOn {
                BayWaterMenu(model: scene)
            } else if !inBay {
                Button {
                    flyToBay()
                } label: {
                    Label("SF Bay", systemImage: "water.waves")
                        .labelStyle(.titleAndIcon)
                        .font(.subheadline.weight(.semibold))
                }
                .accessibilityLabel("Show San Francisco Bay tides")
            }
            Button {
                env.location.request()
                map.followUser()
            } label: {
                Label("My location", systemImage: "location")
            }
        }
    }

    /// Turned on from close in: out to where the ocean reads.
    private func zoomToOcean(pacific: Bool = false) {
        if pacific {
            selectedID = nil
            map.fly(to: CLLocationCoordinate2D(latitude: 2, longitude: -145), zoom: 1.6, duration: reduceMotion ? 0 : 1.2)
        } else if viewport.zoom > OceanTideLayer.fadeZooms.lowerBound - 1.5 {
            map.fly(to: viewport.center, zoom: 3, duration: reduceMotion ? 0 : 1.2)
        }
    }

    // MARK: Map events

    private func wireMap() {
        map.onStation = { id in
            withAnimation(.snappy) { selectedID = id }
        }
        map.onBayStation = { code in
            selectedID = nil
            withAnimation(.snappy) {
                baySelected = code
                if waterOn {
                    scene.probe = nil
                    sceneStation = true
                }
            }
        }
        map.onWater = { c in
            guard let g = scene.geometry else { return }
            withAnimation(reduceMotion ? nil : .snappy) {
                sceneStation = false
                scene.makeProbe(at: g.projection.point(latitude: c.latitude, longitude: c.longitude))
            }
        }
        map.onOceanTide = { lat, lon in
            withAnimation(reduceMotion ? nil : .snappy) {
                selectedID = nil
                ocean.makeProbe(latitude: lat, longitude: lon, stations: store.stations)
            }
        }
        map.onEmptyTap = {
            withAnimation(.snappy) {
                selectedID = nil
                ocean.probe = nil
                scene.probe = nil
                sceneStation = false
            }
        }
    }

    /// The map's first camera: the reader's location, when they've allowed it.
    private func placeOnUserOnce() {
        guard !placedOnUser, map.styleLoaded else { return }
        placedOnUser = true
        #if DEBUG
        // `-MapCamera "lat,lon,zoom[,pitch,heading]"`: start the map there (screenshots, edge checks).
        if let v = UserDefaults.standard.string(forKey: "MapCamera")?.split(separator: ",").compactMap({ Double($0) }), v.count >= 3 {
            map.fly(to: CLLocationCoordinate2D(latitude: v[0], longitude: v[1]), zoom: v[2],
                    pitch: v.count > 3 ? v[3] : 0, heading: v.count > 4 ? v[4] : 0, duration: 0)
            return
        }
        #endif
        let a = env.location.authorization
        if a == .authorizedWhenInUse || a == .authorizedAlways, env.router.bayFocus == nil, env.router.baySceneRequest == nil {
            map.followUser()
        }
    }

    /// Hands the moment between the bay panel's clock and the water's as the
    /// water fades in and out.
    private func waterChanged() {
        if waterOn {
            selectedID = nil
            showingBayDetails = false
            sceneStation = false
            scene.jumpToNow()
            if abs(clock.time.timeIntervalSinceNow) > 10 * 60 { scene.setTime(clock.time) }
            clock.playing = false
            scene.playing = !reduceMotion && !BaySceneBenchmark.isEnabled
        } else {
            if let d = bay.day { clock.time = d.clamp(scene.time) }
            scene.playing = false
            scene.probe = nil
            sceneStation = false
        }
    }

    private func updateDiscs() {
        guard let a = bay.analysis else { return }
        let t = waterOn ? scene.time : clock.time
        let discs = a.stations.map { s in
            let r = BayGaugeReading(s, at: t)
            return BayDiscState(code: s.station.code, name: s.station.shortName, latitude: s.station.latitude,
                                longitude: s.station.longitude, fraction: r.fraction, rising: r.rising, atHigh: r.atHigh)
        }
        let showsSelection = waterOn ? sceneStation : true
        map.setBay(discs, selected: showsSelection ? baySelected : nil)
    }

    // MARK: Bay

    @ViewBuilder
    private var bayPanel: some View {
        if let a = bay.analysis, let d = bay.day {
            BayPanel(analysis: a, day: d, clock: clock, selected: $baySelected, unit: settings.unit,
                     on3D: flyIntoWater) {
                showingBayDetails = true
            }
            .transition(.move(edge: .bottom).combined(with: .opacity))
        } else if case .failed(let message) = bay.phase {
            HStack(spacing: 10) {
                Image(systemName: "wifi.exclamationmark").foregroundStyle(Theme.warning)
                Text(message).font(.footnote).foregroundStyle(Theme.inkSecondary).lineLimit(2)
                Spacer(minLength: 4)
                Button("Retry") { Task { await bay.load(service: env.service) } }
                    .font(.footnote.weight(.semibold))
            }
            .padding(14)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
        } else {
            HStack(spacing: 10) {
                ProgressView().controlSize(.small)
                Text("Reading the tide at \(SFBay.stations.count) stations around the bay…")
                    .font(.footnote).foregroundStyle(Theme.inkSecondary)
                Spacer(minLength: 0)
            }
            .padding(14)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
            .accessibilityElement(children: .combine)
        }
    }

    private func flyToBay() {
        selectedID = nil
        // Room at the bottom for the bay panel.
        map.show(region: Self.bayFrame, padding: UIEdgeInsets(top: 90, left: 20, bottom: 300, right: 20),
                 duration: reduceMotion ? 0 : 0.9)
    }

    /// Down onto the Golden Gate and the Central Bay, tilted: the water grows in on the way.
    private func flyIntoWater() {
        selectedID = nil
        map.fly(to: CLLocationCoordinate2D(latitude: 37.835, longitude: -122.452), zoom: 11.6, pitch: 55, heading: 340,
                duration: reduceMotion ? 0 : 2.2)
    }

    /// A station screen or `tideforecast://bay` asked for the bay.
    private func consumeBayFocus() {
        // Until the map has its size and style, a camera fit comes out wrong: wait for the style.
        guard let focus = env.router.bayFocus, map.styleLoaded else { return }
        env.router.bayFocus = nil
        placedOnUser = true // the request wins over starting on the reader's location
        selectedID = nil
        if let code = focus.code, SFBay.station(code: code) != nil {
            baySelected = code
        }
        flyToBay()
    }

    /// `tideforecast://bay3d` (or the benchmark) asked for the water.
    private func consumeSceneRequest() {
        guard env.router.baySceneRequest != nil, map.styleLoaded else { return }
        env.router.baySceneRequest = nil
        placedOnUser = true
        flyIntoWater()
    }

    /// `tideforecast://globe` asked for the ocean tide: on, and out to the whole ocean.
    private func consumeOceanTideRequest() {
        guard env.router.oceanTideRequest != nil, map.styleLoaded else { return }
        env.router.oceanTideRequest = nil
        placedOnUser = true
        selectedID = nil
        oceanTideOn = true
        map.fly(to: viewport.center, zoom: 2.2, duration: reduceMotion ? 0 : 1.2)
    }

    // MARK: Pieces

    private func stationCard(_ s: Station) -> some View {
        NavigationLink(value: s) {
            HStack {
                VStack(alignment: .leading) {
                    Text(s.name).font(.headline)
                    Text("\(s.region ?? "") · \(DataSourceInfo.info(s.source).agency)").font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Image(systemName: "chevron.right")
            }
            .padding()
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
        }
        .buttonStyle(.plain)
    }
}

/// Loads the satellite map once it's turned on, and keeps the layer on the chosen day.
private struct SeaHeightOnMap: ViewModifier {
    let on: Bool
    let position: Double?
    let store: DriversStore
    let map: TideMapController
    let show: () -> Void

    func body(content: Content) -> some View {
        content
            .onChange(of: on, initial: true) { show() }
            .onChange(of: position) { show() }
            .task(id: on) { if on { await store.loadPacific() } }
            .task(id: on && store.pacific != nil && map.styleLoaded) {
                guard on, let p = store.pacific, map.styleLoaded else { return }
                show()
                map.attachSeaHeight(p)
            }
    }
}
