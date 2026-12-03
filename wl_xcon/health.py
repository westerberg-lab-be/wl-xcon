"""What `GET /health` tells wl-works about this box (P4d-2b spec §3).

The body is `wl_preproc.contracts.protocol.HealthResponse`, schema version 1 --
`verdict`, `readings`, `actions` -- built here as plain data and contract-tested
against their model with `WLX_REQUIRE_PREPROC=1` (`tests/test_health.py`). **Pure**: a
frame, two numbers, a refusal and an endpoint in, a dict out. `wlx serve` supplies how
old the frame is, why the last one was refused if it was, and where it reads them.

**The rules are wl-preproc's, read from their source on 2026-09-26**
(`wl_preproc/contracts/protocol.py`, `docs/ops/lab-host-protocol.md`):

- A reading is plain text. `<`, `>` and `&` in a value are spelled `(lt)`, `(gt)` and
  `(amp)`, as their `plain_text` does; every label here is a constant with none.
- `unknown` is never emitted. It is wl-works' word for a host that went silent, and a
  host answering the request cannot be silent.
- `actions` is always empty: no welfare action goes through wl-works (ADR-0008).
- **Exactly one reading is featured, the most urgent** (PI, 2026-09-26, spec §3).
  wl-works' Plan 10 §4 says of more than one "the first wins", and wl-preproc emits
  exactly one for that reason. `_featured` holds the ruled order.
- **A frame this console refused is said here too** (Ruling 11, 2026-09-27; put to
  the PI at handoff). `wlx serve` hands in `View.rejected`, and a refusal makes the
  verdict `degraded` until the next frame it can read: a console that cannot read
  the session's frames cannot vouch for it, whatever its last good frame says.

**The behavioral counts are grouped here and nowhere else** (`families`), so the
browser console's Working? pane and this body show them identically (spec §3): total
trials, then every outcome that occurred with its count, by `task.Family`, and no
rollup.

**Five readings are a contract, read by key** (the rig readings design §2-§3, 2026-11-21;
the rig's appendix of the lab-host protocol, `docs/ops/lab-host-protocol-rig.md`).
wl.works attaches a running session to the animal's open ELN visit from `session`, `subject`
and `session_kind`, and offers the rig's departure from `subject` and `out_since`:

- `session` (Session): the bare session id, verbatim; `subject` (ID): the animal ID,
  `animals.animal_id` of the frame's folder name, never the folder or the Nickname, which
  never leaves the rig; `session_kind` (Kind); `task` (Task), the run's task by its declared
  name (its file's stem for a task declaring none; the paradigms design §5.9), or `no run yet`.
  All four on a `Telemetry` frame that is not `closed` and not a demo's, and none otherwise:
  with no frame, and on an `Idle` frame, `session` is absent, never a sentence wl.works would
  read as a malformed name, and what the console waits for is said in `state`.
- `out_since` (Out of cage since): the recorded departure (`Telemetry.left_cage_at`), ISO
  8601 in the host's zone with its offset, whole seconds rounded down (`iso_local`), while
  the return is not recorded; absent for a cage-side session, a demo's, and an instant
  that cannot be given, and `/health` still answers.
- **A stranded animal** (§3): on an `Idle` frame, the `subject` and `out_since` of the
  animal that left first (`_stranded_first`), and no `session`, so nothing attaches.

Every other reading is for display and is no contract; the verdict and the featured
reading do not depend on the five.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone, tzinfo
from pathlib import PurePath

from wl_xcon import animals as _names
from wl_xcon.cli import _clock
from wl_xcon.levels import task_name
from wl_xcon.link import Idle, Stranded, Telemetry
from wl_xcon.task import Family, Outcome

#: `wl_preproc.contracts.protocol.SCHEMA_VERSION`, read from their source 2026-09-26.
#: `tests/test_health.py` compares the two, so a bump on their side fails here first.
HEALTH_SCHEMA = 1

#: wl-preproc's substitutes, one per character and never one shared: `A&B` and `A<B`
#: must not render alike (their `_MARKUP_SUBSTITUTES`).
_MARKUP = (("<", "(lt)"), (">", "(gt)"), ("&", "(amp)"))


def plain_text(text: str) -> str:
    """`text` with `<`, `>` and `&` spelled out, as wl-preproc's `plain_text` does.

    Their `Reading` refuses markup in a value outright. A session id or a stop reason
    is producer-supplied text worth reporting, so it is spelled out rather than
    dropped. A second copy of their function, pinned to theirs by a contract test:
    this package cannot import wl-preproc at run time (`tests/conftest.py`).
    """
    for char, substitute in _MARKUP:
        text = text.replace(char, substitute)
    return text


def ago(seconds: float) -> str:
    """An age as a person reads it: seconds under a minute and a half, minutes under
    an hour and a half, then a clock. Formatting only; a negative age is `0 s`.

    **An age that is not a number is `unknown`** (m1). `welfare.deliver` stores a
    reward instant that is not a number rather than refusing it -- it bounds nothing,
    and a refusal would end a completed trial -- so an age built from one reaches
    here, and `int()` raised on it, taking every pane of the page with it."""
    if not math.isfinite(seconds):
        return "unknown"
    whole = max(0, int(seconds))
    if whole < 90:
        return f"{whole} s"
    if whole < 5400:
        return f"{whole // 60} min"
    return _clock(whole)


def iso_local(instant: float, zone: tzinfo | None = None) -> str | None:
    """**An instant as `out_since` gives it** (the rig readings design §2): ISO 8601 with
    its offset, to the second, e.g. `2027-01-14T09:02:00+01:00`, in `zone` -- the host's
    own when `None`, as the rig's clock shows it -- at that instant, so on the day the
    clocks go back the same wall time is told apart by its offset. **Whole seconds,
    rounded down**: earlier is the safe side for wl.works' nudge.

    `None` for an instant it cannot give -- not a finite number, or one the platform
    cannot convert (`1e20`) -- so the reading is left out and `/health` still answers
    (XC-154's class)."""
    try:
        if not math.isfinite(instant):
            return None
        moment = datetime.fromtimestamp(math.floor(instant), timezone.utc)
        return moment.astimezone(zone).isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return None


def family_key(wire: str) -> str:
    """The family an outcome's wire string belongs to, as a short key -- `hang` for a
    trial with no outcome, and `other` for a string this build's `Outcome` does not
    know, which a newer `taskd` can send. Never raises: an unknown outcome is shown,
    never dropped."""
    if wire == "hang":
        return "hang"
    try:
        return Outcome(wire).family.name.lower()
    except ValueError:
        return "other"


def families(outcomes: dict) -> list[tuple[str, str, list[tuple[str, object]]]]:
    """Every outcome that occurred, grouped by `Family`, with its count and **no
    rollup** (PI, 2026-09-26): `(key, label, [(outcome, count), ...])` in `Family`
    order, each family's outcomes in `Outcome` order, then any this build does not
    know, sorted, under `other`."""
    grouped = []
    for family in Family:
        rows = [
            (outcome.value, outcomes[outcome.value])
            for outcome in Outcome
            if outcome.family is family and outcome.value in outcomes
        ]
        if rows:
            grouped.append((family.name.lower(), family.value.capitalize(), rows))
    known = {outcome.value for outcome in Outcome}
    other = [
        (name, outcomes[name]) for name in sorted(outcomes, key=str) if name not in known
    ]
    if other:
        grouped.append(("other", "Other", other))
    return grouped


def expects_frames(frame: Telemetry | Idle | None) -> bool:
    """Whether more frames are due: the loop is running, a rig session is still
    publishing its out-of-cage clock until the return (P4d-2a), or `wlx taskd` sent it,
    which publishes between runs and while idle (the b3a-1 plan, decision 9). Only then
    is silence a stale stream. The page's stale timer runs on the same answer."""
    if frame is None:
        return False
    if isinstance(frame, Idle):
        return True
    return frame.service or frame.stop_kind is None or frame.phase == "awaiting_return"


def _stale(frame: Telemetry | Idle | None, frame_age_s: float | None, stale_after_s: float) -> bool:
    return (
        expects_frames(frame) and frame_age_s is not None and frame_age_s >= stale_after_s
    )


def _animal_stranded(frame: Idle) -> bool:
    """Whether a stranded session is an animal's: any but a demo found in a rig's demo folder
    (`Stranded.demo_folder`; demo mode, 2026-11-14), which is the test monkey's, holds up only
    another demo, and is said here as a demo's, never degrading the verdict."""
    return any(not found.demo_folder for found in frame.stranded)


def _stranded_first(frame: Idle) -> Stranded | None:
    """**The stranded animal `/health` publishes** (the rig readings design §3; the PI's
    answer to Q1, 2026-11-21): of the entries it can publish, the one that left first, a
    tie going to the first in the frame's order; `None` when there is none.

    Passed over: an entry whose record cannot be read (`left_at` `None`, its subject
    empty), one whose departure cannot be given (not finite, or past the platform's
    range: `iso_local`), a stranded demo in a rig's demo folder (`demo_folder`), a demo
    stranded anywhere (`demo`), and every entry while the service is a demo's
    (`Idle.demo`): wl.works is never offered the test monkey's time."""
    if frame.demo:
        return None
    publishable = [
        found
        for found in frame.stranded
        if found.left_at is not None
        and found.subject
        and not found.demo_folder
        and not found.demo
        and iso_local(found.left_at) is not None
    ]
    # `min` keeps the first of equal keys: the tie goes to the frame's order.
    return min(publishable, key=lambda found: found.left_at, default=None)


def verdict(
    frame: Telemetry | Idle | None,
    *,
    frame_age_s: float | None,
    stale_after_s: float,
    rejected: str | None,
) -> str:
    """Spec §3's table, first match wins:

    - ended by a fault: `down`, whatever else holds
    - a frame refused since the last one this console could read: `degraded`, at
      once (Ruling 11, 2026-09-27). `rejected` is `View.rejected`, and has no
      default so that no caller can leave it out
    - no session attached yet: `ok`
    - returned to the cage (`phase == "closed"`): `ok`, however it ended
    - the duration warning active, or no frame for `stale_after_s` while more were
      due: `degraded`
    - ended by the out-of-cage limit and not yet back: `degraded`
    - otherwise -- running normally, or ended any other way: `ok`
    - `wlx taskd` idle: `ok`; `degraded` while an animal's stranded session exists, a
      frame was refused, or the stream went quiet. A stranded demo in a rig's demo folder
      is no animal's, so it is said and degrades nothing (`_animal_stranded`)
    """
    if isinstance(frame, Idle):
        # No session: `ok`, unless a frame was refused, the stream went quiet, or an
        # animal's return is missing -- `degraded` until it is recorded, as a session
        # ended on its limit is (spec §3's table; the b3a-1 plan, decision 10).
        stale = _stale(frame, frame_age_s, stale_after_s)
        return "degraded" if rejected or stale or _animal_stranded(frame) else "ok"
    if frame is not None and frame.stop_kind == "fault":
        return "down"
    if rejected:
        return "degraded"
    if frame is None:
        return "ok"
    if frame.phase == "closed":
        return "ok"
    if frame.duration_warning or _stale(frame, frame_age_s, stale_after_s):
        return "degraded"
    if frame.stop_kind == "limit":
        return "degraded"
    return "ok"


def _state_text(frame: Telemetry | Idle) -> str:
    if isinstance(frame, Idle):
        text = "idle · no session open"
        if not frame.stranded:
            return text
        whose = "an animal's" if _animal_stranded(frame) else "a demo's"
        return f"{text} · {whose} return is not recorded"
    if frame.phase == "between_runs":
        if frame.run_index is None:
            return "between runs · no run yet"
        # A person reads runs from 1, as the page's header, pill, banner and strip give
        # them (session-levels spec §3 and §6); `run_index` counts from 0 on the wire,
        # as the record's `run` does.
        return (
            f"between runs · run {frame.run_index + 1} ended ({frame.stop_kind}): "
            f"{frame.stopped_because}"
        )
    if frame.stop_kind is None:
        # P4d-2b b2a: a paused session is running and holding -- said, so a trial
        # count standing still does not read as a stalled rig. Not a verdict.
        doing = "running" if frame.paused_at is None else "paused"
        return f"{doing} · trial {frame.trial_index} · block {'none yet' if frame.block is None else frame.block}"
    text = f"ended ({frame.stop_kind}): {frame.stopped_because}"
    if frame.phase == "awaiting_return":
        return f"{text} · awaiting the return to the cage"
    if frame.phase == "closed":
        return f"{text} · returned to the cage"
    return text


def _cage_text(frame: Telemetry) -> str:
    if frame.out_of_cage_seconds is None:
        return "cage-side, no limit"
    if frame.out_of_cage_limit_s is None:
        return _clock(frame.out_of_cage_seconds)
    return f"{_clock(frame.out_of_cage_seconds)} of {_clock(frame.out_of_cage_limit_s)}"


def _supplement_text(frame: Telemetry) -> str:
    if frame.shortfall_ml is None:
        return "unknown: the day's prior total was not supplied"
    return f"{frame.shortfall_ml:.2f} mL"


def _age_text(frame_age_s: float | None) -> str:
    if frame_age_s is None:
        return "none received"
    if not math.isfinite(frame_age_s):
        return "unknown"
    return f"{ago(frame_age_s)} ago"


def _featured(
    frame: Telemetry | Idle | None, verdict_: str, stale: bool, rejected: str | None
) -> str:
    """The one reading wl-works' home page shows: the most urgent (PI, 2026-09-26,
    spec §3) -- the warning, else the state of a session that faulted or ended on the
    limit with the animal not back, else a refused frame's reason (Ruling 11,
    2026-09-27), else a stale stream's age, else the out-of-cage time a rig session
    is bounded by, else the state."""
    if frame is None:
        return "refused" if rejected else "state"
    if isinstance(frame, Idle):
        if _animal_stranded(frame):
            return "stranded"
        # A stranded demo is featured only when nothing more urgent is.
        return ("refused" if rejected else "last_frame" if stale
                else "stranded" if frame.stranded else "state")
    if frame.duration_warning:
        return "duration_warning"
    if verdict_ == "down" or (frame.stop_kind == "limit" and frame.phase != "closed"):
        return "state"
    if rejected:
        return "refused"
    if stale:
        return "last_frame"
    if frame.out_of_cage_seconds is not None:
        return "out_of_cage"
    return "state"


def _task_named(frame: Telemetry) -> str:
    """**The task reading: the run's task by its declared name** (the paradigms design §5.9), as
    the frame's offered titles name its file (`Telemetry.offered_titles`, read with the parser),
    else its file's stem, which a task declaring none is recorded by; `no run yet` before the
    session's first run. The frame's `task` stays the file, which the page matches its pre-flight
    by."""
    if frame.task is None:
        return "no run yet"
    file = PurePath(frame.task).name
    named = next((name for shown, name, _ in frame.offered_titles if shown == file), "")
    return named or task_name(frame.task)


def readings(
    frame: Telemetry | Idle | None,
    *,
    frame_age_s: float | None,
    stale_after_s: float,
    rejected: str | None,
    endpoint: str,
) -> list[dict]:
    """The readings, in spec §3's order as the rig readings design amends it
    (2026-11-21): the contract's `session`, `subject`, `session_kind` and `task` (the
    module docstring), state, the refused frame's reason when there is one (Ruling 11),
    time out of cage, `out_since`, the duration warning when active, fluid this session,
    supplement owed, the behavioral counts, and the last frame's age. On an `Idle` frame:
    state, the refusal, the stranded sessions, and the stranded animal's `subject` and
    `out_since` (`_stranded_first`) before the last frame's age. Every value through
    `plain_text`.

    **With no frame, the state names `endpoint`**, the PUB endpoint this console reads
    (m4): that nothing has arrived there is what it knows, and that nothing is publishing
    is not. Beside a refusal something *is* sending there, so it says so, and that this
    console cannot read it (the PI's wording, 2026-09-27). It was the session reading's
    until 2026-11-21, when `session` became the bare id wl.works reads by key, absent
    with no session."""
    refused = [("refused", "Refused", rejected)] if rejected else []
    if frame is None:
        waiting = (
            "waiting for a frame this console can read · a session is sending on "
            f"{endpoint}, but in a format this console cannot read"
            if rejected
            else "waiting for the session's telemetry · no frame has arrived on "
            f"{endpoint}"
        )
        rows = [
            ("state", "State", waiting),
            *refused,
            ("last_frame", "Last frame", _age_text(frame_age_s)),
        ]
    elif isinstance(frame, Idle):
        rows = [
            ("state", "State", _state_text(frame)),
            *refused,
        ]
        if frame.stranded:
            # Each animal by its ID, as `subject` names it, and "demo" for every demo, one under
            # a rig's `--root` (`demo`) as one in its demo folder (`demo_folder`): the PI,
            # 2026-11-29, "Use the ID, mark demos" (XC-564). A demo keeps its folder's spelling,
            # `REFERENCE`: the test monkey is no animal of wl.works' and has no ID (the PI's
            # approval of the rig readings merge, 2026-11-29).
            def named(found: Stranded) -> str:
                demo = found.demo_folder or found.demo
                who = found.subject if demo else _names.animal_id(found.subject)
                return (f"{found.session_id} · {who or 'record unreadable'} · "
                        + ("demo · " if demo else "") + "return not recorded")

            rows.append(("stranded", "Stranded", " · ".join(map(named, frame.stranded))))
        first = _stranded_first(frame)
        if first is not None:
            # Q1 (the PI, 2026-11-21): the animal and its departure, and no `session`, so
            # wl.works attaches nothing and can offer the rig's time.
            rows += [
                ("subject", "ID", _names.animal_id(first.subject)),
                ("out_since", "Out of cage since", iso_local(first.left_at)),
            ]
        rows.append(("last_frame", "Last frame", _age_text(frame_age_s)))
    else:
        departed = (
            None
            if frame.demo or frame.returned_at is not None or frame.left_cage_at is None
            else iso_local(frame.left_cage_at)
        )
        rows = (
            [
                ("session", "Session", frame.session_id),
                ("subject", "ID", _names.animal_id(frame.subject)),
                ("session_kind", "Kind", frame.session_kind),
                ("task", "Task", _task_named(frame)),
            ]
            # A demo names none of them (XC-435's rule); at `closed` the session is over,
            # and wl.works' "already attached" guard covers one named after its visit.
            if not frame.demo and frame.phase != "closed"
            else []
        )
        rows += [
            ("state", "State", _state_text(frame)),
            *refused,
            ("out_of_cage", "Time out of cage", _cage_text(frame)),
        ]
        if departed is not None:
            rows.append(("out_since", "Out of cage since", departed))
        if frame.duration_warning:
            rows.append(("duration_warning", "Warning", frame.duration_warning))
        rows += [
            ("fluid_session", "Fluid this session", f"{frame.fluid_session_ml:.2f} mL"),
            ("supplement", "Supplement owed", _supplement_text(frame)),
            ("trials", "Trials", str(frame.trials)),
        ]
        if frame.trials != frame.trial_index:
            # A trial and its drummed repeats are one trial (the PI, 2026-10-18), the presentations
            # beside them (the controller's ruling I1).
            rows.append(("presentations", "Presentations", str(frame.trial_index)))
        for key, label, counted in families(frame.outcomes):
            rows.append(
                (
                    f"outcomes_{key}",
                    label,
                    " · ".join(f"{name} {count}" for name, count in counted),
                )
            )
        rows += [
            ("hangs", "Hangs", str(frame.hangs)),
            ("last_frame", "Last frame", _age_text(frame_age_s)),
        ]
    featured = _featured(
        frame,
        verdict(
            frame,
            frame_age_s=frame_age_s,
            stale_after_s=stale_after_s,
            rejected=rejected,
        ),
        _stale(frame, frame_age_s, stale_after_s),
        rejected,
    )
    return [
        {"key": key, "label": label, "value": plain_text(str(value)), "featured": key == featured}
        for key, label, value in rows
    ]


def response(
    frame: Telemetry | Idle | None,
    *,
    frame_age_s: float | None,
    stale_after_s: float,
    rejected: str | None,
    endpoint: str,
    streams: tuple[int, int] | None = None,
) -> dict:
    """The whole `/health` body: `HealthResponse`'s three fields, `actions` always
    empty. `streams` is `(open `/events` streams, the cap)`: one more reading, never
    featured, so an operator can tell a full cap from a dead link (XC-043); the body's
    fields are wl-preproc's and gain none."""
    seen = {
        "frame_age_s": frame_age_s,
        "stale_after_s": stale_after_s,
        "rejected": rejected,
    }
    rows = readings(frame, **seen, endpoint=endpoint)
    if streams is not None:
        rows.append(
            {
                "key": "streams",
                "label": "Streams",
                "value": f"{streams[0]} open of at most {streams[1]}",
                "featured": False,
            }
        )
    return {
        "verdict": verdict(frame, **seen),
        "readings": rows,
        "actions": [],
    }
