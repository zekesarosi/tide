/// Where the bay's 3D model has water: the Golden Gate and the Central Bay
/// (`scripts/sfbay/sfbaymesh.py` BOX). The map draws the water layer only
/// while some of this box is on screen.
enum BayCoverage {
    static let latitudes = 37.70 ... 37.95
    static let longitudes = -122.80 ... -122.30

    static func contains(latitude: Double, longitude: Double) -> Bool {
        latitudes.contains(latitude) && longitudes.contains(longitude)
    }
}
