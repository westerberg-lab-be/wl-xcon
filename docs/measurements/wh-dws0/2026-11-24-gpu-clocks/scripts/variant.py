"""Apply investigation variants to a scratch copy of display/ (never the worktree). usage: variant.py DISPLAY_DIR v1,v2,..."""
import sys
from pathlib import Path
d = Path(sys.argv[1]); vs = [v for v in sys.argv[2].split(",") if v]
def sub(path, old, new):
    p = d / path; s = p.read_text()
    assert s.count(old) == 1, (path, old)
    p.write_text(s.replace(old, new))
for v in vs:
    if v == "devlocal":  # the drawer's scene buffer in device-local host-visible memory (type 4) where there is one
        sub("gpu/src/vulkan.rs", "gpu.memory_type(need.memory_type_bits, &[host])",
            "gpu.memory_type(need.memory_type_bits, &[vk::MemoryPropertyFlags::DEVICE_LOCAL | host, host])")
    elif v == "noitems":  # no item drawn: background, patches and the output step only
        sub("gpu/shaders/draw.wgsl", "for (var e = 0u; e < wu(tile + 1u); e++) {", "for (var e = 0u; e < 0u * wu(tile + 1u); e++) {")
    elif v == "nolut":  # no inverse transfer: the clipped mean written as the level
        sub("gpu/shaders/draw.wgsl", "emit(at, output_levels(sum / 16.0));", "emit(at, clamp(sum / 16.0, vec3<f32>(0.0), vec3<f32>(1.0)));")
    elif v == "floor":  # every pixel one constant store: the dispatch and the image write alone
        sub("gpu/shaders/draw.wgsl", "    let at = vec2<i32>(i32(id.x), i32(id.y));\n",
            "    let at = vec2<i32>(i32(id.x), i32(id.y));\n    if (wu(H_PANEL_W) > 0u) { textureStore(out, at, vec4<f32>(0.5, 0.5, 0.5, 1.0)); return; }\n")
    elif v == "bgonly":  # past the patches and the viewport: the background's levels, no canvas, no items
        sub("gpu/shaders/draw.wgsl", "    let background = wv3(v + V_BACKGROUND);\n",
            "    let background = wv3(v + V_BACKGROUND);\n    if (wu(H_PANEL_W) > 0u) { emit(at, output_levels(background)); return; }\n")
    elif v == "bgonly-nolut":  # as bgonly, the background written as its own level
        sub("gpu/shaders/draw.wgsl", "    let background = wv3(v + V_BACKGROUND);\n",
            "    let background = wv3(v + V_BACKGROUND);\n    if (wu(H_PANEL_W) > 0u) { emit(at, clamp(background, vec3<f32>(0.0), vec3<f32>(1.0))); return; }\n")
    elif v == "fastpath":  # a tile no item can touch: the background's levels, without the 16-sample canvas
        sub("gpu/shaders/draw.wgsl", "    let list = wu(tile);\n",
            "    let list = wu(tile);\n    if (wu(tile + 1u) == 0u) { emit(at, output_levels(background)); return; }\n")
    elif v == "fastpath-nolut":  # as fastpath, the background written as its own level (a stand-in for levels the host computed once)
        sub("gpu/shaders/draw.wgsl", "    let list = wu(tile);\n",
            "    let list = wu(tile);\n    if (wu(tile + 1u) == 0u) { emit(at, clamp(background, vec3<f32>(0.0), vec3<f32>(1.0))); return; }\n")
    elif v in ("early", "early-nolut"):  # a tile no item can touch: done before the canvas is made
        level = "output_levels(background)" if v == "early" else "clamp(background, vec3<f32>(0.0), vec3<f32>(1.0))"
        sub("gpu/shaders/draw.wgsl", "    let background = wv3(v + V_BACKGROUND);\n",
            "    let background = wv3(v + V_BACKGROUND);\n"
            "    let tile_e = wu(H_TILE0) + 2u * ((id.y / TILE_PX) * wu(H_TILES_X) + id.x / TILE_PX);\n"
            f"    if (wu(tile_e + 1u) == 0u) {{ emit(at, {level}); return; }}\n")
    else:
        raise SystemExit(f"unknown variant {v}")
print("applied", vs)
