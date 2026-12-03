//! **On the screen** (build E's Task 8): the outputs a GPU drives (`VK_KHR_display`), their modes and
//! what a surface on each offers; the format a panel is presented in; the copy of the drawer's image
//! into an output's image; and the [`Presenter`], a swapchain of at most two images on a display
//! plane (no compositor: `direct`) or in a desktop window (`window`), with the driver's present
//! timing (`VK_EXT_present_timing`, hand-written in `ffi.rs`) or the vblank counter
//! (`VK_EXT_display_control`).
//!
//! **The drawer is not changed by any of it.** It draws into its own image of a format it can write
//! from a compute shader (`Format`, held to `exact` by the match tests), and each refresh that image
//! is copied into the output's: a plain copy where the output's format is the drawer's, a blit
//! where it is another of the same bits (`Transfer`). `direct --dry-run` reads back the image that
//! copy writes, so the same recorded copy is held to the drawer's codes (`tests/test_display_ffi.py`).
//!
//! What a refresh does here makes nothing on the heap: the command buffers are recorded once per
//! image, the timing results land in buffers made at the start, and the calibration is called
//! through its raw function pointer with arrays on the stack.

#![allow(unsafe_op_in_unsafe_fn)]

use std::ffi::{CStr, c_void};

use ash::{ext, khr, vk};

use crate::Refusal;
use crate::ffi::*;
use crate::vulkan::{Format, Gpu, Target, Vk};

/// The instance extensions `direct` and `list` ask for; [`DIRECT_REQUIRED`] must be offered.
pub const DIRECT_INSTANCE: [&CStr; 5] = [
    khr::surface::NAME,
    khr::display::NAME,
    khr::get_surface_capabilities2::NAME,
    ext::display_surface_counter::NAME,
    khr::get_physical_device_properties2::NAME,
];
pub const DIRECT_REQUIRED: [&CStr; 2] = [khr::surface::NAME, khr::display::NAME];
/// The instance extensions `window` asks for (an X11 window: winit's, through XWayland on a Wayland
/// desktop); [`WINDOW_REQUIRED`] must be offered.
pub const WINDOW_INSTANCE: [&CStr; 3] = [khr::surface::NAME, khr::xlib_surface::NAME, khr::get_surface_capabilities2::NAME];
pub const WINDOW_REQUIRED: [&CStr; 2] = [khr::surface::NAME, khr::xlib_surface::NAME];
/// The instance's API version for presenting (present timing's structs travel in
/// `vkGetPhysicalDeviceFeatures2`, core since 1.1).
pub const API: u32 = vk::API_VERSION_1_3;

/// **How many images a swapchain is asked for, and the most in flight**: one on the screen and one
/// waiting for the next refresh (design §5.3: "at most two images in flight"; spike part 2's
/// three-image queue put a median 39.4 ms between the present call and the first pixel).
pub const IMAGES: u32 = 2;
/// The driver's queue of timing results the swapchain keeps (results not yet read), and how many
/// are read at a time: both far above the few refreshes between a present and its result.
pub const TIMING_QUEUE: u32 = 64;
const BATCH: usize = 16;
/// How long a refresh waits for an image, the copy of the last one, or a vblank before it is
/// refused: far longer than any refresh.
const WAIT_NS: u64 = 1_000_000_000;

/// Short names of the four present stages, by bit position.
pub const STAGES: [&str; 4] = ["QUEUE_OPERATIONS_END", "REQUEST_DEQUEUED", "IMAGE_FIRST_PIXEL_OUT", "IMAGE_FIRST_PIXEL_VISIBLE"];

pub fn stage_names(bits: u32) -> Vec<&'static str> {
    (0..4).filter(|k| bits & (1 << k) != 0).map(|k| STAGES[k]).collect()
}

fn vk_refusal(what: &str, result: vk::Result) -> Refusal {
    Refusal(format!("Vulkan refused {what}: {result:?}"))
}

// ---------------------------------------------------------------------------------------------
// The format an output is presented in
// ---------------------------------------------------------------------------------------------

/// How the drawer's image reaches the output's.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Transfer {
    /// The same format: the words copied as they are.
    Copy,
    /// Another format of the same bits (the channels in another order): each pixel converted by
    /// the GPU's blit, nearest, at the same size. Exact for one code to the same code
    /// (UNVERIFIED on a device until `direct --dry-run` against `offscreen` says so there).
    Blit,
}

impl Transfer {
    pub fn name(self) -> &'static str {
        match self {
            Transfer::Copy => "copy",
            Transfer::Blit => "blit",
        }
    }
}

/// **The format an output is presented in**: the output's own (`vk`, with its color space), the
/// drawer's that fills it, and how one reaches the other.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct OutFormat {
    pub vk: vk::Format,
    pub color_space: vk::ColorSpaceKHR,
    pub drawer: Format,
    pub transfer: Transfer,
}

/// The output formats taken, best first, with the drawer's format and the transfer each needs:
/// **a 10-bit format when the output offers one** (design §5.4), else an 8-bit one, the drawer
/// dithering (DISP-33). The `_SRGB` formats are never taken: the GPU would encode each code again.
const PREFERRED: [(vk::Format, Format, Transfer); 5] = [
    (vk::Format::A2B10G10R10_UNORM_PACK32, Format::A2b10g10r10, Transfer::Copy),
    (vk::Format::A2R10G10B10_UNORM_PACK32, Format::A2b10g10r10, Transfer::Blit),
    (vk::Format::B8G8R8A8_UNORM, Format::B8g8r8a8Dithered, Transfer::Copy),
    (vk::Format::R8G8B8A8_UNORM, Format::B8g8r8a8Dithered, Transfer::Blit),
    (vk::Format::A8B8G8R8_UNORM_PACK32, Format::B8g8r8a8Dithered, Transfer::Blit),
];

/// Whether `f` is one of the 10-bit formats a panel can be presented in.
pub fn ten_bit(f: vk::Format) -> bool {
    matches!(f, vk::Format::A2B10G10R10_UNORM_PACK32 | vk::Format::A2R10G10B10_UNORM_PACK32)
}

/// **The format to present in**, of those `offered` (each with its color space): the first of
/// [`PREFERRED`] offered in the standard color space, or None.
pub fn choose_format(offered: &[(vk::Format, vk::ColorSpaceKHR)]) -> Option<OutFormat> {
    PREFERRED.iter().find_map(|&(want, drawer, transfer)| {
        offered
            .iter()
            .find(|&&(f, cs)| f == want && cs == vk::ColorSpaceKHR::SRGB_NONLINEAR)
            .map(|&(f, cs)| OutFormat { vk: f, color_space: cs, drawer, transfer })
    })
}

impl OutFormat {
    /// The bits of each channel's code.
    pub fn bits(&self) -> u32 {
        self.drawer.bits()
    }

    /// The Vulkan name of the output's format (`A2B10G10R10_UNORM_PACK32`).
    pub fn name(&self) -> String {
        format!("{:?}", self.vk)
    }

    /// **A pixel's red, green and blue codes** from a 32-bit word of the output's format.
    pub fn codes(&self, word: u32) -> [u16; 3] {
        codes_in(self.vk, word)
    }
}

/// A pixel's red, green and blue codes from a word of the format `f` (one of [`PREFERRED`]'s).
pub fn codes_in(f: vk::Format, word: u32) -> [u16; 3] {
    let (b10, b8) = (|s: u32| ((word >> s) & 0x3ff) as u16, |s: u32| ((word >> s) & 0xff) as u16);
    match f {
        vk::Format::A2B10G10R10_UNORM_PACK32 => [b10(0), b10(10), b10(20)],
        vk::Format::A2R10G10B10_UNORM_PACK32 => [b10(20), b10(10), b10(0)],
        vk::Format::B8G8R8A8_UNORM => [b8(16), b8(8), b8(0)],
        // R8G8B8A8 in memory is A8B8G8R8 as a little-endian word: red in the low byte.
        _ => [b8(0), b8(8), b8(16)],
    }
}

/// A word of the format `f` from 0-1 levels of red, green and blue, alpha opaque (the window's
/// label: white and black only, so the rounding never matters).
pub fn word_in(f: vk::Format, rgb: [f32; 3]) -> u32 {
    let q = |v: f32, max: u32| (v.clamp(0.0, 1.0) * max as f32).round() as u32;
    let [r, g, b] = rgb;
    match f {
        vk::Format::A2B10G10R10_UNORM_PACK32 => 3 << 30 | q(b, 1023) << 20 | q(g, 1023) << 10 | q(r, 1023),
        vk::Format::A2R10G10B10_UNORM_PACK32 => 3 << 30 | q(r, 1023) << 20 | q(g, 1023) << 10 | q(b, 1023),
        vk::Format::B8G8R8A8_UNORM => 0xff << 24 | q(r, 255) << 16 | q(g, 255) << 8 | q(b, 255),
        _ => 0xff << 24 | q(b, 255) << 16 | q(g, 255) << 8 | q(r, 255),
    }
}

// ---------------------------------------------------------------------------------------------
// Outputs and their modes
// ---------------------------------------------------------------------------------------------

/// One of an output's modes: its visible pixels and refresh in millihertz, as the driver lists it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct OutputMode {
    pub width: u32,
    pub height: u32,
    pub refresh_mhz: u32,
    pub handle: vk::DisplayModeKHR,
}

/// **An output a GPU drives** (a `VkDisplayKHR`): its name (the driver's, the panel's and its
/// connector's: "Samsung Odyssey G8 (DP-0)"), its native pixels and its modes, largest and fastest
/// first.
#[derive(Debug, Clone)]
pub struct Output {
    pub physical: vk::PhysicalDevice,
    pub display: vk::DisplayKHR,
    pub name: String,
    pub physical_px: [u32; 2],
    pub modes: Vec<OutputMode>,
}

/// **Every output of every GPU of `vk`**, read without taking any (`VK_KHR_display`'s lists).
pub fn outputs(vk: &Vk) -> Result<Vec<(vk::PhysicalDevice, Vec<Output>)>, Refusal> {
    unsafe {
        let kd = khr::display::Instance::new(&vk.entry, &vk.instance);
        let gpus = vk.instance.enumerate_physical_devices().map_err(|e| vk_refusal("the device list", e))?;
        let mut all = Vec::new();
        for gpu in gpus {
            let mut list = Vec::new();
            // A device that drives no display lists none (or refuses the call).
            for d in kd.get_physical_device_display_properties(gpu).unwrap_or_default() {
                let name = if d.display_name.is_null() {
                    "(no name)".to_string()
                } else {
                    CStr::from_ptr(d.display_name).to_string_lossy().into_owned()
                };
                let mut modes: Vec<OutputMode> = kd
                    .get_display_mode_properties(gpu, d.display)
                    .map_err(|e| vk_refusal("an output's modes", e))?
                    .iter()
                    .map(|m| OutputMode {
                        width: m.parameters.visible_region.width,
                        height: m.parameters.visible_region.height,
                        refresh_mhz: m.parameters.refresh_rate,
                        handle: m.display_mode,
                    })
                    .collect();
                modes.sort_by_key(|m| (std::cmp::Reverse(m.width as u64 * m.height as u64), std::cmp::Reverse(m.refresh_mhz)));
                list.push(Output {
                    physical: gpu,
                    display: d.display,
                    name,
                    physical_px: [d.physical_resolution.width, d.physical_resolution.height],
                    modes,
                });
            }
            all.push((gpu, list));
        }
        Ok(all)
    }
}

/// `--mode WxH@MHZ`: pixels and a refresh in millihertz (`3840x2160@120000`).
pub fn parse_mode(text: &str) -> Result<(u32, u32, u32), String> {
    let bad = || format!("--mode is WxH@MHZ, the pixels and the refresh in millihertz (3840x2160@120000), not {text:?}");
    let (wh, mhz) = text.split_once('@').ok_or_else(bad)?;
    let (w, h) = wh.split_once('x').ok_or_else(bad)?;
    let n = |s: &str| s.trim().parse::<u32>().ok().filter(|&v| v > 0).ok_or_else(bad);
    Ok((n(w)?, n(h)?, n(mhz)?))
}

/// **The mode to take**: `want`'s pixels at the refresh nearest its own, within half a hertz; or,
/// with no `want`, the output's native pixels at their fastest refresh (its largest mode where
/// none is native).
pub fn choose_mode(output: &Output, want: Option<(u32, u32, u32)>) -> Result<OutputMode, String> {
    let listed = || {
        output.modes.iter().map(|m| format!("{}x{}@{}", m.width, m.height, m.refresh_mhz)).collect::<Vec<_>>().join(", ")
    };
    match want {
        None => {
            let [w, h] = output.physical_px;
            output
                .modes
                .iter()
                .find(|m| m.width == w && m.height == h)
                .or(output.modes.first())
                .copied()
                .ok_or(format!("the output {} lists no mode", output.name))
        }
        Some((w, h, mhz)) => output
            .modes
            .iter()
            .filter(|m| m.width == w && m.height == h)
            .min_by_key(|m| (m.refresh_mhz as i64 - mhz as i64).abs())
            .filter(|m| (m.refresh_mhz as i64 - mhz as i64).abs() <= 500)
            .copied()
            .ok_or(format!("the output {} has no mode {w}x{h}@{mhz} (within 500 mHz); its modes: {}", output.name, listed())),
    }
}

/// **The output named like `name`** (its name contains it), or the first output listed.
pub fn choose_output<'a>(all: &'a [(vk::PhysicalDevice, Vec<Output>)], name: Option<&str>) -> Result<&'a Output, String> {
    let every: Vec<&Output> = all.iter().flat_map(|(_, list)| list.iter()).collect();
    let names = || every.iter().map(|o| o.name.as_str()).collect::<Vec<_>>().join(", ");
    match name {
        None => every.first().copied().ok_or("no GPU on this computer lists an output it can drive directly (VK_KHR_display)".to_string()),
        Some(n) => every
            .iter()
            .find(|o| o.name.contains(n))
            .copied()
            .ok_or(format!("no output is named like {n:?}; the outputs: {}", if every.is_empty() { "none".to_string() } else { names() })),
    }
}

/// The display plane to show `mode` of `output` on: one that can show it, a free one first; its
/// index, its stack index and an alpha mode it supports.
pub fn plane_for(vk: &Vk, output: &Output, mode: &OutputMode) -> Result<(u32, u32, vk::DisplayPlaneAlphaFlagsKHR), Refusal> {
    unsafe {
        let kd = khr::display::Instance::new(&vk.entry, &vk.instance);
        let gpu = output.physical;
        let planes = kd.get_physical_device_display_plane_properties(gpu).map_err(|e| vk_refusal("the plane list", e))?;
        let mut best: Option<(u32, bool)> = None;
        for (i, p) in planes.iter().enumerate() {
            let on = kd.get_display_plane_supported_displays(gpu, i as u32).unwrap_or_default();
            let free = [vk::DisplayKHR::null(), output.display].contains(&p.current_display);
            if on.contains(&output.display) && (best.is_none() || free && !best.unwrap().1) {
                best = Some((i as u32, free));
            }
        }
        let Some((plane, _)) = best else {
            return Err(Refusal(format!("no display plane can show the output {}", output.name)));
        };
        let caps = kd.get_display_plane_capabilities(gpu, mode.handle, plane).map_err(|e| vk_refusal("the plane's capabilities", e))?;
        let alpha = [
            vk::DisplayPlaneAlphaFlagsKHR::OPAQUE,
            vk::DisplayPlaneAlphaFlagsKHR::GLOBAL,
            vk::DisplayPlaneAlphaFlagsKHR::PER_PIXEL,
            vk::DisplayPlaneAlphaFlagsKHR::PER_PIXEL_PREMULTIPLIED,
        ]
        .into_iter()
        .find(|&a| caps.supported_alpha.contains(a))
        .unwrap_or(vk::DisplayPlaneAlphaFlagsKHR::OPAQUE);
        Ok((plane, planes[plane as usize].current_stack_index, alpha))
    }
}

/// **A display-plane surface for `mode` of `output`**, kept by `vk`. Making it does not take the
/// output (spike S, 2026-10-07: made and queried while the desktop held it); a swapchain on it does.
pub fn display_surface(vk: &mut Vk, output: &Output, mode: &OutputMode) -> Result<vk::SurfaceKHR, Refusal> {
    let (plane, stack, alpha) = plane_for(vk, output, mode)?;
    unsafe {
        let kd = khr::display::Instance::new(&vk.entry, &vk.instance);
        let info = vk::DisplaySurfaceCreateInfoKHR::default()
            .display_mode(mode.handle)
            .plane_index(plane)
            .plane_stack_index(stack)
            .transform(vk::SurfaceTransformFlagsKHR::IDENTITY)
            .global_alpha(1.0)
            .alpha_mode(alpha)
            .image_extent(vk::Extent2D { width: mode.width, height: mode.height });
        let s = kd.create_display_plane_surface(&info, None).map_err(|e| vk_refusal("a display-plane surface", e))?;
        Ok(vk.keep_surface(s))
    }
}

/// **An X11 window's surface** (`window`), kept by `vk`: `display` is the window's `Display *`.
///
/// # Safety
/// `display` and `window` are a live X11 connection and one of its windows.
pub unsafe fn xlib_surface(vk: &mut Vk, display: *mut c_void, window: u64) -> Result<vk::SurfaceKHR, Refusal> {
    let xs = khr::xlib_surface::Instance::new(&vk.entry, &vk.instance);
    let info = vk::XlibSurfaceCreateInfoKHR::default().dpy(display as *mut vk::Display).window(window as vk::Window);
    let s = xs.create_xlib_surface(&info, None).map_err(|e| vk_refusal("a window's surface", e))?;
    Ok(vk.keep_surface(s))
}

// ---------------------------------------------------------------------------------------------
// What a device and a surface offer
// ---------------------------------------------------------------------------------------------

/// **What a GPU offers for presenting**: the device extensions and the present-timing features.
#[derive(Debug, Clone, Default)]
pub struct Offers {
    pub swapchain: bool,
    pub present_timing: bool,
    pub present_id2: bool,
    pub calibrated_timestamps: bool,
    pub display_control: bool,
    /// `VkPhysicalDevicePresentTimingFeaturesEXT`'s, read only where the extension is offered.
    pub feature_present_timing: bool,
    pub feature_present_at_absolute_time: bool,
    pub feature_present_at_relative_time: bool,
    pub feature_present_id2: bool,
}

pub fn offers(vk: &Vk, gpu: vk::PhysicalDevice) -> Offers {
    unsafe {
        let offered = vk.instance.enumerate_device_extension_properties(gpu).unwrap_or_default();
        let has = |n: &CStr| offered.iter().any(|e| e.extension_name_as_c_str() == Ok(n));
        let mut o = Offers {
            swapchain: has(khr::swapchain::NAME),
            present_timing: has(EXT_PRESENT_TIMING_NAME),
            present_id2: has(KHR_PRESENT_ID2_NAME),
            calibrated_timestamps: has(khr::calibrated_timestamps::NAME),
            display_control: has(ext::display_control::NAME),
            ..Default::default()
        };
        let mut timing: PhysicalDevicePresentTimingFeaturesEXT = new(ST_PHYSICAL_DEVICE_PRESENT_TIMING_FEATURES_EXT);
        let mut id2: PhysicalDevicePresentId2FeaturesKHR = new(ST_PHYSICAL_DEVICE_PRESENT_ID_2_FEATURES_KHR);
        let mut chain: *mut c_void = std::ptr::null_mut();
        if o.present_id2 {
            id2.p_next = chain;
            chain = &mut id2 as *mut _ as *mut c_void;
        }
        if o.present_timing {
            timing.p_next = chain;
            chain = &mut timing as *mut _ as *mut c_void;
        }
        let mut f2 = vk::PhysicalDeviceFeatures2 { p_next: chain, ..Default::default() };
        vk.instance.get_physical_device_features2(gpu, &mut f2);
        o.feature_present_timing = timing.present_timing != 0;
        o.feature_present_at_absolute_time = timing.present_at_absolute_time != 0;
        o.feature_present_at_relative_time = timing.present_at_relative_time != 0;
        o.feature_present_id2 = id2.present_id2 != 0;
        o
    }
}

/// **What a surface offers**: its formats (each with its color space), its capabilities, its
/// present modes, present timing (supported, at an absolute time, at a relative one, and the
/// stages it reports), present ids, and the vblank counter.
#[derive(Debug, Clone)]
pub struct SurfaceFacts {
    pub formats: Vec<(vk::Format, vk::ColorSpaceKHR)>,
    pub caps: vk::SurfaceCapabilitiesKHR,
    pub present_modes: Vec<vk::PresentModeKHR>,
    pub present_timing: bool,
    pub present_at_absolute_time: bool,
    pub present_at_relative_time: bool,
    pub present_stages: u32,
    pub present_id2: bool,
    pub vblank_counter: bool,
    /// The queue family that computes (the drawer's) can present to it.
    pub family_presents: bool,
}

pub fn surface_facts(vk: &Vk, gpu: vk::PhysicalDevice, surface: vk::SurfaceKHR, offers: &Offers) -> Result<SurfaceFacts, Refusal> {
    unsafe {
        let si = khr::surface::Instance::new(&vk.entry, &vk.instance);
        let formats = si.get_physical_device_surface_formats(gpu, surface).map_err(|e| vk_refusal("the surface's formats", e))?;
        let present_modes = si.get_physical_device_surface_present_modes(gpu, surface).unwrap_or_default();
        let mut pt: PresentTimingSurfaceCapabilitiesEXT = new(ST_PRESENT_TIMING_SURFACE_CAPABILITIES_EXT);
        let mut pid2: SurfaceCapabilitiesPresentId2KHR = new(ST_SURFACE_CAPABILITIES_PRESENT_ID_2_KHR);
        let caps2_on = vk.has(khr::get_surface_capabilities2::NAME);
        let caps = if caps2_on {
            let mut caps2 = vk::SurfaceCapabilities2KHR::default();
            if offers.present_id2 {
                pid2.p_next = caps2.p_next;
                caps2.p_next = &mut pid2 as *mut _ as *mut c_void;
            }
            if offers.present_timing {
                pt.p_next = caps2.p_next;
                caps2.p_next = &mut pt as *mut _ as *mut c_void;
            }
            let info = vk::PhysicalDeviceSurfaceInfo2KHR::default().surface(surface);
            khr::get_surface_capabilities2::Instance::new(&vk.entry, &vk.instance)
                .get_physical_device_surface_capabilities2(gpu, &info, &mut caps2)
                .map_err(|e| vk_refusal("the surface's capabilities", e))?;
            caps2.surface_capabilities
        } else {
            si.get_physical_device_surface_capabilities(gpu, surface).map_err(|e| vk_refusal("the surface's capabilities", e))?
        };
        let mut vblank_counter = false;
        if vk.has(ext::display_surface_counter::NAME) {
            let mut c2 = vk::SurfaceCapabilities2EXT::default();
            let r = (ext::display_surface_counter::Instance::new(&vk.entry, &vk.instance).fp().get_physical_device_surface_capabilities2_ext)(
                gpu, surface, &mut c2,
            );
            vblank_counter = r == vk::Result::SUCCESS && c2.supported_surface_counters.contains(vk::SurfaceCounterFlagsEXT::VBLANK);
        }
        let families = vk.instance.get_physical_device_queue_family_properties(gpu);
        let family = families.iter().position(|q| q.queue_flags.contains(vk::QueueFlags::COMPUTE)).unwrap_or(0) as u32;
        let family_presents = si.get_physical_device_surface_support(gpu, family, surface).unwrap_or(false);
        Ok(SurfaceFacts {
            formats: formats.iter().map(|f| (f.format, f.color_space)).collect(),
            caps,
            present_modes,
            present_timing: pt.present_timing_supported != 0,
            present_at_absolute_time: pt.present_at_absolute_time_supported != 0,
            present_at_relative_time: pt.present_at_relative_time_supported != 0,
            present_stages: pt.present_stage_queries,
            present_id2: pid2.present_id2_supported != 0,
            vblank_counter,
            family_presents,
        })
    }
}

/// Whether the device can move the drawer's image into `out`'s: a copy needs nothing more, a blit
/// needs the blit features of both formats.
pub fn transfer_supported(vk: &Vk, gpu: vk::PhysicalDevice, out: &OutFormat) -> Result<(), Refusal> {
    if out.transfer == Transfer::Copy {
        return Ok(());
    }
    unsafe {
        let src = vk.instance.get_physical_device_format_properties(gpu, out.drawer.vk()).optimal_tiling_features;
        let dst = vk.instance.get_physical_device_format_properties(gpu, out.vk).optimal_tiling_features;
        if src.contains(vk::FormatFeatureFlags::BLIT_SRC) && dst.contains(vk::FormatFeatureFlags::BLIT_DST) {
            Ok(())
        } else {
            Err(Refusal(format!(
                "the output's format {} is filled by a blit from the drawer's {:?}, and this device cannot blit them ({src:?}, {dst:?})",
                out.name(),
                out.drawer.vk()
            )))
        }
    }
}

// ---------------------------------------------------------------------------------------------
// The copy, recorded once
// ---------------------------------------------------------------------------------------------

/// **Records the drawer's image (`src`, in `GENERAL` after its draw) into `dst`** (any layout before,
/// `TRANSFER_DST_OPTIMAL` during), by `transfer`, at `extent`, then `label` (a buffer of words in
/// `dst`'s format, `label_px` wide and high, at its top-left corner, 16 px in); `dst` left in
/// `final_layout`. Ends by making the drawer's next compute wait for the copy's read.
///
/// # Safety
///
/// `cmd` is a command buffer of `d` in the recording state; `src`, `dst` and the label's buffer are
/// `d`'s, live until the commands have run, and at least `extent` (the label's at least its pixels).
#[allow(clippy::too_many_arguments)]
pub unsafe fn record_transfer(
    d: &ash::Device,
    cmd: vk::CommandBuffer,
    src: vk::Image,
    dst: vk::Image,
    transfer: Transfer,
    extent: vk::Extent2D,
    label: Option<(vk::Buffer, [u32; 2])>,
    final_layout: vk::ImageLayout,
) {
    let range = vk::ImageSubresourceRange::default().aspect_mask(vk::ImageAspectFlags::COLOR).level_count(1).layer_count(1);
    let layers = vk::ImageSubresourceLayers::default().aspect_mask(vk::ImageAspectFlags::COLOR).layer_count(1);
    let barrier = |image, old, new, src_access, dst_access| {
        vk::ImageMemoryBarrier::default()
            .image(image)
            .old_layout(old)
            .new_layout(new)
            .src_access_mask(src_access)
            .dst_access_mask(dst_access)
            .src_queue_family_index(vk::QUEUE_FAMILY_IGNORED)
            .dst_queue_family_index(vk::QUEUE_FAMILY_IGNORED)
            .subresource_range(range)
    };
    let general = vk::ImageLayout::GENERAL;
    let to_dst = vk::ImageLayout::TRANSFER_DST_OPTIMAL;
    d.cmd_pipeline_barrier(
        cmd,
        vk::PipelineStageFlags::COMPUTE_SHADER | vk::PipelineStageFlags::TRANSFER,
        vk::PipelineStageFlags::TRANSFER,
        vk::DependencyFlags::empty(),
        &[],
        &[],
        &[
            barrier(src, general, general, vk::AccessFlags::SHADER_WRITE, vk::AccessFlags::TRANSFER_READ),
            barrier(dst, vk::ImageLayout::UNDEFINED, to_dst, vk::AccessFlags::empty(), vk::AccessFlags::TRANSFER_WRITE),
        ],
    );
    let size = vk::Extent3D { width: extent.width, height: extent.height, depth: 1 };
    match transfer {
        Transfer::Copy => {
            let region = vk::ImageCopy::default().src_subresource(layers).dst_subresource(layers).extent(size);
            d.cmd_copy_image(cmd, src, general, dst, to_dst, &[region]);
        }
        Transfer::Blit => {
            let corner = vk::Offset3D { x: extent.width as i32, y: extent.height as i32, z: 1 };
            let region = vk::ImageBlit::default()
                .src_subresource(layers)
                .src_offsets([vk::Offset3D::default(), corner])
                .dst_subresource(layers)
                .dst_offsets([vk::Offset3D::default(), corner]);
            d.cmd_blit_image(cmd, src, general, dst, to_dst, &[region], vk::Filter::NEAREST);
        }
    }
    if let Some((buffer, [w, h])) = label {
        d.cmd_pipeline_barrier(
            cmd,
            vk::PipelineStageFlags::TRANSFER,
            vk::PipelineStageFlags::TRANSFER,
            vk::DependencyFlags::empty(),
            &[],
            &[],
            &[barrier(dst, to_dst, to_dst, vk::AccessFlags::TRANSFER_WRITE, vk::AccessFlags::TRANSFER_WRITE)],
        );
        let at = vk::Offset3D { x: 16, y: 16, z: 0 };
        let region = vk::BufferImageCopy::default()
            .image_subresource(layers)
            .image_offset(at)
            .image_extent(vk::Extent3D { width: w.min(extent.width.saturating_sub(16)), height: h.min(extent.height.saturating_sub(16)), depth: 1 })
            .buffer_row_length(w);
        d.cmd_copy_buffer_to_image(cmd, buffer, dst, to_dst, &[region]);
    }
    let (dst_stage, dst_access) = if final_layout == vk::ImageLayout::PRESENT_SRC_KHR {
        (vk::PipelineStageFlags::BOTTOM_OF_PIPE, vk::AccessFlags::empty())
    } else {
        (vk::PipelineStageFlags::TRANSFER, vk::AccessFlags::TRANSFER_READ)
    };
    d.cmd_pipeline_barrier(
        cmd,
        vk::PipelineStageFlags::TRANSFER,
        dst_stage | vk::PipelineStageFlags::COMPUTE_SHADER,
        vk::DependencyFlags::empty(),
        &[],
        &[],
        &[barrier(dst, to_dst, final_layout, vk::AccessFlags::TRANSFER_WRITE, dst_access)],
    );
}

impl<'g> Target<'g> {
    /// **The last draw moved into an image of `out`'s format, read back** (`direct --dry-run`): the
    /// same copy [`Presenter`] records, into an image made for it alone. Each word is `out`'s format's
    /// ([`OutFormat::codes`]). The draw must not have been read back (its image is in `GENERAL`).
    pub fn read_back_as(&self, out: &OutFormat) -> Result<Vec<u32>, Refusal> {
        unsafe { self.read_back_as_unsafe(out) }
    }

    unsafe fn read_back_as_unsafe(&self, out: &OutFormat) -> Result<Vec<u32>, Refusal> {
        let gpu = self.gpu();
        let d = &gpu.device;
        let [w, h] = self.pixels();
        let extent = vk::Extent2D { width: w, height: h };
        let image = d
            .create_image(
                &vk::ImageCreateInfo::default()
                    .image_type(vk::ImageType::TYPE_2D)
                    .format(out.vk)
                    .extent(vk::Extent3D { width: w, height: h, depth: 1 })
                    .mip_levels(1)
                    .array_layers(1)
                    .samples(vk::SampleCountFlags::TYPE_1)
                    .tiling(vk::ImageTiling::OPTIMAL)
                    .usage(vk::ImageUsageFlags::TRANSFER_DST | vk::ImageUsageFlags::TRANSFER_SRC)
                    .initial_layout(vk::ImageLayout::UNDEFINED),
                None,
            )
            .map_err(|e| vk_refusal(&format!("a {w} × {h} image of {}", out.name()), e))?;
        let need = d.get_image_memory_requirements(image);
        let kind = gpu
            .memory_type(need.memory_type_bits, &[vk::MemoryPropertyFlags::DEVICE_LOCAL, vk::MemoryPropertyFlags::empty()])
            .ok_or(Refusal("no memory for the output's image".into()))?;
        let memory = d
            .allocate_memory(&vk::MemoryAllocateInfo::default().allocation_size(need.size).memory_type_index(kind), None)
            .map_err(|e| vk_refusal("the output's image's memory", e))?;
        d.bind_image_memory(image, memory, 0).map_err(|e| vk_refusal("the output's image's memory", e))?;
        let (buffer, bmem, mapped) = Target::buffer(gpu, 4 * w as u64 * h as u64, vk::BufferUsageFlags::TRANSFER_DST)?;
        let pool = d
            .create_command_pool(&vk::CommandPoolCreateInfo::default().queue_family_index(gpu.family), None)
            .map_err(|e| vk_refusal("a command pool", e))?;
        let cmd = d
            .allocate_command_buffers(&vk::CommandBufferAllocateInfo::default().command_pool(pool).command_buffer_count(1))
            .map_err(|e| vk_refusal("a command buffer", e))?[0];
        d.begin_command_buffer(cmd, &vk::CommandBufferBeginInfo::default()).map_err(|e| vk_refusal("recording", e))?;
        record_transfer(d, cmd, self.image(), image, out.transfer, extent, None, vk::ImageLayout::TRANSFER_SRC_OPTIMAL);
        let layers = vk::ImageSubresourceLayers::default().aspect_mask(vk::ImageAspectFlags::COLOR).layer_count(1);
        let region = vk::BufferImageCopy::default().image_subresource(layers).image_extent(vk::Extent3D { width: w, height: h, depth: 1 });
        d.cmd_copy_image_to_buffer(cmd, image, vk::ImageLayout::TRANSFER_SRC_OPTIMAL, buffer, &[region]);
        let to_host = vk::MemoryBarrier::default().src_access_mask(vk::AccessFlags::TRANSFER_WRITE).dst_access_mask(vk::AccessFlags::HOST_READ);
        d.cmd_pipeline_barrier(cmd, vk::PipelineStageFlags::TRANSFER, vk::PipelineStageFlags::HOST, vk::DependencyFlags::empty(), &[to_host], &[], &[]);
        d.end_command_buffer(cmd).map_err(|e| vk_refusal("recording", e))?;
        let fence = d.create_fence(&vk::FenceCreateInfo::default(), None).map_err(|e| vk_refusal("a fence", e))?;
        let cmds = [cmd];
        let result = d
            .queue_submit(gpu.queue, &[vk::SubmitInfo::default().command_buffers(&cmds)], fence)
            .and_then(|()| d.wait_for_fences(&[fence], true, 60 * WAIT_NS));
        let words = std::slice::from_raw_parts(mapped as *const u32, (w * h) as usize).to_vec();
        d.destroy_fence(fence, None);
        d.destroy_command_pool(pool, None);
        d.destroy_buffer(buffer, None);
        d.free_memory(bmem, None);
        d.destroy_image(image, None);
        d.free_memory(memory, None);
        result.map_err(|e| vk_refusal("the copy into the output's format", e))?;
        Ok(words)
    }
}

// ---------------------------------------------------------------------------------------------
// The presenter
// ---------------------------------------------------------------------------------------------

/// **How a presenter's refreshes are paced**: by the driver's present timing (each frame presented
/// for a target time, its first pixel's time reported back), by the vblank counter
/// (`VK_EXT_display_control`: a fence the driver signals at the next first pixel out, and the
/// count of vblanks), or by the clock (the window: nothing the output says).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Pacing {
    PresentTiming,
    Vblank,
    Clock,
}

impl Pacing {
    pub fn name(self) -> &'static str {
        match self {
            Pacing::PresentTiming => "present timing",
            Pacing::Vblank => "vblank counter",
            Pacing::Clock => "clock",
        }
    }
}

/// What a presenter is made with.
pub struct PresentSetup {
    pub surface: vk::SurfaceKHR,
    pub out: OutFormat,
    pub extent: vk::Extent2D,
    pub pacing: Pacing,
    /// The output (`direct`), for the vblank fence.
    pub display: vk::DisplayKHR,
    /// FIFO for `direct`; the window takes MAILBOX where it is offered.
    pub present_mode: vk::PresentModeKHR,
    /// The window's label (`window`): words of the output's format, and its pixels.
    pub label: Option<(Vec<u32>, [u32; 2])>,
}

/// **One timing result**: the present id it is for, and its first pixel out on CLOCK_MONOTONIC.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FirstPixel {
    pub present_id: u64,
    pub monotonic_ns: u64,
}

struct Timing {
    fns: PresentTiming,
    calibrate: khr::calibrated_timestamps::Device,
    domain: i32,
    domain_id: u64,
    stages: u32,
    /// CLOCK_MONOTONIC minus the swapchain's time domain, at the last calibration (ns).
    offset_ns: i64,
    calibrated: bool,
    max_deviation_ns: u64,
    buf: Vec<PastPresentationTimingEXT>,
    stage_buf: Vec<PresentStageTimeEXT>,
    /// The driver's refresh (`refreshDuration`, `refreshInterval`), ns, once it reports one.
    refresh: Option<(u64, u64)>,
}

/// **A swapchain on a surface, presenting a [`Target`]'s draws** (build E's Task 8). Made with at
/// most [`IMAGES`] images; each refresh waits for the previous copy, takes the next image, copies
/// the drawer's image into it and presents it, for a target time where present timing paces it.
/// Dropped, it waits for the device and destroys the swapchain: the output is released.
pub struct Presenter<'g> {
    gpu: &'g Gpu,
    swapchain_d: khr::swapchain::Device,
    pub swapchain: vk::SwapchainKHR,
    pub images: Vec<vk::Image>,
    pub extent: vk::Extent2D,
    pub out: OutFormat,
    pub pacing: Pacing,
    pub present_mode: vk::PresentModeKHR,
    pool: vk::CommandPool,
    copies: Vec<vk::CommandBuffer>,
    acquired: vk::Semaphore,
    rendered: Vec<vk::Semaphore>,
    fence: vk::Fence,
    submitted: bool,
    label: Option<(vk::Buffer, vk::DeviceMemory)>,
    timing: Option<Timing>,
    control: Option<ext::display_control::Device>,
    display: vk::DisplayKHR,
    /// How many presents the driver took. The vblank counter is read only after one: "The requested
    /// counters become active when the first presentation command for the associated swapchain is
    /// processed by the presentation engine" (`vkGetSwapchainCounterEXT`, its VUID-...-01245), and a
    /// vblank fence is waited on only after one too, since an output taken through `VK_KHR_display`
    /// may not be scanned out before its first present (`direct`'s `VblankWarmUp`).
    pub presents: u64,
    /// What the presenter noticed while it was made, one sentence each.
    pub notes: Vec<String>,
}

impl Drop for Presenter<'_> {
    fn drop(&mut self) {
        unsafe {
            let d = &self.gpu.device;
            let _ = d.device_wait_idle();
            d.destroy_fence(self.fence, None);
            d.destroy_semaphore(self.acquired, None);
            for &s in &self.rendered {
                d.destroy_semaphore(s, None);
            }
            d.destroy_command_pool(self.pool, None);
            if let Some((b, m)) = self.label {
                d.destroy_buffer(b, None);
                d.free_memory(m, None);
            }
            if self.swapchain != vk::SwapchainKHR::null() {
                self.swapchain_d.destroy_swapchain(self.swapchain, None);
            }
        }
    }
}

/// The swapchain's time domains and their ids (the two-call idiom); made once, at the start.
unsafe fn time_domains(t: &PresentTiming, device: vk::Device, sc: vk::SwapchainKHR) -> Result<Vec<(i32, u64)>, vk::Result> {
    let mut p: SwapchainTimeDomainPropertiesEXT = new(ST_SWAPCHAIN_TIME_DOMAIN_PROPERTIES_EXT);
    let r = (t.time_domains)(device, sc, &mut p, std::ptr::null_mut());
    if r != vk::Result::SUCCESS {
        return Err(r);
    }
    let n = p.time_domain_count as usize;
    let (mut domains, mut ids) = (vec![vk::TimeDomainKHR::DEVICE; n], vec![0u64; n]);
    (p.p_time_domains, p.p_time_domain_ids) = (domains.as_mut_ptr(), ids.as_mut_ptr());
    let r = (t.time_domains)(device, sc, &mut p, std::ptr::null_mut());
    if r != vk::Result::SUCCESS && r != vk::Result::INCOMPLETE {
        return Err(r);
    }
    Ok(domains.iter().zip(&ids).take(p.time_domain_count as usize).map(|(d, &id)| (d.as_raw(), id)).collect())
}

/// The name of a time domain.
pub fn domain_name(d: i32) -> String {
    match d {
        0 => "DEVICE".into(),
        1 => "CLOCK_MONOTONIC".into(),
        2 => "CLOCK_MONOTONIC_RAW".into(),
        TIME_DOMAIN_PRESENT_STAGE_LOCAL_EXT => "PRESENT_STAGE_LOCAL".into(),
        TIME_DOMAIN_SWAPCHAIN_LOCAL_EXT => "SWAPCHAIN_LOCAL".into(),
        _ => format!("time domain {d}"),
    }
}

impl<'g> Presenter<'g> {
    /// **A swapchain on `setup.surface`, its images filled from `source`** (a [`Target`]'s image).
    /// A swapchain refused is the output held by another program: the sentence starts "cannot take
    /// the display: ".
    pub fn new(gpu: &'g Gpu, source: vk::Image, setup: PresentSetup) -> Result<Presenter<'g>, Refusal> {
        unsafe { Self::new_unsafe(gpu, source, setup) }
    }

    unsafe fn new_unsafe(gpu: &'g Gpu, source: vk::Image, setup: PresentSetup) -> Result<Presenter<'g>, Refusal> {
        let d = &gpu.device;
        let vkx = &gpu.vk;
        let si = khr::surface::Instance::new(&vkx.entry, &vkx.instance);
        let caps = si
            .get_physical_device_surface_capabilities(gpu.physical, setup.surface)
            .map_err(|e| vk_refusal("the surface's capabilities", e))?;
        if !caps.supported_usage_flags.contains(vk::ImageUsageFlags::TRANSFER_DST) {
            return Err(Refusal("the output's images cannot be written by a copy (no TRANSFER_DST usage)".into()));
        }
        if !si.get_physical_device_surface_support(gpu.physical, gpu.family, setup.surface).unwrap_or(false) {
            return Err(Refusal("the drawer's queue cannot present to the output".into()));
        }
        let count = if caps.max_image_count > 0 { IMAGES.max(caps.min_image_count).min(caps.max_image_count) } else { IMAGES.max(caps.min_image_count) };
        let mut notes = Vec::new();
        if count > IMAGES {
            notes.push(format!("the surface asks for at least {} images; at most {IMAGES} are in flight all the same", caps.min_image_count));
        }
        let extent = if caps.current_extent.width != u32::MAX { caps.current_extent } else { setup.extent };
        let mut p = Presenter {
            gpu,
            swapchain_d: khr::swapchain::Device::new(&vkx.instance, d),
            swapchain: vk::SwapchainKHR::null(),
            images: Vec::new(),
            extent,
            out: setup.out,
            pacing: setup.pacing,
            present_mode: setup.present_mode,
            pool: vk::CommandPool::null(),
            copies: Vec::new(),
            acquired: vk::Semaphore::null(),
            rendered: Vec::new(),
            fence: vk::Fence::null(),
            submitted: false,
            label: None,
            timing: None,
            control: None,
            display: setup.display,
            presents: 0,
            notes,
        };
        let timing_on = setup.pacing == Pacing::PresentTiming;
        let counter_on = setup.pacing == Pacing::Vblank;
        let counters = vk::SwapchainCounterCreateInfoEXT::default().surface_counters(vk::SurfaceCounterFlagsEXT::VBLANK);
        let flags = if timing_on { SWAPCHAIN_CREATE_PRESENT_TIMING_BIT_EXT | SWAPCHAIN_CREATE_PRESENT_ID_2_BIT_KHR } else { 0 };
        let mut ci = vk::SwapchainCreateInfoKHR::default()
            .flags(vk::SwapchainCreateFlagsKHR::from_raw(flags))
            .surface(setup.surface)
            .min_image_count(count)
            .image_format(setup.out.vk)
            .image_color_space(setup.out.color_space)
            .image_extent(extent)
            .image_array_layers(1)
            .image_usage(vk::ImageUsageFlags::TRANSFER_DST)
            .image_sharing_mode(vk::SharingMode::EXCLUSIVE)
            .pre_transform(caps.current_transform)
            .composite_alpha(
                [vk::CompositeAlphaFlagsKHR::OPAQUE, vk::CompositeAlphaFlagsKHR::INHERIT]
                    .into_iter()
                    .find(|&a| caps.supported_composite_alpha.contains(a))
                    .unwrap_or(vk::CompositeAlphaFlagsKHR::OPAQUE),
            )
            .present_mode(setup.present_mode)
            .clipped(true);
        if counter_on {
            ci.p_next = &counters as *const _ as *const c_void;
        }
        p.swapchain = p.swapchain_d.create_swapchain(&ci, None).map_err(|e| {
            Refusal(format!(
                "cannot take the display: vkCreateSwapchainKHR: {e:?}; another program, such as the desktop or the login screen, \
                 probably holds it. Nothing was changed"
            ))
        })?;
        p.images = p.swapchain_d.get_swapchain_images(p.swapchain).map_err(|e| vk_refusal("the swapchain's images", e))?;

        p.pool = d
            .create_command_pool(&vk::CommandPoolCreateInfo::default().queue_family_index(gpu.family), None)
            .map_err(|e| vk_refusal("a command pool", e))?;
        p.fence = d
            .create_fence(&vk::FenceCreateInfo::default().flags(vk::FenceCreateFlags::SIGNALED), None)
            .map_err(|e| vk_refusal("a fence", e))?;
        p.acquired = d.create_semaphore(&Default::default(), None).map_err(|e| vk_refusal("a semaphore", e))?;
        for _ in &p.images {
            p.rendered.push(d.create_semaphore(&Default::default(), None).map_err(|e| vk_refusal("a semaphore", e))?);
        }
        let label = match setup.label {
            None => None,
            Some((words, px)) => {
                let (b, m, mapped) = Target::buffer(gpu, 4 * words.len().max(1) as u64, vk::BufferUsageFlags::TRANSFER_SRC)?;
                std::ptr::copy_nonoverlapping(words.as_ptr() as *const u8, mapped, 4 * words.len());
                p.label = Some((b, m));
                Some((b, px))
            }
        };
        p.copies = d
            .allocate_command_buffers(
                &vk::CommandBufferAllocateInfo::default().command_pool(p.pool).command_buffer_count(p.images.len() as u32),
            )
            .map_err(|e| vk_refusal("command buffers", e))?;
        for (&cmd, &image) in p.copies.iter().zip(&p.images) {
            d.begin_command_buffer(cmd, &vk::CommandBufferBeginInfo::default()).map_err(|e| vk_refusal("recording", e))?;
            record_transfer(d, cmd, source, image, setup.out.transfer, extent, label, vk::ImageLayout::PRESENT_SRC_KHR);
            d.end_command_buffer(cmd).map_err(|e| vk_refusal("recording", e))?;
        }
        if counter_on {
            p.control = Some(ext::display_control::Device::new(&vkx.instance, d));
        }
        if timing_on {
            p.start_timing()?;
        }
        Ok(p)
    }

    unsafe fn start_timing(&mut self) -> Result<(), Refusal> {
        let gpu = self.gpu;
        let d = &gpu.device;
        let fns = PresentTiming::load(&gpu.vk.instance, d.handle())
            .ok_or(Refusal("the driver gives no address for VK_EXT_present_timing's commands".into()))?;
        let list = time_domains(&fns, d.handle(), self.swapchain).map_err(|e| vk_refusal("the swapchain's time domains", e))?;
        let rank = |dom: i32| [1, TIME_DOMAIN_SWAPCHAIN_LOCAL_EXT, TIME_DOMAIN_PRESENT_STAGE_LOCAL_EXT].iter().position(|&x| x == dom).unwrap_or(9);
        let &(domain, domain_id) = list
            .iter()
            .filter(|&&(dom, _)| rank(dom) < 9)
            .min_by_key(|&&(dom, _)| rank(dom))
            .ok_or(Refusal(format!("the swapchain offers no time domain this display reads ({list:?})")))?;
        let r = (fns.set_queue_size)(d.handle(), self.swapchain, TIMING_QUEUE);
        if r != vk::Result::SUCCESS {
            return Err(vk_refusal("the present timing queue", r));
        }
        self.notes.push(format!(
            "swapchain time domains: {}; read in {}",
            list.iter().map(|&(dm, id)| format!("{} (id {id})", domain_name(dm))).collect::<Vec<_>>().join(", "),
            domain_name(domain)
        ));
        self.timing = Some(Timing {
            fns,
            calibrate: khr::calibrated_timestamps::Device::new(&gpu.vk.instance, d),
            domain,
            domain_id,
            stages: PRESENT_STAGE_IMAGE_FIRST_PIXEL_OUT_BIT_EXT,
            offset_ns: 0,
            calibrated: domain == 1,
            max_deviation_ns: 0,
            buf: vec![new(ST_PAST_PRESENTATION_TIMING_EXT); BATCH],
            stage_buf: vec![PresentStageTimeEXT::default(); BATCH],
            refresh: None,
        });
        self.calibrate();
        Ok(())
    }

    /// **The swapchain's time domain against CLOCK_MONOTONIC, measured again** (one call, nothing
    /// made): whether it held. A swapchain timed on CLOCK_MONOTONIC needs none.
    pub fn calibrate(&mut self) -> bool {
        let Some(t) = self.timing.as_mut() else { return false };
        if t.domain == 1 {
            return true;
        }
        unsafe {
            let mut sci: SwapchainCalibratedTimestampInfoEXT = new(ST_SWAPCHAIN_CALIBRATED_TIMESTAMP_INFO_EXT);
            sci.swapchain = self.swapchain;
            sci.time_domain_id = t.domain_id;
            sci.present_stage = if t.domain == TIME_DOMAIN_PRESENT_STAGE_LOCAL_EXT { t.stages } else { 0 };
            let mut infos = [
                vk::CalibratedTimestampInfoKHR::default().time_domain(vk::TimeDomainKHR::CLOCK_MONOTONIC),
                vk::CalibratedTimestampInfoKHR::default().time_domain(vk::TimeDomainKHR::from_raw(t.domain)),
            ];
            infos[1].p_next = &sci as *const _ as *const c_void;
            let mut stamps = [0u64; 2];
            let mut deviation = 0u64;
            let r = (t.calibrate.fp().get_calibrated_timestamps_khr)(
                self.gpu.device.handle(),
                2,
                infos.as_ptr(),
                stamps.as_mut_ptr(),
                &mut deviation,
            );
            if r == vk::Result::SUCCESS && stamps[1] != 0 {
                t.offset_ns = stamps[0] as i64 - stamps[1] as i64;
                t.max_deviation_ns = t.max_deviation_ns.max(deviation);
                t.calibrated = true;
            }
            t.calibrated
        }
    }

    /// The largest deviation the driver gave for a calibration, ns.
    pub fn max_deviation_ns(&self) -> u64 {
        self.timing.as_ref().map_or(0, |t| t.max_deviation_ns)
    }

    /// The swapchain's time domain, by name, where present timing paces it.
    pub fn time_domain(&self) -> Option<String> {
        self.timing.as_ref().map(|t| domain_name(t.domain))
    }

    /// **The driver's refresh** (`refreshDuration`, `refreshInterval`, ns), read again; None
    /// without present timing or before the driver knows it.
    pub fn refresh(&mut self) -> Option<(u64, u64)> {
        let t = self.timing.as_mut()?;
        unsafe {
            let mut p: SwapchainTimingPropertiesEXT = new(ST_SWAPCHAIN_TIMING_PROPERTIES_EXT);
            let r = (t.fns.timing_properties)(self.gpu.device.handle(), self.swapchain, &mut p, std::ptr::null_mut());
            if r == vk::Result::SUCCESS && p.refresh_duration > 0 {
                t.refresh = Some((p.refresh_duration, p.refresh_interval));
            }
        }
        t.refresh
    }

    /// **Before the drawer draws again**: the previous copy out of its image has finished.
    pub fn ready(&mut self) -> Result<(), Refusal> {
        if self.submitted {
            unsafe {
                self.gpu
                    .device
                    .wait_for_fences(&[self.fence], true, WAIT_NS)
                    .map_err(|e| vk_refusal("waiting for the last copy", e))?;
            }
            self.submitted = false;
        }
        Ok(())
    }

    /// **The drawer's last draw presented**: the next image taken, the draw copied into it, and the
    /// image presented as `present_id` (above 0), for `target_monotonic_ns` where present timing
    /// paces it (the image is not shown before then). Makes nothing on the heap.
    pub fn present(&mut self, present_id: u64, target_monotonic_ns: Option<u64>) -> Result<(), Refusal> {
        unsafe {
            let d = &self.gpu.device;
            let (image, _) = self
                .swapchain_d
                .acquire_next_image(self.swapchain, WAIT_NS, self.acquired, vk::Fence::null())
                .map_err(|e| vk_refusal("the next image", e))?;
            d.reset_fences(&[self.fence]).map_err(|e| vk_refusal("the copy's fence", e))?;
            let (wait, stage) = ([self.acquired], [vk::PipelineStageFlags::TRANSFER]);
            let (cmds, done) = ([self.copies[image as usize]], [self.rendered[image as usize]]);
            let submit = vk::SubmitInfo::default().wait_semaphores(&wait).wait_dst_stage_mask(&stage).command_buffers(&cmds).signal_semaphores(&done);
            d.queue_submit(self.gpu.queue, &[submit], self.fence).map_err(|e| vk_refusal("the copy", e))?;
            self.submitted = true;

            let ids = [present_id];
            let mut id2: PresentId2KHR = new(ST_PRESENT_ID_2_KHR);
            (id2.swapchain_count, id2.p_present_ids) = (1, ids.as_ptr());
            let mut ti: PresentTimingInfoEXT = new(ST_PRESENT_TIMING_INFO_EXT);
            let mut tis: PresentTimingsInfoEXT = new(ST_PRESENT_TIMINGS_INFO_EXT);
            let (scs, images) = ([self.swapchain], [image]);
            let mut pi = vk::PresentInfoKHR::default().wait_semaphores(&done).swapchains(&scs).image_indices(&images);
            if let Some(t) = &self.timing {
                ti.time_domain_id = t.domain_id;
                ti.present_stage_queries = t.stages;
                if let (Some(at), true) = (target_monotonic_ns, t.calibrated) {
                    // An absolute time (flags 0), in the swapchain's own domain.
                    ti.target_time = (at as i64 - t.offset_ns).max(1) as u64;
                    if t.domain == TIME_DOMAIN_PRESENT_STAGE_LOCAL_EXT {
                        ti.target_time_domain_present_stage = t.stages;
                    }
                }
                (tis.swapchain_count, tis.p_timing_infos) = (1, &ti);
                tis.p_next = &id2 as *const _ as *const c_void;
                pi.p_next = &tis as *const _ as *const c_void;
            }
            match self.swapchain_d.queue_present(self.gpu.queue, &pi) {
                Ok(_) => {
                    self.presents += 1;
                    Ok(())
                }
                Err(e) if e.as_raw() == ERROR_PRESENT_TIMING_QUEUE_FULL_EXT => {
                    Err(Refusal("the driver's queue of timing results is full: they were not read".into()))
                }
                Err(e) => Err(vk_refusal("the present", e)),
            }
        }
    }

    /// **The timing results the driver has, each handed to `each`** (its present id and first pixel
    /// out on CLOCK_MONOTONIC), read into the buffers made at the start. Results without a first
    /// pixel time, or not yet complete, are left for a later call.
    pub fn drain(&mut self, mut each: impl FnMut(FirstPixel)) -> Result<(), Refusal> {
        let Some(t) = self.timing.as_mut() else { return Ok(()) };
        unsafe {
            let mut info: PastPresentationTimingInfoEXT = new(ST_PAST_PRESENTATION_TIMING_INFO_EXT);
            info.swapchain = self.swapchain;
            loop {
                for (k, b) in t.buf.iter_mut().enumerate() {
                    *b = new(ST_PAST_PRESENTATION_TIMING_EXT);
                    (b.present_stage_count, b.p_present_stages) = (1, t.stage_buf.as_mut_ptr().add(k));
                }
                let mut props: PastPresentationTimingPropertiesEXT = new(ST_PAST_PRESENTATION_TIMING_PROPERTIES_EXT);
                (props.presentation_timing_count, props.p_presentation_timings) = (BATCH as u32, t.buf.as_mut_ptr());
                let r = (t.fns.past)(self.gpu.device.handle(), &info, &mut props);
                if r != vk::Result::SUCCESS && r != vk::Result::INCOMPLETE {
                    return Err(vk_refusal("the timing results", r));
                }
                for (k, b) in t.buf.iter().take(props.presentation_timing_count as usize).enumerate() {
                    let st = t.stage_buf[k];
                    if b.report_complete == 0 || b.present_stage_count == 0 || st.stage != PRESENT_STAGE_IMAGE_FIRST_PIXEL_OUT_BIT_EXT || st.time == 0 {
                        continue;
                    }
                    let mono = if b.time_domain.as_raw() == 1 {
                        st.time
                    } else if t.calibrated && b.time_domain.as_raw() == t.domain && b.time_domain_id == t.domain_id {
                        (st.time as i64 + t.offset_ns) as u64
                    } else {
                        continue;
                    };
                    each(FirstPixel { present_id: b.present_id, monotonic_ns: mono });
                }
                if r == vk::Result::SUCCESS {
                    return Ok(());
                }
            }
        }
    }

    /// **The vblank counter's next step** (`VK_EXT_display_control`): waits for the driver's fence
    /// at the next first pixel out, then reads the count of vblanks. Pacing by the counter only, and
    /// only once an image was presented (refused before: [`Presenter::presents`]); `direct` presents
    /// its black frames first (`wlx-display`'s `VblankWarmUp`).
    pub fn wait_vblank(&mut self) -> Result<u64, Refusal> {
        if !self.wait_vblank_fence(WAIT_NS)? {
            return Err(vk_refusal("waiting for a vblank", vk::Result::TIMEOUT));
        }
        self.vblank_count()
    }

    /// **The driver's fence for the next first pixel out** (`vkRegisterDisplayEventEXT`,
    /// `FIRST_PIXEL_OUT`), registered on this presenter's output and waited for up to `timeout_ns`:
    /// whether it signaled. Refused before any image was presented: the output may not refresh
    /// before its first present (build E's sitting of 2026-11-24: both `--no-present-timing` runs
    /// waited here before presenting anything, and timed out).
    pub fn wait_vblank_fence(&mut self, timeout_ns: u64) -> Result<bool, Refusal> {
        let Some(c) = self.control.as_ref() else {
            return Err(Refusal("the vblank counter is not on: VK_EXT_display_control is not paced by".into()));
        };
        if self.presents == 0 {
            return Err(Refusal(
                "a vblank was waited for before any image was presented: the output may not refresh, and its counter \
                 is not active, until the first present"
                    .into(),
            ));
        }
        unsafe {
            let d = &self.gpu.device;
            let info = vk::DisplayEventInfoEXT::default().display_event(vk::DisplayEventTypeEXT::FIRST_PIXEL_OUT);
            let mut fence = vk::Fence::null();
            let r = (c.fp().register_display_event_ext)(d.handle(), self.display, &info, std::ptr::null(), &mut fence);
            if r != vk::Result::SUCCESS {
                return Err(vk_refusal("a vblank's fence", r));
            }
            let waited = d.wait_for_fences(&[fence], true, timeout_ns);
            d.destroy_fence(fence, None);
            match waited {
                Ok(()) => Ok(true),
                Err(vk::Result::TIMEOUT) => Ok(false),
                Err(e) => Err(vk_refusal("waiting for a vblank", e)),
            }
        }
    }

    /// **The count of vblanks** (`vkGetSwapchainCounterEXT`, `VBLANK`); refused before any image
    /// was presented, when the counter is not yet active.
    pub fn vblank_count(&mut self) -> Result<u64, Refusal> {
        let Some(c) = self.control.as_ref() else {
            return Err(Refusal("the vblank counter is not on: VK_EXT_display_control is not paced by".into()));
        };
        if self.presents == 0 {
            return Err(Refusal("the vblank counter was read before any image was presented: it is not active until then".into()));
        }
        let mut count = 0u64;
        let r = unsafe { (c.fp().get_swapchain_counter_ext)(self.gpu.device.handle(), self.swapchain, vk::SurfaceCounterFlagsEXT::VBLANK, &mut count) };
        if r != vk::Result::SUCCESS {
            return Err(vk_refusal("the vblank counter", r));
        }
        Ok(count)
    }
}

// ---------------------------------------------------------------------------------------------
// `list`
// ---------------------------------------------------------------------------------------------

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

fn json_list<T>(items: impl IntoIterator<Item = T>, f: impl Fn(T) -> String) -> String {
    format!("[{}]", items.into_iter().map(f).collect::<Vec<_>>().join(", "))
}

/// **Every output of every GPU, its modes and what a surface on it offers, as one JSON object**
/// (`wlx-display list --json`): read without taking any output. For each output, a display-plane
/// surface is made on the mode `direct` takes by default (native pixels, fastest refresh), asked
/// for its formats, present timing, present ids and vblank counter, and destroyed.
/// The text form (`list` without `--json`) is one line per GPU and per output, the same facts in
/// short.
pub fn list(json: bool) -> Result<String, Refusal> {
    let mut text = Vec::new();
    let mut vk = Vk::new(API, &DIRECT_INSTANCE, &DIRECT_REQUIRED)?;
    let all = outputs(&vk)?;
    let mut gpus = Vec::new();
    for (gpu, list) in &all {
        let info = vk.info(*gpu);
        let o = offers(&vk, *gpu);
        text.push(format!(
            "{} ({}): present timing {} (absolute time {}), present id2 {}, display control {}, {} output(s)",
            info.name,
            info.kind,
            o.present_timing && o.feature_present_timing,
            o.feature_present_at_absolute_time,
            o.present_id2 && o.feature_present_id2,
            o.display_control,
            list.len()
        ));
        let mut outs = Vec::new();
        for out in list {
            let mode = choose_mode(out, None).map_err(Refusal)?;
            let surface = display_surface(&mut vk, out, &mode);
            let probed = match surface {
                Err(Refusal(s)) => format!("{{\"refused\": {}}}", json_string(&s)),
                Ok(surface) => {
                    let facts = surface_facts(&vk, *gpu, surface, &o);
                    vk.destroy_surface(surface);
                    match facts {
                        Err(Refusal(s)) => format!("{{\"refused\": {}}}", json_string(&s)),
                        Ok(f) => {
                            let chosen = choose_format(&f.formats);
                            text.push(format!(
                                "  {}: {} modes; at {}x{}@{} mHz: {} formats ({} 10-bit), presented in {}; present timing {} (stages {}), vblank counter {}",
                                out.name,
                                out.modes.len(),
                                mode.width,
                                mode.height,
                                mode.refresh_mhz,
                                f.formats.len(),
                                f.formats.iter().filter(|(fm, _)| ten_bit(*fm)).count(),
                                chosen.map_or("none".into(), |c| c.name()),
                                f.present_timing,
                                stage_names(f.present_stages).join(" "),
                                f.vblank_counter
                            ));
                            format!(
                                "{{\"formats\": {}, \"ten_bit\": {}, \"chosen_format\": {}, \"drawer_format\": {}, \"transfer\": {}, \
                                 \"present_timing_supported\": {}, \"present_at_absolute_time_supported\": {}, \
                                 \"present_at_relative_time_supported\": {}, \"present_stages\": {}, \"present_id2_supported\": {}, \
                                 \"vblank_counter\": {}, \"present_modes\": {}, \"images\": [{}, {}], \"usage\": {}, \
                                 \"drawer_queue_presents\": {}}}",
                                json_list(&f.formats, |(fm, cs)| format!("{{\"format\": {}, \"color_space\": {}}}", json_string(&format!("{fm:?}")), json_string(&format!("{cs:?}")))),
                                json_list(f.formats.iter().filter(|(fm, _)| ten_bit(*fm)), |(fm, _)| json_string(&format!("{fm:?}"))),
                                chosen.map_or("null".into(), |c| json_string(&c.name())),
                                chosen.map_or("null".into(), |c| json_string(c.drawer.name())),
                                chosen.map_or("null".into(), |c| json_string(c.transfer.name())),
                                f.present_timing,
                                f.present_at_absolute_time,
                                f.present_at_relative_time,
                                json_list(stage_names(f.present_stages), json_string),
                                f.present_id2,
                                f.vblank_counter,
                                json_list(&f.present_modes, |m| json_string(&format!("{m:?}"))),
                                f.caps.min_image_count,
                                f.caps.max_image_count,
                                json_string(&format!("{:?}", f.caps.supported_usage_flags)),
                                f.family_presents,
                            )
                        }
                    }
                }
            };
            outs.push(format!(
                "{{\"name\": {}, \"physical_px\": [{}, {}], \"modes\": {}, \"probed_mode\": {{\"width\": {}, \"height\": {}, \"refresh_mhz\": {}}}, \"surface\": {probed}}}",
                json_string(&out.name),
                out.physical_px[0],
                out.physical_px[1],
                json_list(&out.modes, |m| format!("{{\"width\": {}, \"height\": {}, \"refresh_mhz\": {}}}", m.width, m.height, m.refresh_mhz)),
                mode.width,
                mode.height,
                mode.refresh_mhz,
            ));
        }
        gpus.push(format!(
            "{{\"name\": {}, \"type\": {}, \"vendor_id\": {}, \"device_id\": {}, \"api_version\": {}, \"driver_version\": {}, \
             \"extensions\": {{\"VK_KHR_swapchain\": {}, \"VK_EXT_present_timing\": {}, \"VK_KHR_present_id2\": {}, \
             \"VK_KHR_calibrated_timestamps\": {}, \"VK_EXT_display_control\": {}}}, \
             \"features\": {{\"presentTiming\": {}, \"presentAtAbsoluteTime\": {}, \"presentAtRelativeTime\": {}, \"presentId2\": {}}}, \
             \"outputs\": [{}]}}",
            json_string(&info.name),
            json_string(info.kind),
            info.vendor_id,
            info.device_id,
            json_string(&info.api_version),
            info.driver_version,
            o.swapchain,
            o.present_timing,
            o.present_id2,
            o.calibrated_timestamps,
            o.display_control,
            o.feature_present_timing,
            o.feature_present_at_absolute_time,
            o.feature_present_at_relative_time,
            o.feature_present_id2,
            outs.join(", "),
        ));
    }
    let inst = json_list(DIRECT_INSTANCE, |n| format!("{}: {}", json_string(&n.to_string_lossy()), vk.has(n)));
    let inst = format!("{{{}}}", &inst[1..inst.len() - 1]);
    if !json {
        text.push("nothing was taken".into());
        return Ok(text.join("\n"));
    }
    Ok(format!("{{\"taken\": false, \"instance_extensions\": {inst}, \"gpus\": [{}]}}", gpus.join(", ")))
}
