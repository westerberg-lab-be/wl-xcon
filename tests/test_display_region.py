"""The display's shared-memory region, from both sides (ADR-0013; build E's Task 1).

`wl_xcon/shm.py` is the rig service's side and `display/shm/` (`wlx_shm`) the display's; the test
peer `display/peer/` (`wlx-peer`) plays the display here, one command at a time. Every test marked
`display` needs Linux on x86-64 and the built binaries: `tests/conftest.py` deselects them elsewhere,
and requires them under `WLX_REQUIRE_DISPLAY` (CI's Linux runners, wh-dws0). The tests below the
platform line run everywhere.

Each test makes its own region, under `/dev/shm` where there is one, never at `shm.PATH`.
"""

from __future__ import annotations

import dataclasses
import errno
import fcntl
import gc
import json
import mmap
import os
import re
import stat
import subprocess
import sys
import textwrap
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from wl_xcon import screen, shm

ROOT = Path(__file__).resolve().parents[1]

display = pytest.mark.display

#: Two slot sizes, small and the size of a busy screen's layout, and three rates (the PI's desktop,
#: the rig, the 500 Hz stretch).
RATES_MHZ = (120_000, 240_000, 500_000)
SLOT_SIZES = (4096, 1 << 20)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def region_path():
    """A fresh region path, removed afterwards with anything a create left beside it."""
    base = Path("/dev/shm") if Path("/dev/shm").is_dir() else Path(os.environ.get("TMPDIR", "/tmp"))
    path = base / f"wlx-display-test-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    yield str(path)
    for leftover in base.glob(path.name + "*"):
        leftover.unlink(missing_ok=True)


@pytest.fixture
def peer(display_binary):
    """`peer("create", "--path", p, ...)`: run `wlx-peer` to its end; its JSON lines."""
    binary = str(display_binary("wlx-peer"))

    def run(*args, timeout=30):
        done = subprocess.run([binary, *map(str, args)], capture_output=True, text=True,
                              timeout=timeout)
        lines = [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
        assert done.returncode == 0, (done.returncode, lines, done.stderr)
        return lines

    run.binary = binary
    return run


def _params_args(p: shm.Params) -> list:
    return ["--slot-bytes", p.slot_bytes, "--max-items", p.max_items, "--ring-len", p.ring_len,
            "--refresh-mhz", p.refresh_mhz]


def _params(slot_bytes=4096, max_items=8, refresh_mhz=120_000) -> shm.Params:
    return shm.Params(slot_bytes, max_items, shm.ring_len_for(refresh_mhz), refresh_mhz)


def _created(peer, path, p: shm.Params) -> dict:
    (made,) = peer("create", "--path", path, *_params_args(p))
    return made


def _start(peer, *args) -> subprocess.Popen:
    return subprocess.Popen([peer.binary, *map(str, args)], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


def _report(n: int) -> tuple:
    """What `wlx-peer write-reports` writes as report number `n` (from 0), in `COLUMNS` order."""
    return (n + 1, n + 1, n, n // 10 + 1, 1_000_000 * (n + 1), 1000 + n, n % 64)


def _rows(buf: shm.ReportBuffer) -> list[tuple]:
    columns = [getattr(buf, name) for name in shm.ReportBuffer.COLUMNS]
    return [tuple(int(c[i]) for c in columns) for i in range(buf.count)]


# ---------------------------------------------------------------------------
# Both sides: the layout, the slots, the seqlock, the tick, the ring, the lock, the instance
# ---------------------------------------------------------------------------


@display
@pytest.mark.parametrize("refresh_mhz", RATES_MHZ)
@pytest.mark.parametrize("slot_bytes", SLOT_SIZES)
def test_python_and_rust_agree_on_the_layout(peer, refresh_mhz, slot_bytes):
    for max_items in (1, 7, 300):
        p = shm.Params(slot_bytes, max_items, shm.ring_len_for(refresh_mhz), refresh_mhz)
        rust, ring = peer("layout", "--json", *_params_args(p))
        assert rust == shm.layout(p).as_dict()
        assert ring == {"ring_len_for": shm.ring_len_for(refresh_mhz)}


@display
def test_the_region_is_the_rig_users_alone(peer, region_path):
    p = _params()
    lay = shm.layout(p)
    for make in ("rust", "python"):
        if make == "rust":
            _created(peer, region_path, p)
        else:
            shm.Region.create(region_path, p).close()
        st = os.stat(region_path)
        assert stat.S_IMODE(st.st_mode) == 0o600, make
        assert st.st_uid == os.getuid(), make
        assert st.st_size == lay.region_bytes, make
        head = Path(region_path).read_bytes()[:shm.HEADER_BYTES]
        assert head[:8] == shm.MAGIC == b"WLXDISP\0"
        # Schema 2 since build E's Task 7: the mode section.
        assert int.from_bytes(head[8:12], "little") == shm.SCHEMA == 2
        assert int.from_bytes(head[16:24], "little") == lay.region_bytes
        assert not list(Path(region_path).parent.glob(Path(region_path).name + ".new-*")), \
            "the temporary name is renamed into place, not left beside it"

    # A region someone opened to others is refused, with the mode in the sentence.
    os.chmod(region_path, 0o644)
    with pytest.raises(shm.RegionRefused, match=r"open to others \(mode 0644\).*rig user's alone"):
        shm.Region.attach(region_path)


@display
def test_a_layout_published_by_python_is_read_by_rust_and_the_reverse(peer, region_path):
    """Rust makes the region and Python publishes into it; then Python makes it, in the display's
    place, and Rust attaches to read. Either way the bytes arrive whole, generations count 1, 2, 3
    and the slots alternate."""
    layouts = (b"\x93\x01\x02\x03", b"the second layout", bytes(range(256)) * 12)
    p = _params()
    for made_by in ("rust", "python"):
        if made_by == "rust":
            _created(peer, region_path, p)
            region = shm.Region.attach(region_path)
        else:
            region = shm.Region.create(region_path, p)
        try:
            for generation, data in enumerate(layouts, start=1):
                assert region.publish_layout(data) == generation
                (seen,) = peer("read-layout-bytes", "--path", region_path)
                assert seen["generation"] == generation, made_by
                assert seen["slot"] == (generation - 1) % 2, made_by
                assert seen["length"] == len(data)
                assert bytes.fromhex(seen["hex"]) == data, made_by
        finally:
            region.close()


@display
def test_a_stale_generation_is_never_read_as_new(peer, region_path):
    """The reader holds generation 2. Bytes written into the other slot, as a writer does before it
    publishes, are not read: neither over the old generation they replace, nor as a new one, and a
    slot whose generation the writer has zeroed is never the newest."""
    p = _params()
    lay = shm.layout(p)
    _created(peer, region_path, p)
    with shm.Region.attach(region_path) as region:
        region.publish_layout(b"generation one")
        region.publish_layout(b"generation two")
        inactive = lay.slot_offset(3)
        assert inactive == lay.slot0_offset
        with open(region_path, "r+b") as f, mmap.mmap(f.fileno(), lay.region_bytes) as raw:
            data = inactive + lay.slot_head_bytes
            raw[data:data + 15] = b"not yet a third"
            raw[inactive + 8:inactive + 16] = (15).to_bytes(8, "little")
            (seen,) = peer("read-layout-bytes", "--path", region_path)
            assert (seen["generation"], bytes.fromhex(seen["hex"])) == (2, b"generation two")
            (none,) = peer("read-layout-bytes", "--path", region_path, "--after", 2,
                           "--timeout-s", 0.2)
            assert none == {"generation": None, "latest": 2}

            raw[inactive:inactive + 8] = bytes(8)  # the writer has begun: generation 0
            (seen,) = peer("read-layout-bytes", "--path", region_path)
            assert (seen["generation"], bytes.fromhex(seen["hex"])) == (2, b"generation two")
        assert region.publish_layout(b"generation three") == 3
        (seen,) = peer("read-layout-bytes", "--path", region_path, "--after", 2)
        assert (seen["generation"], bytes.fromhex(seen["hex"])) == (3, b"generation three")


@display
def test_a_torn_frame_is_never_used(peer, region_path):
    """Python writes frames as fast as it can, every live number equal to the frame's number, while
    Rust reads. Every copy Rust takes is one frame whole; the copies it saw torn were retried, and
    it says how many. (A writer at full speed, one frame every few microseconds, starves the reader
    of clean windows, which a real one, once a refresh, does not: so the copies are counted, and
    the test asks for enough of them to judge, not for every frame.)"""
    p = _params(max_items=64)
    _created(peer, region_path, p)
    with shm.Region.attach(region_path) as region:
        live = np.frombuffer(region.live(), dtype=np.float64)
        assert live.shape == (64 * len(shm.LIVE_FIELDS),)
        # A line a copy, into a file: a pipe nobody reads until the end would fill and stop it.
        lines_file = Path(region_path + ".frames")
        with open(lines_file, "w") as sink:
            reader = subprocess.Popen(
                [peer.binary, "read-frames", "--path", region_path, "--count", "2000",
                 "--timeout-s", "20"], stdout=sink, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 10
            while not lines_file.read_text().startswith('{"ready":true') and reader.poll() is None:
                assert time.monotonic() < deadline, "the reader never said it was ready"
                time.sleep(0.01)
            frame = 0
            deadline = time.monotonic() + 60
            while reader.poll() is None and time.monotonic() < deadline:
                frame += 1
                live[:] = frame
                region.write_frame(frame, 1, True)
            _, err = reader.communicate(timeout=30)
        finally:
            reader.kill()
    lines = [json.loads(line) for line in lines_file.read_text().splitlines()]
    assert lines.pop(0)["ready"] is True
    done = lines.pop()
    assert done["done"] is True, (done, err)
    torn = [line for line in lines if not line["min"] == line["max"] == line["frame"]]
    assert not torn, f"{len(torn)} of {len(lines)} copies mixed two frames, the first {torn[0]}"
    frames = [line["frame"] for line in lines]
    assert frames == sorted(set(frames)), "each copy a later frame than the last"
    assert all(line["generation"] == 1 and line["streaming"] is True for line in lines)
    assert done["new"] == len(lines) >= 200, done
    assert done["retries"] > 0, "the writer never caught the reader inside the block: nothing tested"


@display
def test_the_tick_wakes_a_waiting_writer(peer, region_path):
    _created(peer, region_path, _params())
    with shm.Region.attach(region_path) as region:
        ticker = _start(peer, "post-ticks", "--path", region_path, "--hz", 100, "--count", 3,
                        "--delay-s", 0.3)
        try:
            start = time.monotonic()
            assert region.wait_tick(0, 5.0) == 1
            waited = time.monotonic() - start
            assert 0.2 < waited < 3.0, waited
            assert region.wait_tick(1, 2.0) == 2
            assert region.wait_tick(2, 2.0) == 3
            out, _ = ticker.communicate(timeout=10)
        finally:
            ticker.kill()
        ticks = [json.loads(line) for line in out.splitlines()]
        assert [t["tick"] for t in ticks] == [1, 2, 3]
        assert ticks[0]["woken"] >= 1, "the first tick found no one asleep on the futex"
        assert region.tick() == 3
        # A tick already past `after` returns at once.
        assert region.wait_tick(2, 0.0) == 3


@display
def test_a_tick_wait_times_out_when_nothing_ticks(peer, region_path):
    _created(peer, region_path, _params())
    with shm.Region.attach(region_path) as region:
        for timeout_s in (0.05, 0.2):
            start = time.monotonic()
            assert region.wait_tick(0, timeout_s) == -1
            waited = time.monotonic() - start
            assert timeout_s <= waited < timeout_s + 0.05, (timeout_s, waited)


@display
def test_reports_are_read_in_order_across_the_rings_wrap(peer, region_path):
    """At each rate's ring length: read in batches across three wraps, every report once, in order,
    none lost; then fall more than a ring behind, and what was overwritten is counted lost, never
    read as an old report."""
    lengths = [shm.ring_len_for(r) for r in RATES_MHZ]
    assert lengths == sorted(set(lengths)), "the ring grows with the rate"
    for refresh_mhz in RATES_MHZ:
        p = _params(refresh_mhz=refresh_mhz)
        ring = p.ring_len
        _created(peer, region_path, p)
        with shm.Region.attach(region_path) as region:
            buf = shm.ReportBuffer(ring)
            since = 0
            batch = ring * 2 // 3
            for _ in range(5):  # 5 × 2/3 of a ring: past three wraps
                peer("write-reports", "--path", region_path, "--count", batch)
                cursor = region.read_reports(since, buf)
                assert (buf.count, buf.lost) == (batch, 0)
                assert _rows(buf) == [_report(n) for n in range(since, since + batch)]
                assert cursor == since + batch
                since = cursor
            (written,) = peer("write-reports", "--path", region_path, "--count", ring + 7)
            cursor = region.read_reports(since, buf)
            assert buf.lost == 7
            assert buf.count == ring
            assert _rows(buf) == [_report(n) for n in range(since + 7, since + 7 + ring)]
            assert cursor == written["written"] == since + ring + 7
            assert region.read_reports(cursor, buf) == cursor and buf.count == 0


@display
def test_a_first_pixel_written_after_its_report_reads_as_not_yet_known_until_it_arrives(peer, region_path):
    """ADR-0013, amended 2026-11-24 (build E's Task 8): `direct` pushes each report before the next
    tick and writes its first pixel out into it a few refreshes later (`Region::set_first_pixel`). A
    report read before then reads 0 there, which `first_pixel_known` says is no time; once written, the
    time reads in that report alone, every other field and the entry's sequence untouched. A report not
    yet pushed, or one the ring has moved past, takes no time."""
    p = _params()
    ring = p.ring_len
    _created(peer, region_path, p)
    with shm.Region.attach(region_path) as region:
        buf = shm.ReportBuffer(ring)
        peer("write-reports", "--path", region_path, "--count", 5, "--first-pixel", "false")
        assert region.read_reports(0, buf) == 5 and (buf.count, buf.lost) == (5, 0)
        assert buf.first_pixel_known().tolist() == [False] * 5
        assert buf.first_pixel_ns[:5].tolist() == [shm.FIRST_PIXEL_UNKNOWN] * 5
        # The driver's times for the first three arrive; the last two are still to come.
        for n in range(3):
            assert peer("first-pixel", "--path", region_path, "--report", n,
                        "--ns", 7_000_000_000 + n) == [{"written": True}]
        assert region.read_reports(0, buf) == 5 and (buf.count, buf.lost) == (5, 0)
        assert buf.first_pixel_known().tolist() == [True, True, True, False, False]
        assert buf.first_pixel_ns[:5].tolist() == [7_000_000_000, 7_000_000_001, 7_000_000_002, 0, 0]
        assert [row[:4] + row[5:] for row in _rows(buf)] == [
            r[:4] + r[5:] for r in (_report(n) for n in range(5))]
        # Not yet pushed: nothing written.
        assert peer("first-pixel", "--path", region_path, "--report", 5, "--ns", 1) == [{"written": False}]
        # The ring moves past report 2 (its entry now holds report 2 + ring): nothing written there.
        peer("write-reports", "--path", region_path, "--count", ring, "--first-pixel", "false")
        assert peer("first-pixel", "--path", region_path, "--report", 2, "--ns", 1) == [{"written": False}]
        assert region.read_reports(5, buf) == 5 + ring and (buf.count, buf.lost) == (ring, 0)
        assert not buf.first_pixel_known().any(), "no time landed in a later report"


def test_a_first_pixel_of_0_is_not_yet_known_and_never_a_time():
    """`ReportBuffer.first_pixel_known`: the last read's rows whose first pixel out is a time; 0
    (`FIRST_PIXEL_UNKNOWN`) is none, and rows past `count` are not the read's."""
    buf = shm.ReportBuffer(6)
    assert shm.FIRST_PIXEL_UNKNOWN == 0
    assert buf.first_pixel_known().tolist() == [], "nothing read yet"
    buf.first_pixel_ns[:] = [5, 0, 9, 0, 3, 4]
    buf.count = 4
    assert buf.first_pixel_known().tolist() == [True, False, True, False]


@display
def test_a_second_client_is_refused(peer, region_path):
    """Review Focus 3: a second rig service, or a demo, is refused with a sentence naming the one
    that holds the region, and the first goes on untouched. A holder that dies releases it."""
    _created(peer, region_path, _params())
    lay = shm.layout(_params())
    first = shm.Region.attach(region_path)
    try:
        with pytest.raises(shm.RegionRefused, match=rf"held by another client, process {os.getpid()} "
                                                    r"\(.*\).*this one is refused"):
            shm.Region.attach(region_path)
        demo = subprocess.run(
            [sys.executable, "-c", textwrap.dedent(f"""
                from wl_xcon import shm
                try:
                    shm.Region.attach({region_path!r})
                except shm.RegionRefused as refused:
                    print(refused)
                """)], capture_output=True, text=True, timeout=30, cwd=ROOT)
        assert f"process {os.getpid()} (" in demo.stdout, (demo.stdout, demo.stderr)
        # The first client is untouched: its pid stands, and what it publishes arrives.
        holder = int.from_bytes(Path(region_path).read_bytes()[lay.client_offset:][:8], "little")
        assert holder == os.getpid()
        generation = first.publish_layout(b"still mine")
        (seen,) = peer("read-layout-bytes", "--path", region_path)
        assert (seen["generation"], bytes.fromhex(seen["hex"])) == (generation, b"still mine")
    finally:
        first.close()

    # Closed, the lock is free; and a client that dies holding it frees it too.
    shm.Region.attach(region_path).close()
    holder = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(f"""
            import sys, time
            from wl_xcon import shm
            region = shm.Region.attach({region_path!r})
            print("holding", flush=True)
            time.sleep(60)
            """)], stdout=subprocess.PIPE, text=True, cwd=ROOT)
    try:
        assert holder.stdout.readline().strip() == "holding"
        with pytest.raises(shm.RegionRefused, match=rf"process {holder.pid} \(\S*python"):
            shm.Region.attach(region_path)
    finally:
        holder.kill()
        holder.wait(timeout=10)
    _attached_once_released(region_path).close()


#: How long a killed client's lock is given to come free after the process is reaped.
_RELEASE_S = 2.0


def _attached_once_released(path: str) -> shm.Region:
    """**`Region.attach`, once a client killed holding the region has let it go** (build E's Task
    7c): the kernel frees a killed process's `flock` as it closes the process's files, and on
    wh-dws0 (Fedora 44, kernel 7.2.8) a client with more threads than one (numpy's OpenBLAS starts
    one per core) was seen still holding it a moment after `wait` had reaped it, never with one
    thread. So the attach is asked again until `_RELEASE_S` has passed; a lock never freed is
    still the refusal, raised."""
    deadline = time.monotonic() + _RELEASE_S
    while True:
        try:
            return shm.Region.attach(path)
        except shm.RegionRefused as refused:
            if "is held by another client" not in str(refused) or time.monotonic() >= deadline:
                raise
            time.sleep(0.001)


@display
def test_a_recreated_region_has_a_new_instance(peer, region_path):
    """A restarted display makes a new region at the same path: a new instance, while the old
    mapping still reads the instance it was, and the new region takes a client although the old
    client has not let go of the old one."""
    p = _params()
    made = _created(peer, region_path, p)
    old = shm.Region.attach(region_path)
    try:
        assert old.instance == made["instance"]
        old.publish_layout(b"before the restart")
        again = _created(peer, region_path, p)
        assert again["instance"] != made["instance"]
        assert old.instance == made["instance"], "the old mapping reads the region it maps"
        with shm.Region.attach(region_path) as new:
            assert new.instance == again["instance"]
            assert new.generation == 0, "the new region's generations start afresh"
        python_made = shm.Region.create(region_path, p)
        try:
            assert python_made.instance not in (made["instance"], again["instance"])
        finally:
            python_made.close()
    finally:
        old.close()


# ---------------------------------------------------------------------------
# Everywhere: the platform, the parameters, the layout's own shape
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("system, machine", [("Darwin", "arm64"), ("Linux", "aarch64"),
                                             ("Windows", "AMD64"), ("Darwin", "x86_64")])
def test_shm_refuses_off_linux_or_x86_64(monkeypatch, tmp_path, system, machine):
    monkeypatch.setattr(shm.platform, "system", lambda: system)
    monkeypatch.setattr(shm.platform, "machine", lambda: machine)
    sentence = (rf"runs only on Linux on x86-64.*x86-64's store order \(ADR-0013\).*"
                rf"this computer is {system} on {machine}")
    for opening in (lambda: shm.Region.attach(str(tmp_path / "region")),
                    lambda: shm.Region.create(str(tmp_path / "region"), _params())):
        with pytest.raises(Exception) as refused:
            opening()
        assert isinstance(refused.value, shm.Unsupported), refused.value
        assert re.search(sentence, str(refused.value)), refused.value
    assert not list(tmp_path.iterdir()), "refused before anything was made"


def test_this_computer_is_refused_unless_it_is_linux_on_x86_64(tmp_path):
    import platform

    if platform.system() == "Linux" and platform.machine() == "x86_64":
        pytest.skip("this computer runs the region; the display tests above hold it")
    with pytest.raises(shm.Unsupported, match="runs only on Linux on x86-64"):
        shm.Region.attach(str(tmp_path / "region"))


@pytest.mark.parametrize("field", ["slot_bytes", "max_items", "ring_len", "refresh_mhz"])
@pytest.mark.parametrize("value", [0, -1, 2.5, True, 1 << 41])
def test_a_region_parameter_is_a_positive_whole_number(field, value):
    good = dataclasses.asdict(_params())
    with pytest.raises(ValueError, match=rf"^{field} "):
        shm.Params(**{**good, field: value})


def test_the_ring_holds_four_seconds_at_every_rate():
    assert [shm.ring_len_for(r) for r in RATES_MHZ] == [480, 960, 2000]
    assert shm.ring_len_for(119_999) == 480, "rounded up, never short"
    assert shm.ring_len_for(1) == 1


@pytest.mark.parametrize("slot_bytes", [1, 63, 64, 65, *SLOT_SIZES])
@pytest.mark.parametrize("max_items", [1, 7, 300])
def test_every_section_has_its_own_lines_and_the_region_is_whole_pages(slot_bytes, max_items):
    p = shm.Params(slot_bytes, max_items, 2000, 500_000)
    lay = shm.layout(p)
    sections = [("header", 0, shm.HEADER_BYTES), ("client", lay.client_offset, shm.LINE),
                ("slot0", lay.slot0_offset, lay.slot_head_bytes + slot_bytes),
                ("slot1", lay.slot1_offset, lay.slot_head_bytes + slot_bytes),
                ("frame", lay.frame_offset, lay.frame_head_bytes + max_items * 7 * 8),
                ("tick", lay.tick_offset, 16), ("heartbeat", lay.heartbeat_offset, 8),
                ("reports", lay.reports_offset, shm.LINE + 2000 * shm.REPORT_BYTES)]
    for (name, start, size), (after, next_start, _) in zip(sections, sections[1:] + [("end", lay.region_bytes, 0)]):
        assert start % shm.LINE == 0, name
        assert start + size <= next_start, f"{name} runs into {after}"
    assert lay.live_offset == lay.frame_offset + lay.frame_head_bytes
    assert lay.report_entries_offset == lay.reports_offset + shm.LINE
    assert lay.region_bytes % shm.PAGE == 0
    assert lay.slot_offset(1) == lay.slot_offset(3) == lay.slot0_offset
    assert lay.slot_offset(2) == lay.slot_offset(4) == lay.slot1_offset
    assert lay.params() == p


def test_the_live_fields_are_the_numbers_an_item_changes_frame_to_frame():
    """`at_left` and `at_right` each two numbers, `orientation` and `opacity` from `screen.Item`, and a
    `ResolvedGrating`'s `phase`; Task 2 holds the frame block's contents to them."""
    items = {f.name for f in dataclasses.fields(screen.Item)}
    grating = {f.name for f in dataclasses.fields(screen.ResolvedGrating)}
    assert shm.LIVE_FIELDS == ("at_left_x", "at_left_y", "at_right_x", "at_right_y", "orientation",
                               "opacity", "phase")
    assert {"at_left", "at_right", "orientation", "opacity"} <= items
    assert "phase" in grating


def test_a_report_buffer_is_made_once_with_its_columns():
    buf = shm.ReportBuffer(5)
    for name in shm.ReportBuffer.COLUMNS:
        column = getattr(buf, name)
        assert column.shape == (5,) and column.dtype == np.int64, name
    assert (buf.count, buf.lost) == (0, 0)
    flags = [shm.LATE, shm.NO_TIMING, shm.FLIP, shm.TASK, shm.IDLE, shm.QUIET, shm.REFUSED]
    assert flags == [1, 2, 4, 8, 16, 32, 64]
    assert shm.ReportBuffer.QUIET == shm.QUIET and shm.ReportBuffer.REFUSED == shm.REFUSED
    with pytest.raises(ValueError):
        shm.ReportBuffer(0)


def _futex_failing(monkeypatch, err: int) -> SimpleNamespace:
    """A region as `Region.wait_tick` reads it, the tick never passing 0, whose every futex wait
    fails with `err`: no `/dev/shm`, no peer, no Linux (build E's sweep fix; `_tick_failed` was
    reached by no test CI runs)."""
    monkeypatch.setattr(shm.ctypes, "get_errno", lambda: err)
    return SimpleNamespace(_tick=[0, 0], _tick32=[0], _timespec=[0, 0], _tick_address=0,
                           _syscall=lambda *args: -1)


def test_a_futex_error_that_is_no_wake_refuses_the_wait_with_its_errno(monkeypatch):
    """**A futex wait that fails other than by a wake raises** (`shm._tick_failed`): an `OSError`
    with the error's number and a sentence naming the display's tick, never a wait that spins to
    its timeout as though nothing ticked."""
    region = _futex_failing(monkeypatch, errno.EFAULT)

    with pytest.raises(OSError) as refused:
        shm.Region.wait_tick(region, 0, 5.0)

    assert refused.value.errno == errno.EFAULT
    assert str(refused.value) == (f"[Errno {errno.EFAULT}] waiting on the display's tick: "
                                  f"{os.strerror(errno.EFAULT)}")


@pytest.mark.parametrize("woken", [errno.EAGAIN, errno.EINTR, errno.ETIMEDOUT])
def test_a_futex_wait_ended_by_a_wake_waits_on_to_its_timeout(monkeypatch, woken):
    """What a futex wait may end with besides a wake (the word moved, a signal, the timeout) is
    no failure: the wait goes on, and with no tick returns `-1` at its timeout."""
    region = _futex_failing(monkeypatch, woken)

    assert shm.Region.wait_tick(region, 0, 0.02) == -1


def _mapped_here(tmp_path) -> tuple[shm.Region, mmap.mmap]:
    """A region mapped as `Region.attach` maps it, over a plain file of the layout's size, its
    client lock taken and its client word this process's: no `/dev/shm`, no peer, no Linux (build
    E's second sweep fix; `heartbeat_ns`, `__exit__` and `__del__` were checked by no test CI
    runs). Returns the region and its mapping, to read once the region has let it go."""
    lay = shm.layout(_params())
    path = str(tmp_path / "region")
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    os.ftruncate(fd, lay.region_bytes)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    mm = mmap.mmap(fd, lay.region_bytes, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
    region = shm.Region(path, fd, mm, lay, client=True, mode=dict(shm.PEER_MODE))
    region._client_word[0] = os.getpid()
    return region, mm


def _released(region_path: str, lay: shm.Layout) -> bool:
    """Whether the client has let the region go: its client word 0 and its lock free to take."""
    fd = os.open(region_path, os.O_RDWR)
    try:
        if int.from_bytes(os.pread(fd, 8, lay.client_offset), "little") != 0:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True
    finally:
        os.close(fd)


def test_the_heartbeat_is_the_displays_word_at_its_offset(tmp_path):
    """**`heartbeat_ns` reads the display's last refresh time from the heartbeat line**: 0 before
    the display has written one, and then the nanoseconds it wrote, whole, at the layout's
    `heartbeat_offset`."""
    region, mm = _mapped_here(tmp_path)
    lay = region.layout
    with region:
        assert region.heartbeat_ns() == 0
        beat = 1_234_567_890_123_456_789
        mm[lay.heartbeat_offset:lay.heartbeat_offset + 8] = beat.to_bytes(8, "little")
        assert region.heartbeat_ns() == beat


def test_leaving_a_with_block_releases_the_region_and_lets_its_error_through(tmp_path):
    """**Leaving `with region:` closes the region** (`Region.__exit__`): the mapping unmapped, the
    client word zeroed and the client lock dropped, so another rig service may attach; and an
    error raised inside the block goes on out of it, never swallowed."""
    region, mm = _mapped_here(tmp_path)
    lay = region.layout
    with region as entered:
        assert entered is region
        assert not _released(region.path, lay)
    assert mm.closed
    assert _released(region.path, lay)

    region, mm = _mapped_here(tmp_path)
    with pytest.raises(KeyError, match="inside the block"):
        with region:
            raise KeyError("inside the block")
    assert mm.closed
    assert _released(region.path, lay)


def test_a_region_dropped_unclosed_is_released_when_collected(tmp_path):
    """**A region dropped without `close` is released when it is collected** (`Region.__del__`):
    the mapping unmapped, the client word zeroed and the lock dropped, as `close` does. One whose
    making failed before it was whole is left as it is, with no error from the collector."""
    region, mm = _mapped_here(tmp_path)
    path, lay = region.path, region.layout
    assert not _released(path, lay)
    del region
    gc.collect()
    assert mm.closed
    assert _released(path, lay)

    shm.Region.__new__(shm.Region).__del__()


# ---------------------------------------------------------------------------
# The marks: deselected off Linux and said, skipped with the reason on Linux unset
# ---------------------------------------------------------------------------


_PROBE = '''
import pytest

@pytest.mark.display
def test_needs_the_display():
    pass

@pytest.mark.display
def test_needs_a_program_not_built(display_binary):
    display_binary("wlx-no-such-program")

@pytest.mark.display_gpu
def test_needs_a_gpu():
    pass

def test_runs_everywhere():
    pass
'''


@pytest.mark.parametrize("system, flag, says", [
    ("Darwin", "", ["1 passed, 3 deselected", "3 display tests need Linux (deselected, not skipped)"]),
    ("Darwin", "1", ["1 passed, 3 deselected", "3 display tests need Linux (deselected, not skipped)"]),
    ("Linux", "", ["1 passed, 3 skipped", "WLX_REQUIRE_DISPLAY is unset"]),
    ("Linux", "protocol", ["1 failed, 2 passed, 1 deselected", "wlx-no-such-program is not built",
                           "1 display_gpu tests deselected: they need a Vulkan device and run on wh-dws0"]),
    ("Linux", "1", ["1 failed, 3 passed", "wlx-no-such-program is not built"]),
])
def test_the_display_marks_run_where_they_can_and_say_so_elsewhere(tmp_path, system, flag, says):
    """The suite's own conftest, run on a probe of four tests with the platform it sees replaced:
    deselected and counted off Linux, skipped with the reason on Linux with the flag unset, and
    required with it set, a missing program failing its test."""
    (tmp_path / "conftest.py").write_text(textwrap.dedent(f'''
        import importlib.util, platform
        platform.system = lambda: {system!r}
        platform.machine = lambda: "x86_64"
        _spec = importlib.util.spec_from_file_location("wlx_conftest", {str(ROOT / "tests" / "conftest.py")!r})
        _conftest = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_conftest)
        globals().update({{k: v for k, v in vars(_conftest).items()
                          if k.startswith("pytest_") or k == "display_binary"}})
        '''))
    (tmp_path / "test_probe.py").write_text(_PROBE)
    # The suite's conftest imports `wl_xcon` (lab time's host-clock fixture), and the probe runs
    # from `tmp_path`, so this checkout goes first on the path: a venv installed from another
    # checkout would otherwise give the conftest that checkout's package.
    path = os.pathsep.join(filter(None, [str(ROOT), os.environ.get("PYTHONPATH", "")]))
    env = {**os.environ, "WLX_REQUIRE_DISPLAY": flag, "PYTHONPATH": path}
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", "-p", "no:xdist",
         "-W", "ignore::pytest.PytestUnknownMarkWarning", str(tmp_path)],
        capture_output=True, text=True, timeout=60, cwd=tmp_path, env=env)
    for line in says:
        assert line in done.stdout, done.stdout + done.stderr


def test_an_unknown_display_flag_is_refused():
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:xdist",
         str(ROOT / "tests" / "test_display_region.py"), "-k", "live_fields"],
        capture_output=True, text=True, timeout=60, cwd=ROOT,
        env={**os.environ, "WLX_REQUIRE_DISPLAY": "yes"})
    assert done.returncode != 0
    assert "WLX_REQUIRE_DISPLAY is 'yes'" in done.stdout + done.stderr
