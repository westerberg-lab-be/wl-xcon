"""**A stand-in for the kiosk's USB bridge**, built from `wl-touchtrain`'s interface note alone
(`docs/wl-xcon-interface-note.md` at `7c3e530`): the carrier board does not exist yet, and nothing
here imports `wl-touchtrain`. `Board` is the note's policy, a tick at a time, and `test_bridge.py`
holds it to every scenario of the note's own policy vectors, output for output; `Cable` puts it
behind `bridge.Port`'s system calls, on a clock the test moves, or a simulated cage's (`on_cage`);
`Live` puts it behind a pseudo-terminal, in real time, for the port's own thread and system calls."""

from __future__ import annotations

import errno
import os
import select
import threading
import time
from collections import deque
from pathlib import Path

import pytest

from wl_xcon import bridge

PATH = Path("/dev/wl-touchtrain-bridge")

TICK_US = 100
HEARTBEAT_US, RECORDER_US, WITNESS_US, STATE_US = 1_000_000, 2_500_000, 1_450_000, 1_000_000
HIGH_US, LOW_US = 10_000, 50_000
OUTPUTS = ("adc_run", "code_word", "dose_mcu", "dose_oe", "light", "scale_index", "strobe")
#: **How many waits in a row may find nothing to read and move no time** (`Cable.wait`) before the
#: port is taken to be in a loop that never ends. The board's time moves only in the port's waits,
#: so a port that only ever waits for nothing -- its heartbeat never sent, say, so every wait is
#: cut to zero -- would spin there for ever, and a sweep's mutant hung the suite that way (run
#: 49119030463, `bridge.Port.heartbeat`). A port at work waits for nothing a few dozen times in a
#: row at most (`_poll`'s 64 reads); this is far past that, and still a fraction of a second.
STILL_WAITS = 100_000
#: The clock reads in a row at one simulated instant that fail a test (a `_poll` that never waits
#: reads it for ever: run 49177901493 ran 4429 s). A real port reads it a few times per turn.
STILL_READS = 100_000
#: Seconds a test built on the fake may run. The clock and wait guards above catch a port that
#: calls the fake; a port that spins without calling it (`Port._poll` neutered, so `_awaited` loops
#: on a slot nothing answers: run 49177901493, 4429 s) calls nothing, so this alarm ends it. The
#: slowest test here takes 20 s alone.
STALL_S = float(os.environ.get('WLX_BRIDGE_STALL_S', 240))


class Board:
    """The bridge's policy (the note §3 to §5), one 100 us tick at a time."""

    def __init__(self, proto: int = 1, board_rev: int = 1, fw: int = 0) -> None:
        self.proto, self.board_rev, self.fw = proto, board_rev, fw
        self.witness_high = False
        self.reset()

    def reset(self) -> None:
        self.ticks = 0
        self.session = self.armed = self.latched = False
        self.opened_us = self.beat_us = self.barcode_us = self.witness_us = None
        self.queued = 0
        self.high = False
        self.rose_us, self.fell_us = None, 0
        self.word = None
        self.owed: int | None = None
        self.index: int | None = None
        self.state = self.state_us = None
        self.witness_us = None

    def tick(self, rx: "bytes | None" = None, barcode: bool = False, drdy: bool = False) -> dict:
        """One tick: the frame that came, if one did, and the edges; what the board does in it."""
        now = self.ticks * TICK_US
        self.ticks += 1
        tx: list[dict] = []
        if barcode:
            self.barcode_us = now
        if not self.witness_high:
            self.witness_us = None
        elif self.witness_us is None:
            self.witness_us = now
        counted = None
        if drdy and self.session:
            self.index = 0 if self.index is None else self.index + 1
            counted = self.index
        since = self.beat_us if self.beat_us is not None else self.opened_us
        if self.session and since is not None and now - since >= HEARTBEAT_US:
            self.latched, self.armed, self.queued = True, False, int(self.high)
        if self.owed is not None:
            tx.append({"type": "Ack", "seq": self.owed, "t_mcu_us": now})
            self.owed = None
        strobed = False
        if rx is not None:
            strobed = self.take(rx, now, tx)
        if self.high and now - self.rose_us >= HIGH_US:
            self.high, self.fell_us = False, now
            self.queued -= 1
        if not self.high and self.armed and self.queued and now - self.fell_us >= LOW_US:
            self.high, self.rose_us = True, now
        state = self.stated(now)
        if state != self.state or now - self.state_us >= STATE_US:
            self.state, self.state_us = state, now
            tx.append(state)
        return {"adc_run": self.session, "code_word": self.word if strobed else None,
                "dose_mcu": self.high, "dose_oe": self.armed or self.high,
                "light": state["light"], "scale_index": counted, "strobe": strobed, "tx": tx}

    def take(self, rx: bytes, now: int, tx: list) -> bool:
        """A host frame answered (the note §3); whether it strobes a word."""
        def ack(seq: int) -> None:
            tx.append({"type": "Ack", "seq": seq, "t_mcu_us": now})

        def nack(seq: int, reason: str) -> None:
            tx.append({"type": "Nack", "seq": seq, "reason": reason})

        try:
            message, seq = bridge.decode(rx)
        except bridge.Malformed as broken:
            if broken.seq is not None:
                nack(broken.seq, "BAD_VERSION" if broken.kind == "bad_version" else
                     "K_RANGE" if broken.kind == "bad_arg" and broken.type == bridge.DOSE
                     else "BAD_ARG")
            return False
        kind = message["type"]
        if kind == "Hello":
            tx.append({"type": "HelloAck", "proto": self.proto, "fw": self.fw,
                       "board_rev": self.board_rev})
        elif kind == "Heartbeat":
            self.beat_us = now
            if self.session and not self.latched:
                self.armed = True
            ack(seq)
        elif kind == "Session" and message["open"]:
            if self.session:
                nack(seq, "BAD_ARG")
            else:
                self.session, self.opened_us, self.index = True, now, None
                self.armed = self.latched = False
                ack(seq)
        elif kind == "Session":
            self.session = self.armed = self.latched = False
            self.opened_us, self.queued = None, int(self.high)
            ack(seq)
        elif kind == "Code":
            self.word, self.owed = message["word"], seq
            return True
        elif kind == "Dose":
            if not self.session:
                nack(seq, "NOT_OPEN")
            elif not self.armed:
                nack(seq, "NOT_ARMED")
            elif self.queued + message["k"] > bridge.QUEUE:
                nack(seq, "QUEUE_FULL")
            else:
                self.queued += message["k"]
                ack(seq)
        else:
            nack(seq, "BAD_ARG")
        return False

    def stated(self, now: int) -> dict:
        beating = self.beat_us is not None and now - self.beat_us < HEARTBEAT_US
        recorder = self.barcode_us is not None and now - self.barcode_us < RECORDER_US
        witness = self.witness_us is not None and now - self.witness_us >= WITNESS_US
        if not beating or not recorder or self.session and (witness or self.latched):
            light = "RED_FAST"
        else:
            light = "GREEN_SLOW" if self.session and self.armed else "AMBER_IDLE"
        return {"type": "State", "armed": self.armed, "session": self.session, "hb_ok": beating,
                "recorder_ok": recorder, "witness_fault": witness, "light": light}


class Cable:
    """**`bridge.System`, with a `Board` at the other end** and a clock of its own (`now`), which
    only the port's waits and the test move (`run`). What goes wrong is set by the test: `out`, the
    cable out; `deaf`, frame types the board never hears; `mute`, frame types whose answer is lost;
    `slow`, seconds each answer to a frame type takes to come; `full`, a port taking no bytes."""

    def __init__(self, board: Board | None = None, start: float = 1000.0) -> None:
        self.board = Board() if board is None else board
        self.now = start
        self.out = self.full = False
        self.deaf: set[str] = set()
        self.mute: set[str] = set()
        self.slow: dict[str, float] = {}
        #: Whether the recorder's barcode and the scale's samples run.
        self.recorder, self.scale = True, False
        self.codes = (100, 5000)
        #: A cage's clock, moved on with the board's (`on_cage`), and whether the port's thread is
        #: held from running there.
        self.cage_clock = None
        self.asleep = False
        self._fds, self._next = set(), 3
        self._heard: deque = deque()
        self._partial = bytearray()
        self._coming: list[tuple[float, int, bytes]] = []
        self._order = 0
        self._asked: dict[int, str] = {}
        #: **Every frame the host wrote whole**, `(instant, message)`; each pulse's rise; each word
        #: strobed; and how often the port was opened.
        self.frames: list[tuple[float, dict]] = []
        self.pulses: list[float] = []
        self.words: list[int] = []
        self.opens = 0
        #: The waits in a row that found nothing to read and moved no time (`STILL_WAITS`).
        self._still = 0
        #: The clock's last instant, and the reads of it in a row at that instant (`STILL_READS`).
        self._seen, self._same = None, 0

    def clock(self) -> float:
        """The port's clock. Time moves only in `wait` and `run`, so a port that reads the clock
        this many times with none passing (a `_poll` that never waits) is a loop that never ends:
        fail it, as `wait` does, rather than let it run for hours."""
        if self.now != self._seen:
            self._seen, self._same = self.now, 0
        self._same += 1
        if self._same >= STILL_READS:
            pytest.fail(f"simulated time stood still: the port read its clock {STILL_READS} times "
                        f"with none passing, at {self.now:.4f} s: a loop that never waits")
        return self.now

    # --- bridge.System ---

    def open(self, path) -> int:
        if self.out:
            raise OSError(errno.ENOENT, "No such file or directory")
        self.opens += 1
        self._next += 1
        self._fds = {self._next}
        self._coming.clear()
        self._partial.clear()
        return self._next

    def close(self, fd: int) -> None:
        self._fds.discard(fd)

    def serial(self, path) -> str:
        return "TT-0001"

    def write(self, fd: int, data) -> int:
        if self.out or fd not in self._fds:
            raise OSError(errno.EIO, "Input/output error")
        if self.full:
            raise BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
        self._partial += bytes(data)
        while 0 in self._partial:
            end = self._partial.index(0)
            frame = bytes(self._partial[:end + 1])
            del self._partial[:end + 1]
            if len(frame) > 1:
                message, seq = bridge.decode(frame)
                self.frames.append((self.now, message))
                self._asked[seq] = message["type"]
                if message["type"] in self.deaf:
                    continue
            self._heard.append(frame)
        return len(data)

    def wait(self, fd: int, seconds: float) -> bool:
        was = self.now
        end = was + seconds
        while not self._ready() and self.now < end and not self.out:
            self._tick()
        if self.cage_clock is not None and self.now > self.cage_clock():
            self.cage_clock.advance(self.now - self.cage_clock())
        ready = self.out or self._ready()
        self._still = 0 if ready or self.now > was else self._still + 1
        if self._still >= STILL_WAITS:
            # A test's failure, not an exception the port could take for its own fault and go on.
            pytest.fail(f"the port waited {STILL_WAITS} times in a row with nothing to read and its "
                        f"clock stopped at {self.now:.4f} s: a loop that never ends")
        return ready

    def read(self, fd: int) -> bytes:
        if self.out:
            raise OSError(errno.EIO, "Input/output error")
        due = sorted(entry for entry in self._coming if entry[0] <= self.now)
        self._coming = [entry for entry in self._coming if entry[0] > self.now]
        return b"".join(frame for _, _, frame in due)

    # --- the world ---

    def run(self, seconds: float) -> None:
        """Time passing at the board, the host asleep."""
        end = self.now + seconds
        while self.now < end:
            self._tick()

    def reset(self) -> None:
        """The microcontroller restarted: the port gone under the host, and back for the next open."""
        self.board.reset()
        self._heard.clear()
        self._fds.clear()
        self._coming.clear()

    def unplug(self) -> None:
        self.reset()
        self.out = True

    def doses(self) -> int:
        """The doses asked of the bridge, each frame's count added up."""
        return sum(message["k"] for _, message in self.frames if message["type"] == "Dose")

    def sent(self, kind: str) -> list[dict]:
        return [message for _, message in self.frames if message["type"] == kind]

    def _ready(self) -> bool:
        return any(due <= self.now for due, _, _ in self._coming)

    def _tick(self) -> None:
        was = self.board.high
        count = self.board.ticks
        out = self.board.tick(self._heard.popleft() if self._heard else None,
                              barcode=self.recorder and count % 10_000 == 0,
                              drdy=self.scale and count % 40 == 0)
        self.now += TICK_US / 1e6
        if out["dose_mcu"] and not was:
            self.pulses.append(self.now)
        if out["strobe"]:
            self.words.append(out["code_word"])
        if out["scale_index"] is not None:
            self.send({"type": "Scale", "index": out["scale_index"], "ch0": self.codes[0],
                       "ch1": self.codes[1], "status": 0})
        for message in out["tx"]:
            asked = self._asked.get(message.get("seq"), "Hello" if message["type"] == "HelloAck"
                                    else "")
            if asked in self.mute:
                continue
            self.send(message, self.slow.get(asked, 0.0))

    def send(self, message: dict, after: float = 0.0) -> None:
        """One frame to the host, `after` seconds from now."""
        self._order += 1
        self._coming.append((self.now + after, self._order, bridge.encode(message, 0)))


def on_cage(cage, board: Board | None = None, **port) -> tuple[Cable, bridge.Port]:
    """**A bridge on a simulated cage's clock** (`_cage.Cage`), its port not yet open: each refresh of
    the cage's display, in a trial or between two, is the board's time passing and then one pass of
    the port's thread, which is where that thread would run. `Cable.asleep` holds the thread."""
    cable = Cable(board, start=cage.clock())
    cable.cage_clock = cage.clock
    made = bridge.Port(PATH, system=cable, clock=cable.clock, wall=cage.clock.wall, threaded=False,
                       **port)

    def passed() -> None:
        while cable.now < cage.clock():
            cable.run(min(0.1, cage.clock() - cable.now))
            if not cable.asleep:
                made.turn(0.0)
        if not cable.asleep:
            made.turn(0.0)

    display = cage.display
    wait, idle = display.wait, display.idle

    def waited() -> int:
        tick = wait()
        passed()
        return tick

    def idled() -> None:
        idle()
        passed()

    display.wait, display.idle = waited, idled
    return cable, made


class Live:
    """**A `Board` behind a pseudo-terminal, in real time** on a thread of its own: `path` is what
    `bridge.System` opens, so the port's own thread, its clock and its system calls are what run."""

    def __init__(self, board: Board | None = None) -> None:
        self.board = Board() if board is None else board
        self.frames: list[tuple[float, dict]] = []
        self.pulses = 0
        self._over = threading.Event()
        self._lock = threading.Lock()

    def __enter__(self) -> "Live":
        self._master, slave = os.openpty()
        self.path = Path(os.ttyname(slave))
        #: Held until the port has opened its own and spoken (some systems need it to keep the pair
        #: alive), and no longer: the port holds its own for itself alone, and a second holder would
        #: refuse its next open.
        self._slave = slave
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_) -> None:
        self._over.set()
        self._thread.join(5.0)
        self.unplug()

    def unplug(self) -> None:
        """The cable out: the port's end closes."""
        with self._lock:
            for fd in (self._master, self._slave):
                if fd >= 0:
                    os.close(fd)
            self._master = self._slave = -1

    def sent(self, kind: str) -> list[float]:
        return [at for at, message in self.frames if message["type"] == kind]

    def _run(self) -> None:
        start, buffer, heard, high = time.monotonic(), bytearray(), deque(), False
        while not self._over.is_set():
            time.sleep(0.0005)
            with self._lock:
                if self._master < 0:
                    return
                try:
                    if select.select([self._master], [], [], 0.0)[0]:
                        buffer += os.read(self._master, 4096)
                except OSError:
                    pass
            if self._slave >= 0 and buffer:
                with self._lock:
                    if self._slave >= 0:
                        os.close(self._slave)
                        self._slave = -1
            while 0 in buffer:
                end = buffer.index(0)
                heard.append(bytes(buffer[:end + 1]))
                del buffer[:end + 1]
                try:
                    self.frames.append((time.monotonic(), bridge.decode(heard[-1])[0]))
                except bridge.Malformed:
                    pass  # The zero that opens a link, or what a terminal not yet raw echoed.
            out = bytearray()
            while self.board.ticks * TICK_US / 1e6 < time.monotonic() - start or heard:
                now = self.board.tick(heard.popleft() if heard else None,
                                      barcode=self.board.ticks % 10_000 == 0)
                self.pulses += now["dose_mcu"] and not high
                high = now["dose_mcu"]
                for message in now["tx"]:
                    out += bridge.encode(message, 0)
            # Nothing is sent before the host has spoken: a terminal not yet made raw echoes what it
            # reads, and the port is made raw only as it opens.
            if out and self.frames:
                with self._lock:
                    if self._master >= 0:
                        try:
                            os.write(self._master, out)
                        except OSError:
                            pass


@pytest.fixture(autouse=True)
def stalls_fail_fast():
    """**A test that runs past `STALL_S` fails there**, naming the cause, instead of hanging a
    shard: an alarm in the test's own thread (the port's thread, if any, is a daemon)."""
    import signal

    if threading.current_thread() is not threading.main_thread() or not hasattr(signal, "setitimer"):
        yield
        return

    def stalled(signum, frame):
        pytest.fail(f"the bridge test ran past {STALL_S} s: a port loop that never waits or answers "
                    f"(simulated time stood still)")

    before = signal.signal(signal.SIGALRM, stalled)
    signal.setitimer(signal.ITIMER_REAL, STALL_S)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)
