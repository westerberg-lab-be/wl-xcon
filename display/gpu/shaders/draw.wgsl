// The display's drawer (build E; design §5.4): `wl_xcon/exact.py`'s definition of what each eye
// sees, evaluated per pixel, then the panel's output step. One invocation per panel pixel; each
// formula below names the `exact` function it follows. **The GPU is held to `exact`, never the
// reverse**: `tests/test_display_match.py` compares the codes this writes with
// `exact.codes(exact.output_levels(exact.draw(...)))`, within one 10-bit level, and the 8-bit
// dithered codes with `exact.dither`'s (`_display_match.assert_dither_matches`).
//
// The word offsets and kind numbers (`H_*`, `V_*`, `I_*`, `SHAPE_*`, ...) and the dither pattern
// (`DITHER`) are `src/layout.rs`'s, written above this line by `build.rs`, with the output image
// `out` and whether it is the 8-bit one this shader dithers into (`DITHERED`). Everything is f32;
// the host computes in f64 what is computed once per item (each eye's direction and axes, the
// orientation's cosine and sine, a grating's phase this frame, the regular polygon's vertices, the
// primaries' inverse) and which items each tile of the panel can show (`pack::tiles`).

@group(0) @binding(0) var<storage, read> data: array<u32>;

const PI: f32 = 3.14159265358979;
// A distance further than any sample: exact's `np.inf` for a shape with no boundary drawn yet.
const FAR: f32 = 1.0e30;

fn wf(i: u32) -> f32 { return bitcast<f32>(data[i]); }
fn wu(i: u32) -> u32 { return data[i]; }
fn wv3(i: u32) -> vec3<f32> { return vec3<f32>(wf(i), wf(i + 1u), wf(i + 2u)); }

// ---- signed distance, degrees in the item's local frame, negative inside (exact.signed_distance)

// exact._rect
fn rect(u: f32, w: f32, half_w: f32, half_h: f32) -> f32 {
    let qx = abs(u) - half_w;
    let qy = abs(w) - half_h;
    return length(vec2<f32>(max(qx, 0.0), max(qy, 0.0))) + min(max(qx, qy), 0.0);
}

// exact._cross; the host gives a = the longer half-length, b = the shorter (exact's fold).
fn cross_sd(u: f32, w: f32, a: f32, b: f32) -> f32 {
    let px = max(abs(u), abs(w));
    let py = min(abs(u), abs(w));
    let qx = px - a;
    let qy = py - b;
    let outside = length(vec2<f32>(max(qx, 0.0), max(qy, 0.0)));
    let inside = min(-qx, length(vec2<f32>(max(b - px, 0.0), -qy)));
    return select(-inside, outside, max(qx, qy) > 0.0);
}

// exact._polygon: the distance to a closed polygon, signed by an even-odd crossing count; edge i
// runs from point i to point i - 1 (the first to the last).
fn polygon(u: f32, w: f32, base: u32, n: u32) -> f32 {
    var d2 = FAR;
    var sign = 1.0;
    for (var i = 0u; i < n; i++) {
        let j = select(i - 1u, n - 1u, i == 0u);
        let ax = wf(base + 2u * i);
        let ay = wf(base + 2u * i + 1u);
        let ex = wf(base + 2u * j) - ax;
        let ey = wf(base + 2u * j + 1u) - ay;
        let ee = ex * ex + ey * ey;
        if (ee == 0.0) { continue; }  // adds no distance and no crossing
        let wx = u - ax;
        let wy = w - ay;
        let t = clamp((wx * ex + wy * ey) / ee, 0.0, 1.0);
        let qx = wx - ex * t;
        let qy = wy - ey * t;
        d2 = min(d2, qx * qx + qy * qy);
        let c1 = w >= ay;
        let c2 = w < wf(base + 2u * j + 1u);
        let c3 = ex * wy > ey * wx;
        if ((c1 && c2 && c3) || (!c1 && !c2 && !c3)) { sign = -sign; }
    }
    return sign * sqrt(d2);
}

// exact._segments: the distance to an open line through the points.
fn segments(u: f32, w: f32, base: u32, n: u32) -> f32 {
    var d = FAR;
    for (var i = 1u; i < n; i++) {
        let ax = wf(base + 2u * (i - 1u));
        let ay = wf(base + 2u * (i - 1u) + 1u);
        let ex = wf(base + 2u * i) - ax;
        let ey = wf(base + 2u * i + 1u) - ay;
        let ee = ex * ex + ey * ey;
        if (ee == 0.0) { continue; }
        let wx = u - ax;
        let wy = w - ay;
        let t = clamp((wx * ex + wy * ey) / ee, 0.0, 1.0);
        d = min(d, length(vec2<f32>(wx - ex * t, wy - ey * t)));
    }
    return d;
}

fn signed_distance(b: u32, u: f32, w: f32) -> f32 {
    let kind = wu(b + I_SHAPE);
    let p0 = wf(b + I_P0);
    let p1 = wf(b + I_P1);
    if (kind == SHAPE_CIRCLE) {
        return length(vec2<f32>(u, w)) - p0;
    }
    if (kind == SHAPE_ELLIPSE) {
        // First-order distance: (k - 1) over the gradient of k, k = hypot(u/a, w/b).
        let k = length(vec2<f32>(u / p0, w / p1));
        let grad = length(vec2<f32>(u / (p0 * p0), w / (p1 * p1)));
        return select(-min(p0, p1), (k - 1.0) * k / grad, grad > 0.0);
    }
    if (kind == SHAPE_RECT) {
        return rect(u, w, p0, p1);
    }
    if (kind == SHAPE_CROSS) {
        return cross_sd(u, w, p0, p1);
    }
    if (kind == SHAPE_RING) {
        let r = length(vec2<f32>(u, w));
        return max(r - p0, p1 - r);
    }
    if (kind == SHAPE_POLYGON) {
        return polygon(u, w, wu(b + I_POINTS), wu(b + I_NPOINTS));
    }
    if (kind == SHAPE_PATH) {
        return segments(u, w, wu(b + I_POINTS), wu(b + I_NPOINTS)) - p0;
    }
    return -1.0e9;  // SHAPE_WHOLE: exact._EVERYWHERE
}

// ---- coverage (exact._slope, exact.coverage) on a 6 × 6 block: the pixel's 4 × 4 samples and one
// ring of neighbours on the eye's sample grid

// The larger of the backward and forward differences; at the grid's edge, the one that exists.
fn slope(before: f32, here: f32, after: f32, has_before: bool, has_after: bool) -> f32 {
    let back = select(0.0, abs(here - before), has_before);
    let ahead = select(0.0, abs(after - here), has_after);
    return max(back, ahead);
}

// Each sample's share of its footprint inside, clip(0.5 − d / |∇d|, 0, 1), or d ≤ 0 where flat.
fn coverage(v: ptr<function, array<f32, 36>>, q: i32, has_left: bool, has_right: bool,
            has_up: bool, has_down: bool) -> f32 {
    let here = (*v)[q];
    let gx = slope((*v)[q - 1], here, (*v)[q + 1], has_left, has_right);
    let gy = slope((*v)[q - 6], here, (*v)[q + 6], has_up, has_down);
    let g = sqrt(gx * gx + gy * gy);
    if (g > 0.0) { return clamp(0.5 - here / g, 0.0, 1.0); }
    return select(0.0, 1.0, here <= 0.0);
}

// ---- edges, fills and combinations (exact.edge_profile, _modulation, _light, _gain, _compose)

fn edge_profile(b: u32, d: f32, u: f32, w: f32) -> f32 {
    let kind = wu(b + I_EDGE);
    let p = wf(b + I_EDGE_P);
    if (kind == EDGE_RAISED_COSINE) {
        return 0.5 * (1.0 - cos(PI * clamp(-d / p, 0.0, 1.0)));
    }
    if (kind == EDGE_GAUSSIAN) {
        return exp(-(u * u + w * w) / (2.0 * p * p));
    }
    return 1.0;
}

// A grating's 1 + m·sin(phase)·envelope; the host gives the phase at w = 0 this frame, reduced to
// [0, 2π) in f64 (exact._phase: 2π(sf·w − tf·t) + phase).
fn modulation(b: u32, envelope: f32, w: f32) -> f32 {
    let phase = 2.0 * PI * wf(b + I_SF) * w + wf(b + I_PHASE0);
    return 1.0 + wf(b + I_MICHELSON) * sin(phase) * envelope;
}

fn light(b: u32, mean: vec3<f32>, background: vec3<f32>, envelope: f32, w: f32) -> vec3<f32> {
    let fill = wu(b + I_FILL);
    if (fill == FILL_XYZ) { return wv3(b + I_LIGHT); }
    if (fill == FILL_WEBER) { return background * (1.0 + wf(b + I_WEBER)); }
    let base = select(mean, wv3(b + I_MEAN), wu(b + I_HAS_MEAN) == 1u);
    return base * modulation(b, envelope, w);
}

fn gain(b: u32, envelope: f32, w: f32) -> f32 {
    if (wu(b + I_FILL) == FILL_WEBER) { return 1.0 + wf(b + I_WEBER); }
    return modulation(b, envelope, w);
}

fn compose(b: u32, below: vec3<f32>, background: vec3<f32>, a: f32, envelope: f32,
           w: f32) -> vec3<f32> {
    let combine = wu(b + I_COMBINE);
    if (combine == COMBINE_COVER) {
        return below + a * (light(b, below, background, envelope, w) - below);
    }
    if (combine == COMBINE_ADD) {
        return below + a * (light(b, background, background, envelope, w) - background);
    }
    if (combine == COMBINE_WINDOW) {
        return background + (below - background) * a;
    }
    if (combine == COMBINE_SCOTOMA) {
        return below + a * (background - below);
    }
    let g = gain(b, envelope, w);  // COMBINE_MULTIPLY
    return background + (below - background) * (1.0 + a * (g - 1.0));
}

// ---- one item over one pixel's samples (exact.draw's loop body)

fn draw_item(b: u32, k: u32, v: u32, col: i32, row: i32, background: vec3<f32>,
             canvas: ptr<function, array<vec3<f32>, 16>>) {
    let f = b + I_FRAME + 9u * k;
    let c = wv3(f);
    let ex = wv3(f + 3u);
    let ey = wv3(f + 6u);
    let co = wf(b + I_COS);
    let so = wf(b + I_SIN);
    let vw = i32(wu(v + V_W));
    let vh = i32(wu(v + V_H));
    let pitch_x = wf(v + V_PITCH_X);
    let pitch_y = wf(v + V_PITCH_Y);
    let distance = wf(v + V_DISTANCE);
    let ahead_x = wf(v + V_AHEAD_X);
    let ahead_y = wf(v + V_AHEAD_Y);
    let n = i32(SS);

    // Each sample in the item's own frame (exact._local): its position in cm from the eye's
    // straight-ahead point (viewport.sample_cm), its direction, the azimuthal-equidistant (u, w)
    // about the item (viewport.local_true_angle), turned by −orientation. t = v − (v·c)c lies in the
    // ex–ey plane, so t·ex = v·ex and |t| = hypot(v·ex, v·ey).
    var lu: array<f32, 36>;
    var lw: array<f32, 36>;
    var d: array<f32, 36>;
    for (var j = 0; j < 6; j++) {
        for (var i = 0; i < 6; i++) {
            let sx = col * n + i - 1;
            let sy = row * n + j - 1;
            let x_cm = ((f32(sx) + 0.5) / f32(n) - f32(vw) / 2.0) * pitch_x - ahead_x;
            let y_cm = (f32(vh) / 2.0 - (f32(sy) + 0.5) / f32(n)) * pitch_y - ahead_y;
            let dir = normalize(vec3<f32>(x_cm, y_cm, distance));
            let a = dot(dir, ex);
            let bb = dot(dir, ey);
            let tn = sqrt(a * a + bb * bb);
            let s = select(0.0, degrees(atan2(tn, dot(dir, c))) / tn, tn > 0.0);
            let u0 = s * a;
            let w0 = s * bb;
            let u = u0 * co + w0 * so;
            let w = -u0 * so + w0 * co;
            let q = j * 6 + i;
            lu[q] = u;
            lw[q] = w;
            d[q] = signed_distance(b, u, w);
        }
    }

    let opacity = wf(b + I_OPACITY);
    let on_opacity = wu(b + I_APPLIES) == APPLIES_OPACITY;
    let outlined = wu(b + I_OUTLINE) == 1u;
    let half = wf(b + I_OUTLINE_W) / 2.0;
    let outline_xyz = wv3(b + I_OUTLINE_XYZ);
    var e: array<f32, 36>;
    if (outlined) {
        for (var q = 0; q < 36; q++) { e[q] = abs(d[q]) - half; }
    }
    let last_x = vw * n - 1;
    let last_y = vh * n - 1;
    for (var j = 1; j <= 4; j++) {
        for (var i = 1; i <= 4; i++) {
            let q = j * 6 + i;
            let sx = col * n + i - 1;
            let sy = row * n + j - 1;
            let has_left = sx > 0;
            let has_right = sx < last_x;
            let has_up = sy > 0;
            let has_down = sy < last_y;
            let profile = edge_profile(b, d[q], lu[q], lw[q]);
            let a = coverage(&d, q, has_left, has_right, has_up, has_down) * opacity
                * select(1.0, profile, on_opacity);
            let envelope = select(profile, 1.0, on_opacity);
            let s = (j - 1) * 4 + (i - 1);
            var here = compose(b, (*canvas)[s], background, a, envelope, lw[q]);
            if (outlined) {
                let band = coverage(&e, q, has_left, has_right, has_up, has_down) * opacity;
                here = here + band * (outline_xyz - here);
            }
            (*canvas)[s] = here;
        }
    }
}

// ---- the output step (exact.output_levels, exact.inverse_transfer)

// The level at which a channel's measured transfer gives `w`: between its points by straight lines,
// and where the table is flat the lowest level that gives that light (the first point whose light
// is not less than `w`, numpy's searchsorted, side "left").
fn inverse_transfer(channel: u32, w: f32) -> f32 {
    let base = wu(H_TRANSFER + 2u * channel);
    let n = wu(H_TRANSFER + 2u * channel + 1u);
    let fractions = base + n;
    var lo = 0u;
    var hi = n;
    while (lo < hi) {
        let mid = (lo + hi) / 2u;
        if (wf(fractions + mid) < w) { lo = mid + 1u; } else { hi = mid; }
    }
    let at = min(lo, n - 1u);
    let below = select(at - 1u, 0u, at == 0u);
    let f_at = wf(fractions + at);
    let f_below = wf(fractions + below);
    let span = f_at - f_below;
    let share = select(0.0, (w - f_below) / span, span > 0.0);
    let l_below = wf(base + below);
    return l_below + share * (wf(base + at) - l_below);
}

// CIE XYZ to the panel's output levels: the primaries' weights, each clipped to [0, 1] (a light the
// panel cannot make), then each channel's transfer read backwards.
fn output_levels(xyz: vec3<f32>) -> vec3<f32> {
    let m = H_TO_WEIGHTS;
    let wr = wf(m) * xyz.x + wf(m + 1u) * xyz.y + wf(m + 2u) * xyz.z;
    let wg = wf(m + 3u) * xyz.x + wf(m + 4u) * xyz.y + wf(m + 5u) * xyz.z;
    let wb = wf(m + 6u) * xyz.x + wf(m + 7u) * xyz.y + wf(m + 8u) * xyz.z;
    return vec3<f32>(inverse_transfer(0u, clamp(wr, 0.0, 1.0)),
                     inverse_transfer(1u, clamp(wg, 0.0, 1.0)),
                     inverse_transfer(2u, clamp(wb, 0.0, 1.0)));
}

fn in_patch(p: u32, x: u32, y: u32) -> bool {
    return x >= wu(p) && y >= wu(p + 1u) && x < wu(p + 2u) && y < wu(p + 3u);
}

// **The pixel's output levels written as its codes.** Into the 10-bit image, the levels themselves:
// the GPU's own conversion rounds each to the nearest code (exact.codes). Into the 8-bit image
// (`DITHERED`), each channel's code is chosen here, as exact.dither chooses it: floor(level × 255 +
// t), t the pixel's threshold from DITHER at its panel column and row, (DITHER[y % 4][x % 4] + 0.5) /
// 16, the same every frame; the code is stored as code / 255, which the conversion to UNORM8 keeps.
fn emit(at: vec2<i32>, levels: vec3<f32>) {
    if (!DITHERED) {
        textureStore(out, at, vec4<f32>(levels, 1.0));
        return;
    }
    var pattern = DITHER;
    let n = i32(DITHER_N);
    let t = (f32(pattern[(at.y % n) * n + at.x % n]) + 0.5) / f32(n * n);
    let codes = clamp(floor(levels * 255.0 + t), vec3<f32>(0.0), vec3<f32>(255.0));
    textureStore(out, at, vec4<f32>(codes / 255.0, 1.0));
}

@compute @workgroup_size(8, 8)
fn main(@builtin(global_invocation_id) id: vec3<u32>) {
    if (id.x >= wu(H_PANEL_W) || id.y >= wu(H_PANEL_H)) { return; }
    let at = vec2<i32>(i32(id.x), i32(id.y));
    // The light-sensor patches, over everything: full drive or none, past the transfer, and never
    // dithered (0 and 1 are codes in either format).
    var lit = 0u;
    if (in_patch(H_TASK, id.x, id.y)) { lit = H_TASK; }
    if (in_patch(H_FLIP, id.x, id.y)) { lit = H_FLIP; }
    if (lit != 0u) {
        let level = wf(lit + 4u);
        textureStore(out, at, vec4<f32>(level, level, level, 1.0));
        return;
    }
    // The viewport this pixel is in; none (a column past the eyes' halves): black.
    var k = MAX_VIEWPORTS;
    for (var i = 0u; i < wu(H_VIEWPORTS); i++) {
        let v = H_VP0 + i * VP_STRIDE;
        let x0 = wu(v + V_X0);
        if (id.x >= x0 && id.x < x0 + wu(v + V_W) && id.y < wu(v + V_H)) { k = i; }
    }
    if (k == MAX_VIEWPORTS) {
        textureStore(out, at, vec4<f32>(0.0, 0.0, 0.0, 1.0));
        return;
    }
    let v = H_VP0 + k * VP_STRIDE;
    let col = id.x - wu(v + V_X0);
    let row = id.y;
    let background = wv3(v + V_BACKGROUND);
    // The items this pixel's tile can show, in drawing order (pack::tiles): an item whose bounds
    // touch no pixel of the tile is never visited here.
    let tile = wu(H_TILE0) + 2u * ((id.y / TILE_PX) * wu(H_TILES_X) + id.x / TILE_PX);
    let listed = wu(tile + 1u);
    // **A tile no item's bounds touch** (most of a screen): its pixels are what the canvas below
    // gives a pixel no item reaches, 16 samples of the background summed and divided as the canvas
    // is, written without making the canvas, a 16-sample array per pixel (build E, Task 10b). The
    // match tests hold these pixels to `exact` and to the canvas's own background bit for bit
    // (`tests/test_display_match.py`'s empty-tile tests).
    if (listed == 0u) {
        var flat = vec3<f32>(0.0);
        for (var s = 0; s < 16; s++) { flat += background; }
        emit(at, output_levels(flat / 16.0));
        return;
    }
    var canvas: array<vec3<f32>, 16>;
    for (var s = 0; s < 16; s++) { canvas[s] = background; }
    let item0 = wu(H_ITEM0);
    let list = wu(tile);
    for (var e = 0u; e < listed; e++) {
        let b = item0 + wu(list + e) * ITEM_STRIDE;
        // Its bounds in this viewport: outside them it changes nothing (pack::bounds).
        let r = b + I_BOUNDS + 4u * k;
        if (col < wu(r) || row < wu(r + 1u) || col >= wu(r + 2u) || row >= wu(r + 3u)) { continue; }
        draw_item(b, k, v, i32(col), i32(row), background, &canvas);
    }
    var sum = vec3<f32>(0.0);
    for (var s = 0; s < 16; s++) { sum += canvas[s]; }
    emit(at, output_levels(sum / 16.0));
}
