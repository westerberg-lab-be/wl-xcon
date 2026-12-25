"""`GET /health`'s body (P4d-2b spec §3): the verdict table, the readings, and the
contract against `wl-preproc`'s own `HealthResponse`.

**The contract tests are not allowed to skip in CI.** A missing `wl-preproc`
checkout skips them locally and fails them under `WLX_REQUIRE_PREPROC=1`, the same
guard `test_gaze.py` and `test_calibration.py` use: a `/health` wl-works might refuse
is not a `/health`.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import re
import shutil
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

import _cage
import _sync
from _frames import ENDPOINT, frame, idle
from wl_xcon.levels import task_name
from wl_xcon.link import Stranded
from wl_xcon.health import (
    HEALTH_SCHEMA,
    _stranded_first,
    ago,
    expects_frames,
    families,
    family_key,
    iso_local,
    plain_text,
    readings,
    response,
    verdict,
)

_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"
try:
    from wl_xsavefile.contracts.protocol import SCHEMA_VERSION, HealthResponse
    from wl_xsavefile.contracts.protocol import plain_text as their_plain_text
except ImportError as exc:  # pragma: no cover - exercised by the CI job
    if _REQUIRED:
        raise AssertionError(
            f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable ({exc}). /health "
            f"is only useful if wl-works accepts it, and wl-preproc's HealthResponse is "
            f"the model it is checked against"
        ) from exc
    HealthResponse = None

_contract = pytest.mark.skipif(
    HealthResponse is None, reason="wl-preproc checkout not beside this repo"
)

WARNING = (
    "out_of_cage: subject 'A' has 900 s left of its 28800 s out of the cage; finish "
    "the block and start bringing the animal back"
)
LIMIT = (
    "out_of_cage: subject 'A' has been out of its cage 28801 s against a ceiling of "
    "28800"
)

#: A demo left without its return in a rig's demo folder (`--demo-root`; demo mode's XC-504).
DEMO = Stranded("demo-20261114-101010", "testmonk", 1_699_990_000.0, demo_folder=True)

#: `(frame, seconds since it arrived)` for every row of spec §3's verdict table, and
#: the absences and markup a reading must survive.
CASES = {
    "no session": (None, None),
    "idle": (idle(), 1.0),
    "stranded": (idle(stranded=(Stranded("2027-01-13_01", "B", 1_699_990_000.0),)), 1.0),
    # Demo mode (2026-11-14): a stranded demo in a rig's demo folder is the test monkey's.
    "stranded demo": (idle(stranded=(DEMO,)), 1.0),
    "stranded demo beside an animal": (
        idle(stranded=(Stranded("2027-01-13_01", "B", 1_699_990_000.0), DEMO)), 1.0),
    # Schema 11 (the b3a-2 final review, I2): the page's End tab reads the closed
    # session's summary from the idle frame; `/health` reads the frame as it did.
    "idle after a session closed": (
        idle(closed=frame(phase="closed", service=True, stop_kind="operator",
                          stopped_because="stopped by jake")),
        1.0,
    ),
    "between runs": (
        frame(phase="between_runs", service=True, run_index=0, stop_kind="completed",
              stopped_because="every block is finished"),
        1.0,
    ),
    "before the first run": (
        frame(phase="between_runs", service=True, run_index=None, block=None, task=None,
              trial_index=0, outcomes={}),
        1.0,
    ),
    "running": (frame(), 1.0),
    "warning": (frame(duration_warning=WARNING), 1.0),
    "stale": (frame(), 45.0),
    "ended by the limit": (frame(stop_kind="limit", stopped_because=LIMIT), 1.0),
    "completed": (
        frame(stop_kind="completed", stopped_because="every block is finished"),
        45.0,
    ),
    "awaiting return": (
        frame(
            stop_kind="completed",
            stopped_because="every block is finished",
            phase="awaiting_return",
        ),
        1.0,
    ),
    "returned after the limit": (
        frame(stop_kind="limit", stopped_because=LIMIT, phase="closed"),
        1.0,
    ),
    "fault": (
        frame(
            stop_kind="fault",
            stopped_because="fault, session aborted: RuntimeError: solenoid did not answer",
        ),
        1.0,
    ),
    "cage-side": (
        frame(
            deployment="cage_side",
            out_of_cage_seconds=None,
            out_of_cage_limit_s=None,
            chair_seconds=None,
        ),
        1.0,
    ),
    "markup": (
        frame(
            session_id="<b>&",
            subject="A<B>",
            task="t&t.py",
            stop_kind="operator",
            stopped_because="stopped by <script>",
        ),
        1.0,
    ),
}

EXPECTED = {
    "no session": "ok",
    "running": "ok",
    "warning": "degraded",
    "stale": "degraded",
    "ended by the limit": "degraded",
    "completed": "ok",
    "awaiting return": "ok",
    "returned after the limit": "ok",
    "fault": "down",
    "cage-side": "ok",
    "markup": "ok",
    "idle": "ok",
    "idle after a session closed": "ok",
    "stranded": "degraded",
    "stranded demo": "ok",
    "stranded demo beside an animal": "degraded",
    "between runs": "ok",
    "before the first run": "ok",
}


@pytest.fixture
def zone(monkeypatch):
    """Sets the host's zone (`TZ`) for one test, and puts this host's back after (the plan's
    Global Constraints; `tests/test_service.py`'s fixture)."""

    def to(name: str) -> None:
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield to
    monkeypatch.undo()
    time.tzset()


def _readings(case: str) -> dict:
    found, age = CASES[case]
    return {
        r["key"]: r
        for r in readings(
            found, frame_age_s=age, stale_after_s=30.0, rejected=None, endpoint=ENDPOINT
        )
    }


# --- the verdict: spec §3's table -------------------------------------------


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_verdict_follows_the_specs_table(case):
    found, age = CASES[case]

    assert (
        verdict(found, frame_age_s=age, stale_after_s=30.0, rejected=None)
        == EXPECTED[case]
    )


def test_a_rig_session_awaiting_its_return_that_goes_quiet_is_degraded():
    """Its out-of-cage clock is published once a second until the return (P4d-2a);
    silence then means nobody can see an animal that is still out."""
    awaiting, _ = CASES["awaiting return"]

    assert (
        verdict(awaiting, frame_age_s=45.0, stale_after_s=30.0, rejected=None)
        == "degraded"
    )


def test_an_ended_sessions_last_frame_is_its_last_and_never_stale():
    completed, _ = CASES["completed"]

    assert not expects_frames(completed)
    assert expects_frames(frame())
    assert not expects_frames(None)


def test_a_fault_is_down_even_after_the_return_and_beside_a_warning():
    faulted = frame(
        stop_kind="fault",
        stopped_because="fault after the loop",
        phase="closed",
        duration_warning=WARNING,
    )

    assert (
        verdict(faulted, frame_age_s=1.0, stale_after_s=30.0, rejected=None) == "down"
    )


def test_unknown_is_never_emitted():
    """`unknown` is wl-works' word for a host that went silent; a host answering the
    request cannot be silent (wl-preproc `docs/ops/lab-host-protocol.md`)."""
    for found, age in CASES.values():
        for stale_after, rejected in itertools.product((0.5, 30.0), (None, REFUSED)):
            assert verdict(
                found, frame_age_s=age, stale_after_s=stale_after, rejected=rejected
            ) in {
                "ok",
                "degraded",
                "down",
            }


# --- the readings ------------------------------------------------------------


@pytest.mark.parametrize("case", sorted(CASES))
def test_exactly_one_reading_is_featured(case):
    """wl-works' Plan 10 §4: of several featured readings, the first wins -- so this
    host features one, the most urgent (PI, 2026-09-26, spec §3)."""
    assert sum(r["featured"] for r in _readings(case).values()) == 1


@pytest.mark.parametrize(
    ("case", "key"),
    [
        ("no session", "state"),
        ("running", "out_of_cage"),
        ("warning", "duration_warning"),
        ("stale", "last_frame"),
        ("ended by the limit", "state"),
        ("fault", "state"),
        ("cage-side", "state"),
        ("idle", "state"),
        ("stranded", "stranded"),
        ("stranded demo", "stranded"),
        ("stranded demo beside an animal", "stranded"),
        ("between runs", "out_of_cage"),
    ],
)
def test_the_featured_reading_is_the_one_that_drove_the_verdict(case, key):
    featured = [k for k, r in _readings(case).items() if r["featured"]]

    assert featured == [key]


def test_the_readings_come_in_the_specs_order():
    """The rig readings design §2-§3 (2026-11-21): the contract's four first, `out_since`
    after the time out of cage; on an idle frame the stranded animal's two after the
    stranded sessions; with no frame, no contract reading at all."""
    def keys(found, rejected=None):
        return [
            r["key"]
            for r in readings(
                found, frame_age_s=2.0, stale_after_s=30.0, rejected=rejected, endpoint=ENDPOINT
            )
        ]

    assert keys(frame(), REFUSED)[:8] == [
        "session", "subject", "session_kind", "task", "state", "refused", "out_of_cage",
        "out_since",
    ]
    assert keys(idle(stranded=(Stranded("2027-01-13_01", "B", 1_699_990_000.0),)), REFUSED) == [
        "state", "refused", "stranded", "subject", "out_since", "last_frame",
    ]
    assert keys(None, REFUSED) == ["state", "refused", "last_frame"]
    assert keys(
        frame(duration_warning=WARNING, outcomes={"correct": 30, "no_fixation": 8})
    ) == [
        "session",
        "subject",
        "session_kind",
        "task",
        "state",
        "out_of_cage",
        "out_since",
        "duration_warning",
        "fluid_session",
        "supplement",
        "trials",
        "outcomes_target",
        "outcomes_no_engagement",
        "hangs",
        "last_frame",
    ]


def test_the_readings_say_what_a_person_needs_to_know(zone):
    zone("Europe/Brussels")
    values = {
        r["key"]: r["value"]
        for r in readings(
            frame(),
            frame_age_s=3.0,
            stale_after_s=30.0,
            rejected=None,
            endpoint=ENDPOINT,
        )
    }

    assert values["session"] == "2027-01-14_01"
    assert values["subject"] == "a"
    assert values["session_kind"] == "training"
    # The run's task by its declared name, its file's stem for a task declaring none, as this
    # frame's offered titles say (the paradigms design §5.9).
    assert values["task"] == "fixation_detection"
    assert values["state"] == "running · trial 40 · block session"
    assert values["out_of_cage"] == "1:23:45 of 8:00:00"
    # `_frames`' departure, 1_699_995_016.5, the half second rounded down.
    assert values["out_since"] == "2023-11-14T21:50:16+01:00"
    assert values["fluid_session"] == "1.25 mL"
    assert values["supplement"] == "188.75 mL"
    assert values["trials"] == "40"
    assert values["outcomes_target"] == "correct 30"
    assert values["outcomes_breaks"] == "fixation_break 2"
    assert values["hangs"] == "0"
    assert values["last_frame"] == "3 s ago"


def test_an_ended_session_gives_its_reason_and_where_the_animal_is():
    def state(**overrides):
        found = frame(stop_kind="completed", stopped_because="every block is finished", **overrides)
        return {
            r["key"]: r["value"]
            for r in readings(
                found,
                frame_age_s=1.0,
                stale_after_s=30.0,
                rejected=None,
                endpoint=ENDPOINT,
            )
        }["state"]

    assert state() == "ended (completed): every block is finished"
    assert state(phase="awaiting_return") == (
        "ended (completed): every block is finished · awaiting the return to the cage"
    )
    assert state(phase="closed") == (
        "ended (completed): every block is finished · returned to the cage"
    )


def test_absences_are_sentences_never_zeros():
    found = frame(
        deployment="cage_side",
        out_of_cage_seconds=None,
        out_of_cage_limit_s=None,
        shortfall_ml=None,
    )
    values = {
        r["key"]: r["value"]
        for r in readings(
            found,
            frame_age_s=None,
            stale_after_s=30.0,
            rejected=None,
            endpoint=ENDPOINT,
        )
    }

    assert values["out_of_cage"] == "cage-side, no limit"
    assert values["supplement"] == "unknown: the day's prior total was not supplied"
    assert values["last_frame"] == "none received"


def test_with_no_session_it_says_so():
    values = {
        r["key"]: r["value"]
        for r in readings(
            None, frame_age_s=None, stale_after_s=30.0, rejected=None, endpoint=ENDPOINT
        )
    }

    assert values == {
        "state": (
            "waiting for the session's telemetry · no frame has arrived on tcp://127.0.0.1:5571"
        ),
        "last_frame": "none received",
    }


# --- a refused frame (Ruling 11, 2026-09-27) --------------------------------------

#: `Hub.reject`'s reason for a schema-6 `wlx run`, with markup to be spelled out.
REFUSED = "a telemetry frame carried schema 6 <b>&"


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_refusal_degrades_the_verdict_at_once_unless_the_held_frame_faulted(case):
    """Ruling 11: a frame this console could not read means it cannot see the
    session, whatever the frame it still holds says -- `degraded` at once, not after
    `--stale-after`. A held fault stays `down`: a refusal never lowers a verdict."""
    found, age = CASES[case]

    assert verdict(found, frame_age_s=age, stale_after_s=30.0, rejected=REFUSED) == (
        "down" if EXPECTED[case] == "down" else "degraded"
    )


@pytest.mark.parametrize("case", sorted(CASES))
def test_with_a_refusal_exactly_one_reading_is_still_featured(case):
    found, age = CASES[case]
    rows = readings(
        found, frame_age_s=age, stale_after_s=30.0, rejected=REFUSED, endpoint=ENDPOINT
    )

    assert sum(r["featured"] for r in rows) == 1


@pytest.mark.parametrize(
    ("case", "key"),
    [
        ("no session", "refused"),
        ("running", "refused"),
        ("warning", "duration_warning"),
        ("stale", "refused"),
        ("ended by the limit", "state"),
        ("completed", "refused"),
        ("awaiting return", "refused"),
        ("returned after the limit", "refused"),
        ("fault", "state"),
        ("cage-side", "refused"),
        ("markup", "refused"),
    ],
)
def test_a_refusal_is_featured_after_the_warning_and_the_unreturned_state(case, key):
    """Ruling 11's place in `_featured`'s ruled order: after the duration warning
    and the state of a session that faulted or ended on the limit with the animal
    not back, and before the last frame's age -- so a stale held frame features the
    refusal, which says why no new frame is shown."""
    found, age = CASES[case]
    featured = [
        r["key"]
        for r in readings(
            found,
            frame_age_s=age,
            stale_after_s=30.0,
            rejected=REFUSED,
            endpoint=ENDPOINT,
        )
        if r["featured"]
    ]

    assert featured == [key]


def test_a_refusal_is_a_reading_after_the_state_in_plain_text():
    rows = readings(
        frame(),
        frame_age_s=1.0,
        stale_after_s=30.0,
        rejected=REFUSED,
        endpoint=ENDPOINT,
    )

    assert [r["key"] for r in rows][4:8] == [
        "state",
        "refused",
        "out_of_cage",
        "out_since",
    ]
    refused = next(r for r in rows if r["key"] == "refused")
    assert refused["label"] == "Refused"
    assert refused["value"] == "a telemetry frame carried schema 6 (lt)b(gt)(amp)"


def test_without_a_refusal_there_is_no_refused_reading():
    for found, age in CASES.values():
        keys = {
            r["key"]
            for r in readings(
                found,
                frame_age_s=age,
                stale_after_s=30.0,
                rejected=None,
                endpoint=ENDPOINT,
            )
        }
        assert "refused" not in keys


@_contract
@pytest.mark.parametrize("case", sorted(CASES))
def test_a_body_with_a_refusal_is_wl_preprocs_health_response(case):
    found, age = CASES[case]
    body = json.dumps(
        response(
            found,
            frame_age_s=age,
            stale_after_s=30.0,
            rejected=REFUSED,
            endpoint=ENDPOINT,
        )
    )

    parsed = HealthResponse.model_validate_json(body)

    assert parsed.verdict == ("down" if EXPECTED[case] == "down" else "degraded")


def test_with_no_frame_the_state_names_the_endpoint_it_reads():
    """m4: "none attached" alone could be read as "nothing is publishing", which this
    console cannot know; it names the PUB endpoint nothing has arrived on, in plain
    text like every other value. In `state` since 2026-11-21 (the rig readings design §2):
    with no frame there is no `session` reading for wl.works to read as a malformed name."""
    values = {
        r["key"]: r["value"]
        for r in readings(
            None,
            frame_age_s=None,
            stale_after_s=30.0,
            rejected=None,
            endpoint="tcp://<box>&:5571",
        )
    }

    assert values["state"] == (
        "waiting for the session's telemetry · no frame has arrived on "
        "tcp://(lt)box(gt)(amp):5571"
    )
    assert "session" not in values


def test_with_a_refusal_and_no_frame_it_never_says_nothing_arrived():
    """Something did arrive: a frame this console could not read (Ruling 11)."""
    values = {
        r["key"]: r["value"]
        for r in readings(
            None,
            frame_age_s=None,
            stale_after_s=30.0,
            rejected=REFUSED,
            endpoint="tcp://127.0.0.1:5571",
        )
    }

    # The PI's wording (2026-09-27): something is sending, so "none attached" was
    # wrong; what the console cannot do is read it.
    assert values["state"] == (
        "waiting for a frame this console can read · a session is sending on "
        "tcp://127.0.0.1:5571, but in a format this console cannot read"
    )
    assert "session" not in values


def test_markup_in_a_value_is_spelled_out_as_wl_preproc_does():
    """Review Focus 2. A session id is text an operator chose, and wl-preproc's
    `Reading` refuses markup in a value outright -- so it is spelled out, never
    dropped and never sent."""
    values = {key: r["value"] for key, r in _readings("markup").items()}

    assert (values["session"], values["subject"], values["task"]) == (
        "(lt)b(gt)(amp)", "a(lt)b(gt)", "t(amp)t"
    )
    assert values["state"] == "ended (operator): stopped by (lt)script(gt)"
    assert not any(c in "".join(values.values()) for c in "<>&")


def test_counts_are_grouped_by_family_and_never_summed():
    """No rollup (PI, 2026-09-26), and Review Focus 3: an outcome this build does not
    know is shown under Other, never dropped."""
    grouped = families(
        {"correct": 30, "early_response": 2, "no_fixation": 8, "from_a_newer_taskd": 1}
    )

    assert grouped == [
        ("target", "Target", [("correct", 30), ("early_response", 2)]),
        ("no_engagement", "No engagement", [("no_fixation", 8)]),
        ("other", "Other", [("from_a_newer_taskd", 1)]),
    ]


def test_trials_count_a_trial_and_its_drummed_repeats_once_with_presentations_beside():
    """The PI, 2026-10-18: "The console would show both: trials (200) and presentations (e.g.
    260)" (the controller's ruling I1): /health's Trials counts trials, a trial and its drummed
    repeats one, and a Presentations reading stands beside it where they differ."""
    def values(**over) -> dict:
        return {row["key"]: row["value"] for row in readings(
            frame(**over), frame_age_s=1.0, stale_after_s=30.0, rejected=None, endpoint=ENDPOINT)}

    assert (values(trials=20, trial_index=25)["trials"],
            values(trials=20, trial_index=25)["presentations"]) == ("20", "25")
    assert "presentations" not in values()


def test_the_strips_rollup_never_reaches_health():
    """The PI's one rollup -- `correct` plus `correct_reject` -- is the strip's alone
    (2026-09-26, spec §3). `/health` counts every outcome as it occurred."""
    values = {
        r["key"]: r["value"]
        for r in readings(
            frame(
                trial_index=10,
                trials=10,
                outcomes={"correct": 3, "correct_reject": 2, "no_fixation": 5},
            ),
            frame_age_s=1.0,
            stale_after_s=30.0,
            rejected=None,
            endpoint=ENDPOINT,
        )
    }

    assert values["trials"] == "10"
    assert values["outcomes_target"] == "correct 3"
    assert values["outcomes_withhold"] == "correct_reject 2"
    assert not any("correct 5" in value for value in values.values())


def test_a_wire_string_names_its_family():
    assert family_key("fixation_break") == "breaks"
    assert family_key("tracker_lost") == "rig"
    assert family_key("no_response") == "no_engagement"
    assert family_key("hang") == "hang"
    assert family_key("from_a_newer_taskd") == "other"


def test_ages_read_as_a_person_reads_them():
    assert ago(42.9) == "42 s"
    assert ago(600.0) == "10 min"
    assert ago(7200.0) == "2:00:00"
    assert ago(-3.0) == "0 s"


@pytest.mark.parametrize(
    "value", [float("nan"), float("inf"), float("-inf")], ids=["nan", "inf", "-inf"]
)
def test_an_age_that_is_not_a_number_reads_unknown(value):
    """m1: `ago` raised `ValueError` on NaN and `OverflowError` on an infinity."""
    assert ago(value) == "unknown"


@pytest.mark.parametrize(
    "value", [float("nan"), float("inf")], ids=["nan", "inf"]
)
def test_readings_survive_a_non_finite_reward_instant_and_frame_age(value):
    """m1 through `readings`: a frame whose `last_reward_at` is not a number, aged by
    a number that is not one either, still gives every reading, the age as a word."""
    values = {
        r["key"]: r["value"]
        for r in readings(
            frame(last_reward_at=value),
            frame_age_s=value,
            stale_after_s=30.0,
            rejected=None,
            endpoint=ENDPOINT,
        )
    }

    assert values["last_frame"] == "unknown"
    assert values["session"] == "2027-01-14_01"


def test_plain_text_spells_out_the_three_characters():
    assert plain_text("A&B<C>") == "A(amp)B(lt)C(gt)"


@pytest.mark.parametrize("case", sorted(CASES))
@pytest.mark.parametrize("rejected", [None, "a telemetry frame carried schema 6"])
def test_no_action_is_ever_offered(case, rejected):
    """ADR-0008: no welfare action goes through wl-works."""
    found, age = CASES[case]

    assert (
        response(
            found,
            frame_age_s=age,
            stale_after_s=30.0,
            rejected=rejected,
            endpoint=ENDPOINT,
        )[
            "actions"
        ]
        == []
    )


# --- the contract: wl-preproc's own model -------------------------------------


@_contract
@pytest.mark.parametrize("case", sorted(CASES))
def test_the_body_is_wl_preprocs_health_response(case):
    found, age = CASES[case]
    body = json.dumps(
        response(
            found, frame_age_s=age, stale_after_s=30.0, rejected=None, endpoint=ENDPOINT
        )
    )

    parsed = HealthResponse.model_validate_json(body)

    assert parsed.verdict == EXPECTED[case]
    assert parsed.actions == []


@_contract
def test_our_plain_text_is_theirs():
    for text in ("A&B", "<script>alert(1)</script>", "a>b<c&d", "plain", "", "(lt)"):
        assert plain_text(text) == their_plain_text(text), text


@_contract
def test_our_schema_version_is_theirs():
    assert HEALTH_SCHEMA == SCHEMA_VERSION


def test_a_paused_session_is_said_to_be_paused_and_is_ok():
    """P4d-2b b2a: a pause is a person's choice, not a fault, so the verdict stands;
    the state reading says it, so wl-works does not read a held trial count as a
    stalled rig."""
    found = frame(paused_at=1_700_000_030.0)
    values = {
        r["key"]: r["value"]
        for r in readings(
            found, frame_age_s=1.0, stale_after_s=30.0, rejected=None, endpoint=ENDPOINT
        )
    }

    assert values["state"] == "paused · trial 40 · block session"
    assert verdict(found, frame_age_s=1.0, stale_after_s=30.0, rejected=None) == "ok"


def test_a_service_between_runs_that_goes_quiet_is_degraded():
    """The b3a-1 plan, decision 9: a service publishes between runs and while idle, so
    silence there is a stale stream, as a running session's is."""
    for quiet in (
        frame(phase="between_runs", service=True, stop_kind="completed", stopped_because="done"),
        idle(),
    ):
        assert expects_frames(quiet)
        assert verdict(quiet, frame_age_s=45.0, stale_after_s=30.0, rejected=None) == "degraded"


def test_an_idle_frame_carrying_a_closed_summary_reads_as_idle():
    found, _ = CASES["idle after a session closed"]

    assert _readings("idle after a session closed") == _readings("idle")
    assert found.closed is not None


def test_the_readings_say_no_session_is_open_and_which_animal_is_stranded(zone):
    zone("Europe/Brussels")
    rows = {
        r["key"]: r["value"]
        for r in readings(
            idle(stranded=(Stranded("2027-01-13_01", "B<", 1.0),)),
            frame_age_s=1.0, stale_after_s=30.0, rejected=None, endpoint=ENDPOINT,
        )
    }

    assert "session" not in rows
    assert rows["state"] == "idle · no session open · an animal's return is not recorded"
    # By the ID, as `subject` (XC-564; the PI, 2026-11-29, "Use the ID, mark demos").
    assert rows["stranded"] == "2027-01-13_01 · b(lt) · return not recorded"
    assert (rows["subject"], rows["out_since"]) == ("b(lt)", "1970-01-01T01:00:01+01:00")


def test_a_rigs_stranded_demo_is_said_as_a_demos_and_degrades_nothing():
    """A stranded demo in a rig's demo folder (`Stranded.demo_folder`) holds up only another
    demo, never a real animal's open (demo mode §15, 2026-11-14), and no animal's return is
    missing: `/health` names it a demo's and leaves the verdict `ok`, featuring it only when
    nothing more urgent is. Beside an animal's stranded session the animal's words and
    `degraded` stand."""
    seen = {"frame_age_s": 1.0, "stale_after_s": 30.0, "endpoint": ENDPOINT}

    def rows(found, rejected=None):
        return {r["key"]: r for r in readings(found, rejected=rejected, **seen)}

    alone, _ = CASES["stranded demo"]
    assert rows(alone)["state"]["value"] == (
        "idle · no session open · a demo's return is not recorded"
    )
    assert rows(alone)["stranded"]["value"] == (
        "demo-20261114-101010 · testmonk · demo · return not recorded"
    )
    beside, _ = CASES["stranded demo beside an animal"]
    assert rows(beside)["state"]["value"] == (
        "idle · no session open · an animal's return is not recorded"
    )
    assert rows(beside)["stranded"]["value"] == (
        "2027-01-13_01 · b · return not recorded · "
        "demo-20261114-101010 · testmonk · demo · return not recorded"
    )
    refused = rows(alone, REFUSED)
    assert verdict(alone, frame_age_s=1.0, stale_after_s=30.0, rejected=REFUSED) == "degraded"
    assert [k for k, r in refused.items() if r["featured"]] == ["refused"]
    quiet = {r["key"]: r for r in readings(alone, frame_age_s=45.0, stale_after_s=30.0,
                                           rejected=None, endpoint=ENDPOINT)}
    assert [k for k, r in quiet.items() if r["featured"]] == ["last_frame"]


def test_between_runs_the_state_names_the_run_and_how_it_ended():
    """`run_index` 2 is the session's third run: a person reads runs from 1, as the
    page's header, pill and banner give them (session-levels spec §6)."""
    rows = {
        r["key"]: r["value"]
        for r in readings(
            frame(phase="between_runs", service=True, run_index=2, stop_kind="operator",
                  stopped_because="stopped by jake"),
            frame_age_s=1.0, stale_after_s=30.0, rejected=None, endpoint=ENDPOINT,
        )
    }

    assert rows["state"] == "between runs · run 3 ended (operator): stopped by jake"


def test_a_frame_with_no_task_yet_is_worded_not_printed_as_none():
    rows = {
        r["key"]: r["value"]
        for r in readings(
            frame(phase="between_runs", service=True, run_index=None, block=None, task=None,
                  trial_index=0, outcomes={}),
            frame_age_s=1.0, stale_after_s=30.0, rejected=None, endpoint=ENDPOINT,
        )
    }

    assert "None" not in "".join(rows.values())


# --- the readings wl.works reads by key (the rig readings design §2-§3, 2026-11-21) ---------

#: The five readings the rig's appendix makes a contract (`docs/ops/lab-host-protocol-rig.md`).
CONTRACT = ("session", "subject", "session_kind", "task", "out_since")
BRUSSELS = ZoneInfo("Europe/Brussels")
#: 2027-01-14 09:02:00 in Brussels (+01:00), the design's own example.
LEFT = 1_799_913_720.0


def _body(found, rejected=None, age=1.0) -> dict:
    return response(
        found, frame_age_s=age, stale_after_s=30.0, rejected=rejected, endpoint=ENDPOINT
    )


def _keys(body) -> dict:
    """A body's readings, key to value: a `response` body or a `readings` list."""
    rows = body["readings"] if isinstance(body, dict) else body
    return {r["key"]: r["value"] for r in rows}


def _labels(body) -> dict:
    return {r["key"]: r["label"] for r in body["readings"]}


def test_session_is_the_bare_id_and_subject_kind_and_task_are_readings_of_their_own():
    body = _body(frame(session_id="2027-01-14_01", subject="Ziggy", session_kind="piloting",
                       task="tasks/popout_search.py"))
    values = _keys(body)

    assert (values["session"], values["subject"], values["session_kind"], values["task"]) == (
        "2027-01-14_01", "ziggy", "piloting", "popout_search"
    )
    # **The task by its declared name** (the paradigms design §5.9), as the frame's offered titles
    # name its file, a renamed file's included; its stem where the file declares none.
    titled = (("popout.py", "popout_search", "Pop-out search"), ("other.py", "other", "Other"))
    assert _keys(_body(frame(task="tasks/popout.py", offered_titles=titled)))["task"] == (
        "popout_search")
    assert _keys(_body(frame(task="tasks/other_file.py", offered_titles=titled)))["task"] == (
        "other_file")
    assert _keys(_body(frame(task=None)))["task"] == "no run yet"
    assert [_labels(body)[key] for key in ("session", "subject", "session_kind", "task")] == [
        "Session", "ID", "Kind", "Task"
    ]
    assert _labels(body)["out_since"] == "Out of cage since"


def test_no_frame_an_idle_frame_and_a_closed_session_publish_no_session():
    for found in (None, idle(), frame(phase="closed")):
        for rejected in (None, REFUSED):
            values = _keys(_body(found, rejected))
            assert not {"session", "subject", "session_kind", "task"} & set(values), (found, rejected)
    assert _keys(_body(None, age=None))["state"] == (
        f"waiting for the session's telemetry · no frame has arrived on {ENDPOINT}"
    )
    assert _keys(_body(None, REFUSED, age=None))["state"] == (
        f"waiting for a frame this console can read · a session is sending on {ENDPOINT}, "
        "but in a format this console cannot read"
    )


def test_a_demo_publishes_none_of_the_five_keys():
    """XC-435's rule: "neither reading names a demo session"; the frame says `demo`."""
    out = Stranded("demo-20270114-0900", "testmonk", LEFT)
    for found in (
        frame(demo=True, left_cage_at=LEFT, returned_at=None),
        idle(demo=True, stranded=(out,)),
    ):
        assert not set(CONTRACT) & set(_keys(_body(found))), found
    # The same entry, the service not a demo's: published, so the demo is what kept it out.
    assert _keys(_body(idle(stranded=(out,))))["subject"] == "testmonk"


@pytest.mark.parametrize(
    ("instant", "expected"),
    [(LEFT, "2027-01-14T09:02:00+01:00"), (LEFT + 0.9, "2027-01-14T09:02:00+01:00"),
     (LEFT + 0.9999995, "2027-01-14T09:02:00+01:00"), (LEFT + 59.999, "2027-01-14T09:02:59+01:00"),
     (1_799_913_721.0, "2027-01-14T09:02:01+01:00")],
)
def test_out_since_is_the_departure_in_iso_8601_with_its_offset(instant, expected):
    """Whole seconds, rounded down (earlier is the safe side for a nudge), with the offset.
    `LEFT + 0.9999995` is the case `math.floor` is there for: `fromtimestamp` rounds to the
    microsecond, which carries it into the next second."""
    given = iso_local(instant, BRUSSELS)

    assert given == expected
    assert datetime.fromisoformat(given).timestamp() == math.floor(instant)


@pytest.mark.parametrize(
    ("instant", "expected"),
    [
        (1_806_193_800.0, "2027-03-28T01:30:00+01:00"),
        (1_806_197_400.0, "2027-03-28T03:30:00+02:00"),
        # The clocks go back: one wall time twice, told apart by its offset.
        (1_824_942_600.0, "2027-10-31T02:30:00+02:00"),
        (1_824_946_200.0, "2027-10-31T02:30:00+01:00"),
    ],
)
def test_out_since_on_the_days_the_clocks_change(instant, expected):
    given = iso_local(instant, BRUSSELS)

    assert given == expected
    assert datetime.fromisoformat(given).timestamp() == math.floor(instant)


def test_out_since_uses_the_hosts_zone(zone):
    zone("Europe/Brussels")
    assert _keys(_body(frame(left_cage_at=LEFT, returned_at=None)))["out_since"] == (
        "2027-01-14T09:02:00+01:00"
    )
    zone("America/New_York")
    assert _keys(_body(frame(left_cage_at=LEFT, returned_at=None)))["out_since"] == (
        "2027-01-14T03:02:00-05:00"
    )


def test_out_since_absent_after_the_return_cage_side_and_before_a_departure():
    assert "out_since" in _keys(_body(frame(left_cage_at=LEFT, returned_at=None)))
    for found in (
        frame(left_cage_at=LEFT, returned_at=LEFT + 3600.0, phase="awaiting_return",
              stop_kind="completed", stopped_because="every block is finished"),
        frame(deployment="cage_side", out_of_cage_seconds=None, out_of_cage_limit_s=None,
              chair_seconds=None, left_cage_at=None),
        frame(left_cage_at=None),
    ):
        assert "out_since" not in _keys(_body(found)), found


@pytest.mark.parametrize(
    "instant",
    [float("nan"), float("inf"), float("-inf"), 1e20, 1e18, 1e13],
    ids=["nan", "inf", "-inf", "1e20", "1e18", "1e13"],
)
def test_out_since_never_raises_on_a_bad_instant(instant):
    """XC-154's class: the key is left out and `/health` still answers, a body wl.works takes.
    The platform refuses the last three three ways (on macOS: `OverflowError`, `OSError` and
    `ValueError`, "year out of range"), and `iso_local` catches each."""
    assert iso_local(instant) is None
    assert iso_local(instant, BRUSSELS) is None
    for found in (
        frame(left_cage_at=instant, returned_at=None),
        idle(stranded=(Stranded("2027-01-13_01", "Ziggy", instant),)),
    ):
        body = _body(found)
        assert "out_since" not in _keys(body)
        if HealthResponse is not None:
            assert HealthResponse.model_validate_json(json.dumps(body)).actions == []
        elif _REQUIRED:  # pragma: no cover - the import guard above raises first
            raise AssertionError("WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable")


def test_a_stranded_animal_is_published_by_its_id_and_departure_and_nothing_attaches(zone):
    zone("Europe/Brussels")
    found = idle(stranded=(Stranded("2027-01-14_01", "Ziggy", LEFT),))
    body = _body(found)
    values = _keys(body)

    assert (values["subject"], values["out_since"]) == ("ziggy", "2027-01-14T09:02:00+01:00")
    assert not {"session", "session_kind", "task"} & set(values)
    assert body["verdict"] == "degraded"
    assert [r["key"] for r in body["readings"] if r["featured"]] == ["stranded"]
    assert values["stranded"] == "2027-01-14_01 · ziggy · return not recorded"


def test_the_stranded_line_names_the_animal_by_its_id_and_marks_a_demo():
    """XC-564, the PI's answer of 2026-11-29, "Use the ID, mark demos": the `stranded` display
    reading names each animal by its ID (`animals.animal_id`), as `subject` does beside it, never
    its folder's spelling (`Ziggy`), and **says "demo" for every demo**: one stranded under a rig's
    `--root` (`Stranded.demo`) as one in its demo folder (`demo_folder`), once for one that is
    both. **A demo is named by its ID too**, the test monkey's, `testmonk` (XC-639: every name
    leaving the rig is an animal ID; a demo kept `REFERENCE`, its folder's spelling, which gave
    none). The ordinary case is unchanged: an animal whose folder is its ID, and a record that
    cannot be read."""

    def line(*found):
        return _keys(_body(idle(stranded=found)))["stranded"]

    assert line(Stranded("2027-01-14_01", "Ziggy", LEFT)) == (
        "2027-01-14_01 · ziggy · return not recorded")
    assert line(Stranded("2027-01-14_01", "Ziggy", LEFT))[len("2027-01-14_01 · "):].startswith(
        _keys(_body(idle(stranded=(Stranded("2027-01-14_01", "Ziggy", LEFT),))))["subject"])
    assert line(Stranded("demo-20270114-0900", "testmonk", LEFT, demo=True)) == (
        "demo-20270114-0900 · testmonk · demo · return not recorded")
    assert line(Stranded("demo-20270114-0900", "testmonk", LEFT, demo=True,
                         demo_folder=True)) == (
        "demo-20270114-0900 · testmonk · demo · return not recorded")
    assert line(Stranded("demo-20270114-0800", "testmonk", LEFT, demo_folder=True)) == (
        "demo-20270114-0800 · testmonk · demo · return not recorded")
    assert line(Stranded("demo-20270114-0700", "TestMonk", LEFT, demo=True)) == (
        "demo-20270114-0700 · testmonk · demo · return not recorded")
    assert line(Stranded("2027-01-14_02", "nala", LEFT)) == (
        "2027-01-14_02 · nala · return not recorded")
    assert line(Stranded("2027-01-14_03", "", None)) == (
        "2027-01-14_03 · record unreadable · return not recorded")


def test_of_two_stranded_animals_the_first_to_leave_is_published():
    nala = Stranded("2027-01-14_01", "Nala", 1_799_913_000.0)
    ziggy = Stranded("2027-01-14_02", "Ziggy", LEFT)
    for order in ((nala, ziggy), (ziggy, nala)):
        values = _keys(_body(idle(stranded=order)))
        assert (values["subject"], values["out_since"]) == (
            "nala", iso_local(1_799_913_000.0)
        ), order


def test_a_stranded_entry_that_cannot_be_published_is_passed_over():
    """Review Focus 3: an unreadable record, a departure that is not finite or past the
    platform's range, an entry with no animal, a stranded demo in a rig's demo folder and a demo
    found anywhere, each beside Ziggy's good one and each earlier: Ziggy is published, and
    `/health` answers. A tie goes to the first in the frame's order."""
    ziggy = Stranded("2027-01-14_05", "Ziggy", LEFT)
    unpublishable = (
        Stranded("2027-01-14_01", "", None),
        # No departure with an animal named: `left_at` alone keeps it out.
        Stranded("2027-01-14_09", "Nala", None),
        Stranded("2027-01-14_02", "Nala", float("nan")),
        Stranded("2027-01-14_03", "Nala", float("-inf")),
        Stranded("2027-01-14_04", "Nala", -1e20),
        Stranded("2027-01-14_06", "", 1_799_000_000.0),
        Stranded("demo-20270114-0800", "testmonk", 1_799_000_000.0, demo_folder=True),
        Stranded("2027-01-14_07", "Nala", 1_799_000_000.0, demo=True),
    )
    for one in unpublishable:
        for order in ((one, ziggy), (ziggy, one)):
            values = _keys(_body(idle(stranded=order)))
            assert (values["subject"], values["out_since"]) == ("ziggy", iso_local(LEFT)), one
    alone = _keys(_body(idle(stranded=unpublishable)))
    assert "subject" not in alone and "out_since" not in alone
    assert _stranded_first(idle(stranded=unpublishable)) is None

    nala = Stranded("2027-01-14_08", "Nala", LEFT)
    assert _stranded_first(idle(stranded=(nala, ziggy))) is nala
    assert _stranded_first(idle(stranded=(ziggy, nala))) is ziggy
    assert _keys(_body(idle(stranded=(nala, ziggy))))["subject"] == "nala"


def test_a_stranded_animal_after_a_restart_reaches_health_through_the_service(tmp_path, zone):
    """The path, not the piece: a session whose `welfare_notes.jsonl` has a departure and no
    return, a `Service` started over its `--root`, the idle frame it publishes read back off
    the wire, and `/health`'s body from it."""
    from _rig import PATH as RIG_FILE
    from _rig import RIG
    from wl_xcon.actor import Box
    from wl_xcon.cli import _load_allocation
    from wl_xcon.link import Simulated, decode, encode
    from wl_xcon.record import welfare_note
    from wl_xcon.service import Service

    zone("Europe/Brussels")
    subjects, tasks, root = tmp_path / "subjects", tmp_path / "tasks", tmp_path / "sessions"
    bounds = Path("tasks/eight_hour_bounds.py").read_text()
    for animal in ("testmonk", "Ziggy"):
        (subjects / animal).mkdir(parents=True)
        (subjects / animal / "bounds.py").write_text(
            bounds.replace('subject="testmonk"', f'subject="{animal}"')
        )
    shutil.copy("tasks/reference_subject.py", subjects / "testmonk" / "settings.py")
    tasks.mkdir()
    shutil.copy("tasks/fixation_detection.py", tasks / "fixation_detection.py")
    directory = root / "2027-01-14_01" / "xcon"
    directory.mkdir(parents=True)
    welfare_note(directory, kind="departure", subject="Ziggy", was=LEFT, now=LEFT, reason="",
                 by=Box("jake"), how="t", recorded_at=LEFT)
    service = Service(
        rig=RIG, rig_path=RIG_FILE, subjects=subjects, tasks=tasks,
        allocation=_load_allocation(Path("tasks/allocation.py")),
        allocation_path="tasks/allocation.py", root=root, link=Simulated(),
        seed=lambda: 7, wall_clock=lambda: LEFT + 3600.0,
        sync_box=_sync.box(root),
    )
    service.step()
    published = decode(encode(service.link.published[-1]))
    row = json.loads((directory / "welfare_notes.jsonl").read_text().splitlines()[0])

    values = _keys(_body(published))

    assert (values["subject"], values["out_since"]) == ("ziggy", iso_local(row["now"]))
    assert values["out_since"] == "2027-01-14T09:02:00+01:00"
    assert "session" not in values


# --- wl.works' own attach, ported (the plan's call 3) -----------------------------------------

#: wl.works' `SESSION_NAME`, `^\d{4}-\d{2}-\d{2}_\d{2}$` in JavaScript, where `\d` is ASCII
#: only: `re.ASCII` keeps Python's `\d` to the same ten digits.
_SESSION_NAME = re.compile(r"\d{4}-\d{2}-\d{2}_\d{2}", re.ASCII)


def _decide_attach(readings, kinds_known=("training", "piloting", "recording")):
    """`decideAttach`, wl.works' `src/features/lab-hosts/attach-decision.ts` at its `origin/main`
    `d947a9a33dc2d6b62e45f405881932f92bb53b9d` (read 2026-11-21), line for line: each reading
    by key, trimmed, an empty one absent; `kinds_known` its `SESSION_KINDS`
    (`src/db/schema/welfare.ts:321`). Test code only: no run-time tie to wl.works."""
    def get(key):
        value = next((r["value"].strip() for r in readings if r["key"] == key), None)
        return None if value in (None, "") else value
    name = get("session")
    if name is None:
        return {"act": "none"}
    if not _SESSION_NAME.fullmatch(name):
        return {"act": "say", "outcome": "malformed", "raw": name}
    subject = get("subject")
    if subject is None:
        return {"act": "say", "outcome": "no-subject", "name": name}
    raw_kind = get("session_kind")
    kind = raw_kind if raw_kind in kinds_known else None
    return {"act": "attach", "name": name, "subject": subject, "kind": kind, "rawKind": raw_kind}


def _r(key: str, value: str) -> dict:
    return {"key": key, "label": key, "value": value, "featured": False}


def test_wl_works_attach_reads_our_body():
    """Call 3: first `decideAttach`'s own seven cases (`tests/unit/lab-host-attach-decision.test.ts`
    lines 10-36 at `d947a9a3`), so the port is theirs; then our bodies through it. A running
    session attaches, by its bare id, the animal ID and its kind; nothing else attaches."""
    decide = lambda *rows: _decide_attach(list(rows))  # noqa: E731
    name = "2026-11-20_01"
    assert decide(_r("state", "idle")) == {"act": "none"}
    assert decide(_r("session", "2026-11-20_01 · Ziggy · fixation")) == {
        "act": "say", "outcome": "malformed", "raw": "2026-11-20_01 · Ziggy · fixation"}
    assert decide(_r("session", name)) == {"act": "say", "outcome": "no-subject", "name": name}
    assert decide(_r("session", name), _r("subject", "nala"), _r("session_kind", "piloting")) == {
        "act": "attach", "name": name, "subject": "nala", "kind": "piloting", "rawKind": "piloting"}
    assert decide(_r("session", name), _r("subject", "nala"), _r("session_kind", "pilot")) == {
        "act": "attach", "name": name, "subject": "nala", "kind": None, "rawKind": "pilot"}
    assert decide(_r("session", name), _r("subject", "nala")) == {
        "act": "attach", "name": name, "subject": "nala", "kind": None, "rawKind": None}
    assert decide(_r("session", f" {name} "), _r("subject", " nala ")) == {
        "act": "attach", "name": name, "subject": "nala", "kind": None, "rawKind": None}

    running = _body(frame(subject="Ziggy", session_kind="recording"))["readings"]
    assert _decide_attach(running) == {
        "act": "attach", "name": "2027-01-14_01", "subject": "ziggy", "kind": "recording",
        "rawKind": "recording"}
    out = Stranded("2027-01-14_01", "Ziggy", LEFT)
    for found in (None, idle(), idle(stranded=(out,)), frame(phase="closed"), frame(demo=True)):
        for rejected in (None, REFUSED):
            assert _decide_attach(_body(found, rejected)["readings"]) == {"act": "none"}, found


def test_a_refused_older_frame_publishes_no_contract_reading():
    """Review Focus 5: a schema-23 rig service beside this schema-24 `wlx serve` (an upgrade
    half done). Its frames are refused by name (`link.SchemaMismatch`), and `/health` is
    `degraded`, with the refusal, and names no session, animal or departure: with no frame
    held, and with this console's own schema-24 idle frame held."""
    from dataclasses import replace

    from wl_xcon.link import SCHEMA, SchemaMismatch, decode, encode

    older = encode(replace(idle(stranded=(Stranded("2027-01-14_01", "Ziggy", LEFT),)),
                           schema=SCHEMA - 1))
    with pytest.raises(SchemaMismatch) as refused:
        decode(older)
    why = str(refused.value)
    assert f"schema {SCHEMA - 1}" in why and f"schema {SCHEMA}" in why

    held = idle()
    for found in (None, held):
        body = _body(found, why)
        values = _keys(body)
        assert body["verdict"] == "degraded"
        assert plain_text(why) == values["refused"]
        assert not set(CONTRACT) & set(values), found
        if HealthResponse is not None:
            HealthResponse.model_validate_json(json.dumps(body))


# --- a kiosk host (the kiosk plan's Task 19) ----------------------------------------------------
#
# The field draft, `.superpowers/sdd/2026-12-06-kiosk-several-animals/task-19-field-draft.md`, which
# wl.works accepted as a whole on 2026-12-11. Every test below runs the path: a real kiosk on the
# simulated cage (`tests/_cage.py`) through the real `Service`, each frame it publishes read back off
# the wire into `wlx serve`'s hub, and `/health` and `/sessions` asked over a real loopback socket
# of `serve.make_handler`, given the kiosk's root as `--kiosk-root` gives it.

#: The rig's `/health` bodies at `main`'s a5f1b819, which has no kiosk: each `CASES` entry, written
#: from that commit's code at the merge of 2026-12-12 (the first were the branch's base's, 42d6b718;
#: only the stranded demo's eight differ, by `main`'s `testmonk`); read and refused, with and without streams, hashed (sha256 of `json.dumps(body).encode()`, the
#: bytes `serve._send_json` sends) in the lab's zone.
RIG_HEALTH_AT_BASE = Path(__file__).parent / "fixtures" / "rig_health_a5f1b819.json"
#: One dose's volume, as the listing and the readings give it: to 0.001 mL.
ML = round(_cage.ML_PER_DOSE, 3)
ML_ROUNDED = f"{ML:.3f}"


#: `_host`'s root when none is given: the kiosk's own, as `--kiosk-root` should give it.
_KIOSK_ROOT = object()


@contextmanager
def _host(service, root=_KIOSK_ROOT, steady=None):
    """`wlx serve` over `service`'s kiosk host: its hub, fed by `_publish`, and its listing over the
    kiosk's root, on a real loopback socket; or over `root`, or with no listing for `None` (no
    `--kiosk-root`); its steady clock `steady` (`test_serve._Clock`), else one held at 0."""
    from test_serve import _hub, _served

    from wl_xcon.listing import Listing

    hub = _hub(steady)
    root = service.kiosk.root if root is _KIOSK_ROOT else root
    with _served(hub, listing=None if root is None else Listing(root)) as port:
        yield SimpleNamespace(port=port, hub=hub)


def _publish(host, service, *commands):
    """One housekeeping pass of `service`, its frame read back off the wire into the hub."""
    from test_service import _step

    from wl_xcon.link import decode, encode

    published = _step(service, *commands)
    host.hub.offer(decode(encode(published)))
    return published


def _ask(host, path: str, token: str | None = None) -> tuple[int, dict]:
    """`GET path` with wl-works' bearer token, and the JSON it answered."""
    from test_serve import TOKEN, _request

    status, _, raw = _request(host.port, "GET", path,
                              {"Authorization": f"Bearer {token or TOKEN}"})
    return status, json.loads(raw)


def _health(host) -> dict:
    status, body = _ask(host, "/health")
    assert status == 200, body
    if HealthResponse is not None:
        HealthResponse.model_validate_json(json.dumps(body))
    (featured,) = [reading["key"] for reading in body["readings"] if reading["featured"]]
    body["featured"] = featured
    return body


def _sessions(host, query: str = "") -> dict:
    status, body = _ask(host, "/sessions" + (f"?{query}" if query else ""))
    assert status == 200, body
    return body


def _entry(host, session: str) -> dict:
    (found,) = [entry for entry in _sessions(host)["sessions"] if entry["session"] == session]
    return found


def _subject(entry: dict, animal: str, day: str) -> dict:
    (found,) = [subject for subject in entry["subjects"]
                if (subject["subject"], subject["lab_day"]) == (animal, day)]
    return found


def _water_kiosk(tmp_path, drinks, at="2027-01-14T21:00:00"):
    from test_kiosk_water import _kiosk

    return _kiosk(tmp_path, drinks, at=at)


def test_health_lists_each_animal_per_lab_day(tmp_path, zone):
    """ab01 and cd02 work at the kiosk on the 14th: `/health` names the session, the machine, the
    cage and the group, and each animal-day not yet closed, with its water for display. Past
    midnight ab01 works again: the 14th is closed -- passed, and every dose charged on it answered
    -- so only ab01's 15th is listed, with water of its own."""
    from test_kiosk_doses import _boundary, _earn, _lanes
    from test_kiosk_water import _to

    zone("UTC")  # The host's own zone: a kiosk's instants are the lab's, whatever it is.
    cage, service = _water_kiosk(tmp_path, {1: "ab01", 2: "cd02", 3: "ab01"},
                                 at="2027-01-14T23:58:00")
    _lanes(service, cage, "ab01", "cd02")
    _earn(service, "ab01")
    _earn(service, "cd02")
    _boundary(service)
    with _host(service) as host:
        _publish(host, service)
        first = _health(host)
        _to(cage, "2027-01-15T00:00:30")
        _earn(service, "ab01")
        _boundary(service)
        _publish(host, service)
        second = _health(host)

    values = _keys(first)
    assert first["verdict"] == "ok" and first["featured"] == "state"
    assert (values["session"], values["kind"], values["cage"], values["group"]) == (
        service.kiosk.session_id, "kiosk", "c01", "g01")
    assert values["subjects"] == "ab01 2027-01-14 · cd02 2027-01-14"
    assert values["water:ab01:2027-01-14"] == (
        f"seen drinking {ML_ROUNDED} mL · credited to earner 0.000 mL · earned {ML_ROUNDED} mL · "
        f"0 rewards pending · day open")
    assert values["state"] == "running · 2 lanes open"
    assert {"session_kind", "task", "out_since"}.isdisjoint(values)
    values = _keys(second)
    assert values["subjects"] == "ab01 2027-01-15"
    assert "water:ab01:2027-01-15" in values and "water:ab01:2027-01-14" not in values
    assert "water:cd02:2027-01-14" not in values



def _faulting(tmp_path, source: str):
    """ab01's lane on a kiosk whose `source` faults from 8 s to 9 s (`test_kiosk_faults`)."""
    from test_kiosk_binding import _kiosk, _lanes

    from test_kiosk_faults import _cage_with

    cage = _cage_with(tmp_path, source)
    service = _kiosk(cage)
    _lanes(service, cage, "ab01")
    return cage, service


def _passes(host, service, cage, until: float) -> None:
    """The service's passes until the cage's clock reaches `until`, none of them asked about, and
    one more: a pass publishes the kiosk as its previous boundary left it."""
    while cage.clock() < until:
        _publish(host, service)
    _publish(host, service)


def test_health_is_down_with_the_reason_while_paused(tmp_path, zone):
    """The camera stops at 8 s and the kiosk pauses: `/health` is `down`, featuring `state`, which
    is the pause's own sentence, and says since when, in the lab's zone. The camera back at 9 s,
    the kiosk resumes by itself, and the answer after is `ok` -- the pause was answered while open,
    so it is not held a second time."""
    from test_kiosk_faults import AT, FOR

    zone("UTC")
    cage, service = _faulting(tmp_path, "camera")
    with _host(service) as host:
        _passes(host, service, cage, AT + 0.5)
        assert service.kiosk.paused_for is not None
        paused = service.kiosk.frame()
        during = _health(host)
        _passes(host, service, cage, AT + FOR + 0.5)
        assert service.kiosk.paused_for is None
        after = _health(host)

    values = _keys(during)
    assert during["verdict"] == "down" and during["featured"] == "state"
    assert values["state"] == plain_text(paused.paused_for)
    assert values["state"].startswith("The camera stopped at ")
    assert values["paused_since"] == iso_local(paused.paused_since, BRUSSELS)
    assert "resumes_at" not in values
    assert after["verdict"] == "ok" and after["featured"] == "state"
    assert "paused_since" not in _keys(after)


def test_a_pump_retry_wait_says_when_trials_resume(tmp_path, zone):
    """A pump that cannot say it is clear pauses the kiosk for the console's retry wait: `/health`
    is `down` and says when trials resume, in the lab's zone (the field draft §1.2, `resumes_at`)."""
    from test_kiosk_faults import _dead_pump, _until_paused

    zone("UTC")
    cage, service, _ = _dead_pump(tmp_path)
    with _host(service) as host:
        _until_paused(service, cage, 60.0)
        paused = _publish(host, service).kiosk_frame
        body = _health(host)

    values = _keys(body)
    assert body["verdict"] == "down" and paused.resume_at is not None
    assert values["resumes_at"] == iso_local(paused.resume_at, BRUSSELS)


def test_a_pause_opened_and_cleared_between_two_answers_is_down_once(tmp_path, zone):
    """The camera stops at 8 s and is back at 9 s, and wl.works asks before and after, never during:
    the answer after is `down` -- what stopped and that the kiosk resumed -- and only that one; the
    next is `ok` (the field draft §1.3, row 4; wl.works' answer 4, 2026-12-11)."""
    from test_kiosk_faults import AT, FOR

    zone("UTC")
    cage, service = _faulting(tmp_path, "camera")
    with _host(service) as host:
        _passes(host, service, cage, AT - 1.0)
        before = _health(host)
        _passes(host, service, cage, AT + FOR + 0.5)
        assert service.kiosk.paused_for is None
        once = _health(host)
        again = _health(host)
        _publish(host, service)
        later = _health(host)

    assert before["verdict"] == "ok"
    assert once["verdict"] == "down" and once["featured"] == "state"
    state = _keys(once)["state"]
    assert state.startswith("The camera stopped at ") and "the kiosk resumed at " in state
    assert "paused and resumed since the last answer" in state
    assert again["verdict"] == later["verdict"] == "ok"


def test_a_pause_before_a_sessions_first_answer_is_down_once(tmp_path, zone):
    """The kiosk opens while `wlx serve` runs; the camera stops at 8 s and is back at 9 s before
    wl.works has asked about this session at all: the first answer is `down` -- what stopped and
    when the kiosk resumed -- and only that one (the field draft §1.3, row 4; the Task 19 review,
    I2: the first answer compares with the session's first frame received, not with nothing)."""
    from test_kiosk_faults import AT, FOR

    zone("UTC")
    cage, service = _faulting(tmp_path, "camera")
    with _host(service) as host:
        _passes(host, service, cage, AT + FOR + 0.5)
        assert service.kiosk.paused_for is None and service.kiosk.frame().pauses == 1
        first = _health(host)
        again = _health(host)

    (fault,) = [row for row in _log_rows(service, "fault") if row.get("pauses")]
    (cleared,) = [row for row in _log_rows(service, "fault_cleared") if row.get("pauses")]
    assert first["verdict"] == "down" and first["featured"] == "state"
    assert _keys(first)["state"] == (
        f"{plain_text(fault['why'])} · the kiosk resumed at {iso_local(cleared['at'], BRUSSELS)}"
        f"; it paused and resumed since the last answer")
    assert again["verdict"] == "ok"


def test_the_pause_named_is_the_kiosks_never_an_animals_file_fault(tmp_path, zone):
    """The camera pauses the kiosk and clears; then ab01's own file faults, which pauses nothing:
    the one `down` answer still names the camera's pause, not the file (the Task 19 review, m6)."""
    from test_kiosk_faults import AT, FOR

    zone("UTC")
    cage, service = _faulting(tmp_path, "camera")
    with _host(service) as host:
        _passes(host, service, cage, AT - 1.0)
        assert _health(host)["verdict"] == "ok"
        _passes(host, service, cage, AT + FOR + 0.5)
        service.kiosk._lane_file_refused("ab01", "trials.jsonl", OSError(28, "No space left"))
        _publish(host, service)  # its boundary writes the file's `fault` row,
        published = _publish(host, service)  # and the next pass's frame lists it
        assert [ev.kind for ev in published.kiosk_frame.recent][:2] == ["fault", "cleared"]
        once = _health(host)

    state = _keys(once)["state"]
    assert once["verdict"] == "down" and state.startswith("The camera stopped at "), state
    assert "trials.jsonl" not in state.partition(" · the kiosk resumed")[0]


def test_an_answer_that_could_not_be_sent_spends_no_down(tmp_path, zone, monkeypatch):
    """The answer that owes row 4's `down` cannot be sent (the connection broke as it was
    written): the next answer is `down` in its place, and the one after `ok` (the Task 19 review,
    m3: the count is kept once the answer is sent)."""
    import test_serve

    from test_kiosk_faults import AT, FOR

    made = test_serve.make_handler
    broken = []

    def breaking(*args, **kwargs):
        handler = made(*args, **kwargs)

        class Breaking(handler):
            def _send_json(self, status, payload):
                if self.path == "/health" and not broken:
                    broken.append(payload["verdict"])
                    raise BrokenPipeError(32, "Broken pipe")
                super()._send_json(status, payload)

        return Breaking

    monkeypatch.setattr(test_serve, "make_handler", breaking)
    zone("UTC")
    cage, service = _faulting(tmp_path, "camera")
    with _host(service) as host:
        _passes(host, service, cage, AT + FOR + 0.5)
        with pytest.raises(Exception):
            _ask(host, "/health")
        sent = _health(host)
        after = _health(host)

    assert broken == ["down"]
    assert sent["verdict"] == "down" and after["verdict"] == "ok"


@pytest.mark.parametrize("given", ["none", "elsewhere"])
def test_a_kiosk_whose_water_cannot_be_read_is_down_saying_why(tmp_path, zone, given):
    """`wlx serve` started without `--kiosk-root`, or given a folder that holds no log of the open
    session: wl.works would be told no animal's water while ab01 drinks. `/health` is `down`, its
    `state` saying which, and no `subjects` is sent -- never a quiet `ok` (the Task 19 review,
    I3)."""
    from test_kiosk_doses import _boundary, _earn, _lanes

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {1: "ab01"})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _boundary(service)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    with _host(service, root=None if given == "none" else elsewhere) as host:
        _publish(host, service)
        body = _health(host)
        status, _ = _ask(host, "/sessions")

    values = _keys(body)
    session = service.kiosk.session_id
    assert body["verdict"] == "down" and body["featured"] == "state"
    assert values["session"] == session and values["kind"] == "kiosk"
    assert "subjects" not in values and not any(key.startswith("water:") for key in values)
    assert values["water"] == values["state"]
    if given == "none":
        assert status == 404
        assert values["state"] == (
            f"the kiosk's water is not read: this console was started without --kiosk-root, so "
            f"wl.works is told no animal's water from kiosk session {session}")
    else:
        assert status == 200
        assert values["state"] == (
            f"the kiosk's water is not read: this console's --kiosk-root {elsewhere} holds no log "
            f"of kiosk session {session}, so wl.works is told no animal's water from it")


def test_a_reward_the_console_set_is_counted_in_whole_doses_across_a_restart(tmp_path, zone):
    """Staff raise ab01's reward to 2 doses on the kiosk page (a `SetParameter` inside a `ToLane`,
    whose value arrives a float), ab01 earns it, `wlx taskd` restarts, and ab01 earns again under
    the value read back from its record: the listing counts 2 doses each, 4 in all, in every figure
    -- earned, received and the day's commanded -- and the session log writes them whole (the Task
    19 review, I1)."""
    from test_kiosk_doses import _boundary, _earn, _lanes
    from test_kiosk_restart import _restarted
    from test_kiosk_water import _log
    from test_service import BY

    from wl_xcon import link

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {1: "ab01", 2: "ab01"})
    session = service.kiosk.session_id
    _lanes(service, cage, "ab01")
    with _host(service) as host:
        _publish(host, service, link.ToLane(
            animal="ab01", command=link.SetParameter("reward_correct", 2.0, BY)))
        _earn(service, "ab01")
        _boundary(service)
        again, _ = _restarted(cage)
        _publish(host, again)
        (rebuilt,) = _lanes(again, cage, "ab01")
        assert rebuilt.session.spec.bounds.value("reward_correct") == 2.0
        _earn(again, "ab01")
        _boundary(again)
        entry = _entry(host, session)

    charged = _log(again, "charged")
    assert [row["doses"] for row in charged] == [2, 2]
    assert all(type(row["doses"]) is int for row in charged)
    ab01 = _subject(entry, "ab01", "2027-01-14")
    assert ab01["earned"] == {"ml": round(4 * _cage.ML_PER_DOSE, 3), "doses": 4}
    assert ab01["received"]["seen_drinking"]["doses"] == 4
    assert entry["days"][0]["commanded_doses"] == 4


def test_the_listing_counts_a_dose_count_written_as_a_whole_float(tmp_path):
    """A log written before the Task 19 review's I1 holds a console-set reward's count as `2.0`:
    the listing counts it as 2, and a count that is not whole as 0, as any unreadable count."""
    from wl_xcon.listing import Listing

    folder = tmp_path / "2027-01-14_01" / "kiosk"
    folder.mkdir(parents=True)
    rows = [{"kind": "opened", "at": LEFT, "cage": "c01", "group": "g01"}]
    for dose, doses in ((1, 2.0), (2, 1.5), (3, True)):
        rows.append({"kind": "charged", "at": LEFT + dose, "dose": dose, "earned_by": "ab01",
                     "doses": doses, "ml": 0.1, "lab_day": "2027-01-14"})
    (folder / "session.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))

    (entry,) = Listing(tmp_path).page()["sessions"]

    assert entry["days"][0]["commanded_doses"] == 2
    assert entry["subjects"][0]["earned"]["doses"] == 2


def test_a_restart_is_reported_until_acknowledged(tmp_path, zone):
    """A kiosk resumed after a crash is `degraded`, `restarted_at` featured with the `restarted`
    row's instant in the lab's zone (wl.works' answer 3, 2026-12-11: no alert), until a person
    acknowledges it from the console: a `restart_acknowledged` row naming who and the restart it
    covers, and `ok` after. One acknowledged, another is refused: none waits."""
    from test_kiosk_doses import _boundary, _earn, _lanes
    from test_kiosk_restart import _restarted
    from test_kiosk_water import _log
    from test_service import BY, _refused

    from wl_xcon import link

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {1: "ab01"})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _boundary(service)
    again, _ = _restarted(cage)
    with _host(again) as host:
        _publish(host, again)
        restarted = _health(host)
        _publish(host, again, link.AcknowledgeRestart(by=BY))
        acknowledged = _health(host)
        refused = _publish(host, again, link.AcknowledgeRestart(by=BY))

    (row,) = _log(again, "restarted")
    values = _keys(restarted)
    assert restarted["verdict"] == "degraded" and restarted["featured"] == "restarted_at"
    assert values["restarted_at"] == iso_local(row["at"], BRUSSELS)
    assert values["state"].startswith("running · ")
    assert values["state"].endswith(" · restarted, not yet acknowledged at the console")
    (ack,) = _log(again, "restart_acknowledged")
    assert (ack["by"], ack["restarted_at"]) == ({"kind": "box", "name": "jake"}, row["at"])
    assert acknowledged["verdict"] == "ok" and acknowledged["featured"] == "state"
    assert "restarted_at" not in _keys(acknowledged)
    assert any("no restart waiting to be acknowledged" in why for why in _refused(refused))
    assert len(_log(again, "restart_acknowledged")) == 1


def test_a_held_restart_is_down_until_its_end(tmp_path, zone):
    """A kiosk the box will not let resume is held: `down`, featuring `state`, which says why,
    `restarted_at` beside it (the field draft §1.3, row 2) -- acknowledged or not."""
    from test_kiosk_doses import _opened
    from test_kiosk_open import FIRST
    from test_kiosk_restart import _restarted
    from test_service import BY

    from wl_xcon import link

    zone("UTC")
    cage, _ = _opened(tmp_path, script=[_cage.arrive(1.0, "ab01")])
    cage.box.close(FIRST)
    cage.box.open("another")
    again, _ = _restarted(cage)
    with _host(again) as host:
        _publish(host, again)
        held = _health(host)
        _publish(host, again, link.AcknowledgeRestart(by=BY))
        acknowledged = _health(host)

    for body in (held, acknowledged):
        assert body["verdict"] == "down" and body["featured"] == "state"
        assert "held after a restart, not resumed" in _keys(body)["state"]
        assert "holds session" in _keys(body)["state"]
    assert "restarted_at" in _keys(held) and "restarted_at" not in _keys(acknowledged)


def test_the_listing_has_one_entry_per_session_animal_and_day(tmp_path, zone):
    """Two kiosk sessions, the first across midnight: `GET /sessions` lists one entry per session,
    each with one `subjects` entry per (animal, lab day) and one `days` entry per lab day, in
    wl-xpreproc's `{"cursor", "sessions"}` paging -- ordered by change, the cursor the page's
    latest, an entry listed again when a figure in it changes and not otherwise, `limit` paging."""
    from test_kiosk_doses import _boundary, _earn, _lanes
    from test_kiosk_open import _kiosk_open
    from test_kiosk_water import _to
    from test_service import _end

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {1: "ab01", 2: "cd02", 3: "ab01"},
                                 at="2027-01-14T23:58:00")
    first = service.kiosk.session_id
    _lanes(service, cage, "ab01", "cd02")
    _earn(service, "ab01")
    _earn(service, "cd02")
    _boundary(service)
    with _host(service) as host:
        listed = _sessions(host)
        quiet = _sessions(host, f"since={listed['cursor']}")
        _to(cage, "2027-01-15T00:00:30")
        _earn(service, "ab01")
        _boundary(service)
        _publish(host, service, _end(returned=None))
        assert service.kiosk is None
        _to(cage, "2027-01-15T09:00:00")
        _publish(host, service, _kiosk_open())
        second = service.kiosk.session_id
        _lanes(service, cage, "cd02")
        _earn(service, "cd02")
        _boundary(service)
        both = _sessions(host, f"since={listed['cursor']}")
        page = _sessions(host, f"since={listed['cursor']}&limit=1")
        rest = _sessions(host, f"since={page['cursor']}&limit=1")
        caught_up = _sessions(host, f"since={rest['cursor']}")

    (entry,) = listed["sessions"]
    assert entry["session"] == first and entry["kind"] == "kiosk"
    assert (entry["cage"], entry["group"], entry["end"]) == ("c01", "g01", None)
    assert entry["start"] == "2027-01-14T23:58:00+01:00"
    assert [(s["subject"], s["lab_day"]) for s in entry["subjects"]] == [
        ("ab01", "2027-01-14"), ("cd02", "2027-01-14")]
    assert [day["lab_day"] for day in entry["days"]] == ["2027-01-14"]
    assert listed["cursor"] == entry["change_seq"]
    assert quiet == {"cursor": listed["cursor"], "sessions": []}
    assert [found["session"] for found in both["sessions"]] == [first, second]
    seqs = [found["change_seq"] for found in both["sessions"]]
    assert listed["cursor"] < seqs[0] < seqs[1] == both["cursor"]
    ended = both["sessions"][0]
    assert ended["end"] is not None
    assert [(s["subject"], s["lab_day"]) for s in ended["subjects"]] == [
        ("ab01", "2027-01-14"), ("cd02", "2027-01-14"), ("ab01", "2027-01-15")]
    assert [day["lab_day"] for day in ended["days"]] == ["2027-01-14", "2027-01-15"]
    (opened,) = [found for found in both["sessions"] if found["session"] == second]
    assert [(s["subject"], s["lab_day"]) for s in opened["subjects"]] == [("cd02", "2027-01-15")]
    assert [found["session"] for found in page["sessions"]] == [first]
    assert [found["session"] for found in rest["sessions"]] == [second]
    assert caught_up == {"cursor": rest["cursor"], "sessions": []}


def test_received_water_carries_its_basis(tmp_path, zone):
    """ab01 earns three doses: cd02 is seen drinking the first, nobody the second, credited to ab01,
    its earner; staff assert ab01 for the third, seen drinking it. Each animal-day's `received`
    holds each mark apart, with its doses and its as-of, the staff-asserted part inside the total,
    and who asserted it in the record's form, a member's display name left out; `earned` is ab01's
    whoever drank it. `/health`'s water readings say the same."""
    from test_kiosk_doses import STAFF, _boundary, _earn, _lanes

    from wl_xcon.actor import Member

    zone("UTC")
    member = Member(name="Jake Westerberg", account="acct-1", issuer="https://wl.works/api/auth",
                    token_id="jti-1")
    cage, service = _water_kiosk(tmp_path, {1: "cd02", 2: None, 3: "cd02"})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _earn(service, "ab01")
    _boundary(service)
    cage.asserted.enroll(True, STAFF)
    cage.asserted.assert_("ab01", member)
    _earn(service, "ab01", "staff_asserted", member)
    cage.asserted.end(member)
    _boundary(service)
    with _host(service) as host:
        _publish(host, service)
        entry = _entry(host, service.kiosk.session_id)
        values = _keys(_health(host))

    day = "2027-01-14"
    attributed = {row["dose"]: row for row in _log_rows(service, "attributed")}
    ab01, cd02 = _subject(entry, "ab01", day), _subject(entry, "cd02", day)
    assert ab01["received"] == {
        "seen_drinking": {"ml": ML, "doses": 1, "staff_asserted_ml": ML,
                          "as_of": iso_local(attributed[3]["at"], BRUSSELS)},
        "credited_to_earner": {"ml": ML, "doses": 1, "staff_asserted_ml": 0.0,
                               "as_of": iso_local(attributed[2]["at"], BRUSSELS)},
    }
    assert ab01["asserted_by"] == [{"kind": "member", "account": "acct-1",
                                    "issuer": "https://wl.works/api/auth", "token_id": "jti-1"}]
    assert "Jake Westerberg" not in json.dumps(entry)
    assert ab01["earned"] == {"ml": round(3 * _cage.ML_PER_DOSE, 3), "doses": 3}
    assert cd02["received"]["seen_drinking"] == {
        "ml": ML, "doses": 1, "staff_asserted_ml": 0.0,
        "as_of": iso_local(attributed[1]["at"], BRUSSELS)}
    assert cd02["received"]["credited_to_earner"] == {
        "ml": 0.0, "doses": 0, "staff_asserted_ml": 0.0, "as_of": None}
    assert cd02["earned"] == {"ml": 0.0, "doses": 0} and cd02["asserted_by"] == []
    assert values[f"water:ab01:{day}"].startswith(
        f"seen drinking {ML_ROUNDED} mL · credited to earner {ML_ROUNDED} mL · ")
    assert values[f"water:cd02:{day}"].startswith(f"seen drinking {ML_ROUNDED} mL · ")


def _log_rows(service, kind: str) -> list[dict]:
    from test_kiosk_water import _log

    return _log(service, kind)


def test_a_rig_health_reading_is_unchanged(zone):
    """**A rig's `/health` is unchanged, byte for byte** (the field draft §1.5): every `CASES` entry,
    read and refused, with and without streams, sends the bytes `main`'s own code sends, at `a5f1b819`, before the kiosk reaches it.
    **But for one value, the paradigms build's** (its design §5.9; told to wl.works): the task
    reading names the run's task by its declared name, its file's stem for one declaring none as
    here, where it named the file's path. Put back, every byte is `a5f1b819`'s."""
    zone("Europe/Brussels")
    expected = json.loads(RIG_HEALTH_AT_BASE.read_text())
    found = {}
    for case in sorted(CASES):
        held, age = CASES[case]
        for rejected in (None, "a frame of schema 4, which this console cannot read"):
            for streams in (None, (2, 8)):
                said = response(held, frame_age_s=age, stale_after_s=30.0, rejected=rejected,
                                endpoint=ENDPOINT, streams=streams)
                for reading in said["readings"]:
                    if reading["key"] == "task" and held.task is not None:
                        assert reading["value"] == plain_text(task_name(held.task))
                        reading["value"] = plain_text(held.task)
                body = json.dumps(said).encode()
                key = (f"{case} | {'refused' if rejected else 'read'} | "
                       f"{'streams' if streams else 'no streams'}")
                found[key] = hashlib.sha256(body).hexdigest()

    assert found == expected


# --- what the listing counts: rows on disk (the field draft §3) -----------------------------------


def _received_of(entry: dict) -> dict:
    return {(s["subject"], s["lab_day"], mark): figure["ml"]
            for s in entry["subjects"] for mark, figure in s["received"].items()}


def test_a_received_total_never_falls_and_a_charge_a_crash_cut_short_is_listed_uncertain(tmp_path,
                                                                                          zone):
    """ab01 earns dose 1, written and seen drunk. Then the session log refuses every row: staff press
    a manual reward, dose 2, charged and given, its rows kept in memory for the next boundary, and
    the process dies before it writes them. The listing does not show dose 2 until the restart
    files it, uncertain (the kiosk design §5.5a): in the day's commanded water and its uncertain
    part, in no animal's. Every received total is at least what wl.works was shown (the ledger, line
    57), and ab01's water is dose 1's alone."""
    from test_kiosk_doses import _boundary, _earn, _lanes
    from test_kiosk_restart import _restarted
    from test_service import BY

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {1: "ab01", 2: "ab01"})
    session = service.kiosk.session_id
    _lanes(service, cage, "ab01")
    shown = []
    with _host(service) as host:
        _earn(service, "ab01")
        shown.append(_entry(host, session))
        _boundary(service)
        shown.append(_entry(host, session))

        def refused(kind, at, **fields):
            raise OSError(28, "No space left on device")

        service.kiosk.log.row = refused
        assert service.kiosk.manual_reward(BY) > 0.0
        assert service.kiosk.ledger.pending() == (2,)
        shown.append(_entry(host, session))
        again, _ = _restarted(cage)
        _publish(host, again)
        shown.append(_entry(host, session))

    day = "2027-01-14"
    for before, after in zip(shown, shown[1:]):
        for key, ml in _received_of(before).items():
            assert _received_of(after)[key] >= ml, (key, before, after)
    assert _subject(shown[0], "ab01", day)["received"]["seen_drinking"]["ml"] == 0.0
    assert _subject(shown[0], "ab01", day)["pending_rewards"] == 1
    for entry in shown[1:]:
        ab01 = _subject(entry, "ab01", day)
        assert ab01["received"]["seen_drinking"] == {
            "ml": ML, "doses": 1, "staff_asserted_ml": 0.0,
            "as_of": ab01["received"]["seen_drinking"]["as_of"]}
        assert ab01["earned"] == {"ml": ML, "doses": 1}
        assert ab01["uncertain"] == ab01["pump_raised"] == {"ml": 0.0, "doses": 0}
    for entry in shown[1:3]:
        assert entry["days"][0]["commanded_doses"] == 1
    day = shown[3]["days"][0]
    assert (day["commanded_doses"], day["pump_raised_ml"], day["uncertain_ml"]) == (
        4, round(3 * ML, 3), round(3 * ML, 3))
    assert day["unattributed"] == {"rewards": 1, "doses": 3, "ml": round(3 * ML, 3)}


def test_a_day_closes_only_once_a_reward_charged_before_midnight_is_answered(tmp_path, zone):
    """Identity stops answering at 23:59:58 on the 14th, and staff press a manual reward at 23:59:59,
    which cd02 drinks: charged on the 14th, nobody yet said to have drunk it. Past midnight the 15th
    has begun and the 14th is not closed -- one reward pending (the ledger, line 72). Identity back,
    the dose is cd02's and the 14th is closed; a press on the 15th lists the session again, and the
    14th's entries never change."""
    from test_kiosk_doses import _lanes
    from test_kiosk_open import _block, _kiosk_open, _service
    from test_kiosk_water import _brussels, _to
    from test_service import BY, _step

    from wl_xcon import link

    zone("UTC")
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01"), _cage.Animal("cd02")], [],
                      {1: "cd02", 2: "cd02"}, identity_off=[_cage.off(8.0, 10.0)],
                      wall_start=_brussels("2027-01-14T23:59:50"))
    service = _service(cage)
    service.identity = cage.asserted
    _step(service, _kiosk_open(kiosk=_block(enrolled=("ab01", "cd02"))))
    _lanes(service, cage, "ab01", "cd02")  # Open, for a press's cap; nobody at the screen.
    session = service.kiosk.session_id
    fourteenth = "2027-01-14"
    with _host(service) as host:
        _to(cage, "2027-01-14T23:59:59")
        _publish(host, service, link.ManualReward(by=BY))
        _to(cage, "2027-01-15T00:00:03")
        _publish(host, service)
        assert service.kiosk.ledger.pending() == (1,)
        pending = _entry(host, session)
        _to(cage, "2027-01-15T00:00:09")
        _publish(host, service)
        _publish(host, service)
        assert service.kiosk.ledger.pending() == ()
        closed = _entry(host, session)
        _publish(host, service, link.ManualReward(by=BY))
        _publish(host, service)
        later = _entry(host, session)

    (day,) = [d for d in pending["days"] if d["lab_day"] == fourteenth]
    assert (day["day_closed"], day["pending_rewards"], day["commanded_doses"]) == (False, 1, 3)
    assert [d["lab_day"] for d in pending["days"]] == [fourteenth, "2027-01-15"]
    (day,) = [d for d in closed["days"] if d["lab_day"] == fourteenth]
    assert (day["day_closed"], day["pending_rewards"]) == (True, 0)
    cd02 = _subject(closed, "cd02", fourteenth)
    assert cd02["day_closed"] is True and cd02["received"]["seen_drinking"]["doses"] == 3
    assert _subject(later, "cd02", fourteenth) == cd02
    assert [d for d in later["days"] if d["lab_day"] == fourteenth] == [day]
    assert _subject(later, "cd02", "2027-01-15")["received"]["seen_drinking"]["doses"] == 3
    assert later["change_seq"] > closed["change_seq"] > pending["change_seq"]


def test_a_day_with_no_delivered_figure_lists_not_measured_and_no_fault(tmp_path, zone):
    """No row carries the sync box's delivered line or the reservoir's readings: each day lists
    them `null`, its verdict `null`, `not_measured` naming all three, and no fault sentence, and
    `/health` is `ok` (the field draft §2.5) -- where `Kiosk.reconciliation`, given no delivered
    figure, reports one."""
    from test_kiosk_doses import _boundary, _earn, _lanes

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {1: "ab01"})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _boundary(service)
    with _host(service) as host:
        _publish(host, service)
        (day,) = _entry(host, service.kiosk.session_id)["days"]
        body = _health(host)

    assert service.kiosk.reconciliation("2027-01-14").fault is not None
    assert {key: day[key] for key in ("delivered_ml", "reservoir_start_ml", "reservoir_end_ml",
                                      "verdict", "delivered_note", "not_measured")} == {
        "delivered_ml": None, "reservoir_start_ml": None, "reservoir_end_ml": None,
        "verdict": None, "delivered_note": None,
        "not_measured": ["delivered", "reservoir_start", "reservoir_end"]}
    assert (day["commanded_ml"], day["commanded_doses"]) == (ML, 1)
    assert body["verdict"] == "ok"
    assert "delivered" not in json.dumps(body)


def test_a_dose_the_pump_raised_on_is_in_neither_mark(tmp_path, zone):
    """**A dose the pump raised on is not received water** (the PI, 2026-12-11, asked in the UI:
    "Don't count it"). ab01's trial earns dose 1 and the pump raises; nobody is seen drinking it.
    It is in neither mark of anyone's `received`, listed apart as ab01's `pump_raised`, and in its
    `earned` and the day's `commanded`; the console's row for ab01 and the listing agree."""
    from test_kiosk_doses import _boundary, _earn, _lanes
    from test_kiosk_water import _jam

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {1: None})
    _lanes(service, cage, "ab01")
    _jam(cage)
    _earn(service, "ab01")
    _boundary(service)
    with _host(service) as host:
        row = {lane.animal: lane for lane in _publish(host, service).kiosk_frame.lanes}["ab01"]
        entry = _entry(host, service.kiosk.session_id)
        values = _keys(_health(host))

    day = "2027-01-14"
    ab01 = _subject(entry, "ab01", day)
    assert ab01["received"]["seen_drinking"]["ml"] == ab01["received"]["credited_to_earner"]["ml"] == 0.0
    assert ab01["pump_raised"] == {"ml": ML, "doses": 1}
    assert ab01["earned"] == {"ml": ML, "doses": 1}
    (listed_day,) = entry["days"]
    assert (listed_day["commanded_ml"], listed_day["pump_raised_ml"]) == (ML, ML)
    assert (row.received_seen_ml, row.received_credited_ml) == (0.0, 0.0)
    assert round(row.pump_raised_ml, 3) == ab01["pump_raised"]["ml"]
    assert round(row.earned_ml, 3) == ab01["earned"]["ml"]
    assert f"pump raised {ML_ROUNDED} mL, not received" in values[f"water:ab01:{day}"]


# --- what a kiosk host serves, and a rig does not ----------------------------------------------


def test_a_rigs_sessions_is_404_and_a_kiosk_hosts_wants_the_token_and_a_good_query(tmp_path):
    """A rig's console, given no `--kiosk-root`, answers `GET /sessions` `404`, as before (XC-394).
    A kiosk host's wants `/health`'s token, and refuses with a `422` any query but `since` and
    `limit`, each at most once, each a whole number (`limit` from 1)."""
    from test_serve import TOKEN, _hub, _request, _served

    from wl_xcon.listing import Listing

    with _served(_hub()) as port:
        status, _, _ = _request(port, "GET", "/sessions", {"Authorization": f"Bearer {TOKEN}"})
        assert status == 404
    with _served(_hub(), listing=Listing(tmp_path)) as port:
        assert _request(port, "GET", "/sessions")[0] == 401
        assert _request(port, "GET", "/sessions",
                        {"Authorization": "Bearer not-the-token"})[0] == 401
        for query in ("since=1&since=2", "limit=0", "since=-1", "since=1.5", "since=", "cursor=3",
                      "since", "limit=x", "since=%31"):
            status, _, raw = _request(port, "GET", f"/sessions?{query}",
                                      {"Authorization": f"Bearer {TOKEN}"})
            assert status == 422, query
            assert json.loads(raw)["error"] == "unprocessable query"
        status, _, raw = _request(port, "GET", "/sessions?since=0&limit=5",
                                  {"Authorization": f"Bearer {TOKEN}"})
        assert (status, json.loads(raw)) == (200, {"cursor": 0, "sessions": []})


def test_a_demo_kiosk_session_is_never_listed(tmp_path):
    """A session whose `opened` row says `demo` is the test monkeys', never listed."""
    from wl_xcon.listing import Listing

    for session, demo in (("2027-01-14_01", True), ("2027-01-14_02", False)):
        folder = tmp_path / session / "kiosk"
        folder.mkdir(parents=True)
        (folder / "session.jsonl").write_text(json.dumps(
            {"kind": "opened", "at": LEFT, "cage": "c01", "group": "g01", "demo": demo}) + "\n")

    assert [found["session"] for found in Listing(tmp_path).page()["sessions"]] == [
        "2027-01-14_02"]


def test_a_serve_restarted_within_seconds_lists_a_session_that_changed_again(tmp_path):
    """Probe (b) of the Task 19 review, m2: process A starts at second 1000 and lists ten sessions,
    handing wl.works cursor 1010; the third session's End is written; process B starts at second
    1003 and numbers the same sessions 1004 to 1013. wl.works' `since=1010` is not B's, so B lists
    every session again, the ended one with its `end`, never skipping it."""
    from wl_xcon.listing import Listing

    for number in range(1, 11):
        folder = tmp_path / f"2027-01-14_{number:02d}" / "kiosk"
        folder.mkdir(parents=True)
        (folder / "session.jsonl").write_text(json.dumps(
            {"kind": "opened", "at": LEFT, "cage": "c01", "group": "g01"}) + "\n")
    first = Listing(tmp_path, wall=lambda: 1_000.0).page()
    assert first["cursor"] == 1_010 and len(first["sessions"]) == 10
    log = tmp_path / "2027-01-14_03" / "kiosk" / "session.jsonl"
    with log.open("a") as written:
        written.write(json.dumps({"kind": "closed", "at": LEFT + 60.0}) + "\n")

    later = Listing(tmp_path, wall=lambda: 1_003.0).page(since=first["cursor"])

    ended = [entry for entry in later["sessions"] if entry["session"] == "2027-01-14_03"]
    assert len(later["sessions"]) == 10 and ended and ended[0]["end"] is not None
    assert later["cursor"] > first["cursor"]
    assert min(entry["change_seq"] for entry in later["sessions"]) > first["cursor"]


def test_an_entry_is_made_again_when_only_a_lanes_trial_starts_change(tmp_path):
    """A trial that writes nothing to the session log still moves its animal's last activity: the
    entry is made again from the lane's `trial_starts.jsonl` -- never served from the one made
    before -- and listed again (the field draft §2.1; the Task 19 review's m3 keeps an unchanged
    entry, never a changed one)."""
    from wl_xcon import record
    from wl_xcon.listing import Listing
    from wl_xcon.welfare import lab_day

    session = tmp_path / "2027-01-14_01"
    (session / "kiosk").mkdir(parents=True)
    (session / "kiosk" / "session.jsonl").write_text("".join(json.dumps(row) + "\n" for row in (
        {"kind": "opened", "at": LEFT, "cage": "c01", "group": "g01"},
        {"kind": "lane_opened", "at": LEFT, "animal": "ab01"})))
    starts = session / "ab01" / record.XCON_DIRNAME / record.TRIAL_STARTS
    starts.parent.mkdir(parents=True)
    day = lab_day(LEFT)
    starts.write_text(json.dumps({"at": LEFT + 10.0, "lab_day": day}) + "\n")
    listing = Listing(tmp_path)
    before = listing.entry("2027-01-14_01")
    with starts.open("a") as written:
        written.write(json.dumps({"at": LEFT + 70.0, "lab_day": day}) + "\n")

    after = listing.entry("2027-01-14_01")

    assert before["subjects"][0]["last_activity"] == iso_local(LEFT + 10.0, BRUSSELS)
    assert after["subjects"][0]["last_activity"] == iso_local(LEFT + 70.0, BRUSSELS)
    assert after["change_seq"] > before["change_seq"]
    assert listing.entry("2027-01-14_01") == after


def test_a_cursor_from_another_process_lists_every_session_again(tmp_path):
    """`wlx serve` restarted: a cursor below this process's counter lists every session, and one
    above it -- a clock set back between the two -- lists every session again numbered past it, so
    the cursor only increases (the field draft §2.1)."""
    from wl_xcon.listing import Listing

    folder = tmp_path / "2027-01-14_01" / "kiosk"
    folder.mkdir(parents=True)
    (folder / "session.jsonl").write_text(json.dumps(
        {"kind": "opened", "at": LEFT, "cage": "c01", "group": "g01"}) + "\n")
    listing = Listing(tmp_path, wall=lambda: 1_000.0)

    first = listing.page()
    later = listing.page(since=5_000)

    assert first["cursor"] == 1_001 and len(first["sessions"]) == 1
    assert later["cursor"] == 5_001 and [s["change_seq"] for s in later["sessions"]] == [5_001]
    assert listing.page(since=later["cursor"]) == {"cursor": 5_001, "sessions": []}


def test_a_kiosk_host_with_no_kiosk_open_is_idle_and_ok():
    """A kiosk host with none open: `state` says so and the verdict is `ok`; no contract key."""
    body = _body(idle(kiosk_host=True))
    values = _keys(body)

    assert body["verdict"] == "ok"
    assert values["state"] == "idle · no kiosk session open"
    assert set(values) <= {"state", "last_frame"}


def test_the_listing_reads_the_kiosks_own_folder_and_log():
    """`listing` names the kiosk's folder and log itself, so `wlx serve` imports no engine: the
    names are the kiosk's."""
    from wl_xcon import assignment, kiosk, listing

    assert (listing.KIOSK_DIRNAME, listing.SESSION_LOG) == (assignment.KIOSK_DIRNAME,
                                                             kiosk.SESSION_LOG)


def test_a_row_half_written_or_taken_back_and_written_again_is_read_once(tmp_path):
    """The listing reads a session log on from where it last read: a row with no line end yet is
    not read until it has one, and a log that shrank -- a write taken back after a fault
    (`codelog.append_lines`) -- is read again from its start, so each dose counts once."""
    from wl_xcon.listing import Listing

    log = tmp_path / "2027-01-14_01" / "kiosk" / "session.jsonl"
    log.parent.mkdir(parents=True)
    at = LEFT
    opened = json.dumps({"kind": "opened", "at": at, "cage": "c01", "group": "g01"}) + "\n"
    charged = json.dumps({"kind": "charged", "at": at + 1, "dose": 1, "earned_by": "ab01",
                          "ml": 0.05, "doses": 1, "lab_day": "2027-01-14"}) + "\n"
    attributed = json.dumps({"kind": "attributed", "at": at + 2, "dose": 1, "earned_by": "ab01",
                             "received_by": "ab01", "basis": "seen_drinking",
                             "identity_source": "camera", "asserted_by": None}) + "\n"
    # A long row, half written when its write failed, and taken back.
    torn = json.dumps({"kind": "seen", "at": at + 1.5, "animal": "ab01", "why": "x" * 400}) + "\n"
    listing = Listing(tmp_path)

    log.write_text(opened + charged + torn[:300])
    half = listing.entry("2027-01-14_01")
    log.write_text(opened + charged)
    listing.entry("2027-01-14_01")
    with log.open("a") as more:
        more.write(attributed[:20])  # a row its writer has not finished
    assert _subject(listing.entry("2027-01-14_01"), "ab01", "2027-01-14")["received"][
        "seen_drinking"]["doses"] == 0
    with log.open("a") as more:
        more.write(attributed[20:])
    whole = listing.entry("2027-01-14_01")
    with log.open("a") as more:
        more.write(charged)  # the same dose's row again: read once
    again = listing.entry("2027-01-14_01")

    assert _subject(half, "ab01", "2027-01-14")["received"]["seen_drinking"]["doses"] == 0
    for entry in (whole, again):
        ab01 = _subject(entry, "ab01", "2027-01-14")
        assert ab01["received"]["seen_drinking"]["ml"] == 0.05
        assert ab01["earned"] == {"ml": 0.05, "doses": 1}
        assert entry["days"][0]["commanded_doses"] == 1


def test_a_lane_a_fault_stopped_is_down_naming_the_animal(tmp_path, zone):
    """ab01's run raises in its trial (here: the pump has no calibration): its lane is stopped with a
    `lane_stopped` row saying a fault did it, and `/health` is `down`, naming ab01 as no longer able
    to earn water (the field draft §1.3, row 6). A lane a person stops is not `down`."""
    from test_kiosk_doses import _earn, _lanes
    from test_kiosk_water import _log
    from test_service import BY

    from wl_xcon import kiosk, link

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {})
    _lanes(service, cage, "ab01", "cd02")
    calibration, service.kiosk.calibration = service.kiosk.calibration, None
    with pytest.raises(kiosk.Uncalibrated):
        _earn(service, "ab01")
    service.kiosk.calibration = calibration
    with _host(service) as host:
        _publish(host, service, link.ToLane(animal="cd02", command=link.Stop(by=BY)))
        _publish(host, service)
        body = _health(host)

    stopped = {row["animal"]: row for row in _log(service, "lane_stopped")}
    assert stopped["ab01"]["fault"] is True and "fault" not in stopped["cd02"]
    state = _keys(body)["state"]
    assert body["verdict"] == "down" and body["featured"] == "state"
    assert state.startswith("ab01 can no longer earn water at the kiosk: a fault stopped its lane")
    assert "cd02" not in state


def test_a_kiosks_verdict_takes_the_first_row_that_matches(tmp_path):
    """The field draft §1.3's table on a real kiosk frame, each condition set on it in turn: quiet
    past the stale wait, held, its log unwritable, its water unread -- `down`; a refused frame, an
    animal's own file behind -- `degraded`; and the first row that matches wins."""
    from dataclasses import replace

    from test_kiosk_doses import _lanes
    from test_service import _step

    from wl_xcon.health import Kiosk
    from wl_xcon.link import BehindRow
    from wl_xcon.listing import Listing

    cage, service = _water_kiosk(tmp_path, {})
    _lanes(service, cage, "ab01")
    frame_ = _step(service)
    k = frame_.kiosk_frame
    read = Kiosk(entry=Listing(service.kiosk.root).entry(k.session_id))
    assert read.entry is not None

    def answer(changed=None, age=1.0, rejected=None, seen=read):
        held = frame_ if changed is None else replace(frame_, kiosk_frame=changed)
        body = response(held, frame_age_s=age, stale_after_s=30.0, rejected=rejected,
                        endpoint=ENDPOINT, kiosk=seen)
        return body["verdict"], _keys(body)["state"]

    behind = (BehindRow("ab01", "trials.jsonl", 2, "ab01's trials.jsonl is behind"),)
    assert answer() == ("ok", "running · 1 lane open")
    verdict_, state = answer(age=31.0)
    assert verdict_ == "down" and state.startswith(f"kiosk session {k.session_id} has sent nothing")
    assert answer(replace(k, held="the box holds session 2027-01-14_02")) == (
        "down", "held after a restart, not resumed: the box holds session 2027-01-14_02")
    assert answer(replace(k, log_refused="No space left on device (/x/session.jsonl)")) == (
        "down", "trials stopped: the session log cannot be written: No space left on device "
                "(/x/session.jsonl)")
    assert answer(rejected="a frame of schema 4")[0] == "degraded"
    assert answer(replace(k, behind=behind)) == (
        "degraded", "running · 1 lane open · ab01's trials.jsonl is behind")
    # First match wins: held over paused, paused over a refused frame.
    both = replace(k, held="the box holds another", paused_for="The camera stopped at 12:00:00.")
    assert answer(both)[1].startswith("held after a restart")
    assert answer(replace(k, paused_for="The camera stopped at 12:00:00."),
                  rejected="refused")[0] == "down"
    # Its water unread (the Task 19 review, I3): `down` over every `degraded` row, under the
    # draft's six.
    unread = answer(seen=Kiosk(entry=None, root="/x"), rejected="refused")
    assert unread == ("down", f"the kiosk's water is not read: this console's --kiosk-root /x "
                              f"holds no log of kiosk session {k.session_id}, so wl.works is told "
                              f"no animal's water from it")
    assert answer(replace(k, log_refused="full"), seen=Kiosk(entry=None))[1].startswith(
        "trials stopped")


def test_a_kiosk_whose_log_cannot_be_written_is_down_until_it_can(tmp_path, zone):
    """The session log refuses a write -- here a manual press's rows, the press given all the same
    and its rows kept: `/health` is `down`, saying trials stopped because the log cannot be written,
    with the path (the field draft §1.3, row 5). Writable again, the next write clears it."""
    from test_kiosk_doses import _boundary, _lanes
    from test_service import BY

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {1: "ab01"})
    _lanes(service, cage, "ab01")
    path = service.kiosk.log.path
    with _host(service) as host:
        path.chmod(0o444)
        try:
            assert service.kiosk.manual_reward(BY) > 0.0
            _publish(host, service)
            refused = _health(host)
        finally:
            path.chmod(0o644)
        _boundary(service)
        _publish(host, service)
        written = _health(host)

    state = _keys(refused)["state"]
    assert refused["verdict"] == "down" and refused["featured"] == "state"
    assert state.startswith("trials stopped: the session log cannot be written: ")
    assert plain_text(str(path)) in state
    assert written["verdict"] == "ok"


# --- a kiosk open on disk that no frame names (XC-679), and a page that cannot be built (I3) -----
#
# The Task 20 review, 2026-12-11.


def test_a_kiosk_open_on_disk_with_no_frame_is_down_after_the_stale_wait(tmp_path, zone):
    """`wlx taskd` dies with a kiosk session open, and `wlx serve` starts again: no frame arrives,
    and `--kiosk-root` holds the session open on disk. Within the stale wait, counted from serve's
    start, `/health` is not `down` (row 1's grace: the Task 20 re-review, R1); once the wait has
    passed with no frame, it is, featuring `state`, which names the session and how long, and no
    contract key (XC-679). The session ended, a serve with no frame past the wait reads as it
    always has: `ok`, waiting for the session's telemetry."""
    from test_serve import _Clock
    from test_service import _end, _step

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {})
    session = service.kiosk.session_id
    clock = _Clock(1000.0)
    with _host(service, steady=clock) as host:
        clock.t += 29.0
        early = _health(host)
        clock.t += 1.0
        dark = _health(host)
    root = service.kiosk.root
    _step(service, _end(returned=None))
    assert service.kiosk is None
    clock = _Clock(1000.0)
    with _host(service, root, steady=clock) as host:
        clock.t += 60.0
        ended = _health(host)

    assert early["verdict"] == "ok" and early["featured"] == "state"
    assert _keys(early)["state"].startswith("waiting for the session's telemetry · ")
    values = _keys(dark)
    assert dark["verdict"] == "down" and dark["featured"] == "state"
    assert values["state"] == (
        f"kiosk session {session} is open on this host, and no frame from wlx taskd has named it "
        f"for 30 s: no animal can be said to be getting water from it")
    assert set(values) == {"state", "last_frame", "streams"}
    assert ended["verdict"] == "ok" and ended["featured"] == "state"
    assert _keys(ended)["state"].startswith("waiting for the session's telemetry · ")


def test_a_serve_restarted_beside_a_healthy_kiosk_is_never_down(tmp_path, zone):
    """A kiosk runs, and `wlx serve` restarts: asked before `wlx taskd`'s next pass, at any time
    within the stale wait, `/health` is never `down`; that pass names the kiosk, and it is `ok`
    (the Task 20 re-review, R1)."""
    from test_serve import _Clock

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {})
    with _host(service) as host:
        _publish(host, service)
        assert _health(host)["verdict"] == "ok"
    clock = _Clock(1000.0)
    answers = []
    with _host(service, steady=clock) as host:
        for _ in range(3):
            answers.append(_health(host))
            clock.t += 9.5
        _publish(host, service)
        clock.t += 25.0
        answers.append(_health(host))

    assert [body["verdict"] for body in answers] == ["ok"] * 4
    assert _keys(answers[-1])["state"].startswith("running · ")


def test_a_kiosk_opened_between_two_frames_has_the_stale_wait_from_the_first_answer(tmp_path,
                                                                                      zone):
    """`wlx serve` holds a frame naming no kiosk, long after its start, when a kiosk's `opened` row
    reaches the disk before the pass that names it: the wait counts from the first answer that saw
    it unnamed, not from serve's start, so that answer is not `down`; a wait later with no frame
    naming it, it is (the Task 20 re-review, R1). A frame naming it ends the count, so one naming
    it no longer starts the wait afresh."""
    from dataclasses import replace

    from test_serve import _Clock
    from test_service import _step

    from wl_xcon.link import decode, encode

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {})
    named = _step(service)
    unnamed = replace(named, kiosk=None, kiosk_frame=None)
    clock = _Clock(1000.0)
    with _host(service, steady=clock) as host:
        clock.t += 3600.0
        host.hub.offer(decode(encode(unnamed)))
        first = _health(host)
        clock.t += 29.0
        within = _health(host)
        clock.t += 1.0
        after = _health(host)
        host.hub.offer(decode(encode(named)))
        resumed = _health(host)
        clock.t += 10.0
        host.hub.offer(decode(encode(unnamed)))
        afresh = _health(host)

    assert first["verdict"] == within["verdict"] == "ok"
    assert after["verdict"] == "down"
    assert resumed["verdict"] == afresh["verdict"] == "ok"
    assert "no frame from wlx taskd has named it for 30 s" in _keys(after)["state"]


def test_a_frame_naming_the_kiosk_ends_the_count_with_no_answer_between(tmp_path, zone):
    """An answer saw the session unnamed; then frames name it, with `/health` not asked; then one
    names none. The next answer is not `down`, though the first unnamed one is a wait ago: the
    frame itself ended the count (the Task 20 re-review 2, S1). A demo kiosk's frame names no
    kiosk of animals, so it ends nothing."""
    from dataclasses import replace

    from test_serve import _Clock
    from test_service import _step

    from wl_xcon.link import decode, encode

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {})
    named = _step(service)
    unnamed = replace(named, kiosk=None, kiosk_frame=None)
    verdicts = {}
    for what, between in (("named", named), ("demo", replace(named, demo=True))):
        clock = _Clock(1000.0)
        with _host(service, steady=clock) as host:
            host.hub.offer(decode(encode(unnamed)))
            assert _health(host)["verdict"] == "ok"
            clock.t += 59.0
            host.hub.offer(decode(encode(between)))
            clock.t += 1.0
            host.hub.offer(decode(encode(unnamed)))
            verdicts[what] = _health(host)["verdict"]

    assert verdicts == {"named": "ok", "demo": "down"}


def test_who_is_at_the_kiosk_and_the_files_behind_are_read_after_the_page_broke(tmp_path, zone,
                                                                                monkeypatch):
    """ab01 is at the kiosk, and the disk refuses its `trials.jsonl`, when the page last builds; then
    the page breaks, cd02 takes ab01's place, and the disk takes the file again: `/health` names
    cd02 at the kiosk and no longer says ab01's file is behind -- both read from the kiosk now (the
    Task 20 re-review, n2)."""
    from test_kiosk_lane_record import _disk
    from test_kiosk_page import _opened

    from wl_xcon import record

    zone("UTC")
    cage, service = _opened(tmp_path, [_cage.arrive(1.0, "ab01"), _cage.swap(30.0, "cd02")])
    switch = _disk(monkeypatch, tmp_path, "ab01", (record.TRIALS,))
    with _host(service) as host:
        _passes(host, service, cage, 10.0)
        before = _health(host)

        def broken():
            raise ValueError("a row of the page's own")

        service.kiosk.frame = broken
        switch["on"] = False
        _passes(host, service, cage, 45.0)
        after = _health(host)

    assert _keys(before)["subject"] == "ab01" and before["verdict"] == "degraded"
    assert f"ab01's {record.TRIALS} is behind" in _keys(before)["state"]
    assert _keys(after)["subject"] == "cd02"
    assert after["verdict"] == "ok" and "behind" not in _keys(after)["state"]


@pytest.mark.parametrize("fallback", ["kept", "bare"])
def test_a_pause_after_the_kiosk_page_broke_is_down(tmp_path, zone, fallback):
    """The kiosk's page cannot be built from 7 s -- nor, the second time, the frame kept in its
    place (`kept_frame`), so the service gives the one with nothing read (the re-review, n3); the
    camera stops at 8 s and the kiosk pauses: `/health` is `down`, featuring the pause's own
    sentence -- read from the kiosk, never from the page last built, which had no pause (the Task
    20 review, I3)."""
    from test_kiosk_faults import AT

    zone("UTC")
    cage, service = _faulting(tmp_path, "camera")
    with _host(service) as host:
        _passes(host, service, cage, AT - 1.0)
        before = _health(host)

        def broken():
            raise ValueError("a row of the page's own")

        service.kiosk.frame = broken
        if fallback == "bare":
            service.kiosk.kept_frame = broken
        _passes(host, service, cage, AT + 0.5)
        sent = _publish(host, service).kiosk_frame
        assert service.kiosk.paused_for is not None
        during = _health(host)

    assert before["verdict"] == "ok"
    assert during["verdict"] == "down" and during["featured"] == "state"
    assert _keys(during)["state"] == plain_text(service.kiosk.paused_for)
    assert (sent.lanes == ()) == (fallback == "bare") and sent.paused_for is not None


@pytest.mark.parametrize("rows", ["built", "unbuildable", "unread", "unnamed"])
def test_a_lane_a_fault_stopped_after_the_kiosk_page_broke_is_down(tmp_path, zone, rows):
    """The kiosk's page cannot be built -- nor, the second time, any animal's row on it, whose water
    is then read from the ledger; nor, the third, that water, which the row says is the last
    page's (the re-review, n1), or, the fourth, not read at all, for an animal no page has named.
    ab01's run raises in its trial and a fault stops its lane: `/health` is `down`, naming ab01,
    from the lane as it is now (the Task 20 review, I3), with the lane's reason, and **never the
    console's note on its own figures** (the re-review 2, p2)."""
    from test_kiosk_doses import _earn, _lanes

    from test_kiosk_water import _log

    from wl_xcon import kiosk

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {})
    _lanes(service, cage, "ab01")
    with _host(service) as host:
        _publish(host, service)
        before = _health(host)

        def broken():
            raise ValueError("a row of the page's own")

        service.kiosk.frame = broken
        if rows != "built":
            service.kiosk._lane_row = lambda *_: broken()
        calibration, service.kiosk.calibration = service.kiosk.calibration, None
        with pytest.raises(kiosk.Uncalibrated):
            _earn(service, "ab01")
        service.kiosk.calibration = calibration
        if rows in ("unread", "unnamed"):
            service.kiosk.day_figures = lambda *_: broken()
        if rows == "unnamed":
            service.kiosk._page.frame = None
        (row,) = [row for row in _publish(host, service).kiosk_frame.lanes if row.animal == "ab01"]
        body = _health(host)

    (stopped,) = _log(service, "lane_stopped")
    note = {"unread": " · water as the last page showed it",
            "unnamed": " · water not read, 0 is no figure"}.get(rows, "")
    assert row.faulted and stopped["why"] and row.said == stopped["why"] + note
    assert before["verdict"] == "ok"
    assert body["verdict"] == "down" and body["featured"] == "state"
    assert _keys(body)["state"] == plain_text(
        f"ab01 can no longer earn water at the kiosk: a fault stopped its lane ({stopped['why']})")


# --- an animal that can earn no water is never silent (the final review, I3) ------------------------


def _unrebuildable(tmp_path):
    """ab01's lane ran and paid; `wlx taskd` was killed, and the lane's `config.json` is damaged."""
    from test_kiosk_doses import _earn, _lanes
    from test_kiosk_open import FIRST

    cage, service = _water_kiosk(tmp_path, {1: "ab01"})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    config = cage.sessions / FIRST / "ab01" / "xcon" / "config.json"
    whole = config.read_text()
    config.write_text(whole[:8])
    return cage, service, config, whole


def test_a_lane_that_cannot_be_rebuilt_after_a_restart_is_down_acknowledged_or_not(tmp_path, zone):
    """ab01 was earning its water; after a restart its lane cannot be rebuilt as it arrives:
    `/health` is `down`, naming it and why, before the restart is acknowledged and after, and after
    a second restart before ab01 has come back; and `ok` once the lane is rebuilt."""
    from test_kiosk_restart import _restarted
    from test_service import BY

    from wl_xcon import link

    zone("UTC")
    cage, _, config, whole = _unrebuildable(tmp_path)
    again, _ = _restarted(cage)
    with _host(again) as host:
        _publish(host, again)
        assert again.kiosk.open_lane("ab01", cage.clock.wall()) is None
        _publish(host, again)
        before = _health(host)
        _publish(host, again, link.AcknowledgeRestart(by=BY))
        _publish(host, again)
        after = _health(host)
    twice, _ = _restarted(cage)
    with _host(twice) as host:
        _publish(host, twice, link.AcknowledgeRestart(by=BY))
        _publish(host, twice)
        second = _health(host)
        config.write_text(whole)
        assert twice.kiosk.open_lane("ab01", cage.clock.wall()) is not None
        _publish(host, twice)
        _publish(host, twice)
        rebuilt = _health(host)
    # Rebuilt since, so a third restart, ab01 not yet back, does not say it again.
    thrice, _ = _restarted(cage)
    with _host(thrice) as host:
        _publish(host, thrice, link.AcknowledgeRestart(by=BY))
        _publish(host, thrice)
        assert thrice.kiosk.lanes == {}
        restarted = _health(host)

    for body in (before, after, second):
        assert body["verdict"] == "down" and body["featured"] == "state"
        state = _keys(body)["state"]
        assert state.startswith("ab01 can no longer earn water at the kiosk: its lane could not be "
                                "rebuilt after the restart (its record in kiosk session")
    assert rebuilt["verdict"] == restarted["verdict"] == "ok"


def test_an_animal_refused_a_lane_it_never_had_is_not_down(tmp_path, zone):
    """cd02 never ran before the restart, so its refused lane is said on the page and is no fault:
    the restart, acknowledged, leaves `/health` `ok`."""
    from test_kiosk_doses import _lanes
    from test_kiosk_restart import _restarted
    from test_service import BY

    from wl_xcon import assignment, link

    zone("UTC")
    cage, service = _water_kiosk(tmp_path, {})
    _lanes(service, cage, "ab01")
    assignment.path(cage.subjects, "cd02").unlink()
    again, _ = _restarted(cage)
    with _host(again) as host:
        assert again.kiosk.open_lane("cd02", cage.clock.wall()) is None
        _publish(host, again, link.AcknowledgeRestart(by=BY))
        _publish(host, again)
        assert _health(host)["verdict"] == "ok"


def test_a_lane_a_fault_stopped_is_still_down_after_a_restart(tmp_path, zone):
    """A fault stopped ab01's lane for the session; `wlx taskd` starts again and the restart is
    acknowledged: ab01 can still earn no water, and `/health` still says so."""
    from test_kiosk_doses import _opened
    from test_kiosk_restart import _restarted
    from test_service import BY, _step

    from wl_xcon import link

    zone("UTC")
    cage, service = _opened(tmp_path, script=[_cage.arrive(1.0, "ab01"), _cage.leave(60.0)])
    cage.clock.advance(1.5)
    _step(service)
    service.kiosk.calibration = None  # its next reward is refused, which stops its lane
    _step(service)
    assert service.kiosk.lanes["ab01"].state == "stopped"
    cage.clock.advance(61.0)  # ab01 has left, so nothing rebuilds its lane
    again, _ = _restarted(cage)
    with _host(again) as host:
        _publish(host, again, link.AcknowledgeRestart(by=BY))
        _publish(host, again)
        body = _health(host)
    assert again.kiosk.lanes == {}
    assert body["verdict"] == "down"
    assert _keys(body)["state"].startswith(
        "ab01 can no longer earn water at the kiosk: a fault stopped its lane")


def test_a_kiosk_with_no_pump_calibration_is_down_restarted_acknowledged_or_not(tmp_path, zone):
    """A kiosk open with no pump calibration opens no lane and gives no reward: `/health` is `down`,
    saying no animal can earn water and why -- as it opens, and after a restart that is
    acknowledged."""
    from test_kiosk_open import _kiosk_open, _service
    from test_kiosk_restart import _restarted
    from test_service import BY, _step

    from wl_xcon import link

    zone("UTC")
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01"), _cage.Animal("cd02")], [])
    service = _service(cage, calibrated=False)
    service.identity = cage.asserted
    _step(service, _kiosk_open())
    with _host(service) as host:
        _publish(host, service)
        opened = _health(host)
    again, _ = _restarted(cage)
    with _host(again) as host:
        _publish(host, again, link.AcknowledgeRestart(by=BY))
        _publish(host, again)
        restarted = _health(host)
    for body in (opened, restarted):
        assert body["verdict"] == "down" and body["featured"] == "state"
        assert _keys(body)["state"].startswith(
            "no animal can earn water at the kiosk: no dose calibration")
