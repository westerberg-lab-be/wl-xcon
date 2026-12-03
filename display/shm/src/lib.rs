//! `wlx_shm`: the display process's side of the shared-memory region (ADR-0013).
//!
//! The rig service (`wl_xcon/shm.py`) writes the layout on change and the live numbers every frame;
//! the display reads them, ticks, reports and beats. Both sides compute the same [`Layout`] from the
//! same [`Params`], and `tests/test_display_region.py` holds them to each other through `wlx-peer`.
//!
//! Every word the protocol orders is an atomic: `Release` on the writer's last store, `Acquire` on the
//! reader's first load, and fences around the seqlock's body. The Python writer has no atomics and
//! relies on x86-64's store order instead (ADR-0013); this side holds on any architecture.
//!
//! **The mode section** (SCHEMA 2; build E's Task 7) carries the output's mode as the display
//! reports it ([`Mode`]): written once, before the region is renamed into place, so every region a
//! client can map carries its mode, and never written again.
//!
//! Linux is the target. Everything here builds on macOS too, for the unit tests, except the futex:
//! there [`Region::post_tick`] wakes no one and [`Region::wait_tick`] polls (`futex` below).

use std::ffi::CString;
use std::fmt;
use std::fs::{File, OpenOptions};
use std::io;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::os::unix::io::AsRawFd;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, AtomicU64, Ordering, fence};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

pub const MAGIC: [u8; 8] = *b"WLXDISP\0";
pub const SCHEMA: u32 = 2;
pub const PATH: &str = "/dev/shm/wlx-display";

/// Each item's live numbers, in order, f64 each: the `screen.Item` fields that change frame to frame
/// and a `ResolvedGrating`'s phase (ADR-0013). `wl_xcon/shm.py`'s `LIVE_FIELDS` is the same list.
pub const LIVE_FIELDS: [&str; 7] = [
    "at_left_x",
    "at_left_y",
    "at_right_x",
    "at_right_y",
    "orientation",
    "opacity",
    "phase",
];

pub const HEADER_BYTES: u64 = 256;
/// Every section starts on its own cache line.
pub const LINE: u64 = 64;
/// The region's size is a whole number of pages.
pub const PAGE: u64 = 4096;
/// One report: its sequence and seven numbers.
pub const REPORT_BYTES: u64 = 64;
/// The seconds of refreshes the report ring holds (`ring_len_for`; ADR-0013, the builder's choice).
pub const RING_SECONDS: u64 = 4;
/// How many times `read_frame` tries before it says `Torn`.
pub const READ_RETRIES: u32 = 64;
/// **The mode section's size** (ADR-0013, SCHEMA 2): a line of numbers, then five texts of
/// [`MODE_TEXT_STRIDE`] bytes each. Right after the header.
pub const MODE_BYTES: u64 = 64 + 5 * MODE_TEXT_STRIDE;
/// One text of the mode section: its length in bytes, a u64, then up to [`MODE_TEXT_BYTES`] of UTF-8.
pub const MODE_TEXT_STRIDE: u64 = 256;
/// The most bytes of UTF-8 a text of the mode section holds; a longer one is refused, never cut.
pub const MODE_TEXT_BYTES: u64 = MODE_TEXT_STRIDE - 8;

/// Byte offsets of the header's fields.
pub mod header {
    pub const MAGIC: usize = 0;
    pub const SCHEMA: usize = 8; // u32
    pub const HEADER_BYTES: usize = 12; // u32
    pub const REGION_BYTES: usize = 16;
    pub const INSTANCE: usize = 24;
    pub const SLOT_BYTES: usize = 32;
    pub const MAX_ITEMS: usize = 40;
    pub const LIVE_FIELDS: usize = 48;
    pub const RING_LEN: usize = 56;
    pub const REFRESH_MHZ: usize = 64;
    pub const CLIENT_OFFSET: usize = 72;
    pub const SLOT0_OFFSET: usize = 80;
    pub const SLOT1_OFFSET: usize = 88;
    pub const FRAME_OFFSET: usize = 96;
    pub const LIVE_OFFSET: usize = 104;
    pub const TICK_OFFSET: usize = 112;
    pub const HEARTBEAT_OFFSET: usize = 120;
    pub const REPORTS_OFFSET: usize = 128;
    pub const REPORT_ENTRIES_OFFSET: usize = 136;
    pub const MODE_OFFSET: usize = 144;
}

/// Byte offsets inside the mode section (`wl_xcon/shm.py` has the same). Each number is a u64; the
/// texts follow at [`mode::TEXTS`], each [`MODE_TEXT_STRIDE`] bytes, in [`mode::TEXT_ORDER`].
pub mod mode {
    pub const WIDTH_PX: u64 = 0;
    pub const HEIGHT_PX: u64 = 8;
    pub const BITS: u64 = 16;
    /// `DITHERED`, `PRESENT_TIMING` and `DEVELOPMENT` below; any other bit refuses the region.
    pub const FLAGS: u64 = 24;
    /// `VRR_OFF`, `VRR_ON` or `VRR_UNKNOWN`.
    pub const VARIABLE_REFRESH: u64 = 32;
    pub const TEXTS: u64 = 64;
    /// The texts' order: the surface format, the card's output table, the GPU, its driver, the
    /// panel's identity (length 0: none reported).
    pub const TEXT_ORDER: [&str; 5] = ["format", "output_table", "gpu", "driver", "panel"];

    pub const DITHERED: u64 = 1 << 0;
    pub const PRESENT_TIMING: u64 = 1 << 1;
    pub const DEVELOPMENT: u64 = 1 << 2;
    pub const FLAGS_KNOWN: u64 = DITHERED | PRESENT_TIMING | DEVELOPMENT;

    pub const VRR_OFF: u64 = 0;
    pub const VRR_ON: u64 = 1;
    pub const VRR_UNKNOWN: u64 = 2;
}

/// **The output's mode, as the display reports it** (build E's design §5.6; the region's mode
/// section): its pixels, the surface format in use and its bits, whether it is dithered, whether
/// variable refresh is on (`None`: not known), the panel's identity where it reports one, whether
/// present timing is available, whether it is the development window, the card's output table, and
/// the GPU and driver. **Its refresh is the header's `refresh_mhz`**, which the ring is sized from,
/// so the two can never disagree. `wl_xcon/display.py`'s `Mode` is the same, read through
/// `wl_xcon/shm.py`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Mode {
    pub width_px: u64,
    pub height_px: u64,
    pub format: String,
    pub bits: u64,
    pub dithered: bool,
    pub variable_refresh: Option<bool>,
    pub panel: Option<String>,
    pub present_timing: bool,
    pub development: bool,
    pub output_table: String,
    pub gpu: String,
    pub driver: String,
}

impl Mode {
    /// What a test peer says when it plays the display: nothing reported, `"unreported"` for each
    /// text (`wl_xcon/shm.py`'s `PEER_MODE`, `display.UNREPORTED`).
    pub fn unreported() -> Mode {
        Mode {
            width_px: 0,
            height_px: 0,
            format: "unreported".into(),
            bits: 0,
            dithered: false,
            variable_refresh: None,
            panel: None,
            present_timing: false,
            development: false,
            output_table: "unreported".into(),
            gpu: "unreported".into(),
            driver: "unreported".into(),
        }
    }

    fn texts(&self) -> [&str; 5] {
        [&self.format, &self.output_table, &self.gpu, &self.driver, self.panel.as_deref().unwrap_or("")]
    }

    /// Every text a word of at most [`MODE_TEXT_BYTES`] bytes (the panel's may be absent, never
    /// empty): a text too long is refused, never cut.
    pub fn check(&self) -> Result<()> {
        for (name, text) in mode::TEXT_ORDER.iter().zip(self.texts()) {
            if text.is_empty() && (*name != "panel" || self.panel.is_some()) {
                return Err(Error::Refused(format!("a mode's {name} is a word, and it is empty")));
            }
            if text.len() as u64 > MODE_TEXT_BYTES {
                return Err(Error::Refused(format!(
                    "a mode's {name} is {} bytes, and the region's mode section holds {MODE_TEXT_BYTES}: \
                     it is refused, never cut",
                    text.len()
                )));
            }
        }
        Ok(())
    }
}

/// The report flags' bits (`wl_xcon/shm.py` has the same).
pub mod flags {
    /// The frame block was not new in time, so the previous content repeated.
    pub const LATE: u64 = 1 << 0;
    /// No first-pixel time for this refresh (no `VK_EXT_present_timing`).
    pub const NO_TIMING: u64 = 1 << 1;
    /// The flip patch's state at this refresh.
    pub const FLIP: u64 = 1 << 2;
    /// The task patch's state at this refresh.
    pub const TASK: u64 = 1 << 3;
    /// The rig service was not streaming (between trials, paused).
    pub const IDLE: u64 = 1 << 4;
    /// The rig service had gone quiet, so the background was shown.
    pub const QUIET: u64 = 1 << 5;
    /// **The layout of the report's generation was refused** (it did not decode, or the drawer
    /// would not pack it: another panel's pixels, a kind or field this build does not read, more
    /// viewports than it draws), so the refresh was drawn black, no patches; the sentence is on the
    /// display's stderr. The rig service faults the trial on it (`display.Display.wait`).
    pub const REFUSED: u64 = 1 << 6;
}

/// What a region is computed from.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Params {
    pub slot_bytes: u64,
    pub max_items: u64,
    pub ring_len: u64,
    pub refresh_mhz: u64,
}

impl Params {
    /// Each parameter positive, and the region small enough to address.
    pub fn check(&self) -> Result<()> {
        for (name, value) in [
            ("slot_bytes", self.slot_bytes),
            ("max_items", self.max_items),
            ("ring_len", self.ring_len),
            ("refresh_mhz", self.refresh_mhz),
        ] {
            if value == 0 {
                return Err(Error::Refused(format!("{name} must be positive, and it is 0")));
            }
        }
        const LIMIT: u64 = 1 << 40;
        if self.slot_bytes > LIMIT || self.max_items > LIMIT || self.ring_len > LIMIT {
            return Err(Error::Refused(format!("{self:?} would make a region past 2^40 bytes")));
        }
        Ok(())
    }
}

/// The ring's length for a refresh rate, in millihertz: `RING_SECONDS` of refreshes, rounded up.
pub fn ring_len_for(refresh_mhz: u64) -> u64 {
    (refresh_mhz * RING_SECONDS).div_ceil(1000).max(1)
}

fn up(n: u64, to: u64) -> u64 {
    n.div_ceil(to) * to
}

/// Every offset and size in the region; `wl_xcon/shm.py`'s `layout` computes the same.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Layout {
    pub schema: u64,
    pub header_bytes: u64,
    pub region_bytes: u64,
    pub slot_bytes: u64,
    pub max_items: u64,
    pub live_fields: u64,
    pub ring_len: u64,
    pub refresh_mhz: u64,
    pub mode_offset: u64,
    pub mode_bytes: u64,
    pub client_offset: u64,
    pub slot_head_bytes: u64,
    pub slot_stride: u64,
    pub slot0_offset: u64,
    pub slot1_offset: u64,
    pub frame_offset: u64,
    pub frame_head_bytes: u64,
    pub frame_bytes: u64,
    pub live_offset: u64,
    pub tick_offset: u64,
    pub heartbeat_offset: u64,
    pub reports_offset: u64,
    pub report_entries_offset: u64,
    pub report_bytes: u64,
}

impl Layout {
    pub fn of(p: &Params) -> Layout {
        let live_fields = LIVE_FIELDS.len() as u64;
        let mode_offset = HEADER_BYTES;
        let client_offset = mode_offset + MODE_BYTES;
        let slot_head_bytes = LINE;
        let slot_stride = slot_head_bytes + up(p.slot_bytes, LINE);
        let slot0_offset = client_offset + LINE;
        let slot1_offset = slot0_offset + slot_stride;
        let frame_offset = slot1_offset + slot_stride;
        let frame_head_bytes = LINE;
        let frame_bytes = frame_head_bytes + up(p.max_items * live_fields * 8, LINE);
        let live_offset = frame_offset + frame_head_bytes;
        let tick_offset = frame_offset + frame_bytes;
        let heartbeat_offset = tick_offset + LINE;
        let reports_offset = heartbeat_offset + LINE;
        let report_entries_offset = reports_offset + LINE;
        let end = report_entries_offset + p.ring_len * REPORT_BYTES;
        Layout {
            schema: SCHEMA as u64,
            header_bytes: HEADER_BYTES,
            region_bytes: up(end, PAGE),
            slot_bytes: p.slot_bytes,
            max_items: p.max_items,
            live_fields,
            ring_len: p.ring_len,
            refresh_mhz: p.refresh_mhz,
            mode_offset,
            mode_bytes: MODE_BYTES,
            client_offset,
            slot_head_bytes,
            slot_stride,
            slot0_offset,
            slot1_offset,
            frame_offset,
            frame_head_bytes,
            frame_bytes,
            live_offset,
            tick_offset,
            heartbeat_offset,
            reports_offset,
            report_entries_offset,
            report_bytes: REPORT_BYTES,
        }
    }

    pub fn params(&self) -> Params {
        Params {
            slot_bytes: self.slot_bytes,
            max_items: self.max_items,
            ring_len: self.ring_len,
            refresh_mhz: self.refresh_mhz,
        }
    }

    /// One JSON object, keys in declaration order (`Layout.as_dict()` on the Python side).
    pub fn to_json(&self) -> String {
        let fields: [(&str, u64); 24] = [
            ("schema", self.schema),
            ("header_bytes", self.header_bytes),
            ("region_bytes", self.region_bytes),
            ("slot_bytes", self.slot_bytes),
            ("max_items", self.max_items),
            ("live_fields", self.live_fields),
            ("ring_len", self.ring_len),
            ("refresh_mhz", self.refresh_mhz),
            ("mode_offset", self.mode_offset),
            ("mode_bytes", self.mode_bytes),
            ("client_offset", self.client_offset),
            ("slot_head_bytes", self.slot_head_bytes),
            ("slot_stride", self.slot_stride),
            ("slot0_offset", self.slot0_offset),
            ("slot1_offset", self.slot1_offset),
            ("frame_offset", self.frame_offset),
            ("frame_head_bytes", self.frame_head_bytes),
            ("frame_bytes", self.frame_bytes),
            ("live_offset", self.live_offset),
            ("tick_offset", self.tick_offset),
            ("heartbeat_offset", self.heartbeat_offset),
            ("reports_offset", self.reports_offset),
            ("report_entries_offset", self.report_entries_offset),
            ("report_bytes", self.report_bytes),
        ];
        let body: Vec<String> = fields.iter().map(|(k, v)| format!("\"{k}\":{v}")).collect();
        format!("{{{}}}", body.join(","))
    }

    fn slot_offset(&self, generation: u64) -> u64 {
        if (generation - 1) % 2 == 0 { self.slot0_offset } else { self.slot1_offset }
    }

    /// The header's offsets, in its field order, for writing and for checking.
    fn header_offsets(&self) -> [(usize, u64); 10] {
        [
            (header::CLIENT_OFFSET, self.client_offset),
            (header::SLOT0_OFFSET, self.slot0_offset),
            (header::SLOT1_OFFSET, self.slot1_offset),
            (header::FRAME_OFFSET, self.frame_offset),
            (header::LIVE_OFFSET, self.live_offset),
            (header::TICK_OFFSET, self.tick_offset),
            (header::HEARTBEAT_OFFSET, self.heartbeat_offset),
            (header::REPORTS_OFFSET, self.reports_offset),
            (header::REPORT_ENTRIES_OFFSET, self.report_entries_offset),
            (header::MODE_OFFSET, self.mode_offset),
        ]
    }
}

#[derive(Debug)]
pub enum Error {
    Io(io::Error),
    /// The region is not one this build reads, or a parameter is out of range: the sentence says why.
    Refused(String),
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::Io(e) => write!(f, "{e}"),
            Error::Refused(s) => write!(f, "{s}"),
        }
    }
}

impl std::error::Error for Error {}

impl From<io::Error> for Error {
    fn from(e: io::Error) -> Self {
        Error::Io(e)
    }
}

pub type Result<T> = std::result::Result<T, Error>;

/// One refresh's report (ADR-0013, the report ring).
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Report {
    pub refresh: u64,
    pub tick: u64,
    pub frame: u64,
    pub generation: u64,
    pub first_pixel_ns: u64,
    pub gpu_ns: u64,
    pub flags: u64,
}

/// A frame block copied out of the region; allocated once, refilled by [`Region::read_frame`].
#[derive(Clone, Debug)]
pub struct FrameCopy {
    /// The sequence the copy was taken at; even, `0` before any frame.
    pub seq: u64,
    pub frame: u64,
    pub generation: u64,
    pub streaming: bool,
    /// `max_items × LIVE_FIELDS.len()` numbers, item by item.
    pub live: Vec<f64>,
    /// Copies discarded because the writer was inside the block, over the copy's life.
    pub torn: u64,
}

impl FrameCopy {
    pub fn new(layout: &Layout) -> FrameCopy {
        FrameCopy {
            seq: 0,
            frame: 0,
            generation: 0,
            streaming: false,
            live: vec![0.0; (layout.max_items * layout.live_fields) as usize],
            torn: 0,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FrameRead {
    /// A frame block the copy had not held, copied whole.
    New,
    /// The block the copy already holds; nothing copied.
    Same,
    /// The writer was inside the block on every try; the copy is unchanged.
    Torn,
}

/// A mapped region. The mapping lives as long as this does.
pub struct Region {
    base: *mut u8,
    len: usize,
    layout: Layout,
    _file: File,
}

// The region is shared memory read and written only through atomics and the seqlock's protocol.
unsafe impl Send for Region {}
unsafe impl Sync for Region {}

impl Drop for Region {
    fn drop(&mut self) {
        unsafe {
            libc::munmap(self.base as *mut libc::c_void, self.len);
        }
    }
}

fn map(file: &File, len: usize) -> Result<*mut u8> {
    let base = unsafe {
        libc::mmap(
            std::ptr::null_mut(),
            len,
            libc::PROT_READ | libc::PROT_WRITE,
            libc::MAP_SHARED,
            file.as_raw_fd(),
            0,
        )
    };
    if base == libc::MAP_FAILED {
        return Err(Error::Io(io::Error::last_os_error()));
    }
    Ok(base as *mut u8)
}

fn now_realtime_ns() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos() as u64).unwrap_or(1)
}

/// The instance of the region at `path`, if one with our magic is there.
fn previous_instance(path: &Path) -> Option<u64> {
    use std::io::Read;
    let mut head = [0u8; 32];
    let mut file = File::open(path).ok()?;
    file.read_exact(&mut head).ok()?;
    if head[..8] != MAGIC {
        return None;
    }
    Some(u64::from_le_bytes(head[header::INSTANCE..header::INSTANCE + 8].try_into().ok()?))
}

impl Region {
    /// Makes a region at `path`, mode 0600, under a temporary name renamed into place, so no client
    /// ever maps a half-written one; a region already there is replaced, and the new one's instance
    /// is never the old one's. **`mode` is written into its mode section before the rename**, so
    /// every region a client maps carries the mode it was made for (refused if [`Mode::check`]
    /// refuses it).
    pub fn create(path: &Path, params: Params, mode: &Mode) -> Result<Region> {
        params.check()?;
        mode.check()?;
        let layout = Layout::of(&params);
        let instance = previous_instance(path)
            .map_or(0, |old| old.wrapping_add(1))
            .max(now_realtime_ns())
            .max(1);
        let mut tmp: PathBuf = path.to_path_buf();
        tmp.set_file_name(format!(
            "{}.new-{}",
            path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default(),
            std::process::id()
        ));
        let _ = std::fs::remove_file(&tmp);
        let file = OpenOptions::new().read(true).write(true).create_new(true).mode(0o600).open(&tmp)?;
        file.set_permissions(std::fs::Permissions::from_mode(0o600))?;
        file.set_len(layout.region_bytes)?;
        let base = map(&file, layout.region_bytes as usize)?;
        let region = Region { base, len: layout.region_bytes as usize, layout, _file: file };
        region.write_mode(mode);
        region.write_header(instance);
        let from = CString::new(tmp.as_os_str().as_bytes()).map_err(|e| Error::Refused(e.to_string()))?;
        let to = CString::new(path.as_os_str().as_bytes()).map_err(|e| Error::Refused(e.to_string()))?;
        if unsafe { libc::rename(from.as_ptr(), to.as_ptr()) } != 0 {
            let err = io::Error::last_os_error();
            let _ = std::fs::remove_file(&tmp);
            return Err(Error::Io(err));
        }
        Ok(region)
    }

    fn write_header(&self, instance: u64) {
        let l = &self.layout;
        unsafe {
            *(self.base.add(header::SCHEMA) as *mut u32) = SCHEMA.to_le();
            *(self.base.add(header::HEADER_BYTES) as *mut u32) = (HEADER_BYTES as u32).to_le();
        }
        for (off, v) in [
            (header::REGION_BYTES, l.region_bytes),
            (header::INSTANCE, instance),
            (header::SLOT_BYTES, l.slot_bytes),
            (header::MAX_ITEMS, l.max_items),
            (header::LIVE_FIELDS, l.live_fields),
            (header::RING_LEN, l.ring_len),
            (header::REFRESH_MHZ, l.refresh_mhz),
        ] {
            self.word(off as u64).store(v.to_le(), Ordering::Relaxed);
        }
        for (off, v) in l.header_offsets() {
            self.word(off as u64).store(v.to_le(), Ordering::Relaxed);
        }
        // The magic last: a region with it is whole.
        self.word(header::MAGIC as u64).store(u64::from_le_bytes(MAGIC), Ordering::Release);
    }

    fn write_mode(&self, m: &Mode) {
        let at = self.layout.mode_offset;
        let flags = (m.dithered as u64 * mode::DITHERED)
            | (m.present_timing as u64 * mode::PRESENT_TIMING)
            | (m.development as u64 * mode::DEVELOPMENT);
        let vrr = match m.variable_refresh {
            Some(false) => mode::VRR_OFF,
            Some(true) => mode::VRR_ON,
            None => mode::VRR_UNKNOWN,
        };
        for (off, v) in [
            (mode::WIDTH_PX, m.width_px),
            (mode::HEIGHT_PX, m.height_px),
            (mode::BITS, m.bits),
            (mode::FLAGS, flags),
            (mode::VARIABLE_REFRESH, vrr),
        ] {
            self.store(at + off, v, Ordering::Relaxed);
        }
        for (i, text) in m.texts().into_iter().enumerate() {
            let t = at + mode::TEXTS + i as u64 * MODE_TEXT_STRIDE;
            self.store(t, text.len() as u64, Ordering::Relaxed);
            unsafe {
                std::ptr::copy_nonoverlapping(text.as_ptr(), self.base.add((t + 8) as usize), text.len());
            }
        }
    }

    /// **The mode the region was made for**, read back from its mode section; refused with a
    /// sentence where the section is not one this build wrote (an unknown flag, a variable refresh
    /// that is none of off, on and unknown, a text too long, not UTF-8 or empty).
    pub fn mode(&self) -> Result<Mode> {
        let at = self.layout.mode_offset;
        let read = |off: u64| self.load(at + off, Ordering::Relaxed);
        let flags = read(mode::FLAGS);
        if flags & !mode::FLAGS_KNOWN != 0 {
            return Err(Error::Refused(format!("the region's mode carries flags {flags:#x}, and this build knows {:#x}", mode::FLAGS_KNOWN)));
        }
        let variable_refresh = match read(mode::VARIABLE_REFRESH) {
            mode::VRR_OFF => Some(false),
            mode::VRR_ON => Some(true),
            mode::VRR_UNKNOWN => None,
            other => return Err(Error::Refused(format!("the region's mode says variable refresh {other}, which is none of 0 (off), 1 (on) and 2 (unknown)"))),
        };
        let mut texts: Vec<String> = Vec::with_capacity(5);
        for (i, name) in mode::TEXT_ORDER.iter().enumerate() {
            let t = at + mode::TEXTS + i as u64 * MODE_TEXT_STRIDE;
            let n = read(t - at);
            if n > MODE_TEXT_BYTES {
                return Err(Error::Refused(format!("the region's mode gives its {name} {n} bytes, and a text holds {MODE_TEXT_BYTES}")));
            }
            let bytes = unsafe { std::slice::from_raw_parts(self.base.add((t + 8) as usize), n as usize) };
            let text = std::str::from_utf8(bytes)
                .map_err(|e| Error::Refused(format!("the region's mode gives its {name} in bytes that are not UTF-8: {e}")))?;
            texts.push(text.to_string());
        }
        let panel = texts.pop().filter(|p| !p.is_empty());
        let driver = texts.pop().unwrap_or_default();
        let gpu = texts.pop().unwrap_or_default();
        let output_table = texts.pop().unwrap_or_default();
        let format = texts.pop().unwrap_or_default();
        let m = Mode {
            width_px: read(mode::WIDTH_PX),
            height_px: read(mode::HEIGHT_PX),
            format,
            bits: read(mode::BITS),
            dithered: flags & mode::DITHERED != 0,
            variable_refresh,
            panel,
            present_timing: flags & mode::PRESENT_TIMING != 0,
            development: flags & mode::DEVELOPMENT != 0,
            output_table,
            gpu,
            driver,
        };
        m.check().map_err(|e| Error::Refused(format!("the region's mode is not one: {e}")))?;
        Ok(m)
    }

    /// Maps the region at `path` as the display's side (no client lock: that is the rig service's),
    /// refusing one whose magic, `SCHEMA`, size, offsets or mode section are not this build's.
    pub fn attach(path: &Path) -> Result<Region> {
        let file = OpenOptions::new().read(true).write(true).open(path)?;
        let size = file.metadata()?.len();
        let shown = path.display();
        if size < HEADER_BYTES {
            return Err(Error::Refused(format!(
                "{shown} is {size} bytes, shorter than a region's {HEADER_BYTES}-byte header"
            )));
        }
        let base = map(&file, size as usize)?;
        let mut region = Region {
            base,
            len: size as usize,
            layout: Layout::of(&Params { slot_bytes: 1, max_items: 1, ring_len: 1, refresh_mhz: 1 }),
            _file: file,
        };
        let magic = region.word(header::MAGIC as u64).load(Ordering::Acquire).to_le_bytes();
        if magic != MAGIC {
            return Err(Error::Refused(format!("{shown} is not a display region (magic {magic:?})")));
        }
        let schema = u32::from_le(unsafe { *(region.base.add(header::SCHEMA) as *const u32) });
        if schema != SCHEMA {
            return Err(Error::Refused(format!(
                "{shown} is a region of schema {schema}, and this build reads schema {SCHEMA}"
            )));
        }
        let read = |off: usize| u64::from_le(region.word(off as u64).load(Ordering::Relaxed));
        let params = Params {
            slot_bytes: read(header::SLOT_BYTES),
            max_items: read(header::MAX_ITEMS),
            ring_len: read(header::RING_LEN),
            refresh_mhz: read(header::REFRESH_MHZ),
        };
        params.check()?;
        let layout = Layout::of(&params);
        if read(header::REGION_BYTES) != layout.region_bytes || size != layout.region_bytes {
            return Err(Error::Refused(format!(
                "{shown} is {size} bytes and says {}, and its parameters make {}",
                read(header::REGION_BYTES),
                layout.region_bytes
            )));
        }
        if read(header::LIVE_FIELDS) != layout.live_fields {
            return Err(Error::Refused(format!(
                "{shown} carries {} live fields per item, and this build {}",
                read(header::LIVE_FIELDS),
                layout.live_fields
            )));
        }
        for (off, want) in layout.header_offsets() {
            if read(off) != want {
                return Err(Error::Refused(format!(
                    "{shown}'s header puts the field at byte {off} at {}, and its parameters at {want}",
                    read(off)
                )));
            }
        }
        region.layout = layout;
        region.mode()?;
        Ok(region)
    }

    pub fn layout(&self) -> &Layout {
        &self.layout
    }

    /// New each time a display makes the region (ADR-0013).
    pub fn instance(&self) -> u64 {
        u64::from_le(self.word(header::INSTANCE as u64).load(Ordering::Acquire))
    }

    /// The process id the rig service holding the region wrote, `0` when none has.
    pub fn client_pid(&self) -> u64 {
        u64::from_le(self.word(self.layout.client_offset).load(Ordering::Acquire))
    }

    fn word(&self, offset: u64) -> &AtomicU64 {
        debug_assert!(offset % 8 == 0 && offset as usize + 8 <= self.len);
        unsafe { &*(self.base.add(offset as usize) as *const AtomicU64) }
    }

    fn word32(&self, offset: u64) -> &AtomicU32 {
        debug_assert!(offset % 4 == 0 && offset as usize + 4 <= self.len);
        unsafe { &*(self.base.add(offset as usize) as *const AtomicU32) }
    }

    fn load(&self, offset: u64, order: Ordering) -> u64 {
        u64::from_le(self.word(offset).load(order))
    }

    fn store(&self, offset: u64, value: u64, order: Ordering) {
        self.word(offset).store(value.to_le(), order)
    }

    // ---- the layout slots ---------------------------------------------------------------------

    fn slot_generation(&self, slot_offset: u64, order: Ordering) -> u64 {
        self.load(slot_offset, order)
    }

    /// The newest published layout and its generation, read in place; `None` before the first. A
    /// reader that decodes it in place checks [`Region::layout_current`] afterwards.
    pub fn latest_layout(&self) -> Option<(u64, &[u8])> {
        let l = &self.layout;
        let g0 = self.slot_generation(l.slot0_offset, Ordering::Acquire);
        let g1 = self.slot_generation(l.slot1_offset, Ordering::Acquire);
        let generation = g0.max(g1);
        if generation == 0 {
            return None;
        }
        let slot = l.slot_offset(generation);
        let length = self.load(slot + 8, Ordering::Relaxed).min(l.slot_bytes);
        let data = unsafe {
            std::slice::from_raw_parts(self.base.add((slot + l.slot_head_bytes) as usize), length as usize)
        };
        Some((generation, data))
    }

    /// **Generation `generation`'s layout, read in place**, if its slot still holds it (the newest
    /// or the one before it); `None` once the writer has begun filling that slot again, or for 0.
    /// A reader that decodes it in place checks [`Region::layout_current`] afterwards.
    pub fn layout_of(&self, generation: u64) -> Option<&[u8]> {
        if generation == 0 {
            return None;
        }
        let l = &self.layout;
        let slot = l.slot_offset(generation);
        if self.slot_generation(slot, Ordering::Acquire) != generation {
            return None;
        }
        let length = self.load(slot + 8, Ordering::Relaxed).min(l.slot_bytes);
        Some(unsafe { std::slice::from_raw_parts(self.base.add((slot + l.slot_head_bytes) as usize), length as usize) })
    }

    /// The newest generation published, `0` before the first.
    pub fn newest_generation(&self) -> u64 {
        let l = &self.layout;
        self.slot_generation(l.slot0_offset, Ordering::Acquire).max(self.slot_generation(l.slot1_offset, Ordering::Acquire))
    }

    /// Whether generation `generation` still stands in its slot: false once the writer has begun
    /// filling that slot again, so a copy taken before is discarded.
    pub fn layout_current(&self, generation: u64) -> bool {
        if generation == 0 {
            return false;
        }
        fence(Ordering::Acquire);
        self.slot_generation(self.layout.slot_offset(generation), Ordering::Relaxed) == generation
    }

    /// Which slot (0 or 1) holds `generation`.
    pub fn slot_of(&self, generation: u64) -> u64 {
        (generation.max(1) - 1) % 2
    }

    /// Publishes `data` as the next generation (the rig service's job; here for tests and for the
    /// display's own unit tests): zero the inactive slot's generation, fill it, release-store the new
    /// generation.
    pub fn publish_layout(&self, data: &[u8]) -> Result<u64> {
        let l = &self.layout;
        if data.len() as u64 > l.slot_bytes {
            return Err(Error::Refused(format!(
                "the layout is {} bytes and the slot holds {}",
                data.len(),
                l.slot_bytes
            )));
        }
        let g0 = self.slot_generation(l.slot0_offset, Ordering::Relaxed);
        let g1 = self.slot_generation(l.slot1_offset, Ordering::Relaxed);
        let generation = g0.max(g1) + 1;
        let slot = l.slot_offset(generation);
        self.store(slot, 0, Ordering::Relaxed);
        fence(Ordering::Release);
        unsafe {
            std::ptr::copy_nonoverlapping(
                data.as_ptr(),
                self.base.add((slot + l.slot_head_bytes) as usize),
                data.len(),
            );
        }
        self.store(slot + 8, data.len() as u64, Ordering::Relaxed);
        self.store(slot, generation, Ordering::Release);
        Ok(generation)
    }

    // ---- the frame block ----------------------------------------------------------------------

    /// Copies the frame block into `into` if it holds a frame `into` does not, retrying a torn copy
    /// up to `READ_RETRIES` times.
    pub fn read_frame(&self, into: &mut FrameCopy) -> FrameRead {
        let l = &self.layout;
        let f = l.frame_offset;
        for _ in 0..READ_RETRIES {
            let s1 = self.load(f, Ordering::Acquire);
            if s1 & 1 == 1 {
                into.torn += 1;
                std::hint::spin_loop();
                continue;
            }
            if s1 == into.seq {
                return FrameRead::Same;
            }
            let frame = self.load(f + 8, Ordering::Relaxed);
            let generation = self.load(f + 16, Ordering::Relaxed);
            let streaming = self.load(f + 24, Ordering::Relaxed) != 0;
            for (i, slot) in into.live.iter_mut().enumerate() {
                *slot = f64::from_bits(self.load(l.live_offset + 8 * i as u64, Ordering::Relaxed));
            }
            fence(Ordering::Acquire);
            let s2 = self.load(f, Ordering::Relaxed);
            if s1 == s2 {
                into.seq = s1;
                into.frame = frame;
                into.generation = generation;
                into.streaming = streaming;
                return FrameRead::New;
            }
            into.torn += 1;
        }
        FrameRead::Torn
    }

    /// The sequence word, for tests: odd while a writer is inside the block.
    pub fn frame_seq(&self) -> u64 {
        self.load(self.layout.frame_offset, Ordering::Acquire)
    }

    /// Writes a frame block (the rig service's job; here for the display's own unit tests).
    pub fn write_frame(&self, frame: u64, generation: u64, streaming: bool, live: &[f64]) {
        let l = &self.layout;
        let f = l.frame_offset;
        let s = self.load(f, Ordering::Relaxed);
        self.store(f, s + 1, Ordering::Relaxed);
        fence(Ordering::Release);
        self.store(f + 8, frame, Ordering::Relaxed);
        self.store(f + 16, generation, Ordering::Relaxed);
        self.store(f + 24, streaming as u64, Ordering::Relaxed);
        let n = (l.max_items * l.live_fields) as usize;
        for (i, v) in live.iter().take(n).enumerate() {
            self.store(l.live_offset + 8 * i as u64, v.to_bits(), Ordering::Relaxed);
        }
        self.store(f, s + 2, Ordering::Release);
    }

    // ---- the tick -----------------------------------------------------------------------------

    /// The refresh count last posted.
    pub fn tick(&self) -> u64 {
        self.load(self.layout.tick_offset + 8, Ordering::Acquire)
    }

    /// Posts refresh `refresh`: the count, then the futex word, then a wake of every waiter.
    /// Returns how many waiters the kernel woke (always 0 off Linux).
    pub fn post_tick(&self, refresh: u64) -> i64 {
        let t = self.layout.tick_offset;
        self.store(t + 8, refresh, Ordering::Release);
        let word = self.word32(t);
        word.store((refresh as u32).to_le(), Ordering::Release);
        futex::wake(word)
    }

    /// Waits until the tick count passes `after`; the count, or `None` at the timeout.
    pub fn wait_tick(&self, after: u64, timeout: Duration) -> Option<u64> {
        let t = self.layout.tick_offset;
        let deadline = Instant::now() + timeout;
        let word = self.word32(t);
        loop {
            let seen = word.load(Ordering::Acquire);
            let count = self.load(t + 8, Ordering::Acquire);
            if count > after {
                return Some(count);
            }
            let now = Instant::now();
            if now >= deadline {
                return None;
            }
            futex::wait(word, seen, deadline - now);
        }
    }

    // ---- the report ring ----------------------------------------------------------------------

    /// How many reports have been pushed.
    pub fn reports_written(&self) -> u64 {
        self.load(self.layout.reports_offset, Ordering::Acquire)
    }

    fn entry_offset(&self, n: u64) -> u64 {
        let l = &self.layout;
        l.report_entries_offset + (n % l.ring_len) * l.report_bytes
    }

    /// Writes report number `written` into its entry, fields first and the entry's sequence last,
    /// then counts it.
    pub fn push_report(&self, r: Report) {
        let n = self.load(self.layout.reports_offset, Ordering::Relaxed);
        let e = self.entry_offset(n);
        self.store(e, 0, Ordering::Relaxed);
        fence(Ordering::Release);
        for (i, v) in [r.refresh, r.tick, r.frame, r.generation, r.first_pixel_ns, r.gpu_ns, r.flags]
            .into_iter()
            .enumerate()
        {
            self.store(e + 8 * (i as u64 + 1), v, Ordering::Relaxed);
        }
        self.store(e, n + 1, Ordering::Release);
        self.store(self.layout.reports_offset, n + 1, Ordering::Release);
    }

    /// **Report number `n`'s first pixel out, written once the driver's timing for it arrives**
    /// (build E's Task 8: `direct` pushes each report when its frame is presented, before the next
    /// tick, and the driver says when that frame's first pixel went out a few refreshes later). One
    /// aligned 8-byte store into the entry, which a reader sees whole or not at all, so the entry's
    /// sequence is left as it is: a report read before the time arrives reads 0 there. False (and
    /// nothing written) where the ring has moved on past `n`.
    pub fn set_first_pixel(&self, n: u64, first_pixel_ns: u64) -> bool {
        let e = self.entry_offset(n);
        if n >= self.load(self.layout.reports_offset, Ordering::Acquire) || self.load(e, Ordering::Acquire) != n + 1 {
            return false;
        }
        self.store(e + 8 * 5, first_pixel_ns, Ordering::Release);
        true
    }

    /// Report number `n` if its entry still holds it, read as the Python side reads it.
    pub fn report(&self, n: u64) -> Option<Report> {
        let e = self.entry_offset(n);
        if self.load(e, Ordering::Acquire) != n + 1 {
            return None;
        }
        let v = |i: u64| self.load(e + 8 * i, Ordering::Relaxed);
        let r = Report {
            refresh: v(1),
            tick: v(2),
            frame: v(3),
            generation: v(4),
            first_pixel_ns: v(5),
            gpu_ns: v(6),
            flags: v(7),
        };
        fence(Ordering::Acquire);
        (self.load(e, Ordering::Relaxed) == n + 1).then_some(r)
    }

    // ---- the heartbeat ------------------------------------------------------------------------

    pub fn beat(&self, now_ns: u64) {
        self.store(self.layout.heartbeat_offset, now_ns, Ordering::Release)
    }

    pub fn heartbeat_ns(&self) -> u64 {
        self.load(self.layout.heartbeat_offset, Ordering::Acquire)
    }
}

/// **The display's clock**: CLOCK_MONOTONIC, the clock the heartbeat, the tick's pacing and (with
/// present timing) the first-pixel times are on, and the one the rig service reads them with.
pub mod clock {
    /// Now, in CLOCK_MONOTONIC nanoseconds.
    pub fn now_ns() -> u64 {
        let mut ts = libc::timespec { tv_sec: 0, tv_nsec: 0 };
        unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts) };
        ts.tv_sec as u64 * 1_000_000_000 + ts.tv_nsec as u64
    }

    /// Sleeps until CLOCK_MONOTONIC reads `at_ns` (an absolute sleep, so a wake-up late by the
    /// scheduler does not push the next one later), returning at once if it has passed.
    #[cfg(target_os = "linux")]
    pub fn sleep_until_ns(at_ns: u64) {
        let ts = libc::timespec {
            tv_sec: (at_ns / 1_000_000_000) as libc::time_t,
            tv_nsec: (at_ns % 1_000_000_000) as libc::c_long,
        };
        while unsafe {
            libc::clock_nanosleep(libc::CLOCK_MONOTONIC, libc::TIMER_ABSTIME, &ts, std::ptr::null_mut())
        } == libc::EINTR
        {}
    }

    /// Off Linux (the unit tests on macOS): a relative sleep to the same moment.
    #[cfg(not(target_os = "linux"))]
    pub fn sleep_until_ns(at_ns: u64) {
        let now = now_ns();
        if at_ns > now {
            std::thread::sleep(std::time::Duration::from_nanos(at_ns - now));
        }
    }

    /// Waits until CLOCK_MONOTONIC reads `at_ns` by reading it in a loop, on this core: as late as
    /// the clock's own reading, where a sleep wakes as late as the scheduler chooses.
    pub fn spin_until_ns(at_ns: u64) {
        while now_ns() < at_ns {
            std::hint::spin_loop();
        }
    }

    /// Whether process `pid` is alive (`kill(pid, 0)`: it exists, or exists and is another
    /// user's); `false` for 0. A zombie not yet reaped by its parent counts as alive.
    pub fn process_alive(pid: u64) -> bool {
        if pid == 0 || pid > i32::MAX as u64 {
            return false;
        }
        let r = unsafe { libc::kill(pid as libc::pid_t, 0) };
        r == 0 || std::io::Error::last_os_error().raw_os_error() == Some(libc::EPERM)
    }
}

/// The tick's futex: shared (not `FUTEX_PRIVATE_FLAG`), since the waiter is another process.
#[cfg(target_os = "linux")]
mod futex {
    use std::sync::atomic::AtomicU32;
    use std::time::Duration;

    pub fn wake(word: &AtomicU32) -> i64 {
        unsafe { libc::syscall(libc::SYS_futex, word.as_ptr(), libc::FUTEX_WAKE, i32::MAX, 0usize, 0usize, 0u32) }
    }

    pub fn wait(word: &AtomicU32, seen: u32, timeout: Duration) {
        let ts = libc::timespec {
            tv_sec: timeout.as_secs() as libc::time_t,
            tv_nsec: timeout.subsec_nanos() as libc::c_long,
        };
        unsafe {
            libc::syscall(
                libc::SYS_futex,
                word.as_ptr(),
                libc::FUTEX_WAIT,
                seen,
                &ts as *const libc::timespec,
                0usize,
                0u32,
            );
        }
    }
}

/// Off Linux (macOS, for the unit tests only): nobody is woken, and a waiter polls.
#[cfg(not(target_os = "linux"))]
mod futex {
    use std::sync::atomic::AtomicU32;
    use std::time::Duration;

    pub fn wake(_word: &AtomicU32) -> i64 {
        0
    }

    pub fn wait(_word: &AtomicU32, _seen: u32, timeout: Duration) {
        std::thread::sleep(timeout.min(Duration::from_micros(200)));
    }
}

#[cfg(test)]
mod tests;
