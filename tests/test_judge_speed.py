"""How the rig's judge of a draft is kept within its budget (XC-559; the setting drawings fix wave's
I1, the PI, 2026-11-25: "Make it fast or turn it off"): what it spent its time on, asked once.

`tools/measure_draft_check.py` found a fixed cost in every judge whatever the draft. A profile put
it in the layout checks (`check.laid_out`), which ask every structure's whole load-time check
(`check.check`) for each block and condition, and in those, each color set's reach on the panel
(`check.reachable_top`), realized afresh for every structure, place and draft. Both are pure, and
what they read is frozen, so each is asked once for what it was asked of and kept, bounded. These
tests hold that: a second asking asks nothing again, a different asking asks afresh, and what comes
back is what a fresh asking gives. The judge's own tests (`tests/test_taskd_judge.py`, the cross-
check against a real change included) hold that no judgment moved.

Engine test material, run only in the simulator: no number here is a timing claim about the rig.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from _demo import ALLOCATION, xtasks_or_skip
from _rig import DIRECT
from wl_xcon import check
from wl_xcon.cli import _load_allocation, _load_task
from wl_xcon.declarations import color_set_lights
from wl_xcon.photometry import SRGB



@pytest.fixture(scope="module")
def popout():
    return _load_task(xtasks_or_skip() / "popout_search.py")


@pytest.fixture(scope="module")
def allocation():
    return _load_allocation(Path(ALLOCATION))


def _counting(monkeypatch, name: str) -> list:
    """`check.<name>` counting its calls, each still made."""
    real, calls = getattr(check, name), []

    def counted(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(check, name, counted)
    return calls


def test_a_reach_probe_is_realized_once_per_set_panel_and_luminance(popout, monkeypatch):
    """`reachable_top` asked twice alike realizes nothing the second time and answers the same; on
    another panel object it realizes afresh, never answering from the first panel's probes."""
    (light, *_) = color_set_lights(popout)
    realized = _counting(monkeypatch, "realize")

    first = check.reachable_top(light.colorset, SRGB, 1.0, 400.0)
    asked = len(realized)
    again = check.reachable_top(light.colorset, SRGB, 1.0, 400.0)

    assert asked > 0
    assert again == first
    assert len(realized) == asked, "the second asking realized the set again"
    other = dataclasses.replace(SRGB)
    assert check.reachable_top(light.colorset, other, 1.0, 400.0) == first
    assert len(realized) > asked, "another panel was answered from the first panel's probes"


def test_a_structure_is_checked_once_for_each_way_its_settings_are_pinned(
        popout, allocation, monkeypatch):
    """`laid_out` at the same values twice checks no structure the second time and finds the
    same; at another value it checks every structure again, and finds what a fresh checking
    finds."""
    starts = {param.name: param.start for param in popout.params}
    asked = dict(allocation=allocation, geometry=DIRECT, calibration=SRGB)
    checked = _counting(monkeypatch, "check")

    first = check.laid_out(popout, starts, **asked)
    once = len(checked)
    again = check.laid_out(popout, starts, **asked)

    assert once >= len(popout.structures)
    assert again == first
    assert len(checked) == once, "the same values checked a structure again"
    crowded = check.laid_out(popout, {**starts, "set_size": 36}, **asked)
    assert len(checked) >= once + len(popout.structures)
    monkeypatch.setattr(check, "_CHECKED", {})
    monkeypatch.setattr(check, "_SHOWN", {})
    assert check.laid_out(popout, {**starts, "set_size": 36}, **asked) == crowded
    assert crowded != first


def test_what_a_kept_check_hands_out_is_its_own(popout, allocation):
    """A kept checking is handed out as a new list each time, so a caller that changes the list it
    got changes nothing a later caller gets."""
    starts = {param.name: param.start for param in popout.params}
    asked = dict(allocation=allocation, geometry=DIRECT, calibration=SRGB)
    first = check.laid_out(popout, {**starts, "set_size": 36}, **asked)
    first.clear()
    assert check.laid_out(popout, {**starts, "set_size": 36}, **asked)


# --- the layout in force, made as a run starts -------------------------------------------------
#
# A draft is judged against the layout at the values in force (`Session._laid`), which a run makes
# when something first asks for it. Asked by a draft's judge, it was the first judge's to make: the
# whole layout twice over in one pass. It is made at the run's first boundary instead, beside the
# description (`Session._publish`), so no judge pays for it there.


def test_the_layout_in_force_is_made_at_the_run_first_boundary(tmp_path):
    """After the run's first frame, the layout at the values in force is made, with nothing
    judged or changed, and it is what a judge would have made."""
    from test_taskd_judge import _Boundary, _session

    got = {}
    link = _Boundary(at=1, after=lambda session: got.setdefault("laid", session._laid))
    session = _session(tmp_path, link)

    assert got["laid"] is not None, "the run's first frame left the layout in force unmade"
    session._laid = None
    remade = session._layout_change({}).new
    assert session._laid == got["laid"]
    assert remade == ()


def test_a_layout_that_cannot_be_made_as_the_run_starts_stops_nothing(tmp_path, monkeypatch):
    """A layout check that raises at the run's first boundary leaves the layout unmade, to be made
    when asked, and the run goes on to its stop."""
    from test_taskd_judge import AT, _Boundary, _session
    from wl_xcon.taskd import Session

    def broken(self, *args, **kwargs):
        raise RuntimeError("a layout check failed")

    got = {}
    monkeypatch.setattr(Session, "_layouts", broken)
    link = _Boundary(at=1, after=lambda session: got.setdefault("laid", session._laid))
    session = _session(tmp_path, link)

    assert "laid" in got and got["laid"] is None
    assert link.drains >= AT, "the run stopped at its first boundary"
    assert session.stopped_because is not None


def test_after_a_change_applies_the_layout_in_force_is_made_from_what_was_checked(
        tmp_path, monkeypatch):
    """A real change checks the layout it leaves as it is set; once it applies, the values in force
    are those, so the layout in force is made again without checking any structure anew."""
    from test_taskd_judge import AT, JAKE, _Boundary, _session
    from wl_xcon.link import SetParameter

    got = {}

    def later(session):
        checked = _counting(monkeypatch, "check")
        session._laid = None
        session._layout_change({})
        got["checked"] = len(checked)
        monkeypatch.undo()

    link = _Boundary({AT: [SetParameter(name="set_size", value=8, by=JAKE)]}, later=later)
    _session(tmp_path, link)

    assert got["checked"] == 0, "the layout in force was checked anew after the change applied"
