//! The region's own unit tests. The Python side's agreement with these is
//! `tests/test_display_region.py`'s, through `wlx-peer`.

use super::*;
use std::sync::Arc;
use std::sync::atomic::AtomicBool;

fn params() -> Params {
    Params { slot_bytes: 1000, max_items: 3, ring_len: 5, refresh_mhz: 120_000 }
}

/// A fresh path in the temporary directory, removed when dropped.
struct TempPath(PathBuf);

impl TempPath {
    fn new(tag: &str) -> TempPath {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let n = NEXT.fetch_add(1, Ordering::Relaxed);
        TempPath(std::env::temp_dir().join(format!("wlx-shm-test-{}-{tag}-{n}", std::process::id())))
    }
}

impl Drop for TempPath {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}

#[test]
fn every_section_starts_on_a_line_and_the_region_is_whole_pages() {
    for slot_bytes in [1, 63, 64, 65, 4096, 100_000] {
        for max_items in [1, 7, 1000] {
            let l = Layout::of(&Params { slot_bytes, max_items, ring_len: 2000, refresh_mhz: 500_000 });
            assert_eq!(l.mode_offset, HEADER_BYTES, "the mode section follows the header");
            assert_eq!(l.client_offset, l.mode_offset + MODE_BYTES);
            for off in [
                l.mode_offset,
                l.client_offset,
                l.slot0_offset,
                l.slot1_offset,
                l.frame_offset,
                l.live_offset,
                l.tick_offset,
                l.heartbeat_offset,
                l.reports_offset,
                l.report_entries_offset,
            ] {
                assert_eq!(off % LINE, 0, "{off} in {l:?}");
            }
            assert_eq!(l.region_bytes % PAGE, 0);
            assert!(l.slot1_offset - l.slot0_offset >= l.slot_head_bytes + slot_bytes);
            assert!(l.tick_offset - l.live_offset >= max_items * 7 * 8);
            assert!(l.region_bytes >= l.report_entries_offset + 2000 * REPORT_BYTES);
        }
    }
}

#[test]
fn the_ring_holds_four_seconds_at_any_rate() {
    assert_eq!(ring_len_for(120_000), 480);
    assert_eq!(ring_len_for(240_000), 960);
    assert_eq!(ring_len_for(500_000), 2000);
    assert_eq!(ring_len_for(119_999), 480); // rounded up, never short
    assert!(ring_len_for(1_000_000) > ring_len_for(500_000));
}

#[test]
fn a_created_region_is_the_owners_alone_and_reads_back_through_attach() {
    let p = TempPath::new("mode");
    let made = Region::create(&p.0, params(), &Mode::unreported()).unwrap();
    let meta = std::fs::metadata(&p.0).unwrap();
    assert_eq!(meta.permissions().mode() & 0o777, 0o600);
    assert_eq!(meta.len(), made.layout().region_bytes);
    let seen = Region::attach(&p.0).unwrap();
    assert_eq!(seen.layout(), made.layout());
    assert_eq!(seen.instance(), made.instance());
}

#[test]
fn a_recreated_region_has_a_new_instance_and_the_old_mapping_keeps_its_own() {
    let p = TempPath::new("instance");
    let first = Region::create(&p.0, params(), &Mode::unreported()).unwrap();
    let second = Region::create(&p.0, params(), &Mode::unreported()).unwrap();
    assert_ne!(first.instance(), second.instance());
    assert!(second.instance() > first.instance());
    assert_eq!(Region::attach(&p.0).unwrap().instance(), second.instance());
}

#[test]
fn attach_refuses_a_region_that_is_not_this_builds() {
    let p = TempPath::new("refuse");
    let made = Region::create(&p.0, params(), &Mode::unreported()).unwrap();
    // Another schema: the one before the mode section (build E's Task 7).
    assert_eq!(SCHEMA, 2);
    unsafe { *(made.base.add(header::SCHEMA) as *mut u32) = 1u32.to_le() };
    let err = Region::attach(&p.0).err().expect("schema 1 attached");
    assert!(err.to_string().contains("schema 1, and this build reads schema 2"), "{err}");
    unsafe { *(made.base.add(header::SCHEMA) as *mut u32) = SCHEMA.to_le() };
    // An offset off by a line.
    let frame = made.layout().frame_offset;
    made.store(header::FRAME_OFFSET as u64, frame + 64, Ordering::Relaxed);
    let err = Region::attach(&p.0).err().expect("a moved frame block attached");
    assert!(err.to_string().contains("byte 96"), "{err}");
    made.store(header::FRAME_OFFSET as u64, frame, Ordering::Relaxed);
    // Not a region at all.
    made.store(header::MAGIC as u64, 0, Ordering::Relaxed);
    assert!(Region::attach(&p.0).is_err());
}

// ---- the seqlock ------------------------------------------------------------------------------

#[test]
fn the_sequence_is_odd_while_writing_and_even_when_done() {
    let p = TempPath::new("seq");
    let r = Region::create(&p.0, params(), &Mode::unreported()).unwrap();
    let mut copy = FrameCopy::new(r.layout());
    assert_eq!(r.frame_seq(), 0);
    assert_eq!(r.read_frame(&mut copy), FrameRead::Same, "nothing written yet");
    r.write_frame(7, 1, true, &[7.0; 21]);
    assert_eq!(r.frame_seq(), 2);
    assert_eq!(r.read_frame(&mut copy), FrameRead::New);
    assert_eq!((copy.frame, copy.generation, copy.streaming), (7, 1, true));
    assert!(copy.live.iter().all(|&v| v == 7.0));
    assert_eq!(r.read_frame(&mut copy), FrameRead::Same);

    // A writer stopped inside the block: odd, and its half-written numbers are never taken.
    let f = r.layout().frame_offset;
    r.store(f, 3, Ordering::Release);
    r.store(f + 8, 8, Ordering::Relaxed);
    r.store(r.layout().live_offset, 8.0f64.to_bits(), Ordering::Relaxed);
    let torn_before = copy.torn;
    assert_eq!(r.read_frame(&mut copy), FrameRead::Torn);
    assert_eq!(copy.torn - torn_before, READ_RETRIES as u64);
    assert_eq!(copy.frame, 7, "a torn read leaves the copy as it was");
    assert!(copy.live.iter().all(|&v| v == 7.0));

    // The writer finishes: even again, and the whole new frame is read.
    r.store(f, 4, Ordering::Release);
    assert_eq!(r.read_frame(&mut copy), FrameRead::New);
    assert_eq!(copy.frame, 8);
}

#[test]
fn a_reader_racing_a_writer_never_takes_a_torn_frame() {
    let p = TempPath::new("race");
    let r = Arc::new(Region::create(&p.0, Params { max_items: 10, ..params() }, &Mode::unreported()).unwrap());
    let n = (10 * LIVE_FIELDS.len()) as usize;
    let stop = Arc::new(AtomicBool::new(false));
    let writer = {
        let (r, stop) = (r.clone(), stop.clone());
        std::thread::spawn(move || {
            let mut live = vec![0.0; n];
            let mut frame = 0u64;
            while !stop.load(Ordering::Relaxed) {
                frame += 1;
                live.iter_mut().for_each(|v| *v = frame as f64);
                r.write_frame(frame, frame, true, &live);
            }
        })
    };
    let mut copy = FrameCopy::new(r.layout());
    let (mut new, mut last) = (0, 0);
    let deadline = Instant::now() + Duration::from_secs(10);
    // A writer at full speed leaves few clean windows, so most reads are torn and retried: what is
    // held is that no torn copy is ever taken, not how many clean ones there are.
    while new < 500 && Instant::now() < deadline {
        if r.read_frame(&mut copy) == FrameRead::New {
            new += 1;
            assert!(copy.live.iter().all(|&v| v == copy.frame as f64), "torn copy at {}", copy.frame);
            assert_eq!(copy.generation, copy.frame);
            assert!(copy.frame > last, "frames go forward");
            last = copy.frame;
        }
    }
    stop.store(true, Ordering::Relaxed);
    writer.join().unwrap();
    assert!(new >= 20, "only {new} frames read");
    assert!(copy.torn > 0, "the writer never caught the reader inside the block: nothing was tested");
}

// ---- the layout slots -------------------------------------------------------------------------

#[test]
fn generations_alternate_between_the_slots_and_the_newest_is_read() {
    let p = TempPath::new("slots");
    let r = Region::create(&p.0, params(), &Mode::unreported()).unwrap();
    assert!(r.latest_layout().is_none());
    for (want, data) in [(1u64, &b"one"[..]), (2, b"two!"), (3, b"three")] {
        assert_eq!(r.publish_layout(data).unwrap(), want);
        let (g, bytes) = r.latest_layout().unwrap();
        assert_eq!((g, bytes), (want, data));
        assert_eq!(r.slot_of(g), (want - 1) % 2);
        assert!(r.layout_current(g));
    }
    // Generation 2 is overwritten as generation 4 is filled: gone, never read as current.
    assert!(r.layout_current(2));
    let slot1 = r.layout().slot1_offset;
    r.store(slot1, 0, Ordering::Release); // the writer has begun generation 4
    assert!(!r.layout_current(2));
    assert_eq!(r.latest_layout().unwrap().0, 3, "a slot being filled is never the newest");
    assert!(r.publish_layout(&[0u8; 1001]).is_err(), "past slot_bytes");
}

#[test]
fn a_released_generation_carries_its_bytes_to_an_acquiring_reader() {
    let p = TempPath::new("acquire");
    let r = Arc::new(Region::create(&p.0, Params { slot_bytes: 4096, ..params() }, &Mode::unreported()).unwrap());
    let writer = {
        let r = r.clone();
        std::thread::spawn(move || {
            for g in 1..=5000u64 {
                let data: Vec<u8> = g.to_le_bytes().iter().copied().cycle().take(4096).collect();
                assert_eq!(r.publish_layout(&data).unwrap(), g);
            }
        })
    };
    let mut seen = 0;
    let mut checked = 0;
    while seen < 5000 {
        if let Some((g, bytes)) = r.latest_layout() {
            let copy = bytes.to_vec();
            if r.layout_current(g) {
                assert_eq!(copy.len(), 4096);
                assert!(copy.chunks(8).all(|c| c == g.to_le_bytes()), "generation {g} read with other bytes");
                checked += 1;
            }
            assert!(g >= seen, "generations go forward");
            seen = g;
        }
    }
    writer.join().unwrap();
    assert!(checked > 0);
}

// ---- the report ring --------------------------------------------------------------------------

fn report(n: u64) -> Report {
    Report {
        refresh: n + 1,
        tick: n + 1,
        frame: n,
        generation: n / 10 + 1,
        first_pixel_ns: 1_000_000 * (n + 1),
        gpu_ns: 1000 + n,
        flags: n % 64,
    }
}

#[test]
fn the_ring_index_wraps_and_an_overwritten_report_is_gone_not_read_as_old() {
    let p = TempPath::new("ring");
    let r = Region::create(&p.0, params(), &Mode::unreported()).unwrap(); // ring_len 5
    for n in 0..12 {
        r.push_report(report(n));
    }
    assert_eq!(r.reports_written(), 12);
    assert_eq!(r.entry_offset(0), r.entry_offset(5));
    assert_eq!(r.entry_offset(11), r.layout().report_entries_offset + REPORT_BYTES);
    for n in 0..7 {
        assert_eq!(r.report(n), None, "report {n} was overwritten");
    }
    for n in 7..12 {
        assert_eq!(r.report(n), Some(report(n)));
    }
    assert_eq!(r.report(12), None, "not written yet");
}

#[test]
fn a_reports_first_pixel_is_written_later_into_its_entry_alone() {
    // Build E's Task 8: `direct` pushes a report at the present and its first pixel's time when the
    // driver's timing for it arrives, a few refreshes on.
    let p = TempPath::new("first-pixel");
    let r = Region::create(&p.0, params(), &Mode::unreported()).unwrap(); // ring_len 5
    let pending = |n: u64| Report { first_pixel_ns: 0, ..report(n) };
    for n in 0..3 {
        r.push_report(pending(n));
    }
    assert!(r.set_first_pixel(1, 777));
    assert_eq!(r.report(1), Some(Report { first_pixel_ns: 777, ..pending(1) }), "only its first pixel changed");
    assert_eq!(r.report(0), Some(pending(0)), "its neighbors untouched");
    assert_eq!(r.report(2), Some(pending(2)));
    assert!(!r.set_first_pixel(3, 5), "a report not pushed yet is not written");
    assert_eq!(r.reports_written(), 3);
    for n in 3..9 {
        r.push_report(pending(n));
    }
    assert!(!r.set_first_pixel(1, 9), "the ring has moved on past report 1");
    assert_eq!(r.report(6), Some(pending(6)), "and its entry, now report 6's, is untouched");
    assert!(r.set_first_pixel(8, 42));
    assert_eq!(Region::attach(&p.0).unwrap().report(8).unwrap().first_pixel_ns, 42, "read by another mapping");
}

// ---- the heartbeat and the tick ---------------------------------------------------------------

#[test]
fn the_heartbeat_reads_back() {
    let p = TempPath::new("beat");
    let r = Region::create(&p.0, params(), &Mode::unreported()).unwrap();
    assert_eq!(r.heartbeat_ns(), 0);
    r.beat(123_456_789);
    assert_eq!(Region::attach(&p.0).unwrap().heartbeat_ns(), 123_456_789);
}

#[test]
fn a_tick_wait_times_out_when_nothing_ticks() {
    let p = TempPath::new("timeout");
    let r = Region::create(&p.0, params(), &Mode::unreported()).unwrap();
    let start = Instant::now();
    assert_eq!(r.wait_tick(0, Duration::from_millis(100)), None);
    let waited = start.elapsed();
    assert!(waited >= Duration::from_millis(100) && waited < Duration::from_millis(600), "{waited:?}");
    r.post_tick(1);
    assert_eq!(r.wait_tick(0, Duration::from_millis(100)), Some(1));
}

#[cfg(target_os = "linux")]
#[test]
fn a_tick_wakes_exactly_the_waiters_there_are() {
    let p = TempPath::new("futex");
    let r = Arc::new(Region::create(&p.0, params(), &Mode::unreported()).unwrap());
    assert_eq!(r.post_tick(1), 0, "nobody waits yet");
    let waiters: Vec<_> = (0..2)
        .map(|_| {
            let r = r.clone();
            std::thread::spawn(move || r.wait_tick(1, Duration::from_secs(5)))
        })
        .collect();
    // Both are inside FUTEX_WAIT well before this, on any machine this runs on.
    std::thread::sleep(Duration::from_millis(300));
    assert_eq!(r.post_tick(2), 2);
    for w in waiters {
        assert_eq!(w.join().unwrap(), Some(2));
    }
    assert_eq!(r.post_tick(3), 0);
}

#[test]
fn a_generation_is_read_from_its_own_slot_while_it_stands() {
    let path = TempPath::new("layout-of");
    let region = Region::create(&path.0, params(), &Mode::unreported()).unwrap();
    assert_eq!((region.newest_generation(), region.layout_of(0), region.layout_of(1)), (0, None, None));
    region.publish_layout(b"one").unwrap();
    region.publish_layout(b"two").unwrap();
    assert_eq!(region.newest_generation(), 2);
    // Both stand, each in its own slot; the one before them is gone.
    assert_eq!(region.layout_of(1), Some(&b"one"[..]));
    assert_eq!(region.layout_of(2), Some(&b"two"[..]));
    region.publish_layout(b"three").unwrap();
    assert_eq!(region.layout_of(1), None, "generation 1's slot now holds 3");
    assert_eq!(region.layout_of(3), Some(&b"three"[..]));
    assert_eq!(region.layout_of(4), None);
}

#[test]
fn the_clock_is_monotonic_and_a_spin_waits_until_its_moment() {
    let a = clock::now_ns();
    let target = a + 2_000_000;
    clock::spin_until_ns(target);
    let b = clock::now_ns();
    assert!(b >= target, "{b} < {target}");
    clock::sleep_until_ns(b + 1_000_000);
    assert!(clock::now_ns() >= b + 1_000_000);
    // A moment already past returns at once.
    clock::spin_until_ns(a);
    clock::sleep_until_ns(a);
}

#[test]
fn a_process_is_alive_until_it_is_gone() {
    assert!(clock::process_alive(std::process::id() as u64));
    assert!(!clock::process_alive(0));
    let mut child = std::process::Command::new("sleep").arg("30").spawn().unwrap();
    let pid = child.id() as u64;
    assert!(clock::process_alive(pid));
    child.kill().unwrap();
    child.wait().unwrap();
    assert!(!clock::process_alive(pid), "a reaped process is gone");
}

// ---- the mode section (SCHEMA 2; build E's Task 7) -----------------------------------------------

fn a_mode() -> Mode {
    Mode {
        width_px: 3840,
        height_px: 2160,
        format: "a2b10g10r10".into(),
        bits: 10,
        dithered: false,
        variable_refresh: Some(false),
        panel: Some("AUS PG27UCDM 0123".into()),
        present_timing: true,
        development: false,
        output_table: "identity".into(),
        gpu: "llvmpipe (LLVM 20.1.2, 256 bits)".into(),
        driver: "0.0.1 µ".into(),
    }
}

#[test]
fn the_mode_written_at_create_reads_back_through_attach() {
    let p = TempPath::new("mode-section");
    for m in [
        a_mode(),
        Mode::unreported(),
        Mode { variable_refresh: Some(true), dithered: true, bits: 8, development: true, present_timing: false, ..a_mode() },
        Mode { variable_refresh: None, panel: None, ..a_mode() },
    ] {
        let made = Region::create(&p.0, params(), &m).unwrap();
        assert_eq!(made.mode().unwrap(), m);
        assert_eq!(Region::attach(&p.0).unwrap().mode().unwrap(), m);
    }
    // A text of exactly the most the section holds is kept whole.
    let long = "x".repeat(MODE_TEXT_BYTES as usize);
    let m = Mode { gpu: long.clone(), ..a_mode() };
    Region::create(&p.0, params(), &m).unwrap();
    assert_eq!(Region::attach(&p.0).unwrap().mode().unwrap().gpu, long);
}

#[test]
fn a_mode_text_too_long_or_empty_is_refused_never_cut() {
    let p = TempPath::new("mode-long");
    let long = "x".repeat(MODE_TEXT_BYTES as usize + 1);
    let err = Region::create(&p.0, params(), &Mode { gpu: long, ..a_mode() }).err().expect("cut");
    assert!(err.to_string().contains("gpu is 249 bytes") && err.to_string().contains("never cut"), "{err}");
    let err = Region::create(&p.0, params(), &Mode { format: String::new(), ..a_mode() }).err().expect("empty");
    assert!(err.to_string().contains("format is a word"), "{err}");
    let err = Region::create(&p.0, params(), &Mode { panel: Some(String::new()), ..a_mode() }).err().expect("empty panel");
    assert!(err.to_string().contains("panel is a word"), "{err}");
    assert!(!p.0.exists(), "nothing is made for a refused mode");
}

#[test]
fn attach_refuses_a_mode_section_this_build_did_not_write() {
    let p = TempPath::new("mode-refuse");
    let made = Region::create(&p.0, params(), &a_mode()).unwrap();
    let at = made.layout().mode_offset;
    made.store(at + mode::FLAGS, 1 << 3, Ordering::Relaxed);
    let err = Region::attach(&p.0).err().expect("an unknown flag attached");
    assert!(err.to_string().contains("flags 0x8"), "{err}");
    made.store(at + mode::FLAGS, 0, Ordering::Relaxed);
    made.store(at + mode::VARIABLE_REFRESH, 3, Ordering::Relaxed);
    let err = Region::attach(&p.0).err().expect("variable refresh 3 attached");
    assert!(err.to_string().contains("variable refresh 3"), "{err}");
    made.store(at + mode::VARIABLE_REFRESH, mode::VRR_OFF, Ordering::Relaxed);
    made.store(at + mode::TEXTS, MODE_TEXT_BYTES + 1, Ordering::Relaxed);
    let err = Region::attach(&p.0).err().expect("a text past its room attached");
    assert!(err.to_string().contains("format 249 bytes"), "{err}");
    made.store(at + mode::TEXTS, 0, Ordering::Relaxed);
    let err = Region::attach(&p.0).err().expect("an empty format attached");
    assert!(err.to_string().contains("format is a word"), "{err}");
    made.store(at + mode::TEXTS, 2, Ordering::Relaxed);
    unsafe { *made.base.add((at + mode::TEXTS + 8) as usize) = 0xff };
    let err = Region::attach(&p.0).err().expect("a format not UTF-8 attached");
    assert!(err.to_string().contains("not UTF-8"), "{err}");
    // The header's own word for the section's place is held too.
    made.store(header::MODE_OFFSET as u64, at + 64, Ordering::Relaxed);
    let err = Region::attach(&p.0).err().expect("a moved mode section attached");
    assert!(err.to_string().contains("byte 144"), "{err}");
}

#[test]
fn the_report_flags_are_one_bit_each_as_the_python_side_reads_them() {
    // `wl_xcon/shm.py`'s LATE..REFUSED, 1 to 64 (`tests/test_display_region.py` holds those).
    let bits = [flags::LATE, flags::NO_TIMING, flags::FLIP, flags::TASK, flags::IDLE, flags::QUIET, flags::REFUSED];
    assert_eq!(bits, [1, 2, 4, 8, 16, 32, 64]);
}
