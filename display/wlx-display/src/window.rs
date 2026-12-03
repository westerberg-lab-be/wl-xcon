//! **`window`: the development window** (build E's Task 8; design §5.1, §11.4): the same refresh
//! loop in a desktop window, for simulations, demo mode and tests only. **Not timing-valid**: the
//! desktop's compositor stands between the drawer and the panel, so the window is labeled so on
//! screen (`label.rs`) and in its title, and the region's mode says `development` (which the rig
//! service accepts in no session kind: `display-development`).
//!
//! ```text
//! wlx-display window [--size WxH] [--refresh HZ] [--seconds S] [--path P] [--slot-bytes N] [--max-items N]
//! ```
//!
//! An X11 window (winit's; on a Wayland desktop through XWayland) of `--size` pixels (default
//! 1280x720), not resizable, its panel the drawer's at that size. Its refreshes are paced by the
//! clock at `--refresh` (default 60 Hz), as `offscreen --paced` paces its own: the window's own
//! refresh is the compositor's, and nothing here reads it. Presented MAILBOX where the surface
//! offers it (a refresh never waits for the compositor), else FIFO. Closing the window, or SIGINT,
//! SIGTERM or SIGHUP, ends it; the region it made is removed.

use std::ffi::c_void;
use std::path::Path;
use std::time::Duration;

use winit::application::ApplicationHandler;
use winit::dpi::PhysicalSize;
use winit::event::WindowEvent;
use winit::event_loop::{ActiveEventLoop, EventLoop};
use winit::platform::pump_events::EventLoopExtPumpEvents;
use winit::raw_window_handle::{HasDisplayHandle, HasWindowHandle, RawDisplayHandle, RawWindowHandle};
use winit::window::{Window as Win, WindowId};

use wlx_gpu::output::{self, Pacing, PresentSetup, Presenter};
use wlx_gpu::{Extras, Gpu, Packer, Refusal, Target, Vk};
use wlx_shm::{Mode, Params, Region, clock, flags, ring_len_for};

use crate::direct::{catch_signals, stopped};
use crate::paced::DEADLINE_SHARE;
use crate::refresh::Refresh;

/// The window's title: the program's name and the label.
pub fn title() -> String {
    format!("wlx-display: {}", crate::label::LABEL)
}

pub struct Window {
    pub size: [u32; 2],
    pub refresh_hz: f64,
    pub seconds: Option<f64>,
    pub path: String,
    pub slot_bytes: u64,
    pub max_items: u64,
}

#[derive(Default)]
struct App {
    size: [u32; 2],
    window: Option<Win>,
    closed: bool,
    error: Option<String>,
}

impl ApplicationHandler for App {
    fn resumed(&mut self, el: &ActiveEventLoop) {
        if self.window.is_some() {
            return;
        }
        let attrs = Win::default_attributes()
            .with_title(title())
            .with_inner_size(PhysicalSize::new(self.size[0], self.size[1]))
            .with_resizable(false);
        match el.create_window(attrs) {
            Ok(w) => self.window = Some(w),
            Err(e) => self.error = Some(format!("the window was not made: {e}")),
        }
    }

    fn window_event(&mut self, _el: &ActiveEventLoop, _id: WindowId, event: WindowEvent) {
        if matches!(event, WindowEvent::CloseRequested | WindowEvent::Destroyed) {
            self.closed = true;
        }
    }
}

pub fn run(w: Window) -> Result<(), String> {
    let mhz = (w.refresh_hz * 1000.0).round() as u64;
    if !(w.refresh_hz.is_finite() && mhz > 0) {
        return Err(format!("--refresh is a rate in hertz above 0, not {}", w.refresh_hz));
    }
    catch_signals();
    let mut el = EventLoop::new().map_err(|e| format!("there is no desktop to open a window on ({e})"))?;
    let mut app = App { size: w.size, ..Default::default() };
    let until = clock::now_ns() + 5_000_000_000;
    while app.window.is_none() && app.error.is_none() && clock::now_ns() < until {
        el.pump_app_events(Some(Duration::from_millis(10)), &mut app);
    }
    if let Some(e) = app.error.take() {
        return Err(e);
    }
    let win = app.window.as_ref().ok_or("the desktop made no window in 5 s")?;
    let (display, window) = match (win.display_handle().map(|h| h.as_raw()), win.window_handle().map(|h| h.as_raw())) {
        (Ok(RawDisplayHandle::Xlib(d)), Ok(RawWindowHandle::Xlib(h))) => {
            (d.display.map_or(std::ptr::null_mut(), |p| p.as_ptr()) as *mut c_void, h.window as u64)
        }
        (d, h) => return Err(format!("the window is not an X11 one this display can draw in ({d:?}, {h:?})")),
    };
    let mut vk = Vk::new(output::API, &output::WINDOW_INSTANCE, &output::WINDOW_REQUIRED).map_err(|r| r.0)?;
    let surface = unsafe { output::xlib_surface(&mut vk, display, window) }.map_err(|r| r.0)?;
    // The device that can present to it: a discrete GPU first.
    let gpus = unsafe { vk.instance.enumerate_physical_devices() }.map_err(|e| format!("Vulkan refused the device list: {e:?}"))?;
    let mut ranked: Vec<_> = gpus.iter().map(|&g| (if vk.info(g).kind == "discrete GPU" { 0 } else { 1 }, g)).collect();
    ranked.sort_by_key(|(rank, _)| *rank);
    let mut chosen = None;
    for (_, g) in ranked {
        let offers = output::offers(&vk, g);
        if !offers.swapchain {
            continue;
        }
        if let Ok(facts) = output::surface_facts(&vk, g, surface, &offers) {
            if facts.family_presents {
                chosen = Some((g, facts));
                break;
            }
        }
    }
    let (gpu_dev, facts) = chosen.ok_or("no GPU can present to the window")?;
    let out = output::choose_format(&facts.formats).ok_or(format!("the window offers no format to present in: {:?}", facts.formats))?;
    output::transfer_supported(&vk, gpu_dev, &out).map_err(|r| r.0)?;
    let present_mode = if facts.present_modes.contains(&ash::vk::PresentModeKHR::MAILBOX) {
        ash::vk::PresentModeKHR::MAILBOX
    } else {
        ash::vk::PresentModeKHR::FIFO
    };
    let exts = [ash::khr::swapchain::NAME];
    let gpu = Gpu::on(vk, gpu_dev, out.drawer, &Extras { device_extensions: &exts, features: std::ptr::null_mut() }).map_err(|r| r.0)?;
    let size = win.inner_size();
    let pixels = [size.width.max(1), size.height.max(1)];
    let packer = Packer::new(pixels, w.max_items as usize, 2 * w.slot_bytes as usize);
    let target = Target::new(&gpu, pixels, packer.capacity()).map_err(|r| r.0)?;
    let setup = PresentSetup {
        surface,
        out,
        extent: ash::vk::Extent2D { width: pixels[0], height: pixels[1] },
        pacing: Pacing::Clock,
        display: ash::vk::DisplayKHR::null(),
        present_mode,
        label: Some(crate::label::words(out.vk)),
    };
    let mut presenter = Presenter::new(&gpu, target.image(), setup).map_err(|r| r.0)?;
    let info = gpu.vk.info(gpu.physical);
    let mode = Mode {
        width_px: pixels[0] as u64,
        height_px: pixels[1] as u64,
        format: out.name(),
        bits: out.bits() as u64,
        dithered: out.drawer == wlx_gpu::Format::B8g8r8a8Dithered,
        variable_refresh: None,
        panel: None,
        present_timing: false,
        development: true,
        output_table: "unchecked".to_string(),
        gpu: info.name.clone(),
        driver: format!("{} (Vulkan {})", info.driver_version, info.api_version),
    };
    let params = Params { slot_bytes: w.slot_bytes, max_items: w.max_items, ring_len: ring_len_for(mhz), refresh_mhz: mhz };
    params.check().map_err(|e| e.to_string())?;
    let region = Region::create(Path::new(&w.path), params, &mode).map_err(|e| format!("the region {} was not made: {e}", w.path))?;
    let result = run_on(&w, region, target, packer, &mut presenter, &mut el, &mut app, mhz, &out.name(), present_mode);
    let _ = std::fs::remove_file(&w.path);
    drop(presenter);
    result
}

#[allow(clippy::too_many_arguments)]
fn run_on(
    w: &Window,
    region: Region,
    target: Target,
    packer: Packer,
    presenter: &mut Presenter,
    el: &mut EventLoop<()>,
    app: &mut App,
    mhz: u64,
    format: &str,
    present_mode: ash::vk::PresentModeKHR,
) -> Result<(), String> {
    let instance = region.instance();
    let mut lp = Refresh::new(region, target, packer);
    let period_ns = (1e12 / mhz as f64).round() as u64;
    let deadline_ns = (period_ns as f64 * DEADLINE_SHARE).round() as u64;
    let t0 = clock::now_ns() + 4 * period_ns;
    let tl = crate::direct::Timeline { t0, period_ns };
    println!(
        "{{\"region\": {}, \"instance\": {instance}, \"t0_ns\": {t0}, \"pixels\": [{}, {}], \"refresh_mhz\": {mhz}, \"period_ns\": {period_ns}, \
         \"pacing\": \"clock\", \"present_mode\": \"{present_mode:?}\", \"format\": {}, \"development\": true, \"title\": {}}}",
        crate::json_string(&w.path),
        presenter.extent.width,
        presenter.extent.height,
        crate::json_string(format),
        crate::json_string(&title()),
    );
    use std::io::Write as _;
    let _ = std::io::stdout().flush();
    let end_ns = w.seconds.map(|s| (s * 1e9) as u64);
    let (mut r, mut id) = (0u64, 1u64);
    let (mut refreshes, mut late, mut missed) = (0u64, 0u64, 0u64);
    loop {
        let start = tl.at(r);
        if stopped() || app.closed || end_ns.is_some_and(|end| start - t0 >= end) {
            break;
        }
        el.pump_app_events(Some(Duration::ZERO), app);
        clock::spin_until_ns(start);
        lp.tick(r);
        clock::spin_until_ns(start + deadline_ns);
        presenter.ready().map_err(|r| r.0)?;
        let shown = r + 1;
        let mut step = lp.show(shown, r, false).map_err(|Refusal(s)| s)?;
        presenter.present(id, None).map_err(|r| r.0)?;
        id += 1;
        step.report.refresh = tl.first_at_or_after(clock::now_ns()).max(shown);
        lp.region.push_report(step.report);
        refreshes += 1;
        late += (step.report.flags & flags::LATE != 0) as u64;
        let next = tl.first_at_or_after(clock::now_ns()).max(r + 1);
        missed += next - (r + 1);
        r = next;
    }
    let _ = presenter.ready();
    println!(
        "{{\"refreshes\": {refreshes}, \"late\": {late}, \"missed\": {missed}, \"closed\": {}, \"development\": true}}",
        app.closed
    );
    Ok(())
}
