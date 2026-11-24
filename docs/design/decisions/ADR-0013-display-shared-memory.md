# ADR-0013: The display process and the rig service share one memory region

- Status: Accepted 2026-11-20. Its basis is the PI's approval of build E's design on 2026-11-20 ("1", with
  the 500 Hz stretch condition), which chose this hand-off (the design's §2 item 11, §4 approach A, §5.2);
  the details the design left to the builder (§8) are stated below as the builder's.
- Date: 2026-11-20
- Deciders: PI (the hand-off, approach A); build E's builder (the byte layout, the ring's length, the lock, the
  mode section)
- Amended 2026-11-21 (build E's Task 7): `SCHEMA` 2, the mode section
- Amended 2026-11-24 (build E's Task 8): a report's first-pixel-out time is written after the report, a few
  refreshes on, and 0 there means not yet known

## Context

The engine spec puts the animal's screen in its own program (§3.1: "a graphics-driver crash cannot take
the session with it; the background stays up while the rig service restarts; the process gets its own
real-time priority") and says "the rig service hands it each screen description through shared memory and
gets back what each refresh showed". It also says shared memory is a new transport that "go[es] through an
ADR (§22) before [its] build" (§3.1; §22's first line). ADR-0003 names three paths, eye samples over
OpenIris's UDP, neural features and control/telemetry over ZeroMQ with msgpack, and **no shared memory**:
this ADR adds the fourth.

The path's constraints, from build E's design (`docs/superpowers/specs/2026-11-20-build-e-display-design.md`):
- every frame, at the display's refresh, which the design refuses to cap ("nothing in the design may cap
  the rate": 120 Hz on the PI's desktop, 240 Hz on the rig, 500 Hz as the stretch);
- inside a trial the rig service may not allocate, log or do unbounded work per frame (CLAUDE.md's hot-path
  rule), so whatever it does per frame must be a few fixed-size writes;
- "a decision on frame N shows on frame N+1" (§2 item 6), so the rig service must learn when the display
  starts preparing a refresh, and the display must learn, per refresh, whether the frame it reads is new;
- the display reports per refresh what it showed, and its death must be seen (§5.2 items 4 and 5, §5.7).

## Decision

**One region, `/dev/shm/wlx-display`, mode 0600, owned by the rig user, created by the display process
and mapped by the rig service** (design §5.2). Linux only, as the rig is. All integers are little-endian;
every section starts on a 64-byte line; the region's size is rounded up to a 4096-byte page.

**The header** (256 bytes at offset 0) carries the magic `WLXDISP\0`, `SCHEMA` (2), its own length, the
region's size, the **instance** (below), the four parameters the layout is computed from (`slot_bytes`,
`max_items`, `ring_len`, `refresh_mhz`), the number of live fields per item, and the offset of every
section (the mode section's last, at byte 144, since `SCHEMA` 2). A client computes the layout from the parameters itself and **refuses a region whose header
disagrees** with it in any offset or in its size, whose magic or `SCHEMA` differs, or which is not the rig
user's alone.

The sections, in order:
0. **The mode section** (since `SCHEMA` 2; build E's Task 7), right after the header, 1344 bytes: **the
   output's mode as the display reports it** (design §5.6), which `display.Display.mode()` reads. A line of
   u64 numbers at fixed offsets -- the pixels' width (0) and height (8), the bits a channel (16), flags (24:
   bit 0 dithered, bit 1 present timing available, bit 2 the development window; any other bit refuses the
   region), variable refresh (32: 0 off, 1 on, 2 not known) -- then five texts of 256 bytes each, at 64, in
   the order the surface format, the card's output table, the GPU, its driver, the panel's identity: each its
   length in bytes (u64) and up to 248 bytes of UTF-8, the panel's length 0 when none is reported. A text
   longer is refused, never cut, and an empty one (the panel's aside) is refused. **The refresh is the
   header's `refresh_mhz`**, which the ring is sized from, so the two cannot disagree. **The display writes
   it once, before the rename** (below), so every region a client can map carries the mode it was made for;
   a mode that changes is a new region. A client reads it at attach and refuses one this build did not
   write, with the sentence. The headless loop writes what it knows of itself (its image's pixels and
   format, the paced rate, variable refresh off, no present timing, no panel, the table unchecked, not the
   development window, its GPU); `direct` and `window` write the output's (Task 8). A test peer that plays
   the display writes `shm.PEER_MODE` (`wlx_shm::Mode::unreported`): nothing reported.
1. **The client line**: the process id of the rig service holding the region (below).
2. **Two layout slots.** Each is a 64-byte head (a 64-bit generation, the data's length) and `slot_bytes`
   of data, one `Screen`'s layout as msgpack. Generation *g* lives in slot `(g − 1) mod 2`, so generations
   1, 2, 3 alternate between the slots and the writer always fills the one the reader is not showing. The
   writer zeroes that slot's generation, fills its data and length, then **release-stores** the new
   generation; the reader **acquires** both generations and takes the larger. A reader that decodes a
   slot in place checks its generation again afterwards; a slot being filled reads as generation 0, so a
   write without a publish is never read as new. A layout too large for its slot is refused with its size
   and the slot's (`TooLarge`).
3. **The frame block, a seqlock.** A 64-byte head (the sequence, the frame number, the generation it
   refers to, whether the rig service is streaming) and `max_items` × 7 f64 live numbers, item by item, in
   the order `at_left_x, at_left_y, at_right_x, at_right_y, orientation, opacity, phase`: the `screen.Item`
   fields that change frame to frame (`at_left`, `at_right`, `orientation`, `opacity`) and a
   `ResolvedGrating`'s `phase`. The writer makes the sequence odd, writes, and makes it even; the reader
   copies between two reads of the sequence and discards a copy whose sequences differ or are odd (torn),
   retrying a bounded number of times. Its size is fixed by `max_items`, so it is preallocated on both
   sides and nothing is built per frame.
4. **The tick.** A 32-bit futex word and a 64-bit refresh count. At each refresh it starts preparing, the
   display stores the count, then the word, then wakes every waiter (`FUTEX_WAKE`); the rig service waits
   on the word (`FUTEX_WAIT`, with a timeout) and reads the count.
5. **The heartbeat**: the display's CLOCK_MONOTONIC nanoseconds, stored each refresh before its tick is posted, so a
   waiter woken by the tick reads that refresh's heartbeat.
6. **The report ring.** A count of reports written, then `ring_len` 64-byte entries: the entry's own
   sequence, then the refresh count, the tick, the frame number shown, the generation shown, the
   first-pixel-out time (CLOCK_MONOTONIC, from `VK_EXT_present_timing`), the GPU's time, and flags
   (`LATE`, `NO_TIMING`, the flip and task patches' states, `IDLE` when the rig service was not streaming,
   `QUIET` when it had gone quiet, and `REFUSED` when the layout of the generation it names was refused and
   the refresh drawn black: added 2026-11-24, build E's whole-build review, I1; a new bit in an existing
   word, which a reader of an older build ignores, so `SCHEMA` stays 2). Each entry is written fields first and its sequence last; the reader
   keeps an entry only if its sequence reads the same before and after the copy. A reader that fell more
   than `ring_len` behind counts what it lost rather than reading overwritten entries as old ones.
   **`ring_len` is sized from the refresh rate to hold 4 seconds** (`ring_len_for`, the builder's choice):
   the rig service reads it between frames, and 4 s leaves room for a between-trials pause it has not yet
   measured. 480 entries at 120 Hz, 960 at 240, 2000 at 500.
   **The newest report also tells the rig service whether the frame it wrote was taken** (build E's Task 6,
   `display.Display.wait`): after each tick it reads the newest report's frame, and one other than the frame
   it wrote says the write missed that refresh's deadline (the refresh repeated the one before, `LATE`), so
   it waits for the next tick before writing again, never overwriting a frame not yet read; **a frame still
   not taken `CATCH_UP` (3) ticks past the first is counted** (`Display.missed`, telemetry's `missed_*`), and
   **a newest report flagged `REFUSED` for the generation written faults the trial** (`display.Refused`;
   the display alive, the session not paused), both added 2026-11-24 (the whole-build review, I1). That relies on
   the display pushing the report of the content it read at refresh *r*'s deadline before it posts tick
   *r* + 1, as the headless loop does (`display/wlx-display/src/paced.rs`); `direct` keeps that order (Task 8).
   **A report's first-pixel-out time arrives a few refreshes after the report** (build E's Task 8). The
   report has to be pushed before the next tick, so `direct` pushes it as its frame is presented, with the
   time 0; the driver reports when that frame's first pixel went out (`IMAGE_FIRST_PIXEL_OUT`) only some
   refreshes later, and `direct` then writes the time into the entry already in the ring
   (`Region::set_first_pixel`: one aligned 8-byte store, seen whole or not at all, the entry's sequence left
   as it is; nothing written once the ring has moved past it). So **a reader at a trial's end may read 0 for
   the last few refreshes** of that trial, and a report it has read is not read again. **0 is never a time**:
   it means not yet known (or never, with `NO_TIMING`), and the Python side treats it so
   (`shm.ReportBuffer.first_pixel_known`). No word's layout or meaning changed, so `SCHEMA` stays 2. How many
   refreshes late the times arrive on wh-dws0 is not yet measured (UNVERIFIED; the first on-screen run,
   Task 8's Step 5).

**The Python writer relies on x86-64's store order** (the plan's Call 1). Python has no atomics; on
x86-64 (total store order) aligned 8-byte stores made through a `memoryview` are seen by another core in
program order. `wl_xcon/shm.py` makes **every word the protocol orders** (a frame block's sequence and
head, a slot's generation and length) one aligned 8-byte store through a `memoryview`
cast. **The bulk copies are not word stores** (amended 2026-11-24, build E's whole-build review, M5): a
layout's bytes into its slot and a frame's live numbers into the block are each one `memoryview`
assignment, a `memcpy`, which glibc may do with vector stores or a fast string store (`rep movsb`), whose
stores within the one copy may complete out of order. The protocol holds because each copy sits between
discrete 8-byte stores of the sequence or generation, which a reader checks before and after: Intel's
pattern for fast string stores, a discrete semaphore written after the string operation (Intel SDM Vol. 3,
"Fast-String Operation and Out-of-Order Stores"; cited from the review, UNVERIFIED against the current
manual). The writer **refuses to open a region on any other platform or architecture** (`Unsupported`,
with the sentence). The rig and wh-dws0 are x86-64.
The Rust side uses `Acquire`/`Release` atomics for every word the protocol orders, so its side holds on any
architecture.

**One client at a time.** The rig service takes an exclusive, non-blocking `flock` on the region when it
maps it, and writes its process id into the client line. A second rig service, or a demo, is refused with a
sentence naming the process that holds it (Review Focus 3); the first is untouched. The kernel releases the
lock when its holder exits, however it exits, so a crashed rig service never locks the screen.

**Crash and restart.** The display makes the region under a temporary name and renames it into place, so a
client never maps a half-written one. Each region it makes has a new **instance** (64 bits, never the
previous region's), so a client can tell a restarted display from a live one: when the display restarts, the
path names a new region while the client's old mapping still reads the old instance. The client then maps
the new region, publishes the run's setup and the current layout before the next frame it writes, and never
writes into the old one (the plan's Review Focus 1; built in build E's Task 6). The old region's memory
lives until its last mapping is closed. A display that dies without restarting stops its heartbeat, which
the rig service reads as the display's death (design §5.7; build E's Task 9). If the rig service dies, the
display keeps the region and goes on refreshing; what it shows when the rig service goes quiet is the
background (spec §3.1): while streaming, each refresh with no new frame repeats the last, `LATE`, for a quarter
second, then the background alone, `QUIET`; once the display's check of the client's process (about once a second)
finds it gone, black with no patches (DISP-34; `display/wlx-display/src/refresh.rs`).

**Versioning** is by `SCHEMA` and the header's offsets: any change to the layout of a section, or to what a
word means, raises `SCHEMA`, and a client refuses a region of another `SCHEMA` with both numbers in its
sentence. `SCHEMA` 1 (build E's Tasks 1-6) had no mode section, so its header carried the refresh alone; a
`SCHEMA` 2 client refuses a `SCHEMA` 1 region ("the display region ... is of schema 1, and this rig service
reads schema 2: the display and the rig service are from different builds"). The display process and the rig service are built from one repository, so a mismatch means one of
them is stale on a rig, which is worth stopping for.

## Alternatives considered

- **The whole screen every frame** (design §4 B): `screen.to_wire`'s msgpack, demo mode's form, at every
  refresh. Lost because it encodes and decodes the whole screen 240 or 500 times a second, against the
  hot-path rule; it stays the console's path for pictures, not the animal's screen.
- **A fixed binary form for everything** (design §4 C): every item in fixed slots rewritten in place.
  Lost because it is a second rigid definition of a `Screen` to keep in step with `screen.py`; only the
  numbers that change per frame are fixed-form here, and the rest is the existing wire form.
- **A Unix socket, or ZeroMQ (ADR-0003), per frame.** Lost on the hot path: each frame would be a send and
  a receive in each direction, a copy through the kernel and a wake-up of the other process at the deadline,
  and the display could not read the latest frame without draining a queue, where a seqlock lets it read
  the latest frame and nothing else. ZeroMQ remains the control and telemetry path (ADR-0003).
- **A pipe or `eventfd` for the tick.** A file descriptor to hand from one process to the other when either
  restarts; the futex lives in the region both already map.

## Consequences

- The hand-off is Linux-only and its Python writer x86-64 only. Its tests run on Linux under
  `WLX_REQUIRE_DISPLAY` (CI's Linux runners, and wh-dws0) and are deselected on macOS, counted and said.
- Every per-frame buffer, the report ring included, is sized from the region's parameters, so no rate is
  built in.
- `wl_xcon/shm.py` (the rig's side) and `display/shm/` (`wlx_shm`, the display's) are two implementations
  of one layout; `tests/test_display_region.py` holds them to each other through the test peer
  `display/peer/` (`wlx-peer`), in both directions.
- A layout larger than its slot is refused, never truncated; the slot's size is a parameter of the region.
- One new Rust crate, `libc`, for `mmap`, `rename` and the futex (ADR-0004's inventory); the client lock is the Python side's (`fcntl.flock`).
