"""`wlx serve` (P4d-2b slice b1): the hub, the HTTP surface, and the whole process.

Sim first: the end-to-end test runs a real `wlx run --link` in the simulator and a
real `wlx serve` on loopback, and reads the page's event stream the way a browser
would. Every socket here has a client timeout, so a broken server fails a test in
seconds rather than hanging the suite (and the mutation sweep) for 300.
"""

from __future__ import annotations

import argparse
import functools
import html
import http.client
import json
import os
import queue
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

import _sync
from _frames import ENDPOINT, frame, idle
from _ports import endpoints as free_endpoints
from _rig import DIRECT, PATH as RIG_FILE, RIG
from _sessions import OPEN_ACCEPTED
# Autouse: every `ZmqLink`/`ZmqConsole` built here, `wlx serve`'s telemetry thread's and
# `wlx run --link`'s included, has its context destroyed at teardown without `close()`.
from _zmq_release import _every_zmq_context_released  # noqa: F401
from wl_xcon import demoscreen, marks, pointer, serve, viewport, web
from wl_xcon.actor import Box
from wl_xcon.cli import _load_allocation, main
from wl_xcon.service import Service
from wl_xcon.link import (
    CONNECT_TIMEOUT_S,
    REPLY_TIMEOUT_S,
    SCHEMA,
    BackBlock,
    CancelScheduledStop,
    CheckRun,
    ClearOwed,
    Drawn,
    Drum,
    EndSession,
    Idle,
    ManualReward,
    Mark,
    NextBlock,
    NotDelivered,
    OpenSession,
    Pause,
    Resume,
    ScheduleStop,
    SetParameter,
    StartRun,
    Training,
    Stop,
    Telemetry,
    Unacknowledged,
    ZmqConsole,
    ZmqLink,
)
from wl_xcon.photometry import SRGB
from wl_xcon.serve import (
    BUSY,
    CLOSED,
    COMMAND_QUEUE_DEPTH,
    LOOPBACK_NAMES,
    MARK_ID_LIMIT,
    MARKS_REMEMBERED,
    QUEUE_DEPTH,
    REWARD_SENT,
    REWARD_UNKNOWN,
    SENT,
    SERVICE_SENT,
    BadCommand,
    Hub,
    MarkNote,
    MarkSignal,
    Outbox,
    Server,
    box_names,
    host_name,
    make_handler,
    names_loopback,
    on_box,
    parse_command,
)
from wl_xcon.web import CONTROLS_AT_THE_BOX, NO_MARK_ENDPOINT
from wl_xcon.web import FONTS, FRAGMENT_IDS, font_bytes

_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"
try:
    from wl_xsavefile.contracts.protocol import HealthResponse
except ImportError as exc:  # pragma: no cover - exercised by the CI job
    if _REQUIRED:
        raise AssertionError(
            f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable ({exc}); the "
            f"/health served over HTTP is checked against their HealthResponse"
        ) from exc
    HealthResponse = None

_contract = pytest.mark.skipif(
    HealthResponse is None, reason="wl-preproc checkout not beside this repo"
)

TOKEN = "t0ken-for-tests"


class _Clock:
    """A clock a test sets by hand."""

    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def _hub(steady: _Clock | None = None) -> Hub:
    return Hub(steady=steady or _Clock(0.0), endpoint=ENDPOINT)


@pytest.fixture(autouse=True)
def _bounded_real_wait(monkeypatch):
    """Fix round 2, N1. `serve._wait` blocks on `server._fatal.wait()` with no
    timeout (M-b's fix round 2 makes this a 1 s poll loop rather than one
    unbounded call, but the loop itself still never gives up on its own). A test
    whose mutant removes whatever was supposed to end that wait -- `_fatal.set()`
    itself, or a refusal that was supposed to keep `run` from ever reaching a real
    `Server` at all -- reaches this loop for real and then never returns. Under
    the mutation gate that shows up as a 300 s `timed out`, the harness noticing
    rather than a test (CLAUDE.md; the exact thing Ruling 10 (P4d-2a) exists to
    prevent for a session, restated here for a wait).

    Autouse, so every test in this file that reaches the real `_wait` through
    `run`/`main` -- rather than through its own `monkeypatch.setattr(serve,
    "_wait", ...)`, which simply overrides this one again -- gets a bounded
    stand-in instead: 10 s, then `pytest.fail`, never a hang. Tests that need the
    *real* function's own blocking behavior (`test_serving_waits_for_the_operator`)
    take this fixture themselves to get it back, captured here before the patch.
    """
    real_wait = serve._wait

    def _bounded(server) -> None:
        if not server._fatal.wait(10):
            pytest.fail(
                "wlx serve reached its wait and nothing ended it within 10s "
                "(fix round 2, N1: a hanging wait must fail a test, not the suite)"
            )

    monkeypatch.setattr(serve, "_wait", _bounded)
    yield real_wait


def _teardown_without_close(server: Server) -> None:
    """Stop `server` the way `Server.close` should, but never by calling `close`
    itself (fix round 3, I). The mutation harness blanks every function named
    `close` in `serve.py` at once, `Hub.close` and `Server.close` alike -- proven
    by the reviewer with the harness's own `_neuter_source`
    (`tools/mutate.py`): a `Server` a test built through `run()` for
    `test_wlx_serve_returns_130_for_a_ctrl_c_between_construction_and_wait`
    reported `1 passed in 0.16s` and then never let the interpreter exit, because
    nothing had told its telemetry thread to stop and the still-open `zmq.Context`
    blocked destroying itself at shutdown around it.

    Bounded and safe to call more than once (a test that already closed its own
    `Server` gets this again at teardown; every step here is idempotent or a
    no-op on an already-stopped object). `self._http.shutdown()` and each
    thread's own `.join()` are skipped when that thread's `Thread.ident` is
    `None` -- fix round 2, N2's reasoning, restated here rather than duplicated
    with `_started`, which cannot tell "never started" from "already up."
    """
    server._stop.set()
    server.hub.close()
    web_started = server._web.ident is not None
    telemetry_started = server._telemetry.ident is not None
    if web_started:
        server._http.shutdown()
    server._http.server_close()
    if web_started:
        server._web.join(timeout=5)
    if telemetry_started:
        server._telemetry.join(timeout=5)
    # P4d-2b b2a: the command and mark threads stop on `_stop` as well, and since demo mode
    # the gaze thread; joined here so their sockets are closed on their own threads before
    # `_every_zmq_context_released` destroys the contexts.
    for outbox in (server._commands, server._marks, server._gaze):
        if outbox is not None and outbox.thread.ident is not None:
            outbox.thread.join(timeout=5)


@pytest.fixture(autouse=True)
def _torn_down_servers(monkeypatch, _every_zmq_context_released):
    """Fix round 3, I. Wraps `Server.__init__` so every `Server` this file builds
    -- whether a test constructs one directly (`server_cleanup`'s old job) or
    `serve.run`/`main` builds one internally (`test_wlx_serve_returns_130_for_a_
    ctrl_c_between_construction_and_wait` and the N2 test, neither of which ever
    called `server_cleanup`) -- is torn down at teardown through
    `_teardown_without_close`, never through `Server.close`.

    Autouse, so a new test cannot forget it the way the two tests above did.
    `server_cleanup` (below) is kept as a pass-through for the tests that already
    call it -- fix round 3 merged its teardown into this one rather than running
    both (each step in `_teardown_without_close` is idempotent, but there is no
    reason to call `shutdown()`/`join()` twice from two independent fixtures when
    one suffices).

    It requests `_every_zmq_context_released` (`tests/_zmq_release.py`) so that
    fixture's teardown runs after this one. The telemetry thread is joined before its
    `ZmqConsole`'s context is destroyed, never while a socket is still in use there.
    """
    real_init = Server.__init__
    built: list[Server] = []

    def _record_init(self, *args, **kwargs) -> None:
        real_init(self, *args, **kwargs)
        built.append(self)

    monkeypatch.setattr(Server, "__init__", _record_init)
    yield
    # Every server is torn down even when one teardown raises: a failure here used
    # to leave each later server running, its telemetry thread in a ZMQ receive
    # into interpreter shutdown. The failures are raised together at the end.
    failures = []
    for server in built:
        try:
            _teardown_without_close(server)
        except Exception as exc:  # noqa: BLE001 -- collected and re-raised below
            failures.append(exc)
    if failures:
        raise ExceptionGroup("tearing down a test's wlx serve servers failed", failures)


# --- the hub (Task 9) ------------------------------------------------------------


def test_a_hub_with_no_frame_has_nothing_to_show():
    found, seen = _hub().snapshot(on_box=True, stale_after_s=30.0)

    assert found is None
    assert seen.frame_age_s is None
    assert seen.trials_per_min is None


def test_the_latest_frame_is_kept_with_its_age():
    mono = _Clock(10.0)
    hub = _hub(mono)

    hub.offer(frame(trial_index=3))
    mono.t = 25.0
    found, seen = hub.snapshot(on_box=True, stale_after_s=30.0)

    assert found.trial_index == 3
    assert seen.frame_age_s == 15.0
    assert seen.stale_after_s == 30.0


def test_trials_per_minute_is_trials_over_the_time_between_frames():
    """Spec §4.1: derived here, from `trial_index` and when frames arrived."""
    mono = _Clock(0.0)
    hub = _hub(mono)

    hub.offer(frame(trial_index=0))
    mono.t = 30.0
    hub.offer(frame(trial_index=30))

    assert hub.trials_per_min() == 60.0


def test_one_frame_derives_no_rate():
    hub = _hub()
    hub.offer(frame(trial_index=5))

    assert hub.trials_per_min() is None


def test_the_rate_forgets_frames_older_than_five_minutes():
    """Across all three frames the rate would be 160 trials in 460 s; over the last
    five minutes it is 60 trials in 60 s."""
    mono = _Clock(0.0)
    hub = _hub(mono)

    hub.offer(frame(trial_index=0))
    mono.t = 400.0
    hub.offer(frame(trial_index=100))
    mono.t = 460.0
    hub.offer(frame(trial_index=160))

    assert hub.trials_per_min() == 60.0


def test_a_new_session_restarts_the_rate():
    """A second `wlx run` on the same link is a new session, and a rate across two
    would describe neither."""
    mono = _Clock(0.0)
    hub = _hub(mono)
    hub.offer(frame(session_id="2027-01-14_01", trial_index=0))
    mono.t = 60.0
    hub.offer(frame(session_id="2027-01-14_01", trial_index=60))

    mono.t = 61.0
    hub.offer(frame(session_id="2027-01-14_02", trial_index=0))
    assert hub.trials_per_min() is None

    mono.t = 91.0
    hub.offer(frame(session_id="2027-01-14_02", trial_index=15))
    assert hub.trials_per_min() == 30.0


def test_a_trial_count_that_goes_back_restarts_the_rate():
    mono = _Clock(0.0)
    hub = _hub(mono)
    hub.offer(frame(trial_index=50))
    mono.t = 10.0
    hub.offer(frame(trial_index=3))

    assert hub.trials_per_min() is None


def test_a_fast_publisher_cannot_grow_the_rate_window():
    """A simulator publishes far faster than a rig; the window keeps at most one point
    a second however many frames arrive."""
    mono = _Clock(0.0)
    hub = _hub(mono)

    for n in range(10_000):
        mono.t = n * 0.001
        hub.offer(frame(trial_index=n))

    assert len(hub._points) <= 11
    assert round(hub.trials_per_min()) == 60_000


def test_a_stream_that_falls_behind_keeps_only_the_newest_frames():
    """Review Focus 4: a tab that stops reading never holds up the telemetry thread
    and never grows -- its oldest frames go."""
    hub = _hub()
    subscriber = hub.subscribe(on_box=True)

    for n in range(20):
        hub.offer(frame(trial_index=n))

    kept = [subscriber.get_nowait().trial_index for _ in range(subscriber.qsize())]
    assert kept == list(range(20 - QUEUE_DEPTH, 20))


def test_take_renders_only_the_newest_frame_waiting():
    hub = _hub()
    subscriber = hub.subscribe(on_box=True)
    for n in range(3):
        hub.offer(frame(trial_index=n))

    assert hub.take(subscriber, timeout=1.0).trial_index == 2
    with pytest.raises(queue.Empty):
        hub.take(subscriber, timeout=0.01)


def test_closing_the_hub_ends_every_stream_including_later_ones():
    hub = _hub()
    subscriber = hub.subscribe(on_box=True)
    hub.offer(frame())

    hub.close()
    hub.offer(frame(trial_index=99))

    assert hub.take(subscriber, timeout=1.0) is CLOSED
    assert hub.take(hub.subscribe(on_box=False), timeout=1.0) is CLOSED
    assert hub.viewers() == (0, 0)


def test_viewers_are_counted_by_where_they_are():
    hub = _hub()
    hub.subscribe(on_box=True)
    lan = hub.subscribe(on_box=False)
    hub.subscribe(on_box=False)

    assert hub.viewers() == (1, 2)
    assert hub.snapshot(on_box=True, stale_after_s=30.0)[1].lan_viewers == 2

    hub.unsubscribe(lan)
    assert hub.viewers() == (1, 1)


def test_a_refused_frame_wakes_every_stream_and_a_good_one_clears_it():
    """Review Focus 1, in the hub: a frame that could not be used is said on every
    open page at once, and the last good frame -- here none -- is what is shown."""
    hub = _hub()
    subscriber = hub.subscribe(on_box=True)

    hub.reject("a telemetry frame carried schema 6")

    assert hub.take(subscriber, timeout=1.0) is None
    found, seen = hub.snapshot(on_box=True, stale_after_s=30.0)
    assert found is None
    assert seen.rejected == "a telemetry frame carried schema 6"

    hub.offer(frame())
    assert hub.snapshot(on_box=True, stale_after_s=30.0)[1].rejected is None


def test_a_host_clock_stepped_back_between_two_frames_leaves_the_reward_age_right(
    tmp_path, monkeypatch
):
    """**Ledger Ruling 1 (2026-09-27), the path and not the piece.** A real session on
    its anchored clock, a real reward through its `Rig`, two real frames from
    `Telemetry.of` with the host clock stepped back an hour between them, and the strip
    `wlx serve` renders from its hub. The age is the second frame's `wall_at` less the
    reward's instant -- both on the session's `SessionClock`, which the step cannot
    move -- plus the seconds the hub has held that frame on its own steady clock: 50 s
    and 12 s. Read against the host clock instead, as first planned, it was `0 s`."""
    import time
    from pathlib import Path

    from wl_xcon.cli import _load_bounds
    from wl_xcon.dio import Simulated as Card
    from wl_xcon.link import Telemetry
    from wl_xcon.scheduler import Block, Condition, Scheduler
    from wl_xcon.simulate import Tally
    from wl_xcon.taskd import Session, SessionSpec
    from wl_xcon.web import fragments
    from wl_xcon.welfare import Deployment, Simulated as Pump

    wall = 1_700_000_000.0
    # Every steady clock `welfare.steady_seconds` could read, stubbed to one value, as
    # `tests/test_taskd.py`'s anchored-clock tests do.
    host, steady = [wall], [100.0]
    monkeypatch.setattr(time, "time", lambda: host[0])
    monkeypatch.setattr(time, "monotonic", lambda: steady[0])
    monkeypatch.setattr(time, "clock_gettime", lambda clock: steady[0])
    session = Session(
        SessionSpec(
            task="tasks/fixation_detection.py",
            allocation="tasks/allocation.py",
            root=tmp_path,
            session_id="2027-01-14_09",
            subject="testmonk",
            trials=1,
            frame_period=1 / 240,
            seed=1,
            values={},
            bounds=_load_bounds(Path("tasks/eight_hour_bounds.py")),
            already_delivered_today=0.0,
            deployment=Deployment.RIG_CHAIRED,
            geometry=DIRECT,
            session_kind="training",
            calibration=SRGB,
        ),
        card=Card(),
        pump=Pump(),
    )
    session.left_cage(at=wall)
    scheduler = Scheduler(
        blocks=[Block(name="session", conditions=[Condition("only", {}, target=1)])],
        seed=0,
    )
    served = _Clock(0.0)
    hub = _hub(served)

    def publish() -> Telemetry:
        published = Telemetry.of(session, Tally(), scheduler, index=0)
        hub.offer(published)
        return published

    host[0], steady[0] = wall + 10.0, 110.0
    from wl_xcon.rewardrules import Pick
    from wl_xcon.sizes import build
    from wl_xcon.task import ANIMAL_DEFAULT

    session.rig.reward("reward_correct", build(
        ANIMAL_DEFAULT, {}, session.welfare.bounds, Pick("reward_correct", "default"),
        ml_per_dose=None))
    host[0], steady[0] = wall + 30.0, 130.0
    publish()
    # The host clock stepped back an hour, by NTP or by a person: thirty seconds later
    # on every steady clock, 3,570 seconds earlier on the host's.
    host[0], steady[0], served.t = wall + 60.0 - 3_600.0, 160.0, 30.0
    second = publish()
    served.t = 42.0

    strip = fragments(*hub.snapshot(on_box=True, stale_after_s=30.0))["strip"]

    assert second.wall_at == wall + 60.0, "the session's anchored clock took the step"
    assert second.last_reward_at == wall + 10.0
    assert '<span class="k">last reward</span><span class="n">62 s ago</span>' in strip


# --- the HTTP surface (Task 10) ---------------------------------------------------


@contextmanager
def _served(
    hub: Hub,
    *,
    keepalive_s: float = 15.0,
    stale_after_s: float = 30.0,
    hosts: frozenset = LOOPBACK_NAMES,
    dispatch=None,
    max_streams: int = serve.MAX_EVENT_STREAMS,
    steer=None,
    https_page: bool = False,
    listing=None,
):
    """The handler on a real loopback socket, with no ZMQ anywhere; `listing` a kiosk host's
    sessions (`--kiosk-root`), none for a rig's."""
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(
            hub,
            token=TOKEN,
            stale_after_s=stale_after_s,
            keepalive_s=keepalive_s,
            hosts=hosts,
            dispatch=dispatch,
            max_streams=max_streams,
            steer=steer,
            https_page=https_page,
            listing=listing,
        ),
    )
    # A short poll, so `shutdown()` returns in a twentieth of a second rather than
    # the stdlib's default half: dozens of tests here each serve and shut down once,
    # and the mutation sweep runs them once per function. Housekeeping.
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        hub.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _request(port: int, method: str, path: str, headers: dict | None = None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, path, headers=headers or {})
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def _raw(port: int, data: bytes) -> bytes:
    """Bytes a browser would never send, and everything the server says back."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(data)
        chunks = []
        while chunk := sock.recv(4096):
            chunks.append(chunk)
    return b"".join(chunks)


def _events(response, *, deadline_s: float | None = None):
    """Each `frame` event's payload, as a browser's `EventSource` would dispatch it:
    comments and the `retry:` line are skipped.

    `deadline_s` bounds the whole read on this generator's own clock. The socket's
    10 s timeout alone does not: a server that writes comment lines and never an
    event keeps the socket busy, and this loop would skip them forever -- as it did
    against the `: keepalive` comments Ruling 12 replaced."""
    ends = None if deadline_s is None else time.monotonic() + deadline_s
    name, data = None, None
    while True:
        if ends is not None and time.monotonic() > ends:
            raise AssertionError(f"no frame event within {deadline_s} s")
        line = response.readline()
        if not line:
            return
        line = line.decode("utf-8").rstrip("\n")
        if line == "":
            if name == "frame" and data is not None:
                yield json.loads(data)
            name, data = None, None
        elif line.startswith("event: "):
            name = line[len("event: ") :]
        elif line.startswith("data: "):
            data = line[len("data: ") :]


def _read_to_eof(response, *, within_s: float) -> bool:
    """Read `response` to its end. True if the end came within `within_s` on this
    test's own clock. False if the server was still writing when that time ran out.

    The socket's 10 s timeout cannot bound this read alone. A stream that never ends
    but keeps writing, which is what a `Hub.take` that stopped returning `CLOSED`
    produces, has a line ready for every `readline()`, so that timeout never fires.
    Draining it with an unbounded loop hung the whole suite under that mutant instead
    of failing this test (2026-09-27)."""
    ends = time.monotonic() + within_s
    while time.monotonic() < ends:
        if not response.readline():
            return True
    return False


@contextmanager
def _stream(port: int):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("GET", "/events")
    response = connection.getresponse()
    try:
        yield response
    finally:
        response.close()
        connection.close()


def test_the_page_is_served_with_every_pane_and_its_own_nonce():
    hub = _hub()
    hub.offer(frame())
    with _served(hub) as port:
        status, headers, body = _request(port, "GET", "/")

    assert status == 200
    assert headers["Content-Type"] == "text/html; charset=utf-8"
    policy = headers["Content-Security-Policy"]
    nonce = policy.split("'nonce-", 1)[1].split("'", 1)[0]
    assert f'<script nonce="{nonce}">'.encode() in body
    assert "default-src 'none'" in policy and "connect-src 'self'" in policy
    assert "font-src 'self'" in policy
    # A demo's drawing carries its frames as PNGs inside its SVG (demo mode §4.4): images from
    # `data:` alone, never fetched from anywhere.
    assert "img-src data:;" in policy and policy.count("img-src") == 1
    assert b'id="strip"' in body and b"2027-01-14_01" in body
    # No host named but the SVG namespace, once, a name the drawings' library hands
    # `createElementNS` (the setting drawings plan's Call 6), which nothing fetches.
    namespace = b'"http://www.w3.org/2000/svg"'
    assert body.count(namespace) == 1
    body = body.replace(namespace, b"")
    assert b"http://" not in body and b"https://" not in body
    # The package is wl-xcon since 2026-09-28 (XC-053); the page named it by its old
    # name in the tab and the logo until the PI saw it there (2026-09-30).
    assert b"<title>xcon console</title>" in body
    assert b'<span class="app">xcon</span>' in body
    assert b"expcontroller" not in body


def test_every_bundled_font_is_served_with_its_type():
    """The page's fonts come from this box (PI, 2026-09-26): each face `web.FONTS`
    declares, as `font/woff2`, byte for byte the file the package carries."""
    hub = _hub()
    with _served(hub) as port:
        for font in FONTS:
            status, headers, body = _request(port, "GET", f"/fonts/{font.file}")
            assert status == 200, font.file
            assert headers["Content-Type"] == "font/woff2", font.file
            assert body == font_bytes(font), font.file


def test_a_font_path_that_is_not_a_bundled_name_is_404():
    """Exact names from a fixed table: nothing is joined onto a directory, so a `..`
    has nowhere to go, and a license file or a module beside the fonts is not served."""
    hub = _hub()
    with _served(hub) as port:
        for path in (
            "/fonts/../web.py",
            "/fonts/../../pyproject.toml",
            "/fonts/%2e%2e/web.py",
            "/fonts/ibm-plex-sans/OFL.txt",
            f"/fonts/ibm-plex-sans/{FONTS[0].file}",
            "/fonts/Unknown.woff2",
            f"/fonts/{FONTS[0].file}?v=1",
            "/fonts/",
            "/fonts",
        ):
            assert _request(port, "GET", path)[::2] == (
                404,
                b'{"error": "not found"}',
            ), path
        assert _request(port, "POST", f"/fonts/{FONTS[0].file}")[0] == 405


def test_health_needs_the_token_and_every_failure_looks_the_same():
    """wl-preproc's rule: missing, malformed and wrong are one path to one `401`, so
    which part was wrong cannot be read off the response."""
    hub = _hub()
    with _served(hub) as port:
        answers = {
            _request(port, "GET", "/health", headers)[::2]
            for headers in (
                {},
                {"Authorization": "Bearer wrong"},
                {"Authorization": f"Basic {TOKEN}"},
                {"Authorization": "Bearer"},
                {"Authorization": "Bearer "},
            )
        }

    assert answers == {(401, b'{"error": "unauthorized"}')}


def test_health_answers_the_token_whatever_the_schemes_case():
    hub = _hub()
    hub.offer(frame())
    with _served(hub) as port:
        for scheme in ("Bearer", "bearer"):
            status, headers, body = _request(
                port, "GET", "/health", {"Authorization": f"{scheme} {TOKEN}"}
            )
            assert status == 200, scheme
            assert headers["Content-Type"] == "application/json"
            assert set(json.loads(body)) == {"verdict", "readings", "actions"}


def test_an_unknown_path_is_404_as_json():
    hub = _hub()
    with _served(hub) as port:
        for path in ("/nope", "/favicon.ico", "/health/", "/events/x"):
            assert _request(port, "GET", path)[::2] == (
                404,
                b'{"error": "not found"}',
            ), path


def test_a_known_path_with_the_wrong_method_is_405():
    """`/commands` is a path since b2a and takes `POST` alone; every other path takes
    no `POST` at all."""
    hub = _hub()
    with _served(hub) as port:
        assert _request(port, "POST", "/")[0] == 405
        assert _request(port, "POST", "/events")[0] == 405
        assert _request(port, "PUT", "/health")[0] == 405
        assert _request(port, "DELETE", "/")[0] == 405
        assert _request(port, "GET", "/commands")[0] == 405
        assert _request(port, "OPTIONS", "/commands")[0] == 405
        assert _request(port, "POST", "/nope")[0] == 404


def test_a_method_the_stdlib_does_not_know_gets_json_not_its_html_page():
    hub = _hub()
    with _served(hub) as port:
        known = _raw(port, b"BREW / HTTP/1.0\r\n\r\n")
        unknown = _raw(port, b"BREW /nope HTTP/1.0\r\n\r\n")

    assert known.startswith(b"HTTP/1.0 405")
    assert known.endswith(b'{"error": "method not allowed"}')
    assert unknown.startswith(b"HTTP/1.0 404")
    assert b"<" not in known + unknown


def test_a_method_the_stdlib_does_not_know_with_a_foreign_host_is_421():
    """Fix round 1, Important 3 (security review): an unknown method reaches
    `send_error` directly, bypassing `do_GET`/`do_POST`'s own `Host` check -- so a
    DNS-rebound request answered 405 instead of 421, the one path the other two
    methods already close. A request with no `Host` at all is unaffected -- this
    file's own pin, above, stays 405."""
    hub = _hub()
    with _served(hub) as port:
        foreign = _raw(port, b"BREW / HTTP/1.0\r\nHost: evil.example\r\n\r\n")

    assert foreign.startswith(b"HTTP/1.0 421")
    assert b'"misdirected request"' in foreign
    assert b"evil" not in foreign


def test_a_malformed_request_gets_no_html_and_no_echo():
    hub = _hub()
    with _served(hub) as port:
        answer = _raw(port, b"GARBAGE\r\n\r\n")

    assert b'"bad request"' in answer
    assert b"<" not in answer
    assert b"GARBAGE" not in answer


def test_no_response_names_the_interpreter():
    hub = _hub()
    with _served(hub) as port:
        for path in ("/", "/nope", "/health"):
            server = _request(port, "GET", path)[1].get("Server", "")
            assert "Python" not in server and "BaseHTTP" not in server, path


def test_a_stream_opens_with_a_full_render_then_sends_what_changed():
    """Spec §4.3: one full render on connect, then a fragment per frame -- here, only
    the fragments that differ from what this browser already holds."""
    hub = _hub()
    with _served(hub) as port, _stream(port) as response:
        assert response.getheader("Content-Type") == "text/event-stream"
        events = _events(response)

        first = next(events)
        assert tuple(first["frags"]) == FRAGMENT_IDS
        assert first["live"] is False
        assert 'data-state="none"' in first["frags"]["state"]

        hub.offer(frame(trial_index=5))
        second = next(events)
        assert second["live"] is True
        assert 'data-trial="5"' in second["frags"]["head-id"]

        hub.offer(frame(trial_index=6))
        third = next(events)
        assert 'data-trial="6"' in third["frags"]["head-id"]
        assert "setup" not in third["frags"], "an unchanged pane was sent again"


def test_a_stream_on_the_box_says_so():
    hub = _hub()
    with _served(hub) as port, _stream(port) as response:
        first = next(_events(response))

    assert first["frags"]["presence"].startswith("<b>this box</b>")


def test_a_quiet_stream_is_refreshed_each_keepalive_not_sent_a_comment():
    """Ruling 12 (2026-09-27) replaced Task 10's `: keepalive` comment with an event:
    each keepalive interval re-renders from a fresh snapshot and sends the fragments
    that changed -- none here, since nothing moved -- with `live`, `age` and `judged`. An event
    with nothing changed is still a write, so a browser that went away is still
    found at the next one."""
    hub = _hub()
    hub.offer(frame())
    with _served(hub, keepalive_s=0.05) as port, _stream(port) as response:
        lines = [response.readline() for _ in range(40)]

    assert b": keepalive\n" not in lines
    payloads = [
        json.loads(line[len(b"data: ") :]) for line in lines if line.startswith(b"data: ")
    ]
    assert len(payloads) >= 10
    assert tuple(payloads[0]["frags"]) == FRAGMENT_IDS
    assert all(p == {"frags": {}, "page": "console", "live": True, "age": 0.0, "judged": []}
               for p in payloads[1:])


def _since_last_reward(payload: dict) -> str:
    found = re.search(
        r'<span class="k">last reward</span><span class="n">([^<]*) ago</span>',
        payload["frags"]["strip"],
    )
    assert found, payload["frags"]["strip"]
    return found.group(1)


def _until_sent(events, fragment: str) -> dict:
    """The next payload that carries `fragment`, from at most 200 events -- each a
    keepalive refresh at most `keepalive_s` apart -- never an unbounded wait."""
    for _, payload in zip(range(200), events):
        if fragment in payload["frags"]:
            return payload
    raise AssertionError(f"no refresh carried {fragment!r}")


def test_every_payload_carries_age_and_it_is_null_before_any_frame():
    """Ruling 12: the page's stale timer is based on `age`, so every event carries
    it -- the full render, a refusal's wake-up, a frame's, and a keepalive
    refresh.

    The last batch reads until an `age == 0.0` payload rather than a fixed count:
    keepalives arrive every `keepalive_s` regardless of the test thread, so a stall
    of one interval or more between `reject` and `offer` -- entirely plausible under
    the mutation gate's parallel load -- would otherwise let a backlogged pre-offer
    refresh be the third read and make `payloads[-1]` describe the wrong state."""
    hub = _hub()
    with _served(hub, keepalive_s=0.05) as port, _stream(port) as response:
        events = _events(response, deadline_s=10.0)
        payloads = [next(events) for _ in range(3)]
        hub.reject(REFUSED)
        payloads += [next(events) for _ in range(3)]
        hub.offer(frame())
        for _, payload in zip(range(200), events):
            payloads.append(payload)
            if payload["age"] == 0.0:
                break
        else:
            raise AssertionError("no refresh carried age == 0.0 after the offer")

    assert all("age" in payload for payload in payloads)
    assert payloads[0]["age"] is None
    assert payloads[-1]["age"] == 0.0


def test_a_quiet_stream_whose_frame_goes_stale_is_refreshed_to_degraded():
    """Ruling 12: `_events` rendered only when the hub woke it, so through a stall the
    *wl-works sees* pane kept `ok · Last frame 0 s ago` while `GET /health` said
    `degraded`. A keepalive refresh now re-renders it."""
    steady = _Clock(0.0)
    hub = _hub(steady)
    hub.offer(frame())
    with _served(hub, keepalive_s=0.05, stale_after_s=30.0) as port, _stream(
        port
    ) as response:
        events = _events(response, deadline_s=10.0)
        assert '<span class="pill ok">ok</span>' in next(events)["frags"]["rt-health"]
        steady.t = 45.0
        refreshed = _until_sent(events, "rt-health")

    assert '<span class="pill warn">degraded</span>' in refreshed["frags"]["rt-health"]
    assert "45 s ago" in refreshed["frags"]["rt-health"]
    assert refreshed["age"] == 45.0


def test_a_stream_opened_onto_an_old_frame_is_told_its_age_at_once():
    """Ruling 12: a page that reconnected onto an already-stale stream got a full
    render with no age, so its timer started from the render's arrival -- no stale
    banner for `--stale-after` seconds, and then one that understated N."""
    steady = _Clock(0.0)
    hub = _hub(steady)
    hub.offer(frame())
    steady.t = 100.0
    with _served(hub) as port, _stream(port) as response:
        first = next(_events(response, deadline_s=10.0))

    assert first["age"] >= 100.0
    assert first["live"] is True


def test_the_time_since_the_last_reward_advances_with_no_new_frame():
    """Ledger Ruling 1's "plus the seconds `wlx serve` has held the frame" only
    reaches a live page if the page is re-rendered between frames (Ruling 12):
    `frame()`'s reward is 41.5 s before its instant, then 20 s more pass here."""
    steady = _Clock(0.0)
    hub = _hub(steady)
    hub.offer(frame())
    with _served(hub, keepalive_s=0.05) as port, _stream(port) as response:
        events = _events(response, deadline_s=10.0)
        first = next(events)
        steady.t = 20.0
        later = _until_sent(events, "strip")

    assert _since_last_reward(first) == "41 s"
    assert _since_last_reward(later) == "61 s"


def test_closing_the_hub_ends_an_open_stream():
    hub = _hub()
    with _served(hub, keepalive_s=60.0) as port, _stream(port) as response:
        next(_events(response))
        hub.close()
        tail = [response.readline() for _ in range(5)]

    assert tail[-1] == b"", "the stream stayed open after the hub closed"


def test_a_browser_that_goes_away_is_forgotten():
    """Review Focus 4: a closed tab is noticed at the next write, and its queue goes."""
    hub = _hub()
    with _served(hub) as port:
        with _stream(port) as response:
            next(_events(response))
            assert hub.viewers() == (1, 0)
        for n in range(250):
            hub.offer(frame(trial_index=n))
            if hub.viewers() == (0, 0):
                break
            time.sleep(0.02)

        assert hub.viewers() == (0, 0)


def test_the_box_is_a_loopback_peer_and_nothing_else():
    for host in ("127.0.0.1", "127.8.9.10", "::1", "::ffff:127.0.0.1"):
        assert on_box(host), host
    for host in ("192.168.1.50", "10.0.0.7", "::ffff:10.0.0.7", "not an address", ""):
        assert not on_box(host), host


def test_a_handler_refuses_a_token_it_could_not_compare():
    """wl-preproc's `make_handler` refuses a non-ASCII token for its reason:
    `hmac.compare_digest` cannot compare one, so every request would fail, the
    correct one included."""
    for token in ("", "tök"):
        with pytest.raises(ValueError):
            make_handler(_hub(), token=token, stale_after_s=30.0)


@_contract
def test_health_over_http_is_wl_preprocs_health_response():
    """The body as it crosses the wire -- JSON encoding included -- against their
    model, with markup in the frame."""
    hub = _hub()
    hub.offer(frame(session_id="<b>&", stop_kind="operator", stopped_because="<script>"))
    with _served(hub) as port:
        status, _, body = _request(
            port, "GET", "/health", {"Authorization": f"Bearer {TOKEN}"}
        )

    assert status == 200
    assert HealthResponse.model_validate_json(body).verdict == "ok"


# --- a refused frame (Ruling 11, 2026-09-27) ---------------------------------------

#: What `Server._listen` hands `Hub.reject` for a schema-6 `wlx run` beside this
#: `wlx serve` -- the case the final review probed, where every frame is refused.
REFUSED = (
    f"a telemetry frame carried schema 6, and this console reads schema {SCHEMA}, so "
    f"it is not shown"
)


def _health_body(port: int) -> dict:
    status, _, body = _request(
        port, "GET", "/health", {"Authorization": f"Bearer {TOKEN}"}
    )
    assert status == 200
    return json.loads(body)


def _featured(body: dict) -> list[tuple[str, str]]:
    return [(r["key"], r["value"]) for r in body["readings"] if r["featured"]]


def test_a_refusal_alone_makes_health_degraded_with_the_refusal_featured():
    """Ruling 11: every frame refused used to leave `/health` answering `ok`, "none
    attached", with no reading that mentioned the refusal -- wl-works saw a healthy
    host that could not see its session. Driven by `Hub.reject` alone."""
    hub = _hub()
    hub.reject(REFUSED)
    with _served(hub) as port:
        body = _health_body(port)

    assert body["verdict"] == "degraded"
    assert _featured(body) == [("refused", REFUSED)]


def test_a_refusal_alone_shows_the_same_on_the_page_and_no_waiting_banner():
    """Ruling 11: the page's *wl-works sees* pane said a green `ok`, and a *Waiting*
    banner under the red *Refused* one asserted that no session was publishing on
    the link -- false, since one was, in a schema this console cannot read."""
    hub = _hub()
    hub.reject(REFUSED)
    with _served(hub) as port, _stream(port) as response:
        frags = next(_events(response))["frags"]

    assert '<span class="pill warn">degraded</span>' in frags["rt-health"]
    assert re.search(
        r'<span class="f">◆</span><span class="l">Refused</span>'
        r'<span class="v">[^<]*schema 6',
        frags["rt-health"],
    )
    assert frags["rt-health"].count("◆") == 1
    assert '<span class="tag">Refused</span>' in frags["banners"]
    assert "Waiting" not in frags["banners"]
    assert "no telemetry yet" not in frags["banners"]


def test_an_accepted_frame_after_a_refusal_returns_health_to_ok():
    """Ruling 11: `degraded` lasts until the next frame this console can read --
    `Hub.offer` clears the refusal -- whether a good frame was held before it or
    not."""
    hub = _hub()
    with _served(hub) as port:
        hub.reject(REFUSED)
        assert _health_body(port)["verdict"] == "degraded"

        hub.offer(frame())
        body = _health_body(port)
        assert body["verdict"] == "ok"
        assert "refused" not in {r["key"] for r in body["readings"]}

        hub.reject(REFUSED)
        body = _health_body(port)
        assert body["verdict"] == "degraded"
        assert _featured(body) == [("refused", REFUSED)]

        hub.offer(frame(trial_index=41))
        assert _health_body(port)["verdict"] == "ok"


def test_health_with_no_frame_names_the_endpoint_its_hub_reads():
    """m4, over the wire: the state names the PUB endpoint rather than implying that
    nothing publishes; since the rig readings build (2026-11-21) there is no `session`
    reading with no frame, which wl.works would read as a malformed name."""
    hub = Hub(steady=_Clock(0.0), endpoint="tcp://10.0.0.7:5571")
    with _served(hub) as port:
        body = _health_body(port)

    state = next(r for r in body["readings"] if r["key"] == "state")
    assert state["value"] == (
        "waiting for the session's telemetry · no frame has arrived on tcp://10.0.0.7:5571"
    )
    assert "session" not in {r["key"] for r in body["readings"]}


def test_a_servers_hub_names_the_sub_endpoint_it_reads():
    """m4: the endpoint the page and `/health` name is the one `--link` gave the
    telemetry thread, not a guess."""
    server = Server(
        sub="tcp://127.0.0.1:5571",
        req="tcp://127.0.0.1:5572",
        http=("127.0.0.1", 0),
        token=TOKEN,
    )

    view = server.hub.snapshot(on_box=True, stale_after_s=30.0)[1]
    assert view.endpoint == "tcp://127.0.0.1:5571"


# --- fix round 1: the security review's four findings ----------------------------


class _StaleTakeHub(Hub):
    """F2: `take` answers every wake-up with a fixed stale frame, no matter which
    frame actually woke it or what the hub holds by the time the caller reads it --
    modeling the race a real telemetry thread and a real HTTP thread can hit: a
    newer frame lands between `take` returning and the next `snapshot` read. Pins
    that a streamed event is rendered from one `snapshot()` call, frame and view
    together, never `take`'s frame paired with a separately read (and by then
    newer) view."""

    def __init__(self, stale_frame) -> None:
        super().__init__(steady=_Clock(0.0), endpoint=ENDPOINT)
        self._stale_frame = stale_frame

    def take(self, subscriber, timeout):
        item = super().take(subscriber, timeout)
        return item if item is CLOSED else self._stale_frame


def test_a_streamed_frame_is_rendered_with_the_view_its_own_snapshot_gives():
    """F2, the direction that hides an unpaid animal: if the fragments came from the
    frame `take` woke the stream with, but the age came from a `snapshot()` read
    after a newer frame had already landed, the newer frame's short age would be
    stamped onto the older frame's content -- or, as pinned here, the wrong frame's
    content would reach the page at all. Rendering both from one `snapshot()` call
    closes it: whatever is newest when `_send_frame` reads the hub is what is sent,
    never a stale `take` value."""
    hub = _StaleTakeHub(frame(trial_index=5))
    with _served(hub) as port, _stream(port) as response:
        events = _events(response)
        next(events)  # the full render on connect, before any frame

        hub.offer(frame(trial_index=6))
        second = next(events)

    assert 'data-trial="6"' in second["frags"]["head-id"], (
        "the event was rendered from take()'s stale frame (5) instead of the frame "
        "snapshot() already shows (6)"
    )


def test_the_page_gets_a_fresh_nonce_each_request():
    """F1: the existing page test only checks that the header and the body agree on
    one nonce; a handler that hard-coded a constant nonce would still pass it."""
    hub = _hub()
    with _served(hub) as port:
        _, first_headers, _ = _request(port, "GET", "/")
        _, second_headers, _ = _request(port, "GET", "/")

    def nonce_of(headers):
        policy = headers["Content-Security-Policy"]
        return policy.split("'nonce-", 1)[1].split("'", 1)[0]

    assert nonce_of(first_headers) != nonce_of(second_headers)


def test_cache_control_matches_what_each_response_promises():
    hub = _hub()
    hub.offer(frame())
    with _served(hub) as port:
        assert _request(port, "GET", "/")[1]["Cache-Control"] == "no-store"
        assert (
            _request(port, "GET", "/health", {"Authorization": f"Bearer {TOKEN}"})[1][
                "Cache-Control"
            ]
            == "no-store"
        )
        assert (
            _request(port, "GET", f"/fonts/{FONTS[0].file}")[1]["Cache-Control"]
            == "max-age=86400"
        )
        with _stream(port) as response:
            assert response.getheader("Cache-Control") == "no-store"


def test_nosniff_is_on_every_kind_of_response():
    hub = _hub()
    hub.offer(frame())
    with _served(hub) as port:
        status, headers, _ = _request(port, "GET", "/")
        assert status == 200 and headers["X-Content-Type-Options"] == "nosniff"

        status, headers, _ = _request(port, "GET", "/health")
        assert status == 401 and headers["X-Content-Type-Options"] == "nosniff"

        status, headers, _ = _request(port, "GET", "/nope")
        assert status == 404 and headers["X-Content-Type-Options"] == "nosniff"

        with _stream(port) as response:
            assert response.getheader("X-Content-Type-Options") == "nosniff"


def test_the_streams_first_line_states_its_retry_delay():
    """The `_events` helper skips the `retry:` line along with every comment, so it
    is asserted here on its own."""
    hub = _hub()
    with _served(hub) as port, _stream(port) as response:
        first_line = response.readline()

    assert first_line == b"retry: 3000\n"


def test_401_headers_are_identical_across_every_kind_of_bad_credential():
    """Not only the same status and body (already pinned): the same headers, once
    `Date` -- which ticks between two requests -- is set aside."""
    hub = _hub()
    with _served(hub) as port:
        header_sets = []
        for headers in (
            {},
            {"Authorization": "Bearer wrong"},
            {"Authorization": f"Basic {TOKEN}"},
        ):
            _, response_headers, _ = _request(port, "GET", "/health", headers)
            response_headers.pop("Date", None)
            header_sets.append(response_headers)

    assert header_sets[0] == header_sets[1] == header_sets[2]


def test_a_non_ascii_authorization_header_gets_the_same_401():
    """A byte no client library would send unasked (Latin-1 `\\xe9`, sent raw on the
    wire) must not crash the handler or reset the connection: it is one more wrong
    credential, answered exactly like any other."""
    hub = _hub()
    with _served(hub) as port:
        answer = _raw(
            port,
            b"GET /health HTTP/1.0\r\nHost: 127.0.0.1\r\n"
            b"Authorization: Bearer t\xe9ken\r\n\r\n",
        )

    assert answer.startswith(b"HTTP/1.0 401")
    assert answer.endswith(b'{"error": "unauthorized"}')


# --- the process (Task 11) --------------------------------------------------------

GOOD = "tasks/fixation_detection.py"
ALLOCATION = "tasks/allocation.py"
#: What every `wlx run` here runs in: the stand-in rig's direct view, which the
#: reference tasks are written for.
_SETUP = ("--rig", RIG_FILE, "--view", "direct", "--kind", "training", "--accept-warnings")
#: The eight-hour reference config: a session under it runs until it is stopped.
EIGHT_HOURS = "tasks/eight_hour_bounds.py"
#: What the fixation task needs set to run headless (as in `test_cli.py`).
_TASK_SETS = [
    "--set", "fix_acquisition=4.0",
    "--set", "fix_hold=0.3",
    "--set", "response_deadline=0.6",
    "--set", "target_hold=0.2",
    "--set", "fix_window=2.0",
    "--set", "target_window=3.0",
    "--set", "target_x=10.0",
]

#: **Ruling 10** (P4d-2a final review), as `tests/test_cli.py`'s autouse fixture has it:
#: a `wlx run` here that cannot finish fails rather than running on until the mutation
#: harness kills the suite. The end-to-end session below declares 100,000 trials and
#: is ended by a console's `Stop` after about 900 (898 to 916 over five runs of this
#: test in the plan's pre-flight, 2026-09-26: a scratch count, not a claim about this
#: system). A mutant that breaks the `Stop` path would otherwise leave that session
#: running on its daemon thread past the test, into the rest of the suite and
#: interpreter shutdown. Flat rather than scaled to the declared trials, which are
#: deliberately unreachable here.
E2E_TRIAL_BUDGET = 20_000


def _trial_budget(monkeypatch, allowed: int, pace_s: float = 0.0) -> None:
    """Fail the session a test starts once it has run `allowed` trials: `taskd`'s
    `run_trial` raises past that, so the session faults, publishes that it did, and
    `wlx run` ends -- `tests/test_cli.py`'s budget, for the tests here that run a
    session. The session's own clocks stay under test. `pace_s` sleeps before each
    trial (`CONTROL_TRIAL_PACE_S` says why)."""
    from wl_xcon import taskd

    real, left = taskd.run_trial, [allowed]

    def run_trial(*args, **kwargs):
        left[0] -= 1
        if left[0] < 0:
            raise RuntimeError(
                "this session has run more trials than its budget "
                "(tests/test_serve.py, Ruling 10): nothing ended it"
            )
        if pace_s:
            time.sleep(pace_s)
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", run_trial)


def _main_uninterrupted(argv: list) -> int:
    """`main(argv)`, with an escaping `KeyboardInterrupt` turned into a failure --
    `tests/test_cli.py`'s helper of the same name, for its reason (P4d-2a final review
    M3): a `KeyboardInterrupt` that escapes a test ends the whole pytest run, not the
    test. Copied rather than imported, since importing `test_cli` would collect its
    tests a second time."""
    try:
        return main(argv)
    except KeyboardInterrupt:
        pytest.fail("KeyboardInterrupt escaped main(): Ctrl-C must end wlx serve cleanly")


@pytest.fixture
def server_cleanup():
    """Registers each `Server` a test builds -- kept for the tests that already
    call it, as a pass-through.

    **Fix round 3.** The actual teardown -- without calling `Server.close`, for
    the reason `_torn_down_servers`'s docstring above gives in full -- moved to
    that autouse fixture, which catches every `Server` this file builds (this
    one's own explicit registration included, since it also goes through
    `Server.__init__`) rather than only the ones a test remembered to hand to
    this one. Two independent teardowns of the same `Server` would have been
    redundant, not wrong (`_teardown_without_close`'s own steps are each
    idempotent), so there was no reason to keep both doing the work.
    """

    def _register(server):
        return server

    yield _register


#: The strip's time since the last reward before any reward (`web._reward_line`).
_NONE_YET = (
    '<span class="k">last reward</span>'
    '<span class="n"><span class="nm">none yet</span></span>'
)


def _advancing(server: Server, count: int = 2) -> list[int]:
    """Trial numbers from `server`'s event stream until `count` increasing ones are
    seen: the trial count advancing, as a person watching would see it. Bounded by
    the stream's 10 s read timeout and by a count of events, never by hope."""
    seen: list[int] = []
    with _stream(server.address[1]) as response:
        for _, payload in zip(range(20_000), _events(response)):
            found = re.search(
                r'data-trial="(\d+)"', payload["frags"].get("head-id", "")
            )
            if found and (not seen or int(found.group(1)) > seen[-1]):
                seen.append(int(found.group(1)))
            if len(seen) >= count:
                return seen
    raise AssertionError(f"the trial count never advanced: {seen}")


def test_the_console_follows_a_simulated_session_through_a_restart_to_its_end(
    tmp_path, monkeypatch, zmq_cleanup, server_cleanup
):
    """Spec §4.4's end to end, and spec §2's "restarting `wlx serve` changes nothing
    in `taskd`" (Review Focus 5): a real `wlx run --link` in the simulator, a real
    `wlx serve` on loopback, and the event stream read as a browser reads it.

    The session is ended by a console's `Stop` -- what slice b2's page will send --
    because under the eight-hour reference config nothing else would end it soon,
    and `E2E_TRIAL_BUDGET` fails it if the `Stop` never lands (Ruling 10). With no
    terminal attached -- pytest's stdin is not one -- `wlx run` records `return not
    recorded (no terminal)` and publishes nothing after the loop (P4d-2a Task 8), so
    the stop frame, `phase` still `running`, is the last one the console sees.
    """
    _trial_budget(monkeypatch, E2E_TRIAL_BUDGET)
    pub, rep = free_endpoints(2)
    first = server_cleanup(Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN))
    first.start()
    second = None
    result: dict = {}

    def _run() -> None:
        result["exit_code"] = main(
            [
                "run", GOOD,
                *_SETUP,
                "--allocation", ALLOCATION,
                "--bounds", EIGHT_HOURS,
                "--root", str(tmp_path),
                "--session-id", "2027-01-14_08",
                "--subject", "testmonk",
                "--out-of-cage-at", time.strftime("%H:%M"),
                "--delivered-today", "0",
                "--trials", "100000",
                *_TASK_SETS,
                "--link", f"{pub},{rep}",
            ]
        )

    # A daemon, so a run that a broken `Stop` never ends cannot hold the suite open.
    runner = threading.Thread(target=_run, daemon=True)
    runner.start()
    try:
        before = _advancing(first)
        first.close()

        second = server_cleanup(
            Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN)
        )
        second.start()
        after = _advancing(second)
        assert after[0] > before[-1], "the session did not run on without a console"

        # m5: the strip's time since the last reward, over the real wire -- a real
        # reward's instant on the session's clock, through a real frame, rendered by
        # a real `wlx serve` -- stops reading "none yet" once the session has paid.
        rewarded = None
        with _stream(second.address[1]) as response:
            for _, payload in zip(
                range(20_000), _events(response, deadline_s=20.0)
            ):
                strip = payload["frags"].get("strip", "")
                if '<span class="k">last reward</span>' in strip and _NONE_YET not in strip:
                    rewarded = strip
                    break
        assert rewarded is not None, "the strip never left 'none yet' for a reward"
        assert re.search(
            r'<span class="k">last reward</span><span class="n">\d+ s ago</span>',
            rewarded,
        ), rewarded

        # m5: `/health` on real telemetry, with the token, is wl-preproc's own
        # `HealthResponse` -- checked whenever their model is importable, which
        # `WLX_REQUIRE_PREPROC=1` makes a requirement of this module (as `_contract`
        # does for the tests it marks), so CI always checks it.
        status, _, health_body = _request(
            second.address[1],
            "GET",
            "/health",
            {"Authorization": f"Bearer {TOKEN}"},
        )
        assert status == 200
        assert json.loads(health_body)["verdict"] == "ok"
        if HealthResponse is not None:
            assert HealthResponse.model_validate_json(health_body).verdict == "ok"

        with zmq_cleanup(ZmqConsole(pub, rep)) as console, _stream(
            second.address[1]
        ) as response:
            events = _events(response)
            next(events)
            console.send(Stop(by=Box("e2e")))
            ended = None
            for _, payload in zip(range(20_000), events):
                if 'data-state="ended"' in payload["frags"].get("state", ""):
                    ended = payload
                    break

        assert ended is not None, "the console never showed the session ending"
        assert "stopped by e2e" in ended["frags"]["banners"]
        assert ended["live"] is False
    finally:
        # Fix round 1, M6: an assertion above this `finally` (or the `Stop` never
        # reaching the session for some other reason) used to leave the runner
        # thread with no `Stop` sent at all, riding out its full `E2E_TRIAL_BUDGET`
        # (about 13 s, the plan's pre-flight measurement) before this test's own
        # 30 s join -- close on a slow host, and a wasted 13 s on every host when
        # the thing under test is a bug that already showed itself. Sending one
        # more `Stop` here, if the session is still running, ends it at the next
        # trial boundary instead of at the budget.
        if runner.is_alive():
            try:
                with zmq_cleanup(ZmqConsole(pub, rep)) as rescue:
                    rescue.send(Stop(by=Box("e2e-cleanup")))
            except Exception:  # noqa: BLE001 -- best-effort cleanup, never masks
                pass  # the real failure above with a cleanup-path exception here
        runner.join(timeout=30)
        first.close()
        if second is not None:
            second.close()
    assert not runner.is_alive(), "wlx run did not finish once it was stopped"
    # Both servers' `ZmqConsole`s and `main()`'s own `ZmqLink` were built inside
    # threads this test cannot register with `zmq_cleanup`. `_every_zmq_context_released`
    # destroys their contexts at teardown. The `gc.collect()` that used to stand here was
    # where `link.close`'s mutant deadlocked (`tests/_zmq_release.py`).
    # Fix round 1, M6: a `KeyError` here, if `_run`'s thread crashed before ever
    # setting `result["exit_code"]`, pointed at this line instead of at whatever
    # actually crashed `_run` -- a stack trace whose most useful frame is missing.
    assert "exit_code" in result, (
        "wlx run's thread never recorded an exit code -- it likely raised before "
        "main() returned; check this test's own thread for the real traceback"
    )
    assert result["exit_code"] == 0


def _until_refused(server: Server, publish, expect: str) -> str:
    """Publish until the hub says it refused a frame for `expect`'s reason: a PUB
    socket drops what it sends before a subscription lands, so one send proves
    nothing."""
    for _ in range(250):
        publish()
        rejected = server.hub.snapshot(on_box=True, stale_after_s=30.0)[1].rejected
        if rejected and expect in rejected:
            return rejected
        time.sleep(0.02)
    raise AssertionError(f"the server never said it refused a frame ({expect!r})")


def test_a_frame_this_console_cannot_read_is_shown_as_refused_not_guessed(
    zmq_cleanup, server_cleanup
):
    """Review Focus 1: a frame of another schema -- a schema-6 `wlx run` beside this
    `wlx serve`, which this slice's own upgrade makes likely -- and a packet that is
    no frame at all. Each is said, neither is shown, and serving goes on."""
    import msgpack

    link = zmq_cleanup(
        ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0")
    )
    server = server_cleanup(
        Server(
            sub=link.pub_endpoint,
            req=link.rep_endpoint,
            http=("127.0.0.1", 0),
            token=TOKEN,
        )
    )
    server.start()
    try:
        why = _until_refused(
            server, lambda: link.publish(replace(frame(), schema=6)), "schema 6"
        )
        assert f"this console reads schema {SCHEMA}" in why
        assert server.hub.snapshot(on_box=True, stale_after_s=30.0)[0] is None

        why = _until_refused(
            server,
            lambda: link._pub.send(msgpack.packb({"schema": SCHEMA}, use_bin_type=True)),
            "could not be decoded",
        )
        assert "KeyError" in why

        for _ in range(250):
            link.publish(frame())
            shown, seen = server.hub.snapshot(on_box=True, stale_after_s=30.0)
            if shown is not None:
                break
            time.sleep(0.02)
        assert shown is not None and seen.rejected is None
        assert _request(server.address[1], "GET", "/")[0] == 200
    finally:
        server.close()


#: A schema-6 frame's own field set (`link.py`'s schema docstring, entry 6), built
#: by hand rather than via `replace(frame(), schema=6)`: that helper starts from a
#: *schema-7* frame and only overwrites `schema`, so it still carries `task`,
#: `allocation`, `bounds_config`, `params`, `floor_ml`, `out_of_cage_limit_s`,
#: `wall_at`, `last_reward_at` and `recent_outcomes` -- every field schema 7 added.
#: A real schema-6 `wlx run` never sends those at all (fix round 1, I3).
_SCHEMA_6_PAYLOAD = {
    "schema": 6,
    "session_id": "2027-01-14_08",
    "subject": "testmonk",
    "trial_index": 5,
    "block": "block-1",
    "stopped_because": None,
    "stop_kind": None,
    "phase": "running",
    "fluid_session_ml": 12.5,
    "fluid_today_ml": 12.5,
    "shortfall_ml": 0.0,
    "out_of_cage_seconds": 300.0,
    "chair_seconds": None,
    "in_session_seconds": 300.0,
    "deployment": "cage_side",
    "duration_warning": None,
    "outcomes": {"correct": 3},
    "hangs": 0,
    "owed": {},
    "staged": [],
    "refusals": [],
    "refusals_dropped": 0,
}


def test_a_real_schema_6_frame_is_refused_by_name_not_a_keyerror(
    zmq_cleanup, server_cleanup
):
    """Fix round 1, I3: `test_a_frame_this_console_cannot_read_is_shown_as_refused_not_guessed`'s
    schema-6 case above uses `replace(frame(), schema=6)`, which only overwrites the
    `schema` field on an otherwise-complete schema-7 frame -- `task` and the rest of
    schema 7's additions are still on it, so `decode` (before this fix) sailed past
    building the whole `Telemetry` and only its `schema != SCHEMA` check afterward
    ever fired.

    A real schema-6 `wlx run` sends none of those fields. Before this fix, `decode`
    read fields in encoding order and hit `data["task"]` -- missing from a genuine
    schema-6 payload -- before it ever compared `schema`, so `wlx serve` showed
    "a telemetry frame could not be decoded, so it is not shown: KeyError: 'task'"
    instead of naming the schema mismatch it actually was."""
    link = zmq_cleanup(
        ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0")
    )
    server = server_cleanup(
        Server(
            sub=link.pub_endpoint,
            req=link.rep_endpoint,
            http=("127.0.0.1", 0),
            token=TOKEN,
        )
    )
    server.start()
    try:
        import msgpack

        why = _until_refused(
            server,
            lambda: link._pub.send(
                msgpack.packb(_SCHEMA_6_PAYLOAD, use_bin_type=True)
            ),
            "schema 6",
        )
        assert f"this console reads schema {SCHEMA}" in why
        assert "KeyError" not in why
        assert "could not be decoded" not in why
    finally:
        server.close()


def test_closing_the_server_stops_serving(server_cleanup):
    pub, rep = free_endpoints(2)
    server = server_cleanup(Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN))
    server.start()
    port = server.address[1]
    assert _request(port, "GET", "/")[0] == 200

    server.close()
    server.close()

    with pytest.raises(OSError):
        _request(port, "GET", "/")


def test_closing_the_server_stops_its_threads_and_open_streams(server_cleanup):
    """Fix round 1, I2: the security review's mutants -- deleting `self._stop.set()`
    or `self.hub.close()` in `Server.close` -- passed every existing `Server` test,
    each merely 5 s slower (the `.join(timeout=5)` calls timing out rather than
    returning promptly). None of those tests checked what `close()` is actually
    supposed to stop: this one does, three ways.

    Bounded well under the 5 s join cap (2 s), so a mutant that reintroduces either
    deletion fails this test in seconds -- not by hanging the suite, and not merely
    by being slower than an assertion nobody wrote."""
    pub, rep = free_endpoints(2)
    server = server_cleanup(Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN))
    server.start()

    with _stream(server.address[1]) as response:
        started = time.monotonic()
        server.close()
        elapsed_close = time.monotonic() - started

        drain_started = time.monotonic()
        ended = _read_to_eof(response, within_s=5.0)
        elapsed_drain = time.monotonic() - drain_started

    assert elapsed_close < 2.0, f"close() took {elapsed_close:.2f}s (want well under 5s)"
    assert ended, "an /events stream open when close() ran was still sending 5 s later"
    assert elapsed_drain < 2.0, (
        f"an /events stream open when close() ran took {elapsed_drain:.2f}s to see "
        f"EOF (want well under 5s)"
    )
    assert not server._telemetry.is_alive(), "the telemetry thread outlived close()"
    assert not server._web.is_alive(), "the HTTP thread outlived close()"


def _token_file(tmp_path, text: str = f"{TOKEN}\n") -> Path:
    path = tmp_path / "health.token"
    path.write_text(text, encoding="utf-8")
    return path


def _serve_args(
    tmp_path,
    *,
    token: Path | None = None,
    link: str = "tcp://127.0.0.1:5571,tcp://127.0.0.1:5572",
    http: str = "127.0.0.1:0",
    extra: tuple = (),
) -> list:
    return [
        "serve",
        "--link", link,
        "--http", http,
        "--health-token-file", str(token if token is not None else _token_file(tmp_path)),
        *extra,
    ]


def test_wlx_serve_serves_until_interrupted_then_closes(
    tmp_path, monkeypatch, capsys, server_cleanup
):
    pub, rep = free_endpoints(2)
    seen: dict = {}

    def interrupted(server: Server) -> None:
        server_cleanup(server)
        seen["port"] = server.address[1]
        seen["page"] = _request(seen["port"], "GET", "/")[0]
        seen["health"] = _request(
            seen["port"], "GET", "/health", {"Authorization": f"Bearer {TOKEN}"}
        )[0]
        raise KeyboardInterrupt

    monkeypatch.setattr(serve, "_wait", interrupted)

    assert _main_uninterrupted(_serve_args(tmp_path, link=f"{pub},{rep}")) == 130
    assert seen["page"] == 200 and seen["health"] == 200
    captured = capsys.readouterr()
    assert f"http://127.0.0.1:{seen['port']}/" in captured.out
    assert "the session keeps running on the box" in captured.err
    with pytest.raises(OSError):
        _request(seen["port"], "GET", "/")


def _startup_line(
    tmp_path, monkeypatch, capsys, http: str, hosts: tuple = (), reported: str | None = None
) -> tuple:
    """Serve on `http`, fetch `/` once for each `Host` in `hosts` (each with the bound
    port), then Ctrl-C; return `(port, statuses, the startup line)`. Every request goes
    to 127.0.0.1, so a `Host` naming this box is tested with no name looked up.

    `reported` is the address the bound server reports, in place of the one it bound:
    a wildcard bind's line is tested on a loopback bind, never one the LAN can reach
    (the review's N3)."""
    seen: dict = {}
    if reported is not None:
        monkeypatch.setattr(
            Server, "address", property(lambda self: (reported, self._http.server_address[1]))
        )

    def interrupted(server: Server) -> None:
        port = server.address[1]
        seen["port"] = port
        seen["statuses"] = [
            _request(port, "GET", "/", {"Host": f"{host}:{port}"})[0] for host in hosts
        ]
        raise KeyboardInterrupt

    monkeypatch.setattr(serve, "_wait", interrupted)
    assert _main_uninterrupted(_serve_args(tmp_path, http=http)) == 130
    [line] = [said for said in capsys.readouterr().out.splitlines() if "the console is at" in said]
    return seen["port"], seen["statuses"], line


def test_a_wildcard_bind_names_the_boxs_host_name_and_localhost_never_0_0_0_0():
    """XC-045: `--http 0.0.0.0:PORT` printed `the console is at http://0.0.0.0:PORT/`,
    an address no browser can open. A wildcard bind now names this box by its host
    name and `localhost` for this box itself, and says it listens on all interfaces."""
    said = serve._console_at("0.0.0.0", 8080, "rig-pc")

    assert said == "http://rig-pc:8080/ (listening on all interfaces; http://localhost:8080/ on this box)"


def test_the_host_name_a_wildcard_bind_prints_is_one_the_page_answers_to(
    tmp_path, monkeypatch, capsys
):
    """XC-045, the path: `run` names this box by `socket.gethostname()`, read with no
    network request, and the page's `Host` check (`box_names`) answers to that name and
    to `localhost`, which the fetches prove; the rest of the line is unchanged. Bound on
    loopback, with the server reporting the wildcard (`_startup_line`'s `reported`)."""
    name = socket.gethostname()
    lowered = name.lower()
    if not name or not name.isascii() or serve.names_loopback(lowered) or lowered.startswith(
        "localhost."
    ):
        pytest.skip(f"this machine's host name {name!r} is not one the line names")

    port, statuses, line = _startup_line(
        tmp_path, monkeypatch, capsys, "127.0.0.1:0", hosts=(name, "localhost"), reported="0.0.0.0"
    )

    assert "0.0.0.0" not in line
    assert (
        f"wlx serve: the console is at http://{name}:{port}/ (listening on all interfaces; "
        f"http://localhost:{port}/ on this box), reading "
    ) in line
    assert "; GET /health needs the bearer token" in line
    assert statuses == [200, 200], "a URL the line names was refused by the page's Host check"


def test_a_specific_bind_names_its_own_address_and_nothing_else(tmp_path, monkeypatch, capsys):
    """XC-045's other half: a bind on one address is its own URL, as before, with no
    word about interfaces it does not listen on."""
    port, _, line = _startup_line(tmp_path, monkeypatch, capsys, "127.0.0.1:0")

    assert f"wlx serve: the console is at http://127.0.0.1:{port}/, reading " in line
    assert "all interfaces" not in line and "localhost" not in line


@pytest.mark.parametrize(
    "name",
    [
        "",
        "localhost",
        "LocalHost",
        "127.0.0.1",
        "127.0.1.1",
        "localhost.localdomain",
        "rig.localhost",
        "rïg-pc",
    ],
)
def test_a_wildcard_bind_with_no_usable_host_name_names_localhost(name):
    """XC-045: a host name that is empty, names loopback, or is not ASCII is no URL
    for another machine, so the line names `localhost` alone and says where else to
    look -- still never `0.0.0.0`. Loopback is `names_loopback`'s (`localhost`, or a
    loopback address such as Debian's `127.0.1.1`), or what it does not know: RHEL's
    `localhost.localdomain`, and a name in `.localhost`. A non-ASCII name a browser
    sends punycoded, which the page's `Host` check does not know."""
    said = serve._console_at("0.0.0.0", 8080, name)

    assert said == (
        "http://localhost:8080/ on this box (listening on all interfaces; from another "
        "machine, use this box's name or address)"
    )


class _OneFrameThenNothingConsole:
    """A fake `ZmqConsole`: one good frame on its first `receive()`, then a
    `TimeoutError` -- deterministic, no real socket, no timing dependency. Stands
    in for `_link.ZmqConsole` in the fix round 1, I1(b) tests below, so a fatal
    exception past that one frame is exercised the instant `_listen` starts,
    rather than waiting on a real PUB/SUB round trip that could in principle be
    slow on a loaded host."""

    def __init__(self, *args, **kwargs) -> None:
        self._served = False

    def receive(self):
        if self._served:
            raise TimeoutError("no more simulated frames")
        self._served = True
        return frame()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info) -> None:
        return None


def test_wlx_serve_ends_with_a_sentence_when_the_telemetry_thread_cannot_start(
    tmp_path, monkeypatch, capsys
):
    """Fix round 1, I1(b): before this fix, `ZmqConsole(...)` construction (the
    `with` statement at the top of `Server._listen`) sat outside every `try`, so a
    `--link` that parsed but that ZeroMQ itself refused at connect time --
    `tcp://127.0.0.1:abc`, a wildcard host, an unknown scheme -- raised out of a
    daemon thread. `threading`'s default excepthook prints that once to stderr and
    the thread is simply gone: `wlx serve` kept its HTTP server up and `/health`
    kept saying `ok` on the last frame it ever received, forever.

    `_link.ZmqConsole` is monkeypatched to raise on construction rather than
    reproduced with a real endpoint zmq happens to reject on this host/zmq
    version: `parse_link` (I1(a), same fix round) already refuses every endpoint
    shape the security review found that reaches this point, so a *real*
    zmq-raises-at-connect reproduction would depend on some other, unlisted zmq
    quirk instead of the one behavior this test exists to pin -- that whatever
    reaches this point and raises ends the process with a sentence.
    """

    def _raises_on_construction(*args, **kwargs):
        raise RuntimeError("simulated: this transport cannot connect")

    monkeypatch.setattr(serve._link, "ZmqConsole", _raises_on_construction)

    exit_code = _main_uninterrupted(_serve_args(tmp_path))
    captured = capsys.readouterr()

    assert exit_code == 1
    assert "wlx serve: the telemetry thread stopped" in captured.err
    assert "simulated: this transport cannot connect" in captured.err
    assert "the session is unaffected" in captured.err


def test_a_fatal_exception_with_no_message_is_named_plainly(
    tmp_path, monkeypatch, capsys
):
    """Fix round 3, M1: `_fatal_reason` built `f"{type(exc).__name__}: {exc}"`
    inline, so an exception raised with no message (`RuntimeError()`, no argument,
    `str(exc) == ""`) printed a dangling `"...stopped: RuntimeError: ; the
    session is unaffected"` -- the same trailing colon-and-space fix round 2,
    M-e already fixed for `link.FrameError`'s own message (`link._describe`),
    reachable here too since this was a second, independent place that built the
    same shape of string by hand instead of sharing that helper."""

    def _raises_with_no_message(*args, **kwargs):
        raise RuntimeError()

    monkeypatch.setattr(serve._link, "ZmqConsole", _raises_with_no_message)

    exit_code = _main_uninterrupted(_serve_args(tmp_path))
    captured = capsys.readouterr()

    assert exit_code == 1
    assert (
        "wlx serve: the telemetry thread stopped: RuntimeError; "
        "the session is unaffected"
    ) in captured.err
    assert "RuntimeError: ;" not in captured.err
    assert "RuntimeError:\n" not in captured.err


def test_wlx_serve_ends_with_a_sentence_when_offering_a_frame_raises(
    tmp_path, monkeypatch, capsys
):
    """Fix round 1, I1(b): not only a failure at construction -- anything
    unexpected escaping the receive loop must end the process too, not just a
    decode/schema problem (`link.FrameError`, handled separately and non-fatally).
    `Hub.offer` stands in for any future bug in the hub itself; `_OneFrameThenNothingConsole`
    hands `_listen` one good, schema-7 frame deterministically so `offer` is
    reached on the very first iteration."""
    monkeypatch.setattr(serve._link, "ZmqConsole", _OneFrameThenNothingConsole)

    def _raises(self, telemetry) -> None:
        raise RuntimeError("simulated: the hub could not accept this frame")

    monkeypatch.setattr(Hub, "offer", _raises)

    exit_code = _main_uninterrupted(_serve_args(tmp_path))
    captured = capsys.readouterr()

    assert exit_code == 1
    assert "wlx serve: the telemetry thread stopped" in captured.err
    assert "simulated: the hub could not accept this frame" in captured.err
    assert "the session is unaffected" in captured.err


def test_wlx_serve_ends_with_a_sentence_for_a_link_zmq_refuses_for_real(
    tmp_path, capsys
):
    """Fix round 2, M-d. Not a monkeypatch this time (CLAUDE.md: "test the path,
    not the piece") -- both tests above stub `_link.ZmqConsole`/`Hub.offer`, which
    covers the *shape* of a fatal telemetry failure but never proves a real one
    reaches the same ending. `tcp://a b:5571` (a space inside the host) is
    accepted by `parse_link`/`_refuse_unless_tcp_endpoint`: a space is not `*`,
    and it never reaches port validation, since the host is everything before the
    last `:`. ZeroMQ itself refuses to connect to it
    (`zmq.error.ZMQError: Invalid argument`, confirmed by hand against a bare
    `zmq.Context().socket(zmq.SUB).connect(...)` before writing this test) inside
    the telemetry thread, which is exactly the transport failure I1(b) (fix round
    1) exists to end the process on rather than hide.
    """
    exit_code = _main_uninterrupted(
        _serve_args(tmp_path, link="tcp://a b:5571,tcp://127.0.0.1:5572")
    )
    captured = capsys.readouterr()

    assert exit_code == 1
    assert "wlx serve: the telemetry thread stopped" in captured.err
    assert "the session is unaffected" in captured.err


def test_wlx_serve_returns_130_for_a_ctrl_c_between_construction_and_wait(
    tmp_path, monkeypatch, capsys
):
    """Fix round 1, M5: `server.start()` and the startup print used to sit before
    the `try`/`except KeyboardInterrupt` this function wraps `_wait` in, so a
    Ctrl-C landing there -- after `Server()` is built but before the first
    `_wait` call -- escaped as a bare `KeyboardInterrupt` traceback instead of the
    130 every other interruption path here returns."""
    real_start = Server.start

    def _start_then_interrupt(self) -> None:
        real_start(self)
        raise KeyboardInterrupt

    monkeypatch.setattr(Server, "start", _start_then_interrupt)

    exit_code = _main_uninterrupted(_serve_args(tmp_path))
    captured = capsys.readouterr()

    assert exit_code == 130
    assert "the session keeps running on the box" in captured.err


def test_wlx_serve_closes_cleanly_when_ctrl_c_lands_inside_start(
    tmp_path, monkeypatch, capsys
):
    """Fix round 2, N2. A Ctrl-C landing *inside* `Server.start()` itself -- after
    `self._telemetry.start()` but before `self._web.start()` -- used to leave
    `close()` calling `self._http.shutdown()` on a `serve_forever()` that never
    ran, which the stdlib's own docs say blocks forever. The reviewer confirmed it
    by stack: `wait <- wait <- shutdown <- close <- run`.

    `threading.Thread.start` is monkeypatched to raise `KeyboardInterrupt` only for
    the thread named `"wlx-serve-http"` (`Server.__init__`'s own name for `_web`),
    so the telemetry thread starts normally and `Server.start()` itself runs
    unmodified -- this is `_web.start()` failing, not a reimplementation of
    `start()`.

    Run on a background thread with a bounded `join`, per this round's own rule
    (N1) that nothing here waits unboundedly: if `close()` regresses back to
    hanging, this test fails in ~10 s instead of joining the mutation gate's list
    of things that time out at 300 s doing nothing.
    """
    real_thread_start = threading.Thread.start

    def _start(self) -> None:
        if self.name == "wlx-serve-http":
            raise KeyboardInterrupt
        return real_thread_start(self)

    monkeypatch.setattr(threading.Thread, "start", _start)

    result: dict = {}

    def _run() -> None:
        result["exit_code"] = _main_uninterrupted(_serve_args(tmp_path))

    runner = threading.Thread(target=_run, daemon=True)
    runner.start()
    runner.join(timeout=10)

    assert not runner.is_alive(), (
        "wlx serve did not return within 10s of a Ctrl-C landing inside start() "
        "(fix round 2, N2: close() must not hang on shutdown() for a "
        "serve_forever() that never ran)"
    )
    captured = capsys.readouterr()
    assert result.get("exit_code") == 130, (
        f"expected 130 (Ctrl-C), got {result.get('exit_code')!r}: {captured.err}"
    )
    assert "the session keeps running on the box" in captured.err


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="a POSIX signal; Ctrl-C on Windows is UNVERIFIED (`serve._wait`)",
)
def test_wlx_serve_exits_130_on_a_real_sigint(tmp_path):
    """Every other Ctrl-C test here raises `KeyboardInterrupt` through a monkeypatch,
    so none shows that a real SIGINT ends a serving `wlx serve` at all. This one
    starts it as its own process -- the real `_wait`, not this file's bounded
    stand-in -- waits for its address line, fetches the page from it, sends SIGINT,
    and reads 130 and the sentence. Every wait is bounded, and the process is killed
    if it outlives one.

    The child starts with SIGINT at its default, as a terminal gives it, whatever
    this run inherited. A suite started as a background job -- `nohup ... &`, or a
    mutation sweep launched that way -- has SIGINT ignored, an ignored signal
    survives exec, and Python installs its `KeyboardInterrupt` handler only over the
    default. Without this the test failed there, and every mutation baseline with
    it, while passing at a terminal (2026-09-27)."""
    command = [
        sys.executable,
        "-c",
        "import sys; from wl_xcon.cli import main; sys.exit(main(sys.argv[1:]))",
        *_serve_args(tmp_path),
    ]
    process = subprocess.Popen(
        command,
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
    )
    try:
        first_line: queue.Queue = queue.Queue()
        threading.Thread(
            target=lambda: first_line.put(process.stdout.readline()), daemon=True
        ).start()
        try:
            address = first_line.get(timeout=30)
        except queue.Empty:
            pytest.fail("wlx serve never printed its address within 30 s")
        found = re.search(r"the console is at http://127\.0\.0\.1:(\d+)/", address)
        assert found, address
        assert _request(int(found.group(1)), "GET", "/")[0] == 200

        process.send_signal(signal.SIGINT)
        _, err = process.communicate(timeout=15)

        assert process.returncode == 130, err
        assert "the session keeps running on the box" in err
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def test_serving_waits_for_the_operator(_bounded_real_wait):
    """A `_wait` that returned would end the console the moment it started.

    `_wait` blocks on a real `Server`'s `_fatal` `Event` -- set when the telemetry
    thread dies (Ruling 9) -- rather than looping on its own, so this stub carries
    one that is never set; `server=None` does not work, since `_wait` reads
    `server._fatal` unconditionally.

    This file's autouse `_bounded_real_wait` fixture replaces
    `serve._wait` everywhere else with a bounded stand-in, so a mutant that breaks
    the real one fails a test instead of hanging the suite -- but that means
    `serve._wait` is no longer the real function by the time a test body runs.
    This test is explicitly about the *real* function's own blocking behavior, so
    it takes the fixture itself and calls the reference it returns (captured
    before the patch) rather than `serve._wait`. Still bounded on its own
    (`join(timeout=0.2)`): a test that exists to prove something never returns
    must never wait on it unboundedly to find out."""
    waiter = threading.Thread(
        target=_bounded_real_wait, args=(SimpleNamespace(_fatal=threading.Event()),), daemon=True
    )
    waiter.start()
    waiter.join(timeout=0.2)

    assert waiter.is_alive()


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("", "is empty"),
        ("   \n", "is empty"),
        ("tök\n", "non-ASCII"),
        # Fix round 1, M2: `.strip()` only removes *leading/trailing* whitespace,
        # so a second line survives inside the token -- no HTTP header can carry
        # it, and `hmac.compare_digest` would never see the wl-works's correct
        # token match, since wl-works cannot send a newline in a header value.
        (f"{TOKEN}\nsecond-line\n", "cannot be carried in a header"),
    ],
)
def test_wlx_serve_refuses_a_token_it_cannot_use(tmp_path, text, why):
    with pytest.raises(SystemExit, match=why):
        main(_serve_args(tmp_path, token=_token_file(tmp_path, text)))


def test_wlx_serve_refuses_a_token_file_inside_the_repository(tmp_path):
    """Spec §2: a token file, never the repository, refused through `wlx serve`
    itself. The checkout is built in `tmp_path` -- a `.git` directory beside the
    token -- so this passes or fails on the refusal, wherever the suite runs, and not
    on whether this copy of the code happens to sit in a git checkout."""
    checkout = tmp_path / "checkout"
    (checkout / ".git").mkdir(parents=True)
    inside = _token_file(checkout)

    with pytest.raises(SystemExit, match="inside this repository"):
        main(_serve_args(tmp_path, token=inside))


def test_read_token_refuses_a_file_inside_any_git_checkout_not_just_this_one(
    tmp_path,
):
    """Fix round 1, M1: `_REPO_ROOT` was `Path(__file__).resolve().parents[1]` --
    somewhere in `site-packages` for a non-editable install of `wl_xcon`,
    guarding nothing there -- and the test above computed the very same expression
    to check against, so it agreed with the refusal regardless of whether that path
    was a real git checkout. Walking up from the token file itself, looking for a
    `.git` entry, catches a checkout wherever it actually is, and works whether
    `.git` is a directory (an ordinary clone) or a file (a worktree, this session's
    own worktree among them -- `git worktree`'s own on-disk layout)."""
    as_directory = tmp_path / "repo-with-git-dir"
    (as_directory / ".git").mkdir(parents=True)
    token_under_dir_repo = as_directory / "health.token"
    token_under_dir_repo.write_text(f"{TOKEN}\n", encoding="utf-8")

    as_worktree = tmp_path / "repo-with-git-file"
    as_worktree.mkdir()
    (as_worktree / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x\n", encoding="utf-8")
    token_under_worktree = as_worktree / "health.token"
    token_under_worktree.write_text(f"{TOKEN}\n", encoding="utf-8")

    outside = tmp_path / "not-a-checkout" / "health.token"
    outside.parent.mkdir()
    outside.write_text(f"{TOKEN}\n", encoding="utf-8")

    with pytest.raises(SystemExit, match="inside this repository"):
        serve.read_token(token_under_dir_repo)
    with pytest.raises(SystemExit, match="inside this repository"):
        serve.read_token(token_under_worktree)
    assert serve.read_token(outside) == TOKEN


def test_wlx_serve_refuses_a_token_file_it_cannot_read(tmp_path):
    with pytest.raises(SystemExit, match="cannot read"):
        main(_serve_args(tmp_path, token=tmp_path / "missing.token"))


@pytest.mark.parametrize(
    "link",
    [
        "tcp://127.0.0.1:5571",
        "tcp://127.0.0.1:1,tcp://127.0.0.1:2,tcp://127.0.0.1:3,tcp://127.0.0.1:4,"
        "tcp://127.0.0.1:5",
        ",tcp://127.0.0.1:5572",
        "tcp://127.0.0.1:1,tcp://127.0.0.1:2,,tcp://127.0.0.1:4",
    ],
)
def test_wlx_serve_refuses_a_link_that_is_not_two_three_or_four_endpoints(tmp_path, link):
    """Demo mode §3.8 added the fourth, a demo's gaze endpoint: one, five, or an empty one
    among them is still refused, before anything connects."""
    with pytest.raises(SystemExit, match="two, three or four"):
        main(_serve_args(tmp_path, link=link))


def test_parse_link_strips_whitespace_around_each_endpoint():
    """Fix round 1, I1(a): the security review's own reproduction was a `--link`
    with a space after the comma -- `"tcp://127.0.0.1:5571, tcp://127.0.0.1:5572"`
    -- which the old `parse_link` returned with the leading space still on the
    second endpoint, still `"://"`-shaped, so it passed straight through and only
    ZeroMQ noticed, inside the telemetry thread, with no `try` around it (I1(b)).
    Two endpoints give no mark endpoint (P4d-2b b2a); a third is it. Neither gives a gaze
    endpoint (demo mode §3.8)."""
    assert serve.parse_link("tcp://127.0.0.1:5571, tcp://127.0.0.1:5572") == (
        "tcp://127.0.0.1:5571",
        "tcp://127.0.0.1:5572",
        None,
        None,
    )
    assert serve.parse_link("tcp://127.0.0.1:1, tcp://127.0.0.1:2 ,tcp://127.0.0.1:3") == (
        "tcp://127.0.0.1:1",
        "tcp://127.0.0.1:2",
        "tcp://127.0.0.1:3",
        None,
    )


@pytest.mark.parametrize(
    ("link", "why"),
    [
        # The security review's own reproduction, RE-CHECKED here as a positive
        # case above and as the four negatives it named below: each of these
        # passed the old `parse_link` (every half still contained "://") and only
        # made ZeroMQ raise once the telemetry thread tried to connect (I1(b)).
        ("tcp://127.0.0.1:abc,tcp://127.0.0.1:5572", "decimal"),
        ("tcp://127.0.0.1,tcp://127.0.0.1:5572", "port"),
        ("tcp://*:5571,tcp://127.0.0.1:5572", "wildcard"),
        ("foo://127.0.0.1:5571,tcp://127.0.0.1:5572", "tcp://HOST:PORT"),
        # Not one of the review's probes, but the same shape: two endpoints, no
        # scheme on either -- moved here from
        # `test_wlx_serve_refuses_a_link_that_is_not_two_endpoints` (fix round 1),
        # since "5571,5572" really is two endpoints, just not `tcp://` ones, and
        # deserves its own sentence rather than borrowing "exactly two"'s.
        ("5571,5572", "tcp://HOST:PORT"),
        # Three parts, which is a count `--link` takes since P4d-2b b2a, none of
        # them an endpoint (this was "not two endpoints" in b1).
        ("a,b,c", "tcp://HOST:PORT"),
    ],
)
def test_wlx_serve_refuses_a_link_endpoint_zmq_would_choke_on(tmp_path, link, why):
    with pytest.raises(SystemExit, match=why):
        main(_serve_args(tmp_path, link=link))


@pytest.mark.parametrize(
    "http",
    [
        "8080",
        "localhost:",
        "127.0.0.1:99999",
        "[::1]:8080",
        "::1:8080",
        # Fix round 1, M3: "²" (superscript two) is a digit by
        # `str.isdigit()`'s reckoning but not by `int()`'s -- the old check used
        # the former and let `int(port)` raise a bare, uncaught `ValueError`
        # instead of this function's own sentence.
        "127.0.0.1:²",
    ],
)
def test_wlx_serve_refuses_an_address_it_cannot_serve_on(tmp_path, http):
    with pytest.raises(SystemExit, match="HOST:PORT"):
        main(_serve_args(tmp_path, http=http))


@pytest.mark.parametrize("stale", ["0", "-5", "nan", "inf"])
def test_wlx_serve_refuses_a_stale_after_that_is_not_a_positive_time(tmp_path, stale):
    with pytest.raises(SystemExit, match="--stale-after"):
        main(_serve_args(tmp_path, extra=("--stale-after", stale)))


# --- P4d-2b b2a: every request's Host (spec §2, §5.3) --------------------------------


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ("127.0.0.1:8080", "127.0.0.1"),
        ("LocalHost:8080", "localhost"),
        ("localhost", "localhost"),
        ("[::1]:8080", "::1"),
        ("[::1]", "::1"),
        ("Rig3.Lab.example:80", "rig3.lab.example"),
        (None, None),
        ("", None),
        ("::1", None),
        ("127.0.0.1:80x", None),
        ("[::1:8080", None),
        ("[]:80", None),
        ("h\xe9te:80", None),
    ],
)
def test_host_name_is_the_name_a_host_header_gives(header, name):
    assert host_name(header) == name


def test_names_loopback_is_localhost_and_the_loopback_addresses_alone():
    assert all(names_loopback(n) for n in ("localhost", "127.0.0.1", "127.8.9.10", "::1"))
    assert not any(names_loopback(n) for n in (None, "mac.lab", "192.168.1.92", "localhost.evil"))


def test_box_names_are_loopback_this_boxs_own_names_and_addresses_and_the_allowed(
    monkeypatch,
):
    """The defaults (spec §5.3): loopback and the box's own host names and addresses;
    `--allow-host` adds names. Read from the host's resolver, which a test pins."""
    monkeypatch.setattr(serve.socket, "gethostname", lambda: "Rig3")
    monkeypatch.setattr(serve.socket, "getfqdn", lambda: "rig3.lab.example")
    found = {
        "rig3": [(2, 1, 6, "", ("192.168.1.92", 0))],
        "rig3.lab.example": [(30, 1, 6, "", ("fe80::1%en0", 0, 0, 1))],
    }

    def getaddrinfo(name, port):
        if name not in found:
            raise OSError("no such name")
        return found[name]

    monkeypatch.setattr(serve.socket, "getaddrinfo", getaddrinfo)

    assert box_names(("Other.Name ", "")) == frozenset(
        {
            "localhost", "127.0.0.1", "::1",
            "rig3", "rig3.lab.example", "192.168.1.92", "fe80::1",
            "other.name",
        }
    )


def test_a_lookup_that_fails_leaves_loopback_and_the_allowed(monkeypatch):
    monkeypatch.setattr(serve.socket, "gethostname", lambda: "")
    monkeypatch.setattr(serve.socket, "getfqdn", lambda: "")

    assert box_names(("rig3",)) == LOOPBACK_NAMES | {"rig3"}


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/"), ("GET", "/events"), ("GET", "/health"), ("GET", "/nope"),
     ("POST", "/commands"), ("PUT", "/")],
)
def test_a_request_whose_host_names_another_console_gets_a_json_421(method, path):
    """Spec §2 and §5.3: every request is answered only when its `Host` names this
    console. A DNS-rebinding page's request carries its own name, and gets a JSON
    421 and no page -- not even the token check."""
    hub = _hub()
    with _served(hub) as port:
        status, headers, body = _request(
            port, method, path, {"Host": "evil.example", "Authorization": f"Bearer {TOKEN}"}
        )

    assert status == 421
    assert headers["Content-Type"] == "application/json"
    assert json.loads(body)["error"] == "misdirected request"
    assert b"<" not in body and b"evil" not in body


def test_a_request_with_no_host_at_all_is_misdirected():
    hub = _hub()
    with _served(hub) as port:
        answer = _raw(port, b"GET / HTTP/1.0\r\n\r\n")

    assert answer.startswith(b"HTTP/1.0 421")


def test_a_name_given_with_allow_host_is_answered():
    hub = _hub()
    with _served(hub, hosts=LOOPBACK_NAMES | {"rig3.lab"}) as port:
        status = _request(port, "GET", "/", {"Host": f"rig3.lab:{port}"})[0]

    assert status == 200


# --- P4d-2b b2a: POST /commands, from the box (spec §2, §5.3) --------------------------


class _Dispatch:
    """What `Server.dispatch` would be, recording each request it is handed."""

    def __init__(self, answer=(200, {"status": "sent", "said": "sent: test"})):
        self.seen: list = []
        self.answer = answer

    def __call__(self, request):
        self.seen.append(request)
        return self.answer


#: How long `_post` waits for `wlx serve`'s answer (XC-296, XC-204): the command
#: thread's own deadline -- up to `CONNECT_TIMEOUT_S` for a connection to the rig, then
#: up to `REPLY_TIMEOUT_S` for its acknowledgment, after which `wlx serve` answers *not
#: delivered* itself -- and the 5 s `_post` used to allow the whole round trip, kept for
#: the HTTP part of it. A command sent while trials run is acknowledged only at `taskd`'s
#: next trial boundary, and 5 s alone ended inside that deadline, so a slow runner failed
#: a test while `wlx serve` was still waiting as it may: `TimeoutError: timed out`, in CI
#: runs `37770387339` and `38313086333`. A scratch probe that held each acknowledgment
#: 6 s gave both of those tests that failure, at their first command sent while trials
#: ran; with this wait both pass. A rig slower than the deadline now fails a test on
#: `wlx serve`'s own *not delivered* answer, and a `wlx serve` that never answers still
#: fails one, on this timeout.
POST_ANSWER_S = CONNECT_TIMEOUT_S + REPLY_TIMEOUT_S + 5.0


def _post(port: int, body, headers: dict | None = None, *, path: str = "/commands"):
    """`POST /commands` -- or `path`, `/gaze` (demo mode) -- the way the box's own page
    sends it, unless `headers` says otherwise: loopback `Host`, this page's `Origin`, and
    JSON."""
    raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    sent = {
        "Host": f"127.0.0.1:{port}",
        "Origin": f"http://127.0.0.1:{port}",
        "Content-Type": "application/json",
    }
    sent.update(headers or {})
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=POST_ANSWER_S)
    try:
        connection.putrequest("POST", path, skip_host=True)
        for name, value in sent.items():
            if value is not None:
                connection.putheader(name, value)
        connection.putheader("Content-Length", str(len(raw)))
        connection.endheaders(raw)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def test_a_command_from_the_boxs_own_page_is_dispatched_as_the_person_named():
    """Spec §2's four checks all hold, the body is a command, and it is dispatched
    with the actor recorded as `NAME (box, unverified)` -- S9a §6: a forgeable name
    says it is unverified. The dispatch's answer is the page's."""
    dispatch = _Dispatch()
    with _served(_hub(), dispatch=dispatch) as port:
        status, answer = _post(port, {"kind": "pause", "by": " jake "})

    assert (status, answer) == (200, {"status": "sent", "said": "sent: test"})
    assert dispatch.seen == [Pause(by=Box("jake"))]


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": None},
        {"Origin": "http://evil.example"},
        {"Origin": "http://127.0.0.1:1"},
        {"Content-Type": "text/plain"},
        {"Content-Type": None},
        {"Host": "rig3.lab"},
    ],
    ids=["no-origin", "cross-site", "other-port", "text-plain", "no-type", "lan-name"],
)
def test_a_write_that_fails_one_of_the_four_checks_is_refused_with_the_sentence(headers):
    """Spec §2: a write from the box is accepted only when all four hold. A LAN name
    in `Host` -- one this console answers reads on -- is still not loopback, so the
    box's browser under that name cannot write. Each is refused with the §2
    sentence, and nothing is dispatched."""
    dispatch = _Dispatch()
    with _served(_hub(), hosts=LOOPBACK_NAMES | {"rig3.lab"}, dispatch=dispatch) as port:
        status, answer = _post(port, {"kind": "stop", "by": "jake"}, headers)

    assert status == 403
    assert answer == {"status": "refused", "said": CONTROLS_AT_THE_BOX}
    assert dispatch.seen == []


def test_a_write_from_a_peer_that_is_not_the_box_is_refused(monkeypatch):
    """The first check: a loopback peer. Every test socket is loopback, so the peer
    the handler reads is made a LAN one.

    **Fix round 1, Important 1.** `_post`'s default `Host: 127.0.0.1:{port}` made
    this test unable to fail: `names_loopback` also calls `on_box` (serve.py:367),
    so with the monkeypatch in place the `Host` check refused the request on its
    own, whether or not `may_write`'s own peer check (`on_box(self.client_
    address[0])`) was even there. `Host: localhost` and a matching `Origin` avoid
    that: `names_loopback("localhost")` is `True` on the literal alone, short-
    circuiting before it ever calls `on_box`, so only the peer check can produce
    the 403 this test asserts."""
    monkeypatch.setattr(serve, "on_box", lambda host: False)
    dispatch = _Dispatch()
    with _served(_hub(), dispatch=dispatch) as port:
        status, answer = _post(
            port,
            {"kind": "stop", "by": "jake"},
            {"Host": f"localhost:{port}", "Origin": f"http://localhost:{port}"},
        )

    assert (status, answer["said"]) == (403, CONTROLS_AT_THE_BOX)
    assert dispatch.seen == []


@pytest.mark.parametrize(
    ("body", "said"),
    [
        (b"not json", "a command is one JSON object"),
        (b"[1]", "a command is one JSON object"),
        (b"\xff", "a command is one JSON object"),
        ({"kind": "reboot", "by": "jake"}, "'reboot' is not a command"),
        ({"kind": "pause"}, "every command records who sent it"),
        ({"kind": "pause", "by": "   "}, "every command records who sent it"),
        ({"kind": "pause", "by": "j" * 65}, "every command records who sent it"),
        ({"kind": "pause", "by": "ja\nke"}, "every command records who sent it"),
        ({"kind": "pause", "by": "jake", "why": "x"}, "a pause command takes no why"),
        ({"kind": "set", "by": "jake", "name": "fix_hold", "value": True}, "neither"),
        ({"kind": "set", "by": "jake", "value": 0.4}, "names its parameter"),
        ({"kind": "schedule", "by": "jake", "at": "25:00"}, "HH:MM"),
        ({"kind": "schedule", "by": "jake", "at": "14:30", "trials": 3}, "exactly one"),
        ({"kind": "schedule", "by": "jake"}, "exactly one"),
        ({"kind": "mark", "by": "jake", "pressed_at": "now"}, "pressed_at"),
        ({"kind": "note", "by": "jake", "mark": MARK_ID_LIMIT + 1, "note": ""}, "names the mark"),
        ({"kind": "note", "by": "jake", "mark": 3, "note": "x" * 501}, "at most 500"),
        ({"kind": "reward", "by": "jake", "ml": 0.5}, "a reward command takes no ml"),
    ],
)
def test_a_body_that_is_not_a_command_is_refused_before_anything_is_queued(body, said):
    """Spec §5.3: the body is validated before anything is queued, with a sentence
    the page shows; a person with no name is told to give one (Review Focus 6)."""
    dispatch = _Dispatch()
    with _served(_hub(), dispatch=dispatch) as port:
        status, answer = _post(port, body)

    assert status == 400
    assert answer["status"] == "refused"
    assert answer["said"].startswith("not sent: ")
    assert said in answer["said"]
    assert dispatch.seen == []


@pytest.mark.parametrize(
    "body",
    [
        b'{"kind": [], "by": "jake"}',
        b'{"kind": {}, "by": "jake"}',
        ('{"kind": "mark", "by": "jake", "pressed_at": ' + str(10**400) + "}").encode("ascii"),
        ('{"kind": "schedule", "by": "jake", "ml": ' + str(10**400) + "}").encode("ascii"),
        f'{{"kind": "schedule", "by": "jake", "trials": {2**64}}}'.encode("ascii"),
    ],
    ids=[
        "kind-is-a-list",
        "kind-is-a-dict",
        "mark-pressed-at-overflows-a-float",
        "schedule-ml-overflows-a-float",
        "schedule-trials-past-the-wires-signed-range",
    ],
)
def test_a_malformed_body_of_any_shape_gets_a_json_refusal_and_nothing_is_queued(body):
    """Fix round 1, Important 2 (security review). Each of these used to escape
    `_command`'s specific `except (UnicodeDecodeError, ValueError)` and kill the
    handler thread with no answer at all: an unhashable `kind` (`TypeError` from
    `kind not in _SHAPES`, serve.py:524), and a JSON integer too large for `float`
    to carry -- `OverflowError` from `math.isfinite`, in the mark branch
    (serve.py:553) and in `link.check_schedule`'s fluid branch (link.py:933). A
    `trials` count of `2**64` is a fifth shape: no `OverflowError`, but it used to
    pass `check_schedule` (no upper bound, link.py:923), get queued, and only then
    fail inside msgpack on the command thread -- a validation failure reported as a
    *not delivered* one. Every shape now gets an ordinary JSON refusal before
    anything is queued, and the server keeps serving."""
    dispatch = _Dispatch()
    with _served(_hub(), dispatch=dispatch) as port:
        status, answer = _post(port, body)
        still_serving = _request(port, "GET", "/")[0]

    assert 400 <= status < 500, (status, answer)
    assert answer["status"] == "refused"
    assert dispatch.seen == []
    assert still_serving == 200


def test_a_body_longer_than_the_limit_or_without_a_length_is_refused_unread():
    dispatch = _Dispatch()
    with _served(_hub(), dispatch=dispatch) as port:
        too_long = _post(port, {"kind": "pause", "by": "j" * 5000})
        answer = _raw(
            port,
            (
                f"POST /commands HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n"
                f"Origin: http://127.0.0.1:{port}\r\n"
                f"Content-Type: application/json\r\n\r\n"
            ).encode("ascii"),
        )

    assert too_long == (413, {"status": "refused", "said": "a command is at most 4096 bytes"})
    assert answer.startswith(b"HTTP/1.0 400")
    assert b"Content-Length" in answer
    assert dispatch.seen == []


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"kind": "set", "by": "jake", "name": "fix_hold", "value": 1},
         SetParameter(name="fix_hold", value=1.0, by=Box("jake"))),
        ({"kind": "set", "by": "jake", "name": "shape", "value": "penguin"},
         SetParameter(name="shape", value="penguin", by=Box("jake"))),
        ({"kind": "stop", "by": "jake"}, Stop(by=Box("jake"))),
        ({"kind": "resume", "by": "jake"}, Resume(by=Box("jake"))),
        ({"kind": "cancel", "by": "jake"}, CancelScheduledStop(by=Box("jake"))),
        ({"kind": "schedule", "by": "jake", "at": "14:30"},
         ScheduleStop(kind="clock", value="14:30", by=Box("jake"))),
        ({"kind": "schedule", "by": "jake", "trials": 12},
         ScheduleStop(kind="trials", value=12, by=Box("jake"))),
        ({"kind": "schedule", "by": "jake", "ml": 5},
         ScheduleStop(kind="fluid", value=5, by=Box("jake"))),
        ({"kind": "mark", "by": "jake", "pressed_at": 1_700_000_000},
         MarkSignal(by=Box("jake"), pressed_at=1_700_000_000.0)),
        ({"kind": "mark", "by": "jake"}, MarkSignal(by=Box("jake"), pressed_at=None)),
        ({"kind": "note", "by": "jake", "mark": 7, "note": "bubble"},
         MarkNote(mark=7, note="bubble", by=Box("jake"))),
        ({"kind": "reward", "by": "jake"}, ManualReward(by=Box("jake"))),
        ({"kind": "clear", "by": "jake", "condition": "near"},
         ClearOwed(condition="near", by=Box("jake"))),
        ({"kind": "clear", "by": "jake", "condition": "near", "rest": True},
         ClearOwed(condition="near", by=Box("jake"), rest=True)),
        ({"kind": "drum", "by": "jake", "scope": "block"}, Drum(scope="block", by=Box("jake"))),
        ({"kind": "training", "by": "jake", "setting": "clear", "on": True},
         Training(setting="clear", on=True, by=Box("jake"))),
        ({"kind": "next_block", "by": "jake"}, NextBlock(by=Box("jake"))),
        ({"kind": "back_block", "by": "jake"}, BackBlock(by=Box("jake"))),
    ],
)
def test_each_command_the_page_sends_parses_to_what_the_rig_is_sent(body, expected):
    assert parse_command(body) == expected


def test_a_parse_refusal_is_a_bad_command():
    with pytest.raises(BadCommand):
        parse_command({"kind": "pause", "by": ""})


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ({"kind": "clear", "by": "jake"}, "condition is text"),
        ({"kind": "clear", "by": "jake", "condition": "near", "trials": 2}, "takes no trials"),
        ({"kind": "drum", "by": "jake", "scope": "always"}, "block, run or off"),
        ({"kind": "training", "by": "jake", "setting": "always", "on": True},
         "a training setting is clear or first_answers"),
        ({"kind": "next_block", "by": "jake", "block": "far"}, "takes no block"),
    ],
)
def test_a_clear_or_a_drum_the_page_sends_is_held_to_the_wires_rules(body, said):
    """Engine build C2a: built by the wire's own function, as the service's commands are, so the
    page hears the rig's sentence before anything is queued; the training switch too."""
    with pytest.raises(BadCommand, match=said):
        parse_command(body)


# --- P4d-2b b3a-2: the service's commands from the page ------------------------------

#: The page's `open` body, every field as the *New session* dialog (`web.openSession`) sends
#: it -- `session_kind` and `accepted` among them since engine build B's Task 14, `accepted` as
#: the dialog sends it with its box ticked: every warning the stand-in rig's idle frame lists; and
#: no number, which the sync box gives (XC-460).
OPEN_BODY = {
    "kind": "open", "by": "jake", "session_id": "", "animal": "testmonk",
    "deployment": "rig_fixed", "view": "direct", "session_kind": "training",
    "departure": "09:30", "delivered_today": 12, "answer": None, "amend_to": None,
    "amend_reason": "", "accepted": [list(pair) for pair in OPEN_ACCEPTED],
}
START_BODY = {
    "kind": "start", "by": "jake", "task": "fixation_detection.py", "values": {},
    "trials": 3, "acknowledged": ["pump calibration", "eye tracker"],
}
END_BODY = {"kind": "end", "by": "jake", "session_id": None, "returned": None, "confirm": False}
PAGE = Box("jake")


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (OPEN_BODY, OpenSession(
            by=PAGE, session_id="", animal="testmonk", deployment="rig_fixed",
            view="direct", session_kind="training", departure="09:30", delivered_today=12.0,
            answer=None, amend_to=None, amend_reason="", accepted=OPEN_ACCEPTED,
        )),
        ({**OPEN_BODY, "answer": "amend", "amend_to": "09:10", "amend_reason": "typed 9:30"},
         OpenSession(
            by=PAGE, session_id="", animal="testmonk", deployment="rig_fixed",
            view="direct", session_kind="training", departure="09:30", delivered_today=12.0,
            answer="amend", amend_to="09:10", amend_reason="typed 9:30", accepted=OPEN_ACCEPTED,
        )),
        ({"kind": "check", "by": "jake", "task": "fixation_detection.py", "values": {}},
         CheckRun(by=PAGE, task="fixation_detection.py", values={})),
        (START_BODY, StartRun(
            by=PAGE, task="fixation_detection.py", values={}, trials=3,
            acknowledged=("pump calibration", "eye tracker"),
        )),
        # Engine build C2b: the plan, by its name in the task, or none for the plain run.
        ({"kind": "check", "by": "jake", "task": "planned.py", "values": {}, "plan": "train"},
         CheckRun(by=PAGE, task="planned.py", values={}, plan="train")),
        ({**START_BODY, "plan": "train"}, StartRun(
            by=PAGE, task="fixation_detection.py", values={}, trials=3,
            acknowledged=("pump calibration", "eye tracker"), plan="train",
        )),
        ({**START_BODY, "plan": None}, StartRun(
            by=PAGE, task="fixation_detection.py", values={}, trials=3,
            acknowledged=("pump calibration", "eye tracker"),
        )),
        # The paradigms build's Task 9: the config a start names, by its name in its task, absent for
        # None (`StartRun.config`), and its values as the run's.
        ({**START_BODY, "values": {"fix_hold": 0.5, "look": "Ring"}, "config": "standard"},
         StartRun(by=PAGE, task="fixation_detection.py", values={"fix_hold": 0.5, "look": "Ring"},
                  trials=3, acknowledged=("pump calibration", "eye tracker"), config="standard")),
        ({**END_BODY, "session_id": "2027-01-14_01", "returned": "now"},
         EndSession(by=PAGE, session_id="2027-01-14_01", returned="now", confirm=False)),
        (END_BODY, EndSession(by=PAGE, session_id=None, returned=None, confirm=False)),
    ],
    ids=["open", "open-amended", "check", "start", "check-plan", "start-plan", "start-plain",
         "start-config", "end-with-return", "end-return-later"],
)
def test_each_session_command_the_page_sends_is_the_one_the_wire_would_decode(body, expected):
    """The b3a-2 plan, decision 3: a page's body is built by the wire's own function, so
    it is checked by exactly the rules the rig checks the packet by."""
    import msgpack

    from wl_xcon.link import _decode_command

    assert parse_command(body) == expected
    assert _decode_command(msgpack.packb({**body, "by": {"kind": "box", "name": "jake"}}, use_bin_type=True)) == expected


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ({**OPEN_BODY, "session_id": 7}, "session_id is text of 0 to 200 characters"),
        ({**OPEN_BODY, "session_id": "x" * 201}, "session_id is text of 0 to 200 characters"),
        ({**OPEN_BODY, "departure": ""}, "departure is text of 1 to 200 characters"),
        # The kiosk plan's Task 7 (item 7): cage_side only as a kiosk session, with its block.
        ({**OPEN_BODY, "deployment": "cage_side"}, "cage_side opens only as a kiosk session"),
        ({**OPEN_BODY, "view": "both"}, "setup is direct or stereoscope"),
        ({**OPEN_BODY, "delivered_today": "lots"}, "delivered_today is mL or nothing"),
        ({**OPEN_BODY, "delivered_today": float("inf")}, "delivered_today is mL or nothing"),
        ({**OPEN_BODY, "answer": "yes"}, "answered confirm, amend or none"),
        ({"kind": "check", "by": "jake", "task": "", "values": {}}, "task is text of 1 to 200"),
        ({"kind": "check", "by": "jake", "task": "t.py", "values": [1]}, "at most 64 named settings"),
        ({**START_BODY, "trials": "3"}, "trials are a whole number from 1"),
        ({**START_BODY, "plan": ""}, "a 'start' command's plan is text of 1 to 200 characters"),
        ({**START_BODY, "trials": True}, "trials are a whole number from 1"),
        ({**START_BODY, "acknowledged": "pump calibration"}, "acknowledged items are at most 16 names"),
        ({**START_BODY, "values": {"fix_hold": True}}, "a setting is a finite number"),
        ({**END_BODY, "confirm": "yes"}, "confirm is true or false"),
        ({**END_BODY, "returned": ""}, "returned is text of 1 to 200"),
        ({**END_BODY, "extra": 1}, "a end command takes no extra"),
        # A config's name is held to the name rule before any path is built (Task 7), and a check
        # names none: its values are the config's (Task 9).
        ({**START_BODY, "config": "../tasks"}, "a run's config is named by one name"),
        ({"kind": "check", "by": "jake", "task": "t.py", "values": {}, "config": "standard"},
         "a check command takes no config"),
        ({**OPEN_BODY, "by": " "}, "every command records who sent it"),
    ],
)
def test_a_malformed_session_command_is_refused_with_the_wires_sentence(body, said):
    """Review Focus 3: never a traceback, and the sentence the rig would have given."""
    with pytest.raises(BadCommand) as refused:
        parse_command(body)

    assert said in str(refused.value)


def test_a_session_command_from_the_boxs_page_is_dispatched_and_a_malformed_one_is_not():
    """Spec §2's four checks, as for b2a's commands: the box's page's `open` reaches the
    command path as the person named; a malformed one is a JSON 400 and reaches
    nothing."""
    dispatch = _Dispatch((200, {"status": "sent", "said": SERVICE_SENT}))
    with _served(_hub(), dispatch=dispatch) as port:
        sent = _post(port, OPEN_BODY)
        refused = _post(port, {**START_BODY, "trials": "3"})

    assert sent == (200, {"status": "sent", "said": SERVICE_SENT})
    assert refused[0] == 400 and refused[1]["said"].startswith("not sent: ")
    assert [type(request) for request in dispatch.seen] == [OpenSession]
    assert dispatch.seen[0].by == PAGE


def test_the_services_commands_are_answered_with_what_the_page_shows_next():
    """*Sent* for one of `wlx taskd`'s commands says the page shows what it did; b2a's
    sentence -- "acts on it at its next trial boundary" -- is a run's, and stays theirs.
    Each is handed to the command thread once."""
    pub, rep = free_endpoints(2)
    server = Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN)
    sender = _Answers(None)
    server._commands.submit = lambda work: work(sender)
    check = CheckRun(by=PAGE, task="fixation_detection.py", values={})

    assert server.dispatch(check) == (200, {"status": "sent", "said": SERVICE_SENT})
    assert server.dispatch(Stop(by=PAGE)) == (200, {"status": "sent", "said": SENT})
    assert sender.sent == [check, Stop(by=PAGE)]
    assert SERVICE_SENT == (
        "sent: the rig has it; the page shows what it did -- a session, a pre-flight, a "
        "run, a question to answer, or a refusal with its reason"
    )


def test_the_boxs_page_may_write_and_the_same_box_under_a_lan_name_may_not(monkeypatch):
    """`View.can_write` is spec §2's first two checks, per request: the page greys
    its controls where a write would be refused anyway.

    **Fix round 1, Important 5.** Pinned on the rendered controls themselves, not
    only `data-can-write`: a grayed control carries `disabled` right beside its
    `data-cmd`, a live one does not -- `data-can-write` alone never proved the
    *controls* actually reflect it. **Important 1's own case, restated on the page
    render**: a peer that is not the box, under a `Host` (`localhost`) that would
    otherwise pass -- it short-circuits `names_loopback` before `on_box` is ever
    called -- still may not write."""
    hub = _hub()
    hub.offer(frame())
    with _served(hub, hosts=LOOPBACK_NAMES | {"rig3.lab"}) as port:
        box = _request(port, "GET", "/")[2].decode("utf-8")
        lan = _request(port, "GET", "/", {"Host": f"rig3.lab:{port}"})[2].decode("utf-8")

    assert 'data-can-write="1"' in box
    assert 'data-can-write="0"' in lan
    assert 'data-cmd="pause">' in box, "the box's own page has a live control"
    assert 'data-cmd="pause" disabled' in lan, "a LAN viewer's controls are grayed"

    monkeypatch.setattr(serve, "on_box", lambda host: False)
    other = _hub()
    other.offer(frame())
    with _served(other) as port:
        peer = _request(port, "GET", "/", {"Host": f"localhost:{port}"})[2].decode("utf-8")

    assert 'data-can-write="0"' in peer
    assert 'data-cmd="pause" disabled' in peer


def test_a_stream_on_the_boxs_page_renders_controls_that_work():
    hub = Hub(steady=_Clock(0.0), endpoint=ENDPOINT, marks=True)
    hub.offer(frame())
    with _served(hub) as port, _stream(port) as response:
        first = next(_events(response))

    controls = first["frags"]["controls"]
    assert 'data-cmd="pause"' in controls
    # Every control, the manual reward among them: since the PI's ruling R-A (2026-12-21) it is
    # given during a run, paused or not.
    assert controls.count(" disabled") == 0
    assert '<button type="button" class="btn" data-cmd="reward">give reward</button>' in controls


# --- P4d-2b b2a: the outboxes, where each ZMQ socket has its one thread ---------------


class _Sender:
    """A sender that answers its work, and a way to hold it mid-work."""

    def __init__(self) -> None:
        self.thread = None
        self.release = threading.Event()
        self.release.set()
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _outbox(build, depth: int = 2) -> tuple[Outbox, threading.Event]:
    stop = threading.Event()
    outbox = Outbox("test-outbox", build, depth, stop)
    outbox.start()
    return outbox, stop


def _submitted(outbox: Outbox, work, seconds: float = 10.0) -> tuple[int, dict]:
    """`outbox.submit(work)` on a thread of its own, and its answer within `seconds`;
    fails the test otherwise. `submit` waits for as long as the outbox's thread
    lives, so a job that thread never answers -- the defect these tests exist to
    catch -- would hang the test on its own thread rather than fail it: with
    `Outbox._answer` neutered, the mutation harness ran out its 300 s and printed
    `timed out`, which no test noticed (`docs/next-session.md`: the fix is a bound)."""
    answers: list = []
    thread = threading.Thread(
        target=lambda: answers.append(outbox.submit(work)), daemon=True
    )
    thread.start()
    thread.join(timeout=seconds)
    assert answers, f"the outbox did not answer within {seconds} s"
    return answers[0]


def test_an_outbox_builds_its_sender_on_its_own_thread_and_answers_each_job():
    sender = _Sender()

    def build():
        sender.thread = threading.current_thread().name
        return sender

    outbox, stop = _outbox(build)
    try:
        answer = _submitted(
            outbox, lambda built: (200, {"status": "sent", "said": built.thread})
        )
    finally:
        stop.set()
        outbox.thread.join(timeout=5)

    assert answer == (200, {"status": "sent", "said": "test-outbox"})
    assert sender.closed, "the sender is closed on its thread when the outbox stops"


def test_a_full_outbox_answers_busy_at_once_and_every_queued_job_is_answered():
    """Review Focus 1: a flood -- a double click, a held key, a stuck page -- fills
    the queue, and what does not fit is answered *busy* at once, never queued without
    bound and never left hanging."""
    sender = _Sender()
    sender.release.clear()
    outbox, stop = _outbox(lambda: sender, depth=2)
    in_hand = threading.Event()

    def held(built):
        in_hand.set()
        built.release.wait(10)
        return 200, {"status": "sent", "said": "held"}

    answers: list = []

    def submit() -> None:
        answers.append(outbox.submit(held))

    threads = [threading.Thread(target=submit, daemon=True) for _ in range(3)]
    try:
        # One job in the thread's hands first, then two to fill the queue behind it.
        # Started together, the third could find the queue full before the thread had
        # taken the first, and be the one told *busy* (seen once, on a loaded machine).
        threads[0].start()
        assert in_hand.wait(5.0), "the outbox thread never took the first job"
        threads[1].start()
        threads[2].start()
        assert _until(lambda: outbox._queue.full(), 5.0), "one in hand and two waiting"
        started = time.monotonic()
        busy = outbox.submit(held)
        assert time.monotonic() - started < 1.0, "busy is said at once"
        sender.release.set()
        for thread in threads:
            thread.join(timeout=10)
    finally:
        sender.release.set()
        stop.set()
        outbox.thread.join(timeout=5)

    assert busy == BUSY
    assert answers == [(200, {"status": "sent", "said": "held"})] * 3


def test_an_outbox_whose_sender_cannot_be_built_says_so_to_every_job():
    def build():
        raise RuntimeError("no such endpoint")

    outbox, stop = _outbox(build)
    try:
        answer = _submitted(outbox, lambda built: (200, {}))
    finally:
        stop.set()
        outbox.thread.join(timeout=5)

    assert answer == (
        504,
        {
            "status": "not_delivered",
            "said": "not delivered: wlx serve could not reach the rig (RuntimeError: no such endpoint)",
        },
    )


def test_work_that_raises_is_answered_not_delivered():
    outbox, stop = _outbox(_Sender)
    try:

        def raises(built):
            raise ValueError("socket gone")

        answer = _submitted(outbox, raises)
    finally:
        stop.set()
        outbox.thread.join(timeout=5)

    assert answer == (504, {"status": "not_delivered", "said": "not delivered: ValueError: socket gone"})


def test_a_job_submitted_to_a_stopped_outbox_is_answered_not_delivered():
    outbox, stop = _outbox(_Sender)
    stop.set()
    outbox.thread.join(timeout=5)

    assert _submitted(outbox, lambda built: (200, {}))[1]["said"] == (
        "not delivered: wlx serve is closing"
    )


def test_a_job_answered_just_as_its_thread_exits_is_not_reported_closing(monkeypatch):
    """Fix round 1, Important 4. `submit`'s wait loop timed out and then read
    `self.thread.is_alive()` as `False` -- true whenever the thread answered a job
    and then exited between the two checks -- and reported the job *closing*
    even though it had a real answer.

    Reproduced deterministically, with no real thread or timing dependency: a
    `threading.Event` standing in for `job.done` reports the timeout `wait`'s
    caller actually saw, but -- as a departing thread's very last act would --
    lands the job's answer and its own `set()` before returning that `False`. A
    `thread` double whose `is_alive()` is always `False` stands in for "the
    thread has already exited" without ever starting or stopping a real one."""
    answer = (200, {"status": "sent", "said": "answered just in time"})

    class _RacyDone(threading.Event):
        def wait(self, timeout=None) -> bool:
            job.answer = answer
            self.set()
            return False  # the timeout `submit`'s caller actually observed

    class _DeadThread:
        def is_alive(self) -> bool:
            return False

    outbox = Outbox("test-outbox", lambda: None, 2, threading.Event())
    outbox.thread = _DeadThread()
    job = serve._Job(lambda built: None)
    job.done = _RacyDone()
    monkeypatch.setattr(serve, "_Job", lambda work: job)

    assert outbox.submit(lambda built: None) == answer


def _until(predicate, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return False


# --- P4d-2b b2a: the Server's command and mark threads, on real sockets ---------------


def _rig(zmq_cleanup) -> ZmqLink:
    return zmq_cleanup(
        ZmqLink(
            pub_endpoint="tcp://127.0.0.1:0",
            rep_endpoint="tcp://127.0.0.1:0",
            mark_endpoint="tcp://127.0.0.1:0",
        )
    )


def _drained(link, until, seconds: float = 10.0) -> tuple[threading.Thread, list]:
    got: list = []

    def run() -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and until not in got:
            got.extend(link.drain())
            time.sleep(0.005)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, got


def test_a_command_is_sent_when_the_rig_acknowledges_it(zmq_cleanup, server_cleanup):
    rig = _rig(zmq_cleanup)
    server = server_cleanup(
        Server(sub=rig.pub_endpoint, req=rig.rep_endpoint, http=("127.0.0.1", 0), token=TOKEN)
    )
    server.start()
    try:
        thread, got = _drained(rig, Pause(by=Box("jake")))
        status, answer = _post(server.address[1], {"kind": "pause", "by": "jake"})
        thread.join(timeout=15)
    finally:
        server.close()

    assert (status, answer["status"]) == (200, "sent")
    assert got == [Pause(by=Box("jake"))]


def test_with_taskd_gone_the_page_is_told_not_delivered(server_cleanup):
    """Spec §5.4: with `taskd` gone, the page is told *not delivered* -- once the
    connect timeout passes, since there is no rig to wait a reply from."""
    pub, rep = free_endpoints(2)
    server = server_cleanup(
        Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN, connect_timeout_s=0.2)
    )
    server.start()
    try:
        status, answer = _post(server.address[1], {"kind": "stop", "by": "jake"})
    finally:
        server.close()

    assert status == 504
    assert answer == {
        "status": "not_delivered",
        "said": f"not delivered: no rig is connected on {rep}",
    }


def _drained_any(link, kind, seconds: float = 10.0) -> tuple[threading.Thread, list]:
    """Drain `link` on a thread until a command of type `kind` arrives."""
    got: list = []

    def run() -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not any(isinstance(c, kind) for c in got):
            got.extend(link.drain())
            time.sleep(0.005)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, got


def test_a_mark_goes_ahead_of_a_command_waiting_on_the_rig(zmq_cleanup, server_cleanup):
    """Spec §5.3: the mark's signal goes on its own path, as soon as it arrives,
    ahead of the queue -- here, ahead of a pause the rig has not acknowledged,
    because nothing drains it -- and the note that follows it carries the instants
    `wlx serve` kept for that mark: the browser's `pressed_at`, and when this process
    received the signal, on its own clock."""
    rig = _rig(zmq_cleanup)
    server = server_cleanup(
        Server(
            sub=rig.pub_endpoint,
            req=rig.rep_endpoint,
            mark=rig.mark_endpoint,
            http=("127.0.0.1", 0),
            token=TOKEN,
            reply_timeout_s=2.0,
        )
    )
    server.start()
    port = server.address[1]
    waiting: list = []
    pause = threading.Thread(
        target=lambda: waiting.append(_post(port, {"kind": "pause", "by": "sam"})),
        daemon=True,
    )
    try:
        pause.start()
        time.sleep(0.2)
        before = time.time()
        started = time.monotonic()
        status, answer = _post(port, {"kind": "mark", "by": "jake", "pressed_at": 1_700_000_000.5})
        took = time.monotonic() - started
        after = time.time()
        signalled = 0
        for _ in range(400):
            signalled = rig.mark_signal()
            if signalled:
                break
            time.sleep(0.005)
        pause.join(timeout=10)

        thread, got = _drained_any(rig, Mark)
        noted = _post(port, {"kind": "note", "by": "jake", "mark": answer["mark"], "note": "bubble"})
        thread.join(timeout=15)
    finally:
        server.close()

    assert (status, answer["status"]) == (200, "signaled")
    assert took < 1.5, "the mark waited behind the pause"
    assert 1 <= answer["mark"] <= MARK_ID_LIMIT
    assert signalled == answer["mark"]
    assert waiting and waiting[0][0] == 504, "the pause was never acknowledged"
    assert noted[0] == 200
    (note,) = [command for command in got if isinstance(command, Mark)]
    assert (note.mark, note.note, note.by) == (answer["mark"], "bubble", Box("jake"))
    assert note.pressed_at == 1_700_000_000.5
    assert before <= note.received_at <= after


def test_the_calibration_key_goes_ahead_of_a_command_waiting_on_the_rig(zmq_cleanup, server_cleanup):
    """`POST /commands` `{"kind": "by_hand"}` (the eye-calibration block's Task 7): the calibration
    key goes on the mark socket as `link.BY_HAND`, as a mark's signal does, ahead of a pause the rig
    has not acknowledged; the page is told it was pressed, and that the rig says what it did."""
    from wl_xcon.link import BY_HAND
    from wl_xcon.serve import BY_HAND_SENT

    rig = _rig(zmq_cleanup)
    server = server_cleanup(Server(sub=rig.pub_endpoint, req=rig.rep_endpoint,
                                   mark=rig.mark_endpoint, http=("127.0.0.1", 0), token=TOKEN,
                                   reply_timeout_s=2.0))
    server.start()
    port = server.address[1]
    waiting: list = []
    pause = threading.Thread(
        target=lambda: waiting.append(_post(port, {"kind": "pause", "by": "sam"})), daemon=True)
    try:
        pause.start()
        time.sleep(0.2)
        started = time.monotonic()
        status, answer = _post(port, {"kind": "by_hand", "by": "jake"})
        took = time.monotonic() - started
        signalled = 0
        for _ in range(400):
            signalled = rig.mark_signal()
            if signalled:
                break
            time.sleep(0.005)
        pause.join(timeout=10)
    finally:
        server.close()

    assert (status, answer) == (200, {"status": "pressed", "said": BY_HAND_SENT})
    assert took < 1.5, "the key waited behind the pause"
    assert signalled == BY_HAND
    assert waiting and waiting[0][0] == 504, "the pause was never acknowledged"


def test_the_calibration_key_takes_nothing_but_itself_and_needs_a_mark_endpoint(
    zmq_cleanup, server_cleanup
):
    """Its body is its kind and who pressed it: anything else is refused before it is sent. With no
    mark endpoint it is not delivered, as a mark is not."""
    from wl_xcon.serve import ByHandSignal

    assert parse_command({"kind": "by_hand", "by": "jake"}) == ByHandSignal(by=Box("jake"))
    with pytest.raises(BadCommand, match="a by_hand command takes no mark"):
        parse_command({"kind": "by_hand", "by": "jake", "mark": 3})
    rig = _rig(zmq_cleanup)
    server = server_cleanup(
        Server(sub=rig.pub_endpoint, req=rig.rep_endpoint, http=("127.0.0.1", 0), token=TOKEN))
    server.start()
    try:
        status, answer = _post(server.address[1], {"kind": "by_hand", "by": "jake"})
    finally:
        server.close()
    assert (status, answer["said"]) == (504, f"not delivered: {NO_MARK_ENDPOINT}")


def test_a_console_without_the_mark_endpoint_says_a_mark_is_not_delivered(
    zmq_cleanup, server_cleanup
):
    rig = _rig(zmq_cleanup)
    server = server_cleanup(
        Server(sub=rig.pub_endpoint, req=rig.rep_endpoint, http=("127.0.0.1", 0), token=TOKEN)
    )
    server.start()
    try:
        status, answer = _post(server.address[1], {"kind": "mark", "by": "jake"})
    finally:
        server.close()

    assert status == 504
    assert answer["said"] == f"not delivered: {NO_MARK_ENDPOINT}"
    assert server._marks is None


def test_a_note_for_a_mark_this_console_does_not_know_carries_no_instants(
    zmq_cleanup, server_cleanup
):
    """Review Focus 5's neighbor: a `wlx serve` restarted between a mark and its note
    knows neither instant, and says so with `None` rather than inventing one."""
    rig = _rig(zmq_cleanup)
    server = server_cleanup(
        Server(sub=rig.pub_endpoint, req=rig.rep_endpoint, http=("127.0.0.1", 0), token=TOKEN)
    )
    server.start()
    try:
        thread, got = _drained_any(rig, Mark)
        status, _ = _post(server.address[1], {"kind": "note", "by": "jake", "mark": 42, "note": ""})
        thread.join(timeout=15)
    finally:
        server.close()

    assert status == 200
    assert got == [Mark(mark=42, note="", by=Box("jake"), pressed_at=None, received_at=None)]


def test_the_marks_kept_for_their_notes_are_the_newest_and_each_is_given_once():
    server = Server(sub=ENDPOINT, req="tcp://127.0.0.1:1", http=("127.0.0.1", 0), token=TOKEN)
    try:
        for number in range(1, MARKS_REMEMBERED + 2):
            server._remember(number, None, float(number))

        assert server._recall(1) == (None, None), "the oldest was let go"
        assert server._recall(MARKS_REMEMBERED + 1) == (None, float(MARKS_REMEMBERED + 1))
        assert server._recall(MARKS_REMEMBERED + 1) == (None, None), "given once"
    finally:
        server.close()


def test_closing_the_server_stops_its_command_and_mark_threads(zmq_cleanup, server_cleanup):
    rig = _rig(zmq_cleanup)
    server = server_cleanup(
        Server(
            sub=rig.pub_endpoint,
            req=rig.rep_endpoint,
            mark=rig.mark_endpoint,
            http=("127.0.0.1", 0),
            token=TOKEN,
        )
    )
    server.start()
    assert server._commands.thread.is_alive() and server._marks.thread.is_alive()

    started = time.monotonic()
    server.close()

    assert time.monotonic() - started < 2.0
    assert not server._commands.thread.is_alive()
    assert not server._marks.thread.is_alive()


def test_wlx_serve_takes_the_mark_endpoint_and_the_allowed_hosts(tmp_path, monkeypatch):
    seen: dict = {}

    def stop_at_construction(self, **kwargs) -> None:
        seen.update(kwargs)
        raise OSError("stopped here by the test")

    monkeypatch.setattr(Server, "__init__", stop_at_construction)

    with pytest.raises(SystemExit, match="stopped here by the test"):
        main(
            _serve_args(
                tmp_path,
                link="tcp://127.0.0.1:5571,tcp://127.0.0.1:5572,tcp://127.0.0.1:5573",
                extra=("--allow-host", "rig3.lab", "--allow-host", "rig3"),
            )
        )

    assert seen["mark"] == "tcp://127.0.0.1:5573"
    assert seen["allow_hosts"] == ("rig3.lab", "rig3")


# --- Task 1 review ledger: an integer too large for a float ---------------------------


def test_a_setting_whose_integer_overflows_a_float_is_refused_not_raised():
    """Task 1's review, ledgered for this task: `link._setting`'s
    `math.isfinite(value)` raises `OverflowError` on a Python int too large to
    become a `float` (`10**400`, say). msgpack cannot carry one, but
    `serve.parse_command` decodes a JSON body, whose integers Python reads without
    bound, so a `POST /commands` setting this large can still reach it -- refused
    with a sentence, never a 500 or a dead thread, the session (this console's own
    serving) running on."""
    digits = str(10**400)
    body = (
        '{"kind": "set", "by": "jake", "name": "fix_hold", "value": '
        f"{digits}}}"
    ).encode("ascii")
    dispatch = _Dispatch()
    with _served(_hub(), dispatch=dispatch) as port:
        status, answer = _post(port, body)
        still_serving = _request(port, "GET", "/")[0]

    assert status == 400
    assert answer["status"] == "refused"
    assert "not a real number" in answer["said"]
    assert "the session runs on" in answer["said"]
    assert dispatch.seen == []
    assert still_serving == 200


# --- P4d-2b b2a end to end: a real `wlx run --link`, a real `wlx serve`, and POST
# /commands the way the page sends them (spec §5.4) ----------------------------------

#: The three framework codes b2a allocates (`tasks/allocation.py`), and the first code
#: `fixation_detection` strobes in a trial.
PAUSE_CODE, RESUME_CODE, MARK_CODE, FIX_ON = 4131, 4132, 4133, 4096
#: `fixation_detection`'s trial-ending markers (`codes._standing_outcomes`).
MARKERS = {34, 35, 36, 37, 38}

#: **Ruling 10, sized for these sessions.** Each one below is ended by the page's
#: `stop`, its schedule or its limit within about a hundred trials: 27 to 84 over three
#: runs of these twelve tests in the plan's pre-flight, 2026-09-27. b1's
#: `E2E_TRIAL_BUDGET` is sized for b1's session, which has no mark socket; a session
#: with one runs fewer trials a second in the simulator, every frame paying for the
#: mark check Task 14 measures. There, b1's 20,000 trials took about 20 s without one,
#: and 1,000 took a few seconds with one (scratch readings on one loaded machine, not
#: claims about this system). Under b1's budget, a mutant that breaks the command path
#: -- `taskd.Session._command` neutered -- held each of these tests past 50 s, its 20 s
#: frame wait and then its 30 s join, and the suite past the mutation harness's 300 s:
#: a timeout, which no test noticed.
#:
#: **400, with each trial paced** (after `main`'s run `36497082927`, 2026-09-29). There,
#: the mark end to end failed once in a restore run, on unmutated code, with "wlx run
#: had ended": the budget ran out before the console showed what the test waited for.
#: (2026-10-01: those words were also all that a `wlx run` killed at startup by the
#: port race `tests/_ports.py` closes left behind, so that failure may have been it.)
#: The simulator runs trials unpaced, a few hundred frames a second, and `wlx serve`'s
#: telemetry thread handles every frame in turn. So a runner slow enough leaves the
#: console's latest frame behind a session producing at nearly the rate the thread can
#: take, and it may not catch up before the budget ends the session. Scratch probes
#: on copies of the tree, 2026-09-29, two runs each of the thirteen end to end tests:
#: - unpaced, with every frame the console takes delayed 20 ms, failed 3 and then 1;
#: - paced at 5 ms, under the same delay, failed none.
#: Each sleep also releases the GIL to the threads a test's commands pass through. The
#: budget comes down with the pacing so that a broken command path still fails these
#: tests in a few seconds. With `taskd.Session._command` mutated, the harness's run
#: took 171 s paced and 155 s unpaced locally, against its 300 s limit.
CONTROL_TRIAL_BUDGET = 400

#: How long each trial of these sessions sleeps before it runs (see
#: `CONTROL_TRIAL_BUDGET`). Housekeeping for the simulator, not a trial duration.
CONTROL_TRIAL_PACE_S = 0.005

#: How long `_Session.frame` still waits once `wlx run` has ended, for the last frame
#: it published to reach the console.
LAST_FRAME_S = 2.0


class _Session:
    """A real simulated `wlx run --link PUB,REP,MARK` on a thread, the `Server` beside
    it, and what a test reads them through: the latest frame the console holds, every
    frame the session published, the card the session strobed onto (captured as `wlx
    run` builds it), and the record.

    **Every frame, on this test's own SUB socket** (the b2a final fix wave). The
    console holds only the latest frame, so a state that lasts one frame -- a setting
    staged at one boundary and applied at the next -- can come and go between two
    looks. On CI's two-vCPU runners it did, with the simulated rig competing for the
    GIL (runs `36453778281` and `36435219146`). `recorder` connects before `wlx run`
    binds, **but a SUB receives only what is published after its subscription has
    joined**, which happens some time after the bind, on libzmq's reconnect timer. So
    a test reading `frames` first waits with `seen` for any frame, which proves the
    subscription is live, before it sends anything. From then on libzmq queues what
    arrives on its own I/O thread, with no GIL, up to the socket's high-water mark:
    1,000 messages, pyzmq 27.2.0 and libzmq 4.3.5's default as read in this venv on
    2026-09-28. A session here publishes one frame per boundary. Only `seen` reads
    `recorder`, so a test that uses it does its waiting on the console with `frame`
    and reads the recorder afterwards; what it reads is bounded by how few trials the
    session runs before the test stops it."""

    def __init__(self, tmp_path, monkeypatch, zmq_cleanup, *, bounds=EIGHT_HOURS,
                 session_id="2027-01-14_21", cleanup=None):
        from wl_xcon import dio

        _trial_budget(monkeypatch, CONTROL_TRIAL_BUDGET, pace_s=CONTROL_TRIAL_PACE_S)
        self.cards: list = []
        cards = self.cards

        class _KeptCard(dio.Simulated):
            def __init__(self, *args, **kwargs) -> None:
                super().__init__(*args, **kwargs)
                cards.append(self)

        monkeypatch.setattr(dio, "Simulated", _KeptCard)
        self.pub, self.rep, self.mark = free_endpoints(3)
        self.root = tmp_path
        self.session_id = session_id
        self.bounds = bounds
        #: The departure `wlx run` is given, read once, here, with its date (the b2a
        #: final fix wave). `wlx run` used to read `%H:%M` itself, later, on its own
        #: thread, so a test that worked a duration out from its own reading could
        #: straddle a minute -- the flake `403de3c` fixed in `tests/test_cli.py` -- or
        #: midnight, where a bare clock time names a moment later today and is refused
        #: as in the future (`cli._wall_clock_time`).
        self.departure = time.strftime("%Y-%m-%dT%H:%M:%S")
        self.zmq_cleanup = zmq_cleanup
        self.cleanup = cleanup
        self.result: dict = {}
        self.recorder = zmq_cleanup(
            ZmqConsole(self.pub, None, settle_s=0.0, receive_timeout_s=0.0)
        )
        #: Every frame `recorder` has received, in the order it was published.
        self.frames: list = []
        #: Where `seen` looks from: the last frame it returned.
        self._looked = 0
        self.server = self.serve()
        self.runner = threading.Thread(target=self._run, daemon=True)

    def serve(self) -> Server:
        server = Server(
            sub=self.pub, req=self.rep, mark=self.mark, http=("127.0.0.1", 0), token=TOKEN
        )
        if self.cleanup is not None:
            self.cleanup(server)
        server.start()
        return server

    def _run(self) -> None:
        try:
            self.result["exit_code"] = _main_uninterrupted(
                [
                    "run", GOOD,
                    *_SETUP,
                    "--allocation", ALLOCATION,
                    "--bounds", str(self.bounds),
                    "--root", str(self.root),
                    "--session-id", self.session_id,
                    "--subject", "testmonk",
                    "--out-of-cage-at", self.departure,
                    "--delivered-today", "0",
                    "--trials", "100000",
                    *_TASK_SETS,
                    "--link", f"{self.pub},{self.rep},{self.mark}",
                ]
            )
        except BaseException as error:
            # Kept for `_ended`, then raised on: pytest still reports it as a
            # thread-exception warning, but a mutation baseline's log keeps only the
            # failing test's line, and this puts the exception in it (XC-203).
            self.result["raised"] = repr(error)
            raise

    def __enter__(self) -> "_Session":
        self.runner.start()
        return self

    def __exit__(self, *exc_info) -> None:
        # Fix round 1, M6's rescue, as in the b1 end to end: a session still running
        # when a test ends is stopped at its next boundary, not left to its budget.
        if self.runner.is_alive():
            try:
                with self.zmq_cleanup(ZmqConsole(self.pub, self.rep)) as rescue:
                    rescue.send(Stop(by=Box("e2e-cleanup")))
            except Exception:  # noqa: BLE001 -- best-effort cleanup
                pass
        self.runner.join(timeout=30)
        self.server.close()

    def post(self, body: dict):
        return _post(self.server.address[1], body)

    def frame(self, predicate, seconds: float = 20.0):
        """The first frame this console holds for which `predicate` is true, within
        `seconds`; fails the test otherwise -- and within `LAST_FRAME_S` once `wlx
        run` has ended, since no frame comes after that: a session a mutant ended
        early fails its test then, rather than after the full wait."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            latest = self.server.hub.snapshot(on_box=True, stale_after_s=30.0)[0]
            if latest is not None and predicate(latest):
                return latest
            if not self.runner.is_alive():
                deadline = min(deadline, time.monotonic() + LAST_FRAME_S)
            time.sleep(0.01)
        raise AssertionError(f"no frame within {seconds} s satisfied {predicate}{self._ended()}")

    def seen(self, predicate, seconds: float = 20.0):
        """The first frame `wlx run` published, from the last one this returned on, for
        which `predicate` is true, read from `recorder` -- so a state that lasted one
        frame is found however long this thread was kept from looking. Fails as
        `frame` does otherwise, and as soon, once `wlx run` has ended and every frame
        it published has been read.

        **One frame at a time, each checked as it arrives.** It used to drain every
        waiting frame before checking any, and `frame` drained too. On CI, decoding
        fell behind publishing, so a wait returned only once the recorder caught up.
        That could be hundreds of trials after the frame it wanted, or never before
        `CONTROL_TRIAL_BUDGET` ended the session: runs `36477904368` and
        `36477917775`, which failed the staged/applied test on every attempt."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            while self._looked < len(self.frames):
                if predicate(self.frames[self._looked]):
                    return self.frames[self._looked]
                self._looked += 1
            try:
                self.frames.append(self.recorder.receive())
                continue
            except TimeoutError:
                pass
            if not self.runner.is_alive():
                deadline = min(deadline, time.monotonic() + LAST_FRAME_S)
            time.sleep(0.005)
        raise AssertionError(
            f"no frame published within {seconds} s satisfied {predicate}{self._ended()}"
        )

    def _ended(self) -> str:
        """What a failed wait says about `wlx run`: nothing while it runs, and once it
        has ended, how, and the last frame the console held (XC-203). CI's two failures
        of 2026-09-30 and 2026-10-01 said only "wlx run had ended", which could not tell
        a session stopped early from a `wlx run` that never started; a Linux
        reproduction showed the second, raising on a port taken from under it
        (`tests/_ports.py`)."""
        if self.runner.is_alive():
            return ""
        if "exit_code" in self.result:
            how = f"exit code {self.result['exit_code']}"
        else:
            how = f"raising {self.result.get('raised', 'before main() returned')}"
        latest = self.server.hub.snapshot(on_box=True, stale_after_s=float("inf"))[0]
        held = "no frame" if latest is None else ", ".join(
            f"{name} {getattr(latest, name, '-')}"
            for name in ("trial_index", "stop_kind", "paused_at")
        )
        return f"; wlx run had ended, {how}; the console last held {held}"

    def ended(self):
        return self.frame(lambda f: f.stop_kind is not None)

    def controls(self) -> list[dict]:
        path = Path(self.root) / self.session_id / "xcon" / "controls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()]

    def finished(self) -> None:
        self.runner.join(timeout=30)
        assert not self.runner.is_alive(), "wlx run did not finish"
        assert "exit_code" in self.result, "wlx run's thread raised before main() returned"


def test_e2e_a_setting_is_staged_then_applied_at_the_next_trial(
    tmp_path, monkeypatch, zmq_cleanup, server_cleanup
):
    """S9a §8 end to end: the page's setting is staged at the boundary that drains it,
    with the old value still in force, and applied at the next one -- the next trial's
    frame -- and the feed says who changed it.

    **Read from every frame the session published** (`_Session.seen`; the b2a final
    fix wave). The staged row is on one frame, a single trial of simulated time, and
    polling the console's latest frame missed it on CI's two-vCPU runners. That is
    also what lets this say *the next trial* rather than *some later frame*.

    **But the waiting is done on the console, and the recorder is read afterwards**
    (after runs `36477904368` and `36477917775`). The applied value holds still, so
    the console cannot miss it, and the stop goes as soon as it is there. Read while
    the session ran, the recorder lagged it on CI, and the stop went out after the
    trial budget had ended the session."""

    def applied_value(frame):
        return any(p.name == "fix_hold" and p.value == 0.4 for p in frame.params)

    with _Session(tmp_path, monkeypatch, zmq_cleanup, cleanup=server_cleanup) as run:
        # The recorder's first frame: its subscription is live, so nothing the POST
        # causes is published before it can hear it.
        run.seen(lambda f: True)
        assert run.post({"kind": "set", "by": "jake", "name": "fix_hold", "value": 0.4})[0] == 200
        run.frame(applied_value)
        assert run.post({"kind": "stop", "by": "jake"})[0] == 200
        run.ended()
        staged = run.seen(lambda f: any(s.name == "fix_hold" for s in f.staged))
        applied = run.seen(applied_value)
        (row,) = staged.staged
        assert (row.name, row.was, row.now, row.by) == (
            "fix_hold", 0.3, 0.4, Box("jake")
        )
        assert any(p.name == "fix_hold" and p.value == 0.3 for p in staged.params)
        assert not applied.staged
        assert applied.trial_index == staged.trial_index + 1
        assert any(
            c.kind == "set" and c.by == Box("jake") and c.said.startswith("fix_hold 0.30 → 0.40")
            for c in applied.controls
        )
    run.finished()


def test_e2e_a_malformed_setting_is_refused_on_the_feed_and_the_session_runs_on(
    tmp_path, monkeypatch, zmq_cleanup, server_cleanup
):
    """M8, end to end: a word sent for a numeric parameter is a categorical choice on
    the wire, so it reaches the rig, where it once raised `TypeError` out of
    `bounds._finite` and ended the session. Now it is a refusal with a sentence on the
    feed, and trials go on."""
    with _Session(tmp_path, monkeypatch, zmq_cleanup, cleanup=server_cleanup) as run:
        before = run.frame(lambda f: f.trial_index >= 1)
        assert run.post({"kind": "set", "by": "jake", "name": "fix_hold", "value": "abc"})[0] == 200
        refused = run.frame(lambda f: any(r.name == "fix_hold" for r in f.refusals))
        (refusal,) = [r for r in refused.refusals if r.name == "fix_hold"]
        assert refusal.by == Box("jake")
        assert "'fix_hold' takes a number (s)" in refusal.why
        run.frame(lambda f: f.trial_index > refused.trial_index + 2)
        assert run.post({"kind": "stop", "by": "jake"})[0] == 200
        assert run.ended().stop_kind == "operator"
        assert before.stop_kind is None
    run.finished()


def test_e2e_pause_holds_the_trial_count_keeps_the_clock_and_resume_continues(
    tmp_path, monkeypatch, zmq_cleanup, server_cleanup
):
    with _Session(tmp_path, monkeypatch, zmq_cleanup, cleanup=server_cleanup) as run:
        run.frame(lambda f: f.trial_index >= 2)
        assert run.post({"kind": "pause", "by": "jake"})[0] == 200
        first = run.frame(lambda f: f.paused_at is not None)
        later = run.frame(
            lambda f: f.paused_at is not None
            and f.out_of_cage_seconds >= first.out_of_cage_seconds + 1.0
        )
        assert later.trial_index == first.trial_index, "a trial ran while paused"
        assert run.post({"kind": "resume", "by": "sam"})[0] == 200
        run.frame(lambda f: f.paused_at is None and f.trial_index > first.trial_index)
        assert run.post({"kind": "stop", "by": "jake"})[0] == 200
        run.ended()
    run.finished()
    codes = run.cards[0].codes
    assert codes.count(PAUSE_CODE) == 1 and codes.count(RESUME_CODE) == 1
    assert codes.index(RESUME_CODE) == codes.index(PAUSE_CODE) + 1
    kinds = [row["kind"] for row in run.controls()]
    assert kinds == ["pause", "resume", "stop"]


def test_e2e_the_limit_ends_a_session_paused_in_front_of_it(
    tmp_path, monkeypatch, zmq_cleanup, server_cleanup
):
    """Spec §5.4 and human review item 1: pause, and the out-of-cage limit still
    arrives and ends the session, mid-pause.

    **The limit is an hour away, and the session's wall is moved to it once the pause
    holds** (the b2a final fix wave). It used to be real, six seconds past the
    departure, and `wlx run`'s start, a first trial, the pause's POST and the pause
    itself all had to beat it -- a margin a slow enough runner does not have -- with
    the departure read by this test and by `wlx run` at two different moments. Here
    nothing races. `taskd`'s `SessionClock` -- the wall the session reads every
    welfare duration on, `welfare.SessionClock` unchanged underneath -- is a subclass
    that adds the offset this test sets, and it sets one only after the pause holds.
    The paused session then finds the limit where it would an hour on: `_hold` asks
    `_ends`, which asks `welfare.must_stop` on the session's own wall."""
    from wl_xcon import taskd

    ahead = [0.0]

    class _Steered(taskd.SessionClock):
        def now(self) -> float:
            return super().now() + ahead[0]

    monkeypatch.setattr(taskd, "SessionClock", _Steered)
    limit = 3600.0
    bounds = tmp_path / "short_bounds.py"
    bounds.write_text(
        "from wl_xcon.bounds import Bounds, Ceiling, Floor\n"
        "BOUNDS = Bounds(subject='testmonk', ceilings={"
        "'reward_correct': Ceiling(value=0.05, maximum=10.0, unit='mL'), "
        f"'out_of_cage': Ceiling(value={limit!r}, maximum=28800.0, unit='s')}}, "
        "minima={'daily_fluid': Floor(value=20.0, unit='mL')})\n",
        encoding="utf-8",
    )
    with _Session(tmp_path, monkeypatch, zmq_cleanup, bounds=bounds, cleanup=server_cleanup) as run:
        run.frame(lambda f: f.trial_index >= 1)
        assert run.post({"kind": "pause", "by": "jake"})[0] == 200
        paused = run.frame(lambda f: f.paused_at is not None)
        ahead[0] = limit
        ended = run.ended()
    run.finished()

    assert paused.stop_kind is None and paused.out_of_cage_seconds < limit
    assert ended.stop_kind == "limit"
    assert ended.trial_index == paused.trial_index, "the limit ended it while paused"
    assert ended.paused_at == paused.paused_at, "it ended in the pause it was in"
    assert ended.out_of_cage_seconds > limit


def test_e2e_a_mark_is_strobed_in_its_trial_and_recorded_with_three_instants_and_a_note(
    tmp_path, monkeypatch, zmq_cleanup, server_cleanup
):
    """Spec §5.4: a mark puts `OPERATOR_MARK` into the recorded event stream -- the
    card `wlx run` strobed onto -- where its stamp says it arrived, and the record
    holds its three instants, their gaps, and its note."""
    with _Session(tmp_path, monkeypatch, zmq_cleanup, cleanup=server_cleanup) as run:
        run.frame(lambda f: f.trial_index >= 2)
        pressed = time.time()
        status, signal = run.post({"kind": "mark", "by": "jake", "pressed_at": pressed})
        assert (status, signal["status"]) == (200, "signaled")
        run.frame(lambda f: any(c.kind == "mark" for c in f.controls))
        # **Paused once the stamp has landed** (the b2a final fix wave's residual). The
        # mark itself must go while trials run, since where it is strobed is the claim;
        # the note and the stop need not. Sent while trials ran, they left the session
        # three HTTP round trips to outlast `CONTROL_TRIAL_BUDGET`, and one CI run
        # (`36435219146`, mutation job) ended it first ("wlx run had ended"). Paused,
        # no trial is spent however slowly they arrive.
        assert run.post({"kind": "pause", "by": "jake"})[0] == 200
        run.frame(lambda f: f.paused_at is not None)
        assert run.post({"kind": "note", "by": "jake", "mark": signal["mark"], "note": "sneeze"})[0] == 200
        run.frame(lambda f: any(c.kind == "note" for c in f.controls))
        assert run.post({"kind": "stop", "by": "jake"})[0] == 200
        run.ended()
    run.finished()

    stamp, pause, note, stop = run.controls()
    assert pause["kind"] == "pause"
    assert (stamp["kind"], stamp["mark"], stamp["number"]) == ("mark", signal["mark"], 1)
    assert (stop["kind"], stop["by"]) == ("stop", {"kind": "box", "name": "jake"})
    codes = run.cards[0].codes
    assert codes.count(MARK_CODE) == 1
    starts = [i for i, code in enumerate(codes) if code == FIX_ON]
    at = codes.index(MARK_CODE)
    trial_start = starts[stamp["trial_index"]]
    if stamp["frame"] is None:
        assert at < trial_start, "stamped between trials, strobed before the trial"
        assert stamp["trial_index"] == 0 or at > starts[stamp["trial_index"] - 1]
    else:
        trial_end = next(i for i in range(trial_start, len(codes)) if codes[i] in MARKERS)
        assert trial_start < at < trial_end, "strobed inside the trial its stamp names"
    assert note["note"] == "sneeze" and note["by"] == {"kind": "box", "name": "jake"}
    assert note["pressed_at"] == pressed
    assert pressed <= note["received_at"] <= note["stamped_at"] + 60.0
    assert note["received_after_pressed_s"] == pytest.approx(note["received_at"] - pressed)
    assert note["stamped_after_received_s"] == pytest.approx(
        note["stamped_at"] - note["received_at"]
    )


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ({"trials": 3}, "scheduled stop (after trial {target}) set by jake (box, unverified)"),
        (None, "scheduled stop (after {target:g} mL this session) set by jake (box, unverified)"),
        ({"at": "00:00"}, "scheduled stop (at 00:00{day}) set by jake (box, unverified)"),
    ],
    ids=["trials", "fluid", "clock"],
)
def test_e2e_each_kind_of_scheduled_stop_ends_the_session_with_its_reason(
    tmp_path, monkeypatch, zmq_cleanup, server_cleanup, body, reason
):
    """Spec §5.4. The clock kind's next occurrence is made a quarter second away
    (`taskd._next_occurrence`, in this process, where `wlx run` runs): a real minute
    is too long for the suite, and what that function computes is pinned on its own
    in `tests/test_taskd.py`. Everything else is real -- the page's POST, `wlx
    serve`'s command thread, the wire, and the session's anchored clock."""
    from wl_xcon import taskd

    monkeypatch.setattr(taskd, "_next_occurrence", lambda hhmm, wall: wall + 0.25)
    with _Session(tmp_path, monkeypatch, zmq_cleanup, cleanup=server_cleanup) as run:
        running = run.frame(lambda f: f.trial_index >= 1)
        if body is None:
            # **The fluid case is scheduled while paused** (the b2a final fix wave).
            # It schedules relative to the session's total, as an operator would,
            # and `taskd` refuses an "after X mL" schedule the session has already
            # reached (Task 7 fix round 1). Scheduled while trials ran, 1.0 mL above
            # the last frame -- about twenty correct trials here -- was already
            # behind on CI's two-vCPU runners by the time the command crossed HTTP,
            # the `Outbox` and the wire. Paused, the task rewards nothing, so the
            # total read from a paused frame is the total the schedule meets, and
            # any margin is ahead of it however slowly the command arrives.
            assert run.post({"kind": "pause", "by": "jake"})[0] == 200
            paused = run.frame(lambda f: f.paused_at is not None)
            body = {"ml": paused.fluid_session_ml + 5 * REWARD_ML}
            assert run.post({"kind": "schedule", "by": "jake", **body})[0] == 200
            # Acknowledged means drained, and a later command drains later.
            assert run.post({"kind": "resume", "by": "jake"})[0] == 200
        else:
            assert run.post({"kind": "schedule", "by": "jake", **body})[0] == 200
        ended = run.ended()
    run.finished()

    # A schedule that fired is spent, so the frames may never have shown it held;
    # the record has what it was.
    rows = run.controls()
    kinds = [row["kind"] for row in rows]
    if "ml" in body:
        assert kinds == ["pause", "schedule", "resume", "scheduled_stop"]
        schedule, fired = rows[1], rows[3]
    else:
        assert kinds == ["schedule", "scheduled_stop"]
        schedule, fired = rows
    day = schedule["said"][len("at 00:00"):] if "at" in body else ""
    if "trials" in body:
        target = int(schedule["target"])
    elif "ml" in body:
        target = schedule["target"]
    else:
        target = None
    assert ended.stop_kind == "operator"
    assert ended.stopped_because == reason.format(target=target, day=day)
    assert fired["by"] == {"kind": "box", "name": "jake"}
    assert ended.scheduled_stop is None
    assert running.stop_kind is None
    if "ml" in body:
        assert ended.fluid_session_ml >= body["ml"] - taskd.FLUID_TOLERANCE_ML


def test_e2e_cancel_removes_the_scheduled_stop(
    tmp_path, monkeypatch, zmq_cleanup, server_cleanup
):
    """Spec §5.4: a scheduled stop the page cancels is gone, and never fires.

    **Scheduled and cancelled while paused** (the b2a final fix wave). Scheduled while
    trials ran, thirty trials out, the stop fired before the cancel arrived on CI's
    two-vCPU runners, and the cancel then waited on a session that had ended until
    `_post` timed out. Paused, the target stands still between the schedule and the
    cancel however slowly either arrives; the resume after them is what shows the
    cancelled stop does not fire."""
    with _Session(tmp_path, monkeypatch, zmq_cleanup, cleanup=server_cleanup) as run:
        running = run.frame(lambda f: f.trial_index >= 1)
        assert run.post({"kind": "pause", "by": "jake"})[0] == 200
        paused = run.frame(lambda f: f.paused_at is not None)
        assert run.post({"kind": "schedule", "by": "jake", "trials": 3})[0] == 200
        held = run.frame(lambda f: f.scheduled_stop is not None)
        assert run.post({"kind": "cancel", "by": "sam"})[0] == 200
        cancelled = run.frame(lambda f: f.scheduled_stop is None)
        assert run.post({"kind": "resume", "by": "jake"})[0] == 200
        past = run.frame(lambda f: f.trial_index > held.scheduled_stop.target + 5)
        assert past.stop_kind is None, "a cancelled schedule still stopped the session"
        assert run.post({"kind": "stop", "by": "jake"})[0] == 200
        run.ended()
    run.finished()
    assert running.scheduled_stop is None
    assert held.scheduled_stop.target == paused.trial_index + 3
    assert cancelled.paused_at is not None and cancelled.stop_kind is None
    assert cancelled.trial_index == paused.trial_index
    kinds = [row["kind"] for row in run.controls()]
    assert kinds == ["pause", "schedule", "cancel", "resume", "stop"]


def test_e2e_a_write_from_elsewhere_is_refused_and_the_session_never_sees_it(
    tmp_path, monkeypatch, zmq_cleanup, server_cleanup
):
    """Spec §5.4: a write from a non-loopback peer, or to an unknown `Host`, is
    refused -- and never reaches the rig: no control, no refusal, no strobe.

    **Task 11's review.** The "not the box" request is posted with explicit `Host`
    and `Origin` headers naming `localhost`, not `_post`'s default loopback IP
    literal: `names_loopback` also calls `on_box` (serve.py), so with the default
    `Host` the `Host` check would refuse the request on its own, whether or not
    `may_write`'s own peer check (`on_box(self.client_address[0])`) were even there.
    `names_loopback("localhost")` is `True` on the literal alone, short-circuiting
    before it ever calls `on_box`, so only the peer check can produce the 403 this
    test asserts -- the same shape as `test_a_write_from_a_peer_that_is_not_the_box_is_refused`.
    """
    with _Session(tmp_path, monkeypatch, zmq_cleanup, cleanup=server_cleanup) as run:
        run.frame(lambda f: f.trial_index >= 1)
        port = run.server.address[1]
        wrong_host = _post(port, {"kind": "pause", "by": "mallory"}, {"Host": "evil.example"})
        with monkeypatch.context() as patch:
            patch.setattr(serve, "on_box", lambda host: False)
            not_the_box = _post(
                port,
                {"kind": "pause", "by": "mallory"},
                {"Host": f"localhost:{port}", "Origin": f"http://localhost:{port}"},
            )
        after = run.frame(lambda f: f.trial_index >= 3)
        assert run.post({"kind": "stop", "by": "jake"})[0] == 200
        run.ended()
    run.finished()

    assert wrong_host[0] == 421
    assert not_the_box == (403, {"status": "refused", "said": CONTROLS_AT_THE_BOX})
    assert after.paused_at is None and after.refusals == () and after.controls == ()
    assert PAUSE_CODE not in run.cards[0].codes


def test_e2e_with_taskd_gone_the_page_is_told_not_delivered(
    tmp_path, monkeypatch, zmq_cleanup, server_cleanup
):
    with _Session(tmp_path, monkeypatch, zmq_cleanup, cleanup=server_cleanup) as run:
        run.frame(lambda f: f.trial_index >= 1)
        assert run.post({"kind": "stop", "by": "jake"})[0] == 200
        run.ended()
        run.finished()
        status, answer = run.post({"kind": "pause", "by": "jake"})
        mark_status, mark = run.post({"kind": "mark", "by": "jake"})

    assert status == 504
    assert answer["said"] == f"not delivered: no rig is connected on {run.rep}"
    assert mark_status == 504
    assert mark["said"] == f"not delivered: no rig is listening for marks on {run.mark}"


def test_e2e_wlx_serve_restarted_while_paused_shows_it_paused_and_can_resume(
    tmp_path, monkeypatch, zmq_cleanup, server_cleanup
):
    """Review Focus 5: the pause is held by `taskd`, so a `wlx serve` restarted while
    the session is paused picks it up paused -- its page offers *resume* -- and the
    resume it sends continues the session."""
    with _Session(tmp_path, monkeypatch, zmq_cleanup, cleanup=server_cleanup) as run:
        run.frame(lambda f: f.trial_index >= 1)
        assert run.post({"kind": "pause", "by": "jake"})[0] == 200
        paused = run.frame(lambda f: f.paused_at is not None)
        run.server.close()

        run.server = run.serve()
        again = run.frame(lambda f: f.paused_at is not None)
        with _stream(run.server.address[1]) as response:
            first = next(_events(response))
        assert 'data-cmd="resume"' in first["frags"]["controls"]
        assert 'data-state="paused"' in first["frags"]["state"]
        assert again.trial_index == paused.trial_index
        assert run.post({"kind": "resume", "by": "jake"})[0] == 200
        run.frame(lambda f: f.paused_at is None and f.trial_index > paused.trial_index)
        assert run.post({"kind": "stop", "by": "jake"})[0] == 200
        run.ended()
    run.finished()


# --- P4d-2b b2a, amended 2026-09-28 (PI): a manual reward during a pause ---------------

#: `MANUAL_REWARD`'s code (`tasks/allocation.py`), after b2a's other three.
MANUAL_REWARD_CODE = 4134
#: `tasks/eight_hour_bounds.py`'s `reward_correct`: what one press gives these sessions.
REWARD_ML = 0.05


class _Answers:
    """A command sender whose `deliver` records what it was handed and raises `raised`,
    or returns when that is `None`."""

    def __init__(self, raised: Exception | None) -> None:
        self.raised = raised
        self.sent: list = []

    def deliver(self, command) -> None:
        self.sent.append(command)
        if self.raised is not None:
            raise self.raised


@pytest.mark.parametrize(
    ("raised", "answer"),
    [
        (None, (200, {"status": "sent", "said": REWARD_SENT})),
        (
            Unacknowledged("not delivered: the rig did not acknowledge it within 15 s"),
            REWARD_UNKNOWN,
        ),
        (RuntimeError("socket gone"), REWARD_UNKNOWN),
        (
            NotDelivered("not delivered: no rig is connected on tcp://127.0.0.1:5572"),
            (
                504,
                {
                    "status": "not_delivered",
                    "said": (
                        "not delivered: no rig is connected on tcp://127.0.0.1:5572; "
                        "no reward was given"
                    ),
                },
            ),
        ),
    ],
    ids=["acknowledged", "unacknowledged", "failed-after-handing-over", "never-sent"],
)
def test_a_rewards_answer_is_sent_unknown_or_not_given_and_it_is_delivered_once(
    raised, answer
):
    """No accidental doubles (PI, 2026-09-28). A reward the rig acknowledged is *sent*;
    one it took and did not acknowledge -- or one whose send failed in a way that
    cannot say whether it went -- is *unknown*, never *not delivered*, which would
    invite the press that doubles it; only one that never left `wlx serve` is *not
    delivered*, and says no reward was given. Each is handed to the sender once."""
    sender = _Answers(raised)

    assert serve._rewarded(ManualReward(by=Box("jake")))(sender) == answer
    assert sender.sent == [ManualReward(by=Box("jake"))]


def test_a_reward_the_rig_takes_and_never_acknowledges_is_unknown_and_sent_once(
    zmq_cleanup, server_cleanup
):
    """No accidental doubles, on real sockets (PI, 2026-09-28). The rig here is a ROUTER
    socket, which reads every message and answers none, so it sees each one `wlx
    serve` sends: one press is one POST and one reward command on the wire, and after
    the reply timeout the page is told *unknown* and nothing sends it again. If a
    retry is ever added to the command path, this is where it doubles a reward."""
    import zmq

    from wl_xcon.link import _decode_command

    telemetry = _rig(zmq_cleanup)
    ctx = zmq.Context()
    rig = ctx.socket(zmq.ROUTER)
    try:
        rig.setsockopt(zmq.LINGER, 0)
        port = rig.bind_to_random_port("tcp://127.0.0.1")
        server = server_cleanup(
            Server(
                sub=telemetry.pub_endpoint,
                req=f"tcp://127.0.0.1:{port}",
                http=("127.0.0.1", 0),
                token=TOKEN,
                reply_timeout_s=0.3,
            )
        )
        server.start()
        try:
            answer = _post(server.address[1], {"kind": "reward", "by": "jake"})
            seen: list = []
            # Several reply timeouts, and the command thread's reset, after the answer.
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if rig.poll(50, zmq.POLLIN):
                    seen.append(rig.recv_multipart())
        finally:
            server.close()
    finally:
        rig.close(linger=0)
        ctx.term()

    assert answer == REWARD_UNKNOWN
    assert [_decode_command(frames[-1]) for frames in seen] == [
        ManualReward(by=Box("jake"))
    ]


def test_e2e_a_reward_pressed_running_or_paused_is_one_correct_trial_reward_on_the_record(
    tmp_path, monkeypatch, zmq_cleanup, server_cleanup
):
    """PI, 2026-09-28, end to end, as his ruling R-A (2026-12-21, "Any time, except pump still
    pouring") has it. While trials run, the page's *give reward* is live, and a press is given at
    the boundary it reaches the rig at, never refused. Paused, the button is live too; the POST it
    sends crosses `wlx serve`'s command thread to the held session, which gives exactly one
    `reward_correct` -- and the next frame's fluid total, the page, `controls.jsonl` and the
    recorded event stream all show it, while the trial count stands still."""
    with _Session(tmp_path, monkeypatch, zmq_cleanup, cleanup=server_cleanup) as run:
        port = run.server.address[1]
        running = run.frame(lambda f: f.trial_index >= 2)
        with _stream(port) as response:
            live_running = next(_events(response))["frags"]["controls"]
        assert run.post({"kind": "reward", "by": "jake"}) == (
            200, {"status": "sent", "said": REWARD_SENT}
        )
        run.frame(lambda f: any(c.kind == "reward" for c in f.controls))
        assert run.post({"kind": "pause", "by": "jake"})[0] == 200
        paused = run.frame(lambda f: f.paused_at is not None)
        with _stream(port) as response:
            live = next(_events(response))["frags"]["controls"]
        assert run.post({"kind": "reward", "by": "jake"})[0] == 200
        given = run.frame(lambda f: [c.kind for c in f.controls].count("reward") == 2)
        with _stream(port) as response:
            shown = next(_events(response))["frags"]["controls"]
        assert run.post({"kind": "stop", "by": "jake"})[0] == 200
        ended = run.ended()
    run.finished()

    assert running.stop_kind is None
    button = '<button type="button" class="btn" data-cmd="reward">give reward</button>'
    assert button in live_running and button in live
    assert not [r for r in ended.refusals if r.name == "reward"]
    assert given.paused_at is not None and given.trial_index == paused.trial_index
    assert given.fluid_session_ml == pytest.approx(paused.fluid_session_ml + REWARD_ML)
    assert f"fluid session {given.fluid_session_ml:.2f} mL" in shown
    assert ended.fluid_session_ml == pytest.approx(given.fluid_session_ml)
    assert ended.trial_index == paused.trial_index
    first, pause, reward, stop = run.controls()
    assert [row["kind"] for row in (first, pause, reward, stop)] == [
        "reward", "pause", "reward", "stop"]
    assert first["by"] == reward["by"] == {"kind": "box", "name": "jake"}
    assert (first["ml"], first["entry"]) == (reward["ml"], reward["entry"]) == (
        REWARD_ML, "reward_correct")
    assert reward["trial_index"] == paused.trial_index
    assert reward["at"] == given.last_reward_at
    codes = run.cards[0].codes
    assert codes.count(MANUAL_REWARD_CODE) == 2
    at = len(codes) - 1 - codes[::-1].index(MANUAL_REWARD_CODE)
    assert codes.index(PAUSE_CODE) < at
    assert FIX_ON not in codes[at:], "no trial ran after the pause"


def test_an_idle_frame_is_held_and_derives_no_rate():
    """No session, no trials: the rate window empties, and a session's next frame
    starts it afresh."""
    steady = _Clock()
    hub = _hub(steady)
    hub.offer(frame(trial_index=10))
    steady.t += 2.0
    hub.offer(frame(trial_index=12))
    steady.t += 2.0

    hub.offer(idle())

    latest, view_ = hub.snapshot(on_box=True, stale_after_s=30.0)
    assert isinstance(latest, Idle) and view_.trials_per_min is None
    steady.t += 2.0
    hub.offer(frame(trial_index=0))
    assert hub.trials_per_min() is None


# --- P4d-2b b3a-2: sessions from the page, end to end (spec §6.5) ---------------------

#: The reference config whose out-of-cage limit is a ten-minute placeholder
#: (`tasks/reference_bounds.py`), passed between runs by moving the service's wall.
TEN_MINUTES = "tasks/reference_bounds.py"
#: The one task these services offer, copied into `--tasks`.
TASK = "fixation_detection.py"
#: The unknowns a session's first run acknowledges by name to start: its warnings not yet
#: accepted (the reference task's `contrast-on-default`) and what nothing measures yet.
UNKNOWN = ["warnings", "pump calibration", "eye tracker"]
#: Who the page's commands are recorded as (`serve._person`).
BY = Box("jake")
#: `BY` as the record writes it: `actor.to_map`'s map (b2b spec §6).
BY_MAP = {"kind": "box", "name": "jake"}
#: `wlx taskd`'s head-fixation, release, run-start and run-end codes (`tasks/allocation.py`).
HEAD_FIXED, HEAD_RELEASED, RUN_START, RUN_END = 4128, 4129, 4135, 4136


def _service_folders(tmp_path, bounds: str = EIGHT_HOURS, animals=("testmonk",)):
    """`--subjects`, `--tasks` and `--root` for a service, as `tests/test_service.py`'s
    `_folders` builds them -- copied, for `_main_uninterrupted`'s reason."""
    subjects, tasks, root = tmp_path / "subjects", tmp_path / "tasks", tmp_path / "sessions"
    for animal in animals:
        (subjects / animal).mkdir(parents=True)
        (subjects / animal / "bounds.py").write_text(
            Path(bounds).read_text().replace('subject="testmonk"', f'subject="{animal}"')
        )
    tasks.mkdir()
    shutil.copy(f"tasks/{TASK}", tasks / TASK)
    root.mkdir()
    return subjects, tasks, root


def _typed(seconds_ago: float = 0.0) -> str:
    """A time as a person types it, with its date: `seconds_ago` before this host's now
    (negative is after it)."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - seconds_ago))


def _open_body(**over) -> dict:
    """What the page's *New session* dialog sends (`web.openSession`) -- `session_kind` and
    `accepted` among them since engine build B's Task 14, `accepted` as the dialog sends it
    with its box ticked: every warning the stand-in rig's idle frame lists; and no number, which
    the sync box gives (XC-460)."""
    body = {
        "kind": "open", "session_id": "", "animal": "testmonk",
        "deployment": "rig_fixed", "view": "direct", "session_kind": "training",
        "departure": _typed(), "delivered_today": 0, "answer": None, "amend_to": None,
        "amend_reason": "", "accepted": [list(pair) for pair in OPEN_ACCEPTED],
    }
    body.update(over)
    return body


def _start_body(**over) -> dict:
    """What *start run* sends: the task's own values, every unknown acknowledged."""
    body = {"kind": "start", "task": TASK, "values": {}, "trials": 3, "acknowledged": list(UNKNOWN)}
    body.update(over)
    return body


def _end_body(returned="now", **over) -> dict:
    """What *end session* or the return form sends."""
    body = {"kind": "end", "session_id": "2027-01-14_01", "returned": returned, "confirm": False}
    body.update(over)
    return body


def _between(frame) -> bool:
    return isinstance(frame, Telemetry) and frame.phase == "between_runs"


def _record(root, name: str, session_id: str = "2027-01-14_01") -> list[dict]:
    path = Path(root) / session_id / "xcon" / name
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


class _Taskd:
    """A real `wlx taskd` on a thread, over a `ZmqLink` built there, and a real `wlx serve`
    beside it -- the page's two processes -- and what a test reads them through: every
    frame published, on this test's own SUB socket (`_Session.seen`'s reason); the page's
    fragments as a browser's first event carries them; and the cards its sessions strobed
    onto. `tests/test_service.py`'s `_Rig` with a `Server`, copied rather than imported
    for `_main_uninterrupted`'s reason; every trial paced and budgeted as
    `CONTROL_TRIAL_BUDGET` says."""

    def __init__(self, tmp_path, monkeypatch, zmq_cleanup, *, folders=None,
                 bounds=EIGHT_HOURS, wall=None):
        from wl_xcon import dio

        _trial_budget(monkeypatch, CONTROL_TRIAL_BUDGET, pace_s=CONTROL_TRIAL_PACE_S)
        self.cards: list = []
        cards = self.cards

        class _KeptCard(dio.Simulated):
            def __init__(self, *args, **kwargs) -> None:
                super().__init__(*args, **kwargs)
                cards.append(self)

        self._card = _KeptCard
        self.pub, self.rep, self.mark = free_endpoints(3)
        self.folders = folders or _service_folders(tmp_path, bounds)
        self.wall = wall
        self.stop = threading.Event()
        #: Set by a test to leave without `shutdown`, as a crash would.
        self.crash = False
        self.recorder = zmq_cleanup(
            ZmqConsole(self.pub, None, settle_s=0.0, receive_timeout_s=0.0)
        )
        self.frames: list = []
        self._looked = 0
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.server = Server(
            sub=self.pub, req=self.rep, mark=self.mark, http=("127.0.0.1", 0), token=TOKEN
        )
        self.server.start()

    def _serve(self) -> None:
        subjects, tasks, root = self.folders
        with ZmqLink(self.pub, self.rep, self.mark) as link:
            service = Service(
                rig=RIG, rig_path=RIG_FILE, subjects=subjects, tasks=tasks,
                allocation=_load_allocation(Path(ALLOCATION)), allocation_path=ALLOCATION,
                root=root, link=link, card=self._card, wall_clock=self.wall,
                sync_box=_sync.box(root),
            )
            try:
                service.serve(self.stop)
            finally:
                if not self.crash:
                    service.shutdown()

    def post(self, body: dict):
        """`POST /commands` as the box's page sends it, from a person named jake."""
        return _post(self.server.address[1], {**body, "by": "jake"})

    def seen(self, predicate, seconds: float = 10.0):
        """The first frame published, from the last one this returned on, for which
        `predicate` is true -- each read as it arrives. Fails within `seconds`, or within
        `LAST_FRAME_S` once the service's thread has gone (`tests/test_service.py`'s
        `_Rig.seen`, for its reason)."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            while self._looked < len(self.frames):
                frame = self.frames[self._looked]
                self._looked += 1
                if predicate(frame):
                    return frame
            try:
                self.frames.append(self.recorder.receive())
                continue
            except TimeoutError:
                pass
            if not self.thread.is_alive():
                deadline = min(deadline, time.monotonic() + LAST_FRAME_S)
            time.sleep(0.005)
        ended = "" if self.thread.is_alive() else "; the service had ended"
        raise AssertionError(f"no frame within {seconds} s satisfied {predicate}{ended}")

    def page(self, predicate, seconds: float = 10.0) -> dict:
        """The page's fragments once this console holds a frame for which `predicate` is
        true: a browser's first event, the full render (spec §4.3)."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            latest = self.server.hub.snapshot(on_box=True, stale_after_s=30.0)[0]
            if latest is not None and predicate(latest):
                with _stream(self.server.address[1]) as response:
                    return next(_events(response, deadline_s=seconds))["frags"]
            time.sleep(0.01)
        raise AssertionError(f"the console held no frame within {seconds} s satisfying {predicate}")

    def __enter__(self) -> "_Taskd":
        self.thread.start()
        try:
            self.seen(lambda frame: True)  # the subscription is live
        except BaseException:
            # `with` does not call `__exit__` when `__enter__` raises.
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc_info) -> None:
        if self.thread.is_alive():
            try:
                self.post({"kind": "stop"})  # a run left going is stopped at its boundary
            except Exception:  # noqa: BLE001 -- best-effort cleanup
                pass
        self.stop.set()
        self.thread.join(timeout=30)
        assert not self.thread.is_alive(), "the service did not stop"


def test_page_e2e_open_a_session_run_it_twice_and_end_it(tmp_path, monkeypatch, zmq_cleanup):
    """Spec §6.5, through the page's endpoints: open a session, two runs, end it. The
    first run's *start run* is pressed twice before the run shows (Review Focus 5): one
    run, the second press refused on the feed, never queued behind it. Which refusal
    fires is timing: two POSTs landing in one `drain()` give "a run is already starting"
    (`Service._start`'s same-pass guard), the second in a later one "a run is in progress"
    (`taskd`'s in-run refusal). Either is asserted; the same-pass guard itself is pinned at
    service level by `tests/test_service.py::test_two_starts_in_one_pass_start_one_run`."""
    with _Taskd(tmp_path, monkeypatch, zmq_cleanup) as taskd:
        assert taskd.post(_open_body()) == (200, {"status": "sent", "said": SERVICE_SENT})
        taskd.seen(_between)
        before = taskd.page(_between)
        assert taskd.post({"kind": "check", "task": TASK, "values": {}})[0] == 200
        taskd.seen(lambda f: _between(f) and f.preflight is not None)
        checked = taskd.page(lambda f: _between(f) and f.preflight is not None)
        # Fifty trials, so the second press -- sent the moment the first is acknowledged
        # -- reaches the rig while the run it started is still going.
        assert taskd.post(_start_body(trials=50))[0] == 200
        assert taskd.post(_start_body(trials=50))[0] == 200
        taskd.seen(lambda f: _between(f) and f.run_index == 0 and f.stop_kind == "completed")
        twice = taskd.seen(lambda f: _between(f) and any(r.name == "start" for r in f.refusals))
        assert taskd.post(_start_body())[0] == 200
        taskd.seen(lambda f: _between(f) and f.run_index == 1 and f.stop_kind == "completed")
        assert taskd.post(_end_body())[0] == 200
        taskd.seen(lambda f: isinstance(f, Idle))
        # The b3a-2 final review, I2: the closed session's summary until the next opens.
        closed = taskd.page(lambda f: isinstance(f, Idle) and f.closed is not None)
        assert taskd.post(_open_body())[0] == 200
        taskd.seen(lambda f: _between(f) and f.session_id == "2027-01-14_02")
        reopened = taskd.page(lambda f: _between(f) and f.session_id == "2027-01-14_02")

    assert "Supplement owed" in closed["end"] and "stop reason" in closed["end"]
    assert "closed" in closed["end-actions"] and "2027-01-14_01" in closed["end-actions"]
    assert "2027-01-14_01" not in reopened["end-actions"], "gone once the next session opens"
    assert 'data-session="2027-01-14_02"' in reopened["end-actions"]
    root = taskd.folders[2]
    runs = _record(root, "runs.jsonl")
    assert [(r["event"], r["run"]) for r in runs] == [("start", 0), ("end", 0), ("start", 1), ("end", 1)]
    for start in (runs[0], runs[2]):
        assert start["by"] == BY_MAP and start["layers"]["run"] == {}
        assert start["layers"]["task"]["fix_hold"] == 0.3
        # The second run's `warnings` item passes: the first run accepted its task's warning.
        expected = UNKNOWN if start is runs[0] else [n for n in UNKNOWN if n != "warnings"]
        assert {r["name"]: r["acknowledged_by"] for r in start["preflight"] if r["result"] == "unknown"} == {
            name: BY_MAP for name in expected
        }
    (refusal,) = [r for r in twice.refusals if r.name == "start"]
    assert refusal.by == BY
    assert "already starting" in refusal.why or "a run is in progress" in refusal.why, (
        f"neither the same-pass guard ('already starting') nor the in-run refusal "
        f"('a run is in progress') fired: {refusal.why!r}"
    )
    codes = taskd.cards[0].codes
    assert codes[0] == HEAD_FIXED and codes[-1] == HEAD_RELEASED
    assert codes.count(RUN_START) == codes.count(RUN_END) == 2
    assert [row["kind"] for row in _record(root, "welfare_notes.jsonl")] == [
        "departure", "session opened", "returned", "session ended",
    ]
    assert "take the pre-flight first" in before["controls"]
    assert '<option value="fixation_detection.py">' in before["task-sel"]
    assert ('data-task="fixation_detection.py" data-plan="">start run</button>'
            in checked["controls"])
    assert "pre-flight · 3 to acknowledge" in checked["pf-pill"]


def test_page_e2e_the_limit_reached_between_runs_refuses_a_run_and_the_page_asks_for_the_return(
    tmp_path, monkeypatch, zmq_cleanup
):
    """Spec §6.5: the service's wall is this host's, moved forward by the test once the
    first run has ended, so the ten-minute placeholder limit passes between runs. The
    page then shows the pre-flight's fail, greys *start run* with it, and offers *end
    session*; the rig refuses the start anyway."""
    offset = [0.0]
    with _Taskd(tmp_path, monkeypatch, zmq_cleanup, bounds=TEN_MINUTES,
                wall=lambda: time.time() + offset[0]) as taskd:
        taskd.post(_open_body(departure=_typed(120)))
        taskd.seen(_between)
        taskd.post(_start_body(trials=2))
        taskd.seen(lambda f: _between(f) and f.run_index == 0 and f.stop_kind == "completed")
        offset[0] = 600.0
        taskd.post({"kind": "check", "task": TASK, "values": {}})

        def failed(f) -> bool:
            return _between(f) and f.preflight is not None and any(
                i.name == "out of cage" and i.result == "fail" for i in f.preflight.items
            )

        shown_frame = taskd.seen(failed)
        shown = taskd.page(failed)
        taskd.post(_start_body(trials=2))
        refused = taskd.seen(lambda f: _between(f) and any(r.name == "start" and "out of cage" in r.why for r in f.refusals))
        taskd.post(_end_body())
        taskd.seen(lambda f: isinstance(f, Idle))

    (item,) = [i for i in shown_frame.preflight.items if i.name == "out of cage"]
    assert "end the session (End session) and record the animal's return" in item.said
    assert html.escape(item.said) in shown["preflight"]
    assert 'disabled title="pre-flight: out of cage failing">start run</button>' in shown["controls"]
    assert 'data-cmd="end" data-session="2027-01-14_01">end session</button>' in shown["end-actions"]
    assert "pre-flight · 1 fail" in shown["pf-pill"]
    assert refused.run_index == 0, "no second run"
    assert len(_record(taskd.folders[2], "runs.jsonl")) == 2


def test_page_e2e_a_crash_strands_the_animal_and_its_return_is_recorded_from_its_banner(
    tmp_path, monkeypatch, zmq_cleanup
):
    """Spec §6.5: a crash and restart refuses a new session until the stranded animal's
    return is recorded -- here from the page: its banner's *end session…* names its
    session, and the refusal tells a person to use it (XC-176)."""
    folders = _service_folders(tmp_path, EIGHT_HOURS, ("B", "testmonk"))
    with _Taskd(tmp_path, monkeypatch, zmq_cleanup, folders=folders) as first:
        first.post(_open_body())
        first.seen(_between)
        first.crash = True

    with _Taskd(tmp_path, monkeypatch, zmq_cleanup, folders=folders) as second:
        found = second.seen(lambda f: isinstance(f, Idle) and f.stranded)
        stranded = second.page(lambda f: isinstance(f, Idle) and f.stranded)
        second.post(_open_body(animal="B"))
        refused = second.seen(lambda f: isinstance(f, Idle) and any(r.name == "open" for r in f.refusals))
        feed = second.page(lambda f: isinstance(f, Idle) and any(r.name == "open" for r in f.refusals))
        second.post(_end_body(session_id="2027-01-14_01"))
        second.seen(lambda f: isinstance(f, Idle) and f.stranded == ())
        second.post(_open_body(animal="B"))
        second.seen(lambda f: isinstance(f, Telemetry) and f.subject == "B")

    assert [s.session_id for s in found.stranded] == ["2027-01-14_01"]
    assert 'data-return="2027-01-14_01">end session…</button>' in stranded["banners"]
    assert re.search(r'data-cmd="new" disabled title="[^"]+">new session', stranded["setup"])
    (why,) = [r.why for r in refused.refusals if r.name == "open"]
    assert "Resume it, or record its return with End session, naming its session" in why
    assert html.escape(why) in feed["rt-changes"]
    assert [row["kind"] for row in _record(folders[2], "welfare_notes.jsonl")] == [
        "departure", "session opened", "returned",
    ]


def test_page_e2e_an_unknown_item_is_acknowledged_by_its_name_and_found_in_runs_jsonl(
    tmp_path, monkeypatch, zmq_cleanup
):
    """Spec §6.5: the page shows each unknown with a box carrying its exact name; a start
    that ticks none is refused naming them, and one that ticks each runs, the record
    saying who acknowledged each."""
    with _Taskd(tmp_path, monkeypatch, zmq_cleanup) as taskd:
        taskd.post(_open_body())
        taskd.seen(_between)
        taskd.post({"kind": "check", "task": TASK, "values": {}})
        shown = taskd.page(lambda f: _between(f) and f.preflight is not None)["preflight"]
        taskd.post(_start_body(acknowledged=[]))
        refused = taskd.seen(lambda f: _between(f) and any(r.name == "start" for r in f.refusals))
        taskd.post(_start_body())
        taskd.seen(lambda f: _between(f) and f.run_index == 0 and f.stop_kind == "completed")

    for name in UNKNOWN:
        assert f'<input type="checkbox" data-ack="{name}" aria-label="acknowledge {name}"> acknowledge' in shown
    assert "checked" not in shown
    (why,) = [r.why for r in refused.refusals if r.name == "start"]
    assert "pump calibration, eye tracker" in why
    (start,) = [r for r in _record(taskd.folders[2], "runs.jsonl") if r["event"] == "start"]
    assert {r["name"]: r["acknowledged_by"] for r in start["preflight"] if r["result"] == "unknown"} == {
        name: BY_MAP for name in UNKNOWN
    }


def test_page_e2e_every_departure_and_return_refusal_is_the_terminals_own_sentence(
    tmp_path, monkeypatch, zmq_cleanup
):
    """Spec §6.5: every refusal of the departure and the return, through the page exactly
    as through the terminal -- the sentence the terminal's parser and `welfare` give,
    carried to the page's feed unchanged. One of each kind over the page's endpoints;
    `tests/test_marks.py` and `tests/test_service.py` hold every one."""
    try:
        marks.clock_time("25:99")
    except argparse.ArgumentTypeError as bad:
        unreadable = str(bad)
    with _Taskd(tmp_path, monkeypatch, zmq_cleanup) as taskd:
        taskd.post(_open_body(departure="25:99"))
        taskd.seen(lambda f: isinstance(f, Idle) and any(r.why == unreadable for r in f.refusals))
        taskd.post(_open_body(departure=_typed(-3600)))
        taskd.seen(lambda f: isinstance(f, Idle) and any("in the future" in r.why for r in f.refusals))
        taskd.post(_open_body(departure=_typed(9 * 3600)))
        past = taskd.seen(lambda f: isinstance(f, Idle) and any("at or outside the limit" in r.why for r in f.refusals))
        far = _typed(2 * 3600)
        taskd.post(_open_body(departure=far))
        asked = taskd.seen(lambda f: isinstance(f, Idle) and f.question is not None)
        banner = taskd.page(lambda f: isinstance(f, Idle) and f.question is not None)["banners"]
        amend = dict(departure=far, answer="amend", amend_to=_typed(600))
        taskd.post(_open_body(**amend))
        taskd.seen(lambda f: isinstance(f, Idle) and any("no reason given" in r.why for r in f.refusals))
        taskd.post(_open_body(amend_reason="typed the hour before for the one after", **amend))
        opened = taskd.seen(_between)
        # The departures in the future and past the ceiling were refused after the sync box gave
        # each a number, which it was told to close (XC-460; welfare item 3): this is the third.
        assert opened.session_id == "2027-01-14_03"
        before = _typed(3600)
        end = functools.partial(_end_body, session_id=opened.session_id)
        taskd.post(end(returned=_typed(-3600)))
        future = taskd.seen(lambda f: isinstance(f, Telemetry) and any(
            r.name == "end" and "in the future" in r.why for r in f.refusals))
        taskd.post(end(returned=before))
        taskd.seen(lambda f: isinstance(f, Telemetry) and f.question is not None and f.question.mark == "return")
        taskd.post(end(returned=before, confirm=True))
        early = taskd.seen(lambda f: isinstance(f, Telemetry) and any("having left it at" in r.why for r in f.refusals))
        feed = taskd.page(lambda f: isinstance(f, Telemetry) and any("having left it at" in r.why for r in f.refusals))["rt-changes"]
        taskd.post(end())
        taskd.seen(lambda f: isinstance(f, Idle))

    assert past.question is None, "a departure past the ceiling is refused, never asked about"
    assert asked.question.answers == ("confirm", "amend")
    for answer in ("confirm", "amend"):
        # A real open's question names no session: its number is the box's, given once answered.
        assert f'data-answer="{answer}" data-mark="departure" data-session=""' in banner
    (ahead,) = [r.why for r in future.refusals if r.name == "end" and "in the future" in r.why]
    assert "the return is a clock time, and this one is later than the clock" in ahead
    (why,) = [r.why for r in early.refusals if "having left it at" in r.why]
    assert html.escape(why) in feed
    assert [row["kind"] for row in _record(taskd.folders[2], "welfare_notes.jsonl",
                                           "2027-01-14_03")] == [
        "departure", "departure amended", "session opened", "returned", "session ended",
    ]
    assert [p.name for p in taskd.folders[2].iterdir()] == ["2027-01-14_03"], (
        "nothing was written for a refused open"
    )


def test_page_e2e_the_hand_reward_is_given_between_runs_and_while_the_return_is_awaited(
    tmp_path, monkeypatch, zmq_cleanup
):
    """PI, 2026-09-29 (spec §6.0), through the page: between runs and while the return is
    awaited, one press is one `reward_correct` on the fluid total, the record and the
    recorded event stream; while a run's trials run it is given at the boundary its press reaches
    (the PI's ruling R-A, 2026-12-21; never in a frame, XC-157); with no session open it is
    refused (XC-158)."""
    with _Taskd(tmp_path, monkeypatch, zmq_cleanup) as taskd:
        taskd.post(_open_body())
        opened = taskd.seen(_between)
        live = taskd.page(_between)["controls"]
        assert taskd.post({"kind": "reward"}) == (200, {"status": "sent", "said": REWARD_SENT})
        between = taskd.seen(lambda f: _between(f) and any(c.kind == "reward" for c in f.controls))
        taskd.post(_start_body(trials=300))
        taskd.seen(lambda f: isinstance(f, Telemetry) and f.phase == "running" and f.trial_index >= 2)
        taskd.post({"kind": "reward"})
        running = taskd.seen(lambda f: isinstance(f, Telemetry) and f.phase == "running"
                             and [c.kind for c in f.controls].count("reward") == 2)
        taskd.post({"kind": "stop"})
        taskd.seen(lambda f: _between(f) and f.run_index == 0)
        taskd.post(_end_body(returned=None))
        taskd.seen(lambda f: isinstance(f, Telemetry) and f.phase == "awaiting_return")
        waiting = taskd.page(lambda f: isinstance(f, Telemetry) and f.phase == "awaiting_return")["controls"]
        taskd.post({"kind": "reward"})
        awaiting = taskd.seen(
            lambda f: isinstance(f, Telemetry) and f.phase == "awaiting_return"
            and [c.kind for c in f.controls].count("reward") == 3
        )
        taskd.post(_end_body())
        taskd.seen(lambda f: isinstance(f, Idle))
        taskd.post({"kind": "reward"})
        idle_frame = taskd.seen(lambda f: isinstance(f, Idle) and any(r.name == "reward" for r in f.refusals))

    button = '<button type="button" class="btn" data-cmd="reward">give reward</button>'
    assert button in live and button in waiting
    assert between.fluid_session_ml == pytest.approx(opened.fluid_session_ml + REWARD_ML)
    assert between.controls[-1].said == "0.05 mL of reward_correct, given between runs"
    assert not [r for r in running.refusals if r.name == "reward"]
    assert running.controls[-1].said.startswith("0.05 mL of reward_correct, given between trials")
    assert awaiting.controls[-1].said == (
        "0.05 mL of reward_correct, given while the animal's return is awaited"
    )
    (none,) = [r for r in idle_frame.refusals if r.name == "reward"]
    assert "no session is open, so no reward was given" in none.why and "XC-158" in none.why
    assert taskd.cards[0].codes.count(MANUAL_REWARD_CODE) == 3, "one press, one reward, none refused"
    rows = [row for row in _record(taskd.folders[2], "controls.jsonl") if row["kind"] == "reward"]
    assert [(r["by"], r["ml"], r["entry"]) for r in rows] == [(BY_MAP, REWARD_ML, "reward_correct")] * 3


def test_a_resume_command_from_the_page_is_the_one_the_wire_would_decode_and_is_dispatched():
    """XC-026 Task 5: `resume_session` takes only a session id, and goes to the command
    thread as a service command."""
    import msgpack

    from wl_xcon.link import ResumeSession, _decode_command

    body = {"kind": "resume_session", "session_id": "x", "by": "jake"}
    expected = ResumeSession(by=PAGE, session_id="x")

    assert parse_command(body) == expected
    assert _decode_command(msgpack.packb({**body, "by": {"kind": "box", "name": "jake"}}, use_bin_type=True)) == expected
    with pytest.raises(BadCommand):
        parse_command({**body, "extra": 1})
    with pytest.raises(BadCommand):
        parse_command({"kind": "resume_session", "by": "jake"})

    pub, rep = free_endpoints(2)
    server = Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN)
    sender = _Answers(None)
    server._commands.submit = lambda work: work(sender)

    assert server.dispatch(expected) == (200, {"status": "sent", "said": SERVICE_SENT})
    assert sender.sent == [expected]


def test_page_e2e_no_record_in_a_session_holds_a_string_actor(tmp_path, monkeypatch, zmq_cleanup):
    """b2b slice 1, the path proved: open from the page, run with a pause, a setting, a
    mark and its note, a hand reward and a stop, then end it -- and no `by` or
    `acknowledged_by` anywhere in the session folder is a bare string. A row the process
    writes itself is `by: null`; every other is an actor's map."""
    with _Taskd(tmp_path, monkeypatch, zmq_cleanup) as taskd:
        taskd.post(_open_body())
        taskd.seen(_between)
        assert taskd.post({"kind": "reward"})[0] == 200
        taskd.seen(lambda f: _between(f) and any(c.kind == "reward" for c in f.controls))
        taskd.post({"kind": "check", "task": TASK, "values": {}})
        taskd.seen(lambda f: _between(f) and f.preflight is not None)
        assert taskd.post(_start_body(trials=300))[0] == 200
        taskd.seen(lambda f: isinstance(f, Telemetry) and f.phase == "running" and f.trial_index >= 2)
        status, signal = taskd.post({"kind": "mark", "pressed_at": time.time()})
        assert (status, signal["status"]) == (200, "signaled")
        taskd.seen(lambda f: any(c.kind == "mark" for c in f.controls))
        assert taskd.post({"kind": "pause"})[0] == 200
        taskd.seen(lambda f: isinstance(f, Telemetry) and f.paused_at is not None)
        assert taskd.post({"kind": "note", "mark": signal["mark"], "note": "sneeze"})[0] == 200
        assert taskd.post({"kind": "set", "name": "fix_hold", "value": 0.4})[0] == 200
        taskd.seen(lambda f: isinstance(f, Telemetry) and any(c.kind == "note" for c in f.controls))
        assert taskd.post({"kind": "resume"})[0] == 200
        # The setting is applied at the next trial, and only then is it in the record.
        taskd.seen(lambda f: isinstance(f, Telemetry) and any(
            p.name == "fix_hold" and p.value == 0.4 for p in f.params))
        assert taskd.post({"kind": "stop"})[0] == 200
        taskd.seen(lambda f: _between(f) and f.run_index == 0)
        assert taskd.post(_end_body())[0] == 200
        taskd.seen(lambda f: isinstance(f, Idle))

    folder = taskd.folders[2] / "2027-01-14_01"
    files = sorted(folder.rglob("*.jsonl"))
    assert {path.name for path in files} >= {
        "controls.jsonl", "runs.jsonl", "welfare_notes.jsonl", "parameter_changes.jsonl",
    }
    maps = 0
    for path in files:
        for line in path.read_text().splitlines():
            row = json.loads(line)
            for key in ("by", "acknowledged_by"):
                assert not isinstance(row.get(key), str), (path.name, key, row.get(key))
                maps += isinstance(row.get(key), dict)
            for item in row.get("preflight") or ():
                assert not isinstance(item.get("acknowledged_by"), str), (path.name, item)
    assert maps, "the page's commands were recorded as actors' maps"
    controls = _record(taskd.folders[2], "controls.jsonl")
    assert {"reward", "mark", "pause", "note", "resume", "stop"} <= {row["kind"] for row in controls}
    assert {row["by"]["name"] for row in controls if row["by"]} == {"jake"}


# --- b2b: the https listener --------------------------------------------------------

def _page_served(tmp_path, hub, *, dispatch=None, issuer=None, load=True, steer=None):
    """`make_handler` with a `Remote`, on a real loopback TLS socket: the rig's https
    page as a browser reaches it, with a fake wl.works behind its checker."""
    pytest.importorskip("jwt")
    from _issuer import ISSUER, Issuer
    from _tls import client_context, material
    from wl_xcon import signin
    from wl_xcon.serve import Remote, _PageServer, tls_context

    tls = material(tmp_path)
    port = int(free_endpoints(1)[0].rsplit(":", 1)[1])
    page = signin.parse_rig_page(f"rig-3=https://127.0.0.1:{port}/")
    issuer = issuer or Issuer()
    checker = signin.Checker(page=page, issuer=ISSUER, cache=tmp_path / "wl-works.json", fetch=issuer.fetch)
    if load:
        checker.load()
    server = _PageServer(
        ("127.0.0.1", port),
        make_handler(
            hub, token=TOKEN, stale_after_s=30.0, dispatch=dispatch, remote=Remote(page, checker),
            steer=steer,
        ),
        tls_context(tls["cert"], tls["key"]),
    )
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, thread, port, page, issuer, client_context(tls["ca"])


def _stop_page(server, thread, hub) -> None:
    hub.close()
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _https(port, context, method, path, headers=None, body=b""):
    connection = http.client.HTTPSConnection("127.0.0.1", port, timeout=5, context=context)
    try:
        connection.putrequest(method, path, skip_host=True)
        for name, value in {"Host": f"127.0.0.1:{port}", **(headers or {})}.items():
            connection.putheader(name, value)
        connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def test_https_get_root_answers_the_page_over_tls(tmp_path):
    hub = _hub()
    server, thread, port, _page, _issuer, context = _page_served(tmp_path, hub)
    try:
        status, headers, body = _https(port, context, "GET", "/")
    finally:
        _stop_page(server, thread, hub)
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert b"<html" in body.lower()


def test_the_https_page_is_the_sign_in_page_with_wl_works_addresses_on_its_body(tmp_path):
    hub = _hub()
    server, thread, port, page, _issuer, context = _page_served(tmp_path, hub)
    try:
        body = _https(port, context, "GET", "/")[2].decode("utf-8")
    finally:
        _stop_page(server, thread, hub)
    assert 'data-signin="1"' in body and 'id="signin"' in body and 'id="rename"' not in body
    assert f'data-client="{page.client_id}"' in body
    assert f'data-page="{page.page}"' in body and f'data-resource="{page.origin}"' in body
    assert 'data-authorize="https://' in body and 'data-token-endpoint="https://' in body


def test_a_rig_whose_checker_never_loaded_serves_the_no_keys_page(tmp_path):
    hub = _hub()
    server, thread, port, _page, _issuer, context = _page_served(tmp_path, hub, load=False)
    try:
        body = _https(port, context, "GET", "/")[2].decode("utf-8")
    finally:
        _stop_page(server, thread, hub)
    from wl_xcon import signin

    assert signin.NO_KEYS in body
    assert 'id="signin"' not in body and 'data-token-endpoint=""' in body


def test_the_return_from_wl_works_serves_the_page_and_never_echoes_its_code(tmp_path):
    hub = _hub()
    server, thread, port, _page, _issuer, context = _page_served(tmp_path, hub)
    try:
        status, _headers, body = _https(port, context, "GET", "/?code=SECRETCODE&state=S")
        other = _https(port, context, "GET", "/events?code=SECRETCODE")[0]
    finally:
        _stop_page(server, thread, hub)
    leaked = b"SECRETCODE" in body  # a bool first: pytest prints both operands of `in`
    assert status == 200 and not leaked, "the page echoed the code"
    assert other == 404


def test_every_response_on_both_listeners_says_no_referrer(tmp_path):
    hub = _hub()
    server, thread, port, _page, _issuer, context = _page_served(tmp_path, hub)
    try:
        https_headers = [
            _https(port, context, "GET", "/")[1],
            _https(port, context, "GET", "/nowhere")[1],
        ]
    finally:
        _stop_page(server, thread, hub)
    with _served(_hub()) as http_port:
        http_headers = [_request(http_port, "GET", "/")[1], _request(http_port, "GET", "/nowhere")[1]]
    for headers in https_headers + http_headers:
        assert headers["Referrer-Policy"] == "no-referrer"


def test_the_https_page_may_fetch_wl_works_token_endpoint_and_the_http_page_may_not(tmp_path):
    hub = _hub()
    server, thread, port, _page, _issuer, context = _page_served(tmp_path, hub)
    try:
        csp = _https(port, context, "GET", "/")[1]["Content-Security-Policy"]
    finally:
        _stop_page(server, thread, hub)
    assert "connect-src 'self' https://wl.works;" in csp
    with _served(_hub()) as http_port:
        assert "connect-src 'self';" in _request(http_port, "GET", "/")[1]["Content-Security-Policy"]


def test_the_https_page_answers_only_to_its_own_host(tmp_path):
    hub = _hub()
    server, thread, port, _page, _issuer, context = _page_served(tmp_path, hub)
    try:
        foreign = _https(port, context, "GET", "/", {"Host": "rig-4.wl.works"})[0]
        unknown_method = _https(port, context, "BREW", "/", {"Host": "rig-4.wl.works"})[0]
        own = _https(port, context, "GET", "/")[0]
    finally:
        _stop_page(server, thread, hub)
    assert (foreign, unknown_method, own) == (421, 421, 200)


def test_the_request_log_never_carries_a_query_string(tmp_path, capsys):
    hub = _hub()
    server, thread, port, _page, _issuer, context = _page_served(tmp_path, hub)
    try:
        _https(port, context, "GET", "/?code=SECRETCODE&state=S")
    finally:
        _stop_page(server, thread, hub)
    with _served(_hub()) as http_port:
        _request(http_port, "GET", "/?code=SECRETCODE")
    logged = capsys.readouterr().err
    assert 'GET / HTTP' not in logged  # the request line is `"GET /" 200`, as `log_request` writes it
    assert '"GET /" 200' in logged
    leaked = "SECRETCODE" in logged
    assert not leaked, "the request log carried the code"


def test_a_stalled_handshake_does_not_stop_another_client(tmp_path):
    hub = _hub()
    server, thread, port, _page, _issuer, context = _page_served(tmp_path, hub)
    stalled = None
    try:
        # Connected, and sending nothing: its handshake never starts.
        stalled = socket.create_connection(("127.0.0.1", port), timeout=5)
        status = _https(port, context, "GET", "/")[0]
    finally:
        if stalled is not None:
            stalled.close()
        _stop_page(server, thread, hub)
    assert status == 200


def test_a_token_sent_to_the_plain_http_listener_is_refused_and_dispatches_nothing():
    seen: list = []

    def dispatch(request):
        seen.append(request)
        return 200, {"status": "sent"}

    command = {"kind": "pause", "by": "jake"}
    with _served(_hub(), dispatch=dispatch) as port:
        status, answer = _post(port, command, {"Authorization": "Bearer not-a-real-token"})
        assert status == 403, answer
        assert answer["said"] == serve.TOKEN_OVER_HTTP
        assert seen == []
        # The control: the same command without the header is delivered.
        assert _post(port, command)[0] == 200
        assert len(seen) == 1


@pytest.mark.parametrize(
    "method, path",
    [(m, p) for p in ("/whoami", "/signout") for m in ("GET", "POST", "PUT", "DELETE", "OPTIONS", "BREW")],
)
def test_whoami_and_signout_do_not_exist_on_the_http_listener(method, path):
    with _served(_hub()) as port:
        assert _request(port, method, path)[0] == 404


class _Header(str):
    """An `Authorization` value that prints as `'Bearer <token>'`, so a pytest traceback
    (locals, arguments, `-vv`) never shows a token (`tests/test_signin.py`'s `_Header`)."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "'Bearer <token>'"


def _bearer(token: str) -> str:
    __tracebackhide__ = True
    return _Header(f"Bearer {token}")


def _from_page(port, context, page, path, body=None, token=None, *, headers=None, raw=None):
    """One POST as the https page sends it: its own `Origin`, JSON, and a Bearer token
    unless `token` is `None`. Returns `(status, parsed body)`, after asserting that the
    answer never holds the token -- with a message that does not echo the body."""
    __tracebackhide__ = True
    sent = {"Origin": page.origin, "Content-Type": "application/json"}
    if token is not None:
        sent["Authorization"] = _bearer(token)
    sent.update(headers or {})
    sent = {name: value for name, value in sent.items() if value is not None}
    payload = raw if raw is not None else json.dumps({} if body is None else body).encode("utf-8")
    status, answer_headers, answer = _https(port, context, "POST", path, sent, payload)
    if token is not None:
        # Bools first: pytest prints both operands of an `in`, even with a message.
        leaked = token.encode() in answer or token in repr(answer_headers)
        assert not leaked, "an answer carried the token"
    return status, json.loads(answer)


def test_a_pause_with_a_good_token_is_dispatched_as_the_member_the_token_names(tmp_path):
    from _issuer import ISSUER
    from wl_xcon.actor import Member

    dispatch = _Dispatch()
    hub = _hub()
    server, thread, port, page, issuer, context = _page_served(tmp_path, hub, dispatch=dispatch)
    token = issuer.mint(aud=page.origin, jti="jti-1")
    try:
        status, answer = _from_page(port, context, page, "/commands", {"kind": "pause"}, token)
    finally:
        _stop_page(server, thread, hub)
    assert (status, answer["status"]) == (200, "sent")
    assert dispatch.seen == [Pause(by=Member("Jake Westerberg", "user-1", ISSUER, "jti-1"))]


def _refusals(issuer, page):
    """The tokens a rig refuses, as `(label, token or None, reason)`."""
    return [
        ("no token", None, "no_token"),
        ("expired", issuer.mint(aud=page.origin, exp_in=-3600, iat_in=-7200), "expired"),
        ("another rig", issuer.mint(aud="https://rig-9.wl.works"), "other_rig"),
    ]


@pytest.mark.parametrize("which", ["no token", "expired", "another rig", "signed out"])
@pytest.mark.parametrize("path", ["/commands", "/whoami"])
def test_a_refused_token_answers_401_with_its_reason_and_dispatches_nothing(tmp_path, which, path):
    dispatch = _Dispatch()
    hub = _hub()
    server, thread, port, page, issuer, context = _page_served(tmp_path, hub, dispatch=dispatch)
    try:
        if which == "signed out":
            token = issuer.mint(aud=page.origin)
            assert _from_page(port, context, page, "/signout", None, token)[0] == 200
            reason = "signed_out"
        else:
            (token, reason), = [(t, r) for label, t, r in _refusals(issuer, page) if label == which]
        status, answer = _from_page(port, context, page, path, {"kind": "pause"}, token)
    finally:
        _stop_page(server, thread, hub)
    assert status == 401
    assert (answer["status"], answer["reason"]) == ("refused", reason)
    assert answer["said"]
    assert dispatch.seen == []


@pytest.mark.parametrize("command", [
    {"kind": "enroll", "on": True}, {"kind": "assert_animal", "animal": "ab01"},
    {"kind": "end_assertion"}, {"kind": "edit_assignment", "animal": "ab01", "fields": {"trials": 9}},
    {"kind": "approve_assignment", "animal": "ab01", "acknowledged": []},
    {"kind": "acknowledge_restart"},
    {"kind": "lane", "animal": "ab01", "command": {"kind": "pause"}},
    {"kind": "reward"}, {"kind": "pause"}])
def test_a_signed_in_page_sends_a_kiosk_nothing(tmp_path, command):
    """**XC-666; the Task 18 review, M1**: the kiosk page greys its controls on a page signed in to
    wl.works, and the server holds to it: a signed-in POST of a kiosk's own command, or of any
    command while the frame is a kiosk's, is refused saying why, and nothing is dispatched. The
    box's own page sends them (`test_kiosk_page`)."""
    from test_web import _kiosk_frame
    from wl_xcon.serve import KIOSK_AT_THE_BOX

    dispatch = _Dispatch()
    hub = _hub()
    hub.offer(_kiosk_frame(tmp_path / "kiosk"))
    server, thread, port, page, issuer, context = _page_served(tmp_path, hub, dispatch=dispatch)
    try:
        status, answer = _from_page(port, context, page, "/commands", command,
                                    issuer.mint(aud=page.origin))
    finally:
        _stop_page(server, thread, hub)
    assert (status, answer["status"], answer["said"]) == (403, "refused", KIOSK_AT_THE_BOX)
    assert dispatch.seen == []


def test_a_signed_in_page_still_sends_a_rig_its_commands(tmp_path):
    """The refusal above is the kiosk's alone: with a rig's frame, a signed-in pause is dispatched."""
    dispatch = _Dispatch()
    hub = _hub()
    hub.offer(idle())
    server, thread, port, page, issuer, context = _page_served(tmp_path, hub, dispatch=dispatch)
    try:
        status, _answer = _from_page(port, context, page, "/commands", {"kind": "pause"},
                                     issuer.mint(aud=page.origin))
    finally:
        _stop_page(server, thread, hub)
    assert status == 200 and len(dispatch.seen) == 1


def test_a_wrong_host_and_an_unlisted_path_on_https_read_their_answers_with_a_body_sent(tmp_path):
    hub = _hub()
    server, thread, port, page, issuer, context = _page_served(tmp_path, hub)
    token = issuer.mint(aud=page.origin)
    body = b'{"kind": "pause"}' * 400
    sent = {"Origin": page.origin, "Content-Type": "application/json", "Authorization": _bearer(token)}
    try:
        foreign = _https(port, context, "POST", "/commands", {**sent, "Host": "rig-4.wl.works"}, body)
        unlisted = _https(port, context, "POST", "/commands?x=1", sent, body)
        after = _https(port, context, "GET", "/")[0]
    finally:
        _stop_page(server, thread, hub)
    assert (foreign[0], unlisted[0], after) == (421, 404, 200)


@pytest.mark.parametrize("how", ["no_keys", "clock", "not_accepted"])
def test_the_refusals_a_rig_without_keys_a_bad_clock_or_a_foreign_key_gives_are_401s(tmp_path, how):
    from _issuer import Issuer
    from wl_xcon import signin

    dispatch = _Dispatch()
    hub = _hub()
    if how == "no_keys":
        issuer = Issuer()
        issuer.down = True  # wl.works unreachable: the checker never loads
        server, thread, port, page, issuer, context = _page_served(tmp_path, hub, dispatch=dispatch, issuer=issuer)
        token = issuer.mint(aud="https://127.0.0.1:1")
        said = signin.NO_KEYS
    else:
        server, thread, port, page, issuer, context = _page_served(tmp_path, hub, dispatch=dispatch)
        if how == "clock":
            token, said = issuer.mint(aud=page.origin, iat_in=3600, exp_in=7200), signin.CLOCK
        else:
            token, said = Issuer().mint(aud=page.origin), signin.NOT_ACCEPTED
    try:
        status, answer = _from_page(port, context, page, "/commands", {"kind": "pause"}, token)
    finally:
        _stop_page(server, thread, hub)
    assert status == 401
    assert (answer["reason"], answer["said"]) == (how, said)
    assert dispatch.seen == []


def test_a_body_by_beside_a_good_token_is_refused_and_dispatches_nothing(tmp_path):
    """Review Focus 3: who sent a command from the page is the sign-in's, never its body's."""
    dispatch = _Dispatch()
    hub = _hub()
    server, thread, port, page, issuer, context = _page_served(tmp_path, hub, dispatch=dispatch)
    token = issuer.mint(aud=page.origin)
    try:
        status, answer = _from_page(port, context, page, "/commands", {"kind": "pause", "by": "jake"}, token)
    finally:
        _stop_page(server, thread, hub)
    assert status == 400
    assert answer["said"] == (
        "not sent: a command from a signed-in page takes no by; who sent it is the sign-in's"
    )
    assert dispatch.seen == []


def test_a_box_command_with_no_token_on_https_is_refused_and_dispatches_nothing(tmp_path):
    """Review Focus 3: the box's own form -- a typed `by`, no token -- is not accepted here."""
    dispatch = _Dispatch()
    hub = _hub()
    server, thread, port, page, _issuer, context = _page_served(tmp_path, hub, dispatch=dispatch)
    try:
        status, answer = _from_page(port, context, page, "/commands", {"kind": "pause", "by": "jake"})
    finally:
        _stop_page(server, thread, hub)
    assert (status, answer["reason"]) == (401, "no_token")
    assert dispatch.seen == []


@pytest.mark.parametrize("path", ["/commands", "/whoami", "/signout"])
@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": None},
        {"Content-Type": None},
        {"Content-Type": "text/plain"},
    ],
    ids=["foreign origin", "no origin", "no content type", "plain text"],
)
def test_a_write_not_from_the_rigs_page_is_refused_403_and_dispatches_nothing(tmp_path, path, headers):
    dispatch = _Dispatch()
    hub = _hub()
    server, thread, port, page, issuer, context = _page_served(tmp_path, hub, dispatch=dispatch)
    token = issuer.mint(aud=page.origin)
    try:
        status, answer = _from_page(port, context, page, path, {"kind": "pause"}, token, headers=headers)
        # The control: the same write from the page is accepted.
        accepted = _from_page(port, context, page, path, {"kind": "pause"}, token)[0]
    finally:
        _stop_page(server, thread, hub)
    assert (status, answer["status"]) == (403, "refused")
    assert accepted == 200
    assert len(dispatch.seen) == (1 if path == "/commands" else 0)


def test_whoami_names_the_member_and_an_expired_token_is_refused(tmp_path):
    hub = _hub()
    server, thread, port, page, issuer, context = _page_served(tmp_path, hub)
    good = issuer.mint(aud=page.origin)
    old = issuer.mint(aud=page.origin, exp_in=-3600, iat_in=-7200)
    try:
        status, answer = _from_page(port, context, page, "/whoami", None, good)
        expired = _from_page(port, context, page, "/whoami", None, old)
    finally:
        _stop_page(server, thread, hub)
    assert status == 200
    assert (answer["status"], answer["name"], answer["shown"]) == (
        "signed_in", "Jake Westerberg", "Jake Westerberg (wl.works)",
    )
    assert isinstance(answer["expires_at"], float) and answer["expires_at"] > time.time()
    assert expired[0] == 401 and expired[1]["reason"] == "expired"


@pytest.mark.parametrize("token_kind", ["good", "none", "junk"])
def test_signout_answers_200_whatever_the_token_and_then_the_token_is_signed_out(tmp_path, token_kind):
    hub = _hub()
    server, thread, port, page, issuer, context = _page_served(tmp_path, hub)
    good = issuer.mint(aud=page.origin)
    token = {"good": good, "none": None, "junk": "junk"}[token_kind]
    try:
        status, answer = _from_page(port, context, page, "/signout", None, token)
        after = _from_page(port, context, page, "/whoami", None, good)
    finally:
        _stop_page(server, thread, hub)
    assert (status, answer) == (200, {"status": "signed_out", "said": "signed out at this rig"})
    if token_kind == "good":
        assert after[0] == 401 and after[1]["reason"] == "signed_out"
    else:
        assert after[0] == 200, "a sign-out that names no good token signs nobody out"


def test_a_keep_alive_connection_stays_in_step_across_whoami_and_signout(tmp_path):
    hub = _hub()
    server, thread, port, page, issuer, context = _page_served(tmp_path, hub)
    token = issuer.mint(aud=page.origin)
    connection = http.client.HTTPSConnection("127.0.0.1", port, timeout=5, context=context)
    try:
        statuses = []
        for path in ("/whoami", "/whoami", "/signout", "/whoami"):
            body = b'{"padding": "' + b"x" * 50 + b'"}'
            connection.putrequest("POST", path, skip_host=True)
            for name, value in {
                "Host": f"127.0.0.1:{port}", "Origin": page.origin,
                "Content-Type": "application/json", "Authorization": _bearer(token),
            }.items():
                connection.putheader(name, value)
            connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body)
            response = connection.getresponse()
            statuses.append((response.status, json.loads(response.read()).get("reason")))
    finally:
        connection.close()
        _stop_page(server, thread, hub)
    # The `/whoami` after `/signout` reads its own request, not the sign-out's leftover body.
    assert statuses == [(200, None), (200, None), (200, None), (401, "signed_out")]


@contextmanager
def _remote_console(tmp_path, taskd):
    """A second `wlx serve` on `taskd`'s session -- a second console is ordinary: the REP
    socket answers each REQ peer in turn -- with an https listener and a fake wl.works
    behind its checker, as `_page_served` builds one. Yields `(port, context, page, issuer)`
    and closes the server, on failure too."""
    pytest.importorskip("jwt")
    from _issuer import ISSUER, Issuer
    from _tls import client_context, material
    from wl_xcon import signin
    from wl_xcon.serve import Remote, tls_context

    tls = material(tmp_path)
    port = int(free_endpoints(1)[0].rsplit(":", 1)[1])
    page = signin.parse_rig_page(f"rig-3=https://127.0.0.1:{port}/")
    issuer = Issuer()
    checker = signin.Checker(page=page, issuer=ISSUER, cache=tmp_path / "wl-works.json", fetch=issuer.fetch)
    checker.load()
    server = Server(
        sub=taskd.pub, req=taskd.rep, mark=taskd.mark, http=("127.0.0.1", 0), token=TOKEN,
        https=("127.0.0.1", port), tls=tls_context(tls["cert"], tls["key"]),
        remote=Remote(page, checker),
    )
    try:
        server.start()
        yield port, client_context(tls["ca"]), page, issuer
    finally:
        server.close()


def _every_by(folder):
    """Each `by` and `acknowledged_by` in a session folder's `*.jsonl` files, as
    `(file, key, value)`, the preflight rows' own `acknowledged_by` included."""
    found = []
    for path in sorted(folder.rglob("*.jsonl")):
        for line in path.read_text().splitlines():
            row = json.loads(line)
            for key in ("by", "acknowledged_by"):
                if key in row:
                    found.append((path.name, key, row[key]))
            for item in row.get("preflight") or ():
                if "acknowledged_by" in item:
                    found.append((path.name, "acknowledged_by", item["acknowledged_by"]))
    return found


def _null_rows(folder):
    """The `(file, kind or event)` of each row whose `by` or `acknowledged_by` is null, and
    `(file, "preflight item")` for each pre-flight item whose `acknowledged_by` is."""
    rows = set()
    for path in sorted(folder.rglob("*.jsonl")):
        for line in path.read_text().splitlines():
            row = json.loads(line)
            if any(key in row and row[key] is None for key in ("by", "acknowledged_by")):
                rows.add((path.name, row.get("kind") or row.get("event")))
            if any(item.get("acknowledged_by", 0) is None for item in row.get("preflight") or ()):
                rows.add((path.name, "preflight item"))
    return rows


def test_page_e2e_a_signed_in_member_runs_a_session_and_the_token_is_written_nowhere(
    tmp_path, monkeypatch, zmq_cleanup, capfd
):
    """Review Focus 4, the path proved: through the https page and a member's token, open a
    session, run, pause, change a setting, give a hand reward, mark with a note, schedule a
    stop, resume and end it. Every row the page's commands wrote names the member; no file in
    the session folder holds the token; and `wlx serve`'s stderr holds neither the token nor
    the code a return from wl.works carries."""
    from _issuer import ISSUER

    with _Taskd(tmp_path, monkeypatch, zmq_cleanup) as taskd:
        with _remote_console(tmp_path, taskd) as (port, context, page, issuer):
            token = issuer.mint(aud=page.origin, jti="jti-e2e")

            def post(body):
                __tracebackhide__ = True
                return _from_page(port, context, page, "/commands", body, token)

            # The page is loaded as wl.works returns to it, with its code in the query.
            assert _https(port, context, "GET", "/?code=THECODE&state=S")[0] == 200
            assert post(_open_body(departure=_typed()))[0] == 200
            taskd.seen(_between)
            assert post({"kind": "check", "task": TASK, "values": {}})[0] == 200
            taskd.seen(lambda f: _between(f) and f.preflight is not None)
            assert post(_start_body(trials=300))[0] == 200
            taskd.seen(lambda f: isinstance(f, Telemetry) and f.phase == "running" and f.trial_index >= 2)
            status, signal = post({"kind": "mark", "pressed_at": time.time()})
            assert (status, signal["status"]) == (200, "signaled")
            assert post({"kind": "pause"})[0] == 200
            taskd.seen(lambda f: isinstance(f, Telemetry) and f.paused_at is not None)
            assert post({"kind": "set", "name": "reward_correct", "value": 0.1})[0] == 200
            assert post({"kind": "reward"})[0] == 200
            assert post({"kind": "note", "mark": signal["mark"], "note": "sneeze"})[0] == 200
            assert post({"kind": "schedule", "trials": 2})[0] == 200
            taskd.seen(lambda f: isinstance(f, Telemetry) and f.scheduled_stop is not None)
            assert post({"kind": "resume"})[0] == 200
            taskd.seen(lambda f: _between(f) and f.run_index == 0)
            assert post(_end_body())[0] == 200
            taskd.seen(lambda f: isinstance(f, Idle))

    member = {"kind": "member", "name": "Jake Westerberg", "account": "user-1", "issuer": ISSUER, "token_id": "jti-e2e"}
    folder = taskd.folders[2] / "2027-01-14_01"
    found = _every_by(folder)
    named = [(name, key) for name, key, value in found if value == member]
    assert {name for name, _key in named} >= {"controls.jsonl", "runs.jsonl", "welfare_notes.jsonl"}
    assert ("runs.jsonl", "acknowledged_by") in named
    assert [item for item in found if item[2] not in (member, None)] == [], "every other by is nobody's"
    assert ("parameter_changes.jsonl", "by") in named
    # Only what the process writes itself, or what nobody acknowledged, is null (Ruling 4).
    assert _null_rows(folder) == {
        ("controls.jsonl", "mark"), ("welfare_notes.jsonl", "session opened"),
        ("welfare_notes.jsonl", "session ended"), ("runs.jsonl", "preflight item"),
    }
    controls = _record(taskd.folders[2], "controls.jsonl")
    assert {"reward", "mark", "pause", "note", "resume", "schedule"} <= {row["kind"] for row in controls}
    # A mark's stamp is `by: null` (its sender arrives with its note, Ruling 4); the rest are the member's.
    assert [row["kind"] for row in controls if row["by"] != member] == ["mark"]
    (departure,) = [row for row in _record(taskd.folders[2], "welfare_notes.jsonl") if row["kind"] == "departure"]
    assert departure["by"] == member
    for path in sorted(folder.rglob("*")):
        if path.is_file():
            text = path.read_text(errors="replace")
            holds_token, holds_code = token in text, "THECODE" in text
            assert not holds_token, f"{path.name} holds the token"
            assert not holds_code, f"{path.name} holds the code"
    logged = capfd.readouterr().err
    leaked = token in logged or "THECODE" in logged
    assert not leaked, "wlx serve's stderr holds the token or the code"


def test_page_e2e_a_stranded_session_resumed_from_the_page_is_the_members(
    tmp_path, monkeypatch, zmq_cleanup
):
    """b2b spec §8: a crash strands the session; a member's resume through the https page
    writes its `session resumed` row under the member's map."""
    from _issuer import ISSUER

    folders = _service_folders(tmp_path, EIGHT_HOURS, ("B", "testmonk"))
    with _Taskd(tmp_path, monkeypatch, zmq_cleanup, folders=folders) as first:
        first.post(_open_body())
        first.seen(_between)
        first.crash = True

    with _Taskd(tmp_path, monkeypatch, zmq_cleanup, folders=folders) as second:
        second.seen(lambda f: isinstance(f, Idle) and f.stranded)
        with _remote_console(tmp_path, second) as (port, context, page, issuer):
            token = issuer.mint(aud=page.origin, jti="jti-resume")
            status, _answer = _from_page(
                port, context, page, "/commands",
                {"kind": "resume_session", "session_id": "2027-01-14_01"}, token,
            )
            assert status == 200
            second.seen(lambda f: _between(f) and f.session_id == "2027-01-14_01")
            assert _from_page(port, context, page, "/commands", _end_body(), token)[0] == 200
            second.seen(lambda f: isinstance(f, Idle))

    member = {"kind": "member", "name": "Jake Westerberg", "account": "user-1", "issuer": ISSUER, "token_id": "jti-resume"}
    (resumed,) = [r for r in _record(folders[2], "welfare_notes.jsonl") if r["kind"] == "session resumed"]
    assert resumed["by"] == member
    leaked = token in (folders[2] / "2027-01-14_01" / "xcon" / "welfare_notes.jsonl").read_text()
    assert not leaked, "the record holds the token"


_SIX = (
    ("--https", "127.0.0.1:0"),
    ("--tls-cert", "cert.pem"),
    ("--tls-key", "key.pem"),
    ("--rig-page", "rig-3=https://rig-3.wl.works/"),
    ("--wl-works-issuer", "https://wl.works/api/auth"),
    ("--wl-works-cache", "wl-works.json"),
)


@pytest.fixture
def wl_works(monkeypatch):
    """A fake wl.works behind every `signin.Checker` that `wlx serve` builds: sim first, no
    network. The keys thread would otherwise ask the real one (b2b-ready §3.2)."""
    pytest.importorskip("jwt")
    from _issuer import Issuer
    from wl_xcon import signin

    issuer = Issuer()
    real = signin.Checker
    monkeypatch.setattr(signin, "Checker", lambda **kw: real(fetch=issuer.fetch, **kw))
    return issuer


def _six(tmp_path, override: dict | None = None):
    """The six flags, valid and served from loopback, with `override`'s values in their
    place (a `None` drops a flag), as `(extra, tls, port)`. The rig page names the https
    port, so its `Host` rule takes `127.0.0.1:PORT`."""
    from _tls import material

    tls = material(tmp_path)
    port = int(free_endpoints(1)[0].rsplit(":", 1)[1])
    values = {
        "--https": f"127.0.0.1:{port}",
        "--tls-cert": str(tls["cert"]),
        "--tls-key": str(tls["key"]),
        "--rig-page": f"rig-3=https://127.0.0.1:{port}/",
        "--wl-works-issuer": "https://wl.works/api/auth",
        "--wl-works-cache": str(tmp_path / "wl-works.json"),
        **(override or {}),
    }
    extra = tuple(part for flag, value in values.items() if value is not None for part in (flag, value))
    return extra, tls, port


def _served_run(tmp_path, monkeypatch, capsys, extra: tuple, during=None) -> SimpleNamespace:
    """`wlx serve` with `extra`, once serving, then interrupted. It records whether the rig
    PC's page answered and what it showed, what a lab-network write was told, the https
    page's state, and what the terminal said. `during(server)` runs while it serves."""
    seen = SimpleNamespace()
    pub, rep = free_endpoints(2)

    def interrupted(server: Server) -> None:
        seen.https_off = server.https_off
        seen.page_address = server.page_address
        port = server.address[1]
        seen.status, _headers, body = _request(port, "GET", "/")
        seen.box_page = html.unescape(body.decode("utf-8"))
        seen.lan_said = _post(port, {"kind": "stop"}, {"Origin": "http://evil.example"})[1]["said"]
        if during is not None:
            during(server)
        raise KeyboardInterrupt

    monkeypatch.setattr(serve, "_wait", interrupted)
    assert _main_uninterrupted(_serve_args(tmp_path, link=f"{pub},{rep}", extra=extra)) == 130
    seen.out = capsys.readouterr().out
    return seen


def _off(seen) -> None:
    """What every off reason shares (b2b-ready §3.1): the rig PC's page served and saying
    why, the terminal saying why, and a lab-network viewer told only the rig PC acts."""
    __tracebackhide__ = True
    assert seen.status == 200 and seen.page_address is None
    assert f"the rig's https page is off: {seen.https_off}" in seen.box_page
    assert f"wlx serve: the rig's https page is off: {seen.https_off}" in seen.out
    assert "controls work only from this box's own browser" in seen.out
    assert seen.lan_said == CONTROLS_AT_THE_BOX


@pytest.mark.parametrize("given", range(len(_SIX)))
def test_each_https_flag_alone_turns_the_https_page_off_naming_the_others(tmp_path, monkeypatch, capsys, given):
    flag, value = _SIX[given]
    seen = _served_run(tmp_path, monkeypatch, capsys, (flag, value))
    _off(seen)
    assert seen.https_off.startswith("it needs all six of --https")
    for other, _ in _SIX:
        assert (other in seen.https_off.split("missing")[1]) == (other != flag), (flag, other, seen.https_off)


def test_https_without_its_certificate_is_off_naming_the_missing_flag(tmp_path, monkeypatch, capsys):
    extra = tuple(part for flag, value in _SIX if flag != "--tls-cert" for part in (flag, value))
    seen = _served_run(tmp_path, monkeypatch, capsys, extra)
    _off(seen)
    assert seen.https_off.endswith("missing --tls-cert")


def test_a_rig_page_that_is_not_https_turns_the_https_page_off_with_its_own_sentence(tmp_path, monkeypatch, capsys):
    pytest.importorskip("jwt")
    from wl_xcon import signin

    with pytest.raises(ValueError) as why:
        signin.parse_rig_page("rig3=http://x/")
    extra = tuple(
        part for flag, value in _SIX for part in (flag, "rig3=http://x/" if flag == "--rig-page" else value)
    )
    seen = _served_run(tmp_path, monkeypatch, capsys, extra)
    _off(seen)
    assert seen.https_off == str(why.value)


@pytest.mark.parametrize(
    "issuer", ["https://wl.works/api/auth/", "http://wl.works/api/auth", "https://wl.works/api/auth?x=1"]
)
def test_an_issuer_discovery_could_never_name_turns_the_https_page_off(tmp_path, monkeypatch, capsys, issuer):
    pytest.importorskip("jwt")
    from wl_xcon import signin

    with pytest.raises(ValueError) as why:
        signin.parse_issuer(issuer)
    extra = tuple(
        part for flag, value in _SIX for part in (flag, issuer if flag == "--wl-works-issuer" else value)
    )
    seen = _served_run(tmp_path, monkeypatch, capsys, extra)
    _off(seen)
    assert seen.https_off == str(why.value)


def test_a_tls_key_that_is_not_a_key_is_off_without_its_contents_or_path(tmp_path, monkeypatch, capsys):
    pytest.importorskip("jwt")
    junk = tmp_path / "not-a-key-SECRETNAME.pem"
    junk.write_text("SECRETCONTENTS\n", encoding="utf-8")
    extra, _tls, _port = _six(tmp_path, {"--tls-key": str(junk)})
    seen = _served_run(tmp_path, monkeypatch, capsys, extra)
    _off(seen)
    assert "--tls-key" in seen.https_off
    for told in (seen.https_off, seen.box_page, seen.out):
        assert "SECRETCONTENTS" not in told and "SECRETNAME" not in told and str(tmp_path) not in told


def test_a_bad_https_value_names_https_and_a_busy_https_port_names_its_own_address(
    tmp_path, monkeypatch, capsys, wl_works
):
    pytest.importorskip("jwt")
    extra, _tls, _port = _six(tmp_path, {"--https": "not-an-address"})
    seen = _served_run(tmp_path, monkeypatch, capsys, extra)
    _off(seen)
    assert seen.https_off.startswith("--https expects HOST:PORT") and "--http expects" not in seen.https_off
    assert "127.0.0.1:8080" not in seen.https_off

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        extra, _tls, _port = _six(tmp_path, {"--https": f"127.0.0.1:{port}"})
        seen = _served_run(tmp_path, monkeypatch, capsys, extra)
    _off(seen)
    assert seen.https_off.startswith(f"cannot serve https on 127.0.0.1:{port}:")
    assert wl_works.fetched == []  # no https page, so nothing asks wl.works


@pytest.mark.parametrize("which", ["missing", "no_crypto"])
def test_https_without_pyjwt_or_its_cryptography_is_off_with_the_extra_named(tmp_path, monkeypatch, capsys, which):
    pytest.importorskip("jwt")
    import jwt

    if which == "missing":
        monkeypatch.setitem(sys.modules, "jwt", None)
    else:
        monkeypatch.setattr(jwt.algorithms, "has_crypto", False)
    extra = tuple(part for flag, value in _SIX for part in (flag, value))
    seen = _served_run(tmp_path, monkeypatch, capsys, extra)
    _off(seen)
    assert "needs the signin extra" in seen.https_off


def test_a_failed_https_bind_leaves_the_rig_pc_page_serving(tmp_path):
    pytest.importorskip("jwt")
    from _issuer import ISSUER, Issuer
    from _tls import material
    from wl_xcon import signin
    from wl_xcon.serve import Remote, tls_context

    tls = material(tmp_path)
    page = signin.parse_rig_page("rig-3=https://rig-3.wl.works/")
    checker = signin.Checker(page=page, issuer=ISSUER, cache=tmp_path / "c.json", fetch=Issuer().fetch)
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        pub, rep = free_endpoints(2)
        server = Server(
            sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN,
            https=busy.getsockname()[:2], tls=tls_context(tls["cert"], tls["key"]),
            remote=Remote(page, checker),
        )
        server.start()
        try:
            assert server.https_off.startswith("cannot serve https on 127.0.0.1:")
            assert server.page_address is None
            assert _request(server.address[1], "GET", "/")[0] == 200
        finally:
            server.close()


def test_a_failed_http_bind_is_refused_and_leaves_no_listener_behind(tmp_path):
    """The rig PC page's own bind still refuses (b2b-ready §3.1), and being first it leaves
    nothing bound: the https port is free for the next start."""
    pytest.importorskip("jwt")
    from _issuer import ISSUER, Issuer
    from _tls import material
    from wl_xcon import signin
    from wl_xcon.serve import Remote, tls_context

    tls = material(tmp_path)
    page = signin.parse_rig_page("rig-3=https://rig-3.wl.works/")
    checker = signin.Checker(page=page, issuer=ISSUER, cache=tmp_path / "c.json", fetch=Issuer().fetch)
    https_port = int(free_endpoints(1)[0].rsplit(":", 1)[1])
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        pub, rep = free_endpoints(2)
        with pytest.raises(OSError):
            Server(
                sub=pub, req=rep, http=busy.getsockname()[:2], token=TOKEN,
                https=("127.0.0.1", https_port), tls=tls_context(tls["cert"], tls["key"]),
                remote=Remote(page, checker),
            )
    with socket.socket() as again:
        again.bind(("127.0.0.1", https_port))


def test_an_https_address_that_is_the_http_port_turns_only_the_https_page_off(tmp_path):
    """The https flags are never a refusal (b2b-ready §3.1): an https address that takes
    the rig PC page's port leaves the page serving and says the https listener failed."""
    pytest.importorskip("jwt")
    from _issuer import ISSUER, Issuer
    from _tls import material
    from wl_xcon import signin
    from wl_xcon.serve import Remote, tls_context

    tls = material(tmp_path)
    page = signin.parse_rig_page("rig-3=https://rig-3.wl.works/")
    checker = signin.Checker(page=page, issuer=ISSUER, cache=tmp_path / "c.json", fetch=Issuer().fetch)
    port = int(free_endpoints(1)[0].rsplit(":", 1)[1])
    pub, rep = free_endpoints(2)
    server = Server(
        sub=pub, req=rep, http=("127.0.0.1", port), token=TOKEN,
        https=("127.0.0.1", port), tls=tls_context(tls["cert"], tls["key"]),
        remote=Remote(page, checker),
    )
    server.start()
    try:
        assert server.https_off.startswith(f"cannot serve https on 127.0.0.1:{port}:")
        assert server.page_address is None
        assert _request(port, "GET", "/")[0] == 200
        assert _post(port, {"kind": "stop"}, {"Origin": "http://evil.example"})[1]["said"] == CONTROLS_AT_THE_BOX
    finally:
        server.close()


def test_wl_works_is_asked_only_once_both_pages_are_served(tmp_path, monkeypatch, capsys):
    """b2b-ready §3.2 (XC-226): binding never waits on wl.works. While its first answer is
    held, the rig PC's page answers and the https page is served in its keys-unavailable
    mode; once wl.works answers, the https page offers the sign-in."""
    pytest.importorskip("jwt")
    from _issuer import Issuer
    from _tls import client_context
    from wl_xcon import signin

    issuer = Issuer()
    asked = threading.Event()
    answer = threading.Event()

    def held(url):
        asked.set()
        answer.wait(timeout=20.0)  # bounded: a failing test must not hang
        return issuer.fetch(url)

    real = signin.Checker
    monkeypatch.setattr(signin, "Checker", lambda **kw: real(fetch=held, **kw))
    extra, tls, port = _six(tmp_path)
    pages: list[str] = []

    def during(server) -> None:
        context = client_context(tls["ca"])
        assert asked.wait(5.0)  # the keys thread has asked wl.works, which has not answered
        pages.append(html.unescape(_https(port, context, "GET", "/")[2].decode("utf-8")))
        answer.set()
        end = time.monotonic() + 5.0
        while time.monotonic() < end:
            page = html.unescape(_https(port, context, "GET", "/")[2].decode("utf-8"))
            if 'id="signin"' in page:
                pages.append(page)
                return
            time.sleep(0.05)

    seen = _served_run(tmp_path, monkeypatch, capsys, extra, during)
    assert seen.status == 200 and seen.https_off is None and seen.page_address == ("127.0.0.1", port)
    assert signin.NO_KEYS in pages[0] and 'id="signin"' not in pages[0]
    assert len(pages) == 2, "the https page never offered the sign-in once wl.works answered"
    assert "wlx serve: sign-in keys from wl.works (1)" in seen.out
    assert "controls work from this box's own browser" in seen.out


def test_an_issuer_mismatch_is_said_on_the_https_page_and_in_each_refusal(tmp_path):
    """XC-232, the page's half: the https page and a network refusal give `OTHER_ISSUER`."""
    pytest.importorskip("jwt")
    from _issuer import Issuer
    from wl_xcon import signin

    other = Issuer(issuer="https://wl.works")
    answering = SimpleNamespace(fetch=lambda url: other.discovery() if "openid" in url else other.jwks())
    hub = _hub()
    server, thread, port, page, _issuer, context = _page_served(tmp_path, hub, issuer=answering)
    try:
        shown = html.unescape(_https(port, context, "GET", "/")[2].decode("utf-8"))
        status, _headers, body = _https(
            port, context, "POST", "/commands",
            {"Content-Type": "application/json", "Origin": page.origin,
             "Authorization": "Bearer " + other.mint()},
            b'{"kind": "pause"}',
        )
    finally:
        _stop_page(server, thread, hub)
    assert signin.OTHER_ISSUER in shown and signin.NO_KEYS not in shown
    answer = json.loads(body)
    assert status == 401 and (answer["reason"], answer["said"]) == ("no_keys", signin.OTHER_ISSUER)


@pytest.mark.parametrize("size", [2, 10_000, 60_000])
def test_a_large_post_to_the_https_listener_still_reads_its_refusal(tmp_path, size):
    hub = _hub()
    server, thread, port, page, _issuer, context = _page_served(tmp_path, hub)
    try:
        status, _headers, body = _https(
            port, context, "POST", "/commands",
            {"Content-Type": "application/json", "Origin": page.origin}, b"x" * size,
        )
        foreign = _https(
            port, context, "POST", "/commands",
            {"Content-Type": "application/json", "Origin": "https://evil.example"}, b"x" * size,
        )
    finally:
        _stop_page(server, thread, hub)
    assert status == 401 and "sign in with wl.works" in json.loads(body)["said"]
    assert foreign[0] == 403 and "from this rig's page" in json.loads(foreign[2])["said"]


def test_a_junk_record_or_a_reset_after_the_handshake_prints_nothing(tmp_path, capsys):
    hub = _hub()
    server, thread, port, _page, _issuer, context = _page_served(tmp_path, hub)
    try:
        for junk in (True, False):
            with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
                with context.wrap_socket(raw, server_hostname="127.0.0.1") as tls:
                    if junk:
                        raw_socket = socket.socket(fileno=os.dup(tls.fileno()))
                        raw_socket.sendall(b"\x17\x03\x03\x00\x05junk!")  # not a valid record
                        raw_socket.detach()
                    else:
                        tls.sendall(b"GET / HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n" % port)
                        tls.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
            time.sleep(0.3)
        assert _https(port, context, "GET", "/")[0] == 200
    finally:
        _stop_page(server, thread, hub)
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize("given", [("https",), ("tls",), ("remote",), ("https", "tls"), ("tls", "remote")])
def test_server_takes_https_tls_and_remote_together_or_not_at_all(given):
    pub, rep = free_endpoints(2)
    parts = {"https": ("127.0.0.1", 0), "tls": object(), "remote": object()}
    with pytest.raises(ValueError, match="go together"):
        Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN, **{k: parts[k] for k in given})


def test_page_address_is_the_https_listeners_bound_address_and_none_without_one(tmp_path, server_cleanup):
    pytest.importorskip("jwt")
    from _issuer import ISSUER, Issuer
    from _tls import material
    from wl_xcon import signin
    from wl_xcon.serve import Remote, tls_context

    pub, rep = free_endpoints(2)
    plain = server_cleanup(Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN))
    assert plain.page_address is None

    tls = material(tmp_path)
    port = int(free_endpoints(1)[0].rsplit(":", 1)[1])
    page = signin.parse_rig_page(f"rig-3=https://127.0.0.1:{port}/")
    checker = signin.Checker(page=page, issuer=ISSUER, cache=tmp_path / "c.json", fetch=Issuer().fetch)
    pub, rep = free_endpoints(2)
    secure = server_cleanup(Server(
        sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN,
        https=("127.0.0.1", port), tls=tls_context(tls["cert"], tls["key"]),
        remote=Remote(page, checker),
    ))
    assert secure.page_address == ("127.0.0.1", port)
    assert secure.page_address != secure.address


def test_tls_context_pins_tls_1_2_and_refuses_a_passphrase_key_without_prompting(tmp_path, monkeypatch):
    pytest.importorskip("jwt")
    import ssl

    from cryptography.hazmat.primitives import serialization
    from _tls import material
    from wl_xcon.serve import tls_context

    tls = material(tmp_path)
    assert tls_context(tls["cert"], tls["key"]).minimum_version == ssl.TLSVersion.TLSv1_2
    # The context is given a passphrase callback that refuses, so OpenSSL never prompts.
    seen: dict = {}

    original = ssl.SSLContext.load_cert_chain

    def spy(self, certfile, keyfile=None, password=None):
        seen["password"] = password
        return original(self, certfile, keyfile, password)

    monkeypatch.setattr(ssl.SSLContext, "load_cert_chain", spy)
    tls_context(tls["cert"], tls["key"])
    with pytest.raises(ssl.SSLError):
        seen["password"]()
    monkeypatch.undo()
    key = serialization.load_pem_private_key(tls["key"].read_bytes(), password=None)
    locked = tmp_path / "locked.pem"
    locked.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(b"hunter2"),
        )
    )
    with pytest.raises(SystemExit) as refused:
        tls_context(tls["cert"], locked)
    assert "no passphrase" in str(refused.value) and "hunter2" not in str(refused.value)


def test_an_import_failure_that_is_not_pyjwt_is_not_reported_as_the_missing_extra(tmp_path, monkeypatch, capsys):
    # A broken install is never called "not installed" (b2b slice 2), and since b2b-ready's
    # final review (I2) it no longer stops `wlx serve` either: the https page is off, naming
    # the error's type and module.
    pytest.importorskip("jwt")

    class Broken:
        """A finder that makes `import jwt` fail the way a broken dependency would."""

        @staticmethod
        def find_spec(name, path=None, target=None):
            if name == "jwt":
                raise ImportError("a dependency of jwt is broken", name="something_else")
            return None

    monkeypatch.delitem(sys.modules, "jwt")
    monkeypatch.setattr(sys, "meta_path", [Broken, *sys.meta_path])
    extra = tuple(part for flag, value in _SIX for part in (flag, value))
    seen = _served_run(tmp_path, monkeypatch, capsys, extra)
    _off(seen)
    assert seen.https_off == "the signin extra is installed but could not be loaded (ImportError from something_else)"
    assert "not installed" not in seen.https_off


def test_a_body_over_the_drain_limit_changes_nothing_and_the_listener_goes_on_serving(tmp_path):
    """Past `REFUSAL_DRAIN_LIMIT` the request is answered and closed unread, so the client
    may see a reset in place of the 403 or partway through its body (the rig's https page
    never sends such a body; only a misbehaving client does). What must hold: nothing was
    dispatched, and the next request on a fresh connection is answered."""
    seen: list = []
    hub = _hub()
    server, thread, port, _page, _issuer, context = _page_served(
        tmp_path, hub, dispatch=lambda request: seen.append(request) or (200, {})
    )
    try:
        try:
            status = _https(
                port, context, "POST", "/commands", {"Content-Type": "application/json"},
                b"x" * (serve.REFUSAL_DRAIN_LIMIT * 4),
            )[0]
        except (OSError, http.client.IncompleteRead):
            status = None  # a reset in place of the answer, or partway through it, is allowed
        assert status in (None, 403)
        assert seen == []
        assert _https(port, context, "GET", "/")[0] == 200
    finally:
        _stop_page(server, thread, hub)


def test_a_write_the_box_refuses_names_the_https_page_only_when_there_is_one():
    from wl_xcon.web import CONTROLS_ELSEWHERE

    answers = []
    for https_page in (False, True):
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(
                _hub(), token=TOKEN, stale_after_s=30.0, dispatch=_Dispatch(),
                https_page=https_page,
            ),
        )
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            answers.append(
                _post(port, {"kind": "stop"}, {"Origin": "http://evil.example"})[1]["said"]
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    assert answers == [CONTROLS_AT_THE_BOX, CONTROLS_ELSEWHERE]


# --- a handler that raises answers JSON 500 and says nothing of why (XC-042) ---------------------

_SECRET = "secret-path /etc/rig.key and a traceback"


def _assert_a_bare_500(raw_status, body):
    assert raw_status == 500
    assert json.loads(body) == {"error": "internal server error"}
    assert _SECRET.encode() not in body and b"Traceback" not in body


def test_a_dispatch_that_raises_answers_a_json_500_without_its_text(capfd):
    def dispatch(request):
        raise RuntimeError(_SECRET)

    with _served(_hub(), dispatch=dispatch) as port:
        raw = _post_raw(port, {"kind": "pause", "by": "jake"})

    _assert_a_bare_500(*raw)
    # Said where the server logs, not to the client.
    assert "RuntimeError" in capfd.readouterr().err


def _post_raw(port: int, body):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=POST_ANSWER_S)
    try:
        connection.request("POST", "/commands", json.dumps(body).encode(), {
            "Host": f"127.0.0.1:{port}", "Origin": f"http://127.0.0.1:{port}",
            "Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "TRACE"])
def test_every_handler_goes_through_the_same_500_backstop(monkeypatch, method):
    """Each verb's handler, the refused ones among them, answers a JSON 500 when it raises: the
    `Host` check they all begin with is made to raise."""
    def explode(header):
        raise RuntimeError(_SECRET)

    monkeypatch.setattr(serve, "host_name", explode)
    with _served(_hub()) as port:
        status, _, body = _request(port, method, "/health")

    _assert_a_bare_500(status, body)


def test_the_server_keeps_answering_after_a_handler_raised(monkeypatch):
    real = serve.host_name
    calls = []

    def once(header):
        calls.append(header)
        if len(calls) == 1:
            raise RuntimeError(_SECRET)
        return real(header)

    monkeypatch.setattr(serve, "host_name", once)
    with _served(_hub()) as port:
        assert _request(port, "GET", "/nope")[0] == 500
        assert _request(port, "GET", "/nope")[0] == 404


def test_a_handler_that_raised_after_it_began_its_answer_is_closed_not_answered_twice(
    monkeypatch, capfd,
):
    """The stream has sent its 200 and headers when building a frame raises: one status line,
    no 500 behind it, and the connection closed (the read to EOF returns)."""
    def explode(*args, **kwargs):
        raise RuntimeError(_SECRET)

    monkeypatch.setattr(serve._web, "fragments", explode)
    with _served(_hub()) as port:
        raw = _raw(port, b"GET /events HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")

    assert raw.startswith(b"HTTP/1.0 200")
    assert raw.count(b"HTTP/1.") == 1 and b"500" not in raw.split(b"\r\n\r\n")[0]
    assert _SECRET.encode() not in raw
    assert "RuntimeError" in capfd.readouterr().err


@pytest.mark.parametrize("gone", [BrokenPipeError, ConnectionResetError, ssl.SSLEOFError])
def test_a_client_that_left_is_not_logged_as_a_server_fault_nor_answered(monkeypatch, capfd, gone):
    """XC-042's backstop leaves what the https listener's `finish_request` drops, and what the
    standard library already handled, as they were: no 500 attempt and no 'raised' line."""
    def leave(header):
        raise gone("the client left")

    monkeypatch.setattr(serve, "host_name", leave)
    with _served(_hub()) as port:
        with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
            _request(port, "GET", "/health")

    assert " raised " not in capfd.readouterr().err


# --- a refusal reaches a client that sent its whole body (XC-120) --------------------------------


def _post_whole_body(port: int, size: int, headers: dict, *, declare: int | None = None) -> tuple:
    """`POST /commands` over a bare socket: `size` bytes of body sent in full (`declare`,
    when given, is the length the headers claim instead), then everything the server says.
    Returns the status, the headers and the JSON body, or raises `ConnectionResetError`
    where the client was given a reset in place of the answer."""
    head = [f"POST /commands HTTP/1.1", f"Host: 127.0.0.1:{port}"]
    head += [f"{name}: {value}" for name, value in headers.items()]
    head.append(f"Content-Length: {size if declare is None else declare}")
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        sock.sendall(("\r\n".join(head) + "\r\n\r\n").encode("ascii") + b"x" * size)
        chunks = []
        while chunk := sock.recv(65536):
            chunks.append(chunk)
    raw = b"".join(chunks)
    top, _, body = raw.partition(b"\r\n\r\n")
    lines = top.decode("iso-8859-1").split("\r\n")
    got = dict(line.split(": ", 1) for line in lines[1:])
    return int(lines[0].split()[1]), got, json.loads(body)


@pytest.mark.parametrize(
    "size, origin, status",
    [
        (60000, "http://evil.example", 403),  # not from this page: refused before the body
        (60000, None, 413),  # from the page, a body over BODY_LIMIT
        (serve.BODY_LIMIT + 1, None, 413),
    ],
)
def test_a_refusal_on_the_plain_listener_reaches_a_client_that_sent_its_body(size, origin, status):
    with _served(_hub(), dispatch=_Dispatch()) as port:
        headers = {
            "Origin": origin or f"http://127.0.0.1:{port}",
            "Content-Type": "application/json",
        }
        for _ in range(5):  # a reset is a race; five tries make a pass mean something
            got_status, _headers, body = _post_whole_body(port, size, headers)
            assert got_status == status
            assert body["status"] == "refused"


def test_a_token_over_plain_http_is_refused_with_the_body_read_too():
    with _served(_hub(), dispatch=_Dispatch()) as port:
        headers = {
            "Origin": f"http://127.0.0.1:{port}",
            "Content-Type": "application/json",
            "Authorization": "Bearer something",
        }
        for _ in range(5):
            status, _headers, body = _post_whole_body(port, 60000, headers)
            assert (status, body["said"]) == (403, serve.TOKEN_OVER_HTTP)


def test_a_body_declared_over_the_drain_limit_is_answered_and_the_connection_closed():
    """The server reads no more than `REFUSAL_DRAIN_LIMIT` of what was declared, so the
    client is told the connection ends (`Connection: close`) rather than left to a reset."""
    with _served(_hub(), dispatch=_Dispatch()) as port:
        headers = {"Origin": "http://evil.example", "Content-Type": "application/json"}
        status, got, body = _post_whole_body(
            port, serve.REFUSAL_DRAIN_LIMIT, headers, declare=serve.REFUSAL_DRAIN_LIMIT * 4
        )
        assert status == 403 and body["status"] == "refused"
        assert got.get("Connection", "").lower() == "close"


# --- a 405 names what is allowed, a 401 the scheme, and HEAD gets no body (XC-044) ---------------


@pytest.mark.parametrize(
    "method, path, allow",
    [
        ("GET", "/commands", "POST"),
        ("POST", "/", "GET"),
        ("POST", "/events", "GET"),
        ("PUT", "/health", "GET"),
        ("DELETE", "/", "GET"),
        ("OPTIONS", "/commands", "POST"),
        ("HEAD", "/", "GET"),
        ("HEAD", "/commands", "POST"),
        ("GET", "/gaze", "POST"),  # demo mode §4.5: a pointer report is posted, never read
        ("OPTIONS", "/gaze", "POST"),
        ("BREW", "/events", "GET"),  # an unknown method, the stdlib's 501 turned into a 405
        ("POST", f"/fonts/{FONTS[0].file}", "GET"),
    ],
)
def test_a_405_names_the_methods_the_path_allows(method, path, allow):
    with _served(_hub()) as port:
        status, headers, _body = _request(port, method, path)
    assert status == 405
    assert headers["Allow"] == allow


def test_a_404_names_no_allow():
    with _served(_hub()) as port:
        status, headers, _body = _request(port, "GET", "/nowhere")
    assert status == 404
    assert "Allow" not in headers


def test_a_401_names_the_bearer_scheme():
    with _served(_hub()) as port:
        for credentials in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": f"Basic {TOKEN}"}):
            status, headers, _body = _request(port, "GET", "/health", credentials)
            assert status == 401
            assert headers["WWW-Authenticate"] == "Bearer"
        status, headers, _body = _request(port, "GET", "/health", {"Authorization": f"Bearer {TOKEN}"})
    assert status == 200
    assert "WWW-Authenticate" not in headers


def test_a_401_on_the_https_page_names_the_bearer_scheme_too(tmp_path):
    hub = _hub()
    server, thread, port, page, _issuer, context = _page_served(tmp_path, hub)
    try:
        status, headers, _body = _https(
            port, context, "POST", "/whoami", {"Origin": page.origin, "Content-Type": "application/json"}, b"{}"
        )
    finally:
        _stop_page(server, thread, hub)
    assert status == 401
    assert headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize("path", ["/", "/events", "/commands", "/health", "/nowhere"])
def test_head_is_answered_with_headers_and_no_body(path):
    """Whatever status it gets, a `HEAD` response ends with its blank line (RFC 9110 §9.3.2)."""
    with _served(_hub()) as port:
        raw = _raw(port, f"HEAD {path} HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode("ascii"))
    head, separator, body = raw.partition(b"\r\n\r\n")
    assert separator and body == b""
    assert head.startswith(b"HTTP/1.0 404" if path == "/nowhere" else b"HTTP/1.0 405")
    assert b"Content-Length" in head


# --- the number of open /events streams is capped (XC-043) ---------------------------------------


def _open_stream(port: int):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("GET", "/events")
    return connection, connection.getresponse()


def test_a_stream_past_the_cap_is_refused_in_json_and_a_closed_one_frees_its_slot():
    hub = _hub()
    with _served(hub, keepalive_s=0.05, max_streams=2) as port:
        first, first_response = _open_stream(port)
        second, second_response = _open_stream(port)
        try:
            assert (first_response.status, second_response.status) == (200, 200)
            next(_events(first_response))
            next(_events(second_response))
            assert hub.viewers() == (2, 0)

            refused, refused_response = _open_stream(port)
            try:
                # The status first and alone: a stream that was let in never ends, so
                # its body is not read.
                assert refused_response.status == 503
                assert refused_response.getheader("Content-Type") == "application/json"
                assert json.loads(refused_response.read())["error"] == "too many streams open"
            finally:
                refused_response.close()
                refused.close()
            assert hub.viewers() == (2, 0)  # the refused one took no slot

            first_response.close()
            first.close()
            for _ in range(250):  # the closed stream is found at the next keepalive write
                if hub.viewers() == (1, 0):
                    break
                time.sleep(0.02)
            assert hub.viewers() == (1, 0)

            third, third_response = _open_stream(port)
            try:
                assert third_response.status == 200
                assert next(_events(third_response))
            finally:
                third_response.close()
                third.close()
        finally:
            second_response.close()
            second.close()


def test_the_cap_does_not_touch_other_requests():
    hub = _hub()
    with _served(hub, max_streams=1) as port:
        held, response = _open_stream(port)
        try:
            assert response.status == 200
            assert _request(port, "GET", "/")[0] == 200
            assert _request(port, "GET", "/health", {"Authorization": f"Bearer {TOKEN}"})[0] == 200
        finally:
            response.close()
            held.close()



# --- a refusal is sent even when the body never finishes (review 1, finding 1) -------------------


def _refused_unfinished(port: int, send, *, extra: tuple = (), declare: int = 60000):
    """Declare a body to a request that will be refused, let `send(sock)` deliver what it
    will, then read until the server closes. Returns the status, headers, JSON body and the
    seconds the whole took."""
    head = [
        "POST /commands HTTP/1.1",
        f"Host: 127.0.0.1:{port}",
        "Origin: http://evil.example",
        "Content-Type: application/json",
        *extra,
    ]
    if declare:
        head.append(f"Content-Length: {declare}")
    started = time.monotonic()
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        sock.sendall(("\r\n".join(head) + "\r\n\r\n").encode("ascii"))
        sender = threading.Thread(target=send, args=(sock,), daemon=True)
        sender.start()
        chunks = []
        while chunk := sock.recv(65536):
            chunks.append(chunk)
    took = time.monotonic() - started
    top, _, body = b"".join(chunks).partition(b"\r\n\r\n")
    lines = top.decode("iso-8859-1").split("\r\n")
    got = dict(line.split(": ", 1) for line in lines[1:])
    return int(lines[0].split()[1]), got, json.loads(body), took


def test_a_client_that_stalls_mid_body_still_gets_its_refusal_and_the_connection_closes(monkeypatch):
    monkeypatch.setattr(serve, "REQUEST_TIMEOUT_S", 1.0)
    monkeypatch.setattr(serve, "REFUSAL_DRAIN_S", 0.4)
    with _served(_hub(), dispatch=_Dispatch()) as port:
        status, got, body, took = _refused_unfinished(port, lambda sock: sock.sendall(b"x" * 10))
        # Another client was answered the whole time: the stall costs only its own thread.
        assert _request(port, "GET", "/")[0] == 200
    assert (status, body["status"]) == (403, "refused")
    assert got.get("Connection", "").lower() == "close"
    assert took < 3.0


def test_a_client_dripping_its_body_is_cut_off_at_the_deadline_with_its_refusal(monkeypatch):
    monkeypatch.setattr(serve, "REQUEST_TIMEOUT_S", 2.0)  # each drip lands inside this
    monkeypatch.setattr(serve, "REFUSAL_DRAIN_S", 0.5)

    def drip(sock):
        for _ in range(40):
            try:
                sock.sendall(b"x")
            except OSError:
                return
            time.sleep(0.15)

    with _served(_hub(), dispatch=_Dispatch()) as port:
        status, got, body, took = _refused_unfinished(port, drip)
    assert (status, body["status"]) == (403, "refused")
    assert got.get("Connection", "").lower() == "close"
    assert took < 3.0  # 40 drips would take 6 s; the deadline cut it at about 0.5


def test_a_refused_chunked_post_closes_the_connection():
    with _served(_hub(), dispatch=_Dispatch()) as port:
        status, got, body, _took = _refused_unfinished(
            port,
            # No chunks are sent: a client sending past the close may see a reset (the
            # documented residual), and this asks only that the server says it closes.
            lambda sock: None,
            extra=("Transfer-Encoding: chunked",),
            declare=0,
        )
    assert (status, body["status"]) == (403, "refused")
    assert got.get("Connection", "").lower() == "close"


# --- /health says how many streams are open, so a full cap can be seen (review 1, finding 2) -----


def test_health_reports_the_streams_open_against_the_cap():
    hub = _hub()
    with _served(hub, max_streams=3) as port:
        before = {r["key"]: r for r in _health_body(port)["readings"]}["streams"]
        held, response = _open_stream(port)
        try:
            next(_events(response))
            after = {r["key"]: r for r in _health_body(port)["readings"]}["streams"]
        finally:
            response.close()
            held.close()
    assert before["value"] == "0 open of at most 3"
    assert after["value"] == "1 open of at most 3"
    assert after["featured"] is False


# --- a stream's slot is freed however its stream ends (review 1, finding 5) ----------------------


def _until_viewers(hub: Hub, expected: tuple) -> bool:
    for _ in range(250):
        if hub.viewers() == expected:
            return True
        time.sleep(0.02)
    return False


class _RaisingTakeHub(Hub):
    """A hub whose `take` fails with something that is not an `OSError`."""

    def __init__(self) -> None:
        super().__init__(steady=_Clock(0.0), endpoint=ENDPOINT)

    def take(self, subscriber, timeout):
        raise RuntimeError("the stream loop failed")


def test_a_stream_that_fails_with_a_non_os_error_frees_its_slot():
    hub = _RaisingTakeHub()
    with _served(hub, max_streams=1) as port:
        for _ in range(2):  # the second gets in only if the first gave its slot back
            held, response = _open_stream(port)
            try:
                assert response.status == 200
            finally:
                response.close()
                held.close()
            assert _until_viewers(hub, (0, 0))


def test_closing_the_hub_ends_every_open_stream_and_leaves_no_slot_held():
    hub = _hub()
    with _served(hub, max_streams=2) as port:
        first, first_response = _open_stream(port)
        second, second_response = _open_stream(port)
        try:
            next(_events(first_response))
            next(_events(second_response))
            assert hub.viewers() == (2, 0)
            hub.close()
            assert _read_to_eof(first_response, within_s=5)
            assert _read_to_eof(second_response, within_s=5)
            assert _until_viewers(hub, (0, 0))
        finally:
            first_response.close()
            first.close()
            second_response.close()
            second.close()


# --- re-review 1: the drain's socket timeout is given back; the pane shows /health's readings ----


def test_the_socket_timeout_is_restored_after_a_refusals_drain(monkeypatch):
    """A keep-alive connection's next request gets `REQUEST_TIMEOUT_S`, not the little of
    the drain's deadline that was left when the body was read."""
    monkeypatch.setattr(serve, "REQUEST_TIMEOUT_S", 7.0)
    monkeypatch.setattr(serve, "REFUSAL_DRAIN_S", 2.0)
    seen: list = []
    real = serve.make_handler

    def recording(*args, **kwargs):
        handler = real(*args, **kwargs)
        original = handler._write

        def write(self, status, body, content_type, headers=(), cache="no-store"):
            seen.append(self.connection.gettimeout())
            return original(self, status, body, content_type, headers, cache)

        handler._write = write
        return handler

    # `_served` builds its handler from this module's own name for `make_handler`.
    monkeypatch.setattr(sys.modules[__name__], "make_handler", recording)
    with _served(_hub(), dispatch=_Dispatch()) as port:
        body = b"x" * 20
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall(
                (
                    f"POST /commands HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                    f"Origin: http://evil.example\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n"
                ).encode("ascii")
                + body
            )
            sock.recv(65536)
    assert seen == [7.0]


def _pane_rows(fragment: str) -> list[tuple[str, str]]:
    return [
        (html.unescape(label), html.unescape(value))
        for label, value in re.findall(
            r'<span class="l">(.*?)</span><span class="v">(.*?)</span>', fragment
        )
    ]


def test_the_wl_works_sees_pane_shows_the_readings_health_sends_streams_included():
    hub = _hub()
    hub.offer(frame(subject="Ziggy", session_kind="piloting"))
    with _served(hub, max_streams=3) as port:
        held, response = _open_stream(port)
        try:
            first = next(_events(response))
            sent = _health_body(port)["readings"]
        finally:
            response.close()
            held.close()
    pane = _pane_rows(first["frags"]["rt-health"])
    assert pane == [(r["label"], r["value"]) for r in sent]
    assert ("Streams", "1 open of at most 3") in pane
    # The rig readings build's contract rows (2026-11-21), as `/health` sends them.
    assert pane[:4] == [("Session", "2027-01-14_01"), ("ID", "ziggy"), ("Kind", "piloting"),
                        ("Task", "fixation_detection")]
    assert "Out of cage since" in [label for label, _ in pane]


# --- demo mode (Task 8): POST /gaze, steering, and a demo's screen on the stream (§4.4, §4.5) ---


def _report(page: str = "page-a", seq: int = 1, **over) -> dict:
    """A pointer report as a demo's page posts it (§3.8, §4.5): over the drawing, nothing held."""
    body = {
        "page": page, "seq": seq, "x": 1.5, "y": -2.25, "over": True, "b": False,
        "button": False, "held": 0, "presses": [0] * pointer.KEYS,
    }
    body.update(over)
    return body


def _release(page: str = "page-a") -> dict:
    return {"page": page, "release": True}


class _Steer:
    """What `Server.steer` would be, recording each report it is handed."""

    def __init__(self, answer=(200, {"status": "sent", "said": "sent: test"})):
        self.seen: list = []
        self.answer = answer

    def __call__(self, report):
        self.seen.append(report)
        return self.answer


def _demo_screen(number: int = 1, x: float = 0.0) -> Drawn:
    """A demo's screen as `pointer.Drawing` publishes one: a fixation disc at `x`, frame
    `number`, on the test rig's direct view, its stand-in housings and viewports."""
    from wl_xcon import screen
    from wl_xcon.photometry import Gray
    from wl_xcon.task import Disc, Stimulus, Trial

    shown = {"fix": Stimulus("fix", at=(x, 0.0), looks=Disc(size=0.5, color=Gray(40.0)))}
    return Drawn(
        schema=SCHEMA, phase="drawn", session_id="demo-20261114-101200", trial=0, frame=number,
        screen=screen.resolve(shown, {}, Trial(start="s", states=[]), DIRECT,
                              frame_period=1 / 240, frame=number, calibration=SRGB),
        windows=(), outlines=(), viewports=viewport.viewports(RIG, DIRECT),
        housings=DIRECT.housings, stand_in=True, mask_deg=None, keys=(),
    )


#: The writes the box's page refuses (spec §2; b2b spec §3), as the headers that make each.
_BOX_REFUSALS = {
    "box, a token over plain http": {"Authorization": "Bearer not-a-real-token"},
    "box, no origin": {"Origin": None},
    "box, cross-site": {"Origin": "http://evil.example"},
    "box, another port": {"Origin": "http://127.0.0.1:1"},
    "box, text/plain": {"Content-Type": "text/plain"},
    "box, no type": {"Content-Type": None},
    "box, a LAN name": {"Host": "rig3.lab"},
    "box, a LAN name beside an https page": {"Host": "rig3.lab"},
    "box, a peer that is not the box": None,  # its headers name the port: built in the test
}
#: The writes the https page refuses (b2b spec §3): not from the page, or no token it accepts.
_HTTPS_REFUSALS = (
    "a foreign origin", "no origin", "no content type", "plain text", "no token", "expired",
    "another rig", "signed out", "no keys", "a clock ahead", "a key wl.works never issued",
)


def _box_writes(case: str, dispatch, steer, monkeypatch) -> tuple:
    """`case`'s write to `/commands` and to `/gaze` from the box's page, what each reached,
    and the same two writes made as the page makes them, the control."""
    hosts = LOOPBACK_NAMES | {"rig3.lab"}
    https_page = case.endswith("https page")
    with _served(_hub(), hosts=hosts, dispatch=dispatch, steer=steer,
                 https_page=https_page) as port:
        with monkeypatch.context() as patched:
            headers = _BOX_REFUSALS[case]
            if headers is None:
                # As `test_a_write_from_a_peer_that_is_not_the_box_is_refused`: `localhost`
                # names loopback by its literal, so the peer check alone can refuse.
                patched.setattr(serve, "on_box", lambda host: False)
                headers = {"Host": f"localhost:{port}", "Origin": f"http://localhost:{port}"}
            refused = (
                _post(port, {"kind": "stop", "by": "jake"}, headers),
                _post(port, _report(), headers, path="/gaze"),
            )
        reached = (list(dispatch.seen), list(steer.seen))
        accepted = (
            _post(port, {"kind": "stop", "by": "jake"})[0],
            _post(port, _report(), path="/gaze")[0],
        )
    return refused, reached, accepted


def _https_writes(tmp_path, which: str, dispatch, steer) -> tuple:
    """`which`'s write to `/commands` and to `/gaze` from the https page, what each reached,
    and the two made with a good token, the control (none where the rig has no keys)."""
    from _issuer import Issuer

    issuer = None
    if which == "no keys":
        issuer = Issuer()
        issuer.down = True  # wl.works unreachable: the checker never loads
    hub = _hub()
    server, thread, port, page, issuer, context = _page_served(
        tmp_path, hub, dispatch=dispatch, issuer=issuer, steer=steer
    )
    try:
        good = issuer.mint(aud=page.origin)
        headers = {
            "a foreign origin": {"Origin": "https://evil.example"},
            "no origin": {"Origin": None},
            "no content type": {"Content-Type": None},
            "plain text": {"Content-Type": "text/plain"},
        }.get(which, {})
        token = {
            "no token": lambda: None,
            "expired": lambda: issuer.mint(aud=page.origin, exp_in=-3600, iat_in=-7200),
            "another rig": lambda: issuer.mint(aud="https://rig-9.wl.works"),
            "a clock ahead": lambda: issuer.mint(aud=page.origin, iat_in=3600, exp_in=7200),
            "a key wl.works never issued": lambda: Issuer().mint(aud=page.origin),
        }.get(which, lambda: good)()
        if which == "signed out":
            assert _from_page(port, context, page, "/signout", None, good)[0] == 200
        refused = (
            _from_page(port, context, page, "/commands", {"kind": "pause"}, token, headers=headers),
            _from_page(port, context, page, "/gaze", _report(), token, headers=headers),
        )
        reached = (list(dispatch.seen), list(steer.seen))
        accepted = None
        if which != "no keys":
            fresh = issuer.mint(aud=page.origin)
            accepted = (
                _from_page(port, context, page, "/commands", {"kind": "pause"}, fresh)[0],
                _from_page(port, context, page, "/gaze", _report(), fresh)[0],
            )
    finally:
        _stop_page(server, thread, hub)
    return refused, reached, accepted


@pytest.mark.parametrize("case", [*_BOX_REFUSALS, *(f"https, {which}" for which in _HTTPS_REFUSALS)])
def test_gaze_is_gated_exactly_as_commands_is(tmp_path, monkeypatch, case):
    """§4.5, §14 item 13: `POST /gaze` takes `_command`'s own write checks, factored out
    (`_writer`), never `may_write` alone, which is false on the https page. Each write
    `/commands` refuses -- a token over plain http and the box's four checks on its page; the
    page's `Origin` and `Content-Type`, then every token the rig refuses, on the https page --
    `/gaze` refuses with the same status and the same sentence, and neither route reaches the
    rig. The control: the same two writes made as the page makes them both go through."""
    dispatch, steer = _Dispatch(), _Steer()
    if case.startswith("box, "):
        refused, reached, accepted = _box_writes(case, dispatch, steer, monkeypatch)
    else:
        refused, reached, accepted = _https_writes(
            tmp_path, case.removeprefix("https, "), dispatch, steer
        )
    commands, gaze = refused

    assert commands[0] in (401, 403) and commands[1]["status"] == "refused", commands
    assert gaze == commands
    assert reached == ([], [])
    if accepted is not None:
        assert accepted == (200, 200)
        assert (len(dispatch.seen), len(steer.seen)) == (1, 1)
        assert isinstance(steer.seen[0], serve.GazeReport)


@pytest.mark.parametrize(
    ("body", "said"),
    [
        (b"not json", "a pointer report is one JSON object"),
        (b"[1]", "a pointer report is one JSON object"),
        (b"\xff", "a pointer report is one JSON object"),
        (_report(page=""), "names its page"),
        (_report(page="p" * (serve.PAGE_ID_LIMIT + 1)), "names its page"),
        (_report(page="päge"), "names its page"),
        (_report(page=7), "names its page"),
        ({key: value for key, value in _report().items() if key != "seq"}, "lacks seq"),
        (_report(why="x"), "takes no why"),
        (_report(seq=-1), "seq is a whole number"),
        (_report(seq=True), "seq is a whole number"),
        (_report(seq=MARK_ID_LIMIT + 1), "seq is a whole number"),
        (_report(seq=1.5), "seq is a whole number"),
        (_report(x="1"), "x is the pointer's position"),
        (_report(x=float("nan")), "x is the pointer's position"),
        (_report(y=10**400), "y is the pointer's position"),
        (_report(x=True), "x is the pointer's position"),
        (_report(over=1), "over is true or false"),
        (_report(b=None), "b is true or false"),
        (_report(button="yes"), "button is true or false"),
        (_report(held=2**pointer.KEYS), "held is the number keys held"),
        (_report(held=-1), "held is the number keys held"),
        (_report(presses=[0] * (pointer.KEYS - 1)), "presses are the 9 number keys'"),
        (_report(presses=[0] * (pointer.KEYS - 1) + [-1]), "presses are the 9 number keys'"),
        (_report(presses="0" * pointer.KEYS), "presses are the 9 number keys'"),
        ({"page": "page-a", "release": False}, "a release is"),
        ({**_release(), "seq": 1}, "a release is"),
    ],
)
def test_a_malformed_gaze_body_is_refused_400_and_nothing_is_steered(body, said):
    """§4.5: a body that is not a report or a release is answered 400 with a sentence, as a
    command is, and nothing is sent: the rig never sees a report it would drop."""
    steer = _Steer()
    with _served(_hub(), steer=steer) as port:
        status, answer = _post(port, body, path="/gaze")
        still_serving = _request(port, "GET", "/")[0]

    assert status == 400
    assert answer["status"] == "refused"
    assert answer["said"].startswith("not sent: ")
    assert said in answer["said"]
    assert steer.seen == []
    assert still_serving == 200


def test_a_gaze_body_longer_than_the_limit_or_without_a_length_is_refused_unread():
    steer = _Steer()
    with _served(_hub(), steer=steer) as port:
        too_long = _post(port, _report(page="p" * 5000), path="/gaze")
        answer = _raw(
            port,
            (
                f"POST /gaze HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n"
                f"Origin: http://127.0.0.1:{port}\r\n"
                f"Content-Type: application/json\r\n\r\n"
            ).encode("ascii"),
        )
        steered = _post(port, _report(), path="/gaze")

    assert too_long == (
        413, {"status": "refused", "said": "a pointer report is at most 4096 bytes"}
    )
    assert answer.startswith(b"HTTP/1.0 400")
    assert b"a pointer report needs a Content-Length" in answer
    assert steered[0] == 200
    assert steer.seen == [
        serve.GazeReport(page="page-a", seq=1, x=1.5, y=-2.25, over=True, b=False,
                         button=False, held=0, presses=(0,) * pointer.KEYS)
    ]


def _recorded_gaze(monkeypatch, *, takes: bool = True) -> list:
    """`link.ZmqGaze` replaced by a recorder: each message handed to it, unpacked as the rig
    reads one (`pointer.MESSAGE`), into the list returned, and taken when `takes`."""
    pushed: list = []

    class _Gaze:
        def __init__(self, endpoint) -> None:
            self.endpoint = endpoint

        def send(self, message) -> bool:
            pushed.append(pointer.MESSAGE.unpack(message))
            return takes

        def close(self) -> None:
            pass

    monkeypatch.setattr(serve._link, "ZmqGaze", _Gaze)
    return pushed


def _steered(monkeypatch, clock=None, *, demo: bool = True, takes: bool = True):
    """A started `Server` with a gaze endpoint whose socket is a recorder (`_recorded_gaze`)
    and, when `demo`, a demo session's frame. No rig: nothing publishes on its PUB endpoint."""
    pushed = _recorded_gaze(monkeypatch, takes=takes)
    pub, rep, gaze = free_endpoints(3)
    server = Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN, gaze=gaze,
                    steady=clock or _Clock(0.0))
    server.start()
    if demo:
        server.hub.offer(frame(demo=True))
    return server, pushed


def test_gaze_answers_409_not_a_demo_with_none_running(monkeypatch):
    """§4.5: with no demo running, `/gaze` answers 409, "not a demo", and sends nothing: before
    any frame, on an idle frame, a demo service's included, and on a real session's frame. A
    demo session's frame lets the next report through, numbered 1: none was numbered before."""
    server, pushed = _steered(monkeypatch, demo=False)
    port = server.address[1]
    answers = [_post(port, _report(seq=1), path="/gaze")]
    for latest in (idle(demo=True, gaze=True), idle(), frame()):
        server.hub.offer(latest)
        answers.append(_post(port, _report(seq=len(answers) + 1), path="/gaze"))

    assert answers == [serve.NOT_A_DEMO] * 4
    assert answers[0][1]["said"].startswith("not a demo")
    assert pushed == []
    server.hub.offer(frame(demo=True))
    assert _post(port, _report(seq=9), path="/gaze") == (
        200, {"status": "sent", "said": serve.GAZE_SENT}
    )
    assert [message[0] for message in pushed] == [1]


def test_a_second_page_is_answered_409_until_release_or_the_steer_hold(monkeypatch):
    """Review Focus 5 (§4.5): one page steers at a time. The first whose pointer is over the
    drawing takes the steer and keeps it -- off the drawing included, and through a quiet spell
    shorter than `STEER_HOLD_S` -- while another page is answered 409, "steered from another
    page", and sends nothing. It ends when the page lets go (Escape, or the page closed), or is
    quiet for the hold; a release from a page that does not steer changes nothing. The rig
    reads them by `wlx serve`'s own count, rising whichever page steers."""
    clock = _Clock(100.0)
    server, pushed = _steered(monkeypatch, clock)
    port = server.address[1]

    def report(page, seq, **over):
        return _post(port, _report(page, seq, **over), path="/gaze")

    def release(page):
        return _post(port, _release(page), path="/gaze")

    sent = (200, {"status": "sent", "said": serve.GAZE_SENT})
    assert report("b", 1, over=False) == serve.UNSTEERED  # no page steers, B is off the drawing
    assert report("a", 1, x=1.0) == sent  # A's pointer enters the drawing: A steers
    assert report("b", 2) == serve.STEERED_ELSEWHERE
    assert report("b", 2)[1]["said"].startswith("steered from another page")
    clock.t = 100.5
    assert report("a", 2, x=2.0, over=False) == sent  # kept off the drawing
    clock.t = 101.4  # A quiet for 0.9 s, inside the hold
    assert report("b", 3) == serve.STEERED_ELSEWHERE
    assert release("b") == serve.NOT_STEERING
    assert report("b", 4) == serve.STEERED_ELSEWHERE
    assert release("a") == serve.RELEASED  # A lets go: B may steer
    assert report("b", 5, x=5.0) == sent
    assert report("a", 3) == serve.STEERED_ELSEWHERE
    clock.t = 102.3  # B quiet for 0.9 s: still B's
    assert report("a", 4) == serve.STEERED_ELSEWHERE
    clock.t = 102.5  # B quiet for 1.1 s, past the hold: A takes it
    assert report("a", 5, x=6.0) == sent
    assert report("b", 6) == serve.STEERED_ELSEWHERE

    assert [(message[0], message[1], message[3] & pointer.OVER) for message in pushed] == [
        (1, 1.0, pointer.OVER), (2, 2.0, 0), (3, 5.0, pointer.OVER), (4, 6.0, pointer.OVER),
    ]


def test_a_report_older_than_the_last_forwarded_from_its_page_is_dropped(monkeypatch):
    """§4.5: a report whose `seq` is not newer than the last forwarded from its page is answered
    *dropped* and not sent, so a late request never moves the eye back. Each page's `seq` is its
    own: another page's numbers are never held against it, and a page that took the steer back
    is held to its own last."""
    server, pushed = _steered(monkeypatch)
    port = server.address[1]

    def report(page, seq, x):
        return _post(port, _report(page, seq, x=x), path="/gaze")

    assert report("a", 5, 1.0)[1]["status"] == "sent"
    assert report("a", 5, 2.0) == serve.DROPPED
    assert report("a", 3, 3.0) == serve.DROPPED
    assert report("a", 6, 4.0)[1]["status"] == "sent"
    assert _post(port, _release("a"), path="/gaze") == serve.RELEASED
    assert report("b", 1, 5.0)[1]["status"] == "sent"
    assert _post(port, _release("b"), path="/gaze") == serve.RELEASED
    assert report("a", 6, 6.0) == serve.DROPPED
    assert report("a", 7, 7.0)[1]["status"] == "sent"

    assert [(message[0], message[1]) for message in pushed] == [
        (1, 1.0), (2, 4.0), (3, 5.0), (4, 7.0),
    ]


def test_a_report_the_rig_does_not_take_is_said_not_delivered(monkeypatch):
    """A report ZeroMQ would not queue -- no demo service connected, or one not reading between
    runs with its queue full -- is answered *not delivered*, saying why, never *sent*."""
    server, pushed = _steered(monkeypatch, takes=False)
    status, answer = _post(server.address[1], _report(), path="/gaze")

    assert (status, answer) == serve.not_delivered(serve.GAZE_NOT_TAKEN)
    assert len(pushed) == 1


def test_a_report_is_packed_and_pushed_as_the_rig_reads_it(zmq_cleanup):
    """§3.8, §4.5: `wlx serve` packs each report as `pointer.MESSAGE` and pushes it to the
    demo's gaze endpoint -- here a real `ZmqLink`'s, its PULL socket -- numbered with its own
    count. Unpacked, the report is the page's: x and y, the three flags, the keys held, and each
    press count modulo 65536. And the rig's own reader takes it so (`pointer.Source`): the
    pointer where the page put it, the keys held and the mouse button down; B held is tracker
    loss."""
    rig = zmq_cleanup(
        ZmqLink("tcp://127.0.0.1:0", "tcp://127.0.0.1:0", "tcp://127.0.0.1:0",
                "tcp://127.0.0.1:0")
    )
    server = Server(sub=rig.pub_endpoint, req=rig.rep_endpoint, mark=rig.mark_endpoint,
                    gaze=rig.gaze_endpoint, http=("127.0.0.1", 0), token=TOKEN)
    server.start()
    server.hub.offer(frame(demo=True))
    port = server.address[1]
    held = 0b100000101  # keys 1, 3 and 9
    presses = [0, 3, 2, 0, 65536 + 7, 0, 0, 0, 1]
    body = _report("page-a", x=-7.25, y=3.5, button=True, held=held, presses=presses)
    answers: list = []

    def sent() -> bool:
        # ZeroMQ connects in the background, and a report sent before it has is not taken
        # (`IMMEDIATE`): the page sends again, as it does every report interval.
        answers.append(_post(port, {**body, "seq": len(answers) + 1}, path="/gaze"))
        return answers[-1][0] == 200

    assert _until(sent, 10.0), answers[-1]
    buffer = bytearray(pointer.MESSAGE.size)
    assert _until(lambda: rig.gaze_into(buffer) >= 0, 10.0)
    seq, x, y, flags, keys, *counts = pointer.MESSAGE.unpack(buffer)

    assert seq == len(answers)  # one number for each report forwarded, taken or not
    assert (x, y) == (-7.25, 3.5)
    assert flags == pointer.OVER | pointer.BUTTON
    assert keys == held
    assert counts == [0, 3, 2, 0, 7, 0, 0, 0, 1]

    assert _post(port, {**body, "seq": len(answers) + 1, "b": True}, path="/gaze")[0] == 200
    second = bytearray(pointer.MESSAGE.size)
    assert _until(lambda: rig.gaze_into(second) >= 0, 10.0)
    assert pointer.MESSAGE.unpack(second)[3] == pointer.OVER | pointer.BUTTON | pointer.B_HELD

    waiting = [bytes(buffer)]

    def receive(into: bytearray) -> int:
        if not waiting:
            return -1
        message = waiting.pop(0)
        into[: len(message)] = message
        return len(message)

    source = pointer.Source(receive, seed=1, noise_deg=0.0)
    sample = source.poll(0.0)
    assert sample.left.p1 == sample.right.p1 == (-7.25, 3.5)
    assert [key for key in range(1, pointer.KEYS + 1) if source.held(key)] == [1, 3, 9]
    assert source.button is True
    waiting.append(bytes(second))
    assert source.poll(1 / 240) is None  # B held: tracker loss, never a blink


def test_the_count_the_rig_reads_by_goes_round_past_its_top(monkeypatch):
    """A report's `seq` is 32 bits (`pointer.MESSAGE`): `wlx serve`'s count goes round to 0
    past its top, never failing to pack. The rig, keeping its highest while one is current,
    takes the wrapped ones once `pointer.LIVE_S` has passed (`Steering`'s docstring)."""
    server, pushed = _steered(monkeypatch)
    server._steering._forwarded = 0xFFFFFFFE
    port = server.address[1]
    for seq in (1, 2, 3):
        assert _post(port, _report(seq=seq), path="/gaze")[1]["status"] == "sent"

    assert [message[0] for message in pushed] == [0xFFFFFFFF, 0, 1]


def test_a_console_without_the_gaze_endpoint_says_a_report_is_not_delivered():
    """§4.5: a `wlx serve` given no fourth endpoint steers nothing: a report while a demo runs
    is answered *not delivered*, naming the flag that fixes it, and a release changes nothing."""
    pub, rep = free_endpoints(2)
    server = Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN)
    server.start()
    server.hub.offer(frame(demo=True))
    port = server.address[1]

    assert _post(port, _report(), path="/gaze") == serve.not_delivered(serve.NO_GAZE_ENDPOINT)
    assert "PUB,REP,MARK,GAZE" in serve.NO_GAZE_ENDPOINT
    assert _post(port, _release(), path="/gaze") == serve.NOT_STEERING


def test_a_full_gaze_thread_answers_its_own_busy():
    """`GAZE_QUEUE_DEPTH` reports wait for the gaze thread at most; one past it is answered
    *busy* in the gaze thread's own words, never the command thread's, and is not queued."""
    stop = threading.Event()
    outbox = Outbox("gaze-test", lambda: None, 1, stop, busy=serve.GAZE_BUSY)  # never started
    first = outbox.post(lambda sender: (200, {}))
    second = outbox.post(lambda sender: (200, {}))

    assert not first.done.is_set()
    assert (second.done.is_set(), second.answer) == (True, serve.GAZE_BUSY)
    assert "pointer reports" in serve.GAZE_BUSY[1]["said"]
    stop.set()
    assert outbox.post(lambda sender: (200, {})).answer == serve.not_delivered(
        "wlx serve is closing"
    )

    # The server's own gaze thread, not started, so nothing is taken off its queue.
    pub, rep, gaze = free_endpoints(3)
    server = Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN, gaze=gaze)
    jobs = [server._gaze.post(lambda sender: (200, {}))
            for _ in range(serve.GAZE_QUEUE_DEPTH + 1)]
    assert [job.done.is_set() for job in jobs] == [False] * serve.GAZE_QUEUE_DEPTH + [True]
    assert jobs[-1].answer == serve.GAZE_BUSY


def test_the_https_page_steers_a_demo_through_the_server_as_the_box_page_does(
    tmp_path, monkeypatch
):
    """§4.5, §14 item 13: the https page's `/gaze` reaches the server's steering as the box's
    does -- a signed-in member's report, with the page's `Origin`, is sent -- where `may_write`,
    false on that page, would have refused it."""
    pytest.importorskip("jwt")
    from _issuer import ISSUER, Issuer
    from _tls import client_context, material
    from wl_xcon import signin
    from wl_xcon.serve import Remote, tls_context

    pushed = _recorded_gaze(monkeypatch)
    tls = material(tmp_path)
    port = int(free_endpoints(1)[0].rsplit(":", 1)[1])
    page = signin.parse_rig_page(f"rig-3=https://127.0.0.1:{port}/")
    issuer = Issuer()
    checker = signin.Checker(page=page, issuer=ISSUER, cache=tmp_path / "wl-works.json",
                             fetch=issuer.fetch)
    checker.load()
    pub, rep, gaze = free_endpoints(3)
    server = Server(
        sub=pub, req=rep, gaze=gaze, http=("127.0.0.1", 0), token=TOKEN,
        https=("127.0.0.1", port), tls=tls_context(tls["cert"], tls["key"]),
        remote=Remote(page, checker),
    )
    try:
        server.start()
        server.hub.offer(frame(demo=True))
        answer = _from_page(port, client_context(tls["ca"]), page, "/gaze", _report(),
                            issuer.mint(aud=page.origin))
    finally:
        server.close()

    assert answer == (200, {"status": "sent", "said": serve.GAZE_SENT})
    assert [message[0] for message in pushed] == [1]


def _named_events(response, *, deadline_s: float = 20.0):
    """Each server-sent event as `(its name, its payload)`, a frame's and a drawing's alike, as
    an `EventSource` with a listener for each would dispatch them; bounded as `_events` is."""
    ends = time.monotonic() + deadline_s
    name, data = None, None
    while True:
        if time.monotonic() > ends:
            raise AssertionError(f"no event within {deadline_s} s")
        line = response.readline()
        if not line:
            return
        line = line.decode("utf-8").rstrip("\n")
        if line == "":
            if name is not None and data is not None:
                yield name, json.loads(data)
            name, data = None, None
        elif line.startswith("event: "):
            name = line[len("event: "):]
        elif line.startswith("data: "):
            data = line[len("data: "):]


def _frame_of(svg: str) -> int:
    return int(re.search(r'data-frame="(\d+)"', svg).group(1))


def test_drawings_reach_the_stream_as_their_own_event_apart_from_frames():
    """§3.9, §4.4 (§14 item 11): each `Drawn` the hub is offered is drawn with the exact drawer
    on a thread of its own (`demoscreen.Drawer`), and the drawing goes to each stream as its own
    event, `drawn`, carrying its SVG and the key list for its keys (`web.demo_keys`, Task 9) --
    never in a frame event, and never as a frame event of its own. Screens offered faster than drawn arrive in order, the newest last; a frame
    after them is a frame event as ever; and a stream that connects is sent the latest drawing
    after its full render."""
    hub = _hub()
    screens = [_demo_screen(number, x=float(number)) for number in (1, 2, 3, 4)]
    with _served(hub) as port, _stream(port) as response:
        events = _named_events(response)
        name, payload = next(events)
        assert (name, sorted(payload)) == ("frame", ["age", "frags", "judged", "live", "page"])
        hub.offer(frame(demo=True))
        name, payload = next(events)
        assert name == "frame" and "svg" not in payload

        hub.offer_drawn(screens[0])
        assert next(events) == ("drawn", {"svg": demoscreen.render(screens[0]),
                                          "keys": web.demo_keys(screens[0].keys)})
        drawer = hub._drawer

        for shown in screens[1:]:
            hub.offer_drawn(shown)
        assert hub._drawer is drawer, "one drawing thread for the hub, so drawings stay in order"
        last = demoscreen.render(screens[-1])
        arrived = []
        for name, payload in events:
            assert name == "drawn", "a drawing woke the stream, and it sent a frame event"
            arrived.append(_frame_of(payload["svg"]))
            if payload["svg"] == last:
                break
        assert arrived == sorted(set(arrived)) and arrived[-1] == 4, arrived

        for trial in (41, 42):  # a drawing already sent is never sent again
            hub.offer(frame(demo=True, trial_index=trial))
            name, payload = next(events)
            assert name == "frame" and f'data-trial="{trial}"' in payload["frags"]["head-id"]

        with _stream(port) as second:
            later = _named_events(second)
            assert next(later)[0] == "frame"
            assert next(later) == ("drawn", {"svg": last, "keys": web.demo_keys(())})
    assert not drawer._thread.is_alive(), "the drawing thread ends with the hub"


def test_a_drawing_never_pushes_a_frame_or_the_close_out_of_a_full_queue():
    """§4.4: a stream's queue holds `QUEUE_DEPTH`; a drawing done while it is full wakes
    nothing more and evicts nothing -- the stream wakes anyway, and looks for the newest
    drawing at every wake-up -- so the frames waiting, and a `CLOSED` behind them, are kept.
    `take` answers the frame over a drawing's wake-up, and `DRAWN` only when nothing else
    waits."""
    hub = _hub()
    subscriber = hub.subscribe(on_box=True)
    for number in range(QUEUE_DEPTH):
        hub.offer(frame(trial_index=number))
    hub._drawn(_demo_screen(), "<svg/>")
    assert [subscriber.get_nowait().trial_index for _ in range(QUEUE_DEPTH)] == list(
        range(QUEUE_DEPTH)
    )
    assert hub.drawing() == (1, "<svg/>")

    hub.offer(frame(trial_index=50))
    hub._drawn(_demo_screen(), "<svg>2</svg>")
    assert hub.take(subscriber, timeout=1.0).trial_index == 50
    hub._drawn(_demo_screen(), "<svg>3</svg>")
    assert hub.take(subscriber, timeout=1.0) is serve.DRAWN
    assert hub.drawing() == (3, "<svg>3</svg>")
    hub._drawn(_demo_screen(), "<svg>4</svg>")
    hub.close()
    assert hub.take(subscriber, timeout=1.0) is CLOSED
    hub._drawn(_demo_screen(), "<svg>5</svg>")
    assert hub.drawing() == (4, "<svg>4</svg>"), "a closed hub keeps no drawing"
    hub.offer_drawn(_demo_screen())
    assert hub._drawer is None, "a closed hub starts no drawing thread"


class _ScriptedConsole:
    """A fake `ZmqConsole`: the frames of `script` in turn on `receive()`, then a
    `TimeoutError` each call, as `_OneFrameThenNothingConsole` is."""

    script: tuple = ()

    def __init__(self, *args, **kwargs) -> None:
        self._left = list(self.script)

    def receive(self):
        if not self._left:
            raise TimeoutError("no more simulated frames")
        return self._left.pop(0)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info) -> None:
        return None


def test_a_drawn_arriving_mid_stream_neither_ends_the_telemetry_thread_nor_reaches_offer(
    monkeypatch,
):
    """§3.9 (Task 3's carried concern): `_listen` hands a `Drawn` to `Hub.offer_drawn`, never
    `Hub.offer`, which reads a session's frame and raised on a demo's first screen, ending the
    telemetry thread. A `Drawn` between two frames reaches `offer_drawn` alone, is drawn, and the
    frame after it is offered and kept, the thread running and nothing fatal."""
    first, shown, after = frame(demo=True, trial_index=1), _demo_screen(), frame(
        demo=True, trial_index=2
    )
    monkeypatch.setattr(
        serve._link, "ZmqConsole",
        type("_Console", (_ScriptedConsole,), {"script": (first, shown, after)}),
    )
    offered, drawn = [], []
    real_offer, real_offer_drawn = Hub.offer, Hub.offer_drawn

    def offer(self, frame_):
        offered.append(frame_)
        real_offer(self, frame_)

    def offer_drawn(self, drawn_):
        drawn.append(drawn_)
        real_offer_drawn(self, drawn_)

    monkeypatch.setattr(Hub, "offer", offer)
    monkeypatch.setattr(Hub, "offer_drawn", offer_drawn)
    pub, rep = free_endpoints(2)
    server = Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN)
    server.start()

    assert _until(lambda: len(offered) == 2, 10.0), offered
    assert offered == [first, after]
    assert drawn == [shown]
    assert server.hub.snapshot(on_box=True, stale_after_s=30.0)[0] == after
    assert _until(lambda: server.hub.drawing()[0] == 1, 20.0)
    assert server.hub.drawing()[1] == demoscreen.render(shown)
    assert not server._fatal.is_set()
    assert server._telemetry.is_alive()


def test_a_demos_screen_published_on_the_link_reaches_the_page_drawn(zmq_cleanup):
    """The path (§3.9, §4.4): a demo's world publishes its screen on the rig's PUB socket, a real
    `ZmqLink`'s, between its frames; `wlx serve` reads it, draws it and sends it to the page's
    stream as a drawing, the exact drawer's, and its telemetry thread reads on."""
    rig = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    server = Server(sub=rig.pub_endpoint, req=rig.rep_endpoint, http=("127.0.0.1", 0),
                    token=TOKEN)
    server.start()
    shown = _demo_screen(7, x=2.0)
    stop = threading.Event()

    def publish() -> None:
        # PUB/SUB joins late: published until it is seen, as a demo republishes each second.
        while not stop.is_set():
            rig.publish(frame(demo=True))
            rig.publish(shown)
            stop.wait(0.05)

    publisher = threading.Thread(target=publish, daemon=True)
    with _stream(server.address[1]) as response:
        publisher.start()
        try:
            for name, payload in _named_events(response):
                if name == "drawn":
                    break
        finally:
            stop.set()
            publisher.join(timeout=5)

    assert payload == {"svg": demoscreen.render(shown), "keys": web.demo_keys(shown.keys)}
    assert server.hub.demo_running()
    assert not server._fatal.is_set()


def test_the_hub_keeps_only_the_newest_gaze_and_a_frame_outranks_it():
    """The eye-calibration block's Task 12: where the eyes are now is kept apart from the frames,
    the newest alone and numbered, each offer waking every stream (`GAZED`) and evicting nothing; a
    frame waiting outranks a gaze's wake-up, and a closed hub keeps no gaze."""
    from wl_xcon.link import GazeNow

    hub = _hub()
    subscriber = hub.subscribe(on_box=True)
    assert hub.gazed() == (0, None)
    first, second = (GazeNow((float(n), 0.0), None, None, "left", 0.0, float(n)) for n in (1, 2))
    hub.offer_gaze(first)
    hub.offer_gaze(second)
    assert hub.gazed() == (2, second)
    assert hub.take(subscriber, timeout=1.0) is serve.GAZED
    hub.offer_gaze(first)
    hub.offer(frame(trial_index=9))
    assert hub.take(subscriber, timeout=1.0).trial_index == 9
    hub.close()
    hub.offer_gaze(second)
    assert hub.gazed() == (3, first), "a closed hub keeps no gaze"


def test_where_the_eyes_are_published_on_the_link_reaches_the_page_as_gaze(zmq_cleanup):
    """The path: a session's `GazePacket`, sent by a real `ZmqLink` between its frames, is read by
    `wlx serve`, kept as the newest gaze, never as a frame, and sent to the page's stream as its own
    event, `gaze`, in the page's words (`web.gaze_payload`); the telemetry thread reads on."""
    from wl_xcon.link import GazeNow, GazePacket

    rig = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    server = Server(sub=rig.pub_endpoint, req=rig.rep_endpoint, http=("127.0.0.1", 0),
                    token=TOKEN)
    server.start()
    packet = GazePacket()
    stop = threading.Event()

    def publish() -> None:
        while not stop.is_set():
            rig.publish(frame())
            rig.publish_gaze(packet.fill(1.5, -2.0, float("nan"), float("nan"), 1.5, -2.0, 1,
                                         0.25, 1_800_000_000.0))
            stop.wait(0.05)

    publisher = threading.Thread(target=publish, daemon=True)
    with _stream(server.address[1]) as response:
        publisher.start()
        try:
            for name, payload in _named_events(response):
                if name == "gaze":
                    break
        finally:
            stop.set()
            publisher.join(timeout=5)
    assert payload == web.gaze_payload(GazeNow((1.5, -2.0), None, (1.5, -2.0), "left", 0.25,
                                               1_800_000_000.0))
    assert payload == {"l": [1.5, -2.0], "r": None, "u": [1.5, -2.0], "eyes": "left",
                       "hold_s": 0.25, "at": 1_800_000_000.0}
    assert server.hub.snapshot(on_box=True, stale_after_s=30.0)[0] == frame()
    assert not server._fatal.is_set()


def test_parse_link_takes_a_fourth_endpoint(tmp_path, monkeypatch, capsys):
    """§3.8: `--link PUB,REP,MARK,GAZE`, as `wlx taskd --link` binds a demo's, the fourth a
    demo's gaze endpoint; `wlx serve` hands it to its server, whose every view says it has one
    (`View.can_gaze`), and `wlx serve --help` names the four as `wlx taskd --help` says serve
    takes them."""
    four = "tcp://127.0.0.1:1, tcp://127.0.0.1:2,tcp://127.0.0.1:3 ,tcp://127.0.0.1:4"
    assert serve.parse_link(four) == (
        "tcp://127.0.0.1:1", "tcp://127.0.0.1:2", "tcp://127.0.0.1:3", "tcp://127.0.0.1:4",
    )
    pub, rep, gaze = free_endpoints(3)
    steering = Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN, gaze=gaze)
    without = Server(sub=pub, req=rep, http=("127.0.0.1", 0), token=TOKEN)
    assert steering.hub.snapshot(on_box=True, stale_after_s=30.0)[1].can_gaze is True
    assert without.hub.snapshot(on_box=True, stale_after_s=30.0)[1].can_gaze is False

    for command in ("serve", "taskd"):
        with pytest.raises(SystemExit):
            main([command, "--help"])
        assert "PUB,REP[,MARK[,GAZE]]" in capsys.readouterr().out, command

    seen: dict = {}

    def stop_at_construction(self, **kwargs) -> None:
        seen.update(kwargs)
        raise OSError("stopped here by the test")

    monkeypatch.setattr(Server, "__init__", stop_at_construction)
    with pytest.raises(SystemExit, match="stopped here by the test"):
        main(_serve_args(tmp_path, link=four))
    assert (seen["mark"], seen["gaze"]) == ("tcp://127.0.0.1:3", "tcp://127.0.0.1:4")


# --- A look's swatch, asked of wlx serve (the setting drawings plan's Task 9) -------------------

#: The color set a look's preview is asked of: the test fixtures' isohue with its design frame.
_ISOHUE_FILE = Path(__file__).parent / "fixtures" / "isohue_design.json"


def _look_frame():
    """A frame whose fixation hue's card describes isohue (`ParamRow.color`'s `sets`), as the rig
    makes one (`Session._color_card`): every hue's chromaticity as the set writes it."""
    from wl_xcon.link import ParamRow, decode, encode
    from wl_xcon.photometry import ColorSet

    colorset = ColorSet.load(_ISOHUE_FILE)
    card = {"sets": {colorset.name: {
        "apex": list(colorset.apex), "luminance_cd_m2": colorset.luminance_cd_m2,
        "design": None if colorset.design is None else dict(colorset.design),
        "hues": {hue: {"xy": list(xy), "srgb": None} for hue, xy in colorset.colors.items()}}},
        "set": None, "hue": None, "approximate": True,
        "saturation": {"setting": "fix_saturation", "value": 0.0, "cd_m2": 40.0},
        "luminance": {"setting": "fix_luminance", "value": 40.0, "cd_m2": 40.0, "set_wide": True}}
    rows = (ParamRow.of("fix_color", "appearance", None, None, None, False, source="task",
                        color=card),)
    return colorset, decode(encode(frame(params=rows)))


def _look_query(**given) -> dict:
    return {key: [str(value)] for key, value in given.items()}


def test_look_preview_answers_a_swatch_and_writes_nothing():
    """**`GET /look-preview`** (the setting drawings design's §5.2, item 4; the plan's Call 12): a
    look's swatch on the sRGB standard, from the latest frame's color set (`serve.look_preview`):
    the light the rig computes for that hue at that saturation and macaque luminance
    (`photometry.colorset_xyz` on the sRGB standard, CAM16-UCS chroma scaled at a fixed hue), and
    whether the standard shows it without moving it toward the set's gray; `said` ends as a new
    color's preview's does. **Served as `/color-preview` is**: on a real socket, with no sign-in and
    no token, any viewer asks; it dispatches nothing and leaves the frame as it was."""
    from wl_xcon.photometry import (SRGB, ColorSetLight, colorset_xy, colorset_xyz, realized,
                                    srgb_hex)

    colorset, frame_ = _look_frame()
    for hue, saturation, luminance in (("blue", 0.0, 40.0), ("blue", 0.5, 40.0),
                                       ("red", 1.0, 15.0), ("green", 0.25, 70.0)):
        code, answer = serve.look_preview(frame_, _look_query(
            set="isohue", color=hue, saturation=saturation, luminance=luminance))
        light = ColorSetLight(colorset, hue, luminance=luminance, saturation=saturation)
        assert code == 200, answer
        assert set(answer) == {"srgb", "in_srgb", "said"}
        assert answer["srgb"] == srgb_hex(colorset_xyz(light, SRGB)), (hue, saturation)
        moved = colorset_xy(light, SRGB)[1] > 0 or realized(colorset, SRGB, luminance).desaturation > 0
        assert answer["in_srgb"] is (not moved)
        assert answer["said"].startswith(f"{hue} in isohue at saturation {saturation:g}")
        assert answer["said"].endswith("; the swatch is approximate: this screen is not measured")
    gray = serve.look_preview(frame_, _look_query(set="isohue", color="blue", saturation=0,
                                                  luminance=40))[1]["srgb"]
    assert gray == serve.look_preview(frame_, _look_query(set="isohue", color="red", saturation=0,
                                                          luminance=40))[1]["srgb"], "no hue at 0"

    hub = _hub()
    hub.offer(frame_)
    sent = []
    latest = hub.snapshot(on_box=True, stale_after_s=30.0)[0]
    with _served(hub, dispatch=lambda command: sent.append(command) or (200, {})) as port:
        status, headers, body = _request(
            port, "GET", "/look-preview?set=isohue&color=blue&saturation=0.5&luminance=40")
        after = hub.snapshot(on_box=True, stale_after_s=30.0)[0]
    assert (status, headers["Content-Type"]) == (200, "application/json")
    assert json.loads(body) == serve.look_preview(latest, _look_query(
        set="isohue", color="blue", saturation="0.5", luminance="40"))[1]
    assert sent == [] and after == latest


def test_look_preview_refuses_a_bad_field():
    """A look preview that names no swatch is a 400 whose `srgb` and `in_srgb` are null and whose
    `said` says why: a field missing, given twice or holding no finite number, a field it does not
    take, a saturation outside 0 to 1, a set the frame does not describe or a color its set does
    not hold; and, served, a query of more than 8 fields is refused before it is read."""
    _, frame_ = _look_frame()
    good = {"set": "isohue", "color": "blue", "saturation": "0.5", "luminance": "40"}
    cases = (
        ({k: v for k, v in good.items() if k != "luminance"}, "luminance"),
        ({**good, "saturation": ["0.5", "0.6"]}, "given once"),
        ({**good, "saturation": "half"}, "not a number"),
        ({**good, "luminance": "nan"}, "not a finite number"),
        ({**good, "luminance": "inf"}, "not a finite number"),
        ({**good, "method": "xy"}, "method"),
        ({**good, "saturation": "1.5"}, "0 to 1"),
        ({**good, "set": "warm"}, "'warm'"),
        ({**good, "color": "cyan"}, "'cyan'"),
    )
    for given, said in cases:
        query = {k: (v if isinstance(v, list) else [v]) for k, v in given.items()}
        code, answer = serve.look_preview(frame_, query)
        assert code == 400 and answer["srgb"] is None and answer["in_srgb"] is None, (given, answer)
        assert said in answer["said"], (said, answer)
    assert serve.look_preview(None, {k: [v] for k, v in good.items()})[0] == 400

    hub = _hub()
    hub.offer(frame_)
    with _served(hub) as port:
        many = "&".join(f"f{n}=1" for n in range(9))
        status, _, body = _request(port, "GET", f"/look-preview?{many}")
        refused = _request(port, "GET", "/look-preview?set=isohue&color=blue&saturation=2&luminance=40")
    assert status == 400 and json.loads(body) == {
        "srgb": None, "in_srgb": None, "said": "a look preview takes at most 8 fields"}
    assert refused[0] == 400 and json.loads(refused[2])["srgb"] is None


# --- the rig's words: POST /draft-check (the setting drawings plan's Task 13) ------------------

#: A page's asker id (`link.ASKER`), and another's.
ASKER = "0123456789abcdef"
OTHER = "fedcba9876543210"


def _draft_body(**over) -> dict:
    body = {"asker": ASKER, "seq": 3, "changes": [{"kind": "set", "name": "set_size", "value": 36}]}
    body.update(over)
    return body


def _drafted(seq: int = 3, value=36.0):
    from wl_xcon.link import DRAFT, Judge

    return Judge(asker=ASKER, seq=seq,
                 changes=(SetParameter(name="set_size", value=value, by=DRAFT),))


def test_draft_check_sends_a_judge_and_nothing_else(zmq_cleanup, server_cleanup):
    """A page's drafts, posted to a real `Server`, reach the rig's own command socket (a real
    `ZmqLink`) as one `link.Judge` and nothing else -- no `by`, nothing refused -- and the page is
    answered *asked*."""
    rig = _rig(zmq_cleanup)
    server = server_cleanup(
        Server(sub=rig.pub_endpoint, req=rig.rep_endpoint, http=("127.0.0.1", 0), token=TOKEN)
    )
    server.start()
    try:
        thread, got = _drained(rig, _drafted())
        status, answer = _post(server.address[1], _draft_body(), path="/draft-check")
        thread.join(timeout=15)
        later = rig.drain()
    finally:
        server.close()

    assert (status, answer) == (200, {"status": "asked"})
    assert got == [_drafted()] and later == []
    assert rig.refused == []


def test_a_draft_waiting_for_the_rig_never_holds_a_command(zmq_cleanup, server_cleanup):
    """**A draft never delays a command** (the setting drawings design's §5.5): a draft posted
    while the rig is in a trial, unacknowledged until its next boundary, and then a pause: both
    wait for that one boundary, and its one drain reads both, so the pause applies there."""
    rig = _rig(zmq_cleanup)
    server = server_cleanup(
        Server(sub=rig.pub_endpoint, req=rig.rep_endpoint, http=("127.0.0.1", 0), token=TOKEN)
    )
    server.start()
    answers: list = []
    try:
        asking = threading.Thread(
            target=lambda: answers.append(_post(server.address[1], _draft_body(),
                                                path="/draft-check")), daemon=True)
        asking.start()
        pausing = threading.Thread(
            target=lambda: answers.append(_post(server.address[1], {"kind": "pause", "by": "jake"})),
            daemon=True)
        time.sleep(0.3)  # housekeeping: the draft is out before the pause is posted
        pausing.start()
        time.sleep(0.5)  # housekeeping: both are waiting at the rig, in its trial
        drained = rig.drain()
        asking.join(timeout=15)
        pausing.join(timeout=15)
    finally:
        server.close()

    assert sorted(type(one).__name__ for one in drained) == ["Judge", "Pause"], drained
    assert sorted(status for status, _ in answers) == [200, 200]


def test_draft_check_needs_the_page_but_no_sign_in(tmp_path):
    """**Not a write** (the design's §5.5): any page this console serves may ask, as for
    `/color-preview` -- a LAN viewer of the plain-http page, whose `Host` names no loopback and
    who may not write, and the https page with no sign-in -- but only this console's own page:
    another origin, or a body that is not JSON, is refused `FROM_THE_PAGE`, and a `Host` this
    console does not answer to is 421. A `GET` is 405, allowing `POST`. Nothing refused is
    dispatched."""
    from wl_xcon.serve import ASKED, FROM_THE_PAGE

    dispatch = _Dispatch(answer=ASKED)
    with _served(_hub(), hosts=LOOPBACK_NAMES | {"rig3.lab"}, dispatch=dispatch) as port:
        lan = {"Host": "rig3.lab", "Origin": "http://rig3.lab"}
        viewer = _post(port, _draft_body(), lan, path="/draft-check")
        boxed = _post(port, _draft_body(seq=4), path="/draft-check")
        refused = [
            _post(port, _draft_body(), {**lan, **headers}, path="/draft-check")
            for headers in ({"Origin": "http://evil.example"}, {"Origin": None},
                            {"Origin": "http://rig3.lab:1"}, {"Content-Type": "text/plain"},
                            {"Content-Type": None})
        ]
        foreign = _post(port, _draft_body(), {"Host": "evil.example",
                                              "Origin": "http://evil.example"},
                        path="/draft-check")
        got, headers, _ = _request(port, "GET", "/draft-check")
    assert viewer == boxed == (200, {"status": "asked"})
    assert [answer for answer in refused] == [
        (403, {"status": "refused", "said": FROM_THE_PAGE})] * 5
    assert foreign[0] == 421
    assert (got, headers.get("Allow")) == (405, "POST")
    assert dispatch.seen == [_drafted(), _drafted(seq=4)]

    hub = _hub()
    https_dispatch = _Dispatch(answer=ASKED)
    server, thread, port, page, _issuer, context = _page_served(tmp_path, hub,
                                                                 dispatch=https_dispatch)
    body = json.dumps(_draft_body()).encode("utf-8")
    try:
        unsigned = _https(port, context, "POST", "/draft-check",
                          {"Origin": page.origin, "Content-Type": "application/json"}, body)
        elsewhere = _https(port, context, "POST", "/draft-check",
                           {"Origin": "https://evil.example", "Content-Type": "application/json"},
                           body)
    finally:
        _stop_page(server, thread, hub)
    assert (unsigned[0], json.loads(unsigned[2])) == (200, {"status": "asked"})
    assert (elsewhere[0], json.loads(elsewhere[2])) == (
        403, {"status": "refused", "said": FROM_THE_PAGE})
    assert https_dispatch.seen == [_drafted()]


@pytest.mark.parametrize(
    "body",
    [
        _draft_body(changes=[]),
        _draft_body(changes=[{"kind": "set", "name": f"s{n}", "value": n} for n in range(65)]),
        _draft_body(by="jake"),
        _draft_body(asker="ABCDEF0123456789"),
        _draft_body(asker="0123"),
        _draft_body(seq=-1),
        _draft_body(seq=True),
        _draft_body(kind="judge"),
        _draft_body(cid="c1"),
        _draft_body(changes=[{"kind": "set", "name": "set_size", "value": 36, "by": "jake"}]),
        _draft_body(changes=[{"kind": "pause"}]),
        ["not", "an", "object"],
    ],
    ids=["no-changes", "65-changes", "a-by", "upper-asker", "short-asker", "negative-seq",
         "bool-seq", "a-kind", "a-cid", "a-changes-by", "not-a-change", "not-an-object"],
)
def test_draft_check_refuses_a_bad_body(body):
    """A body that is not exactly a draft -- no changes, more than `APPLY_LIMIT`, a `by` (a draft
    is no one's), an asker that is not sixteen lowercase hex digits, a count that is not a whole
    number from 0, any other field, a change that is not one -- is refused 400 with
    `parse_draft`'s sentence, and nothing is dispatched."""
    from wl_xcon.serve import ASKED, parse_draft

    with pytest.raises(BadCommand) as sentence:
        parse_draft(body)
    dispatch = _Dispatch(answer=ASKED)
    with _served(_hub(), dispatch=dispatch) as port:
        status, answer = _post(port, body, path="/draft-check")
    assert (status, answer) == (400, {"status": "refused", "said": f"not asked: {sentence.value}"})
    assert dispatch.seen == []


def test_a_frame_event_carries_each_answer_once_per_stream():
    """The rig's answers ride every frame until replaced (`Telemetry.judged`); a stream sends
    each once, in the page's words (`web.judged_words`): a frame holding the same answer again
    sends none, a newer answer and another page's are sent, and a second stream gets every
    answer the frame holds."""
    from wl_xcon.link import Judged

    first = Judged(asker=ASKER, seq=3, at_trial=40, state="judged",
                   new=("crowded-array: the discs crowd",), cleared=(), refused=None)
    newer = Judged(asker=ASKER, seq=4, at_trial=41, state="paused-only", new=(), cleared=(),
                   refused=None)
    other = Judged(asker=OTHER, seq=1, at_trial=41, state="judged", new=(), cleared=(),
                   refused=None)
    hub = _hub()
    hub.offer(frame(judged=(first,)))
    with _served(hub) as port:
        with _stream(port) as response:
            events = _events(response, deadline_s=10)
            on_connect = next(events)["judged"]
            hub.offer(frame(trial_index=41, judged=(first,)))
            again = next(events)["judged"]
            hub.offer(frame(trial_index=42, judged=(newer, other)))
            replaced = next(events)["judged"]
            hub.offer(frame(trial_index=43, judged=(newer, other)))
            held = next(events)["judged"]
        with _stream(port) as response:
            second = next(_events(response, deadline_s=10))["judged"]

    assert on_connect == [web.judged_words(first)]
    assert again == [] and held == []
    assert replaced == [web.judged_words(newer), web.judged_words(other)]
    assert second == replaced
    assert on_connect[0]["lines"] == [{
        "kind": "new", "gist": "If applied: ⚠ the discs crowd",
        "whole": "If applied: ⚠ crowded-array: the discs crowd"}]


# --- the kiosk's page (the kiosk plan's Task 18) ---------------------------------------------------


def test_a_lane_command_from_the_page_carries_its_person_inside():
    """A press on one animal's row is a `lane` command: the animal, and its own command by its own
    kind's fields, the person carried inside it as the wire's `ToLane` holds it."""
    from wl_xcon import link as _link
    from wl_xcon.actor import Box as _Box

    sent = parse_command({"kind": "lane", "by": "jake", "animal": "ab01",
                          "command": {"kind": "pause"}})
    assert sent == _link.ToLane(animal="ab01", command=_link.Pause(by=_Box("jake")))
    assert sent.by == _Box("jake")


@pytest.mark.parametrize(
    ("command", "said"),
    [
        ({"kind": "open"}, "one animal's run"),
        ({"kind": "lane", "animal": "cd02", "command": {"kind": "pause"}}, "one animal's run"),
        ("pause", "one animal's run"),
        ({"kind": "pause", "trials": 3}, "takes no trials"),
    ],
)
def test_a_lane_command_carries_one_animals_run_command_by_its_own_fields(command, said):
    with pytest.raises(BadCommand, match=said):
        parse_command({"kind": "lane", "by": "jake", "animal": "ab01", "command": command})


def test_the_kiosks_own_commands_from_the_page_parse_to_the_wires():
    """XC-686: enrollment, a staff assertion and its end, an assignment's edit and approval, each
    by the wire's names, with the person the page names."""
    from wl_xcon import link as _link
    from wl_xcon.actor import Box as _Box

    by = _Box("jake")
    assert parse_command({"kind": "enroll", "by": "jake", "on": True}) == _link.Enroll(on=True, by=by)
    assert parse_command({"kind": "assert_animal", "by": "jake", "animal": "ab01"}) == \
        _link.AssertAnimal(animal="ab01", by=by)
    assert parse_command({"kind": "end_assertion", "by": "jake"}) == _link.EndAssertion(by=by)
    assert parse_command({"kind": "edit_assignment", "by": "jake", "animal": "ab01",
                          "fields": {"values": {"fix_hold": 0.4}}}) == \
        _link.EditAssignment(animal="ab01", fields={"values": {"fix_hold": 0.4}}, by=by)
    assert parse_command({"kind": "approve_assignment", "by": "jake", "animal": "ab01",
                          "acknowledged": ["warnings"]}) == \
        _link.ApproveAssignment(animal="ab01", acknowledged=("warnings",), by=by)
    assert parse_command({"kind": "acknowledge_restart", "by": "jake"}) == \
        _link.AcknowledgeRestart(by=by)
    with pytest.raises(BadCommand):
        parse_command({"kind": "acknowledge_restart", "by": "jake", "animal": "ab01"})
    with pytest.raises(BadCommand):
        parse_command({"kind": "enroll", "by": "jake", "on": True, "animal": "ab01"})
