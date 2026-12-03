"""`GET /health`'s body (P4d-2b spec §3): the verdict table, the readings, and the
contract against `wl-preproc`'s own `HealthResponse`.

**The contract tests are not allowed to skip in CI.** A missing `wl-preproc`
checkout skips them locally and fails them under `WLX_REQUIRE_PREPROC=1`, the same
guard `test_gaze.py` and `test_calibration.py` use: a `/health` wl-works might refuse
is not a `/health`.
"""

from __future__ import annotations

import itertools
import json
import math
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from _frames import ENDPOINT, frame, idle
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
    from wl_preproc.contracts.protocol import SCHEMA_VERSION, HealthResponse
    from wl_preproc.contracts.protocol import plain_text as their_plain_text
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
DEMO = Stranded("demo-20261114-101010", "REFERENCE", 1_699_990_000.0, demo_folder=True)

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
        "demo-20261114-101010 · REFERENCE · demo · return not recorded"
    )
    beside, _ = CASES["stranded demo beside an animal"]
    assert rows(beside)["state"]["value"] == (
        "idle · no session open · an animal's return is not recorded"
    )
    assert rows(beside)["stranded"]["value"] == (
        "2027-01-13_01 · b · return not recorded · "
        "demo-20261114-101010 · REFERENCE · demo · return not recorded"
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
    out = Stranded("demo-20270114-0900", "REFERENCE", LEFT)
    for found in (
        frame(demo=True, left_cage_at=LEFT, returned_at=None),
        idle(demo=True, stranded=(out,)),
    ):
        assert not set(CONTRACT) & set(_keys(_body(found))), found
    # The same entry, the service not a demo's: published, so the demo is what kept it out.
    assert _keys(_body(idle(stranded=(out,))))["subject"] == "reference"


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
    both. **A demo keeps its folder's spelling, `REFERENCE`**: the test monkey is no animal of
    wl.works' and has no ID (the PI's approval of the rig readings merge, 2026-11-29). The ordinary
    case is unchanged: an animal whose folder is its ID, and a record that cannot be read."""

    def line(*found):
        return _keys(_body(idle(stranded=found)))["stranded"]

    assert line(Stranded("2027-01-14_01", "Ziggy", LEFT)) == (
        "2027-01-14_01 · ziggy · return not recorded")
    assert line(Stranded("2027-01-14_01", "Ziggy", LEFT))[len("2027-01-14_01 · "):].startswith(
        _keys(_body(idle(stranded=(Stranded("2027-01-14_01", "Ziggy", LEFT),))))["subject"])
    assert line(Stranded("demo-20270114-0900", "REFERENCE", LEFT, demo=True)) == (
        "demo-20270114-0900 · REFERENCE · demo · return not recorded")
    assert line(Stranded("demo-20270114-0900", "REFERENCE", LEFT, demo=True,
                         demo_folder=True)) == (
        "demo-20270114-0900 · REFERENCE · demo · return not recorded")
    assert line(Stranded("demo-20270114-0800", "REFERENCE", LEFT, demo_folder=True)) == (
        "demo-20270114-0800 · REFERENCE · demo · return not recorded")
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
        Stranded("demo-20270114-0800", "REFERENCE", 1_799_000_000.0, demo_folder=True),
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
    for animal in ("REFERENCE", "Ziggy"):
        (subjects / animal).mkdir(parents=True)
        (subjects / animal / "bounds.py").write_text(
            bounds.replace('subject="REFERENCE"', f'subject="{animal}"')
        )
    shutil.copy("tasks/reference_subject.py", subjects / "REFERENCE" / "settings.py")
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
