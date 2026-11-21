//! **A scene as the drawer's one buffer** (`layout.rs`'s words): what is computed once per item and
//! frame, in f64 on the host, before the shader evaluates `exact`'s model per pixel in f32. No task
//! logic: every number is the scene's own, or follows from it as `exact` and `viewport` define it.

use std::f64::consts::PI;

use wlx_scene::{Edge, Fill, Item, Scene, Shape, Viewport};

use crate::Refusal;
use crate::layout::*;

/// **How far past an item's reach its bounds go, in pixels**: `demoscreen.BOX_MARGIN_PX`, whose
/// boxes `exact.draw` is held to bit for bit (`tests/test_demoscreen.py`): at 3 pixels (12 samples
/// here) an item's coverage is exactly 0 on every sample outside, so skipping it there changes
/// nothing.
pub const BOX_MARGIN_PX: i64 = 3;

/// The light-sensor patches' levels for one refresh: full drive (true) or none.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Patches {
    pub task: bool,
    pub flip: bool,
}

impl Patches {
    /// **The patches at refresh `refresh` of an off-screen draw**: the flip patch alternates every
    /// refresh, full drive on the even ones (refresh 0 lit); the task patch starts at none and is
    /// toggled only by a change shown (the display's refresh loop, build E's Task 5), which one
    /// frame drawn alone has not had.
    pub fn offscreen(refresh: u64) -> Patches {
        Patches { task: false, flip: refresh.is_multiple_of(2) }
    }
}

/// The buffer, and the panel it draws.
#[derive(Debug, Clone, PartialEq)]
pub struct Packed {
    pub words: Vec<u32>,
    pub pixels: [u32; 2],
    /// **The drawer's work in items**: how many (tile, item) pairs the tiles list (`tiles`), each a
    /// tile whose pixels test that item's bounds and draw it where they hold it. An item off the
    /// panel, or seen by no eye, adds none.
    pub visits: u64,
}

fn refuse<T>(sentence: String) -> Result<T, Refusal> {
    Err(Refusal(sentence))
}

struct Words(Vec<u32>);

impl Words {
    fn f(&mut self, at: u32, value: f64) {
        self.0[at as usize] = (value as f32).to_bits();
    }
    fn u(&mut self, at: u32, value: u32) {
        self.0[at as usize] = value;
    }
    fn v3(&mut self, at: u32, value: [f64; 3]) {
        for (i, x) in value.iter().enumerate() {
            self.f(at + i as u32, *x);
        }
    }
}

/// **An item's direction and its own rightward and upward axes** at `(x_deg, y_deg)`, in f64:
/// `viewport.center` (`D · tan` per axis) and `viewport.local_true_angle`'s `ex` and `ey`.
pub fn frame_of(x_deg: f64, y_deg: f64) -> [[f64; 3]; 3] {
    let unit = |v: [f64; 3]| {
        let n = (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).sqrt();
        [v[0] / n, v[1] / n, v[2] / n]
    };
    let c = unit([x_deg.to_radians().tan(), y_deg.to_radians().tan(), 1.0]);
    let ex = unit([1.0 - c[0] * c[0], -c[0] * c[1], -c[0] * c[2]]);
    let ey = [c[1] * ex[2] - c[2] * ex[1], c[2] * ex[0] - c[0] * ex[2], c[0] * ex[1] - c[1] * ex[0]];
    [c, ex, ey]
}

/// `exact._sees`: a viewport for both eyes sees every item, an eye's sees its own and both's.
fn sees(item: &Item, vp: &Viewport) -> bool {
    vp.eye == "both" || item.eye == "both" || item.eye == vp.eye
}

/// Where an item is in `vp`'s eye: its right-eye direction in the right eye, else its left's (as
/// `exact._local` reads them).
fn at_in(item: &Item, vp: &Viewport) -> [f64; 2] {
    if vp.eye == "right" { item.at_right } else { item.at_left }
}

/// `demoscreen._reach_deg`: how far from its direction an item's light can reach, degrees of true
/// angle; `None` for the whole screen.
pub fn reach_deg(item: &Item) -> Option<f64> {
    let far = |points: &[[f64; 2]]| points.iter().map(|p| p[0].hypot(p[1])).fold(0.0, f64::max);
    let reach = match &item.shape {
        Shape::Circle { size } => size / 2.0,
        Shape::Ellipse { width, height } => width.abs().max(height.abs()) / 2.0,
        Shape::Rect { width, height } => (width / 2.0).hypot(height / 2.0),
        Shape::Cross { size, thickness } => (size / 2.0).hypot(thickness / 2.0),
        Shape::Ring { inner, outer } => inner.abs().max(outer.abs()) / 2.0,
        Shape::RegularPolygon { size, .. } => size / 2.0,
        Shape::Vertices { points } => far(points),
        Shape::Path { points, width } => far(points) + width / 2.0,
        Shape::WholeScreen => return None,
    };
    let outline = item.outline.as_ref().map_or(0.0, |o| o.width.abs() / 2.0);
    Some((reach + outline).abs())
}

/// `geometry.circle_extent_deg`: how far a true circle of `radius` degrees about `(x, y)` reaches
/// on each axis, either side of its center, in per-axis degrees.
pub fn circle_extent_deg(x: f64, y: f64, radius: f64) -> (f64, f64) {
    let (ax, ay) = (x.to_radians(), y.to_radians());
    let cx = ax.sin() * ay.cos();
    let cy = ax.cos() * ay.sin();
    let cz = ax.cos() * ay.cos();
    let norm2 = cx * cx + cy * cy + cz * cz;
    let reach = radius.to_radians().sin().abs();
    let side = |share: f64| {
        let ratio = reach / (1.0 - share * share / norm2).sqrt();
        if ratio >= 1.0 { 90.0 } else { ratio.asin().to_degrees() }
    };
    (side(cy), side(cx))
}

/// **The pixels of `vp` an item can change**, `[x0, y0, x1, y1)`: `demoscreen._box`'s, which
/// `exact.draw` is held to bit for bit. Its true circle of [`reach_deg`] about its direction in this
/// eye, mapped by `D · tan` and widened by [`BOX_MARGIN_PX`]; the whole viewport for the whole
/// screen, for an item within 1° of 90° off the axis, and for a window or a multiply, whose weight 0
/// still changes what is below them; `None` where the eye does not see it or it is off the panel.
pub fn bounds(item: &Item, vp: &Viewport) -> Option<[u32; 4]> {
    if !sees(item, vp) {
        return None;
    }
    let (w, h) = (vp.width_px as i64, vp.height_px as i64);
    let whole = Some([0, 0, w as u32, h as u32]);
    let Some(reach) = reach_deg(item) else { return whole };
    if item.combine == "window" || item.combine == "multiply" {
        return whole;
    }
    let [x, y] = at_in(item, vp);
    let (rx, ry) = circle_extent_deg(x, y, reach);
    let (left, right, bottom, top) = (x - rx, x + rx, y - ry, y + ry);
    if left.abs().max(right.abs()).max(bottom.abs()).max(top.abs()) >= 89.0 {
        return whole;
    }
    let d = vp.distance_cm;
    let [ax, ay] = vp.ahead_cm;
    let [px, py] = vp.pitch_cm;
    let col = |deg: f64| (d * deg.to_radians().tan() + ax) / px + w as f64 / 2.0;
    let row = |deg: f64| h as f64 / 2.0 - (d * deg.to_radians().tan() + ay) / py;
    let x0 = (col(left).floor() as i64 - BOX_MARGIN_PX).max(0);
    let y0 = (row(top).floor() as i64 - BOX_MARGIN_PX).max(0);
    let x1 = (col(right).ceil() as i64 + BOX_MARGIN_PX).min(w);
    let y1 = (row(bottom).ceil() as i64 + BOX_MARGIN_PX).min(h);
    if x0 < x1 && y0 < y1 { Some([x0 as u32, y0 as u32, x1 as u32, y1 as u32]) } else { None }
}

/// **Which items each tile of the panel can show** ([`TILE_PX`] square, row by row from the
/// top-left; the last row and column cut by the panel's edge): the items whose bounds in some
/// viewport ([`bounds`], in that viewport's pixels, placed on the panel at its first column) touch
/// a pixel of the tile, in drawing order. Returns the tiles across the panel and each tile's list.
/// A pixel draws only its tile's items, so an item costs nothing outside its bounds' tiles, and
/// changes nothing there: outside its bounds its coverage is 0 on every sample.
pub fn tiles(items: &[Item], vps: &[Viewport], pixels: [u32; 2]) -> (u32, Vec<Vec<u32>>) {
    let across = pixels[0].div_ceil(TILE_PX);
    let down = pixels[1].div_ceil(TILE_PX);
    let mut lists: Vec<Vec<u32>> = vec![vec![]; (across * down) as usize];
    for (index, item) in items.iter().enumerate() {
        for vp in vps {
            let Some([x0, y0, x1, y1]) = bounds(item, vp) else { continue };
            let left = vp.x0_px as u32 + x0;
            let right = vp.x0_px as u32 + x1;
            for ty in y0 / TILE_PX..=(y1 - 1) / TILE_PX {
                for tx in left / TILE_PX..=(right - 1) / TILE_PX {
                    let list = &mut lists[(ty * across + tx) as usize];
                    // Both eyes' bounds can share a tile: the item is listed once.
                    if list.last() != Some(&(index as u32)) {
                        list.push(index as u32);
                    }
                }
            }
        }
    }
    (across, lists)
}

/// The 3 × 3 whose rows turn CIE XYZ into the primaries' weights: the inverse of the matrix whose
/// columns are the primaries (`exact._weights` solves the same system).
fn to_weights(primaries: &[[f64; 3]; 3]) -> Result<[[f64; 3]; 3], Refusal> {
    let m = |r: usize, c: usize| primaries[c][r];
    let cof = |r0: usize, r1: usize, c0: usize, c1: usize| m(r0, c0) * m(r1, c1) - m(r0, c1) * m(r1, c0);
    let det = m(0, 0) * cof(1, 2, 1, 2) - m(0, 1) * cof(1, 2, 0, 2) + m(0, 2) * cof(1, 2, 0, 1);
    if !(det.is_finite() && det != 0.0) {
        return refuse(format!(
            "the calibration's primaries {primaries:?} are not independent, so no weights make a light"
        ));
    }
    let inv = [
        [cof(1, 2, 1, 2), -cof(0, 2, 1, 2), cof(0, 1, 1, 2)],
        [-cof(1, 2, 0, 2), cof(0, 2, 0, 2), -cof(0, 1, 0, 2)],
        [cof(1, 2, 0, 1), -cof(0, 2, 0, 1), cof(0, 1, 0, 1)],
    ];
    Ok(inv.map(|row| row.map(|x| x / det)))
}

/// The shape's kind, its two numbers, and its points (a polygon's vertices, a path's points), as
/// `exact.signed_distance` reads them: a circle's radius; an ellipse's and a rectangle's half width
/// and half height; a cross's longer and shorter half-lengths (exact's fold); a ring's outer and
/// inner radii; a path's half width; a regular polygon's `int(sides)` vertices on its circle, the
/// first at 90°.
fn shape_words(shape: &Shape) -> (u32, f64, f64, Vec<[f64; 2]>) {
    match shape {
        Shape::Circle { size } => (SHAPE_CIRCLE, size / 2.0, 0.0, vec![]),
        Shape::Ellipse { width, height } => (SHAPE_ELLIPSE, width / 2.0, height / 2.0, vec![]),
        Shape::Rect { width, height } => (SHAPE_RECT, width / 2.0, height / 2.0, vec![]),
        Shape::Cross { size, thickness } => {
            let (a, b) = (size / 2.0, thickness / 2.0);
            (SHAPE_CROSS, a.max(b), a.min(b), vec![])
        }
        Shape::Ring { inner, outer } => (SHAPE_RING, outer / 2.0, inner / 2.0, vec![]),
        Shape::RegularPolygon { sides, size } => {
            let (n, r) = (sides.trunc().max(0.0) as usize, size / 2.0);
            let points = (0..n)
                .map(|k| {
                    let a = (90.0 + 360.0 * k as f64 / n as f64).to_radians();
                    [r * a.cos(), r * a.sin()]
                })
                .collect();
            (SHAPE_POLYGON, 0.0, 0.0, points)
        }
        Shape::Vertices { points } => (SHAPE_POLYGON, 0.0, 0.0, points.clone()),
        Shape::Path { points, width } => (SHAPE_PATH, width / 2.0, 0.0, points.clone()),
        Shape::WholeScreen => (SHAPE_WHOLE, 0.0, 0.0, vec![]),
    }
}

fn combine_kind(item: &Item) -> Result<u32, Refusal> {
    Ok(match item.combine.as_str() {
        "cover" => COMBINE_COVER,
        "add" => COMBINE_ADD,
        "window" => COMBINE_WINDOW,
        "scotoma" => COMBINE_SCOTOMA,
        "multiply" => COMBINE_MULTIPLY,
        other => return refuse(format!("{:?} combines as {other:?}, which is no combination", item.name)),
    })
}

/// A grating's phase at local w = 0 at `frame`, radians in [0, 2π): `exact._phase` less its
/// `2π·sf·w`, with `t` the time since the item appeared.
pub fn phase0(phase_deg: f64, tf: f64, frame: u64, onset_frame: i64, frame_period: f64) -> f64 {
    let t = (frame as i64 - onset_frame) as f64 * frame_period;
    (phase_deg.to_radians() - 2.0 * PI * tf * t).rem_euclid(2.0 * PI)
}

/// **The scene at `frame`, as the drawer's buffer**, the patches at `patches`. Refused, with a
/// sentence, where `exact` refuses or has nothing to draw: a periphery other than true angle, a
/// combination it does not know, a multiply by an absolute light, a light asked of an item that
/// draws none, and a setup whose viewports or patches leave the panel.
pub fn pack(scene: &Scene, frame: u64, frame_period: f64, patches: Patches) -> Result<Packed, Refusal> {
    let setup = &scene.setup;
    let screen = &scene.screen;
    let [pw, ph] = setup.pixels;
    if pw == 0 || ph == 0 || pw > u32::MAX as u64 || ph > u32::MAX as u64 {
        return refuse(format!("a panel of {pw} × {ph} px has no pixels to draw"));
    }
    if screen.periphery != "true_angle" {
        return refuse(format!(
            "periphery {:?} is retired: every stimulus is drawn in true visual angle (the PI, 2026-10-19)",
            screen.periphery
        ));
    }
    let vps = &setup.viewports;
    if vps.is_empty() || vps.len() > MAX_VIEWPORTS as usize {
        return refuse(format!("a setup has one or two viewports, and this one has {}", vps.len()));
    }
    for vp in vps {
        if !matches!(vp.eye.as_str(), "both" | "left" | "right") {
            return refuse(format!("a viewport's eye is both, left or right, not {:?}", vp.eye));
        }
        if vp.width_px == 0 || vp.height_px == 0 || vp.x0_px + vp.width_px > pw || vp.height_px > ph {
            return refuse(format!(
                "the {} eye's viewport, {} × {} px from column {}, does not fit a panel of {pw} × {ph} px",
                vp.eye, vp.width_px, vp.height_px, vp.x0_px
            ));
        }
    }
    for (name, rect) in [("task", setup.task_patch), ("flip", setup.flip_patch)] {
        if !(rect[0] < rect[2] && rect[1] < rect[3] && rect[2] <= pw && rect[3] <= ph) {
            return refuse(format!("the {name} patch {rect:?} leaves a panel of {pw} × {ph} px"));
        }
    }
    for (channel, t) in ["red", "green", "blue"].iter().zip(&setup.transfer) {
        if t.levels.len() < 2 || t.levels.len() != t.fractions.len() {
            return refuse(format!(
                "the {channel} transfer pairs {} levels with {} fractions; a table has at least two of each",
                t.levels.len(),
                t.fractions.len()
            ));
        }
    }
    let weights = to_weights(&setup.primaries)?;

    let items = &screen.items;
    let item0 = H_VP0 + MAX_VIEWPORTS * VP_STRIDE;
    let mut words = Words(vec![0; (item0 + ITEM_STRIDE * items.len() as u32) as usize]);
    words.u(H_PANEL_W, pw as u32);
    words.u(H_PANEL_H, ph as u32);
    words.u(H_VIEWPORTS, vps.len() as u32);
    words.u(H_ITEMS, items.len() as u32);
    words.u(H_ITEM0, item0);
    for (r, row) in weights.iter().enumerate() {
        for (c, x) in row.iter().enumerate() {
            words.f(H_TO_WEIGHTS + 3 * r as u32 + c as u32, *x);
        }
    }
    for (at, rect, lit) in [(H_TASK, setup.task_patch, patches.task), (H_FLIP, setup.flip_patch, patches.flip)] {
        for (i, x) in rect.iter().enumerate() {
            words.u(at + i as u32, *x as u32);
        }
        words.f(at + 4, if lit { 1.0 } else { 0.0 });
    }
    for (k, vp) in vps.iter().enumerate() {
        let v = H_VP0 + VP_STRIDE * k as u32;
        words.u(v + V_X0, vp.x0_px as u32);
        words.u(v + V_W, vp.width_px as u32);
        words.u(v + V_H, vp.height_px as u32);
        words.f(v + V_PITCH_X, vp.pitch_cm[0]);
        words.f(v + V_PITCH_Y, vp.pitch_cm[1]);
        words.f(v + V_DISTANCE, vp.distance_cm);
        words.f(v + V_AHEAD_X, vp.ahead_cm[0]);
        words.f(v + V_AHEAD_Y, vp.ahead_cm[1]);
        words.v3(v + V_BACKGROUND, if vp.eye == "right" { screen.background_right } else { screen.background_left });
    }

    let mut points: Vec<[f64; 2]> = vec![];
    for (index, item) in items.iter().enumerate() {
        let b = item0 + ITEM_STRIDE * index as u32;
        let combine = combine_kind(item)?;
        let lightless = combine == COMBINE_WINDOW || combine == COMBINE_SCOTOMA;
        let (shape, p0, p1, these) = shape_words(&item.shape);
        words.u(b + I_SHAPE, shape);
        words.u(b + I_COMBINE, combine);
        words.f(b + I_P0, p0);
        words.f(b + I_P1, p1);
        // Each point's two words follow the items; the shader reads them from `I_POINTS`.
        words.u(b + I_POINTS, 2 * points.len() as u32);
        words.u(b + I_NPOINTS, these.len() as u32);
        points.extend(these);
        let (fill, light) = match &item.fill {
            _ if lightless => (FILL_NONE, None),
            Fill::Flat { xyz: Some(xyz), .. } => {
                if combine == COMBINE_MULTIPLY {
                    return refuse(format!(
                        "{:?} multiplies by an absolute light, which names no gain (multiply-needs-modulation)",
                        item.name
                    ));
                }
                (FILL_XYZ, Some(*xyz))
            }
            Fill::Flat { xyz: None, weber: Some(weber) } => {
                words.f(b + I_WEBER, *weber);
                (FILL_WEBER, None)
            }
            Fill::Flat { xyz: None, weber: None } => {
                return refuse(format!(
                    "{:?} {}s with a flat fill of no light; only a window or a scotoma draws none",
                    item.name, item.combine
                ));
            }
            Fill::Grating { sf, phase, tf, michelson, mean_xyz } => {
                let Some(m) = michelson else {
                    return refuse(format!(
                        "{:?} {}s with a grating of no contrast; only a window or a scotoma draws none",
                        item.name, item.combine
                    ));
                };
                words.f(b + I_SF, *sf);
                words.f(b + I_PHASE0, phase0(*phase, *tf, frame, item.onset_frame, frame_period));
                words.f(b + I_MICHELSON, *m);
                if let Some(mean) = mean_xyz {
                    words.u(b + I_HAS_MEAN, 1);
                    words.v3(b + I_MEAN, *mean);
                }
                (FILL_GRATING, None)
            }
        };
        words.u(b + I_FILL, fill);
        if let Some(xyz) = light {
            words.v3(b + I_LIGHT, xyz);
        }
        let (edge, p, applies) = match &item.edge {
            Edge::Hard { applies } => (EDGE_HARD, 0.0, applies),
            Edge::RaisedCosine { width, applies } => (EDGE_RAISED_COSINE, *width, applies),
            Edge::Gaussian { sigma, applies } => (EDGE_GAUSSIAN, *sigma, applies),
        };
        words.u(b + I_EDGE, edge);
        words.f(b + I_EDGE_P, p);
        // exact.draw: the profile multiplies the weight where the edge applies to opacity, and is
        // the pattern's envelope otherwise.
        words.u(b + I_APPLIES, if applies.as_deref() == Some("opacity") { APPLIES_OPACITY } else { APPLIES_CONTRAST });
        words.f(b + I_OPACITY, item.opacity);
        let th = item.orientation.to_radians();
        words.f(b + I_COS, th.cos());
        words.f(b + I_SIN, th.sin());
        if let Some(outline) = &item.outline {
            words.u(b + I_OUTLINE, 1);
            words.f(b + I_OUTLINE_W, outline.width);
            words.v3(b + I_OUTLINE_XYZ, outline.xyz);
        }
        for (k, vp) in vps.iter().enumerate() {
            let [x, y] = at_in(item, vp);
            let f = frame_of(x, y);
            for (i, axis) in f.iter().enumerate() {
                words.v3(b + I_FRAME + 9 * k as u32 + 3 * i as u32, *axis);
            }
            if let Some(r) = bounds(item, vp) {
                for (i, x) in r.iter().enumerate() {
                    words.u(b + I_BOUNDS + 4 * k as u32 + i as u32, *x);
                }
            }
        }
    }

    // The points, then each channel's levels and fractions.
    let points0 = words.0.len() as u32;
    for index in 0..items.len() as u32 {
        let at = (item0 + ITEM_STRIDE * index + I_POINTS) as usize;
        words.0[at] += points0;
    }
    for p in &points {
        words.0.push((p[0] as f32).to_bits());
        words.0.push((p[1] as f32).to_bits());
    }
    for (channel, t) in setup.transfer.iter().enumerate() {
        words.u(H_TRANSFER + 2 * channel as u32, words.0.len() as u32);
        words.u(H_TRANSFER + 2 * channel as u32 + 1, t.levels.len() as u32);
        words.0.extend(t.levels.iter().chain(&t.fractions).map(|x| (*x as f32).to_bits()));
    }
    // The tiles' entries, then their lists.
    let pixels = [pw as u32, ph as u32];
    let (across, lists) = tiles(items, vps, pixels);
    words.u(H_TILES_X, across);
    let tile0 = words.0.len() as u32;
    words.u(H_TILE0, tile0);
    words.0.resize(words.0.len() + 2 * lists.len(), 0);
    let mut visits = 0u64;
    for (t, list) in lists.iter().enumerate() {
        let start = words.0.len() as u32;
        words.u(tile0 + 2 * t as u32, start);
        words.u(tile0 + 2 * t as u32 + 1, list.len() as u32);
        words.0.extend_from_slice(list);
        visits += list.len() as u64;
    }
    Ok(Packed { words: words.0, pixels, visits })
}
