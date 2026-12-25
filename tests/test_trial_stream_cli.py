"""`--trial-stream` on `wlx run` and `wlx taskd`, and `wlx trial-stream-key` (wl-xlivefeed's plan,
Task 3): the flags that switch the keyed trial stream on, off by default.

What these tests pin, each from the plan's Global Constraints or a ruling:

- **Off by default**: without the flag no socket beyond `--link`'s is opened, and every session's
  stream is `trialstream.Off`.
- **The command (REP) socket stays loopback-only, and this flag never opens it**: the stream binds
  one PUB at its endpoint and, for its key's gate, one REP on ZAP's in-process address only; a
  remote stream never unlocks a remote link.
- **The key is read before anything binds** (the PI's "Require a key", 2026-12-06; separate keys,
  the controller's ruling on Task 2's review): no key, or one that will not read, is a sentence
  naming the file by its path and never its contents, with no socket made.
- **One stream for all of a `wlx taskd` service's sessions**: one publisher, `seq` unbroken.
- **The started line names the read-back endpoint and who may read**, and the help says only
  listed readers can read.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

zmq = pytest.importorskip("zmq")

import _sync  # noqa: E402
import test_service as svc  # noqa: E402
from _ports import endpoints as free_endpoints  # noqa: E402
from _rig import PATH as RIG_FILE  # noqa: E402
from _rig import RIG  # noqa: E402
from _zmq_release import _every_zmq_context_released  # noqa: E402,F401
from test_cli import _hhmm, _run_args  # noqa: E402
from test_trial_stream import _joined, _keys, _read_all, readers  # noqa: E402,F401
from wl_xcon import link as _link  # noqa: E402
from wl_xcon import service as service_module  # noqa: E402
from wl_xcon import taskd, trialstream  # noqa: E402
from wl_xcon.cli import TRIAL_STREAM_HWM, _load_allocation, main  # noqa: E402
from wl_xcon.service import Service  # noqa: E402

LOOPBACK = "tcp://127.0.0.1:0"
ZAP = "inproc://zeromq.zap.01"


# --- Helpers -------------------------------------------------------------------------------------


@pytest.fixture
def spies(monkeypatch):
    """Every socket made and every bind, by a spy on `zmq.Context.socket` and `zmq.Socket.bind`;
    every `ZmqLink` built, with its `allow_remote`; every `ZmqTrialStream` built, with its `hwm`;
    every session that ran; and every `wlx taskd` service, which serves nothing and returns."""
    seen = {"sockets": [], "binds": [], "links": [], "streams": [], "sessions": [],
            "services": []}
    real_socket, real_bind = zmq.Context.socket, zmq.Socket.bind

    def socket(self, kind, *args, **kwargs):
        seen["sockets"].append(kind)
        return real_socket(self, kind, *args, **kwargs)

    def bind(self, address):
        seen["binds"].append((self.type, address))
        return real_bind(self, address)

    monkeypatch.setattr(zmq.Context, "socket", socket)
    monkeypatch.setattr(zmq.Socket, "bind", bind)

    class _Link(_link.ZmqLink):
        def __init__(self, *args, **kwargs) -> None:
            seen["links"].append((self, kwargs.get("allow_remote")))
            super().__init__(*args, **kwargs)

    class _Stream(trialstream.ZmqTrialStream):
        def __init__(self, endpoint, *, hwm, key, **kwargs) -> None:
            seen["streams"].append((self, hwm))
            seen.setdefault("say", []).append(kwargs.get("say"))
            super().__init__(endpoint, hwm=hwm, key=key, **kwargs)

    monkeypatch.setattr("wl_xcon.link.ZmqLink", _Link)
    monkeypatch.setattr("wl_xcon.trialstream.ZmqTrialStream", _Stream)

    real_run = taskd.Session.run

    def run(self, *args, **kwargs):
        seen["sessions"].append(self)
        return real_run(self, *args, **kwargs)

    monkeypatch.setattr(taskd.Session, "run", run)

    def serve(self, stop):
        seen["services"].append(self)

    monkeypatch.setattr(Service, "serve", serve)
    return seen


def _fresh(tmp_path) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(dir=tmp_path))


def _run(tmp_path, *extra: str) -> list[str]:
    """`wlx run` of two trials of the fixation task, headless, with `extra`, its root a folder of
    its own under `tmp_path`."""
    return _run_args(_fresh(tmp_path), "--out-of-cage-at", _hhmm(), *extra)


def _taskd(tmp_path, *extra: str, link: str = f"{LOOPBACK},{LOOPBACK}") -> list[str]:
    """`wlx taskd` with `extra`, its folders of their own under `tmp_path`."""
    return svc._taskd_args(svc._folders(_fresh(tmp_path)), "--allocation", svc.ALLOCATION,
                           *extra, link=link)


def _stream(keys, endpoint: str = LOOPBACK) -> list[str]:
    return ["--trial-stream", endpoint, "--trial-stream-key", str(keys.folder / "rig.key")]


def _refused(argv: list[str]) -> str:
    with pytest.raises(SystemExit) as refused:
        main(argv)
    assert isinstance(refused.value.code, str), refused.value.code
    return refused.value.code


def _network(binds: list) -> list:
    """The binds any other host could be reached through: all but in-process ones."""
    return [(kind, address) for kind, address in binds if not address.startswith("inproc://")]


# --- Off by default ------------------------------------------------------------------------------


def test_the_flag_is_off_by_default(tmp_path, spies):
    """`wlx run --link` without `--trial-stream` opens the link's PUB and REP and nothing else,
    and its session's stream is `Off`; `wlx taskd` likewise, its service's stream `Off`."""
    assert main(_run(tmp_path, "--link", f"{LOOPBACK},{LOOPBACK}")) == 0
    assert sorted(spies["sockets"]) == sorted([zmq.PUB, zmq.REP]), spies["sockets"]
    assert spies["streams"] == []
    (session,) = spies["sessions"]
    assert isinstance(session.trial_stream, trialstream.Off)

    spies["sockets"].clear()
    assert main(_taskd(tmp_path)) == 0
    assert sorted(spies["sockets"]) == sorted([zmq.PUB, zmq.REP]), spies["sockets"]
    assert spies["streams"] == []
    (service,) = spies["services"]
    assert isinstance(service.trial_stream, trialstream.Off)


# --- The REP socket is never opened by this flag -------------------------------------------------


def test_the_rep_socket_is_never_opened_by_this_flag(tmp_path, spies):
    """**`wlx run --trial-stream` without `--link`** makes exactly one socket any other host could
    reach, a PUB at the stream's endpoint; the others are in-process alone, which nothing off
    this process can reach: its key's gate, a REP bound on ZAP's address (RFC 27), and its
    relay's PULL with the PUSH `offer` sends on (the review of 2026-12-06, I1). **With `--link`
    on loopback as well**, `ZmqLink` is built with `allow_remote=False` and its REP reads back
    127.0.0.1. **And the same for `wlx taskd`.**"""
    keys = _keys(tmp_path)
    assert main(_run(tmp_path, *_stream(keys))) == 0
    assert spies["links"] == []
    assert _network(spies["binds"]) == [(zmq.PUB, LOOPBACK)], spies["binds"]
    assert [bind for bind in spies["binds"] if bind[0] == zmq.REP] == [(zmq.REP, ZAP)]
    assert sorted(spies["sockets"]) == sorted([zmq.PUB, zmq.REP, zmq.PULL, zmq.PUSH])
    assert {kind for kind, address in spies["binds"] if address.startswith("inproc://")} == {
        zmq.REP, zmq.PULL}, "the gate's REP and the relay's PULL bind in-process alone"

    for argv in (_run(tmp_path, "--link", f"{LOOPBACK},{LOOPBACK}", *_stream(keys)),
                 _taskd(tmp_path, *_stream(keys))):
        spies["binds"].clear()
        spies["links"].clear()
        assert main(argv) == 0, argv[0]
        ((link, allow_remote),) = spies["links"]
        assert allow_remote is False, argv[0]
        assert link.rep_endpoint.startswith("tcp://127.0.0.1:"), link.rep_endpoint
        reps = sorted(address for kind, address in spies["binds"] if kind == zmq.REP)
        assert reps == sorted([LOOPBACK, ZAP]), (argv[0], spies["binds"])
        assert sorted(_network(spies["binds"])) == sorted(
            [(zmq.PUB, LOOPBACK), (zmq.REP, LOOPBACK), (zmq.PUB, LOOPBACK)]), argv[0]
    assert len(spies["streams"]) == 3


def test_a_remote_stream_does_not_unlock_a_remote_link(tmp_path, spies):
    """`--trial-stream tcp://0.0.0.0:0` beside `--link tcp://0.0.0.0:...` and no
    `--link-allow-remote` is refused with `RemoteBindRefused`'s sentence, word for word as without
    the stream, and nothing is bound: the link is refused before the stream is built."""
    keys = _keys(tmp_path)
    pub, rep = free_endpoints(2)
    remote = ",".join(endpoint.replace("127.0.0.1", "0.0.0.0") for endpoint in (pub, rep))
    for name, argv in (("run", lambda *extra: _run(tmp_path, "--link", remote, *extra)),
                       ("taskd", lambda *extra: _taskd(tmp_path, *extra, link=remote))):
        today = _refused(argv())
        assert "refusing to bind" in today and "--link-allow-remote" in today, today
        with_stream = _refused(argv(*_stream(keys, "tcp://0.0.0.0:0")))
        assert with_stream == today, name
        assert spies["streams"] == [] and spies["binds"] == [], name


def test_a_stream_on_a_link_endpoint_is_refused(tmp_path, spies):
    """The stream's endpoint, the same string as any of `--link`'s, is refused before anything
    binds, naming both flags: in `wlx run` and in `wlx taskd`."""
    keys = _keys(tmp_path)
    ends = free_endpoints(3)
    link = ",".join(ends)
    for at in ends:
        for argv in (_run(tmp_path, "--link", link, *_stream(keys, at)),
                     _taskd(tmp_path, *_stream(keys, at), link=link)):
            said = _refused(argv)
            assert "--trial-stream" in said and "--link" in said, said
            assert at in said, said
    assert spies["sockets"] == [] and spies["links"] == [] and spies["streams"] == []


def test_only_tcp_is_taken(tmp_path, spies):
    """`ipc://`, `inproc://`, an endpoint with no address, and garbage: each refused with a
    sentence, before anything binds, in both commands."""
    keys = _keys(tmp_path)
    for bad in ("ipc:///tmp/wlx-stream", "inproc://stream", "tcp://", "garbage"):
        for argv in (_run(tmp_path, *_stream(keys, bad)),
                     _taskd(tmp_path, *_stream(keys, bad))):
            said = _refused(argv)
            assert said.startswith("refused: --trial-stream takes a tcp:// endpoint"), said
            assert repr(bad) in said, said
    assert spies["sockets"] == [] and spies["streams"] == []


# --- The key, read before anything binds ---------------------------------------------------------


def test_the_key_is_read_before_anything_binds_and_refused_naming_its_file_never_its_contents(
        tmp_path, spies):
    """No `--trial-stream-key`; a file that is not there; a reader's key given as the rig's; the
    rig's key listing nobody: each a sentence, the file named by its path and its secret never
    quoted, with no socket made and no link built, in both commands."""
    keys = _keys(tmp_path)
    empty = tmp_path / "empty-rig.key"
    nobody = trialstream.make_rig_key(empty)
    secrets = [keys.rig.secret.decode(), keys.reader.secret.decode(), nobody.secret.decode()]
    cases = [
        ([], "needs --trial-stream-key PATH"),
        (["--trial-stream-key", str(tmp_path / "absent.key")], "does not exist"),
        (["--trial-stream-key", str(keys.folder / "live-pc.key")], "is a reader's key"),
        (["--trial-stream-key", str(empty)], "lists no reader"),
    ]
    for extra, expected in cases:
        for argv in (_run(tmp_path, "--link", f"{LOOPBACK},{LOOPBACK}",
                          "--trial-stream", LOOPBACK, *extra),
                     _taskd(tmp_path, "--trial-stream", LOOPBACK, *extra)):
            said = _refused(argv)
            assert expected in said, said
            if extra:
                assert extra[1] in said, said
            assert not any(secret in said for secret in secrets), said
    assert spies["sockets"] == [] and spies["links"] == [] and spies["streams"] == []


def test_a_key_or_a_high_water_mark_without_the_stream_is_refused(tmp_path, spies):
    keys = _keys(tmp_path)
    for extra, named in ((["--trial-stream-key", str(keys.folder / "rig.key")],
                          "--trial-stream-key is"),
                         (["--trial-stream-hwm", "5"], "--trial-stream-hwm is")):
        for argv in (_run(tmp_path, *extra), _taskd(tmp_path, *extra)):
            said = _refused(argv)
            assert named in said and "no --trial-stream is given" in said, said
    said = _refused(_run(tmp_path, *_stream(keys), "--trial-stream-hwm", "-1"))
    assert "--trial-stream-hwm -1 is not a number of lines" in said, said
    assert spies["sockets"] == []


# --- One stream for every session a service holds ------------------------------------------------


def test_taskd_streams_every_session_it_holds(tmp_path, readers):
    """A service given one stream opens two simulated sessions in turn, each running three trials:
    a listed reader sees all six lines, `seq` unbroken from 0, one `publisher`, and two `session`
    values, each line its own session's file's line."""
    keys = _keys(tmp_path)
    folders = svc._folders(tmp_path / "service", animals=("B", "testmonk"))
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=keys.rig) as stream:
        sub = readers(stream.endpoint, keys.reader)
        _joined(stream, sub)
        service = Service(
            rig=RIG, rig_path=RIG_FILE, subjects=folders[0], tasks=folders[1],
            allocation=_load_allocation(Path(svc.ALLOCATION)), allocation_path=svc.ALLOCATION,
            root=folders[2], link=_link.Simulated(), seed=lambda: 7, wall_clock=svc._Wall(),
            sync_box=_sync.box(folders[2]), trial_stream=stream,
        )
        sessions = []
        for animal in ("testmonk", "B"):
            svc._step(service, svc._open(animal=animal))
            sessions.append(service.session)
            assert service.session.trial_stream is stream
            frame = svc._step(service, svc._start(trials=3))
            assert frame.stop_kind == "completed", frame
            svc._step(service, svc._end())
        got = _read_all(sub, 6, within=20)
    envelopes = [json.loads(envelope) for envelope, _ in got]
    assert [envelope["seq"] for envelope in envelopes] == list(range(6))
    assert {envelope["publisher"] for envelope in envelopes} == {stream.publisher}
    ids = [session.spec.session_id for session in sessions]
    assert len(set(ids)) == 2
    assert [envelope["session"] for envelope in envelopes] == [ids[0]] * 3 + [ids[1]] * 3
    for session_id, lines in ((ids[0], got[:3]), (ids[1], got[3:])):
        written = (folders[2] / session_id / "xcon" / "trials.jsonl").read_bytes().splitlines()
        assert [line for _, line in lines] == written, session_id


# --- What is said --------------------------------------------------------------------------------


def test_the_started_line_names_the_stream(tmp_path, spies, capsys):
    """Each command's started line names the endpoint the stream bound, read back (never the
    port 0 it was given), and the readers the rig's key lists; the session or service holds that
    stream; the high-water mark is 1000 by default and `--trial-stream-hwm`'s when given."""
    keys = _keys(tmp_path, "live-pc", "laptop")
    rig_file = str(keys.folder / "rig.key")
    capsys.readouterr()
    for argv, hwm in ((_run(tmp_path, *_stream(keys)), TRIAL_STREAM_HWM),
                      (_taskd(tmp_path, *_stream(keys), "--trial-stream-hwm", "5"), 5)):
        assert main(argv) == 0, argv[0]
        out = capsys.readouterr().out
        stream, given = spies["streams"][-1]
        assert given == hwm, argv[0]
        assert stream.endpoint.startswith("tcp://127.0.0.1:") and not stream.endpoint.endswith(
            ":0")
        line = (f"trial stream: publishing each trial's line on {stream.endpoint}, readable only "
                f"by the readers {rig_file} lists: live-pc, laptop")
        assert line in " ".join(out.split()), (argv[0], out)
    assert spies["sessions"][-1].trial_stream is spies["streams"][0][0]
    assert spies["services"][-1].trial_stream is spies["streams"][1][0]
    for secret in (keys.rig.secret.decode(), keys.reader.secret.decode()):
        assert secret not in out


@pytest.mark.parametrize("kiosk", ["a demo kiosk", "a kiosk", "a kiosk, no stream"])
def test_a_kiosks_service_binds_no_trial_stream_and_says_why(tmp_path, spies, capsys, monkeypatch,
                                                              kiosk):
    """**The merge review's M3** (2026-12-12): no kiosk trial goes out on a trial stream, so a
    service that holds a kiosk binds no port for one, and leaves it to a rig service on the same
    computer. Given the flag, it says why beside its other startup lines, after the first, which a
    supervisor waits for; with no flag it says nothing of it. The stand-in for a real kiosk's
    devices is a demo kiosk's (`--kiosk` itself is refused until its camera is built)."""
    keys = _keys(tmp_path)
    stream = _stream(keys) if kiosk != "a kiosk, no stream" else []
    folder = _fresh(tmp_path)
    if kiosk == "a demo kiosk":
        argv = ["taskd", "--rig", RIG_FILE, "--demo", str(folder / "demo"), "--tasks",
                "tests/fixtures", "--allocation", svc.ALLOCATION,
                "--link", ",".join([LOOPBACK] * 4), "--demo-kiosk", "ab01", "cd02",
                "--demo-kiosk-task", "touch_task.py", *stream]
        assert main(argv) == 0
    else:
        devices = {"identity": object(), "panel": object()}
        real = service_module._run
        monkeypatch.setattr(service_module, "_run", lambda args: real(args, devices))
        assert main(_taskd(tmp_path, *stream)) == 0
    (service,) = spies["services"]
    assert service.identity is not None
    assert spies["streams"] == [] and isinstance(service.trial_stream, trialstream.Off)
    assert set(spies["sockets"]) <= {zmq.PUB, zmq.REP, zmq.PULL}
    assert len(_network(spies["binds"])) == (4 if kiosk == "a demo kiosk" else 2)
    said = [line for line in capsys.readouterr().out.splitlines() if "trial stream" in line]
    assert said == ([f"  trial stream: {service_module.KIOSK_UNSTREAMED}"] if stream else [])
    assert service_module.KIOSK_UNSTREAMED.startswith("not opened, ")


def _help(capsys, *argv: str) -> str:
    with pytest.raises(SystemExit) as shown:
        main([*argv, "--help"])
    assert shown.value.code == 0
    return " ".join(capsys.readouterr().out.split())


def test_the_help_says_only_listed_readers_can_read_the_stream(capsys):
    """The plan's Call 7, as the PI's "Require a key" replaces it: what the stream exposes, that
    only listed readers can read it, that it is off by default, and the high-water mark's default
    labeled a choice, unmeasured."""
    for command in ("run", "taskd"):
        shown = _help(capsys, command)
        for words in ("Off by default", "Read-only", "with the animal, the outcome and the fluid "
                      "given", "Only the readers listed in the rig's key file", "--link stays "
                      "loopback unless --link-allow-remote", "1000 (default, a choice, "
                      "unmeasured)", "wlx trial-stream-key rig PATH", "A kiosk's service opens none"):
            assert words in shown, (command, words)
    shown = _help(capsys, "trial-stream-key")
    assert "Only the readers the rig's key lists can read the stream" in shown
    assert "revoke it by deleting its line" in _help(capsys, "trial-stream-key", "reader")


# --- wlx trial-stream-key ------------------------------------------------------------------------


def test_the_key_command_makes_the_rigs_key_and_a_readers_never_over_one(tmp_path, capsys):
    """`wlx trial-stream-key rig PATH` and `... reader PATH --rig RIG --name NAME`: each file
    readable by its owner only, the reader listed in the rig's key, never a file overwritten nor a
    name listed twice, and no secret printed."""
    rig_file, reader_file = tmp_path / "keys" / "rig.key", tmp_path / "keys" / "live-pc.key"
    assert main(["trial-stream-key", "rig", str(rig_file)]) == 0
    assert main(["trial-stream-key", "reader", str(reader_file), "--rig", str(rig_file),
                 "--name", "live-pc"]) == 0
    out = capsys.readouterr().out
    for path in (rig_file, reader_file):
        assert path.stat().st_mode & 0o777 == 0o600, path
        assert str(path) in out
    rig, reader = trialstream.read_rig_key(rig_file), trialstream.read_reader_key(reader_file)
    assert rig.readers == (trialstream.Reader(name="live-pc", public=reader.public),)
    assert reader.rig == rig.public
    assert rig.secret.decode() not in out and reader.secret.decode() not in out

    before = rig_file.read_bytes(), reader_file.read_bytes()
    assert "already exists" in _refused(["trial-stream-key", "rig", str(rig_file)])
    assert "already exists" in _refused(["trial-stream-key", "reader", str(reader_file),
                                         "--rig", str(rig_file), "--name", "laptop"])
    assert "already" in _refused(["trial-stream-key", "reader", str(tmp_path / "keys" / "x.key"),
                                  "--rig", str(rig_file), "--name", "live-pc"])
    assert (rig_file.read_bytes(), reader_file.read_bytes()) == before
    assert not (tmp_path / "keys" / "x.key").exists()


# --- The review of 2026-12-06 (I1, M3, M5, M6) ---------------------------------------------------


def test_a_high_water_mark_of_zero_is_refused_and_never_called_no_limit(tmp_path, spies, capsys):
    """**M3.** 0 is ZeroMQ's no limit, a dead reader's every line queued for hours: refused, in
    both commands, and the help no longer offers it."""
    keys = _keys(tmp_path)
    for argv in (_run(tmp_path, *_stream(keys), "--trial-stream-hwm", "0"),
                 _taskd(tmp_path, *_stream(keys), "--trial-stream-hwm", "0")):
        said = _refused(argv)
        assert "--trial-stream-hwm 0 is not a number of lines, 1 or more" in said, said
    assert spies["sockets"] == []
    assert "no limit" not in _help(capsys, "run")


def test_the_examples_bind_the_rigs_lab_address_never_every_interface(tmp_path):
    """**I1.** `tcp://0.0.0.0` binds every interface the rig has; the help and the refusal give
    the rig's own lab address instead."""
    from wl_xcon import cli

    assert "0.0.0.0" not in cli.TRIAL_STREAM_HELP
    assert "RIG_LAB_ADDRESS" in cli.TRIAL_STREAM_HELP
    keys = _keys(tmp_path)
    said = _refused(_run(tmp_path, *_stream(keys, "garbage")))
    assert "0.0.0.0" not in said and "RIG_LAB_ADDRESS" in said, said


def test_who_read_the_stream_is_said_as_it_starts_and_as_it_closes(tmp_path, spies, capsys):
    """**M6.** Each command gives its stream a `say` that prints, so each listed reader's first
    admission reaches the command's own output; and as the stream closes, its line says who was
    admitted and how often, and how many were refused, in `wlx run` and in `wlx taskd`."""
    keys = _keys(tmp_path)
    capsys.readouterr()
    for argv, sent in ((_run(tmp_path, *_stream(keys)), "2 lines"),
                       (_taskd(tmp_path, *_stream(keys)), "0 lines")):
        assert main(argv) == 0, argv[0]
        out = " ".join(capsys.readouterr().out.split())
        assert (f"trial stream: closed; {sent} sent, 0 dropped, 0 failed; no reader was "
                f"admitted, and 0 were refused") in out, out
    assert all(callable(say) for say in spies["say"]) and len(spies["say"]) == 2
    spies["say"][0]("trial stream: reader live-pc admitted")
    assert "trial stream: reader live-pc admitted" in capsys.readouterr().out
    stream = spies["streams"][0][0]
    stream.admissions.update({"live-pc": 2, "laptop": 1})
    from wl_xcon.cli import _trial_stream_closing_words

    stream.dropped, stream.failed = 3, 1
    assert _trial_stream_closing_words(stream) == (
        "closed; 2 lines sent, 3 dropped, 1 failed; admitted laptop 1 time and live-pc 2 times, "
        "and 0 were refused")


def test_a_reader_made_on_its_own_computer_is_listed_by_its_public_key_alone(
        tmp_path, capsys, readers):
    """**M5.** The reader's secret never travels: `wlx trial-stream-key reader PATH --public-only
    --rig-public Z85`, run on the reader, makes its key there and prints only its public half;
    `wlx trial-stream-key add --rig RIG --name NAME --public Z85`, run on the rig, lists it. The
    stream then admits that reader as any other."""
    rig_file, mine = tmp_path / "rig" / "rig.key", tmp_path / "pc" / "live-pc.key"
    assert main(["trial-stream-key", "rig", str(rig_file)]) == 0
    made = capsys.readouterr().out
    import re

    (public_of_rig,) = re.findall(r"public key: '([^']{40})'", made)
    before = rig_file.read_bytes()
    assert main(["trial-stream-key", "reader", str(mine), "--public-only",
                 f"--rig-public={public_of_rig}"]) == 0
    out = capsys.readouterr().out
    reader = trialstream.read_reader_key(mine)
    assert mine.stat().st_mode & 0o777 == 0o600
    assert reader.rig.decode() == public_of_rig
    assert reader.public.decode() in out and reader.secret.decode() not in out
    assert rig_file.read_bytes() == before, "a reader made on its own computer lists nothing"
    assert f"--public='{reader.public.decode()}'" in out, out

    assert main(["trial-stream-key", "add", "--rig", str(rig_file), "--name", "live-pc",
                 f"--public={reader.public.decode()}"]) == 0
    listed = trialstream.read_rig_key(rig_file)
    assert listed.readers == (trialstream.Reader(name="live-pc", public=reader.public),)
    assert listed.secret.decode() not in capsys.readouterr().out
    with trialstream.ZmqTrialStream(LOOPBACK, hwm=1000, key=listed) as stream:
        sub = readers(stream.endpoint, reader)
        _joined(stream, sub)
        stream.offer("{}", session="s", task="t", run=0, demo=False)
        assert [line for _, line in _read_all(sub, 1, within=10)] == [b"{}"]


def test_a_reader_listed_by_its_public_key_is_refused_as_any_listing_is(tmp_path):
    """`add` refuses a key that is no CURVE key, a name taken, the rig's own key, and a key
    listed already, with the rig's file unchanged; `reader --public-only` refuses a missing or
    bad rig key and the rig-side flags beside it; `reader` without `--public-only` needs `--rig`
    and `--name`."""
    keys = _keys(tmp_path)
    rig_file = keys.folder / "rig.key"
    before = rig_file.read_bytes()
    fresh = zmq.curve_keypair()[0].decode()
    listed = keys.reader.public.decode()
    for public, name, said in (("abc", "b", "not a CURVE key"), (fresh, "live-pc", "already"),
                               (keys.rig.public.decode(), "b", "the rig's own public key"),
                               (listed, "b", "is listed already, for live-pc")):
        refused = _refused(["trial-stream-key", "add", "--rig", str(rig_file), "--name", name,
                            f"--public={public}"])
        assert said in refused, (public, refused)
    assert rig_file.read_bytes() == before
    path = str(tmp_path / "new.key")
    for extra, said in (([], "--public-only needs --rig-public"),
                        (["--rig-public=abc"], "not a CURVE key"),
                        ([f"--rig-public={fresh}", "--rig", str(rig_file)], "--public-only")):
        assert said in _refused(["trial-stream-key", "reader", path, "--public-only", *extra])
    assert "needs --rig and --name" in _refused(["trial-stream-key", "reader", path])
    assert not (tmp_path / "new.key").exists()


def test_a_key_beginning_with_a_dash_works_in_the_command_lines_the_cli_prints(
        tmp_path, capsys, monkeypatch):
    """A Z85 key may begin with "-" (about 1 in 85 do), which argparse reads as an option when
    it is a separate argument. The command lines the CLI prints for a person to copy give each
    key as `--opt='KEY'`; run as printed, parsed back as a shell would, they work for a rig key
    and a reader key that both begin with a dash."""
    import re
    import shlex

    def dashed():
        while not (pair := zmq.curve_keypair())[0].startswith(b"-"):
            pass
        return pair

    pairs = [dashed(), dashed()]
    monkeypatch.setattr(zmq, "curve_keypair", lambda: pairs.pop(0))
    rig_file, mine = tmp_path / "rig.key", tmp_path / "mine.key"
    assert main(["trial-stream-key", "rig", str(rig_file)]) == 0
    (said,) = re.findall(r"wlx (trial-stream-key reader PATH --public-only .*)$",
                         capsys.readouterr().out, re.M)
    argv = [str(mine) if word == "PATH" else word for word in shlex.split(said)]
    assert any(word.startswith("--rig-public=-") for word in argv), argv
    assert main(argv) == 0
    (said,) = re.findall(r"wlx (trial-stream-key add --rig RIG_KEY_FILE .*)$",
                         capsys.readouterr().out, re.M)
    argv = [{"RIG_KEY_FILE": str(rig_file), "NAME": "live-pc"}.get(word, word)
            for word in shlex.split(said)]
    assert any(word.startswith("--public=-") for word in argv), argv
    assert main(argv) == 0
    (listed,) = trialstream.read_rig_key(rig_file).readers
    assert listed == trialstream.Reader(name="live-pc",
                                        public=trialstream.read_reader_key(mine).public)
    assert listed.public.startswith(b"-")
