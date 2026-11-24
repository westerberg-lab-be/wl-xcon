//! **The display's drawer** (build E; design §5.4): `wl_xcon/exact.py`'s model evaluated per pixel
//! by a Vulkan compute shader (`shaders/draw.wgsl`), then the panel's output step: the primaries'
//! weights clipped as `exact.output_levels` clips them, and each channel's measured transfer read
//! backwards from the calibration's own table. **The GPU is held to `exact`, never the reverse**:
//! `tests/test_display_match.py` compares its codes with `exact.codes` within one 10-bit level.
//!
//! - [`pack`]: a decoded scene as the shader's one buffer (`layout`), what is computed once per
//!   item in f64 on the host, each item's bounds per viewport (`demoscreen._box`'s), outside
//!   which the shader skips it, and the tiles' lists of the items their pixels can show ([`tiles`]),
//!   so an item costs nothing outside its bounds. [`Packer`] is that buffer made once and rewritten
//!   in place, a layout at a time and a frame at a time, making nothing on the heap per frame (the
//!   refresh loop's, build E's Task 5); [`pack`] is one scene's, for one draw.
//! - [`Gpu`]: the device and the pipeline, and one off-screen draw read back: into the 10-bit image
//!   direct mode presents, or, where an output offers no 10-bit format, into an 8-bit one dithered
//!   by `layout::DITHER` (`exact.dither`'s pattern), its draw timed by the GPU's own timestamps where
//!   the device has them. [`Target`] is what a draw writes into, made once (the drawer's buffer,
//!   the image, the read-back buffer, the command buffers), so that a refresh only writes the words
//!   and submits.

pub mod ffi;
pub mod layout;
mod layout_check;
pub mod output;
mod pack;
mod vulkan;

#[cfg(test)]
mod tests;

pub use pack::{BOX_MARGIN_PX, Packed, Packer, Patches, Shown, black, bounds, circle_extent_deg, frame_of, pack, phase0, reach_deg, tiles};
pub use vulkan::{DeviceInfo, Drawn, Extras, Format, Gpu, Target, Vk, codes_of};

use std::fmt;

/// Why a scene is not drawn: one sentence.
#[derive(Debug, Clone, PartialEq)]
pub struct Refusal(pub String);

impl fmt::Display for Refusal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for Refusal {}
