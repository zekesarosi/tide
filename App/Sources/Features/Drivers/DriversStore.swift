import Foundation
import Observation
import TideKit

/// The two feeds behind "why is the water high": the split into causes, and
/// the satellite map of the Pacific. Without their URLs (Config/App.xcconfig)
/// nothing is fetched and the station screen keeps its on-device explanation.
@MainActor @Observable
final class DriversStore {
    private(set) var drivers: TideDrivers?
    private(set) var pacific: PacificSeaHeight?
    /// The satellite map was asked for and couldn't be had.
    private(set) var pacificFailed = false

    @ObservationIgnored private let api: APIClient
    @ObservationIgnored private var loadingPacific = false

    init(api: APIClient) { self.api = api }

    var hasPacificFeed: Bool { AppGroup.seaHeightURL != nil }

    /// The drivers for a station, if they cover it and are fresh enough to explain the water now.
    func current(for station: Station, at now: Date) -> TideDrivers? {
        guard TideDrivers.covers(station), let d = drivers, d.isCurrent(at: now) else { return nil }
        return d
    }

    func refresh() async {
        guard let url = AppGroup.driversURL else { return }
        if let d = try? await TideDriversClient(api: api, url: url).drivers() { drivers = d }
    }

    func loadPacific() async {
        guard let url = AppGroup.seaHeightURL, !loadingPacific, pacific == nil else { return }
        loadingPacific = true
        defer { loadingPacific = false }
        do {
            var e = Endpoint(source: .surgeFeed, url: url, cacheTTL: 6 * 3_600)
            e.staleIfError = 5 * 86_400
            let data = try await api.data(for: e)
            pacific = try await Task.detached(priority: .userInitiated) {
                let raw = try (data as NSData).decompressed(using: .zlib) as Data
                return try PacificSeaHeight(map: SeaHeightMap(data: raw))
            }.value
            pacificFailed = false
        } catch {
            pacificFailed = true
        }
    }
}
