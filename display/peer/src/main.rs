//! `wlx-peer`: the display's side of the region and its scene reader, one command at a time, for
//! `tests/test_display_region.py` and `tests/test_display_wire.py`. No Vulkan. Each command prints JSON lines on stdout and exits 0,
//! or prints `{"error": ...}` and exits 2.
//!
//! ```text
//! wlx-peer layout --json --slot-bytes N --max-items N --ring-len N --refresh-mhz N
//! wlx-peer create --path P --slot-bytes N --max-items N --ring-len N --refresh-mhz N [MODE]
//! wlx-peer mode --path P                  # the region's mode section, as this side reads it
//! wlx-peer read-frames --path P --count N [--timeout-s S]
//! wlx-peer read-layout-bytes --path P [--after G] [--timeout-s S]
//! wlx-peer post-ticks --path P --hz H --count N [--delay-s S]
//! wlx-peer write-reports --path P --count N [--first-pixel false]   # false: each first pixel 0
//!                       [--frame F] [--generation G] [--flags B]  # each report naming these
//! wlx-peer first-pixel --path P --report N --ns T   # T into report N, as `direct` does (Task 8)
//! wlx-peer beat --path P --ns N
//! wlx-peer decode --input FILE            # a layout message: the scene as canonical JSON
//! wlx-peer decode --offscreen FILE        # display.offscreen_input's: its live numbers applied
//! wlx-peer kinds                          # the reader's closed kind list, each with its fields
//! ```
//!
//! `create`'s `MODE` is the mode its region carries (build E's Task 7), each field optional, the rest
//! `Mode::unreported()`'s: `--width-px N --height-px N --format F --bits N --dithered B
//! --variable-refresh on|off|unknown --panel P --present-timing B --development B --output-table T
//! --gpu G --driver D` (`B` is `true` or `false`).

use std::collections::HashMap;
use std::io::Write;
use std::path::PathBuf;
use std::process::ExitCode;
use std::time::{Duration, Instant};

use wlx_shm::{FrameCopy, FrameRead, Layout, Mode, Params, Region, Report, ring_len_for};

struct Args {
    values: HashMap<String, String>,
    flags: Vec<String>,
}

impl Args {
    fn parse(rest: &[String]) -> Result<Args, String> {
        let (mut values, mut flags) = (HashMap::new(), Vec::new());
        let mut i = 0;
        while i < rest.len() {
            let name = rest[i].strip_prefix("--").ok_or(format!("unexpected argument {}", rest[i]))?;
            if name == "json" {
                flags.push(name.to_string());
                i += 1;
            } else {
                let value = rest.get(i + 1).ok_or(format!("--{name} needs a value"))?;
                values.insert(name.to_string(), value.clone());
                i += 2;
            }
        }
        Ok(Args { values, flags })
    }

    fn str(&self, name: &str) -> Result<&str, String> {
        self.values.get(name).map(String::as_str).ok_or(format!("--{name} is required"))
    }

    fn u64(&self, name: &str) -> Result<u64, String> {
        self.str(name)?.parse().map_err(|e| format!("--{name}: {e}"))
    }

    fn u64_or(&self, name: &str, default: u64) -> Result<u64, String> {
        if self.values.contains_key(name) { self.u64(name) } else { Ok(default) }
    }

    fn secs_or(&self, name: &str, default: f64) -> Result<Duration, String> {
        let s: f64 = match self.values.get(name) {
            Some(v) => v.parse().map_err(|e| format!("--{name}: {e}"))?,
            None => default,
        };
        Ok(Duration::from_secs_f64(s))
    }

    fn path(&self) -> Result<PathBuf, String> {
        Ok(PathBuf::from(self.str("path")?))
    }

    fn bool_or(&self, name: &str, default: bool) -> Result<bool, String> {
        match self.values.get(name).map(String::as_str) {
            None => Ok(default),
            Some("true") => Ok(true),
            Some("false") => Ok(false),
            Some(v) => Err(format!("--{name} is true or false, not {v:?}")),
        }
    }

    fn text_or(&self, name: &str, default: String) -> String {
        self.values.get(name).cloned().unwrap_or(default)
    }

    /// The mode `create` writes: each field given, the rest `Mode::unreported()`'s.
    fn mode(&self) -> Result<Mode, String> {
        let m = Mode::unreported();
        let variable_refresh = match self.values.get("variable-refresh").map(String::as_str) {
            None => m.variable_refresh,
            Some("on") => Some(true),
            Some("off") => Some(false),
            Some("unknown") => None,
            Some(v) => return Err(format!("--variable-refresh is on, off or unknown, not {v:?}")),
        };
        Ok(Mode {
            width_px: self.u64_or("width-px", m.width_px)?,
            height_px: self.u64_or("height-px", m.height_px)?,
            format: self.text_or("format", m.format),
            bits: self.u64_or("bits", m.bits)?,
            dithered: self.bool_or("dithered", m.dithered)?,
            variable_refresh,
            panel: self.values.get("panel").cloned().or(m.panel),
            present_timing: self.bool_or("present-timing", m.present_timing)?,
            development: self.bool_or("development", m.development)?,
            output_table: self.text_or("output-table", m.output_table),
            gpu: self.text_or("gpu", m.gpu),
            driver: self.text_or("driver", m.driver),
        })
    }

    fn params(&self) -> Result<Params, String> {
        Ok(Params {
            slot_bytes: self.u64("slot-bytes")?,
            max_items: self.u64("max-items")?,
            ring_len: self.u64("ring-len")?,
            refresh_mhz: self.u64("refresh-mhz")?,
        })
    }
}

fn quote(s: &str) -> String {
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

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// A float as JSON: finite numbers as Rust prints them (round-trip exact), others as null.
fn num(v: f64) -> String {
    if v.is_finite() { format!("{v:?}") } else { "null".to_string() }
}

fn attach(args: &Args) -> Result<Region, String> {
    Region::attach(&args.path()?).map_err(|e| e.to_string())
}

fn run(command: &str, args: &Args, out: &mut impl Write) -> Result<(), String> {
    let line = |out: &mut dyn Write, s: String| writeln!(out, "{s}").and_then(|_| out.flush()).map_err(|e| e.to_string());
    match command {
        "layout" => {
            if !args.flags.iter().any(|f| f == "json") {
                return Err("layout prints JSON only: pass --json".into());
            }
            let p = args.params()?;
            p.check().map_err(|e| e.to_string())?;
            line(out, Layout::of(&p).to_json())?;
            line(out, format!("{{\"ring_len_for\":{}}}", ring_len_for(p.refresh_mhz)))
        }
        "create" => {
            let r = Region::create(&args.path()?, args.params()?, &args.mode()?).map_err(|e| e.to_string())?;
            line(
                out,
                format!(
                    "{{\"path\":{},\"instance\":{},\"region_bytes\":{}}}",
                    quote(&args.path()?.display().to_string()),
                    r.instance(),
                    r.layout().region_bytes
                ),
            )
        }
        "mode" => {
            let r = attach(args)?;
            let m = r.mode().map_err(|e| e.to_string())?;
            let opt = |b: Option<bool>| b.map_or("null".to_string(), |b| b.to_string());
            let text = |t: &Option<String>| t.as_deref().map_or("null".to_string(), quote);
            line(
                out,
                format!(
                    "{{\"width_px\":{},\"height_px\":{},\"refresh_mhz\":{},\"format\":{},\"bits\":{},\"dithered\":{},\
                     \"variable_refresh\":{},\"panel\":{},\"present_timing\":{},\"development\":{},\"output_table\":{},\
                     \"gpu\":{},\"driver\":{}}}",
                    m.width_px,
                    m.height_px,
                    r.layout().refresh_mhz,
                    quote(&m.format),
                    m.bits,
                    m.dithered,
                    opt(m.variable_refresh),
                    text(&m.panel),
                    m.present_timing,
                    m.development,
                    quote(&m.output_table),
                    quote(&m.gpu),
                    quote(&m.driver)
                ),
            )
        }
        "read-frames" => {
            let r = attach(args)?;
            let count = args.u64("count")?;
            let deadline = Instant::now() + args.secs_or("timeout-s", 10.0)?;
            line(out, format!("{{\"ready\":true,\"instance\":{}}}", r.instance()))?;
            let mut copy = FrameCopy::new(r.layout());
            let (mut new, mut same, mut torn_reads) = (0u64, 0u64, 0u64);
            while new < count && Instant::now() < deadline {
                match r.read_frame(&mut copy) {
                    FrameRead::New => {
                        new += 1;
                        let lo = copy.live.iter().copied().fold(f64::INFINITY, f64::min);
                        let hi = copy.live.iter().copied().fold(f64::NEG_INFINITY, f64::max);
                        line(
                            out,
                            format!(
                                "{{\"frame\":{},\"generation\":{},\"streaming\":{},\"seq\":{},\"min\":{},\"max\":{}}}",
                                copy.frame, copy.generation, copy.streaming, copy.seq, num(lo), num(hi)
                            ),
                        )?;
                    }
                    FrameRead::Same => same += 1,
                    FrameRead::Torn => torn_reads += 1,
                }
            }
            line(
                out,
                format!(
                    "{{\"done\":true,\"new\":{new},\"same\":{same},\"torn_reads\":{torn_reads},\"retries\":{}}}",
                    copy.torn
                ),
            )
        }
        "read-layout-bytes" => {
            let r = attach(args)?;
            let after = args.u64_or("after", 0)?;
            let deadline = Instant::now() + args.secs_or("timeout-s", 0.0)?;
            loop {
                if let Some((g, bytes)) = r.latest_layout() {
                    let copy = bytes.to_vec();
                    if g > after && r.layout_current(g) {
                        return line(
                            out,
                            format!(
                                "{{\"generation\":{g},\"slot\":{},\"length\":{},\"hex\":{}}}",
                                r.slot_of(g),
                                copy.len(),
                                quote(&hex(&copy))
                            ),
                        );
                    }
                }
                if Instant::now() >= deadline {
                    let g = r.latest_layout().map_or(0, |(g, _)| g);
                    return line(out, format!("{{\"generation\":null,\"latest\":{g}}}"));
                }
                std::thread::sleep(Duration::from_micros(200));
            }
        }
        "post-ticks" => {
            let r = attach(args)?;
            let hz: f64 = args.str("hz")?.parse().map_err(|e| format!("--hz: {e}"))?;
            if !(hz > 0.0) {
                return Err("--hz must be positive".into());
            }
            let count = args.u64("count")?;
            std::thread::sleep(args.secs_or("delay-s", 0.0)?);
            let period = Duration::from_secs_f64(1.0 / hz);
            let start = r.tick();
            let t0 = Instant::now();
            for i in 1..=count {
                let woken = r.post_tick(start + i);
                line(out, format!("{{\"tick\":{},\"woken\":{woken}}}", start + i))?;
                let next = t0 + period * i as u32;
                if let Some(wait) = next.checked_duration_since(Instant::now()) {
                    std::thread::sleep(wait);
                }
            }
            Ok(())
        }
        "write-reports" => {
            let r = attach(args)?;
            let count = args.u64("count")?;
            let timed = args.bool_or("first-pixel", true)?;
            // A refusal to script (`--frame F --generation G --flags B`): every report written
            // names that frame and generation, with those flags; otherwise each its own numbers.
            let frame = args.values.get("frame").map(|_| args.u64("frame")).transpose()?;
            let generation = args.values.get("generation").map(|_| args.u64("generation")).transpose()?;
            let flags = args.values.get("flags").map(|_| args.u64("flags")).transpose()?;
            let first = r.reports_written();
            for n in first..first + count {
                r.push_report(Report {
                    refresh: n + 1,
                    tick: n + 1,
                    frame: frame.unwrap_or(n),
                    generation: generation.unwrap_or(n / 10 + 1),
                    first_pixel_ns: if timed { 1_000_000 * (n + 1) } else { 0 },
                    gpu_ns: 1000 + n,
                    flags: flags.unwrap_or(n % 64),
                });
            }
            line(out, format!("{{\"written\":{}}}", r.reports_written()))
        }
        "first-pixel" => {
            let r = attach(args)?;
            let written = r.set_first_pixel(args.u64("report")?, args.u64("ns")?);
            line(out, format!("{{\"written\":{written}}}"))
        }
        "beat" => {
            let r = attach(args)?;
            let ns = args.u64("ns")?;
            r.beat(ns);
            line(out, format!("{{\"heartbeat\":{}}}", r.heartbeat_ns()))
        }
        "decode" => match (args.values.get("input"), args.values.get("offscreen")) {
            (Some(file), None) => {
                let bytes = std::fs::read(file).map_err(|e| format!("--input {file}: {e}"))?;
                let scene = wlx_scene::decode(&bytes).map_err(|r| r.0)?;
                line(out, scene.to_json())
            }
            (None, Some(file)) => {
                let bytes = std::fs::read(file).map_err(|e| format!("--offscreen {file}: {e}"))?;
                let mut input = wlx_scene::decode_offscreen(&bytes).map_err(|r| r.0)?;
                input.scene.apply_live(&input.live);
                line(
                    out,
                    format!(
                        "{{\"frame\":{},\"frame_period\":{},\"scene\":{}}}",
                        input.frame,
                        num(input.frame_period),
                        input.scene.to_json()
                    ),
                )
            }
            _ => Err("decode reads one file: pass --input FILE or --offscreen FILE".into()),
        },
        "kinds" => line(out, wlx_scene::kinds_json()),
        other => Err(format!("unknown command {other}")),
    }
}

fn main() -> ExitCode {
    let argv: Vec<String> = std::env::args().skip(1).collect();
    let Some((command, rest)) = argv.split_first() else {
        eprintln!("usage: wlx-peer <layout|create|mode|read-frames|read-layout-bytes|post-ticks|write-reports|beat|decode|kinds> ...");
        return ExitCode::from(2);
    };
    let mut out = std::io::stdout().lock();
    match Args::parse(rest).and_then(|args| run(command, &args, &mut out)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            let _ = writeln!(out, "{{\"error\":{}}}", quote(&e));
            ExitCode::from(2)
        }
    }
}
