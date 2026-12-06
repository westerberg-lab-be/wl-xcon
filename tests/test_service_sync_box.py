"""**The sync box on `wlx taskd`** (XC-460; the sync box client's design §4, §5 and §6, Task 2 of
its plan): the six flags that name the box and bound each exchange, refused where they make no
sense, `Service.sync_box` built from them, the startup lines that say the box, each bound
("(default, unmeasured)" where defaulted) and its one answer to which session is open, and the idle
frame's `sync_box`.

The box is asked nothing else here: the open is Task 3's (`tests/test_service_sync_open.py`), and
the close (Task 4) and the resume (Task 5) come later. `wlx taskd` is driven through `cli.main` with its loop replaced by a Ctrl-C, as
`tests/test_service.py` drives it; a real box is the stub of `tests/test_syncbox.py`. No timing
claim: every bound here is a setting, and the one unreachable box is a closed port.
"""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest

import _sync
from _rig import PATH as RIG_FILE
from _zmq_release import _every_zmq_context_released  # noqa: F401
from test_service import (
    ALLOCATION, BY, _end, _folders, _made, _open, _Script, _start, _step, _strand, _taskd_args,
    _Wall,
)
from test_syncbox import OPENED_AT, _closed_port, _Stub
from wl_xcon import syncbox
from wl_xcon.cli import main
from wl_xcon.link import Idle, Pause, ResumeSession
from wl_xcon.service import Service

FOUR = ",".join(["tcp://127.0.0.1:0"] * 4)
#: Each of the six flags with a value it could take on a rig.
SIX = {
    "--sync-box": "127.0.0.1:8740",
    "--sync-token-file": "session-token",
    "--sync-connect-timeout": "2",
    "--sync-reply-timeout": "10",
    "--sync-attempts": "3",
    "--sync-retry-gap": "1",
}
#: The four bounds of a real box and how each default is said (design §5).
DEFAULTS = (
    "--sync-connect-timeout 2 s (default, unmeasured)",
    "--sync-reply-timeout 10 s (default, unmeasured)",
    "--sync-attempts 3 (default, unmeasured)",
    "--sync-retry-gap 1 s (default, unmeasured)",
)


@pytest.fixture
def stub():
    server = _Stub()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def token(tmp_path) -> Path:
    path = tmp_path / "session-token"
    path.write_text("a-token-for-the-test\n", encoding="utf-8")
    return path


def _served(monkeypatch) -> list:
    """`Service.serve` replaced by a Ctrl-C at once, each service that reached it kept: `wlx taskd`
    has said its startup lines by then."""
    served = []

    def serve(self, stop):
        served.append(self)
        raise KeyboardInterrupt

    monkeypatch.setattr(Service, "serve", serve)
    return served


def _never_served(monkeypatch) -> None:
    def serve(self, stop):
        raise AssertionError("wlx taskd served when it should have refused")

    monkeypatch.setattr(Service, "serve", serve)


def _rig(tmp_path, *extra) -> tuple[list[str], tuple]:
    folders = _folders(tmp_path)
    return _taskd_args(folders, "--allocation", ALLOCATION, *extra), folders


def _box_lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if "sync box" in line]


# --- the flags, refused where they make no sense --------------------------------------------------


@pytest.mark.parametrize("flag", list(SIX))
def test_taskd_refuses_a_sync_box_beside_demo(tmp_path, monkeypatch, flag):
    """§4: "A demo never asks the box ... `--demo` refuses `--sync-box`", and its other flags with
    it, each before anything is made."""
    _never_served(monkeypatch)
    demo = tmp_path / "demo"
    argv = ["taskd", "--rig", RIG_FILE, "--tasks", "tasks", "--allocation", ALLOCATION, "--link",
            FOUR, "--demo", str(demo), flag, SIX[flag]]
    with pytest.raises(SystemExit,
                       match=f"refused: {flag} cannot be given beside --demo") as refused:
        main(argv)
    assert "a demo never asks a sync box" in str(refused.value)
    assert "Nothing was made" in str(refused.value)
    assert not demo.exists()


def test_taskd_refuses_every_sync_flag_beside_demo_naming_each(tmp_path, monkeypatch):
    _never_served(monkeypatch)
    argv = ["taskd", "--rig", RIG_FILE, "--tasks", "tasks", "--allocation", ALLOCATION, "--link",
            FOUR, "--demo", str(tmp_path / "demo")]
    for flag, value in SIX.items():
        argv += [flag, value]
    with pytest.raises(SystemExit, match="refused: " + " and ".join(SIX) + " cannot be given"):
        main(argv)


def test_taskd_requires_a_token_file_beside_a_real_box(tmp_path, monkeypatch):
    """§5: `--sync-token-file` is "required beside `HOST:PORT`"; the file itself is read at every
    open and close, so one that does not exist yet is no refusal here."""
    _never_served(monkeypatch)
    argv, _ = _rig(tmp_path, "--sync-box", "127.0.0.1:8740")
    with pytest.raises(SystemExit, match="refused: --sync-box 127.0.0.1:8740 is a real box, and "
                                         "its token file is required: --sync-token-file PATH"):
        main(argv)


def test_a_real_box_whose_token_file_is_not_there_yet_still_starts(tmp_path, monkeypatch, stub):
    served = _served(monkeypatch)
    stub.answers = [(200, {"session_id": None, "opened_at": None})]
    argv, _ = _rig(tmp_path, "--sync-box", f"127.0.0.1:{stub.port}", "--sync-token-file",
                   str(tmp_path / "not-yet"))
    assert main(argv) == 130
    (service,) = served
    assert service.sync_box.token_file == tmp_path / "not-yet"


def test_a_simulated_box_refuses_a_token_file(tmp_path, monkeypatch, token):
    _never_served(monkeypatch)
    argv, _ = _rig(tmp_path, "--sync-box", "simulated", "--sync-token-file", str(token))
    with pytest.raises(SystemExit, match="refused: --sync-token-file is a real box's, and "
                                         "--sync-box simulated answers in this process"):
        main(argv)


@pytest.mark.parametrize("box", [None, "simulated"])
@pytest.mark.parametrize("flag", ["--sync-connect-timeout", "--sync-reply-timeout",
                                  "--sync-attempts", "--sync-retry-gap"])
def test_a_bound_is_refused_without_a_real_box_to_bound(tmp_path, monkeypatch, box, flag):
    """A bound with no real box would bound nothing, and a flag that does nothing would be believed
    (my call, beside the plan's `simulated` refusing `--sync-token-file`)."""
    _never_served(monkeypatch)
    argv, _ = _rig(tmp_path, *(["--sync-box", box] if box else []), flag, SIX[flag])
    with pytest.raises(SystemExit, match=f"refused: {flag} bounds a real box's exchanges"):
        main(argv)


def test_a_token_file_is_refused_with_no_box_named(tmp_path, monkeypatch, token):
    _never_served(monkeypatch)
    argv, _ = _rig(tmp_path, "--sync-token-file", str(token))
    with pytest.raises(SystemExit, match="refused: --sync-token-file is a real box's, and no "
                                         "--sync-box is named"):
        main(argv)


@pytest.mark.parametrize("address", [
    "wl-rig-sync0.local", "wl-rig-sync0.local:", ":8740", "wl-rig-sync0.local:0",
    "wl-rig-sync0.local:65536", "wl-rig-sync0.local:port", "wl-rig-sync0.local:+80",
    "wl-rig-sync0.local:٨٧٤٠", "wl rig:8740", "SIMULATED",
    # The whole-build review's M1: a host no resolver takes, a label over 63 characters or empty.
    "x" * 64 + ".local:8740", "wl-rig..local:8740",
])
def test_a_box_that_is_not_host_port_or_simulated_is_refused(tmp_path, monkeypatch, token, address):
    _never_served(monkeypatch)
    argv, _ = _rig(tmp_path, "--sync-box", address, "--sync-token-file", str(token))
    with pytest.raises(SystemExit, match="refused: --sync-box takes HOST:PORT, a port 1 to 65535, "
                                         "or simulated"):
        main(argv)


@pytest.mark.parametrize("flag,value", [
    ("--sync-connect-timeout", "0"), ("--sync-connect-timeout", "-1"),
    ("--sync-connect-timeout", "nan"), ("--sync-connect-timeout", "inf"),
    ("--sync-reply-timeout", "0"), ("--sync-reply-timeout", "nan"), ("--sync-reply-timeout", "inf"),
    ("--sync-retry-gap", "-0.5"), ("--sync-retry-gap", "nan"), ("--sync-retry-gap", "inf"),
    ("--sync-attempts", "0"), ("--sync-attempts", "-2"),
])
def test_a_bound_that_is_no_bound_is_refused_naming_its_flag(tmp_path, monkeypatch, token, flag,
                                                             value):
    _never_served(monkeypatch)
    argv, _ = _rig(tmp_path, "--sync-box", "127.0.0.1:8740", "--sync-token-file", str(token),
                   flag, value)
    with pytest.raises(SystemExit, match=f"refused: {flag} {value} is not "):
        main(argv)


def test_a_retry_gap_of_zero_is_taken(tmp_path, monkeypatch, token, stub):
    served = _served(monkeypatch)
    stub.answers = [(200, {"session_id": None, "opened_at": None})]
    argv, _ = _rig(tmp_path, "--sync-box", f"127.0.0.1:{stub.port}", "--sync-token-file",
                   str(token), "--sync-retry-gap", "0")
    assert main(argv) == 130
    assert served[0].sync_box.gap_s == 0.0


# --- the box built --------------------------------------------------------------------------------


def test_with_no_box_named_the_service_has_absent(tmp_path, monkeypatch):
    served = _served(monkeypatch)
    argv, _ = _rig(tmp_path)
    assert main(argv) == 130
    assert isinstance(served[0].sync_box, syncbox.Absent)


def test_a_service_built_with_no_box_has_absent(tmp_path):
    assert isinstance(Service(**_kwargs(_made(_folders(tmp_path)))).sync_box, syncbox.Absent)


def test_a_test_service_has_the_simulated_box(tmp_path):
    """`tests/_sync.py`: every test's rig service is built with the simulated box, minting above
    its own `--root` on its own clock, on `_sync.DAY` (Task 3), as a real box mints on its own."""
    service = _made(_folders(tmp_path))
    assert isinstance(service.sync_box, syncbox.Simulated)
    assert service.sync_box.root == service.root
    assert service.sync_box.wall_clock is _sync.on_the_day
    assert service.sync_box.open("r-1").session_id == _sync.number(1) == "2027-01-14_01"


def test_a_real_box_is_built_with_its_flags(tmp_path, monkeypatch, token, stub):
    served = _served(monkeypatch)
    stub.answers = [(200, {"session_id": None, "opened_at": None})]
    argv, _ = _rig(tmp_path, "--sync-box", f"127.0.0.1:{stub.port}", "--sync-token-file",
                   str(token), "--sync-connect-timeout", "1.5", "--sync-reply-timeout", "4",
                   "--sync-attempts", "5", "--sync-retry-gap", "0.25")
    assert main(argv) == 130
    box = served[0].sync_box
    assert isinstance(box, syncbox.Http)
    assert (box.host, box.port, box.token_file) == ("127.0.0.1", stub.port, token)
    assert (box.connect_s, box.reply_s, box.attempts, box.gap_s) == (1.5, 4.0, 5, 0.25)


def test_a_real_box_takes_the_defaults_of_section_5(tmp_path, monkeypatch, token, stub):
    served = _served(monkeypatch)
    stub.answers = [(200, {"session_id": None, "opened_at": None})]
    argv, _ = _rig(tmp_path, "--sync-box", f"127.0.0.1:{stub.port}", "--sync-token-file",
                   str(token))
    assert main(argv) == 130
    box = served[0].sync_box
    assert (box.connect_s, box.reply_s, box.attempts, box.gap_s) == (2.0, 10.0, 3, 1.0)


def test_a_simulated_box_mints_above_the_rigs_own_folders_on_the_services_wall(tmp_path,
                                                                                monkeypatch):
    served = _served(monkeypatch)
    argv, (_, _, root) = _rig(tmp_path, "--sync-box", "simulated")
    assert main(argv) == 130
    (service,) = served
    box = service.sync_box
    assert isinstance(box, syncbox.Simulated) and box.root == root
    # The box reads the service's wall, so a test's wall moves the day it mints on.
    service.wall_clock = lambda: 1_799_913_600.0
    day = datetime.date.fromtimestamp(1_799_913_600.0).isoformat()
    (root / f"{day}_03").mkdir()
    assert box.open("r-1").session_id == f"{day}_04"


def test_a_demo_service_refuses_a_box_other_than_none(tmp_path):
    """As its card and pump are the simulators always (demo mode §3.2): a demo service names no
    box, so one built with a box is refused, never quietly given one it will not ask."""
    from test_demo_service import _demo_service

    with pytest.raises(SystemExit, match="refused: a demo service names no sync box"):
        _demo_service(tmp_path, sync_box=_sync.box(tmp_path, _Wall()))
    assert isinstance(_demo_service(tmp_path / "plain").sync_box, syncbox.Absent)


# --- what it says as it starts --------------------------------------------------------------------


def test_startup_says_the_box_and_its_settings(tmp_path, monkeypatch, capsys, token, stub):
    """§5: each flag "said on its startup lines with "(default, unmeasured)" beside each default";
    and one `GET /session`, its answer said."""
    _served(monkeypatch)
    stub.answers = [(200, {"session_id": None, "opened_at": None})]
    argv, _ = _rig(tmp_path, "--sync-box", f"127.0.0.1:{stub.port}", "--sync-token-file",
                   str(token))
    assert main(argv) == 130
    lines = _box_lines(capsys.readouterr().out)
    assert lines == [
        f"  sync box: 127.0.0.1:{stub.port}, its token read from {token} at each open and close",
        "  sync box settings: " + ", ".join(DEFAULTS),
        "  sync box: no session open on it",
    ]
    assert [(seen["method"], seen["path"]) for seen in stub.seen] == [("GET", "/session")]


def test_startup_labels_only_the_defaults(tmp_path, monkeypatch, capsys, token, stub):
    _served(monkeypatch)
    stub.answers = [(200, {"session_id": None, "opened_at": None})]
    argv, _ = _rig(tmp_path, "--sync-box", f"127.0.0.1:{stub.port}", "--sync-token-file",
                   str(token), "--sync-attempts", "5", "--sync-reply-timeout", "2.5")
    assert main(argv) == 130
    (settings,) = [line for line in capsys.readouterr().out.splitlines()
                   if line.startswith("  sync box settings: ")]
    assert settings == ("  sync box settings: --sync-connect-timeout 2 s (default, unmeasured), "
                        "--sync-reply-timeout 2.5 s, --sync-attempts 5, "
                        "--sync-retry-gap 1 s (default, unmeasured)")


def test_startup_says_a_simulated_box_and_asks_it_once(tmp_path, monkeypatch, capsys):
    served = _served(monkeypatch)
    argv, _ = _rig(tmp_path, "--sync-box", "simulated")
    assert main(argv) == 130
    assert _box_lines(capsys.readouterr().out) == [
        "  sync box: simulated, in this process (--sync-box simulated): numbers minted one above "
        "this rig's own folders, for tests and development; no real box is asked",
        "  sync box: no session open on it",
    ]
    assert served[0].sync_box.asked == [("current", None)]


def test_startup_says_no_box_is_named_and_asks_none(tmp_path, monkeypatch, capsys):
    _served(monkeypatch)
    argv, _ = _rig(tmp_path)
    assert main(argv) == 130
    assert _box_lines(capsys.readouterr().out) == [
        "  sync box: none named (--sync-box), so every real session's open is refused: a session's "
        "number comes only from the box",
    ]


def test_a_demo_service_says_it_asks_no_box(tmp_path, monkeypatch, capsys):
    _served(monkeypatch)
    argv = ["taskd", "--rig", RIG_FILE, "--tasks", "tasks", "--allocation", ALLOCATION, "--link",
            FOUR, "--demo", str(tmp_path / "demo")]
    assert main(argv) == 130
    assert _box_lines(capsys.readouterr().out) == [
        "  sync box: none; a demo never asks one, its number its own",
    ]


def test_startup_warns_of_a_session_the_box_holds_that_this_rig_does_not(tmp_path, monkeypatch,
                                                                         capsys, token, stub):
    """§3, Startup: "A session open on the box that this rig has no record of is a warning: the
    next open closes it." Warned, never refused: the service serves."""
    served = _served(monkeypatch)
    stub.answers = [(200, {"session_id": "2026-12-03_04", "opened_at": OPENED_AT})]
    argv, _ = _rig(tmp_path, "--sync-box", f"127.0.0.1:{stub.port}", "--sync-token-file",
                   str(token))
    assert main(argv) == 130
    assert served, "the service did not serve"
    lines = _box_lines(capsys.readouterr().out)
    assert lines[-1] == (
        f"  warning: the sync box at 127.0.0.1:{stub.port} holds session 2026-12-03_04 open "
        f"(opened {OPENED_AT}), which this rig has no stranded session for: its close was "
        f"missed, and the next open here closes it")


def test_startup_says_the_box_holds_the_session_stranded_here(tmp_path, monkeypatch, capsys,
                                                               token, stub):
    _served(monkeypatch)
    stub.answers = [(200, {"session_id": "2027-01-13_01", "opened_at": OPENED_AT})]
    argv, (_, _, root) = _rig(tmp_path, "--sync-box", f"127.0.0.1:{stub.port}",
                              "--sync-token-file", str(token))
    _strand(root, "2027-01-13_01")
    assert main(argv) == 130
    out = capsys.readouterr().out
    assert _box_lines(out)[-1] == (
        "  sync box: session 2027-01-13_01 open on it (opened "
        f"{OPENED_AT}), the session stranded here")
    assert "warning: the sync box" not in out


def test_startup_quotes_the_boxs_words_printably(tmp_path, monkeypatch, capsys, token, stub):
    _served(monkeypatch)
    stub.answers = [(200, {"session_id": "\x1b[2J\nSTOPPED", "opened_at": "\x07"})]
    argv, _ = _rig(tmp_path, "--sync-box", f"127.0.0.1:{stub.port}", "--sync-token-file",
                   str(token))
    assert main(argv) == 130
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out and "\nSTOPPED" not in out


def test_startup_never_fails_on_a_box_that_cannot_be_reached(tmp_path, monkeypatch, capsys, token):
    """§3: a box that cannot be reached at startup is a warning line, and the service serves, so a
    stranded session's return can still be recorded."""
    served = _served(monkeypatch)
    port = _closed_port()
    argv, (_, _, root) = _rig(tmp_path, "--sync-box", f"127.0.0.1:{port}", "--sync-token-file",
                              str(token), "--sync-attempts", "1")
    _strand(root, "2027-01-13_01")
    assert main(argv) == 130
    (service,) = served
    assert [found.session_id for found in service.stranded] == ["2027-01-13_01"]
    (warning,) = [line for line in capsys.readouterr().out.splitlines()
                  if line.startswith("  warning: the sync box")]
    assert warning.startswith(
        f"  warning: the sync box at 127.0.0.1:{port} could not be asked which session is open: "
        f"the sync box at 127.0.0.1:{port} did not answer")
    assert warning.endswith("; wlx taskd serves on, and each open asks the box again")


def test_startup_never_fails_on_any_refusal_of_the_box(tmp_path, monkeypatch, capsys):
    served = _served(monkeypatch)

    def refused(self):
        raise syncbox.Refused("the simulated sync box's answer was lost (a fault for testing)")

    monkeypatch.setattr(syncbox.Simulated, "current", refused)
    argv, _ = _rig(tmp_path, "--sync-box", "simulated")
    assert main(argv) == 130 and served
    assert ("  warning: the sync box at simulated could not be asked which session is open: the "
            "simulated sync box's answer was lost (a fault for testing); wlx taskd serves on, and "
            "each open asks the box again") in capsys.readouterr().out


# --- the idle frame -----------------------------------------------------------------------------


def test_the_idle_frame_says_which_box(tmp_path, token):
    """§6: "The idle frame carries which box": `"none"`, `"simulated"` or `HOST:PORT`."""
    folders = _folders(tmp_path)
    plain = Service(**_kwargs(_made(folders)))
    assert _step(plain).sync_box == "none"

    simulated = Service(**{**_kwargs(plain), "sync_box": _sync.box(folders[2], _Wall())})
    frame = _step(simulated)
    assert isinstance(frame, Idle) and frame.sync_box == "simulated"

    named = syncbox.Http("wl-rig-sync0.local", 8740, token)
    real = Service(**{**_kwargs(plain), "sync_box": named})
    assert _step(real).sync_box == "wl-rig-sync0.local:8740"


def _kwargs(service: Service) -> dict:
    """What `service` was built with, to build another like it with a box of its own."""
    from wl_xcon.link import Simulated

    return dict(rig=service.rig, rig_path=service.rig_path, subjects=service.subjects,
                tasks=service.tasks, allocation=service.allocation,
                allocation_path=service.allocation_path, root=service.root, link=Simulated(),
                wall_clock=service.wall_clock)


def test_nothing_but_startup_asks_the_box(tmp_path):
    """Task 2 builds the box and asks it once, at startup; a service's passes with nothing sent ask
    it nothing (since Task 3 an open asks it: `tests/test_service_sync_open.py`)."""
    folders = _folders(tmp_path)
    service = Service(**{**_kwargs(_made(folders)), "sync_box": _sync.Raising()})
    for _ in range(3):
        _step(service)
    assert service.sync_box.asked == []


class _OnlyIdle(syncbox.Simulated):
    """The simulated box, **failing the test if asked while the service holds a session** (the
    design §2: the rig talks to the box only when no session is open in it). Each call is checked
    against `service`, the one asking, and recorded in `asked`."""

    def __init__(self, root: Path) -> None:
        super().__init__(root, _sync.on_the_day)
        self.service = None

    def _idle(self, verb: str) -> None:
        held = self.service.session
        assert held is None, f"the box was asked to {verb} while session {held.spec.session_id} is held"

    def open(self, request_id: str):
        self._idle("open")
        return super().open(request_id)

    def close(self, session_id: str):
        self._idle("close")
        return super().close(session_id)

    def current(self):
        self._idle("say which session is open")
        return super().current()


def test_the_box_is_never_asked_while_a_session_is_held(tmp_path):
    """The whole-build review's M6: the guarantee is structural (`taskd` never imports `syncbox`),
    so it is pinned here through every moment a session lives: an open; a run paused, and an End
    sent while paused, deferred until the run returns; an End with its return; a session held when
    `wlx taskd` stops (its fault handler's `shutdown`); and its resume by the next service. The box
    is asked at each moment it should be, and never while a session is held."""
    folders = _folders(tmp_path)
    service = _made(folders, link=_Script({3: [Pause(by=BY)], 4: [_end()]}))
    box = _OnlyIdle(service.root)
    box.service = service
    service.sync_box = box

    _step(service, _open())
    assert service.session is not None
    frame = _step(service, _start(trials=1000))
    assert isinstance(frame, Idle) and service.session is None, "paused, then ended after the run"
    _step(service, _open())
    assert isinstance(_step(service, _end()), Idle)
    _step(service, _open())
    held = service.session.spec.session_id
    service.shutdown()

    again = _made(folders)
    box.service = again
    again.sync_box = box
    resumed = _step(again, ResumeSession(by=BY, session_id=held))
    assert again.session is not None and resumed.session_id == held
    assert isinstance(_step(again, _end()), Idle)

    assert [verb for verb, _ in box.asked] == [
        "open", "close", "open", "close", "open", "current", "close"]

