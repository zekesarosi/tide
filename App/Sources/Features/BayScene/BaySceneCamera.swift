import CoreGraphics
import Foundation
import simd

/// Where the map's camera is, in the bay scene's terms: it looks at a point
/// on the water plane from a distance, turned to a heading and tilted from
/// straight down. World space is local metres: +x east, +y north, +z up.
/// `BayWaterLayer` rebuilds it from MapLibre's camera every frame; the scene
/// uses it for lighting, particle density and level of detail.
struct BayCamera: Equatable {
    /// The point on the water the camera looks at (m).
    var target = SIMD2<Double>(0, 0)
    /// Eye to target (m).
    var distance: Double = 40_000
    /// Compass direction of screen-up, radians (0 = north up).
    var heading: Double = 0
    /// Tilt from looking straight down, radians.
    var pitch: Double = 0.5
    /// Vertical field of view, radians (the map's).
    var fieldOfView = 0.6435

    /// Screen-up on the ground.
    var forward: SIMD2<Double> { SIMD2(sin(heading), cos(heading)) }

    var eye: SIMD3<Double> {
        let back = -forward * distance * sin(pitch)
        return SIMD3(target.x + back.x, target.y + back.y, distance * cos(pitch))
    }

    /// Ground width across the middle of the view (m).
    func viewWidth(aspect: Double) -> Double {
        2 * distance * tan(fieldOfView / 2) * aspect
    }
}
