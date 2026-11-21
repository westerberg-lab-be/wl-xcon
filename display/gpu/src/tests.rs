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
    assert!(H_VP0 >= H_FLIP + 5 && H_FLIP >= H_TASK + 5 && H_TASK >= H_TO_WEIGHTS + 9);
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
    assert_eq!(packed.words.len() as u32, packed.words[(H_TRANSFER + 4) as usize] + 4);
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
