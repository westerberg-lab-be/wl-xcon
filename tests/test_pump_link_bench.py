"""hardware/pump-link/bench/stop_light.py: the right port, and a light that ends in every way out. No board: the port is a stand-in."""
from __future__ import annotations

import fcntl
import os
import signal
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hardware" / "pump-link" / "bench"))
import stop_light as sl  # noqa: E402


def plug(root: Path, bus: str, serial: str, ids=("10c4", "ea70"), first: int = 0) -> None:
    """A chip in a copy of /sys, as Linux lays it out: device, interface, tty, and a link from class/tty."""
    chip = root / "devices" / "usb1" / bus
    for i in (0, 1):
        tty = chip / f"{bus}:1.{i}" / f"ttyUSB{first + i}"
        tty.mkdir(parents=True)
        (tty.parent / "bInterfaceNumber").write_text(f"0{i}\n")
        link = root / "class" / "tty" / tty.name
        link.mkdir(parents=True)
        (link / "device").symlink_to(tty)
    for name, v in (("idVendor", ids[0]), ("idProduct", ids[1]), ("serial", serial)):
        (chip / name).write_text(v + "\n")


@pytest.fixture
def two_halves(tmp_path):
    plug(tmp_path, "1-1", "AAA", first=0)
    plug(tmp_path, "1-2", "BBB", first=2)
    plug(tmp_path, "1-3", "AAA", ids=("0403", "6001"), first=4)          # another maker's, with the same number
    return tmp_path


class Line:
    """Notes what is asked of the port; `fails` = how many times ending the break fails first."""
    def __init__(self, fails: int = 0, start_fails: bool = False):
        self.asked, self.fails, self.start_fails = [], fails, start_fails

    def __call__(self, fd, what):
        self.asked.append(what)
        if what == sl.TIOCSBRK and self.start_fails:
            raise OSError("no break")
        if what == sl.TIOCCBRK and self.fails:
            self.fails -= 1
            raise OSError("gone")


def test_the_chip_is_found_by_its_serial_number(two_halves):
    found = sl.ports(two_halves)
    assert len(found) == 4
    assert sl.pick(found, "BBB", sl.STOP) == "/dev/ttyUSB2"
    assert sl.pick(found, "AAA", sl.STATUS) == "/dev/ttyUSB1"
    with pytest.raises(SystemExit, match="AAA, BBB"):
        sl.pick(found, "CCC", sl.STOP)


def test_two_chips_with_one_number_are_refused(tmp_path):
    plug(tmp_path, "1-1", "AAA", first=0)
    plug(tmp_path, "1-2", "AAA", first=2)
    with pytest.raises(SystemExit, match="2 ports"):
        sl.pick(sl.ports(tmp_path), "AAA", sl.STOP)


def test_without_a_time_it_only_lists(two_halves, capsys, monkeypatch):
    monkeypatch.setattr(sl, "open_port", lambda *_: pytest.fail("opened a port"))
    assert sl.main([], two_halves) == 0
    assert "serial number BBB, interface 00, /dev/ttyUSB2" in capsys.readouterr().out


@pytest.mark.parametrize("args", [["3"], ["--serial", "AAA", "0"], ["--serial", "AAA", "61"], ["--serial", "AAA", "3", "--dark"], ["--serial", "AAA", "nan"]])
def test_a_wrong_order_lights_nothing(args, two_halves, monkeypatch):
    monkeypatch.setattr(sl, "open_port", lambda *_: pytest.fail("opened a port"))
    with pytest.raises(SystemExit):
        sl.main(args, two_halves)


def test_the_light_lasts_as_long_as_asked():
    line = Line()
    took, whole = sl.light(0, 0.3, line)
    assert whole and 0.3 <= took < 1.0
    assert line.asked == [sl.TIOCSBRK, sl.TIOCCBRK]


def test_ctrl_z_and_ctrl_backslash_are_among_the_signals():
    assert {signal.SIGINT, signal.SIGTSTP, signal.SIGQUIT, signal.SIGHUP, signal.SIGTERM} <= set(sl.SIGNALS)


@pytest.mark.parametrize("sig", sl.SIGNALS)
def test_a_signal_ends_the_light(sig):
    line, before = Line(), signal.getsignal(sig)

    def port(fd, what):
        if what == sl.TIOCCBRK:                                          # an impatient second one, just as the light is being ended
            os.kill(os.getpid(), sig)
        line(fd, what)
    threading.Timer(0.1, os.kill, (os.getpid(), sig)).start()
    took, whole = sl.light(0, 20, port)
    assert not whole and took < 10
    assert line.asked == [sl.TIOCSBRK, sl.TIOCCBRK]
    assert signal.getsignal(sig) == before


def test_an_error_ends_the_light(monkeypatch):
    line = Line()

    def broken(_):
        raise RuntimeError("anything")
    monkeypatch.setattr(sl.time, "sleep", broken)
    with pytest.raises(RuntimeError):
        sl.light(0, 3, line)
    assert line.asked[-1] == sl.TIOCCBRK
    line = Line(start_fails=True)                                        # even when it isn't sure that the light came on
    with pytest.raises(OSError, match="no break"):
        sl.light(0, 3, line)
    assert line.asked == [sl.TIOCSBRK, sl.TIOCCBRK]


def test_a_light_that_wont_end_is_said_aloud():
    line = Line(fails=2)
    assert sl.light(0, 0.01, line)[1] and line.asked.count(sl.TIOCCBRK) == 3
    with pytest.raises(SystemExit, match="Pull the STOP half's USB cable"):
        sl.light(0, 0.01, Line(fails=9))


def test_three_seconds_ask_first_and_warn(two_halves, capsys, monkeypatch):
    fd, lit = os.open(os.devnull, os.O_RDWR), []
    opened = []
    monkeypatch.setattr(sl, "open_port", lambda device, *_: opened.append(device) or os.dup(fd))
    monkeypatch.setattr(sl, "light", lambda _fd, s: (lit.append(s) or s, True))

    def leave(text):
        assert "HELLO was just counted" in text              # else swapped fibers turn the light into doses
        raise KeyboardInterrupt
    monkeypatch.setattr("builtins.input", leave)
    with pytest.raises(KeyboardInterrupt):
        sl.main(["--serial", "BBB", "3"], two_halves)
    assert not lit and not opened and "LOCKS a connected pump" in capsys.readouterr().out
    assert sl.main(["--serial", "BBB", "3", "--yes"], two_halves) == 0
    assert sl.main(["--serial", "BBB", "0.3"], two_halves) == 0          # a pause: warned, not asked
    assert lit == [3, 0.3] and opened == ["/dev/ttyUSB2"] * 2
    os.close(fd)


@pytest.mark.parametrize(("arrives", "code"), [(True, 0), (False, 1)])
def test_the_loop_needs_every_text(arrives, code, two_halves, monkeypatch):
    ways = []
    monkeypatch.setattr(sl, "open_port", lambda *_: os.open(os.devnull, os.O_RDWR))
    monkeypatch.setattr(sl, "text_passes", lambda *a: ways.append(a) or arrives)
    monkeypatch.setattr(sl, "light", lambda _fd, s: (s, True))
    assert sl.main(["--serial", "AAA", "--loop", "BBB", "--yes"], two_halves) == code
    assert [w[:2] for w in ways] == [("/dev/ttyUSB0", "/dev/ttyUSB3")] * 3


def test_the_loop_warns_and_asks_first(two_halves, capsys, monkeypatch):
    asked, looped = [], []

    def leave(text):
        asked.append(text)
        raise KeyboardInterrupt
    monkeypatch.setattr("builtins.input", leave)
    monkeypatch.setattr(sl, "loop", lambda *a: looped.append(a) or 0)
    with pytest.raises(KeyboardInterrupt):
        sl.main(["--serial", "AAA", "--loop", "BBB"], two_halves)
    assert not looped and "The fiber goes from STOP to STATUS, no pump?" in asked[0]
    assert "LOCKS a connected pump" in capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert sl.main(["--serial", "AAA", "--loop", "BBB"], two_halves) == 0 and len(looped) == 1


def test_a_port_that_another_program_holds_is_refused():
    """The watcher's lock (juicewatch/src/port.rs): `flock` on the port itself. Another open of it stands for another program."""
    import pty
    a, b = pty.openpty()
    name = os.ttyname(b)
    before = sl.termios.tcgetattr(b)
    watcher = os.open(name, os.O_RDWR | os.O_NOCTTY)
    fcntl.flock(watcher, fcntl.LOCK_EX | fcntl.LOCK_NB)
    with pytest.raises(SystemExit, match="held by another program"):
        sl.open_port(name)
    assert sl.termios.tcgetattr(b) == before                             # and nothing was set on it
    os.close(watcher)
    ours = sl.open_port(name)
    again = os.open(name, os.O_RDWR | os.O_NOCTTY)
    with pytest.raises(BlockingIOError):                                 # now the watcher finds it held
        fcntl.flock(again, fcntl.LOCK_EX | fcntl.LOCK_NB)
    for fd in (ours, again, a, b):
        os.close(fd)


def test_a_port_this_user_may_not_open_names_the_group(monkeypatch):
    def no(*_):
        raise PermissionError
    monkeypatch.setattr(sl.os, "open", no)
    with pytest.raises(SystemExit, match="wlx-watch"):
        sl.open_port("/dev/ttyUSB0")


def test_text_really_passes_a_line(monkeypatch):
    """Two ends of a pseudo-terminal in place of the fiber."""
    import pty
    import tty
    a, b = pty.openpty()
    tty.setraw(b)
    monkeypatch.setattr(sl, "open_port", lambda device, *_: os.dup({"stop": a, "status": b}[device]))
    os.set_blocking(b, False)
    assert sl.text_passes("stop", "status", sl.termios.B9600)
    monkeypatch.setattr(sl, "open_port", lambda device, *_: os.dup({"stop": os.open(os.devnull, os.O_WRONLY), "status": b}[device]))
    assert not sl.text_passes("stop", "status", sl.termios.B9600)
    os.close(a)
    os.close(b)
