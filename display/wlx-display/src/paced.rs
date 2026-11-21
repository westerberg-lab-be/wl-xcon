//! **`offscreen --paced`: the refresh loop paced by the clock, headless** (build E's Task 5). The
//! display's region made at `--path`, the loop of `refresh.rs` run at `HZ` refreshes a second for
//! `--seconds` (or until it is stopped), drawing each refresh into an off-screen image of the
//! output's format at `--pixels`; nothing is presented, so `first_pixel_ns` is 0 and `NO_TIMING`
//! is set on every report.
//!
//! Refresh `r` starts at `t0 + r · period` (CLOCK_MONOTONIC): the heartbeat is stored and tick `r`
//! posted; at the draw deadline, half a period later ([`DEADLINE_SHARE`]), the frame block is read
//! and refresh `r + 1`'s content drawn, and the report names the refresh it is shown at: `r + 1`
//! when the draw finished by `t0 + (r + 1) · period`, the next refresh after it finished when it
//! did not (a refresh the display itself missed, which a report's `refresh` other than its
//! `tick + 1` says). A refresh that started late is not made up: the next one is the first whose
//! start is still ahead. Each wait is a spin on the clock (`clock::spin_until_ns`), which keeps one
//! core busy for the run: a sleep wakes when the scheduler chooses, and in a virtual machine that
//! can be past the deadline itself. This is the headless pacer's choice only; `direct` waits on the
//! output (Task 8).
//!
//! `--dump-every K` (tests only) writes every K-th refresh's codes beside the region, at
//! `<path>.refresh-<N>.u16`, as `offscreen --out` writes a panel's (uint16 little-endian red, green
//! and blue, rows from the top). That refresh's draw is read back and the file written after its
//! report: it is the one refresh, beside one that loads a layout, that makes things on the heap.
//!
//! `--stall-every K` (tests only) holds every K-th refresh's draw until half a period after the
//! refresh it was drawn for, so that it finishes late: a refresh the display missed, made on
//! purpose, which its report must name as shown at the refresh after.
//!
//! One JSON line on stdout once the region is made and the device is ready, and one when the run
//! ends: the refreshes, how many were late, missed, quiet or idle, and the heap allocations made by
//! refreshes that loaded no layout and wrote no dump (`steady_allocations`, 0 by design).

use std::fmt::Write as _;
use std::path::Path;

use wlx_gpu::{Format, Gpu, Packer, Refusal, Target};
use wlx_shm::{Mode, Params, Region, clock, flags, ring_len_for};

use crate::refresh::Refresh;

/// **Where in a refresh's period the frame block is read**, as a share of the period from its
/// start: the rig service has the first half to answer the tick, the drawer the second to draw.
/// The headless loop's own choice (build E's Task 5); `direct` places its deadline by the output's
/// present timing (Task 8).
pub const DEADLINE_SHARE: f64 = 0.5;

pub struct Paced {
    pub hz: f64,
    pub seconds: Option<f64>,
    pub path: String,
    pub slot_bytes: u64,
    pub max_items: u64,
    pub pixels: [u32; 2],
    pub format: Format,
    pub dump_every: u64,
    pub stall_every: u64,
}

fn json_string(s: &str) -> String {
    crate::json_string(s)
}

/// The run's counts, kept without allocating.
#[derive(Default)]
struct Counts {
    refreshes: u64,
    late: u64,
    quiet: u64,
    idle: u64,
    missed: u64,
    steady: u64,
    steady_allocations: u64,
    loads: u64,
    dumps: u64,
    work_ns_max: u64,
    gpu_ns_max: u64,
    gpu_ns_sum: u64,
}

/// **The mode the headless loop reports** (build E's Task 7), written into the region's mode
/// section: what it knows of itself. Its pixels and its format are the off-screen image's, and its
/// refresh (the header's) is the rate it is paced at. **Nothing is presented**, so present timing is
/// absent; nothing paces it but its own clock, so its variable refresh is off; it reads no panel, so
/// it names none; it checks no output's table, so the table is unchecked. It is not the development
/// window (`window`, Task 8), so `development` is false. The GPU it draws on and its driver's
/// version, as Vulkan names them.
pub fn headless_mode(p: &Paced, gpu: &Gpu) -> Mode {
    Mode {
        width_px: p.pixels[0] as u64,
        height_px: p.pixels[1] as u64,
        format: p.format.name().to_string(),
        bits: p.format.bits() as u64,
        dithered: p.format == Format::B8g8r8a8Dithered,
        variable_refresh: Some(false),
        panel: None,
        present_timing: false,
        development: false,
        output_table: "unchecked".to_string(),
        gpu: gpu.info.name.clone(),
        driver: format!("{} (Vulkan {})", gpu.info.driver_version, gpu.info.api_version),
    }
}

pub fn run(p: Paced) -> Result<(), String> {
    let mhz = (p.hz * 1000.0).round() as u64;
    if !(p.hz.is_finite() && mhz > 0) {
        return Err(format!("--paced is a refresh rate in hertz above 0, not {}", p.hz));
    }
    let params = Params { slot_bytes: p.slot_bytes, max_items: p.max_items, ring_len: ring_len_for(mhz), refresh_mhz: mhz };
    params.check().map_err(|e| e.to_string())?;
    let gpu = Gpu::open(p.format).map_err(|r| r.0)?;
    // The drawer's buffer, for the most a layout of the region's slot can carry: its points and
    // transfer tables take at most two words per byte of the layout message.
    let packer = Packer::new(p.pixels, p.max_items as usize, 2 * p.slot_bytes as usize);
    let target = Target::new(&gpu, p.pixels, packer.capacity()).map_err(|r| r.0)?;
    let region = Region::create(Path::new(&p.path), params, &headless_mode(&p, &gpu))
        .map_err(|e| format!("the region {} was not made: {e}", p.path))?;
    let instance = region.instance();
    let mut lp = Refresh::new(region, target, packer);
    let period_ns = 1e12 / mhz as f64;
    let deadline_ns = (period_ns * DEADLINE_SHARE).round() as u64;
    let i = &gpu.info;
    // Refresh 0 starts a few periods after the line below is written, so a peer that reads it has
    // time to attach before the first tick (it is not owed one: ticks before it attaches are simply
    // ticks it did not see).
    let t0 = clock::now_ns() + 4 * period_ns as u64;
    println!(
        "{{\"region\": {}, \"instance\": {instance}, \"t0_ns\": {t0}, \"pixels\": [{}, {}], \"refresh_mhz\": {mhz}, \"period_ns\": {:.0}, \
         \"deadline_ns\": {deadline_ns}, \"quiet_refreshes\": {}, \"quiet_s\": {}, \"format\": {}, \"bits\": {}, \
         \"device\": {}, \"device_type\": {}}}",
        json_string(&p.path),
        p.pixels[0],
        p.pixels[1],
        period_ns,
        lp.quiet_after(),
        crate::refresh::QUIET_S,
        json_string(p.format.name()),
        p.format.bits(),
        json_string(&i.name),
        json_string(i.kind),
    );
    use std::io::Write as _;
    let _ = std::io::stdout().flush();

    let at = |t0: u64, r: u64| t0 + ((r as u128 * 1_000_000_000_000u128) / mhz as u128) as u64;
    let first_at_or_after = |t0: u64, t: u64| -> u64 {
        if t <= t0 { 0 } else { ((t - t0) as u128 * mhz as u128).div_ceil(1_000_000_000_000u128) as u64 }
    };
    let end_ns = p.seconds.map(|s| (s * 1e9) as u64);
    let mut dump = Vec::with_capacity(6 * p.pixels[0] as usize * p.pixels[1] as usize);
    let mut name = String::with_capacity(p.path.len() + 32);
    let mut c = Counts::default();
    // Each refresh's work (deadline to drawn) and wake-up lateness (its start to its tick), kept for
    // the summary's percentiles: made here for the run's refreshes (four seconds' when it has no end).
    let kept = p.seconds.map_or(ring_len_for(mhz), |s| (s * p.hz).ceil() as u64 + 2) as usize;
    let mut work = Vec::with_capacity(kept);
    let mut wake = Vec::with_capacity(kept);
    let mut r = 0u64;
    loop {
        let start = at(t0, r);
        if end_ns.is_some_and(|end| start - t0 >= end) {
            break;
        }
        clock::spin_until_ns(start);
        let woke = clock::now_ns();
        lp.tick(r);
        clock::spin_until_ns(start + deadline_ns);
        let work0 = clock::now_ns();
        let before = crate::allocations();
        let shown = r + 1;
        let dumping = p.dump_every > 0 && shown.is_multiple_of(p.dump_every);
        let mut step = lp.show(shown, r, dumping).map_err(|Refusal(s)| s)?;
        if p.stall_every > 0 && shown.is_multiple_of(p.stall_every) {
            clock::spin_until_ns(at(t0, shown) + (period_ns / 2.0) as u64);
        }
        let done = clock::now_ns();
        step.report.refresh = first_at_or_after(t0, done).max(shown);
        lp.region.push_report(step.report);
        if !step.loaded && !dumping {
            c.steady += 1;
            c.steady_allocations += crate::allocations() - before;
        }
        c.refreshes += 1;
        c.loads += step.loaded as u64;
        let fl = step.report.flags;
        c.late += (fl & flags::LATE != 0) as u64;
        c.quiet += (fl & flags::QUIET != 0) as u64;
        c.idle += (fl & flags::IDLE != 0) as u64;
        c.work_ns_max = c.work_ns_max.max(done - work0);
        if work.len() < work.capacity() {
            work.push(done - work0);
            wake.push(woke.saturating_sub(start));
        }
        c.gpu_ns_max = c.gpu_ns_max.max(step.report.gpu_ns);
        c.gpu_ns_sum += step.report.gpu_ns;
        if dumping {
            c.dumps += 1;
            dump.clear();
            for &word in lp.read_back() {
                for code in p.format.codes(word) {
                    dump.extend_from_slice(&code.to_le_bytes());
                }
            }
            name.clear();
            let _ = write!(name, "{}.refresh-{}.u16", p.path, step.report.refresh);
            std::fs::write(&name, &dump).map_err(|e| format!("the dump {name} was not written: {e}"))?;
        }
        // The next refresh whose start is still ahead: one missed is not made up.
        let next = first_at_or_after(t0, clock::now_ns()).max(r + 1);
        c.missed += next - (r + 1);
        r = next;
    }
    let pct = |v: &mut Vec<u64>, q: f64| -> u64 {
        if v.is_empty() {
            return 0;
        }
        v.sort_unstable();
        v[((v.len() - 1) as f64 * q).round() as usize]
    };
    let (work50, work99) = (pct(&mut work, 0.5), pct(&mut work, 0.99));
    let (wake50, wake99) = (pct(&mut wake, 0.5), pct(&mut wake, 0.99));
    println!(
        "{{\"work_ns_p50\": {work50}, \"work_ns_p99\": {work99}, \"wake_ns_p50\": {wake50}, \"wake_ns_p99\": {wake99}, \
         \"refreshes\": {}, \"late\": {}, \"quiet\": {}, \"idle\": {}, \"missed\": {}, \"loads\": {}, \"dumps\": {}, \
         \"steady_refreshes\": {}, \"steady_allocations\": {}, \"work_ns_max\": {}, \"gpu_ns_max\": {}, \"gpu_ns_mean\": {:.0}}}",
        c.refreshes,
        c.late,
        c.quiet,
        c.idle,
        c.missed,
        c.loads,
        c.dumps,
        c.steady,
        c.steady_allocations,
        c.work_ns_max,
        c.gpu_ns_max,
        c.gpu_ns_sum as f64 / c.refreshes.max(1) as f64,
    );
    Ok(())
}
