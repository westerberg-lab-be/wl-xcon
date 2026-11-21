//! `wlx_scene`: the display's reader of the rig service's layout message (`wl_xcon/display.py`).
//!
//! A layout slot (ADR-0013) holds one msgpack message, `{"schema", "setup", "screen", "change"}`:
//! the session's setup (`encode_setup`: viewports, the calibration's primaries and transfer tables,
//! the patches), the screen's layout (`screen.to_wire` without the frame number and the frame
//! period), and whether showing it is a change the task patch marks. [`decode`] reads it into a
//! [`Scene`], and [`Scene::apply_live`] puts one frame's live numbers (the frame block's, in
//! `wlx_shm::LIVE_FIELDS`' order) into its items.
//!
//! **Read as `screen.from_wire` reads it**: each block by its `kind` from the closed list
//! [`WIRE_KINDS`], with exactly that block's fields ([`FIELDS`]); a kind not on the list, a block
//! missing a field or carrying one it has not, and another schema are refused, each with a sentence
//! ([`Refusal`]), never guessed at. Being typed, it is stricter than `from_wire` in two ways, both
//! said in the sentence: every field must be the type the drawer reads (a number, a word, a list of
//! so many), and a block must be one that belongs where it is: an item's fill is a `ResolvedFlat` or
//! a `ResolvedGrating` and its outline a `ResolvedOutline`, never `look`'s `Flat`, `SineGrating` or
//! `Outline`, which are a task's, before `screen.resolve` binds them.
//!
//! No task logic: nothing here computes a position or a light; the rig service has computed them all.

use std::collections::BTreeMap;
use std::fmt;

use serde::de::{Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
use serde::ser::{Serialize, SerializeMap, SerializeSeq, Serializer};

/// The layout message's own schema (`display.WIRE_SCHEMA`).
pub const WIRE_SCHEMA: u64 = 1;
/// The screen description's schema (`screen.SCHEMA`).
pub const SCREEN_SCHEMA: u64 = 1;
/// The key that names a block's kind (`screen.KIND`).
pub const KIND: &str = "kind";
/// Live numbers per item (`wlx_shm::LIVE_FIELDS`).
pub const PER_ITEM: usize = wlx_shm::LIVE_FIELDS.len();

/// **Every block a screen description is made of** (`screen.WIRE_KINDS`, in its order): `look`'s
/// shapes, fills, edges and outline, the resolved fills and outline, `Item` and `Screen`.
pub const WIRE_KINDS: [&str; 20] = [
    "Circle", "Ellipse", "Rect", "Cross", "RegularPolygon", "Vertices", "Ring", "Path", "WholeScreen",
    "Flat", "SineGrating", "Hard", "RaisedCosine", "GaussianEdge", "Outline", "ResolvedFlat",
    "ResolvedGrating", "ResolvedOutline", "Item", "Screen",
];

/// Each kind's fields, in its dataclass's order (`dataclasses.fields`); the `Screen` as a layout
/// carries it, without `frame` and `frame_period`.
pub const FIELDS: [(&str, &[&str]); 20] = [
    ("Circle", &["size"]),
    ("Ellipse", &["width", "height"]),
    ("Rect", &["width", "height"]),
    ("Cross", &["size", "thickness"]),
    ("RegularPolygon", &["sides", "size"]),
    ("Vertices", &["points"]),
    ("Ring", &["inner", "outer"]),
    ("Path", &["points", "width"]),
    ("WholeScreen", &[]),
    ("Flat", &["color", "contrast"]),
    ("SineGrating", &["sf", "phase", "tf", "direction", "contrast", "mean"]),
    ("Hard", &["applies"]),
    ("RaisedCosine", &["width", "applies"]),
    ("GaussianEdge", &["sigma", "applies"]),
    ("Outline", &["width", "color"]),
    ("ResolvedFlat", &["xyz", "weber"]),
    ("ResolvedGrating", &["sf", "phase", "tf", "michelson", "mean_xyz"]),
    ("ResolvedOutline", &["width", "xyz"]),
    (
        "Item",
        &[
            "name", "order", "layer", "combine", "opacity", "eye", "at_left", "at_right", "orientation",
            "shape", "fill", "edge", "outline", "onset_frame",
        ],
    ),
    ("Screen", &["setup", "periphery", "background_left", "background_right", "items", "schema"]),
];

const SHAPES: &[&str] = &[
    "Circle", "Ellipse", "Rect", "Cross", "RegularPolygon", "Vertices", "Ring", "Path", "WholeScreen",
];
const FILLS: &[&str] = &["ResolvedFlat", "ResolvedGrating"];
const EDGES: &[&str] = &["Hard", "RaisedCosine", "GaussianEdge"];
const MESSAGE_KEYS: &[&str] = &["schema", "setup", "screen", "change"];
const SETUP_KEYS: &[&str] =
    &["setup_id", "pixels", "viewports", "primaries", "transfer", "task_patch", "flip_patch"];
const VIEWPORT_KEYS: &[&str] =
    &["eye", "width_px", "height_px", "x0_px", "pitch_cm", "distance_cm", "ahead_cm"];
const TRANSFER_KEYS: &[&str] = &["levels", "fractions"];
const OFFSCREEN_KEYS: &[&str] = &["schema", "layout", "frame", "frame_period", "live"];

// ---- the refusal ----------------------------------------------------------------------------------

/// Why a message is not drawn: one sentence, naming what was wrong and where.
#[derive(Debug, Clone, PartialEq)]
pub struct Refusal(pub String);

impl fmt::Display for Refusal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for Refusal {}

fn refuse<T>(sentence: String) -> Result<T, Refusal> {
    Err(Refusal(sentence))
}

// ---- msgpack, as data -----------------------------------------------------------------------------

/// A msgpack value, as serde's data model gives it: what [`decode`] reads the message into before it
/// checks a single kind or field.
#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    Nil,
    Bool(bool),
    Int(i128),
    Float(f64),
    Str(String),
    Bin(Vec<u8>),
    Array(Vec<Value>),
    Map(Vec<(Value, Value)>),
}

struct ValueVisitor;

impl<'de> Visitor<'de> for ValueVisitor {
    type Value = Value;

    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("a msgpack value")
    }
    fn visit_bool<E>(self, v: bool) -> Result<Value, E> {
        Ok(Value::Bool(v))
    }
    fn visit_i64<E>(self, v: i64) -> Result<Value, E> {
        Ok(Value::Int(v as i128))
    }
    fn visit_u64<E>(self, v: u64) -> Result<Value, E> {
        Ok(Value::Int(v as i128))
    }
    fn visit_f32<E>(self, v: f32) -> Result<Value, E> {
        Ok(Value::Float(v as f64))
    }
    fn visit_f64<E>(self, v: f64) -> Result<Value, E> {
        Ok(Value::Float(v))
    }
    fn visit_str<E>(self, v: &str) -> Result<Value, E> {
        Ok(Value::Str(v.to_string()))
    }
    fn visit_string<E>(self, v: String) -> Result<Value, E> {
        Ok(Value::Str(v))
    }
    fn visit_bytes<E>(self, v: &[u8]) -> Result<Value, E> {
        Ok(Value::Bin(v.to_vec()))
    }
    fn visit_byte_buf<E>(self, v: Vec<u8>) -> Result<Value, E> {
        Ok(Value::Bin(v))
    }
    fn visit_unit<E>(self) -> Result<Value, E> {
        Ok(Value::Nil)
    }
    fn visit_none<E>(self) -> Result<Value, E> {
        Ok(Value::Nil)
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Value, A::Error> {
        let mut out = Vec::new();
        while let Some(v) = seq.next_element()? {
            out.push(v);
        }
        Ok(Value::Array(out))
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Value, A::Error> {
        let mut out = Vec::new();
        while let Some((k, v)) = map.next_entry()? {
            out.push((k, v));
        }
        Ok(Value::Map(out))
    }
}

impl<'de> Deserialize<'de> for Value {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Value, D::Error> {
        d.deserialize_any(ValueVisitor)
    }
}

impl Serialize for Value {
    fn serialize<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        match self {
            Value::Nil => s.serialize_unit(),
            Value::Bool(b) => s.serialize_bool(*b),
            Value::Int(i) if *i < 0 => s.serialize_i64(*i as i64),
            Value::Int(i) => s.serialize_u64(*i as u64),
            Value::Float(v) => s.serialize_f64(*v),
            Value::Str(v) => s.serialize_str(v),
            Value::Bin(v) => s.serialize_bytes(v),
            Value::Array(items) => {
                let mut seq = s.serialize_seq(Some(items.len()))?;
                for item in items {
                    seq.serialize_element(item)?;
                }
                seq.end()
            }
            Value::Map(pairs) => {
                let mut map = s.serialize_map(Some(pairs.len()))?;
                for (k, v) in pairs {
                    map.serialize_entry(k, v)?;
                }
                map.end()
            }
        }
    }
}

/// `bytes` as one msgpack value, refusing what is not msgpack or has bytes after its end.
pub fn value_of(bytes: &[u8], what: &str) -> Result<Value, Refusal> {
    let mut de = rmp_serde::Deserializer::new(std::io::Cursor::new(bytes));
    let value = Value::deserialize(&mut de)
        .map_err(|e| Refusal(format!("{what} is not one msgpack value ({e}), so it is not drawn")))?;
    let used = de.position() as usize;
    if used != bytes.len() {
        return refuse(format!(
            "{what} is {} bytes and its msgpack value ends at byte {used}: the {} after it are no \
             part of it, so it is not drawn",
            bytes.len(),
            bytes.len() - used
        ));
    }
    Ok(value)
}

/// `value` as msgpack (tests, and peers that write a message).
pub fn to_msgpack(value: &Value) -> Vec<u8> {
    rmp_serde::to_vec(value).expect("a Value always encodes")
}

/// A value as a sentence says it, as `repr` would where it can.
fn describe(v: &Value) -> String {
    match v {
        Value::Nil => "None".into(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        Value::Int(i) => i.to_string(),
        Value::Float(x) => format!("{x:?}"),
        Value::Str(s) => format!("'{s}'"),
        Value::Bin(b) => format!("{} bytes", b.len()),
        Value::Array(a) => format!("a list of {}", a.len()),
        Value::Map(m) => format!("a mapping of {}", m.len()),
    }
}

// ---- reading checked fields -----------------------------------------------------------------------

/// A mapping with exactly the keys it should carry.
struct Fields<'a> {
    at: String,
    pairs: &'a [(Value, Value)],
}

impl<'a> Fields<'a> {
    fn get(&self, name: &str) -> &'a Value {
        self.pairs
            .iter()
            .find(|(k, _)| matches!(k, Value::Str(s) if s == name))
            .map(|(_, v)| v)
            .expect("the keys were checked")
    }
    fn at(&self, name: &str) -> String {
        if self.at.is_empty() { name.to_string() } else { format!("{}.{name}", self.at) }
    }
    fn f64(&self, name: &str) -> Result<f64, Refusal> {
        number(self.get(name), &self.at(name))
    }
    fn opt_f64(&self, name: &str) -> Result<Option<f64>, Refusal> {
        match self.get(name) {
            Value::Nil => Ok(None),
            v => number(v, &self.at(name)).map(Some),
        }
    }
    fn i64(&self, name: &str) -> Result<i64, Refusal> {
        whole(self.get(name), &self.at(name))
    }
    fn u64(&self, name: &str) -> Result<u64, Refusal> {
        count(self.get(name), &self.at(name))
    }
    fn str(&self, name: &str) -> Result<String, Refusal> {
        word(self.get(name), &self.at(name))
    }
    fn opt_str(&self, name: &str) -> Result<Option<String>, Refusal> {
        match self.get(name) {
            Value::Nil => Ok(None),
            v => word(v, &self.at(name)).map(Some),
        }
    }
    fn bool(&self, name: &str) -> Result<bool, Refusal> {
        match self.get(name) {
            Value::Bool(b) => Ok(*b),
            v => refuse(format!("{} is True or False, and this one is {}", self.at(name), describe(v))),
        }
    }
    fn floats<const N: usize>(&self, name: &str) -> Result<[f64; N], Refusal> {
        floats::<N>(self.get(name), &self.at(name))
    }
    fn opt_floats<const N: usize>(&self, name: &str) -> Result<Option<[f64; N]>, Refusal> {
        match self.get(name) {
            Value::Nil => Ok(None),
            v => floats::<N>(v, &self.at(name)).map(Some),
        }
    }
    fn counts<const N: usize>(&self, name: &str) -> Result<[u64; N], Refusal> {
        let at = self.at(name);
        let items = list(self.get(name), &at, Some(N))?;
        let mut out = [0u64; N];
        for (i, v) in items.iter().enumerate() {
            out[i] = count(v, &format!("{at}[{i}]"))?;
        }
        Ok(out)
    }
    fn float_list(&self, name: &str) -> Result<Vec<f64>, Refusal> {
        let at = self.at(name);
        list(self.get(name), &at, None)?
            .iter()
            .enumerate()
            .map(|(i, v)| number(v, &format!("{at}[{i}]")))
            .collect()
    }
    fn points(&self, name: &str) -> Result<Vec<[f64; 2]>, Refusal> {
        let at = self.at(name);
        list(self.get(name), &at, None)?
            .iter()
            .enumerate()
            .map(|(i, v)| floats::<2>(v, &format!("{at}[{i}]")))
            .collect()
    }
}

fn number(v: &Value, at: &str) -> Result<f64, Refusal> {
    match v {
        Value::Float(x) => Ok(*x),
        Value::Int(i) => Ok(*i as f64),
        other => refuse(format!("{at} is a number, and this one is {}", describe(other))),
    }
}

fn whole(v: &Value, at: &str) -> Result<i64, Refusal> {
    match v {
        Value::Int(i) if i64::try_from(*i).is_ok() => Ok(*i as i64),
        other => refuse(format!("{at} is a whole number, and this one is {}", describe(other))),
    }
}

fn count(v: &Value, at: &str) -> Result<u64, Refusal> {
    match v {
        Value::Int(i) if u64::try_from(*i).is_ok() => Ok(*i as u64),
        other => refuse(format!("{at} is a whole number, 0 or above, and this one is {}", describe(other))),
    }
}

fn word(v: &Value, at: &str) -> Result<String, Refusal> {
    match v {
        Value::Str(s) => Ok(s.clone()),
        other => refuse(format!("{at} is a word, and this one is {}", describe(other))),
    }
}

fn list<'a>(v: &'a Value, at: &str, len: Option<usize>) -> Result<&'a [Value], Refusal> {
    match (v, len) {
        (Value::Array(items), Some(n)) if items.len() == n => Ok(items),
        (Value::Array(items), None) => Ok(items),
        (other, Some(n)) => refuse(format!("{at} is a list of {n}, and this one is {}", describe(other))),
        (other, None) => refuse(format!("{at} is a list, and this one is {}", describe(other))),
    }
}

fn floats<const N: usize>(v: &Value, at: &str) -> Result<[f64; N], Refusal> {
    let items = list(v, at, Some(N))?;
    let mut out = [0.0; N];
    for (i, item) in items.iter().enumerate() {
        out[i] = number(item, &format!("{at}[{i}]"))?;
    }
    Ok(out)
}

fn joined(names: &[&str]) -> String {
    names.join(", ")
}

/// A mapping's string keys, refusing any other key.
fn keys<'a>(pairs: &'a [(Value, Value)], at: &str) -> Result<Vec<&'a str>, Refusal> {
    pairs
        .iter()
        .map(|(k, _)| match k {
            Value::Str(s) => Ok(s.as_str()),
            other => refuse(format!("{at} is a mapping of words, and one of its keys is {}", describe(other))),
        })
        .collect()
}

/// A plain mapping (the message, the setup) with exactly `wanted`'s keys.
fn record<'a>(v: &'a Value, at: &str, what: &str, wanted: &[&str]) -> Result<Fields<'a>, Refusal> {
    let Value::Map(pairs) = v else {
        return refuse(format!("{what} is a mapping, and this one is {}", describe(v)));
    };
    let given = keys(pairs, at)?;
    if !same_names(&given, wanted) {
        return refuse(format!(
            "{what} carries {}, and this one carries {}",
            joined(wanted),
            if given.is_empty() { "nothing".to_string() } else { joined(&given) }
        ));
    }
    Ok(Fields { at: at.to_string(), pairs })
}

fn same_names(given: &[&str], wanted: &[&str]) -> bool {
    let mut a = given.to_vec();
    let mut b = wanted.to_vec();
    a.sort_unstable();
    b.sort_unstable();
    a == b
}

/// A block, as `screen._in` reads one: its kind from [`WIRE_KINDS`], exactly that kind's fields,
/// and then a kind that belongs at `at` (one of `allowed`, which `role` names).
fn block<'a>(v: &'a Value, at: &str, allowed: &[&str], role: &str) -> Result<(&'a str, Fields<'a>), Refusal> {
    let Value::Map(pairs) = v else {
        return refuse(format!(
            "{at}: a screen description's block is a mapping with its {KIND}, and this one is {}",
            describe(v)
        ));
    };
    let kind = pairs.iter().find(|(k, _)| matches!(k, Value::Str(s) if s == KIND)).map(|(_, v)| v);
    let name = match kind {
        Some(Value::Str(s)) if WIRE_KINDS.contains(&s.as_str()) => s.as_str(),
        other => {
            return refuse(format!(
                "{at}: {} is no kind a screen description is made of: it is made of {}",
                other.map_or("None".to_string(), describe),
                joined(&WIRE_KINDS)
            ));
        }
    };
    let given: Vec<&str> = keys(pairs, at)?.into_iter().filter(|k| *k != KIND).collect();
    let wanted = FIELDS.iter().find(|(k, _)| *k == name).expect("every kind has its fields").1;
    if !same_names(&given, wanted) {
        return refuse(format!(
            "{at}: a {name} carries {}, and this one carries {}",
            joined(wanted),
            if given.is_empty() { "nothing".to_string() } else { joined(&given) }
        ));
    }
    if !allowed.contains(&name) {
        let before = if ["Flat", "SineGrating", "Outline"].contains(&name) {
            format!(" (a {name} is a task's block, before screen.resolve binds it)")
        } else {
            String::new()
        };
        return refuse(format!(
            "{at}: a {name} is no {role}{before}; here the wire carries {}",
            if allowed.len() == 1 { format!("a {}", allowed[0]) } else { format!("one of {}", joined(allowed)) }
        ));
    }
    Ok((name, Fields { at: at.to_string(), pairs }))
}

// ---- the scene --------------------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq)]
pub enum Shape {
    Circle { size: f64 },
    Ellipse { width: f64, height: f64 },
    Rect { width: f64, height: f64 },
    Cross { size: f64, thickness: f64 },
    RegularPolygon { sides: f64, size: f64 },
    Vertices { points: Vec<[f64; 2]> },
    Ring { inner: f64, outer: f64 },
    Path { points: Vec<[f64; 2]>, width: f64 },
    WholeScreen,
}

/// An item's fill, resolved: `ResolvedFlat` or `ResolvedGrating`.
#[derive(Debug, Clone, PartialEq)]
pub enum Fill {
    Flat { xyz: Option<[f64; 3]>, weber: Option<f64> },
    Grating { sf: f64, phase: f64, tf: f64, michelson: Option<f64>, mean_xyz: Option<[f64; 3]> },
}

/// An edge; `applies` as `screen.resolve` resolved it (`"opacity"` or `"contrast"`).
#[derive(Debug, Clone, PartialEq)]
pub enum Edge {
    Hard { applies: Option<String> },
    RaisedCosine { width: f64, applies: Option<String> },
    Gaussian { sigma: f64, applies: Option<String> },
}

#[derive(Debug, Clone, PartialEq)]
pub struct Outline {
    pub width: f64,
    pub xyz: [f64; 3],
}

#[derive(Debug, Clone, PartialEq)]
pub struct Item {
    pub name: String,
    pub order: [i64; 2],
    pub layer: i64,
    pub combine: String,
    pub opacity: f64,
    pub eye: String,
    pub at_left: [f64; 2],
    pub at_right: [f64; 2],
    pub orientation: f64,
    pub shape: Shape,
    pub fill: Fill,
    pub edge: Edge,
    pub outline: Option<Outline>,
    pub onset_frame: i64,
}

/// A screen's layout: `screen.Screen` without the frame number and the frame period.
#[derive(Debug, Clone, PartialEq)]
pub struct Screen {
    pub setup: String,
    pub periphery: String,
    pub background_left: [f64; 3],
    pub background_right: [f64; 3],
    pub items: Vec<Item>,
    pub schema: u64,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Viewport {
    pub eye: String,
    pub width_px: u64,
    pub height_px: u64,
    /// Its first column on the panel: the viewports sit side by side in their order.
    pub x0_px: u64,
    pub pitch_cm: [f64; 2],
    pub distance_cm: f64,
    pub ahead_cm: [f64; 2],
}

/// One channel's measured transfer (`photometry.Transfer`), exactly as the calibration holds it.
#[derive(Debug, Clone, PartialEq)]
pub struct Transfer {
    pub levels: Vec<f64>,
    pub fractions: Vec<f64>,
}

/// The session's setup (`display.Setup`, `encode_setup`).
#[derive(Debug, Clone, PartialEq)]
pub struct Setup {
    pub setup_id: u64,
    pub pixels: [u64; 2],
    pub viewports: Vec<Viewport>,
    /// Red, green and blue, each as CIE XYZ (cd/m² at full drive).
    pub primaries: [[f64; 3]; 3],
    pub transfer: [Transfer; 3],
    /// `(x0, y0, x1, y1)` in panel pixels, rows from the top.
    pub task_patch: [u64; 4],
    pub flip_patch: [u64; 4],
}

/// One layout message, decoded.
#[derive(Debug, Clone, PartialEq)]
pub struct Scene {
    pub setup: Setup,
    pub screen: Screen,
    /// Whether showing it is a change the task patch marks.
    pub change: bool,
}

impl Scene {
    /// **One frame's live numbers into the items** (the frame block's, `display.live_numbers`'
    /// order): per item, each eye's direction, the orientation, the opacity, and a grating's phase
    /// (a phase for any other fill is not read). `live` holds at least [`PER_ITEM`] numbers per item
    /// (the block holds `max_items`' worth; what follows the last item is not read). Nothing is
    /// made: the numbers are copied into the items in place.
    pub fn apply_live(&mut self, live: &[f64]) {
        let items = &mut self.screen.items;
        assert!(
            live.len() >= items.len() * PER_ITEM,
            "a frame block of {} live numbers for {} items, which need {}",
            live.len(),
            items.len(),
            items.len() * PER_ITEM
        );
        for (item, l) in items.iter_mut().zip(live.chunks_exact(PER_ITEM)) {
            item.at_left = [l[0], l[1]];
            item.at_right = [l[2], l[3]];
            item.orientation = l[4];
            item.opacity = l[5];
            if let Fill::Grating { phase, .. } = &mut item.fill {
                *phase = l[6];
            }
        }
    }

    /// The scene as the message's plain data, canonical JSON (keys sorted; each number as Rust
    /// prints it, which reads back exactly): what `wlx-peer decode` prints, for the tests to hold
    /// to `screen.to_wire` field for field.
    pub fn to_json(&self) -> String {
        let mut out = String::new();
        self.as_json().write(&mut out);
        out
    }

    fn as_json(&self) -> J {
        obj([
            ("schema", J::I(WIRE_SCHEMA as i64)),
            ("setup", self.setup.as_json()),
            ("screen", self.screen.as_json()),
            ("change", J::B(self.change)),
        ])
    }
}

/// A layout message and one frame block, as `display.offscreen_input` writes them: what
/// `wlx-display offscreen --input` draws.
#[derive(Debug, Clone, PartialEq)]
pub struct Offscreen {
    pub scene: Scene,
    pub frame: u64,
    pub frame_period: f64,
    /// [`PER_ITEM`] per item, in the items' order.
    pub live: Vec<f64>,
}

// ---- decoding ---------------------------------------------------------------------------------------

/// **One layout message**, as a layout slot holds it: refused, with a sentence, if it is not one
/// msgpack value, is of another schema (the message's or the screen's), names a kind not on the
/// list, or carries a block missing a field or with one it has not.
pub fn decode(bytes: &[u8]) -> Result<Scene, Refusal> {
    let value = value_of(bytes, "the layout message")?;
    message(&value)
}

fn schema_of(v: &Value, at: &str, what: &str, reads: u64) -> Result<(), Refusal> {
    let Value::Map(pairs) = v else {
        return refuse(format!("{what} is a mapping, and this one is {}", describe(v)));
    };
    let schema = pairs.iter().find(|(k, _)| matches!(k, Value::Str(s) if s == "schema")).map(|(_, v)| v);
    match schema {
        Some(Value::Int(i)) if *i == reads as i128 => Ok(()),
        other => refuse(format!(
            "{at}{what} of schema {} arrived, and this display reads schema {reads}, so it is not drawn \
             rather than guessed at",
            other.map_or("None".to_string(), describe)
        )),
    }
}

fn message(v: &Value) -> Result<Scene, Refusal> {
    schema_of(v, "", "a layout message", WIRE_SCHEMA)?;
    let f = record(v, "", "a layout message", MESSAGE_KEYS)?;
    let change = f.bool("change")?;
    let setup = match f.get("setup") {
        Value::Bin(bytes) => setup(&value_of(bytes, "the layout message's setup")?)?,
        other => return refuse(format!("setup is encode_setup's bytes, and this one is {}", describe(other))),
    };
    schema_of(f.get("screen"), "screen: ", "a screen description", SCREEN_SCHEMA)?;
    let screen = screen(f.get("screen"))?;
    Ok(Scene { setup, screen, change })
}

fn setup(v: &Value) -> Result<Setup, Refusal> {
    let f = record(v, "setup", "a setup", SETUP_KEYS)?;
    let viewports = list(f.get("viewports"), "setup.viewports", None)?
        .iter()
        .enumerate()
        .map(|(i, v)| {
            let at = format!("setup.viewports[{i}]");
            let g = record(v, &at, &format!("{at}, a viewport,"), VIEWPORT_KEYS)?;
            Ok(Viewport {
                eye: g.str("eye")?,
                width_px: g.u64("width_px")?,
                height_px: g.u64("height_px")?,
                x0_px: g.u64("x0_px")?,
                pitch_cm: g.floats("pitch_cm")?,
                distance_cm: g.f64("distance_cm")?,
                ahead_cm: g.floats("ahead_cm")?,
            })
        })
        .collect::<Result<Vec<_>, Refusal>>()?;
    if viewports.is_empty() {
        return refuse("setup.viewports is empty: a setup draws one viewport or two".into());
    }
    let rows = list(f.get("primaries"), "setup.primaries", Some(3))?;
    let mut primaries = [[0.0; 3]; 3];
    for (i, row) in rows.iter().enumerate() {
        primaries[i] = floats::<3>(row, &format!("setup.primaries[{i}]"))?;
    }
    let channels = list(f.get("transfer"), "setup.transfer", Some(3))?;
    let mut transfer: [Transfer; 3] = std::array::from_fn(|_| Transfer { levels: vec![], fractions: vec![] });
    for (i, t) in channels.iter().enumerate() {
        let at = format!("setup.transfer[{i}]");
        let g = record(t, &at, &format!("{at}, a transfer,"), TRANSFER_KEYS)?;
        let (levels, fractions) = (g.float_list("levels")?, g.float_list("fractions")?);
        if levels.len() != fractions.len() || levels.len() < 2 {
            return refuse(format!(
                "{at} pairs each level with one fraction, at least two of each, and this one has {} \
                 levels and {} fractions",
                levels.len(),
                fractions.len()
            ));
        }
        transfer[i] = Transfer { levels, fractions };
    }
    Ok(Setup {
        setup_id: f.u64("setup_id")?,
        pixels: f.counts("pixels")?,
        viewports,
        primaries,
        transfer,
        task_patch: f.counts("task_patch")?,
        flip_patch: f.counts("flip_patch")?,
    })
}

fn screen(v: &Value) -> Result<Screen, Refusal> {
    let (_, f) = block(v, "screen", &["Screen"], "screen")?;
    let items = list(f.get("items"), "screen.items", None)?
        .iter()
        .enumerate()
        .map(|(i, v)| item(v, &format!("screen.items[{i}]")))
        .collect::<Result<Vec<_>, Refusal>>()?;
    Ok(Screen {
        setup: f.str("setup")?,
        periphery: f.str("periphery")?,
        background_left: f.floats("background_left")?,
        background_right: f.floats("background_right")?,
        items,
        schema: f.u64("schema")?,
    })
}

fn item(v: &Value, at: &str) -> Result<Item, Refusal> {
    let (_, f) = block(v, at, &["Item"], "item")?;
    let order = {
        let parts = list(f.get("order"), &f.at("order"), Some(2))?;
        [whole(&parts[0], &f.at("order[0]"))?, whole(&parts[1], &f.at("order[1]"))?]
    };
    let outline = match f.get("outline") {
        Value::Nil => None,
        v => {
            let (_, g) = block(v, &f.at("outline"), &["ResolvedOutline"], "outline")?;
            Some(Outline { width: g.f64("width")?, xyz: g.floats("xyz")? })
        }
    };
    Ok(Item {
        name: f.str("name")?,
        order,
        layer: f.i64("layer")?,
        combine: f.str("combine")?,
        opacity: f.f64("opacity")?,
        eye: f.str("eye")?,
        at_left: f.floats("at_left")?,
        at_right: f.floats("at_right")?,
        orientation: f.f64("orientation")?,
        shape: shape(f.get("shape"), &f.at("shape"))?,
        fill: fill(f.get("fill"), &f.at("fill"))?,
        edge: edge(f.get("edge"), &f.at("edge"))?,
        outline,
        onset_frame: f.i64("onset_frame")?,
    })
}

fn shape(v: &Value, at: &str) -> Result<Shape, Refusal> {
    let (name, f) = block(v, at, SHAPES, "shape")?;
    Ok(match name {
        "Circle" => Shape::Circle { size: f.f64("size")? },
        "Ellipse" => Shape::Ellipse { width: f.f64("width")?, height: f.f64("height")? },
        "Rect" => Shape::Rect { width: f.f64("width")?, height: f.f64("height")? },
        "Cross" => Shape::Cross { size: f.f64("size")?, thickness: f.f64("thickness")? },
        "RegularPolygon" => Shape::RegularPolygon { sides: f.f64("sides")?, size: f.f64("size")? },
        "Vertices" => Shape::Vertices { points: f.points("points")? },
        "Ring" => Shape::Ring { inner: f.f64("inner")?, outer: f.f64("outer")? },
        "Path" => Shape::Path { points: f.points("points")?, width: f.f64("width")? },
        "WholeScreen" => Shape::WholeScreen,
        _ => unreachable!("block checked the kind"),
    })
}

fn fill(v: &Value, at: &str) -> Result<Fill, Refusal> {
    let (name, f) = block(v, at, FILLS, "fill")?;
    Ok(match name {
        "ResolvedFlat" => Fill::Flat { xyz: f.opt_floats("xyz")?, weber: f.opt_f64("weber")? },
        "ResolvedGrating" => Fill::Grating {
            sf: f.f64("sf")?,
            phase: f.f64("phase")?,
            tf: f.f64("tf")?,
            michelson: f.opt_f64("michelson")?,
            mean_xyz: f.opt_floats("mean_xyz")?,
        },
        _ => unreachable!("block checked the kind"),
    })
}

fn edge(v: &Value, at: &str) -> Result<Edge, Refusal> {
    let (name, f) = block(v, at, EDGES, "edge")?;
    Ok(match name {
        "Hard" => Edge::Hard { applies: f.opt_str("applies")? },
        "RaisedCosine" => Edge::RaisedCosine { width: f.f64("width")?, applies: f.opt_str("applies")? },
        "GaussianEdge" => Edge::Gaussian { sigma: f.f64("sigma")?, applies: f.opt_str("applies")? },
        _ => unreachable!("block checked the kind"),
    })
}

/// **A layout message and one frame block** (`display.offscreen_input`): refused as [`decode`]
/// refuses, and when its live numbers are not [`PER_ITEM`] per item of its screen.
pub fn decode_offscreen(bytes: &[u8]) -> Result<Offscreen, Refusal> {
    let value = value_of(bytes, "the off-screen input")?;
    schema_of(&value, "", "an off-screen input", WIRE_SCHEMA)?;
    let f = record(&value, "", "an off-screen input", OFFSCREEN_KEYS)?;
    let scene = match f.get("layout") {
        Value::Bin(bytes) => decode(bytes)?,
        other => return refuse(format!("layout is layout_message's bytes, and this one is {}", describe(other))),
    };
    let live = match f.get("live") {
        Value::Bin(bytes) if bytes.len() == 8 * PER_ITEM * scene.screen.items.len() => bytes
            .chunks_exact(8)
            .map(|b| f64::from_le_bytes(b.try_into().expect("eight bytes")))
            .collect(),
        Value::Bin(bytes) => {
            return refuse(format!(
                "live is {} bytes, and {} items carry {} numbers of 8 bytes each, {} bytes",
                bytes.len(),
                scene.screen.items.len(),
                PER_ITEM,
                8 * PER_ITEM * scene.screen.items.len()
            ));
        }
        other => return refuse(format!("live is the frame block's bytes, and this one is {}", describe(other))),
    };
    Ok(Offscreen { scene, frame: f.u64("frame")?, frame_period: f.f64("frame_period")?, live })
}

// ---- canonical JSON -------------------------------------------------------------------------------

/// A JSON value with its keys sorted.
enum J {
    Null,
    B(bool),
    I(i64),
    U(u64),
    F(f64),
    S(String),
    A(Vec<J>),
    O(BTreeMap<&'static str, J>),
}

fn obj<const N: usize>(pairs: [(&'static str, J); N]) -> J {
    J::O(pairs.into_iter().collect())
}

fn fs(v: &[f64]) -> J {
    J::A(v.iter().map(|x| J::F(*x)).collect())
}

fn opt<T>(v: &Option<T>, f: impl Fn(&T) -> J) -> J {
    v.as_ref().map_or(J::Null, f)
}

fn s(v: &str) -> J {
    J::S(v.to_string())
}

impl J {
    fn write(&self, out: &mut String) {
        match self {
            J::Null => out.push_str("null"),
            J::B(b) => out.push_str(if *b { "true" } else { "false" }),
            J::I(i) => out.push_str(&i.to_string()),
            J::U(u) => out.push_str(&u.to_string()),
            // Rust's `{:?}` is the shortest form that reads back to the same bits; JSON has no
            // word for the others, and Python's reader takes these.
            J::F(x) if x.is_nan() => out.push_str("NaN"),
            J::F(x) if x.is_infinite() => out.push_str(if *x > 0.0 { "Infinity" } else { "-Infinity" }),
            J::F(x) => out.push_str(&format!("{x:?}")),
            J::S(v) => {
                out.push('"');
                for c in v.chars() {
                    match c {
                        '"' => out.push_str("\\\""),
                        '\\' => out.push_str("\\\\"),
                        c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
                        c => out.push(c),
                    }
                }
                out.push('"');
            }
            J::A(items) => {
                out.push('[');
                for (i, item) in items.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    item.write(out);
                }
                out.push(']');
            }
            J::O(map) => {
                out.push('{');
                for (i, (k, v)) in map.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    J::S(k.to_string()).write(out);
                    out.push(':');
                    v.write(out);
                }
                out.push('}');
            }
        }
    }
}

fn kind<const N: usize>(name: &'static str, fields: [(&'static str, J); N]) -> J {
    let mut map: BTreeMap<&'static str, J> = fields.into_iter().collect();
    map.insert(KIND, s(name));
    J::O(map)
}

impl Setup {
    fn as_json(&self) -> J {
        obj([
            ("setup_id", J::U(self.setup_id)),
            ("pixels", J::A(self.pixels.iter().map(|v| J::U(*v)).collect())),
            (
                "viewports",
                J::A(
                    self.viewports
                        .iter()
                        .map(|vp| {
                            obj([
                                ("eye", s(&vp.eye)),
                                ("width_px", J::U(vp.width_px)),
                                ("height_px", J::U(vp.height_px)),
                                ("x0_px", J::U(vp.x0_px)),
                                ("pitch_cm", fs(&vp.pitch_cm)),
                                ("distance_cm", J::F(vp.distance_cm)),
                                ("ahead_cm", fs(&vp.ahead_cm)),
                            ])
                        })
                        .collect(),
                ),
            ),
            ("primaries", J::A(self.primaries.iter().map(|p| fs(p)).collect())),
            (
                "transfer",
                J::A(
                    self.transfer
                        .iter()
                        .map(|t| obj([("levels", fs(&t.levels)), ("fractions", fs(&t.fractions))]))
                        .collect(),
                ),
            ),
            ("task_patch", J::A(self.task_patch.iter().map(|v| J::U(*v)).collect())),
            ("flip_patch", J::A(self.flip_patch.iter().map(|v| J::U(*v)).collect())),
        ])
    }
}

impl Screen {
    fn as_json(&self) -> J {
        kind(
            "Screen",
            [
                ("setup", s(&self.setup)),
                ("periphery", s(&self.periphery)),
                ("background_left", fs(&self.background_left)),
                ("background_right", fs(&self.background_right)),
                ("items", J::A(self.items.iter().map(Item::as_json).collect())),
                ("schema", J::U(self.schema)),
            ],
        )
    }
}

impl Item {
    fn as_json(&self) -> J {
        kind(
            "Item",
            [
                ("name", s(&self.name)),
                ("order", J::A(self.order.iter().map(|v| J::I(*v)).collect())),
                ("layer", J::I(self.layer)),
                ("combine", s(&self.combine)),
                ("opacity", J::F(self.opacity)),
                ("eye", s(&self.eye)),
                ("at_left", fs(&self.at_left)),
                ("at_right", fs(&self.at_right)),
                ("orientation", J::F(self.orientation)),
                ("shape", self.shape.as_json()),
                ("fill", self.fill.as_json()),
                ("edge", self.edge.as_json()),
                ("outline", opt(&self.outline, |o| kind("ResolvedOutline", [("width", J::F(o.width)), ("xyz", fs(&o.xyz))]))),
                ("onset_frame", J::I(self.onset_frame)),
            ],
        )
    }
}

fn points(points: &[[f64; 2]]) -> J {
    J::A(points.iter().map(|p| fs(p)).collect())
}

impl Shape {
    fn as_json(&self) -> J {
        match self {
            Shape::Circle { size } => kind("Circle", [("size", J::F(*size))]),
            Shape::Ellipse { width, height } => kind("Ellipse", [("width", J::F(*width)), ("height", J::F(*height))]),
            Shape::Rect { width, height } => kind("Rect", [("width", J::F(*width)), ("height", J::F(*height))]),
            Shape::Cross { size, thickness } => kind("Cross", [("size", J::F(*size)), ("thickness", J::F(*thickness))]),
            Shape::RegularPolygon { sides, size } => {
                kind("RegularPolygon", [("sides", J::F(*sides)), ("size", J::F(*size))])
            }
            Shape::Vertices { points: p } => kind("Vertices", [("points", points(p))]),
            Shape::Ring { inner, outer } => kind("Ring", [("inner", J::F(*inner)), ("outer", J::F(*outer))]),
            Shape::Path { points: p, width } => kind("Path", [("points", points(p)), ("width", J::F(*width))]),
            Shape::WholeScreen => kind("WholeScreen", []),
        }
    }
}

impl Fill {
    fn as_json(&self) -> J {
        match self {
            Fill::Flat { xyz, weber } => {
                kind("ResolvedFlat", [("xyz", opt(xyz, |v| fs(v))), ("weber", opt(weber, |v| J::F(*v)))])
            }
            Fill::Grating { sf, phase, tf, michelson, mean_xyz } => kind(
                "ResolvedGrating",
                [
                    ("sf", J::F(*sf)),
                    ("phase", J::F(*phase)),
                    ("tf", J::F(*tf)),
                    ("michelson", opt(michelson, |v| J::F(*v))),
                    ("mean_xyz", opt(mean_xyz, |v| fs(v))),
                ],
            ),
        }
    }
}

impl Edge {
    fn as_json(&self) -> J {
        let applies = |a: &Option<String>| opt(a, |v| s(v));
        match self {
            Edge::Hard { applies: a } => kind("Hard", [("applies", applies(a))]),
            Edge::RaisedCosine { width, applies: a } => {
                kind("RaisedCosine", [("width", J::F(*width)), ("applies", applies(a))])
            }
            Edge::Gaussian { sigma, applies: a } => kind("GaussianEdge", [("sigma", J::F(*sigma)), ("applies", applies(a))]),
        }
    }
}

/// [`FIELDS`] as JSON, `{kind: [field, ...]}` in [`WIRE_KINDS`]' order: what `wlx-peer kinds` prints,
/// for the tests to hold to `screen.WIRE_KINDS`' own dataclasses.
pub fn kinds_json() -> String {
    let mut out = String::from("{\"kinds\":[");
    for (i, (name, fields)) in FIELDS.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        let mut entry = String::new();
        J::A(vec![s(name), J::A(fields.iter().map(|f| s(f)).collect())]).write(&mut entry);
        out.push_str(&entry);
    }
    out.push_str("]}");
    out
}

#[cfg(test)]
mod tests;
