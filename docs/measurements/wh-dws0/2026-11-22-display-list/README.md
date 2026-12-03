# `wlx-display list` on wh-dws0 (2026-11-22)

What the display program found on wh-dws0's GPUs and outputs, **without taking any output**: every
output, its modes (refresh in millihertz), what a display-plane surface on it offers (formats, the
format the program would choose, present stages, present timing, the vblank counter, present modes,
image counts), and each GPU's present-timing and display-control extensions and features. Build E's
Task 8 (`tests/test_display_ffi.py::test_list_reports_outputs_modes_and_formats` holds the host to this
file each time the display tests run there).

## The command

Run over SSH by the builder, 2026-11-22 11:00:03 EST, with the PI logged out (the plasmalogin greeter
active on seat0, tty1), from the Task 8 build of this repository (`cargo build --release --locked` in
`~/wl-build-e/wl-xcon/display`):

```
~/wl-build-e/wl-xcon/display/target/release/wlx-display list --json > list.json
```

sha256 of `list.json`: `0d7c4613463b7a1a741b9d6c047b89e35983336e4d121d815073e6ff91802477`.

## What it says

- Three GPUs: the NVIDIA GeForce RTX 4080 SUPER (Vulkan 1.4.351), the CPU's integrated AMD GPU (RADV),
  and llvmpipe. Only the NVIDIA has an output.
- The output: **Samsung Odyssey G8 (DP-0)**, 3840 × 2160 native, 23 modes, among them 3840 × 2160 at
  120000, 119880, 60000, 59940 and 29970 mHz.
- A surface on it at 3840 × 2160 @ 120000 mHz offers six formats; the program chooses
  **A2B10G10R10_UNORM_PACK32** (SRGB_NONLINEAR), presented by a plain copy from the drawer's image (no
  blit, no dither).
- Present timing is supported there, at an absolute time (not a relative one), with the stages
  QUEUE_OPERATIONS_END and IMAGE_FIRST_PIXEL_OUT; present ids (`VK_KHR_present_id2`) and the vblank
  counter (`VK_EXT_display_control`) too. Present modes: FIFO, IMMEDIATE, FIFO_LATEST_READY (listed by
  its number, 1000361000) and the two shared ones. 2 to 8 images.
- `"taken": false`: making and querying a display-plane surface while the greeter held the output
  changed nothing, as in spike S (`../2026-10-07-vulkan-spike/`).

Nothing here is a timing measurement. The G8 is the PI's desktop monitor, not the rig's panel.
