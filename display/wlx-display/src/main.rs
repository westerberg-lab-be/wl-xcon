//! `wlx-display`: the program that owns the animal's screen (build E). Its modes:
//!
//! - **`direct`** (`direct.rs`): an output taken through `VK_KHR_display`, the only timing-valid
//!   mode; `direct --dry-run` draws one frame in the output's format and takes nothing.
//! - **`window`** (`window.rs`, Linux): the same loop in a desktop window, labeled "development: not
//!   timing-valid".
//! - **`list [--json]`**: every output, its modes, the formats and present stages a surface on it
//!   offers, and present timing and display control support, without taking any output.
//! - **`offscreen`**: one frame drawn into an image of the format an output presents, read back;
//!   `offscreen --paced` is the refresh loop paced by the clock, headless.
//!
//! ```text
//! wlx-display offscreen --input FILE --out FILE [--region X0,Y0,X1,Y1] [--refresh N]
//!                       [--format a2b10g10r10 | b8g8r8a8-dithered]
//! ```
//!
//! `--input` is `display.offscreen_input`'s (a layout message and one frame block); the frame's live
//! numbers are applied to the layout, the panel drawn (both viewports side by side through the
//! stereoscope, one image), the light-sensor patches at refresh `--refresh`'s levels (default 0).
//! `--format` is the image drawn into: the 10-bit one direct mode presents (the default), or the
//! 8-bit one an output with no 10-bit format presents, each channel dithered by the fixed pattern
//! `exact.dither` models. `--out` gets the region's codes (the whole panel by default; rows from the
//! top, x1 and y1 excluded) as uint16 little-endian `(rows, cols, 3)` red, green and blue, at the
//! format's bits. One JSON line on stdout names the device and what was drawn: its format and bits,
//! the drawer's work in (tile, item) visits, and the dispatch's time by the device's own timestamps
//! (`draw_ns`, `null` on a device whose queue has none), a measurement of that device alone. A refusal (the input not read, no device) exits 2 with
//! `wlx-display: <sentence>` on stderr.
//!
//! ```text
//! wlx-display offscreen --paced HZ [--seconds S] [--path P] [--slot-bytes N] [--max-items N]
//!                       [--pixels W,H] [--format F] [--dump-every K] [--stall-every K]
//! ```
//!
//! `--paced` runs the refresh loop (`refresh.rs`) headless, paced by the clock at HZ refreshes a
//! second (`paced.rs`): the display's region made at `--path` (default `/dev/shm/wlx-display`) with
//! layout slots of `--slot-bytes` (default 1 MiB) and live numbers for `--max-items` items (default
//! 256), each refresh drawn into an off-screen image of `--pixels` (default the rig's 3840,2160) in
//! `--format`, for `--seconds` or until stopped. `--dump-every K` writes every K-th refresh's codes
//! beside the region, and `--stall-every K` makes every K-th refresh miss its moment (both tests
//! only).

mod direct;
// Only the Linux `window` draws the label; its tests run everywhere.
#[cfg_attr(not(target_os = "linux"), allow(dead_code))]
mod label;
mod paced;
mod refresh;
#[cfg(target_os = "linux")]
mod window;

use std::alloc::{GlobalAlloc, Layout, System};
use std::collections::HashMap;
use std::process::ExitCode;
use std::sync::atomic::{AtomicU64, Ordering};

use wlx_gpu::{Format, Gpu, Patches, pack};

/// **Every heap allocation the program makes, counted** (one relaxed atomic add each), so that the
/// paced loop can report the allocations its steady refreshes made: none, by design (build E's
/// Task 5; `tests/test_display_loop.py` holds it to 0). The Vulkan driver's own allocations are the
/// driver's, made through its own allocator, and are not counted.
struct Counting;

static ALLOCATIONS: AtomicU64 = AtomicU64::new(0);

unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        ALLOCATIONS.fetch_add(1, Ordering::Relaxed);
        unsafe { System.alloc(layout) }
    }
    unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
        ALLOCATIONS.fetch_add(1, Ordering::Relaxed);
        unsafe { System.alloc_zeroed(layout) }
    }
    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        ALLOCATIONS.fetch_add(1, Ordering::Relaxed);
        unsafe { System.realloc(ptr, layout, new_size) }
    }
    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        unsafe { System.dealloc(ptr, layout) }
    }
}

#[global_allocator]
static GLOBAL: Counting = Counting;

/// The heap allocations made so far.
pub fn allocations() -> u64 {
    ALLOCATIONS.load(Ordering::Relaxed)
}

struct Args(HashMap<String, String>);

impl Args {
    fn parse(rest: &[String]) -> Result<Args, String> {
        let mut values = HashMap::new();
        let mut i = 0;
        while i < rest.len() {
            let name = rest[i].strip_prefix("--").ok_or(format!("{:?} is not an option (--name value)", rest[i]))?;
            let value = rest.get(i + 1).ok_or(format!("--{name} needs a value"))?;
            if values.insert(name.to_string(), value.clone()).is_some() {
                return Err(format!("--{name} is given twice"));
            }
            i += 2;
        }
        Ok(Args(values))
    }

    fn take(&mut self, name: &str) -> Option<String> {
        self.0.remove(name)
    }

    fn need(&mut self, name: &str) -> Result<String, String> {
        self.take(name).ok_or(format!("--{name} is required"))
    }

    fn done(&self, of: &str) -> Result<(), String> {
        let mut left: Vec<_> = self.0.keys().map(|k| format!("--{k}")).collect();
        left.sort();
        if left.is_empty() { Ok(()) } else { Err(format!("{} is not an option of {of}", left.join(", "))) }
    }

    fn number<T: std::str::FromStr>(&mut self, name: &str, default: T, what: &str) -> Result<T, String> {
        match self.take(name) {
            None => Ok(default),
            Some(v) => v.parse().map_err(|_| format!("--{name} is {what}, not {v:?}")),
        }
    }
}

pub(crate) fn region_of(text: Option<String>, w: u32, h: u32) -> Result<[u32; 4], String> {
    let Some(text) = text else { return Ok([0, 0, w, h]) };
    let parts: Vec<_> = text.split(',').map(|p| p.trim().parse::<u32>()).collect();
    let r: Vec<u32> = parts
        .into_iter()
        .collect::<Result<_, _>>()
        .map_err(|_| format!("--region is X0,Y0,X1,Y1 in whole pixels, not {text:?}"))?;
    let [x0, y0, x1, y1] = r[..] else {
        return Err(format!("--region is four numbers, X0,Y0,X1,Y1, not {text:?}"));
    };
    if !(x0 < x1 && y0 < y1 && x1 <= w && y1 <= h) {
        return Err(format!("--region {text} is not a region of the {w} × {h} px panel"));
    }
    Ok([x0, y0, x1, y1])
}

pub(crate) fn json_string(s: &str) -> String {
    let mut out = String::from("\"");
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn format_of(name: Option<String>) -> Result<Format, String> {
    match name {
        None => Ok(Format::A2b10g10r10),
        Some(name) => Format::named(&name).ok_or(format!(
            "--format is {} (the 10-bit format direct mode presents) or {} (the 8-bit fallback, dithered); \
             {name:?} is not one",
            Format::A2b10g10r10.name(),
            Format::B8g8r8a8Dithered.name()
        )),
    }
}

fn paced(mut args: Args, hz: String) -> Result<(), String> {
    let hz: f64 = hz.parse().map_err(|_| format!("--paced is a refresh rate in hertz, not {hz:?}"))?;
    let seconds = match args.take("seconds") {
        None => None,
        Some(s) => match s.parse::<f64>() {
            Ok(v) if v.is_finite() && v > 0.0 => Some(v),
            _ => return Err(format!("--seconds is a number of seconds above 0, not {s:?}")),
        },
    };
    let path = args.take("path").unwrap_or_else(|| wlx_shm::PATH.to_string());
    let slot_bytes = args.number("slot-bytes", 1u64 << 20, "a layout slot's size in bytes")?;
    let max_items = args.number("max-items", 256u64, "the most items a layout may have")?;
    let dump_every = args.number("dump-every", 0u64, "a refresh count, 0 for none")?;
    let stall_every = args.number("stall-every", 0u64, "a refresh count, 0 for none")?;
    let pixels = match args.take("pixels") {
        None => [3840, 2160],
        Some(text) => {
            let parts: Vec<_> = text.split(',').map(|p| p.trim().parse::<u32>()).collect();
            match parts[..] {
                [Ok(w), Ok(h)] if w > 0 && h > 0 => [w, h],
                _ => return Err(format!("--pixels is W,H in whole pixels above 0, not {text:?}")),
            }
        }
    };
    let format = format_of(args.take("format"))?;
    args.done("offscreen --paced")?;
    paced::run(paced::Paced { hz, seconds, path, slot_bytes, max_items, pixels, format, dump_every, stall_every })
}

fn offscreen(rest: &[String]) -> Result<(), String> {
    let mut args = Args::parse(rest)?;
    if let Some(hz) = args.take("paced") {
        return paced(args, hz);
    }
    let input = args.need("input")?;
    let out = args.need("out")?;
    let region = args.take("region");
    let refresh: u64 = match args.take("refresh") {
        Some(r) => r.parse().map_err(|_| format!("--refresh is a refresh count, 0 or more, not {r:?}"))?,
        None => 0,
    };
    let format = format_of(args.take("format"))?;
    args.done("offscreen")?;

    let bytes = std::fs::read(&input).map_err(|e| format!("the input {input} was not read: {e}"))?;
    let mut drawn = wlx_scene::decode_offscreen(&bytes).map_err(|r| format!("the input {input} was refused: {r}"))?;
    let live = std::mem::take(&mut drawn.live);
    drawn.scene.apply_live(&live);
    let packed = pack(&drawn.scene, drawn.frame, drawn.frame_period, Patches::offscreen(refresh)).map_err(|r| r.0)?;
    let [w, h] = packed.pixels;
    let [x0, y0, x1, y1] = region_of(region, w, h)?;

    let gpu = Gpu::open(format).map_err(|r| r.0)?;
    let drawn_words = gpu.draw(&packed).map_err(|r| r.0)?;
    let words = &drawn_words.words;
    let mut codes = Vec::with_capacity(6 * ((x1 - x0) * (y1 - y0)) as usize);
    for row in y0..y1 {
        for col in x0..x1 {
            for code in format.codes(words[(row * w + col) as usize]) {
                codes.extend_from_slice(&code.to_le_bytes());
            }
        }
    }
    std::fs::write(&out, codes).map_err(|e| format!("the codes were not written to {out}: {e}"))?;
    let i = &gpu.info;
    let draw_ns = drawn_words.draw_ns.map_or("null".to_string(), |ns| format!("{ns:.0}"));
    println!(
        "{{\"device\": {}, \"device_type\": {}, \"vendor_id\": {}, \"device_id\": {}, \"api_version\": {}, \
         \"driver_version\": {}, \"format\": {}, \"bits\": {}, \"pixels\": [{w}, {h}], \
         \"region\": [{x0}, {y0}, {x1}, {y1}], \"refresh\": {refresh}, \"frame\": {}, \"visits\": {}, \
         \"draw_ns\": {draw_ns}}}",
        json_string(&i.name),
        json_string(i.kind),
        i.vendor_id,
        i.device_id,
        json_string(&i.api_version),
        i.driver_version,
        json_string(format.name()),
        format.bits(),
        drawn.frame,
        packed.visits
    );
    Ok(())
}

/// The flags (options with no value) of `rest` taken out: whether each was given, and the rest.
fn flags_of(rest: &[String], names: &[&str]) -> (Vec<bool>, Vec<String>) {
    let given = names.iter().map(|n| rest.iter().any(|a| a == n)).collect();
    (given, rest.iter().filter(|a| !names.contains(&a.as_str())).cloned().collect())
}

fn seconds_of(args: &mut Args) -> Result<Option<f64>, String> {
    match args.take("seconds") {
        None => Ok(None),
        Some(s) => match s.parse::<f64>() {
            Ok(v) if v.is_finite() && v > 0.0 => Ok(Some(v)),
            _ => Err(format!("--seconds is a number of seconds above 0, not {s:?}")),
        },
    }
}

/// `direct`, or `direct --dry-run` (`direct.rs`).
fn direct(rest: &[String]) -> Result<(), String> {
    let (given, rest) = flags_of(rest, &["--dry-run", "--no-present-timing"]);
    let mut args = Args::parse(&rest)?;
    let output = args.take("output");
    let mode = args.take("mode").map(|m| wlx_gpu::output::parse_mode(&m)).transpose()?;
    if given[0] {
        if given[1] {
            return Err("--no-present-timing is not an option of direct --dry-run, which presents nothing".into());
        }
        let input = args.need("input")?;
        let out = args.need("out")?;
        let region = args.take("region");
        let refresh: u64 = args.number("refresh", 0u64, "a refresh count, 0 or more")?;
        args.done("direct --dry-run")?;
        return direct::dry_run(direct::DryRun { output, mode, input, out, region, refresh });
    }
    let seconds = seconds_of(&mut args)?;
    let path = args.take("path").unwrap_or_else(|| wlx_shm::PATH.to_string());
    let slot_bytes = args.number("slot-bytes", 1u64 << 20, "a layout slot's size in bytes")?;
    let max_items = args.number("max-items", 256u64, "the most items a layout may have")?;
    args.done("direct")?;
    direct::run(direct::Direct { output, mode, present_timing: !given[1], seconds, path, slot_bytes, max_items })
}

/// `window` (`window.rs`): Linux only.
fn window(rest: &[String]) -> Result<(), String> {
    let mut args = Args::parse(rest)?;
    let size = match args.take("size") {
        None => [1280, 720],
        Some(text) => {
            let parts: Vec<_> = text.split('x').map(|p| p.trim().parse::<u32>()).collect();
            match parts[..] {
                [Ok(w), Ok(h)] if w >= 640 && h >= 120 => [w, h],
                _ => return Err(format!("--size is WxH in whole pixels, at least 640x120 (the label's room), not {text:?}")),
            }
        }
    };
    let refresh_hz = args.number("refresh", 60.0f64, "a refresh rate in hertz")?;
    let seconds = seconds_of(&mut args)?;
    let path = args.take("path").unwrap_or_else(|| wlx_shm::PATH.to_string());
    let slot_bytes = args.number("slot-bytes", 1u64 << 20, "a layout slot's size in bytes")?;
    let max_items = args.number("max-items", 256u64, "the most items a layout may have")?;
    args.done("window")?;
    #[cfg(target_os = "linux")]
    {
        window::run(window::Window { size, refresh_hz, seconds, path, slot_bytes, max_items })
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = (size, refresh_hz, seconds, path, slot_bytes, max_items);
        Err("the development window runs on Linux only".into())
    }
}

/// `list [--json]`: every output, its modes and what a surface on it offers, nothing taken.
fn list(rest: &[String]) -> Result<(), String> {
    let json = match rest {
        [] => false,
        [flag] if flag == "--json" => true,
        _ => return Err(format!("list takes --json or nothing, not {}", rest.join(" "))),
    };
    println!("{}", wlx_gpu::output::list(json).map_err(|r| r.0)?);
    Ok(())
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let result = match args.first().map(String::as_str) {
        Some("offscreen") => offscreen(&args[1..]),
        Some("list") => list(&args[1..]),
        Some("direct") => direct(&args[1..]),
        Some("window") => window(&args[1..]),
        Some(other) => Err(format!("{other:?} is not a mode; the modes are direct, window, list and offscreen")),
        None => Err("a mode is required: direct, window, list, or offscreen --input FILE --out FILE, or offscreen --paced HZ".into()),
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(sentence) => {
            eprintln!("wlx-display: {sentence}");
            ExitCode::from(2)
        }
    }
}
