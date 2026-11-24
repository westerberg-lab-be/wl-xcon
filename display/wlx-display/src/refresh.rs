//! **The refresh loop** (build E's Task 5): what the display does at each refresh, whatever paces
//! it. `offscreen --paced` paces it by the clock and shows nothing (`paced.rs`); `direct` and
//! `window` (Task 8) pace it by the output's refreshes and present what it draws.
//!
//! Per refresh `r`, [`Refresh::tick`] beats and posts tick `r`; at the draw deadline,
//! [`Refresh::show`] reads the frame block and draws the content for refresh `r + 1`:
//!
//! - **No session** (no layout published since the display started or since the last client went):
//!   black, no patches.
//! - **The layout refused** (it did not decode, or the drawer would not pack it): black, no patches,
//!   the report naming the refused generation and flagged `REFUSED`, so the rig service faults the
//!   trial rather than run it on a black screen (build E's whole-build review, I1).
//! - **Not streaming** (between trials, paused; or no frame written yet): the current layout as it
//!   stands, with the last live numbers written for it, `IDLE`, never `LATE`.
//! - **Streaming, a new frame**: that frame, its live numbers applied to its generation's layout.
//! - **Streaming, no new frame in time**: the previous content again, `LATE`; the next new frame
//!   continues the sequence (the frame block holds the newest frame, so none is queued behind).
//! - **Streaming, no new frame for longer than [`QUIET_S`]**: each eye's background alone, `QUIET`.
//!
//! The flip patch is lit on even refreshes; the task patch toggles at the first refresh that shows
//! a generation whose message says `change`. The client's process is checked about once a second,
//! never per refresh. A refresh that loads no new layout makes nothing on the heap: the frame copy,
//! the drawer's buffer and the GPU's are all made at the start.

use wlx_gpu::{Packer, Patches, Refusal, Shown, Target, black};
use wlx_scene::Scene;
use wlx_shm::{FrameCopy, FrameRead, Region, Report, clock, flags};

/// **How long a streaming rig service may write no frame before the display shows the background
/// alone**, in seconds; [`Refresh::new`] turns it into refreshes at the mode's rate (30 at 120 Hz,
/// 60 at 240 Hz, 125 at 500 Hz). Up to then each refresh repeats the last frame, flagged `LATE`, so
/// a stall the rig service recovers from shows as late frames and nothing else; past it the rig
/// service is taken to be hung or gone, and a frozen stimulus (a fixation point the animal keeps
/// holding, a target that never goes) is the wrong thing to leave on the screen (spec §3.1: the
/// background). A quarter of a second is the builder's engineering default (build E's Task 5;
/// DISP-34), chosen, not measured: tens of late refreshes at every rate before the screen gives up
/// on the rig service, and well under a second of a frozen stimulus after it has gone. A candidate
/// rig setting; nothing yet asks to change it.
pub const QUIET_S: f64 = 0.25;

/// What the drawer's buffer holds now.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Content {
    Black,
    Items,
    Background,
}

/// One refresh's content decided and drawn.
pub struct Step {
    /// Its report, `refresh` the refresh it was drawn for (the pacer sets the one it was shown at).
    pub report: Report,
    /// A new layout was decoded for it (the one kind of refresh that makes things on the heap).
    pub loaded: bool,
}

pub struct Refresh<'g> {
    pub region: Region,
    pub target: Target<'g>,
    packer: Packer,
    black: Vec<u32>,
    copy: FrameCopy,
    /// The layout shown and its generation: `None` with a generation where that layout was
    /// refused, `None` with 0 where there is none.
    scene: Option<Scene>,
    generation: u64,
    /// Generations at or below it are a session that has ended (its client went).
    floor: u64,
    /// A frame of this session has been read.
    session_frames: bool,
    /// The frame copy's sequence whose live numbers the shown layout holds (0: its own).
    applied: u64,
    /// The client that published the layout shown (its process id as the region's client line read
    /// when it was loaded), and how often clients are checked (refreshes).
    client: u64,
    check_every: u64,
    task: bool,
    frame_period: f64,
    quiet_after: u64,
    last_new: u64,
    frame: u64,
    drew: Content,
}

impl<'g> Refresh<'g> {
    /// The loop over `region`, drawing into `target` through `packer` (both made for the region's
    /// `max_items` and the output's pixels), at the region's rate.
    pub fn new(region: Region, target: Target<'g>, packer: Packer) -> Refresh<'g> {
        let mhz = region.layout().refresh_mhz;
        let hz = mhz as f64 / 1000.0;
        let copy = FrameCopy::new(region.layout());
        let black = black(target.pixels());
        Refresh {
            region,
            target,
            packer,
            black,
            copy,
            scene: None,
            generation: 0,
            floor: 0,
            session_frames: false,
            applied: 0,
            client: 0,
            check_every: mhz.div_ceil(1000).max(1),
            task: false,
            frame_period: 1000.0 / mhz as f64,
            quiet_after: (QUIET_S * hz).ceil() as u64,
            last_new: 0,
            frame: 0,
            drew: Content::Black,
        }
    }

    /// The refreshes a streaming rig service may write nothing before `QUIET` ([`QUIET_S`]).
    pub fn quiet_after(&self) -> u64 {
        self.quiet_after
    }

    /// **The start of refresh `r`**: the heartbeat stored, then tick `r` posted (so a waiter woken
    /// by the tick reads that refresh's heartbeat); about once a second (every `check_every`
    /// refreshes) the client's process checked, and a session whose client has gone ended.
    pub fn tick(&mut self, r: u64) {
        self.region.beat(clock::now_ns());
        self.region.post_tick(r);
        if r.is_multiple_of(self.check_every) {
            self.check_client();
        }
    }

    fn check_client(&mut self) {
        let pid = self.region.client_pid();
        if !clock::process_alive(pid) {
            // No client (closed, or gone): whatever was published is no session's now.
            self.end_session(self.region.newest_generation());
        } else if self.generation != 0 && pid != self.client {
            // Another client in the place of the one whose layout is shown: that session is over;
            // what the new client has published since it attached stands.
            self.end_session(self.generation);
        }
    }

    fn end_session(&mut self, floor: u64) {
        self.floor = self.floor.max(floor);
        if self.generation <= self.floor {
            self.scene = None;
            self.generation = 0;
        }
        self.session_frames = false;
    }

    /// Generation `want`'s layout decoded and packed, or refused (black, said once on stderr);
    /// whether it is now the one shown. A slot already being filled again is left for the next
    /// refresh.
    fn load(&mut self, want: u64) -> bool {
        let Some(bytes) = self.region.layout_of(want) else { return false };
        // A client writes its process id before it publishes anything.
        let client = self.region.client_pid();
        let decoded = wlx_scene::decode(bytes);
        if !self.region.layout_current(want) {
            return false;
        }
        let packed = decoded.map_err(|r| Refusal(r.0)).and_then(|scene| self.packer.layout(&scene).map(|()| scene));
        self.generation = want;
        self.client = client;
        self.applied = 0;
        match packed {
            Ok(scene) => {
                self.scene = Some(scene);
                true
            }
            Err(Refusal(sentence)) => {
                eprintln!("wlx-display: layout {want} is not drawn: {sentence}");
                self.scene = None;
                false
            }
        }
    }

    /// **The content for refresh `r`, decided and drawn** (read back for the dump when `read_back`):
    /// its report, `tick` the tick it answers.
    pub fn show(&mut self, r: u64, tick: u64, read_back: bool) -> Result<Step, Refusal> {
        let read = self.region.read_frame(&mut self.copy);
        if read == FrameRead::New && self.copy.seq != 0 && self.copy.generation > self.floor {
            self.session_frames = true;
        }
        let want = if self.session_frames {
            self.copy.generation
        } else {
            let newest = self.region.newest_generation();
            if newest > self.floor { newest } else { 0 }
        };
        let mut loaded = false;
        let mut changed_generation = false;
        if want != 0 && want != self.generation {
            loaded = true;
            changed_generation = self.load(want);
        }
        let flip = r.is_multiple_of(2);
        let mut f = flags::NO_TIMING;
        let mut generation = self.generation;
        let content;
        match self.scene.as_mut() {
            None => {
                content = Content::Black;
                if self.generation <= self.floor {
                    generation = 0;
                } else {
                    // A generation of this session whose layout was refused (`load`).
                    f |= flags::REFUSED;
                }
            }
            Some(scene) => {
                // A frame not yet applied to this layout: read now, or read before its layout could
                // be loaded (its slot was being filled) and applied now that it is.
                let new_frame =
                    self.session_frames && self.copy.generation == self.generation && self.copy.seq != self.applied;
                if new_frame {
                    scene.apply_live(&self.copy.live);
                    self.frame = self.copy.frame;
                    self.applied = self.copy.seq;
                }
                if !self.session_frames {
                    self.frame = 0;
                }
                if changed_generation && scene.change {
                    self.task = !self.task;
                }
                let streaming = self.session_frames && self.copy.streaming;
                if !streaming {
                    f |= flags::IDLE;
                    content = Content::Items;
                } else if new_frame || changed_generation {
                    self.last_new = r;
                    content = Content::Items;
                } else if r.saturating_sub(self.last_new) > self.quiet_after {
                    f |= flags::QUIET;
                    content = Content::Background;
                } else {
                    f |= flags::LATE;
                    content = if self.drew == Content::Black { Content::Items } else { self.drew };
                }
                let patches = Patches { task: self.task, flip };
                let repack = new_frame || changed_generation || content != self.drew;
                match content {
                    Content::Items if repack => {
                        self.packer.frame(scene, self.frame, self.frame_period, patches, Shown::Items)
                    }
                    Content::Background if repack => {
                        self.packer.frame(scene, self.frame, self.frame_period, patches, Shown::Background)
                    }
                    _ => self.packer.patches(patches),
                }
                if flip {
                    f |= flags::FLIP;
                }
                if self.task {
                    f |= flags::TASK;
                }
            }
        }
        let words = if content == Content::Black { &self.black[..] } else { self.packer.words() };
        let gpu_ns = self.target.draw(words, read_back)?;
        self.drew = content;
        let frame = if content == Content::Black { 0 } else { self.frame };
        Ok(Step {
            report: Report {
                refresh: r,
                tick,
                frame,
                generation,
                first_pixel_ns: 0,
                gpu_ns: gpu_ns.map_or(0, |ns| ns.round() as u64),
                flags: f,
            },
            loaded,
        })
    }

    /// The panel's codes as the last draw read back (`Target::read_back`).
    pub fn read_back(&self) -> &[u32] {
        self.target.read_back()
    }
}
