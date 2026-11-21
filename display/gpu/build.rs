//! Compiles the drawer's shader (`shaders/draw.wgsl`) to SPIR-V with naga at build time, with
//! `src/layout.rs`'s word offsets and kind numbers written above it as WGSL constants, so the host
//! and the shader read one definition. A shader naga refuses fails the build with naga's sentence.

#[allow(dead_code)]
mod layout {
    include!("src/layout.rs");
}

use std::path::PathBuf;

fn main() {
    println!("cargo::rerun-if-changed=shaders/draw.wgsl");
    println!("cargo::rerun-if-changed=src/layout.rs");
    let body = std::fs::read_to_string("shaders/draw.wgsl").expect("shaders/draw.wgsl");
    let mut source = String::from("// Written by build.rs from src/layout.rs: the buffer's words and the kinds.\n");
    for (name, value) in layout::ALL {
        source.push_str(&format!("const {name}: u32 = {value}u;\n"));
    }
    source.push_str(&body);
    let module = naga::front::wgsl::parse_str(&source).unwrap_or_else(|e| panic!("{}", e.emit_to_string(&source)));
    let info = naga::valid::Validator::new(naga::valid::ValidationFlags::all(), naga::valid::Capabilities::empty())
        .validate(&module)
        .unwrap_or_else(|e| panic!("{}", e.emit_to_string(&source)));
    let pipeline = naga::back::spv::PipelineOptions { shader_stage: naga::ShaderStage::Compute, entry_point: "main".into() };
    let words = naga::back::spv::write_vec(&module, &info, &naga::back::spv::Options::default(), Some(&pipeline))
        .unwrap_or_else(|e| panic!("SPIR-V: {e}"));
    let out = PathBuf::from(std::env::var("OUT_DIR").expect("OUT_DIR"));
    std::fs::write(out.join("draw.wgsl"), &source).expect("draw.wgsl");
    let bytes: Vec<u8> = words.iter().flat_map(|w| w.to_le_bytes()).collect();
    std::fs::write(out.join("draw.spv"), bytes).expect("draw.spv");
}
