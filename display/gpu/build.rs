//! Compiles the drawer's shader (`shaders/draw.wgsl`) to SPIR-V with naga at build time, once per
//! output format, with `src/layout.rs`'s word offsets, kind numbers and dither pattern written above
//! it as WGSL constants, so the host and the shader read one definition. A shader naga refuses fails
//! the build with naga's sentence.
//!
//! - `draw10.spv` writes the 10-bit storage image direct mode presents (`rgb10a2unorm`); its levels
//!   become codes in the GPU's own conversion.
//! - `draw8.spv` writes an 8-bit `bgra8unorm` storage image, each channel dithered to its code by
//!   `DITHER` in the shader (`DITHERED`), and stored as that code over 255 exactly.

#[allow(dead_code)]
mod layout {
    include!("src/layout.rs");
}

use std::path::PathBuf;

fn compile(body: &str, storage: &str, dithered: bool, out: &PathBuf, name: &str) {
    let mut source = String::from("// Written by build.rs from src/layout.rs: the buffer's words and the kinds.\n");
    for (name, value) in layout::ALL {
        source.push_str(&format!("const {name}: u32 = {value}u;\n"));
    }
    let flat: Vec<String> = layout::DITHER.iter().flatten().map(|v| format!("{v}u")).collect();
    source.push_str(&format!("const DITHER: array<u32, 16> = array<u32, 16>({});\n", flat.join(", ")));
    source.push_str(&format!("const DITHERED: bool = {dithered};\n"));
    source.push_str(&format!("@group(0) @binding(1) var out: texture_storage_2d<{storage}, write>;\n"));
    source.push_str(body);
    let module = naga::front::wgsl::parse_str(&source).unwrap_or_else(|e| panic!("{}", e.emit_to_string(&source)));
    let info = naga::valid::Validator::new(naga::valid::ValidationFlags::all(), naga::valid::Capabilities::empty())
        .validate(&module)
        .unwrap_or_else(|e| panic!("{}", e.emit_to_string(&source)));
    let pipeline = naga::back::spv::PipelineOptions { shader_stage: naga::ShaderStage::Compute, entry_point: "main".into() };
    let words = naga::back::spv::write_vec(&module, &info, &naga::back::spv::Options::default(), Some(&pipeline))
        .unwrap_or_else(|e| panic!("SPIR-V: {e}"));
    std::fs::write(out.join(format!("{name}.wgsl")), &source).expect("the shader's source");
    let bytes: Vec<u8> = words.iter().flat_map(|w| w.to_le_bytes()).collect();
    std::fs::write(out.join(format!("{name}.spv")), bytes).expect("the shader's SPIR-V");
}

fn main() {
    println!("cargo::rerun-if-changed=shaders/draw.wgsl");
    println!("cargo::rerun-if-changed=src/layout.rs");
    let body = std::fs::read_to_string("shaders/draw.wgsl").expect("shaders/draw.wgsl");
    let out = PathBuf::from(std::env::var("OUT_DIR").expect("OUT_DIR"));
    compile(&body, "rgb10a2unorm", false, &out, "draw10");
    compile(&body, "bgra8unorm", true, &out, "draw8");
}
