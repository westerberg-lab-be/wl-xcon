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

/// **The scene at `frame`, as the drawer's buffer**, the patches at `patches`: [`Packer`] sized
/// for this scene alone, its layout and this frame packed. Refused, with a sentence, where `exact`
/// refuses or has nothing to draw: a periphery other than true angle, a combination it does not
/// know, a multiply by an absolute light, a light asked of an item that draws none, and a setup
/// whose viewports or patches leave the panel.
pub fn pack(scene: &Scene, frame: u64, frame_period: f64, patches: Patches) -> Result<Packed, Refusal> {
    let [pw, ph] = scene.setup.pixels;
    if pw == 0 || ph == 0 || pw > u32::MAX as u64 || ph > u32::MAX as u64 {
        return refuse(format!("a panel of {pw} × {ph} px has no pixels to draw"));
    }
    let items = scene.screen.items.len();
    let mut packer = Packer::new([pw as u32, ph as u32], items, Packer::static_words(scene));
    packer.layout(scene)?;
    packer.frame(scene, frame, frame_period, patches, Shown::Items);
    Ok(Packed { words: packer.words().to_vec(), pixels: packer.pixels, visits: packer.visits })
}

/// What a refresh draws of the layout [`Packer::layout`] packed.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Shown {
    /// The items over each eye's background.
    Items,
    /// Each eye's background alone (the rig service gone quiet: every tile's list empty).
    Background,
}

/// **The drawer's buffer, made once and rewritten in place** (the refresh loop, build E's Task 5):
/// sized at [`Packer::new`] for at most `max_items` items on a panel of `pixels`, so that neither a
/// new layout ([`Packer::layout`], refused where it would not fit) nor a frame's live numbers
/// ([`Packer::frame`]) grows it. A frame rewrites only what the live numbers and the frame number
/// change (each item's opacity, orientation, grating phase, direction and bounds in each eye) and
/// the tiles' lists, which follow the bounds; [`Packer::frame`] makes nothing on the heap.
#[derive(Debug, Clone)]
pub struct Packer {
    words: Vec<u32>,
    pixels: [u32; 2],
    max_items: usize,
    /// The layout's item count, and the word its tiles' entries start at (everything before is
    /// the layout's and the frame's per-item words).
    items: usize,
    fixed: usize,
    across: u32,
    down: u32,
    /// Per tile: its list's length, then its list's next word (`frame`'s second pass); and the last
    /// item listed in it, so an item both eyes' bounds share a tile with is listed there once.
    counts: Vec<u32>,
    last: Vec<u32>,
    /// The (tile, item) pairs the last frame listed ([`Packed::visits`]).
    pub visits: u64,
}

/// The words before the first item: the header and the viewports.
const ITEM0: u32 = H_VP0 + MAX_VIEWPORTS * VP_STRIDE;

impl Packer {
    /// **A buffer for at most `max_items` items on a panel of `pixels`**, `static_words` more for
    /// a layout's points and transfer tables: its whole capacity made here, the most a frame can
    /// list (every item in every tile) included.
    pub fn new(pixels: [u32; 2], max_items: usize, static_words: usize) -> Packer {
        let across = pixels[0].div_ceil(TILE_PX);
        let down = pixels[1].div_ceil(TILE_PX);
        let tiles = (across * down) as usize;
        let capacity = ITEM0 as usize + ITEM_STRIDE as usize * max_items + static_words + 2 * tiles + tiles * max_items;
        Packer {
            words: Vec::with_capacity(capacity),
            pixels,
            max_items,
            items: 0,
            fixed: 0,
            across,
            down,
            counts: vec![0; tiles],
            last: vec![u32::MAX; tiles],
            visits: 0,
        }
    }

    /// The words a scene's points and transfer tables take ([`Packer::new`]'s `static_words`).
    pub fn static_words(scene: &Scene) -> usize {
        let points: usize = scene.screen.items.iter().map(|item| 2 * shape_words(&item.shape).3.len()).sum();
        points + scene.setup.transfer.iter().map(|t| 2 * t.levels.len()).sum::<usize>()
    }

    /// The buffer's words as the last [`Packer::frame`] left them.
    pub fn words(&self) -> &[u32] {
        &self.words
    }

    /// The most words the buffer can hold (the GPU's buffer is made this size).
    pub fn capacity(&self) -> usize {
        self.words.capacity()
    }

    pub fn pixels(&self) -> [u32; 2] {
        self.pixels
    }

    fn f(&mut self, at: u32, value: f64) {
        self.words[at as usize] = (value as f32).to_bits();
    }
    fn u(&mut self, at: u32, value: u32) {
        self.words[at as usize] = value;
    }
    fn v3(&mut self, at: u32, value: [f64; 3]) {
        for (i, x) in value.iter().enumerate() {
            self.f(at + i as u32, *x);
        }
    }

    /// **A layout's words**: refused, with a sentence, where [`pack`] refuses, where its panel is
    /// not this buffer's, and where it has more items or points than the buffer was made for. Its
    /// per-frame words are left for [`Packer::frame`]. Runs once per layout (a new generation),
    /// never per refresh.
    pub fn layout(&mut self, scene: &Scene) -> Result<(), Refusal> {
        self.items = 0;
        self.fixed = 0;
        self.words.clear();
        let setup = &scene.setup;
        let screen = &scene.screen;
        let [pw, ph] = setup.pixels;
        if [pw, ph] != [self.pixels[0] as u64, self.pixels[1] as u64] {
            return refuse(format!(
                "the layout is for a panel of {pw} × {ph} px, and this display draws {} × {} px",
                self.pixels[0], self.pixels[1]
            ));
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
        let items = &screen.items;
        if items.len() > self.max_items {
            return refuse(format!(
                "the layout has {} items, and this display was started for at most {} (--max-items)",
                items.len(),
                self.max_items
            ));
        }
        let static_words = Packer::static_words(scene);
        let tiles = (self.across * self.down) as usize;
        let need = ITEM0 as usize + ITEM_STRIDE as usize * items.len() + static_words + 2 * tiles + tiles * items.len();
        if need > self.capacity() {
            return refuse(format!(
                "the layout's points and transfer tables need a buffer of {need} words, and this display's holds {}",
                self.capacity()
            ));
        }
        let weights = to_weights(&setup.primaries)?;
        for item in items {
            combine_kind(item)?;
            fill_kind(item)?;
        }

        self.words.resize((ITEM0 + ITEM_STRIDE * items.len() as u32) as usize, 0);
        self.u(H_PANEL_W, pw as u32);
        self.u(H_PANEL_H, ph as u32);
        self.u(H_VIEWPORTS, vps.len() as u32);
        self.u(H_ITEMS, items.len() as u32);
        self.u(H_ITEM0, ITEM0);
        for (r, row) in weights.iter().enumerate() {
            for (c, x) in row.iter().enumerate() {
                self.f(H_TO_WEIGHTS + 3 * r as u32 + c as u32, *x);
            }
        }
        for (at, rect) in [(H_TASK, setup.task_patch), (H_FLIP, setup.flip_patch)] {
            for (i, x) in rect.iter().enumerate() {
                self.u(at + i as u32, *x as u32);
            }
        }
        for (k, vp) in vps.iter().enumerate() {
            let v = H_VP0 + VP_STRIDE * k as u32;
            self.u(v + V_X0, vp.x0_px as u32);
            self.u(v + V_W, vp.width_px as u32);
            self.u(v + V_H, vp.height_px as u32);
            self.f(v + V_PITCH_X, vp.pitch_cm[0]);
            self.f(v + V_PITCH_Y, vp.pitch_cm[1]);
            self.f(v + V_DISTANCE, vp.distance_cm);
            self.f(v + V_AHEAD_X, vp.ahead_cm[0]);
            self.f(v + V_AHEAD_Y, vp.ahead_cm[1]);
            self.v3(v + V_BACKGROUND, if vp.eye == "right" { screen.background_right } else { screen.background_left });
        }

        // Each item's words that its layout fixes; the points follow the items.
        let points0 = (ITEM0 + ITEM_STRIDE * items.len() as u32) as usize;
        let mut point_words = 0u32;
        for (index, item) in items.iter().enumerate() {
            let b = ITEM0 + ITEM_STRIDE * index as u32;
            let combine = combine_kind(item)?;
            let (shape, p0, p1, these) = shape_words(&item.shape);
            self.u(b + I_SHAPE, shape);
            self.u(b + I_COMBINE, combine);
            self.f(b + I_P0, p0);
            self.f(b + I_P1, p1);
            self.u(b + I_POINTS, points0 as u32 + point_words);
            self.u(b + I_NPOINTS, these.len() as u32);
            point_words += 2 * these.len() as u32;
            for p in &these {
                self.words.push((p[0] as f32).to_bits());
                self.words.push((p[1] as f32).to_bits());
            }
            let fill = fill_kind(item)?;
            self.u(b + I_FILL, fill);
            match &item.fill {
                _ if fill == FILL_NONE => {}
                Fill::Flat { xyz: Some(xyz), .. } => self.v3(b + I_LIGHT, *xyz),
                Fill::Flat { weber: Some(weber), .. } => self.f(b + I_WEBER, *weber),
                Fill::Grating { sf, michelson, mean_xyz, .. } => {
                    self.f(b + I_SF, *sf);
                    self.f(b + I_MICHELSON, michelson.expect("fill_kind refused a grating of no contrast"));
                    if let Some(mean) = mean_xyz {
                        self.u(b + I_HAS_MEAN, 1);
                        self.v3(b + I_MEAN, *mean);
                    }
                }
                Fill::Flat { .. } => unreachable!("fill_kind refused a flat fill of no light"),
            }
            let (edge, p, applies) = match &item.edge {
                Edge::Hard { applies } => (EDGE_HARD, 0.0, applies),
                Edge::RaisedCosine { width, applies } => (EDGE_RAISED_COSINE, *width, applies),
                Edge::Gaussian { sigma, applies } => (EDGE_GAUSSIAN, *sigma, applies),
            };
            self.u(b + I_EDGE, edge);
            self.f(b + I_EDGE_P, p);
            // exact.draw: the profile multiplies the weight where the edge applies to opacity, and is
            // the pattern's envelope otherwise.
            self.u(b + I_APPLIES, if applies.as_deref() == Some("opacity") { APPLIES_OPACITY } else { APPLIES_CONTRAST });
            if let Some(outline) = &item.outline {
                self.u(b + I_OUTLINE, 1);
                self.f(b + I_OUTLINE_W, outline.width);
                self.v3(b + I_OUTLINE_XYZ, outline.xyz);
            }
        }
        // Each channel's levels, then its fractions.
        for (channel, t) in setup.transfer.iter().enumerate() {
            let at = self.words.len() as u32;
            self.u(H_TRANSFER + 2 * channel as u32, at);
            self.u(H_TRANSFER + 2 * channel as u32 + 1, t.levels.len() as u32);
            for x in t.levels.iter().chain(&t.fractions) {
                self.words.push((*x as f32).to_bits());
            }
        }
        self.items = items.len();
        self.fixed = self.words.len();
        self.u(H_TILES_X, self.across);
        self.u(H_TILE0, self.fixed as u32);
        Ok(())
    }

    /// **One frame of the layout [`Packer::layout`] packed** (`scene` that layout, its live numbers
    /// applied): each item's opacity, orientation, grating phase at `frame`, and direction and
    /// bounds in each eye; the patches at `patches`; and each tile's list of the items its pixels
    /// can show ([`tiles`]'s lists, rebuilt in place), or every list empty for `Shown::Background`.
    /// Nothing is made on the heap: the buffer was made for the most a frame can list.
    pub fn frame(&mut self, scene: &Scene, frame: u64, frame_period: f64, patches: Patches, shown: Shown) {
        debug_assert_eq!(scene.screen.items.len(), self.items, "frame() after the layout it packed");
        let vps = &scene.setup.viewports;
        self.patches(patches);
        for (index, item) in scene.screen.items.iter().enumerate() {
            let b = ITEM0 + ITEM_STRIDE * index as u32;
            self.f(b + I_OPACITY, item.opacity);
            let th = item.orientation.to_radians();
            self.f(b + I_COS, th.cos());
            self.f(b + I_SIN, th.sin());
            // A grating's phase, where its fill is drawn as one (a window or a scotoma draws none).
            if let Fill::Grating { phase, tf, .. } = &item.fill
                && self.words[(b + I_FILL) as usize] == FILL_GRATING
            {
                self.f(b + I_PHASE0, phase0(*phase, *tf, frame, item.onset_frame, frame_period));
            }
            for (k, vp) in vps.iter().enumerate() {
                let [x, y] = at_in(item, vp);
                let f = frame_of(x, y);
                for (i, axis) in f.iter().enumerate() {
                    self.v3(b + I_FRAME + 9 * k as u32 + 3 * i as u32, *axis);
                }
                let r = bounds(item, vp).unwrap_or([0; 4]);
                for (i, x) in r.iter().enumerate() {
                    self.u(b + I_BOUNDS + 4 * k as u32 + i as u32, *x);
                }
            }
        }
        self.list_tiles(shown == Shown::Items);
    }

    /// The patches' levels alone (a refresh that repeats the content before it).
    pub fn patches(&mut self, patches: Patches) {
        self.f(H_TASK + 4, if patches.task { 1.0 } else { 0.0 });
        self.f(H_FLIP + 4, if patches.flip { 1.0 } else { 0.0 });
    }

    /// Each tile's list, from the items' bounds already in the buffer: counted, placed, then filled,
    /// in drawing order, an item once per tile.
    fn list_tiles(&mut self, any: bool) {
        let tiles = (self.across * self.down) as usize;
        let tile0 = self.fixed;
        self.words.truncate(tile0);
        self.words.resize(tile0 + 2 * tiles, 0);
        self.visits = 0;
        if !any || self.items == 0 {
            return;
        }
        let nvps = self.words[H_VIEWPORTS as usize] as usize;
        self.counts.fill(0);
        self.last.fill(u32::MAX);
        let mut total = 0usize;
        for pass in 0..2 {
            if pass == 1 {
                // Place each list after the entries, then fill it.
                let mut at = (tile0 + 2 * tiles) as u32;
                for t in 0..tiles {
                    let n = self.counts[t];
                    self.words[tile0 + 2 * t] = at;
                    self.words[tile0 + 2 * t + 1] = n;
                    self.counts[t] = at;
                    at += n;
                }
                self.words.resize(tile0 + 2 * tiles + total, 0);
                self.last.fill(u32::MAX);
            }
            for index in 0..self.items {
                let b = (ITEM0 + ITEM_STRIDE * index as u32) as usize;
                for k in 0..nvps {
                    let r = b + (I_BOUNDS + 4 * k as u32) as usize;
                    let [x0, y0, x1, y1] = [self.words[r], self.words[r + 1], self.words[r + 2], self.words[r + 3]];
                    if x0 >= x1 || y0 >= y1 {
                        continue;
                    }
                    let vp_x0 = self.words[(H_VP0 + VP_STRIDE * k as u32 + V_X0) as usize];
                    let (left, right) = (vp_x0 + x0, vp_x0 + x1);
                    for ty in y0 / TILE_PX..=(y1 - 1) / TILE_PX {
                        for tx in left / TILE_PX..=(right - 1) / TILE_PX {
                            let t = (ty * self.across + tx) as usize;
                            // Both eyes' bounds can share a tile: the item is listed once.
                            if self.last[t] == index as u32 {
                                continue;
                            }
                            self.last[t] = index as u32;
                            if pass == 0 {
                                self.counts[t] += 1;
                                total += 1;
                            } else {
                                let at = self.counts[t] as usize;
                                self.words[at] = index as u32;
                                self.counts[t] += 1;
                            }
                        }
                    }
                }
            }
        }
        self.visits = total as u64;
    }
}

/// **A black panel's buffer, with no patches**: no viewport, so every pixel is black (what the
/// display shows with no session, build E's Task 5). Its tiles' entries are there, empty.
pub fn black(pixels: [u32; 2]) -> Vec<u32> {
    let across = pixels[0].div_ceil(TILE_PX);
    let tiles = (across * pixels[1].div_ceil(TILE_PX)) as usize;
    let mut words = vec![0u32; ITEM0 as usize + 2 * tiles];
    words[H_PANEL_W as usize] = pixels[0];
    words[H_PANEL_H as usize] = pixels[1];
    words[H_ITEM0 as usize] = ITEM0;
    words[H_TILES_X as usize] = across;
    words[H_TILE0 as usize] = ITEM0;
    words
}

/// An item's fill kind, refused where `exact` has nothing to draw.
fn fill_kind(item: &Item) -> Result<u32, Refusal> {
    let combine = combine_kind(item)?;
    if combine == COMBINE_WINDOW || combine == COMBINE_SCOTOMA {
        return Ok(FILL_NONE);
    }
    Ok(match &item.fill {
        Fill::Flat { xyz: Some(_), .. } => {
            if combine == COMBINE_MULTIPLY {
                return refuse(format!(
                    "{:?} multiplies by an absolute light, which names no gain (multiply-needs-modulation)",
                    item.name
                ));
            }
            FILL_XYZ
        }
        Fill::Flat { xyz: None, weber: Some(_) } => FILL_WEBER,
        Fill::Flat { xyz: None, weber: None } => {
            return refuse(format!(
                "{:?} {}s with a flat fill of no light; only a window or a scotoma draws none",
                item.name, item.combine
            ));
        }
        Fill::Grating { michelson: None, .. } => {
            return refuse(format!(
                "{:?} {}s with a grating of no contrast; only a window or a scotoma draws none",
                item.name, item.combine
            ));
        }
        Fill::Grating { .. } => FILL_GRATING,
    })
}
