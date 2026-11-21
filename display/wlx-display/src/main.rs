//! `wlx-display`: the program that owns the animal's screen (build E). This build's mode is
//! `offscreen`: one frame drawn into an image of the format an output presents, read back.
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

use std::collections::HashMap;
use std::process::ExitCode;

use wlx_gpu::{Format, Gpu, Patches, pack};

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

    fn done(&self) -> Result<(), String> {
        let mut left: Vec<_> = self.0.keys().map(|k| format!("--{k}")).collect();
        left.sort();
        if left.is_empty() { Ok(()) } else { Err(format!("{} is not an option of offscreen", left.join(", "))) }
    }
}

fn region_of(text: Option<String>, w: u32, h: u32) -> Result<[u32; 4], String> {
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

fn json_string(s: &str) -> String {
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

fn offscreen(rest: &[String]) -> Result<(), String> {
    let mut args = Args::parse(rest)?;
    let input = args.need("input")?;
    let out = args.need("out")?;
    let region = args.take("region");
    let refresh: u64 = match args.take("refresh") {
        Some(r) => r.parse().map_err(|_| format!("--refresh is a refresh count, 0 or more, not {r:?}"))?,
        None => 0,
    };
    let format = match args.take("format") {
        None => Format::A2b10g10r10,
        Some(name) => Format::named(&name).ok_or(format!(
            "--format is {} (the 10-bit format direct mode presents) or {} (the 8-bit fallback, dithered); \
             {name:?} is not one",
            Format::A2b10g10r10.name(),
            Format::B8g8r8a8Dithered.name()
        ))?,
    };
    args.done()?;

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

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let result = match args.first().map(String::as_str) {
        Some("offscreen") => offscreen(&args[1..]),
        Some(other) => Err(format!("{other:?} is not a mode; this build's is offscreen")),
        None => Err("a mode is required: offscreen --input FILE --out FILE".into()),
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(sentence) => {
            eprintln!("wlx-display: {sentence}");
            ExitCode::from(2)
        }
    }
}
