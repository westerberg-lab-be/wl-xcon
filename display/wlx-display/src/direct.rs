//! **`direct`: the animal's screen, taken through `VK_KHR_display`** (build E's Task 8): a swapchain
//! of at most two images on a display plane, no compositor between the drawer and the panel, the
//! only timing-valid mode (design §5.1).
//!
//! ```text
//! wlx-display direct [--output NAME] [--mode WxH@MHZ] [--no-present-timing] [--seconds S] [--path P]
//!                    [--slot-bytes N] [--max-items N]
//! wlx-display direct --dry-run --input FILE --out FILE [--output NAME] [--mode WxH@MHZ]
//!                    [--region X0,Y0,X1,Y1] [--refresh N]
//! ```
//!
//! **The output** is the first whose name contains `--output` (the first listed without it), in
//! `--mode` (pixels and a refresh in millihertz; its native pixels at their fastest refresh without
//! it). **The format** is the output's 10-bit one where it offers one, else its 8-bit one with the
//! drawer dithering (`wlx_gpu::output::choose_format`). The output taken, **the region is made with
//! the output's mode** (its pixels, refresh, format, variable refresh, the panel's name, whether
//! present timing paces it; the card's output table "unchecked": see below), and the refresh loop
//! of `refresh.rs` runs on it.
//!
//! **Pacing.** With `VK_EXT_present_timing` (and not `--no-present-timing`), a few black frames are
//! presented first, until the driver reports one's first pixel out; that time, on CLOCK_MONOTONIC,
//! anchors the refreshes: refresh `r` starts at `t0 + r · P`, `P` the driver's `refreshDuration`.
//! At its start the tick is posted; half a period later ([`crate::paced::DEADLINE_SHARE`]) the frame
//! block is read, the content for refresh `r + 1` drawn and presented **for refresh `r + 1`**
//! (`presentAtAbsoluteTime`, not before half a period ahead of it), and its report pushed at once,
//! before the next tick, naming `r + 1` (or the refresh after the draw finished, when it finished
//! late). When the driver's timing for that present arrives, a few refreshes on, **its first pixel
//! out is written into its report** (`Region::set_first_pixel`) and `t0` is moved onto it, so the
//! refreshes stay locked to the output. Without present timing (`--no-present-timing`, or an
//! output or driver without it), **the vblank counter paces it** (`VK_EXT_display_control`): a few
//! black frames are presented first ([`VblankWarmUp`]: the counter is not active, and the output may
//! not refresh, before the first present), then each refresh starts when the driver's fence for the
//! next first pixel out signals, the counter says which refresh that is, and every report's first
//! pixel is 0 with `NO_TIMING`. With neither, the clock paces it at the mode's refresh, as
//! `offscreen --paced` does.
//!
//! **A held output is refused**: the swapchain is the step that takes it, and where another program
//! (the desktop, the login screen) holds it the program exits 2 with "cannot take the display: …"
//! having made no region. The region it made is removed when it ends.
//!
//! **The card's output table** (its hardware gamma ramp) is reported "unchecked": Vulkan has no
//! call to set or read it, and DRM's `GAMMA_LUT` is set through the DRM master the driver holds
//! while it drives the output (UNVERIFIED that it is identity on wh-dws0; XC-580).
//!
//! `--dry-run` takes nothing: the output's format is read from a surface made on it (which does not
//! take it), one frame of `--input` (as `offscreen` reads it) is drawn by the drawer, copied into an
//! image of the output's format by the copy direct mode records for each refresh, read back, and
//! written to `--out` as `offscreen --out` writes its codes.
//!
//! **Stopping.** `--seconds` ends it by itself; SIGINT, SIGTERM or SIGHUP end it at the next
//! refresh, releasing the output; a second one ends the process at once (the kernel releases the
//! output). With `--seconds`, a watchdog ends the process 15 s after the run should have ended,
//! whatever happens.

use std::path::Path;
use std::sync::atomic::{AtomicI32, Ordering};

use wlx_gpu::output::{self, OutFormat, Output, OutputMode, Pacing, PresentSetup, Presenter, SurfaceFacts};
use wlx_gpu::{Extras, Gpu, Packer, Patches, Refusal, Target, Vk, black, ffi, pack};
use wlx_shm::{Mode, Params, Region, clock, flags, ring_len_for};

use crate::paced::DEADLINE_SHARE;
use crate::refresh::Refresh;

/// What asked the program to stop: a signal's number (0: nothing).
static STOP: AtomicI32 = AtomicI32::new(0);

extern "C" fn on_signal(sig: i32) {
    if STOP.swap(sig, Ordering::SeqCst) != 0 {
        unsafe { libc::_exit(128 + sig) }
    }
}

/// SIGINT, SIGTERM and SIGHUP stop the run at the next refresh; a second, the process at once.
pub fn catch_signals() {
    for sig in [libc::SIGINT, libc::SIGTERM, libc::SIGHUP] {
        unsafe { libc::signal(sig, on_signal as extern "C" fn(i32) as libc::sighandler_t) };
    }
}

pub fn stopped() -> bool {
    STOP.load(Ordering::SeqCst) != 0
}

/// **A watchdog**: the process ends `after_s` from now whatever it is doing (the kernel releases
/// the output), for a run that should have ended by itself.
pub fn watchdog(after_s: f64) {
    std::thread::spawn(move || {
        std::thread::sleep(std::time::Duration::from_secs_f64(after_s));
        eprintln!("wlx-display: watchdog: still running {after_s:.0} s after start; ending the process");
        unsafe { libc::_exit(124) }
    });
}

/// How long past `--seconds` the watchdog waits.
pub const WATCHDOG_GRACE_S: f64 = 15.0;
/// How long the black frames at the start may take to give a first pixel's time.
const WARM_UP_S: f64 = 2.0;
/// How long the last timing results are waited for once the run has ended.
const LAST_RESULTS_S: f64 = 0.3;
/// The presents whose timing is awaited, by present id: far more than are ever in flight.
const PENDING: usize = 64;

// ---------------------------------------------------------------------------------------------
// The black frames before the vblank counter paces
// ---------------------------------------------------------------------------------------------

/// **What the start of a run paced by the vblank counter does next** ([`VblankWarmUp::next`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WarmStep {
    /// Present one more black frame.
    Present,
    /// Wait for the driver's fence at the next first pixel out.
    Wait,
    /// The black frames are out and the queue is empty: the refreshes begin.
    Done,
    /// No vblank came in the time allowed: the run is refused ([`VblankWarmUp::refusal`]).
    GiveUp,
}

/// **The start of a run paced by the vblank counter** (`VK_EXT_display_control`): black frames
/// presented before any vblank is waited for. At build E's first sitting of 2026-11-24 both
/// `--no-present-timing` runs registered the `FIRST_PIXEL_OUT` display event and waited on its fence
/// before presenting anything, and **the fence timed out** ("Vulkan refused waiting for a vblank:
/// TIMEOUT") before the counter was ever read, while present timing, which presents black frames
/// first, ran. **What explains the timeout is that an output taken through `VK_KHR_display` may not
/// be scanned out (no modeset) before its first present**, so no first pixel goes out and the event
/// never fires (UNVERIFIED against the driver; it fits both sittings and spike S's order, which
/// presented first). The counter's own rule is a second reason to present first, not the cause of the
/// timeout: "the requested counters become active when the first presentation command for the
/// associated swapchain is processed by the presentation engine" (`vkGetSwapchainCounterEXT`, its
/// VUID-...-01245, Vulkan's reference pages, read 2026-11-24). **With the black frames first the
/// fallback ran on the G8** at the second sitting the same day (first light, and 60 s of the pop-out
/// with every frame at the refresh after its tick: `docs/measurements/wh-dws0/2026-11-24-display-proof/`,
/// driver timestamps, not light).
///
/// [`IMAGES`](output::IMAGES) black frames, which a FIFO swapchain of that many takes without
/// blocking, then a vblank waited for each of them and one more, so both have been shown and the
/// queue is empty when refresh 0 begins (each frame then shows at the refresh after its tick, not
/// two after). A wait that times out is waited again until the warm-up's time is up; then, short of
/// its vblanks, the run is refused, the sentence saying how many came (`GiveUp`).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct VblankWarmUp {
    pub presented: u32,
    pub vblanks: u32,
    pub timeouts: u32,
}

impl VblankWarmUp {
    /// The black frames presented before any wait.
    pub const FRAMES: u32 = output::IMAGES;

    /// What comes next; `expired` once the warm-up's time is up.
    pub fn next(&self, expired: bool) -> WarmStep {
        if self.presented < Self::FRAMES {
            WarmStep::Present
        } else if self.vblanks > self.presented {
            WarmStep::Done
        } else if expired {
            WarmStep::GiveUp
        } else {
            WarmStep::Wait
        }
    }

    pub fn presented(&mut self) {
        self.presented += 1;
    }

    /// A wait's end: whether the fence signaled.
    pub fn waited(&mut self, signaled: bool) {
        if signaled {
            self.vblanks += 1;
        } else {
            self.timeouts += 1;
        }
    }

    /// The refusal of a warm-up short of its vblanks, with the counter's two readings (taken
    /// 100 ms apart where they could be read), which tell a counter that moves while its fence
    /// never signals from an output that does not refresh.
    pub fn refusal(&self, waited_s: f64, counts: Option<(u64, u64)>) -> String {
        format!(
            "the output gave {} of the {} vblanks waited for in {waited_s} s after {} black frames were presented \
             (VK_EXT_display_control's fence for the next first pixel out; {} waits timed out); the vblank counter {}",
            self.vblanks,
            self.presented + 1,
            self.presented,
            self.timeouts,
            match counts {
                Some((a, b)) => format!("read {a}, then {b} 100 ms later"),
                None => "could not be read".to_string(),
            }
        )
    }
}

// ---------------------------------------------------------------------------------------------
// The refreshes on the output's clock
// ---------------------------------------------------------------------------------------------

/// **The refreshes' times on CLOCK_MONOTONIC**: refresh `r` starts at `t0 + r · period_ns`. Moved
/// onto each first pixel out the driver reports ([`Timeline::observe`]), so it follows the output.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Timeline {
    pub t0: u64,
    pub period_ns: u64,
}

impl Timeline {
    pub fn at(&self, r: u64) -> u64 {
        self.t0 + r * self.period_ns
    }

    /// The first refresh whose start is at or after `t`.
    pub fn first_at_or_after(&self, t: u64) -> u64 {
        if t <= self.t0 { 0 } else { (t - self.t0).div_ceil(self.period_ns) }
    }

    /// **The refresh a first pixel out at `t` belongs to** (the nearest start), and `t0` moved by
    /// the difference, so that refresh starts at `t` exactly. A time before `t0` is refresh 0 and
    /// moves nothing.
    pub fn observe(&mut self, t: u64) -> (u64, i64) {
        if t < self.t0 {
            return (0, t as i64 - self.t0 as i64);
        }
        let r = (t - self.t0 + self.period_ns / 2) / self.period_ns;
        let off = t as i64 - self.at(r) as i64;
        self.t0 = (self.t0 as i64 + off) as u64;
        (r, off)
    }
}

// ---------------------------------------------------------------------------------------------
// Opening an output
// ---------------------------------------------------------------------------------------------

/// What choosing an output found, before anything is taken.
pub struct Chosen {
    pub output: Output,
    pub mode: OutputMode,
    pub surface: ash::vk::SurfaceKHR,
    pub facts: SurfaceFacts,
    pub out: OutFormat,
    pub offers: output::Offers,
}

/// The instance, and the output, mode, surface and format `--output` and `--mode` choose.
pub fn choose(name: Option<&str>, want: Option<(u32, u32, u32)>) -> Result<(Vk, Chosen), String> {
    let mut vk = Vk::new(output::API, &output::DIRECT_INSTANCE, &output::DIRECT_REQUIRED).map_err(|r| r.0)?;
    let all = output::outputs(&vk).map_err(|r| r.0)?;
    let o = output::choose_output(&all, name)?.clone();
    let mode = output::choose_mode(&o, want)?;
    let surface = output::display_surface(&mut vk, &o, &mode).map_err(|r| r.0)?;
    let offers = output::offers(&vk, o.physical);
    let facts = output::surface_facts(&vk, o.physical, surface, &offers).map_err(|r| r.0)?;
    let out = output::choose_format(&facts.formats).ok_or(format!(
        "the output {} offers no format the display can present in: {:?}",
        o.name, facts.formats
    ))?;
    output::transfer_supported(&vk, o.physical, &out).map_err(|r| r.0)?;
    Ok((vk, Chosen { output: o, mode, surface, facts, out, offers }))
}

pub struct Direct {
    pub output: Option<String>,
    pub mode: Option<(u32, u32, u32)>,
    pub present_timing: bool,
    pub seconds: Option<f64>,
    pub path: String,
    pub slot_bytes: u64,
    pub max_items: u64,
}

/// The pacing an output and its driver allow, `want_timing` unless `--no-present-timing`.
pub fn pacing_for(vk: &Vk, c: &Chosen, want_timing: bool) -> Pacing {
    let o = &c.offers;
    let f = &c.facts;
    let timing = want_timing
        && o.present_timing
        && o.feature_present_timing
        && o.present_id2
        && o.feature_present_id2
        && o.calibrated_timestamps
        && vk.has(ash::khr::get_surface_capabilities2::NAME)
        && f.present_timing
        && f.present_id2
        && f.present_stages & ffi::PRESENT_STAGE_IMAGE_FIRST_PIXEL_OUT_BIT_EXT != 0;
    let counter = o.display_control && vk.has(ash::ext::display_surface_counter::NAME) && f.vblank_counter;
    if timing {
        Pacing::PresentTiming
    } else if counter {
        Pacing::Vblank
    } else {
        Pacing::Clock
    }
}

/// The variable refresh the driver's refresh says: a fixed rate (`refreshInterval` equal to
/// `refreshDuration`) is off, an unknown interval (`u64::MAX`) on, anything else not known.
pub fn variable_refresh_of(refresh: Option<(u64, u64)>) -> Option<bool> {
    match refresh {
        Some((d, i)) if d > 0 && i == d => Some(false),
        Some((d, i)) if d > 0 && i == u64::MAX => Some(true),
        _ => None,
    }
}

fn json(s: &str) -> String {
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
    first_pixels: u64,
    off_target: u64,
    largest_shift_ns: i64,
    calibrations_failed: u64,
}

pub fn run(d: Direct) -> Result<(), String> {
    catch_signals();
    if let Some(s) = d.seconds {
        watchdog(s + WARM_UP_S + WATCHDOG_GRACE_S);
    }
    let (vk, c) = choose(d.output.as_deref(), d.mode)?;
    let pacing = pacing_for(&vk, &c, d.present_timing);
    let o = &c.offers;
    let mut exts = vec![ash::khr::swapchain::NAME];
    if pacing == Pacing::PresentTiming {
        exts.extend([ffi::KHR_PRESENT_ID2_NAME, ffi::EXT_PRESENT_TIMING_NAME, ash::khr::calibrated_timestamps::NAME]);
    }
    if pacing == Pacing::Vblank {
        exts.push(ash::ext::display_control::NAME);
    }
    let absolute = pacing == Pacing::PresentTiming && o.feature_present_at_absolute_time && c.facts.present_at_absolute_time;
    let mut f_timing: ffi::PhysicalDevicePresentTimingFeaturesEXT = ffi::new(ffi::ST_PHYSICAL_DEVICE_PRESENT_TIMING_FEATURES_EXT);
    let mut f_id2: ffi::PhysicalDevicePresentId2FeaturesKHR = ffi::new(ffi::ST_PHYSICAL_DEVICE_PRESENT_ID_2_FEATURES_KHR);
    let mut features: *mut std::ffi::c_void = std::ptr::null_mut();
    if pacing == Pacing::PresentTiming {
        f_id2.present_id2 = 1;
        f_timing.present_timing = 1;
        f_timing.present_at_absolute_time = absolute as u32;
        f_timing.p_next = &mut f_id2 as *mut _ as *mut std::ffi::c_void;
        features = &mut f_timing as *mut _ as *mut std::ffi::c_void;
    }
    let gpu = Gpu::on(vk, c.output.physical, c.out.drawer, &Extras { device_extensions: &exts, features }).map_err(|r| r.0)?;
    let pixels = [c.mode.width, c.mode.height];
    let packer = Packer::new(pixels, d.max_items as usize, 2 * d.slot_bytes as usize);
    let mut target = Target::new(&gpu, pixels, packer.capacity()).map_err(|r| r.0)?;
    let setup = PresentSetup {
        surface: c.surface,
        out: c.out,
        extent: ash::vk::Extent2D { width: pixels[0], height: pixels[1] },
        pacing,
        display: c.output.display,
        present_mode: ash::vk::PresentModeKHR::FIFO,
        label: None,
    };
    // **The output is taken here** (or refused, with nothing made).
    let mut presenter = Presenter::new(&gpu, target.image(), setup).map_err(|r| r.0)?;
    if stopped() {
        return Ok(());
    }

    // The black frames at the start: the driver's refresh, and a first pixel to anchor on.
    let mhz = c.mode.refresh_mhz as u64;
    let nominal = (1e12 / mhz as f64).round() as u64;
    let blank = black(pixels);
    let mut next_id = 1u64;
    let mut anchor: Option<u64> = None;
    let warm_until = clock::now_ns() + (WARM_UP_S * 1e9) as u64;
    if pacing == Pacing::PresentTiming {
        while anchor.is_none() && clock::now_ns() < warm_until && !stopped() {
            presenter.ready().map_err(|r| r.0)?;
            target.draw(&blank, false).map_err(|r| r.0)?;
            presenter.present(next_id, None).map_err(|r| r.0)?;
            next_id += 1;
            presenter.drain(|fp| anchor = anchor.max(Some(fp.monotonic_ns))).map_err(|r| r.0)?;
        }
    }
    let refresh = presenter.refresh();
    let period_ns = match refresh {
        Some((duration, _)) if duration > 0 => duration,
        _ => nominal,
    };
    if pacing == Pacing::Vblank {
        let mut w = VblankWarmUp::default();
        loop {
            let now = clock::now_ns();
            match w.next(now >= warm_until || stopped()) {
                WarmStep::Present => {
                    presenter.ready().map_err(|r| r.0)?;
                    target.draw(&blank, false).map_err(|r| r.0)?;
                    presenter.present(next_id, None).map_err(|r| r.0)?;
                    next_id += 1;
                    w.presented();
                }
                WarmStep::Wait => {
                    let signaled = presenter.wait_vblank_fence(warm_until.saturating_sub(now).max(1)).map_err(|r| r.0)?;
                    w.waited(signaled);
                }
                WarmStep::Done => break,
                WarmStep::GiveUp => {
                    if stopped() {
                        return Ok(());
                    }
                    let a = presenter.vblank_count().ok();
                    std::thread::sleep(std::time::Duration::from_millis(100));
                    let b = presenter.vblank_count().ok();
                    return Err(w.refusal(WARM_UP_S, a.zip(b)));
                }
            }
        }
    }
    let note_no_anchor = pacing == Pacing::PresentTiming && anchor.is_none();

    let info = gpu.vk.info(gpu.physical);
    let mode = Mode {
        width_px: presenter.extent.width as u64,
        height_px: presenter.extent.height as u64,
        format: c.out.name(),
        bits: c.out.bits() as u64,
        dithered: c.out.drawer == wlx_gpu::Format::B8g8r8a8Dithered,
        variable_refresh: variable_refresh_of(refresh),
        panel: Some(c.output.name.clone()),
        present_timing: pacing == Pacing::PresentTiming && !note_no_anchor,
        development: false,
        output_table: "unchecked".to_string(),
        gpu: info.name.clone(),
        driver: format!("{} (Vulkan {})", info.driver_version, info.api_version),
    };
    let params = Params { slot_bytes: d.slot_bytes, max_items: d.max_items, ring_len: ring_len_for(mhz), refresh_mhz: mhz };
    params.check().map_err(|e| e.to_string())?;
    let region = Region::create(Path::new(&d.path), params, &mode).map_err(|e| format!("the region {} was not made: {e}", d.path))?;
    let result = run_on(&d, region, target, packer, &mut presenter, &c, &mode, pacing, absolute, anchor, period_ns, next_id);
    let _ = std::fs::remove_file(&d.path);
    drop(presenter); // the output released
    result
}

#[allow(clippy::too_many_arguments)]
fn run_on(
    d: &Direct,
    region: Region,
    target: Target,
    packer: Packer,
    presenter: &mut Presenter,
    c: &Chosen,
    mode: &Mode,
    pacing: Pacing,
    absolute: bool,
    anchor: Option<u64>,
    period_ns: u64,
    mut next_id: u64,
) -> Result<(), String> {
    let instance = region.instance();
    let mut lp = Refresh::new(region, target, packer);
    let deadline_ns = (period_ns as f64 * DEADLINE_SHARE).round() as u64;
    let now = clock::now_ns();
    // Refresh 0 a few periods ahead, on the output's phase where a first pixel anchors it.
    let lead = now + 4 * period_ns;
    let t0 = match anchor {
        Some(a) if a <= lead => a + (lead - a).div_ceil(period_ns) * period_ns,
        Some(a) => a,
        None => lead,
    };
    let mut tl = Timeline { t0, period_ns };
    let timing = pacing == Pacing::PresentTiming && anchor.is_some();
    println!(
        "{{\"region\": {}, \"instance\": {instance}, \"t0_ns\": {}, \"output\": {}, \"mode\": [{}, {}, {}], \"period_ns\": {period_ns}, \
         \"deadline_ns\": {deadline_ns}, \"pacing\": {}, \"present_at_absolute_time\": {absolute}, \"time_domain\": {}, \
         \"format\": {}, \"drawer\": {}, \"transfer\": {}, \"bits\": {}, \"images\": {}, \"variable_refresh\": {}, \
         \"output_table\": {}, \"quiet_refreshes\": {}, \"device\": {}, \"notes\": [{}]}}",
        json(&d.path),
        tl.t0,
        json(&c.output.name),
        c.mode.width,
        c.mode.height,
        c.mode.refresh_mhz,
        json(if timing { pacing.name() } else if pacing == Pacing::PresentTiming { "clock (present timing gave no first pixel)" } else { pacing.name() }),
        presenter.time_domain().map_or("null".into(), |t| json(&t)),
        json(&c.out.name()),
        json(c.out.drawer.name()),
        json(c.out.transfer.name()),
        c.out.bits(),
        presenter.images.len(),
        mode.variable_refresh.map_or("null".into(), |v| v.to_string()),
        json(&mode.output_table),
        lp.quiet_after(),
        json(&mode.gpu),
        presenter.notes.iter().map(|n| json(n)).collect::<Vec<_>>().join(", "),
    );
    use std::io::Write as _;
    let _ = std::io::stdout().flush();

    let end_ns = d.seconds.map(|s| (s * 1e9) as u64);
    let kept = d.seconds.map_or(ring_len_for(c.mode.refresh_mhz as u64), |s| (s * 1e9 / period_ns as f64).ceil() as u64 + 2) as usize;
    let mut work = Vec::with_capacity(kept);
    let mut first_pixels = Vec::with_capacity(kept);
    // Present id → (its report's number, the refresh it was meant for).
    let mut pending = [(0u64, 0u64, 0u64); PENDING];
    let mut k = Counts::default();
    let mut r = 0u64;
    let mut counter0: Option<u64> = None;
    let mut expect = 0u64;
    let t_start = tl.t0;
    let mut last_calibration = clock::now_ns();
    loop {
        if stopped() {
            break;
        }
        let start;
        if pacing == Pacing::Vblank {
            let count = presenter.wait_vblank().map_err(|r| r.0)?;
            let c0 = *counter0.get_or_insert(count);
            start = clock::now_ns();
            // The refresh the counter says this is; one it skipped past is a refresh missed.
            let at = count - c0;
            k.missed += at.saturating_sub(expect);
            r = at;
            expect = at + 1;
            if end_ns.is_some_and(|end| r * period_ns >= end) {
                break;
            }
        } else {
            start = tl.at(r);
            if end_ns.is_some_and(|end| start - t_start >= end) {
                break;
            }
            clock::spin_until_ns(start);
        }
        lp.tick(r);
        clock::spin_until_ns(start + deadline_ns);
        let work0 = clock::now_ns();
        let before = crate::allocations();
        presenter.ready().map_err(|r| r.0)?;
        let shown = r + 1;
        let mut step = lp.show(shown, r, false).map_err(|Refusal(s)| s)?;
        let id = next_id;
        next_id += 1;
        let target_ns = (timing && absolute).then(|| tl.at(shown) - period_ns / 2);
        presenter.present(id, target_ns).map_err(|r| r.0)?;
        let done = clock::now_ns();
        step.report.refresh = if pacing == Pacing::Vblank {
            shown + (done > start + period_ns) as u64
        } else {
            tl.first_at_or_after(done).max(shown)
        };
        if timing {
            step.report.flags &= !flags::NO_TIMING;
        }
        let n = lp.region.reports_written();
        lp.region.push_report(step.report);
        pending[(id as usize) % PENDING] = (id, n, step.report.refresh);
        if timing {
            let (region, tlm, kk, fps) = (&lp.region, &mut tl, &mut k, &mut first_pixels);
            presenter.drain(|fp| take_result(fp, &pending, region, tlm, kk, fps)).map_err(|r| r.0)?;
            if done - last_calibration > 1_000_000_000 {
                k.calibrations_failed += !presenter.calibrate() as u64;
                last_calibration = done;
            }
        }
        if !step.loaded {
            k.steady += 1;
            k.steady_allocations += crate::allocations() - before;
        }
        k.refreshes += 1;
        k.loads += step.loaded as u64;
        let fl = step.report.flags;
        k.late += (fl & flags::LATE != 0) as u64;
        k.quiet += (fl & flags::QUIET != 0) as u64;
        k.idle += (fl & flags::IDLE != 0) as u64;
        if work.len() < work.capacity() {
            work.push(done - work0);
        }
        if pacing != Pacing::Vblank {
            let next = tl.first_at_or_after(clock::now_ns()).max(r + 1);
            k.missed += next - (r + 1);
            r = next;
        }
    }
    // The last results, for a moment.
    let _ = presenter.ready();
    if timing {
        let until = clock::now_ns() + (LAST_RESULTS_S * 1e9) as u64;
        while clock::now_ns() < until {
            let (region, tlm, kk, fps) = (&lp.region, &mut tl, &mut k, &mut first_pixels);
            let _ = presenter.drain(|fp| take_result(fp, &pending, region, tlm, kk, fps));
            std::thread::sleep(std::time::Duration::from_millis(5));
        }
    }
    let pct = |v: &mut Vec<u64>, q: f64| -> u64 {
        if v.is_empty() {
            return 0;
        }
        v.sort_unstable();
        v[((v.len() - 1) as f64 * q).round() as usize]
    };
    first_pixels.sort_unstable();
    let mut gaps: Vec<u64> = first_pixels.windows(2).map(|w| w[1] - w[0]).collect();
    let gaps_over = gaps.iter().filter(|&&g| g * 2 > 3 * period_ns).count();
    let (gap50, gap_min, gap_max) = (pct(&mut gaps, 0.5), gaps.first().copied().unwrap_or(0), gaps.last().copied().unwrap_or(0));
    let (work50, work99) = (pct(&mut work, 0.5), pct(&mut work, 0.99));
    println!(
        "{{\"refreshes\": {}, \"late\": {}, \"quiet\": {}, \"idle\": {}, \"missed\": {}, \"loads\": {}, \"steady_refreshes\": {}, \
         \"steady_allocations\": {}, \"work_ns_p50\": {work50}, \"work_ns_p99\": {work99}, \"first_pixels\": {}, \
         \"shown_at_another_refresh\": {}, \"first_pixel_gap_ns\": {{\"n\": {}, \"min\": {gap_min}, \"median\": {gap50}, \"max\": {gap_max}, \
         \"over_1_5_periods\": {gaps_over}}}, \"largest_shift_ns\": {}, \"calibration_max_deviation_ns\": {}, \
         \"calibrations_failed\": {}, \"stopped_by_signal\": {}, \"driver\": \"timestamps, not light\"}}",
        k.refreshes,
        k.late,
        k.quiet,
        k.idle,
        k.missed,
        k.loads,
        k.steady,
        k.steady_allocations,
        k.first_pixels,
        k.off_target,
        gaps.len(),
        k.largest_shift_ns,
        presenter.max_deviation_ns(),
        k.calibrations_failed,
        STOP.load(Ordering::SeqCst),
    );
    Ok(())
}

/// **One timing result taken**: its first pixel written into its report, the timeline moved onto
/// it, and counted: shown at another refresh than its report named, and the largest move.
fn take_result(
    fp: output::FirstPixel,
    pending: &[(u64, u64, u64); PENDING],
    region: &Region,
    tl: &mut Timeline,
    k: &mut Counts,
    first_pixels: &mut Vec<u64>,
) {
    let (pid, report, meant) = pending[(fp.present_id as usize) % PENDING];
    if pid != fp.present_id {
        return;
    }
    region.set_first_pixel(report, fp.monotonic_ns);
    let (at, off) = tl.observe(fp.monotonic_ns);
    k.first_pixels += 1;
    k.off_target += (at != meant) as u64;
    if off.abs() > k.largest_shift_ns.abs() {
        k.largest_shift_ns = off;
    }
    if first_pixels.len() < first_pixels.capacity() {
        first_pixels.push(fp.monotonic_ns);
    }
}

// ---------------------------------------------------------------------------------------------
// --dry-run
// ---------------------------------------------------------------------------------------------

pub struct DryRun {
    pub output: Option<String>,
    pub mode: Option<(u32, u32, u32)>,
    pub input: String,
    pub out: String,
    pub region: Option<String>,
    pub refresh: u64,
}

pub fn dry_run(d: DryRun) -> Result<(), String> {
    let bytes = std::fs::read(&d.input).map_err(|e| format!("the input {} was not read: {e}", d.input))?;
    let mut drawn = wlx_scene::decode_offscreen(&bytes).map_err(|r| format!("the input {} was refused: {r}", d.input))?;
    let live = std::mem::take(&mut drawn.live);
    drawn.scene.apply_live(&live);
    let packed = pack(&drawn.scene, drawn.frame, drawn.frame_period, Patches::offscreen(d.refresh)).map_err(|r| r.0)?;
    let [w, h] = packed.pixels;
    let [x0, y0, x1, y1] = crate::region_of(d.region, w, h)?;
    let (vk, c) = choose(d.output.as_deref(), d.mode)?;
    let gpu = Gpu::on(vk, c.output.physical, c.out.drawer, &Extras::NONE).map_err(|r| r.0)?;
    let mut target = Target::new(&gpu, packed.pixels, packed.words.len()).map_err(|r| r.0)?;
    target.draw(&packed.words, false).map_err(|r| r.0)?;
    let words = target.read_back_as(&c.out).map_err(|r| r.0)?;
    let mut codes = Vec::with_capacity(6 * ((x1 - x0) * (y1 - y0)) as usize);
    for row in y0..y1 {
        for col in x0..x1 {
            for code in c.out.codes(words[(row * w + col) as usize]) {
                codes.extend_from_slice(&code.to_le_bytes());
            }
        }
    }
    std::fs::write(&d.out, codes).map_err(|e| format!("the codes were not written to {}: {e}", d.out))?;
    let i = &gpu.info;
    println!(
        "{{\"taken\": false, \"output\": {}, \"mode\": [{}, {}, {}], \"format\": {}, \"drawer\": {}, \"transfer\": {}, \"bits\": {}, \
         \"device\": {}, \"device_type\": {}, \"pixels\": [{w}, {h}], \"region\": [{x0}, {y0}, {x1}, {y1}], \"refresh\": {}, \"frame\": {}}}",
        json(&c.output.name),
        c.mode.width,
        c.mode.height,
        c.mode.refresh_mhz,
        json(&c.out.name()),
        json(c.out.drawer.name()),
        json(c.out.transfer.name()),
        c.out.bits(),
        json(&i.name),
        json(i.kind),
        d.refresh,
        drawn.frame,
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_timeline_places_refreshes_and_follows_the_first_pixels() {
        let mut t = Timeline { t0: 1_000_000_000, period_ns: 8_333_333 };
        assert_eq!(t.at(0), 1_000_000_000);
        assert_eq!(t.at(3), 1_025_000_000 - 1);
        assert_eq!(t.first_at_or_after(999), 0);
        assert_eq!(t.first_at_or_after(t.at(5)), 5, "a time on a start is that refresh");
        assert_eq!(t.first_at_or_after(t.at(5) + 1), 6);
        // A first pixel 40 µs after refresh 7's start: refresh 7, and the timeline moved onto it.
        let (r, off) = t.observe(t.at(7) + 40_000);
        assert_eq!((r, off), (7, 40_000));
        assert_eq!(t.t0, 1_000_040_000);
        // Just short of half a period after refresh 9: still refresh 9; just past: refresh 10.
        let mut u = Timeline { t0: 0, period_ns: 1000 };
        assert_eq!(u.observe(9 * 1000 + 499).0, 9);
        let mut u = Timeline { t0: 100_000, period_ns: 1000 };
        assert_eq!(u.observe(100_000 + 9 * 1000 + 500), (10, -500));
        assert_eq!(u.t0, 99_500, "refresh 10 moved onto the time, half a period early");
        let mut v = Timeline { t0: 0, period_ns: 1000 };
        assert_eq!(v.observe(10 * 1000), (10, 0));
        assert_eq!(v.t0, 0, "a time exactly on refresh 10 moves nothing");
        let mut early = Timeline { t0: 5000, period_ns: 1000 };
        assert_eq!(early.observe(4000), (0, -1000));
        assert_eq!(early.t0, 5000, "a time before the first refresh moves nothing");
    }

    /// Drives a warm-up to its end: `vblank` says whether each wait's fence signals; `expire_after`
    /// waits, the time is up. The steps taken, in order.
    fn warm_up(vblank: impl Fn(u32) -> bool, expire_after: u32) -> (Vec<WarmStep>, VblankWarmUp) {
        let mut w = VblankWarmUp::default();
        let mut steps = Vec::new();
        let mut waits = 0;
        loop {
            let step = w.next(waits >= expire_after);
            steps.push(step);
            match step {
                WarmStep::Present => w.presented(),
                WarmStep::Wait => {
                    w.waited(vblank(waits));
                    waits += 1;
                }
                WarmStep::Done | WarmStep::GiveUp => return (steps, w),
            }
            assert!(steps.len() < 100, "the warm-up never ends: {steps:?}");
        }
    }

    #[test]
    fn a_run_paced_by_the_vblank_counter_presents_before_it_waits_for_a_vblank() {
        // The sitting of 2026-11-24: the first wait came before any present, and timed out.
        use WarmStep::*;
        let (steps, w) = warm_up(|_| true, 100);
        assert_eq!(VblankWarmUp::FRAMES, output::IMAGES);
        assert_eq!(steps, [Present, Present, Wait, Wait, Wait, Done], "the black frames first, then one vblank each and one more");
        assert_eq!((w.presented, w.vblanks, w.timeouts), (2, 3, 0));
        let first_wait = steps.iter().position(|&s| s == Wait).unwrap();
        assert!(steps[..first_wait].iter().filter(|&&s| s == Present).count() as u32 == VblankWarmUp::FRAMES);
    }

    #[test]
    fn a_warm_up_waits_again_on_a_timeout_and_gives_up_only_when_its_time_is_up() {
        use WarmStep::*;
        // The first two waits time out (an output still being set up), then vblanks come.
        let (steps, w) = warm_up(|k| k >= 2, 100);
        assert_eq!(steps, [Present, Present, Wait, Wait, Wait, Wait, Wait, Done]);
        assert_eq!((w.vblanks, w.timeouts), (3, 2));
        // No vblank ever: refused once the time is up, never before.
        let (steps, w) = warm_up(|_| false, 4);
        assert_eq!(steps, [Present, Present, Wait, Wait, Wait, Wait, GiveUp]);
        assert_eq!((w.vblanks, w.timeouts), (0, 4));
        let said = w.refusal(2.0, Some((7, 19)));
        assert!(said.contains("0 of the 3 vblanks") && said.contains("in 2 s after 2 black frames"), "{said}");
        assert!(said.contains("4 waits timed out") && said.contains("read 7, then 19 100 ms later"), "{said}");
        assert!(w.refusal(2.0, None).ends_with("the vblank counter could not be read"));
        // Done the moment the vblanks are in, even with the time up.
        let done = VblankWarmUp { presented: 2, vblanks: 3, timeouts: 9 };
        assert_eq!(done.next(true), Done);
        // The time up before the black frames are out: they are presented all the same (a wait
        // before them is what timed out at the sitting).
        assert_eq!(VblankWarmUp::default().next(true), Present);
    }

    #[test]
    fn variable_refresh_is_read_from_the_drivers_refresh() {
        assert_eq!(variable_refresh_of(Some((8_333_333, 8_333_333))), Some(false));
        assert_eq!(variable_refresh_of(Some((8_333_333, u64::MAX))), Some(true));
        assert_eq!(variable_refresh_of(Some((8_333_333, 16_666_666))), None);
        assert_eq!(variable_refresh_of(Some((0, 0))), None);
        assert_eq!(variable_refresh_of(None), None);
    }
}
