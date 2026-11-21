//! **The display's drawer** (build E; design §5.4): `wl_xcon/exact.py`'s model evaluated per pixel
//! by a Vulkan compute shader (`shaders/draw.wgsl`), then the panel's output step: the primaries'
//! weights clipped as `exact.output_levels` clips them, and each channel's measured transfer read
//! backwards from the calibration's own table. **The GPU is held to `exact`, never the reverse**:
//! `tests/test_display_match.py` compares its codes with `exact.codes` within one 10-bit level.
//!
//! - [`pack`]: a decoded scene as the shader's one buffer (`layout`), what is computed once per
//!   item in f64 on the host, and each item's bounds per viewport (`demoscreen._box`'s), outside
//!   which the shader skips it.
//! - [`Gpu`]: the device and the pipeline, and one off-screen draw into a 10-bit image read back.

pub mod layout;
mod pack;
mod vulkan;

#[cfg(test)]
mod tests;

pub use pack::{BOX_MARGIN_PX, Packed, Patches, bounds, circle_extent_deg, frame_of, pack, phase0, reach_deg};
pub use vulkan::{DeviceInfo, FORMAT_NAME, Gpu, codes_of};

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
