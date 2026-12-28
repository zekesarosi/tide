#include <metal_stdlib>
using namespace metal;

// Keep in step with `OceanTideUniforms` in OceanTideLayer.swift.
struct OceanTideUniforms {
    float4x4 invProj;     // the map's clip space to its world (points at this zoom, x east and y south from 180°W, 85°N)
    float4x4 proj;        // and back
    float4 sunDir;        // xyz, unit, Earth-fixed (+y the north pole, longitude 0 is +x, 90°E is −z)
    float4 moonDir;       // xyz, unit
    float4 probe;         // xyz the tapped point, w 1 when shown
    float4 phasors[8];    // x f·cos(V+u), y f·sin(V+u), z speed (rad/h), w 1 = included
    float4 params;        // x world size (points), y colour scale (m), z selected constituent (−1 = all), w opacity
    float4 viewport;      // xy drawable size (pixels)
    float4 grid;          // x lon0, y dLon, z lat0, w dLat (degrees)
    float4 gridN;         // x nLon, y nLat, z nConstituents, w 1 in light mode
    float4 water;         // rgb the map's water fill as drawn, w how far its land colour is from it
    float4 still;         // rgb slack water (the map's water)
    float4 crest;         // rgb the line of high water now
};

constant float PI = 3.14159265358979;

static float2 atlasUV(float2 ll, constant OceanTideUniforms &U) {
    float lon = ll.x < U.grid.x ? ll.x + 360.0 : ll.x;
    return float2(((lon - U.grid.x) / U.grid.y + 0.5) / U.gridN.x,
                  ((ll.y - U.grid.z) / U.grid.w + 0.5) / U.gridN.y);
}

static float2 landUV(float2 ll) {
    return float2((ll.x + 180.0) / 360.0, (ll.y + 90.0) / 180.0);
}

static float3 unitVector(float2 ll) {
    float lo = ll.x * PI / 180.0, la = ll.y * PI / 180.0;
    return float3(cos(la) * cos(lo), sin(la), -cos(la) * sin(lo));
}

struct Tide { float h; float dh; float env; float speed; };

/// Σ f·H·cos(V+u−G), its rate (m/h), the sum of amplitudes, and the
/// amplitude-weighted speed, from the gridded (H cos G, H sin G).
/// Evaluated once per atlas cell per frame. The sum is linear in the gridded
/// constants, so bilinear sampling of the result equals evaluating the sum
/// per pixel, at an eighth of the texture reads.
kernel void tide_field(texture2d_array<float, access::read> atlas [[texture(0)]],
                       texture2d<half, access::write> field [[texture(1)]],
                       constant OceanTideUniforms &U [[buffer(1)]],
                       uint2 gid [[thread_position_in_grid]]) {
    if (gid.x >= field.get_width() || gid.y >= field.get_height()) return;
    Tide t = { 0, 0, 0, 0 };
    int n = int(U.gridN.z);
    float wsum = 0;
    for (int k = 0; k < n; k++) {
        float4 p = U.phasors[k];
        if (p.w == 0) continue;
        float2 c = atlas.read(gid, k).rg;
        t.h += c.x * p.x + c.y * p.y;
        t.dh += p.z * (c.y * p.x - c.x * p.y);
        float a = length(c) * length(p.xy);
        t.env += a;
        wsum += a * p.z;
    }
    t.speed = t.env > 1e-4 ? wsum / t.env : 0.5059;
    field.write(half4(half(t.h), half(t.dh), half(t.env), half(t.speed)), gid);
}

static float3 tideColor(float h, float scale, float3 still) {
    float t = clamp(h / scale, -1.0, 1.0);
    float m = pow(abs(t), 0.75);
    // From slack water, in the map's own water colour.
    float3 low   = float3(0.200, 0.470, 0.760);    // harbor blue
    float3 lowE  = float3(0.420, 0.700, 0.950);
    float3 high  = float3(0.920, 0.560, 0.300);    // swell
    float3 highE = float3(1.000, 0.880, 0.720);
    if (t < 0) return mix(mix(still, low, smoothstep(0.0, 0.75, m)), lowE, smoothstep(0.75, 1.0, m));
    return mix(mix(still, high, smoothstep(0.0, 0.75, m)), highE, smoothstep(0.75, 1.0, m));
}

static float hairline(float v, float width) {
    float w = max(fwidth(v), 1e-5);
    return 1.0 - smoothstep(0.0, width, abs(fract(v + 0.5) - 0.5) / w);
}

static float disc(float3 n, float3 c, float radius) {
    float a = acos(clamp(dot(n, c), -1.0, 1.0));
    float w = max(fwidth(a), 1e-5);
    return 1.0 - smoothstep(radius - w, radius + w, a);
}

static float ring(float3 n, float3 c, float radius, float width) {
    float a = acos(clamp(dot(n, c), -1.0, 1.0));
    float w = max(fwidth(a), 1e-5);
    return 1.0 - smoothstep(width * 0.5, width * 0.5 + w * 1.2, abs(a - radius));
}

struct OceanOut { float4 position [[position]]; };

vertex OceanOut oceantide_vertex(uint vid [[vertex_id]]) {
    float2 p = float2((vid << 1) & 2, vid & 2);
    OceanOut o;
    o.position = float4(p * 2 - 1, 0, 1);
    return o;
}

/// The point of the map under a pixel (longitude, latitude in degrees), or
/// false above the horizon.
static bool mapPoint(float4 position, constant OceanTideUniforms &U, thread float2 &ll) {
    float2 ndc = float2(position.x / U.viewport.x * 2.0 - 1.0, 1.0 - position.y / U.viewport.y * 2.0);
    // Two points on the pixel's ray, and where it meets the ground (z = 0).
    float4 a = U.invProj * float4(ndc, 0.0, 1.0);
    float4 b = U.invProj * float4(ndc, 0.5, 1.0);
    a /= a.w; b /= b.w;
    if (abs(b.z - a.z) < 1e-9) return false;
    float s = -a.z / (b.z - a.z);
    float3 g = mix(a.xyz, b.xyz, s);
    if ((U.proj * float4(g.xy, 0.0, 1.0)).w <= 0) return false;
    float world = U.params.x;
    float lon = g.x / world * 360.0 - 180.0;
    lon -= 360.0 * floor((lon + 180.0) / 360.0);
    float my = PI * (1.0 - 2.0 * g.y / world);
    ll = float2(lon, atan(sinh(clamp(my, -PI, PI))) * 180.0 / PI);
    return true;
}

/// The tide, in the map's own colours, over the open ocean.
static float3 oceanColour(float2 ll, constant OceanTideUniforms &U, texture2d<float> field,
                          texture2d_array<float> atlas, sampler s) {
    float4 f = field.sample(s, atlasUV(ll, U));
    Tide t = { f.x, f.y, f.z, f.w };
    float3 c = tideColor(t.h, U.params.y, U.still.rgb);
    bool light = U.gridN.w > 0.5;
    // Contours every 25 cm.
    float3 contour = light ? c * 0.82 : c * 1.35 + 0.03;
    c = mix(c, contour, 0.35 * hairline(t.h / 0.25, 1.0) * smoothstep(0.02, 0.1, t.env));
    // High water now: where the local tide is at its crest.
    float q = t.dh / max(t.speed, 0.05);
    float cosPhase = t.h / max(sqrt(t.h * t.h + q * q), 1e-4);
    float live = smoothstep(0.03, 0.15, t.env);
    c = mix(c, U.crest.rgb, smoothstep(0.990, 0.9993, cosPhase) * live * 0.85);
    c = mix(c, float3(0.62, 0.84, 1.0), smoothstep(0.990, 0.9993, -cosPhase) * live * 0.35);
    // One constituent: cotidal lines every 30° of phase (a lunar hour for M2).
    int sel = int(U.params.z);
    if (sel >= 0) {
        float2 k = atlas.sample(s, atlasUV(ll, U), sel).rg;
        float G = atan2(k.y, k.x) / (2.0 * PI) * 12.0;
        float3 cotidal = light ? float3(0.18, 0.30, 0.40) : float3(0.85, 0.92, 0.96);
        c = mix(c, cotidal, 0.45 * hairline(G, 1.0) * smoothstep(0.004, 0.03, length(k)));
    }
    // Where the Moon and Sun are overhead, and the tapped point.
    float3 n = unitVector(ll);
    float3 moonC = float3(0.94, 0.64, 0.40);
    c = mix(c, moonC, ring(n, U.moonDir.xyz, 0.050, 0.010));
    c = mix(c, moonC, disc(n, U.moonDir.xyz, 0.012));
    float3 sunC = light ? float3(0.95, 0.72, 0.25) : float3(1.0, 0.96, 0.82);
    c = mix(c, sunC, ring(n, U.sunDir.xyz, 0.040, 0.007) * 0.9);
    c = mix(c, sunC, disc(n, U.sunDir.xyz, 0.010));
    if (U.probe.w > 0) {
        float3 mark = light ? float3(0.10, 0.20, 0.28) : float3(1.0);
        c = mix(c, mark, ring(n, U.probe.xyz, 0.022, 0.006));
        c = mix(c, mark, disc(n, U.probe.xyz, 0.005));
    }
    return c;
}

/// Drawn in the map's pass just above its water: reads the map's own pixel
/// and recolours only its water, so the tide keeps to the map's coastlines
/// at every zoom (lakes and rivers carry no tide in the atlas, so they stay
/// slack water, the map's own colour).
fragment float4 oceantide_fragment(OceanOut in [[stage_in]], float4 dst [[color(0)]],
                               constant OceanTideUniforms &U [[buffer(1)]],
                               texture2d<float> field [[texture(0)]],
                               texture2d_array<float> atlas [[texture(1)]],
                               sampler s [[sampler(0)]]) {
    float d = distance(dst.rgb, U.water.rgb);
    float w = 1.0 - smoothstep(U.water.w * 0.12, U.water.w * 0.55, d);
    float2 ll;
    if (w <= 0 || !mapPoint(in.position, U, ll)) return dst;
    float3 c = oceanColour(ll, U, field, atlas, s);
    return float4(mix(dst.rgb, c, w * U.params.w), dst.a);
}

/// Without framebuffer reads: the ocean from the land mask instead, blended over the map.
fragment float4 oceantide_fragment_masked(OceanOut in [[stage_in]],
                                      constant OceanTideUniforms &U [[buffer(1)]],
                                      texture2d<float> field [[texture(0)]],
                                      texture2d_array<float> atlas [[texture(1)]],
                                      texture2d<float> land [[texture(2)]],
                                      sampler s [[sampler(0)]]) {
    float2 ll;
    if (!mapPoint(in.position, U, ll)) return float4(0);
    float a = (1.0 - smoothstep(0.35, 0.65, land.sample(s, landUV(ll)).r)) * U.params.w;
    if (a <= 0) return float4(0);
    return float4(oceanColour(ll, U, field, atlas, s) * a, a);
}

// MARK: Satellite sea height (SeaHeightLayer)

/// The frame's colour at a point, and in w how far there is data for it.
static float4 seaHeightColour(float2 ll, constant OceanTideUniforms &U, texture2d<float> heights, sampler s) {
    float2 uv = atlasUV(ll, U);
    if (any(uv < 0.0) || any(uv > 1.0)) return float4(0);
    float4 c = heights.sample(s, uv);
    // Out to nothing at the edge of the grid.
    float2 edge = min(uv, 1.0 - uv) * U.gridN.xy;
    float a = c.a * smoothstep(0.5, 4.0, min(edge.x, edge.y));
    return float4(c.rgb / max(c.a, 1e-3), a * U.params.w);
}

fragment float4 seaheight_fragment(OceanOut in [[stage_in]], float4 dst [[color(0)]],
                                   constant OceanTideUniforms &U [[buffer(1)]],
                                   texture2d<float> heights [[texture(0)]],
                                   sampler s [[sampler(0)]]) {
    float w = 1.0 - smoothstep(U.water.w * 0.12, U.water.w * 0.55, distance(dst.rgb, U.water.rgb));
    float2 ll;
    if (w <= 0 || !mapPoint(in.position, U, ll)) return dst;
    float4 c = seaHeightColour(ll, U, heights, s);
    return float4(mix(dst.rgb, c.rgb, w * c.a), dst.a);
}

fragment float4 seaheight_fragment_masked(OceanOut in [[stage_in]],
                                          constant OceanTideUniforms &U [[buffer(1)]],
                                          texture2d<float> heights [[texture(0)]],
                                          texture2d<float> land [[texture(2)]],
                                          sampler s [[sampler(0)]]) {
    float2 ll;
    if (!mapPoint(in.position, U, ll)) return float4(0);
    float4 c = seaHeightColour(ll, U, heights, s);
    float a = (1.0 - smoothstep(0.35, 0.65, land.sample(s, landUV(ll)).r)) * c.a;
    return float4(c.rgb * a, a);
}
