"""**What the kiosk page calls today is the lab day, not the session** (the final whole-branch review's I2,
2026-12-12): a kiosk ended and opened again on one day goes on showing each animal's water and
trials of that day, its earlier sessions read from their logs once, as it opens or resumes. One that
cannot be read is said beside the figures, never taken as nothing. What a lane stops at counts its
session, as before. Through `Service.step`, the folders real."""

from __future__ import annotations

import json
import os

import pytest

from test_kiosk_controls import _scripted
from test_kiosk_doses import ANIMALS, ML, _boundary, _earn, _lanes
from test_kiosk_open import FIRST, SECOND, _block, _kiosk_open
from test_kiosk_restart import _restarted
from test_kiosk_water import _kiosk, _to
from test_service import BY, _end, _step
from wl_xcon import kiosk, listing

DAY = "2027-01-14"


def _log(cage, session: str = FIRST):
    return cage.sessions / session / "kiosk" / "session.jsonl"


def _morning(tmp_path, at="2027-01-14T09:00:00", drinks=None):
    """A session of one morning: ab01 earns two doses and drinks one, cd02 drinks the other, and a
    press of three doses nobody is seen drinking; two trials, then its End."""
    cage, service = _kiosk(tmp_path, drinks or {1: "ab01", 2: "cd02", 3: None}, at=at)
    _lanes(service, cage, *ANIMALS)
    _earn(service, "ab01")
    _earn(service, "ab01")
    service.kiosk.manual_reward(BY)
    _boundary(service)
    return cage, service


def _reopened(cage, service):
    """The kiosk ended and opened again; its page."""
    _step(service, _end(returned=None))
    assert service.kiosk is None
    _step(service, _kiosk_open(kiosk=_block(enrolled=ANIMALS)))
    assert service.kiosk.session_id == SECOND
    return _page(service)


def _page(service):
    return _step(service).kiosk_frame


def _shown(page) -> dict:
    return {row.animal: (pytest.approx(row.received_seen_ml), pytest.approx(row.earned_ml),
                         row.trials, row.percent_correct) for row in page.lanes}


MORNING = {"ab01": (ML, 2 * ML, 2, 100.0), "cd02": (ML, 0.0, 0, None)}


def test_a_kiosk_opened_again_the_same_day_goes_on_showing_the_days_water_and_trials(tmp_path):
    """Ended and opened again, the page shows what it showed before: each animal's water and trials,
    the water commanded, the dose nobody drank and the one drunk by another, each naming its
    session, and nothing said to be missing."""
    cage, service = _morning(tmp_path)
    before = _page(service)
    assert _shown(before) == MORNING and before.trials_today == 2

    after = _reopened(cage, service)

    assert _shown(after) == MORNING and after.trials_today == 2
    assert after.water_today_ml == pytest.approx(before.water_today_ml) == pytest.approx(5 * ML)
    (unattributed,), (shared,) = after.unattributed, after.shared
    assert "dose 3" in unattributed.said and FIRST in unattributed.said
    assert "dose 2" in shared.said and FIRST in shared.said
    assert after.earlier_unread == ""


def test_the_days_figures_add_up_over_its_sessions_as_the_listing_lists_them(tmp_path):
    """The second session's own doses and trials add to the first's, and the page's day is the sum of
    the two sessions `GET /sessions` lists."""
    cage, service = _morning(tmp_path)
    _reopened(cage, service)
    _scripted(service, {"ab01": "target"})
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _boundary(service)
    page = _page(service)

    assert _shown(page)["ab01"] == (2 * ML, 3 * ML, 3, 100.0)
    listed = {}
    for entry in listing.Listing(cage.sessions).page(None, None)["sessions"]:
        for subject in entry["subjects"]:
            listed[subject["subject"]] = listed.get(subject["subject"], 0.0) + sum(
                mark["ml"] for mark in subject["received"].values())
    assert listed == {row.animal: pytest.approx(row.received_seen_ml + row.received_credited_ml)
                      for row in page.lanes}


def test_what_a_lane_stops_at_still_counts_its_session_alone(tmp_path):
    """The day's earlier sessions are shown, never counted toward a stop: the second session's lane
    starts at no trial and no fluid, and the session's own figures and reconciliation hold its own
    doses alone."""
    cage, service = _morning(tmp_path)
    _reopened(cage, service)
    (lane,) = _lanes(service, cage, "ab01")
    assert lane.count == 0 and lane.session.welfare.commanded == 0.0
    assert service.kiosk.day_figures("ab01", DAY).earned_ml == 0.0
    assert service.kiosk.reconciliation(DAY).commanded == 0.0


def test_a_session_that_ran_past_midnight_gives_today_only_todays_part(tmp_path):
    """A session of the 14th that ran into the 15th, ended and opened again on the 15th: the page shows
    the 15th's dose and trial alone; and past the next midnight it shows nothing of them."""
    cage, service = _kiosk(tmp_path, {1: "ab01", 2: "ab01"}, at="2027-01-14T23:30:00")
    _lanes(service, cage, "ab01")
    _earn(service, "ab01")
    _boundary(service)
    _to(cage, "2027-01-15T08:00:00")
    _earn(service, "ab01")
    _boundary(service)
    _step(service, _end(returned=None))
    _step(service, _kiosk_open(kiosk=_block(enrolled=ANIMALS)))
    assert _shown(_page(service))["ab01"] == (ML, ML, 1, 100.0)

    _to(cage, "2027-01-16T00:00:05")
    assert _shown(_page(service))["ab01"] == (0.0, 0.0, 0, None)


def test_a_restart_reads_the_days_earlier_sessions_again(tmp_path):
    cage, service = _morning(tmp_path)
    _reopened(cage, service)
    again, _ = _restarted(cage)
    assert again.kiosk.session_id == SECOND
    assert _shown(_page(again)) == MORNING


def test_the_days_earlier_sessions_are_read_as_the_kiosk_opens_and_never_after(
        tmp_path, monkeypatch):
    """Read once: no boundary, no trial and no page built afterwards reads an earlier log."""
    cage, service = _morning(tmp_path)
    _reopened(cage, service)
    (lane,) = _lanes(service, cage, "ab01")

    def read(*args):
        raise AssertionError("an earlier session was read again")

    monkeypatch.setattr(kiosk, "_log_lines", read)
    monkeypatch.setattr(kiosk._Earlier, "read", read)
    _earn(service, "ab01")
    cage.clock.advance(60.0)
    page = _page(service)
    assert _shown(page)["ab01"][2] == 3 and page.earlier_unread == ""


@pytest.mark.parametrize("damage, said", [
    ("not text", "an earlier session today could not be read (2027-01-14_01)"),
    ("shut", "an earlier session today could not be read (2027-01-14_01)"),
    ("a line", "an earlier session today could not be read in full (2027-01-14_01)"),
    ("trials shut", "an earlier session today could not be read in full (2027-01-14_01)"),
])
def test_an_earlier_session_that_cannot_be_read_is_said_never_taken_as_nothing(
        tmp_path, damage, said):
    """The morning's log is no longer readable -- not text, or its folder shut -- or one line of it is
    damaged, or ab01's trials cannot be read: the kiosk opens, and its page says so beside the
    figures, with what could be read counted."""
    cage, service = _morning(tmp_path)
    _step(service, _end(returned=None))
    log = _log(cage)
    trials = cage.sessions / FIRST / "ab01" / "xcon" / "trials.jsonl"
    shut = {"shut": log.parent, "trials shut": trials}.get(damage)
    if shut is not None and os.geteuid() == 0:
        pytest.skip("root reads every file")
    if damage == "not text":
        log.write_bytes(b"\xff\xfe" * 40)
    elif damage == "a line":
        lines = log.read_text().splitlines()
        at = next(i for i, line in enumerate(lines) if json.loads(line)["kind"] == "charged")
        lines[at] = lines[at][:30]
        log.write_text("\n".join(lines) + "\n")
    else:
        shut.chmod(0)
    try:
        _step(service, _kiosk_open(kiosk=_block(enrolled=ANIMALS)))
        assert service.kiosk is not None
        page = _page(service)
    finally:
        if shut is not None:
            shut.chmod(0o755)
    assert page.earlier_unread == said
    assert _shown(page)["cd02"][0] == (ML if "in full" in said else 0.0)


def test_an_old_session_that_cannot_be_read_is_not_said_for_ever(tmp_path):
    """A log of an earlier day that cannot be read, last written that day, holds nothing of today."""
    cage, service = _morning(tmp_path)
    _step(service, _end(returned=None))
    log = _log(cage)
    log.write_bytes(b"\xff\xfe" * 40)
    os.utime(log, (cage.clock.wall(), cage.clock.wall()))
    _to(cage, "2027-01-15T09:00:00")
    _step(service, _kiosk_open(kiosk=_block(enrolled=ANIMALS)))
    assert service.kiosk is not None
    assert _page(service).earlier_unread == ""


def test_a_demo_kiosks_session_is_no_animals_water_today(tmp_path):
    """A session whose `opened` row says it was a demo adds nothing to the day."""
    cage, service = _morning(tmp_path)
    _step(service, _end(returned=None))
    log = _log(cage)
    lines = [json.loads(line) for line in log.read_text().splitlines()]
    lines[0]["demo"] = True
    log.write_text("".join(json.dumps(line) + "\n" for line in lines))
    _step(service, _kiosk_open(kiosk=_block(enrolled=ANIMALS)))
    page = _page(service)
    assert _shown(page)["ab01"] == (0.0, 0.0, 0, None) and page.earlier_unread == ""


def test_a_session_closed_on_an_earlier_lab_day_is_passed_over_by_its_last_line(
        tmp_path, monkeypatch):
    """**`kiosk._closed_before`**: an earlier session whose `closed` row is of a lab day before today
    holds nothing of today, so the kiosk opened the next day reads only that last line, never the log
    through (`_log_lines`); one closed today is read, as the tests above have it."""
    cage, service = _morning(tmp_path)
    _step(service, _end(returned=None))
    _to(cage, "2027-01-15T09:00:00")
    read = []
    lines = kiosk._log_lines
    monkeypatch.setattr(kiosk, "_log_lines", lambda path: (read.append(path), lines(path))[1])

    _step(service, _kiosk_open(kiosk=_block(enrolled=ANIMALS)))

    assert service.kiosk is not None
    assert _log(cage) not in read
    assert _page(service).earlier_unread == ""
