//! The drawer's host side, everywhere (no device): the buffer's layout, what is computed once per
//! item in f64, the bounds and the refusals. The shader itself is held to `exact` by
//! `tests/test_display_match.py` on a Vulkan device.

use std::f64::consts::PI;

use wlx_scene::{Edge, Fill, Item, Outline, Scene, Screen, Setup, Shape, Transfer, Viewport};

use crate::layout::*;
use crate::*;

fn viewport(eye: &str, x0: u64, width: u64) -> Viewport {
    Viewport {
        eye: eye.into(),
        width_px: width,
        height_px: 216,
        x0_px: x0,
        pitch_cm: [0.1536, 0.1541],
        distance_cm: 50.0,
        ahead_cm: [0.0, 0.0],
    }
}

fn item(name: &str, shape: Shape) -> Item {
    Item {
        name: name.into(),
        order: [0, 0],
        layer: 0,
        combine: "cover".into(),
        opacity: 1.0,
        eye: "both".into(),
        at_left: [4.0, 3.0],
        at_right: [4.0, 3.0],
        orientation: 37.0,
        shape,
        fill: Fill::Flat { xyz: Some([50.0, 52.0, 55.0]), weber: None },
        edge: Edge::Hard { applies: Some("opacity".into()) },
        outline: None,
        onset_frame: 0,
    }
}

fn scene(items: Vec<Item>, viewports: Vec<Viewport>) -> Scene {
    let linear = || Transfer { levels: vec![0.0, 1.0], fractions: vec![0.0, 1.0] };
    Scene {
        setup: Setup {
            setup_id: 1,
            pixels: [384, 216],
            viewports,
            primaries: [[41.24, 21.26, 1.93], [35.76, 71.52, 11.92], [18.05, 7.22, 95.05]],
            transfer: [linear(), linear(), linear()],
            task_patch: [0, 210, 6, 216],
            flip_patch: [378, 210, 384, 216],
        },
        screen: Screen {
            setup: "direct".into(),
            periphery: "true_angle".into(),
            background_left: [19.0, 20.0, 21.8],
            background_right: [19.0, 20.0, 21.8],
            items,
            schema: 1,
        },
        change: false,
    }
}

fn f(words: &[u32], at: u32) -> f32 {
    f32::from_bits(words[at as usize])
}

#[test]
fn the_layouts_fields_do_not_overlap() {
    assert!(H_VP0 > H_TILE0 && H_TILE0 > H_TILES_X && H_TILES_X >= H_FLIP + 5);
    assert!(H_FLIP >= H_TASK + 5 && H_TASK >= H_TO_WEIGHTS + 9);
    assert!(TILE_PX % 8 == 0, "a tile is whole workgroups");
    assert!(H_TO_WEIGHTS >= H_TRANSFER + 6 && H_TRANSFER > H_ITEM0);
    assert!(V_BACKGROUND + 3 <= VP_STRIDE);
    assert!(I_FRAME + 9 * MAX_VIEWPORTS <= I_BOUNDS && I_BOUNDS + 4 * MAX_VIEWPORTS <= ITEM_STRIDE);
    assert!(I_OUTLINE_XYZ + 3 <= I_FRAME && I_MEAN + 3 <= I_OUTLINE_W && I_LIGHT + 3 <= I_WEBER);
    let mut names: Vec<&str> = ALL.iter().map(|(n, _)| *n).collect();
    names.sort();
    names.dedup();
    assert_eq!(names.len(), ALL.len(), "each name once");
}

#[test]
fn an_items_frame_is_its_direction_and_two_axes_at_right_angles() {
    let [c, ex, ey] = frame_of(20.0, -7.0);
    let dot = |a: [f64; 3], b: [f64; 3]| a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
    let want = [20f64.to_radians().tan(), (-7f64).to_radians().tan(), 1.0];
    let n = dot(want, want).sqrt();
    for i in 0..3 {
        assert!((c[i] - want[i] / n).abs() < 1e-15);
    }
    for (a, b) in [(c, ex), (c, ey), (ex, ey)] {
        assert!(dot(a, b).abs() < 1e-15);
    }
    for a in [c, ex, ey] {
        assert!((dot(a, a) - 1.0).abs() < 1e-15);
    }
    // viewport.local_true_angle: ex is [1, 0, 0] less its part along c, ey = c × ex points up.
    let along = [1.0 - c[0] * c[0], -c[0] * c[1], -c[0] * c[2]];
    let n = dot(along, along).sqrt();
    for i in 0..3 {
        assert!((ex[i] - along[i] / n).abs() < 1e-15);
    }
    assert!(ey[1] > 0.0);
}

#[test]
fn the_weights_matrix_is_the_primaries_inverse() {
    let s = scene(vec![], vec![viewport("both", 0, 384)]);
    let packed = pack(&s, 0, 1.0 / 240.0, Patches::offscreen(0)).expect("packs");
    let p = s.setup.primaries;
    for r in 0..3 {
        for c in 0..3 {
            let got: f64 = (0..3).map(|k| f(&packed.words, H_TO_WEIGHTS + 3 * r + k) as f64 * p[c][k as usize]).sum();
            let want = if r as usize == c { 1.0 } else { 0.0 };
            assert!((got - want).abs() < 1e-5, "row {r}, primary {c}: {got}");
        }
    }
}

#[test]
fn a_gratings_phase_is_reduced_and_timed_from_its_onset() {
    let at = phase0(30.0, 2.0, 7, 3, 1.0 / 240.0);
    let want = 30f64.to_radians() - 2.0 * PI * 2.0 * 4.0 / 240.0;
    assert!((0.0..2.0 * PI).contains(&at));
    assert!(((at - want).rem_euclid(2.0 * PI)).min((want - at).rem_euclid(2.0 * PI)) < 1e-12);
    assert_eq!(phase0(30.0, 0.0, 500, 0, 1.0 / 500.0), 30f64.to_radians());
    // Long after its onset the phase is still within one turn, so f32 keeps its precision.
    let late = phase0(30.0, 4.0, 100_000, 0, 1.0 / 240.0);
    let want = (30f64.to_radians() - 2.0 * PI * 4.0 * 100_000.0 / 240.0).rem_euclid(2.0 * PI);
    assert!((0.0..2.0 * PI).contains(&late) && (late - want).abs() < 1e-9, "{late}");
}

#[test]
fn bounds_hold_the_item_and_follow_its_eye() {
    let vp = viewport("both", 0, 384);
    let disc = item("d", Shape::Circle { size: 3.0 });
    let [x0, y0, x1, y1] = bounds(&disc, &vp).expect("on the panel");
    // Its center's pixel, by viewport.sample_cm's mapping read backwards.
    let col = (50.0 * 4f64.to_radians().tan()) / 0.1536 + 192.0;
    let row = 108.0 - (50.0 * 3f64.to_radians().tan()) / 0.1541;
    assert!((x0 as f64) < col && col < x1 as f64 && (y0 as f64) < row && row < y1 as f64);
    // `demoscreen._box` of the same item on the same viewport (computed 2026-11-21): the port gives
    // its numbers, a path's off the axes and a disc's cut by the viewport's edge too.
    assert_eq!([x0, y0, x1, y1], [203, 79, 227, 103]);
    let mut path = item("p", Shape::Path { points: vec![[0.0, 0.0], [3.0, 4.0]], width: 1.0 });
    path.at_left = [-20.0, -10.0];
    assert_eq!(bounds(&path, &vp), Some([33, 128, 112, 204]));
    let mut edge = disc.clone();
    edge.at_left = [29.5, 0.0];
    assert_eq!(bounds(&edge, &vp), Some([362, 95, 384, 121]));
    let mut window = disc.clone();
    window.combine = "window".into();
    assert_eq!(bounds(&window, &vp), Some([0, 0, 384, 216]));
    assert_eq!(bounds(&item("w", Shape::WholeScreen), &vp), Some([0, 0, 384, 216]));
    let mut left = disc.clone();
    left.eye = "left".into();
    assert_eq!(bounds(&left, &viewport("right", 192, 192)), None);
    assert!(bounds(&left, &viewport("left", 0, 192)).is_some());
    let mut away = disc.clone();
    away.at_left = [40.0, 0.0];
    assert_eq!(bounds(&away, &vp), None);
}

#[test]
fn bounds_reach_an_outline_and_a_path_s_width() {
    let mut ringed = item("r", Shape::Circle { size: 2.0 });
    assert_eq!(reach_deg(&ringed), Some(1.0));
    ringed.outline = Some(Outline { width: 0.5, xyz: [1.0, 1.0, 1.0] });
    assert_eq!(reach_deg(&ringed), Some(1.25));
    let path = item("p", Shape::Path { points: vec![[0.0, 0.0], [3.0, 4.0]], width: 1.0 });
    assert_eq!(reach_deg(&path), Some(5.5));
    // geometry.circle_extent_deg: on the axes, the radius; off them, further across.
    let (x, y) = circle_extent_deg(0.0, 0.0, 2.0);
    assert!((x - 2.0).abs() < 1e-12 && (y - 2.0).abs() < 1e-12);
    let (_, up) = circle_extent_deg(20.0, 10.0, 8.0);
    assert!((up - 8.50).abs() < 0.01, "{up}");
}

#[test]
fn each_item_is_packed_with_its_eye_s_direction_in_each_viewport() {
    let mut near = item("n", Shape::Rect { width: 2.0, height: 1.0 });
    near.at_left = [3.0, 1.0];
    near.at_right = [2.0, 1.0];
    let s = scene(vec![near], vec![viewport("left", 0, 192), viewport("right", 192, 192)]);
    let packed = pack(&s, 0, 1.0 / 240.0, Patches::offscreen(1)).expect("packs");
    let b = packed.words[H_ITEM0 as usize];
    for (k, at) in [(0u32, [3.0, 1.0]), (1, [2.0, 1.0])] {
        let want = frame_of(at[0], at[1]);
        for axis in 0..3u32 {
            for i in 0..3u32 {
                let got = f(&packed.words, b + I_FRAME + 9 * k + 3 * axis + i);
                assert_eq!(got, want[axis as usize][i as usize] as f32);
            }
        }
    }
    assert_eq!(packed.words[(b + I_SHAPE) as usize], SHAPE_RECT);
    assert_eq!((f(&packed.words, b + I_P0), f(&packed.words, b + I_P1)), (1.0, 0.5));
    // Refresh 1: the flip patch at none, the task patch at none.
    assert_eq!((f(&packed.words, H_FLIP + 4), f(&packed.words, H_TASK + 4)), (0.0, 0.0));
    assert_eq!(Patches::offscreen(0), Patches { task: false, flip: true });
}

#[test]
fn a_regular_polygon_s_vertices_start_at_90_degrees() {
    let s = scene(vec![item("t", Shape::RegularPolygon { sides: 3.0, size: 2.0 })], vec![viewport("both", 0, 384)]);
    let packed = pack(&s, 0, 1.0 / 240.0, Patches::offscreen(0)).expect("packs");
    let b = packed.words[H_ITEM0 as usize];
    let (at, n) = (packed.words[(b + I_POINTS) as usize], packed.words[(b + I_NPOINTS) as usize]);
    assert_eq!(n, 3);
    let point = |k: u32| (f(&packed.words, at + 2 * k), f(&packed.words, at + 2 * k + 1));
    assert!(point(0).0.abs() < 1e-7 && point(0).1 == 1.0);
    assert!((point(1).0 - (-(3f32).sqrt() / 2.0)).abs() < 1e-6 && (point(1).1 + 0.5).abs() < 1e-6);
}

#[test]
fn the_transfer_tables_follow_the_points_level_then_fraction() {
    let mut s = scene(vec![item("v", Shape::Vertices { points: vec![[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]] })], vec![viewport("both", 0, 384)]);
    s.setup.transfer[1] = Transfer { levels: vec![0.0, 0.5, 1.0], fractions: vec![0.0, 0.0, 1.0] };
    let packed = pack(&s, 0, 1.0 / 240.0, Patches::offscreen(0)).expect("packs");
    let at = packed.words[(H_TRANSFER + 2) as usize];
    assert_eq!(packed.words[(H_TRANSFER + 3) as usize], 3);
    let table: Vec<f32> = (0..6).map(|i| f(&packed.words, at + i)).collect();
    assert_eq!(table, vec![0.0, 0.5, 1.0, 0.0, 0.0, 1.0]);
    // Blue's table, the last, ends where the tiles' entries begin.
    assert_eq!(packed.words[H_TILE0 as usize], packed.words[(H_TRANSFER + 4) as usize] + 4);
}

#[test]
fn what_exact_refuses_is_refused_with_a_sentence() {
    let vp = || vec![viewport("both", 0, 384)];
    let refused = |s: Scene| pack(&s, 0, 1.0 / 240.0, Patches::offscreen(0)).expect_err("refused").0;
    let mut gain = item("g", Shape::Circle { size: 1.0 });
    gain.combine = "multiply".into();
    assert!(refused(scene(vec![gain], vp())).contains("multiplies by an absolute light"));
    let mut dark = item("d", Shape::Circle { size: 1.0 });
    dark.fill = Fill::Flat { xyz: None, weber: None };
    assert!(refused(scene(vec![dark.clone()], vp())).contains("only a window or a scotoma draws none"));
    dark.combine = "window".into();
    assert!(pack(&scene(vec![dark], vp()), 0, 1.0 / 240.0, Patches::offscreen(0)).is_ok());
    let mut odd = item("o", Shape::Circle { size: 1.0 });
    odd.combine = "blend".into();
    assert!(refused(scene(vec![odd], vp())).contains("which is no combination"));
    let mut s = scene(vec![], vp());
    s.screen.periphery = "center_scale".into();
    assert!(refused(s).contains("is retired"));
    let mut s = scene(vec![], vec![viewport("both", 0, 400)]);
    assert!(refused(s.clone()).contains("does not fit a panel of 384 × 216 px"));
    s.setup.viewports = vp();
    s.setup.flip_patch = [380, 210, 390, 216];
    assert!(refused(s.clone()).contains("the flip patch"));
    s.setup.flip_patch = [378, 210, 384, 216];
    s.setup.primaries[2] = s.setup.primaries[0];
    assert!(refused(s).contains("not independent"));
}

#[test]
fn a_10_bit_word_reads_as_its_three_codes() {
    assert_eq!(codes_of(0x3ff | (512 << 10) | (1 << 20) | (3 << 30)), [1023, 512, 1]);
    assert_eq!(codes_of(0), [0, 0, 0]);
}

#[test]
fn an_8_bit_word_reads_as_its_three_codes() {
    // B8G8R8A8: blue in the lowest byte, then green, red and alpha.
    assert_eq!(Format::B8g8r8a8Dithered.codes(0xff_c8_40_01), [200, 64, 1]);
    assert_eq!(Format::A2b10g10r10.codes(0x3ff), [1023, 0, 0]);
    assert_eq!(Format::named("b8g8r8a8-dithered"), Some(Format::B8g8r8a8Dithered));
    assert_eq!(Format::named("a2b10g10r10").map(Format::bits), Some(10));
    assert_eq!(Format::named("b8g8r8a8"), None);
}

#[test]
fn the_dither_pattern_holds_every_threshold_once() {
    // `exact.DITHER` (tests/test_exact.py holds the same numbers): sixteen thresholds, each once.
    let mut all: Vec<u32> = DITHER.iter().flatten().copied().collect();
    assert_eq!(all.len() as u32, DITHER_N * DITHER_N);
    all.sort();
    assert_eq!(all, (0..16).collect::<Vec<u32>>());
    assert_eq!(DITHER, [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]);
}

fn listed(lists: &[Vec<u32>], index: u32) -> Vec<usize> {
    lists.iter().enumerate().filter(|(_, l)| l.contains(&index)).map(|(t, _)| t).collect()
}

#[test]
fn each_tile_lists_the_items_its_pixels_can_show_in_drawing_order() {
    let vps = vec![viewport("both", 0, 384)];
    let disc = item("d", Shape::Circle { size: 3.0 });
    let mut away = disc.clone();
    away.at_left = [40.0, 0.0];
    let mut low = disc.clone();
    low.at_left = [-20.0, -10.0];
    let whole = item("w", Shape::WholeScreen);
    let items = vec![disc.clone(), away, low.clone(), whole];
    let (across, lists) = tiles(&items, &vps, [384, 216]);
    assert_eq!((across, lists.len()), (12, 12 * 7));
    // The disc's bounds [203, 79, 227, 103] (`bounds_hold_the_item_and_follow_its_eye`) touch tiles
    // 6 and 7 across, 2 and 3 down, and no other.
    assert_eq!(listed(&lists, 0), vec![2 * 12 + 6, 2 * 12 + 7, 3 * 12 + 6, 3 * 12 + 7]);
    // Off the panel: in no tile, so it costs nothing.
    assert!(listed(&lists, 1).is_empty());
    let [x0, y0, x1, y1] = bounds(&low, &vps[0]).unwrap();
    let mut want = vec![];
    for ty in y0 / 32..=(y1 - 1) / 32 {
        for tx in x0 / 32..=(x1 - 1) / 32 {
            want.push((ty * 12 + tx) as usize);
        }
    }
    assert_eq!(listed(&lists, 2), want);
    // The whole screen is in every tile; every list is in drawing order, each item once.
    assert_eq!(listed(&lists, 3).len(), lists.len());
    for list in &lists {
        assert!(list.windows(2).all(|w| w[0] < w[1]), "{list:?}");
    }
    let packed = pack(&scene(items, vps), 0, 1.0 / 240.0, Patches::offscreen(0)).unwrap();
    assert_eq!(packed.visits, lists.iter().map(|l| l.len() as u64).sum::<u64>());
    // The buffer holds each tile's list where its entry says.
    let w = &packed.words;
    let entry = (w[H_TILE0 as usize] + 2 * (2 * 12 + 6)) as usize;
    let (start, len) = (w[entry] as usize, w[entry + 1] as usize);
    assert_eq!(&w[start..start + len], &[0, 3]);
    assert_eq!(w[H_TILES_X as usize], 12);
}

#[test]
fn an_item_both_eyes_see_is_listed_once_in_each_tile_and_by_each_eye_s_place() {
    let vps = vec![viewport("left", 0, 192), viewport("right", 192, 192)];
    let mut near = item("n", Shape::Circle { size: 3.0 });
    near.at_left = [1.0, 0.0];
    near.at_right = [-1.0, 0.0];
    let mut right_only = near.clone();
    right_only.eye = "right".into();
    let (_, lists) = tiles(&[near.clone(), right_only.clone()], &vps, [384, 216]);
    let both = listed(&lists, 0);
    let right = listed(&lists, 1);
    // The right eye's tiles are its own bounds placed at its first column, 192.
    let [x0, _, x1, _] = bounds(&right_only, &vps[1]).unwrap();
    assert!(right.iter().all(|t| (((192 + x0) / 32) as usize..=((192 + x1 - 1) / 32) as usize).contains(&(t % 12))));
    // The left eye's place adds tiles the right eye's does not, and none is listed twice.
    assert!(both.len() > right.len() && right.iter().all(|t| both.contains(t)));
    for list in &lists {
        let mut seen = list.clone();
        seen.dedup();
        assert_eq!(&seen, list);
    }
    // A seam inside a tile (column 200, in the tile from 192 to 224): an item at each eye's inner
    // edge has both eyes' bounds in that tile, and is listed there once.
    let seam = vec![viewport("left", 0, 200), viewport("right", 200, 184)];
    let mut inner = item("i", Shape::Circle { size: 2.0 });
    inner.at_left = [16.0, 0.0];
    inner.at_right = [-15.0, 0.0];
    let [lx0, _, lx1, _] = bounds(&inner, &seam[0]).unwrap();
    let [rx0, _, rx1, _] = bounds(&inner, &seam[1]).unwrap();
    assert!((lx0 / 32..=(lx1 - 1) / 32).contains(&6) && ((200 + rx0) / 32..=(200 + rx1 - 1) / 32).contains(&6));
    let (_, lists) = tiles(&[inner], &seam, [384, 216]);
    assert!(lists.iter().any(|l| l == &vec![0]));
    assert!(lists.iter().all(|l| l.len() <= 1), "listed once in each tile");
}

// ---- the packer, rewritten in place (the refresh loop, build E's Task 5) ---------------------

/// Heap allocations made on this thread, counted for `a_frame_makes_nothing_on_the_heap` (the test
/// threads run side by side, so each counts its own).
struct Counting;

thread_local! {
    static ALLOCATED: std::cell::Cell<u64> = const { std::cell::Cell::new(0) };
}

fn allocated() -> u64 {
    ALLOCATED.with(|c| c.get())
}

unsafe impl std::alloc::GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: std::alloc::Layout) -> *mut u8 {
        let _ = ALLOCATED.try_with(|c| c.set(c.get() + 1));
        unsafe { std::alloc::System.alloc(layout) }
    }
    unsafe fn realloc(&self, ptr: *mut u8, layout: std::alloc::Layout, new_size: usize) -> *mut u8 {
        let _ = ALLOCATED.try_with(|c| c.set(c.get() + 1));
        unsafe { std::alloc::System.realloc(ptr, layout, new_size) }
    }
    unsafe fn dealloc(&self, ptr: *mut u8, layout: std::alloc::Layout) {
        unsafe { std::alloc::System.dealloc(ptr, layout) }
    }
}

#[global_allocator]
static COUNTING: Counting = Counting;

/// Each tile's list as the buffer holds it.
fn lists_in(words: &[u32]) -> Vec<Vec<u32>> {
    let across = words[H_TILES_X as usize] as usize;
    let down = (words[H_PANEL_H as usize] as usize).div_ceil(TILE_PX as usize);
    let tile0 = words[H_TILE0 as usize] as usize;
    (0..across * down)
        .map(|t| {
            let (start, len) = (words[tile0 + 2 * t] as usize, words[tile0 + 2 * t + 1] as usize);
            words[start..start + len].to_vec()
        })
        .collect()
}

fn moved(items: &mut [Item], step: f64) {
    for (k, item) in items.iter_mut().enumerate() {
        item.at_left[0] += step * (k as f64 + 1.0);
        item.at_right[0] -= step;
        item.orientation += 3.0;
        item.opacity = 0.5 + 0.1 * (k % 3) as f64;
    }
}

#[test]
fn a_frame_rewrites_what_moved_and_lists_the_tiles_as_tiles_does() {
    let seam = vec![viewport("left", 0, 200), viewport("right", 200, 184)];
    let mut near = item("n", Shape::Circle { size: 3.0 });
    near.at_left = [16.0, 0.0];
    near.at_right = [-15.0, 0.0];
    let mut poly = item("p", Shape::RegularPolygon { sides: 5.0, size: 4.0 });
    poly.eye = "right".into();
    let mut grating = item("g", Shape::Rect { width: 5.0, height: 3.0 });
    grating.fill = Fill::Grating { sf: 2.0, phase: 30.0, tf: 4.0, michelson: Some(0.5), mean_xyz: None };
    grating.at_left = [-10.0, -4.0];
    // One that leaves the panel as it moves (its bounds go empty, and must not stay where they were).
    let mut leaving = item("l", Shape::Circle { size: 2.0 });
    leaving.eye = "left".into();
    leaving.at_left = [10.0, 5.0];
    let mut sc = scene(vec![near, poly, grating, leaving], seam.clone());
    let mut packer = Packer::new([384, 216], 8, Packer::static_words(&sc));
    packer.layout(&sc).unwrap();
    for frame in 0..6u64 {
        let patches = Patches { task: frame % 3 == 0, flip: frame % 2 == 0 };
        packer.frame(&sc, frame, 1.0 / 240.0, patches, Shown::Items);
        // The buffer is the one `pack` makes of the same scene at the same frame, word for word.
        let fresh = pack(&sc, frame, 1.0 / 240.0, patches).unwrap();
        assert_eq!(packer.words(), &fresh.words[..], "frame {frame}");
        assert_eq!(packer.visits, fresh.visits);
        let (_, want) = tiles(&sc.screen.items, &seam, [384, 216]);
        assert_eq!(lists_in(packer.words()), want, "frame {frame}");
        let gone = seam.iter().all(|vp| bounds(&sc.screen.items[3], vp).is_none());
        assert_eq!(gone, frame >= 2, "frame {frame}: the fourth item leaves the panel at frame 2");
        moved(&mut sc.screen.items, 1.5);
    }
    // The background alone: every list empty, nothing visited, the items' words left as they were.
    let before = packer.words()[..H_TILE0 as usize].to_vec();
    packer.frame(&sc, 6, 1.0 / 240.0, Patches { task: false, flip: true }, Shown::Background);
    assert_eq!(packer.visits, 0);
    assert!(lists_in(packer.words()).iter().all(|l| l.is_empty()));
    assert_eq!(&packer.words()[..H_TILE0 as usize - 2], &before[..H_TILE0 as usize - 2]);
    // A repeated refresh: the patches' levels alone change.
    let held = packer.words().to_vec();
    packer.patches(Patches { task: true, flip: false });
    let changed: Vec<usize> = (0..held.len()).filter(|&i| held[i] != packer.words()[i]).collect();
    assert_eq!(changed, vec![(H_TASK + 4) as usize, (H_FLIP + 4) as usize]);
}

#[test]
fn a_frame_makes_nothing_on_the_heap() {
    // The pop-out's heaviest screen's size: 37 items on the rig's 3840 × 2160 panel.
    let vps = vec![Viewport { width_px: 3840, height_px: 2160, ..viewport("both", 0, 3840) }];
    let mut items: Vec<Item> = (0..37)
        .map(|k| {
            let mut it = item(&format!("d{k}"), Shape::Circle { size: 1.5 });
            it.at_left = [-18.0 + (k % 9) as f64 * 4.5, -9.0 + (k / 9) as f64 * 4.5];
            it.at_right = it.at_left;
            it
        })
        .collect();
    items[36].shape = Shape::RegularPolygon { sides: 6.0, size: 2.0 };
    let mut sc = scene(items, vps);
    sc.setup.pixels = [3840, 2160];
    sc.setup.task_patch = [0, 2060, 100, 2160];
    sc.setup.flip_patch = [3740, 2060, 3840, 2160];
    let mut packer = Packer::new([3840, 2160], 64, 4096);
    packer.layout(&sc).unwrap();
    packer.frame(&sc, 0, 1.0 / 240.0, Patches { task: false, flip: true }, Shown::Items);
    let capacity = packer.capacity();
    let start = allocated();
    for frame in 1..200u64 {
        moved(&mut sc.screen.items, if frame % 40 < 20 { 0.3 } else { -0.3 });
        let shown = if frame % 50 == 49 { Shown::Background } else { Shown::Items };
        packer.frame(&sc, frame, 1.0 / 240.0, Patches { task: frame % 7 == 0, flip: frame % 2 == 0 }, shown);
        packer.patches(Patches { task: true, flip: false });
    }
    packer.frame(&sc, 200, 1.0 / 240.0, Patches { task: false, flip: true }, Shown::Items);
    assert_eq!(allocated() - start, 0, "a frame made something on the heap");
    assert_eq!(packer.capacity(), capacity);
    assert!(packer.visits >= 37);
    // The count would see one: the check can fail.
    let before = allocated();
    let made = vec![0u8; 16];
    assert_eq!(allocated() - before, 1);
    drop(made);
}

#[test]
fn a_layout_the_buffer_was_not_made_for_is_refused_with_a_sentence() {
    let vps = vec![viewport("both", 0, 384)];
    let three = scene(vec![item("a", Shape::Circle { size: 1.0 }); 3], vps.clone());
    let mut packer = Packer::new([384, 216], 2, 1024);
    assert_eq!(
        packer.layout(&three).unwrap_err().0,
        "the layout has 3 items, and this display was started for at most 2 (--max-items)"
    );
    let mut other = scene(vec![item("a", Shape::Circle { size: 1.0 })], vps.clone());
    other.setup.pixels = [400, 216];
    assert_eq!(
        packer.layout(&other).unwrap_err().0,
        "the layout is for a panel of 400 × 216 px, and this display draws 384 × 216 px"
    );
    let mut many = scene(vec![item("a", Shape::Vertices { points: vec![[0.0, 0.0]; 600] })], vps);
    many.screen.items[0].combine = "cover".into();
    let mut small = Packer::new([384, 216], 2, 64);
    let refused = small.layout(&many).unwrap_err().0;
    assert!(refused.starts_with("the layout's points and transfer tables need a buffer of "), "{refused}");
}

#[test]
fn black_has_no_viewport_and_no_patch() {
    let words = black([384, 216]);
    assert_eq!((words[H_PANEL_W as usize], words[H_PANEL_H as usize], words[H_VIEWPORTS as usize]), (384, 216, 0));
    for at in [H_TASK, H_FLIP] {
        assert_eq!(&words[at as usize..at as usize + 5], &[0; 5]);
    }
    assert_eq!(words[H_TILES_X as usize], 12);
    assert!(lists_in(&words).iter().all(|l| l.is_empty()));
}
