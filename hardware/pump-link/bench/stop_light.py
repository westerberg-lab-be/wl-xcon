"""Send the stop light for a given time, read the board's serial numbers, or test both halves with one fiber. Linux, no other package needed.

    python3 hardware/pump-link/bench/stop_light.py                                        # list the chips and their serial numbers
    python3 hardware/pump-link/bench/stop_light.py --serial <STOP half> 0.3               # light for 0.3 s
    python3 hardware/pump-link/bench/stop_light.py --serial <STOP half> 3                 # light for 3 s: LOCKS a connected pump
    python3 hardware/pump-link/bench/stop_light.py --serial <STOP half> --dark            # end a light that was left on
    python3 hardware/pump-link/bench/stop_light.py --serial <STOP half> --loop <STATUS half>    # one fiber from STOP to STATUS, no pump: a break of 0.3 s too

The light is a serial break on interface 00 of the STOP half's CP2105; interface 01 can't hold one (Linux driver cp210x). The break is ended in every way
out that a program has: time up, an error, Ctrl-C, Ctrl-Z, Ctrl-\\, a closed terminal, `kill`. What can't be caught: `kill -9`, `kill -STOP` and a crash of
the program or the computer. The light may then stay on: pull the STOP half's USB cable, and it is dark. Stop the juice watcher first: this script takes the
same lock on the port (`flock`) and refuses while another program holds it.
With a pump on the fiber: first a HELLO that the pump counted (the watcher sends it, this script can't), then 3 s, passed only if the pump's line shows
why=stop and a lock number that isn't 0, then the unlock. With swapped fibers the light can give doses instead of a stop. The steps: docs/guide.md, "Send the light".
Tested against a stand-in for the port (tests/test_pump_link_bench.py), not yet with a real board.
"""
from __future__ import annotations

import argparse
import errno
import fcntl
import os
import signal
import sys
import termios
import time
from dataclasses import dataclass
from pathlib import Path

CHIP = ("10c4", "ea70")                                  # CP2105
STOP, STATUS = "00", "01"                                # interface of each half
TIOCSBRK, TIOCCBRK = 0x5427, 0x5428                      # Linux: break on, break off
LOCKS_AT, MOST = 2.0, 60.0                               # the pump locks after 2 s of light
# all that would end or halt a program and can be caught: Ctrl-C, Ctrl-\, Ctrl-Z, a closed terminal, `kill`, and the rarer ones
SIGNALS = (signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP, signal.SIGHUP, signal.SIGTERM, signal.SIGTTIN, signal.SIGTTOU, signal.SIGUSR1, signal.SIGUSR2,
           signal.SIGALRM, signal.SIGVTALRM, signal.SIGPROF, signal.SIGXCPU)


@dataclass(frozen=True)
class Port:
    serial: str
    interface: str
    device: str


def ports(sys_dir: Path = Path("/sys")) -> list[Port]:
    """Every serial port of every CP2105, as the kernel names them."""
    found = []
    for tty in sorted((sys_dir / "class" / "tty").glob("ttyUSB*")):
        at = (tty / "device").resolve()
        interface = next((d for d in (at, *at.parents) if (d / "bInterfaceNumber").exists()), None)
        if interface is None:
            continue
        read = lambda name, chip=interface.parent: (chip / name).read_text().strip() if (chip / name).exists() else ""  # noqa: E731
        if (read("idVendor"), read("idProduct")) == CHIP:
            found.append(Port(read("serial"), (interface / "bInterfaceNumber").read_text().strip(), f"/dev/{tty.name}"))
    return found


def pick(found: list[Port], serial: str, interface: str) -> str:
    match = [p.device for p in found if (p.serial, p.interface) == (serial, interface)]
    if len(match) != 1:
        there = ", ".join(sorted({p.serial for p in found})) or "none"
        raise SystemExit(f"{len(match)} ports with serial number {serial!r} and interface {interface}. CP2105 plugged in: {there}")
    return match[0]


def open_port(device: str, baud: int = termios.B9600) -> int:
    """8N1, raw, no flow control, and held for this program alone, with the juice watcher's own lock: an `flock` on the port, gone when the port is closed.
    Nothing is set on the port before the lock is ours."""
    held = f"{device} is held by another program, most likely the juice watcher. Stop it first. Nothing was sent."
    try:
        fd = os.open(device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    except PermissionError as e:
        raise SystemExit(f"This user may not open {device}. With the port rule installed, only the group wlx-watch may: see the guide, \"Send the light\".") from e
    except OSError as e:
        if e.errno == errno.EBUSY:
            raise SystemExit(held) from e
        raise
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise SystemExit(held) from e
        chars = termios.tcgetattr(fd)[6]
        chars[termios.VMIN], chars[termios.VTIME] = 0, 0
        termios.tcsetattr(fd, termios.TCSANOW, [0, 0, termios.CS8 | termios.CREAD | termios.CLOCAL, 0, baud, baud, chars])
    except BaseException:
        os.close(fd)
        raise
    return fd


def light(fd: int, seconds: float, ioctl=fcntl.ioctl) -> tuple[float, bool]:
    """Hold a break for `seconds` or until a signal comes. How long it was on, by this computer's clock, and whether it ran to its end.
    A signal only leaves a note, so that none, not even a second Ctrl-C, can come between the light and its end."""
    came = []
    before = {s: signal.signal(s, lambda n, _: came.append(n)) for s in SIGNALS}
    try:
        start = time.monotonic()
        try:
            ioctl(fd, TIOCSBRK)
            while not came and (left := start + seconds - time.monotonic()) > 0:
                time.sleep(min(left, 0.01))
        finally:
            dark(fd, ioctl)
        return time.monotonic() - start, not came
    finally:
        for s, handler in before.items():
            signal.signal(s, handler)


def dark(fd: int, ioctl=fcntl.ioctl) -> None:
    for left in (2, 1, 0):
        try:
            ioctl(fd, TIOCCBRK)
            return
        except OSError as e:
            if not left:
                raise SystemExit(f"THE LIGHT MAY STILL BE ON ({e}). Pull the STOP half's USB cable now.") from e
            time.sleep(0.05)


def heard(fd: int, want: int, seconds: float) -> bytes:
    got, end = b"", time.monotonic() + seconds
    while len(got) < want and time.monotonic() < end:
        try:
            got += os.read(fd, 4096)
        except BlockingIOError:
            pass
        time.sleep(0.005)
    return got


def text_passes(stop: str, status: str, baud: int) -> bool:
    text = b"pump-link loop " + bytes(range(256))
    a = open_port(stop, baud)
    try:
        b = open_port(status, baud)
        try:
            termios.tcflush(b, termios.TCIFLUSH)
            os.write(a, text)
            return heard(b, len(text), 2.0) == text
        finally:
            os.close(b)
    finally:
        os.close(a)


def loop(stop: str, status: str) -> int:
    bad = 0
    for name, baud in (("9600", termios.B9600), ("115200", termios.B115200)):
        ok = text_passes(stop, status, baud)
        bad += not ok
        print(f"text at {name}: {'arrived whole' if ok else 'FAILED'}")
    fd = open_port(stop)
    try:
        _, whole = light(fd, 0.3)
    finally:
        os.close(fd)
    if not whole:
        print("stopped early; the light is dark")
        return 1
    ok = text_passes(stop, status, termios.B9600)
    print(f"text at 9600 after a break of 0.3 s: {'arrived whole, so the light went dark again' if ok else 'FAILED'}")
    return int(bool(bad or not ok))


def seconds(text: str) -> float:
    v = float(text)
    if not 0 < v <= MOST:
        raise argparse.ArgumentTypeError(f"more than 0 and at most {MOST:g} s")
    return v


def main(argv: list[str] | None = None, sys_dir: Path = Path("/sys")) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("seconds", nargs="?", type=seconds, help="how long the light stays on")
    ap.add_argument("--serial", help="serial number of the STOP half's chip")
    ap.add_argument("--dark", action="store_true", help="only end a light that was left on")
    ap.add_argument("--loop", metavar="STATUS_SERIAL", help="one fiber from STOP to STATUS: text at 9600 and 115200, then a break")
    ap.add_argument("--yes", action="store_true", help="don't ask before --loop or a light that locks a pump")
    args = ap.parse_args(argv)
    found = ports(sys_dir)
    for p in found:
        print(f"CP2105 serial number {p.serial}, interface {p.interface}, {p.device}")
    asked = (args.seconds is not None) + args.dark + (args.loop is not None)
    if not asked:
        if not found:
            print("no CP2105 found")
        return int(not found)
    if asked > 1 or not args.serial:
        ap.error("give --serial, and one of: a time, --dark, --loop")
    device = pick(found, args.serial, STOP)
    status = pick(found, args.loop, STATUS) if args.loop is not None else ""
    if not args.dark:
        print(f"WARNING: light of {LOCKS_AT:g} s LOCKS a connected pump, and a person must unlock it there; from 50 ms it pauses it. Never during a session.")
    if status:
        if not args.yes:
            input("The fiber goes from STOP to STATUS, no pump? Enter to go on, Ctrl-C to leave: ")
        return loop(device, status)
    if args.seconds:
        if args.seconds > 1.5 and not args.yes:
            input("The pump's fiber is out? Or HELLO was just counted, and a person stands at the pump? Enter to light, Ctrl-C to leave: ")
    fd = open_port(device)
    try:
        if args.dark:
            dark(fd)
            print("dark")
            return 0
        took, whole = light(fd, args.seconds)
    finally:
        os.close(fd)
    print(f"light for {took:.2f} s{'' if whole else ', ended early'}; now dark")
    return 0 if whole else 130


if __name__ == "__main__":
    sys.exit(main())
