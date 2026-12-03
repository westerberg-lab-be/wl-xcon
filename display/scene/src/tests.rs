//! The reader on its own. `tests/test_display_wire.py` holds it to `wl_xcon/display.py`'s writer
//! through `wlx-peer decode`; these build messages by hand, as Values, to reach each refusal.

use super::*;

fn st(v: &str) -> Value {
    Value::Str(v.to_string())
}

fn f(v: f64) -> Value {
    Value::Float(v)
}

fn int(v: i128) -> Value {
    Value::Int(v)
}

fn arr(items: Vec<Value>) -> Value {
    Value::Array(items)
}

fn map(pairs: Vec<(&str, Value)>) -> Value {
    Value::Map(pairs.into_iter().map(|(k, v)| (st(k), v)).collect())
}

fn floats(v: &[f64]) -> Value {
    arr(v.iter().map(|x| f(*x)).collect())
}

fn ints(v: &[i128]) -> Value {
    arr(v.iter().map(|x| int(*x)).collect())
}

fn block(kind: &str, mut fields: Vec<(&str, Value)>) -> Value {
    fields.insert(0, (KIND, st(kind)));
    map(fields)
}

/// A transfer whose numbers do not round-trip through a decimal shortcut: thirds, a subnormal.
fn transfer() -> Value {
    map(vec![
        ("levels", floats(&[0.0, 1.0 / 3.0, 0.7000000000000001, 1.0])),
        ("fractions", floats(&[0.0, 5e-324, 0.1 + 0.2, 1.0])),
    ])
}

fn setup() -> Value {
    map(vec![
        ("setup_id", int(7)),
        ("pixels", ints(&[3840, 2160])),
        (
            "viewports",
            arr(vec![map(vec![
                ("eye", st("both")),
                ("width_px", int(3840)),
                ("height_px", int(2160)),
                ("x0_px", int(0)),
                ("pitch_cm", floats(&[0.0153638, 0.0154134])),
                ("distance_cm", f(50.0)),
                ("ahead_cm", floats(&[0.0, 0.0])),
            ])]),
        ),
        ("primaries", arr(vec![floats(&[41.2, 21.2, 1.9]), floats(&[35.8, 71.5, 11.9]), floats(&[18.0, 7.2, 95.0])])),
        ("transfer", arr(vec![transfer(), transfer(), transfer()])),
        ("task_patch", ints(&[0, 2060, 100, 2160])),
        ("flip_patch", ints(&[3740, 2060, 3840, 2160])),
    ])
}

fn item(name: &str, fill: Value) -> Value {
    block(
        "Item",
        vec![
            ("name", st(name)),
            ("order", ints(&[0, 0])),
            ("layer", int(0)),
            ("combine", st("over")),
            ("opacity", f(1.0)),
            ("eye", st("both")),
            ("at_left", floats(&[1.0, 2.0])),
            ("at_right", floats(&[1.0, 2.0])),
            ("orientation", f(0.0)),
            ("shape", block("Circle", vec![("size", int(2))])),
            ("fill", fill),
            ("edge", block("Hard", vec![("applies", st("opacity"))])),
            ("outline", Value::Nil),
            ("onset_frame", int(0)),
        ],
    )
}

fn flat() -> Value {
    block("ResolvedFlat", vec![("xyz", floats(&[38.0, 40.0, 43.6])), ("weber", Value::Nil)])
}

fn grating() -> Value {
    block(
        "ResolvedGrating",
        vec![("sf", f(2.0)), ("phase", f(30.0)), ("tf", f(1.0)), ("michelson", f(0.5)), ("mean_xyz", Value::Nil)],
    )
}

fn screen(items: Vec<Value>) -> Value {
    block(
        "Screen",
        vec![
            ("setup", st("direct")),
            ("periphery", st("true_angle")),
            ("background_left", floats(&[0.0, 0.0, 0.0])),
            ("background_right", floats(&[0.0, 0.0, 0.0])),
            ("items", arr(items)),
            ("schema", int(1)),
        ],
    )
}

fn message(screen: Value) -> Value {
    map(vec![
        ("schema", int(1)),
        ("setup", Value::Bin(to_msgpack(&setup()))),
        ("screen", screen),
        ("change", Value::Bool(true)),
    ])
}

fn bytes(v: &Value) -> Vec<u8> {
    to_msgpack(v)
}

fn refused(v: &Value) -> String {
    decode(&bytes(v)).expect_err("refused").0
}

/// `v` with the mapping at `path` (keys into mappings, indices into lists) changed by `edit`.
fn edited(v: &Value, path: &[&str], edit: &dyn Fn(&mut Vec<(Value, Value)>)) -> Value {
    let mut out = v.clone();
    let mut at = &mut out;
    for step in path {
        at = match at {
            Value::Map(pairs) => &mut pairs.iter_mut().find(|(k, _)| *k == st(step)).expect("key").1,
            Value::Array(items) => &mut items[step.parse::<usize>().expect("index")],
            _ => panic!("no step {step}"),
        };
    }
    match at {
        Value::Map(pairs) => edit(pairs),
        _ => panic!("not a mapping"),
    }
    out
}

#[test]
fn a_message_decodes_into_its_setup_and_screen() {
    let scene = decode(&bytes(&message(screen(vec![item("a", flat()), item("b", grating())])))).unwrap();
    assert!(scene.change);
    assert_eq!(scene.setup.setup_id, 7);
    assert_eq!(scene.setup.task_patch, [0, 2060, 100, 2160]);
    assert_eq!(scene.screen.items.len(), 2);
    assert_eq!(scene.screen.items[0].shape, Shape::Circle { size: 2.0 });
    assert_eq!(scene.screen.items[1].fill, Fill::Grating {
        sf: 2.0,
        phase: 30.0,
        tf: 1.0,
        michelson: Some(0.5),
        mean_xyz: None
    });
}

#[test]
fn the_setup_carries_the_transfer_bit_for_bit() {
    let scene = decode(&bytes(&message(screen(vec![])))).unwrap();
    let t = &scene.setup.transfer[2];
    let want_levels = [0.0, 1.0 / 3.0, 0.7000000000000001, 1.0];
    let want_fractions = [0.0, 5e-324, 0.1 + 0.2, 1.0];
    assert_eq!(t.levels.iter().map(|x| x.to_bits()).collect::<Vec<_>>(),
               want_levels.iter().map(|x: &f64| x.to_bits()).collect::<Vec<_>>());
    assert_eq!(t.fractions.iter().map(|x| x.to_bits()).collect::<Vec<_>>(),
               want_fractions.iter().map(|x: &f64| x.to_bits()).collect::<Vec<_>>());
    // And through the canonical JSON, which reads back to the same bits.
    let json = scene.to_json();
    assert!(json.contains("\"fractions\":[0.0,5e-324,0.30000000000000004,1.0]"), "{json}");
}

#[test]
fn another_schema_is_refused_before_anything_else_is_read() {
    let msg = edited(&message(screen(vec![])), &[], &|p| {
        p.retain(|(k, _)| *k != st("setup"));
        p[0].1 = int(2);
    });
    assert_eq!(
        refused(&msg),
        "a layout message of schema 2 arrived, and this display reads schema 1, so it is not drawn rather than \
         guessed at"
    );
    let msg = edited(&message(screen(vec![])), &["screen"], &|p| {
        p.last_mut().unwrap().1 = int(3);
    });
    assert!(refused(&msg).starts_with("screen: a screen description of schema 3 arrived"), "{}", refused(&msg));
}

#[test]
fn a_kind_not_on_the_list_is_refused_with_the_list() {
    let msg = message(screen(vec![item("a", flat())]));
    let disc = edited(&msg, &["screen", "items", "0", "shape"], &|p| p[0].1 = st("Disc"));
    let said = refused(&disc);
    assert!(said.starts_with("screen.items[0].shape: 'Disc' is no kind a screen description is made of: it is made of "),
            "{said}");
    assert!(said.ends_with(&WIRE_KINDS.join(", ")), "{said}");
}

#[test]
fn a_missing_or_an_extra_field_is_refused_naming_both_lists() {
    let msg = message(screen(vec![item("a", flat())]));
    let extra = edited(&msg, &["screen", "items", "0", "shape"], &|p| p.push((st("radius"), f(1.0))));
    assert_eq!(refused(&extra), "screen.items[0].shape: a Circle carries size, and this one carries size, radius");
    let missing = edited(&msg, &["screen", "items", "0"], &|p| p.retain(|(k, _)| *k != st("opacity")));
    assert!(refused(&missing).starts_with("screen.items[0]: a Item carries name, order, layer, combine, opacity,"),
            "{}", refused(&missing));
    assert!(!refused(&missing).ends_with("opacity, eye, at_left, at_right, orientation, shape, fill, edge, outline, onset_frame, kind"));
}

#[test]
fn a_tasks_fill_before_resolve_is_no_items_fill() {
    let task_fill = block("Flat", vec![("color", Value::Nil), ("contrast", Value::Nil)]);
    let said = refused(&message(screen(vec![item("a", task_fill)])));
    assert_eq!(
        said,
        "screen.items[0].fill: a Flat is no fill (a Flat is a task's block, before screen.resolve binds it); here \
         the wire carries one of ResolvedFlat, ResolvedGrating"
    );
}

#[test]
fn a_field_of_the_wrong_type_is_refused_where_it_is() {
    let msg = message(screen(vec![item("a", flat())]));
    let wrong = edited(&msg, &["screen", "items", "0", "shape"], &|p| p[1].1 = Value::Bool(true));
    assert_eq!(refused(&wrong), "screen.items[0].shape.size is a number, and this one is True");
}

#[test]
fn bytes_after_the_message_are_refused() {
    let mut b = bytes(&message(screen(vec![])));
    b.push(0xc0);
    let said = decode(&b).expect_err("refused").0;
    assert!(said.contains("the 1 after it are no part of it"), "{said}");
}

#[test]
fn live_numbers_go_to_each_item_in_order_and_phase_only_to_a_grating() {
    let mut scene = decode(&bytes(&message(screen(vec![item("a", flat()), item("b", grating())])))).unwrap();
    let live: Vec<f64> = (0..PER_ITEM * 3).map(|i| i as f64 + 0.5).collect();
    scene.apply_live(&live);
    let (a, b) = (&scene.screen.items[0], &scene.screen.items[1]);
    assert_eq!((a.at_left, a.at_right, a.orientation, a.opacity), ([0.5, 1.5], [2.5, 3.5], 4.5, 5.5));
    assert_eq!(a.fill, Fill::Flat { xyz: Some([38.0, 40.0, 43.6]), weber: None });
    assert_eq!((b.at_left, b.at_right, b.orientation, b.opacity), ([7.5, 8.5], [9.5, 10.5], 11.5, 12.5));
    assert!(matches!(b.fill, Fill::Grating { phase, .. } if phase == 13.5));
}

#[test]
#[should_panic(expected = "a frame block of 7 live numbers for 2 items, which need 14")]
fn a_frame_block_short_of_the_items_is_never_read_short() {
    let mut scene = decode(&bytes(&message(screen(vec![item("a", flat()), item("b", grating())])))).unwrap();
    scene.apply_live(&[0.0; 7]);
}

#[test]
fn an_offscreen_input_carries_one_frame_block_of_its_items() {
    let layout = bytes(&message(screen(vec![item("a", grating())])));
    let live: Vec<u8> = (0..PER_ITEM).flat_map(|i| (i as f64).to_le_bytes()).collect();
    let input = |live: Vec<u8>| {
        bytes(&map(vec![
            ("schema", int(1)),
            ("layout", Value::Bin(layout.clone())),
            ("frame", int(12)),
            ("frame_period", f(0.002)),
            ("live", Value::Bin(live)),
        ]))
    };
    let got = decode_offscreen(&input(live.clone())).unwrap();
    assert_eq!((got.frame, got.frame_period, got.live.len()), (12, 0.002, PER_ITEM));
    assert_eq!(got.live[6], 6.0);
    let said = decode_offscreen(&input(live[..48].to_vec())).expect_err("refused").0;
    assert_eq!(said, "live is 48 bytes, and 1 items carry 7 numbers of 8 bytes each, 56 bytes");
}

#[test]
fn the_kind_list_is_the_wires_and_every_kind_has_its_fields() {
    assert_eq!(FIELDS.map(|(k, _)| k), WIRE_KINDS);
    let json = kinds_json();
    assert!(json.starts_with("{\"kinds\":[[\"Circle\",[\"size\"]],"), "{json}");
}
