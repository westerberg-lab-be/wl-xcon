"""Stranded sessions (P4d-2b spec §6.1): found from their records after a restart, and
their returns taken under `welfare`'s rules."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from _sessions import WALL, bounds
from wl_xcon import actor, marks, resume, stranded
from wl_xcon.actor import Box
from wl_xcon.bounds import Exceeded
from wl_xcon.link import Stranded, _quoted
from wl_xcon.record import welfare_note
from wl_xcon.resume import PREDATES

#: What `find` says of a record whose welfare notes it cannot read.
UNREADABLE = "its welfare record cannot be read"


def _notes(root, session_id, *rows):
    directory = root / session_id / "xcon"
    directory.mkdir(parents=True)
    for kind, at in rows:
        welfare_note(directory, kind=kind, subject="A", was=at, now=at, reason="",
                     by=Box("jake"), how="t", recorded_at=at)
    return directory


def _config(directory, **over):
    """A `config.json` as a session writes one at open (`taskd.Session._fixed_config`),
    with what `resume.read` reads of it."""
    config = {
        "session_id": directory.parent.name, "subject": "A", "service": True,
        "deployment": "rig_chaired", "session_kind": "training",
        "bounds": {"ceilings": {}, "minima": {}},
        "versions": {"bounds": "b.py", "rig": "r.py", "subject_settings": ""},
        "setup": {"view": "direct"}, "already_delivered_today": 40.0,
    }
    config.update(over)
    (directory / "config.json").write_text(json.dumps(config))


def test_a_session_with_a_departure_and_no_return_is_stranded(tmp_path):
    _notes(tmp_path, "2027-01-13_01", ("session opened", WALL - 900), ("departure", WALL - 900))
    _notes(tmp_path, "2027-01-13_02", ("departure", WALL - 800), ("returned", WALL - 100))
    _notes(tmp_path, "2027-01-13_03", ("departure", WALL - 700), ("return not recorded", WALL - 600))
    (tmp_path / "2027-01-13_04").mkdir()

    assert [(s.session_id, s.subject, s.left_at) for s in stranded.find(tmp_path)] == [
        ("2027-01-13_01", "A", WALL - 900),
        ("2027-01-13_03", "A", WALL - 700),
    ]


def test_a_record_with_a_torn_line_is_stranded_and_unreadable(tmp_path):
    directory = _notes(tmp_path, "2027-01-13_01", ("departure", WALL - 900), ("returned", WALL - 60))
    with (directory / "welfare_notes.jsonl").open("a") as handle:
        handle.write('{"kind": "depart')

    assert stranded.find(tmp_path) == [Stranded("2027-01-13_01", "", None, False, UNREADABLE)]


def test_a_record_that_is_not_a_readable_file_is_stranded_and_unreadable(tmp_path):
    """Fix round 1 of Task 7: an `OSError` reading it -- a folder where the file should
    be, or one this host may not read -- fails closed, as a torn line does."""
    (tmp_path / "2027-01-13_01" / "xcon" / "welfare_notes.jsonl").mkdir(parents=True)

    assert stranded.find(tmp_path) == [Stranded("2027-01-13_01", "", None, False, UNREADABLE)]


def test_a_stranded_session_a_resume_can_read_is_flagged_resumable(tmp_path):
    """XC-026 spec §8a item 4: the page offers *resume* only where `resume.read` can
    read the record, so `find` asks it."""
    _config(_notes(tmp_path, "2027-01-13_01", ("departure", WALL - 900)))

    assert stranded.find(tmp_path) == [Stranded("2027-01-13_01", "A", WALL - 900, True, "")]


def test_a_stranded_session_recorded_before_xc026_is_flagged_not_resumable_saying_why(tmp_path):
    """Spec §4: a record without the day's earlier fluid cannot be resumed, and the page
    says why with `resume`'s own sentence."""
    _config(_notes(tmp_path, "2027-01-13_01", ("departure", WALL - 900)))
    path = tmp_path / "2027-01-13_01" / "xcon" / "config.json"
    config = json.loads(path.read_text())
    del config["already_delivered_today"]
    path.write_text(json.dumps(config))

    assert stranded.find(tmp_path) == [Stranded("2027-01-13_01", "A", WALL - 900, False, PREDATES)]


def test_a_stranded_session_with_no_config_is_flagged_not_resumable_naming_it(tmp_path):
    _notes(tmp_path, "2027-01-13_01", ("departure", WALL - 900))

    (found,) = stranded.find(tmp_path)

    assert (found.left_at, found.resumable) == (WALL - 900, False)
    assert "config.json" in found.why


def test_an_unreadable_welfare_record_is_never_resumable(tmp_path):
    """A torn notes file stays `left_at=None` -- its departure is unknown, so neither a
    return nor a resume can be checked against it -- even beside a `config.json` a
    resume could read."""
    directory = _notes(tmp_path, "2027-01-13_01", ("departure", WALL - 900))
    _config(directory)
    with (directory / "welfare_notes.jsonl").open("a") as handle:
        handle.write('{"kind": "retur')

    assert stranded.find(tmp_path) == [Stranded("2027-01-13_01", "", None, False, UNREADABLE)]


def test_no_root_finds_nothing(tmp_path):
    assert stranded.find(tmp_path / "missing") == []


def test_a_kiosk_left_open_is_not_stranded(tmp_path):
    """The kiosk plan's Task 12: a kiosk session writes no departure -- none of its animals leaves
    its cage -- so `find` does not find one left open, nor any of its lanes, each a record under its
    animal's folder (`<sid>/<animal>/xcon/`); the open-without-close rule finds it instead
    (`kiosk.open_kiosks`)."""
    (tmp_path / "2027-01-13_01" / "kiosk").mkdir(parents=True)
    (tmp_path / "2027-01-13_01" / "kiosk" / "session.jsonl").write_text('{"kind": "opened"}\n')
    lane = tmp_path / "2027-01-13_01" / "ab01" / "xcon"
    lane.mkdir(parents=True)
    welfare_note(lane, kind="session opened", subject="ab01", was=WALL, now=WALL, reason="",
                 by=Box("jake"), how="kiosk", recorded_at=WALL)

    assert stranded.find(tmp_path) == []


def test_a_kiosk_lanes_record_is_read_back_from_its_own_folder_with_no_departure(tmp_path):
    """The kiosk plan's Task 12: a lane's record is `<sid>/<animal>/xcon/`, its `config.json` naming
    the kiosk's session and its own animal, read back with no departure; one copied under another
    animal's or session's folder is not that lane, and a departure is never given with a lane."""
    lane = tmp_path / "2027-01-13_01" / "A" / "xcon"
    lane.mkdir(parents=True)
    _config(lane, session_id="2027-01-13_01", deployment="cage_side")

    read = resume.read(lane, None, lane=True)

    assert (read.session_id, read.subject, read.departure) == ("2027-01-13_01", "A", None)
    with pytest.raises(ValueError, match="no departure"):
        resume.read(lane, WALL, lane=True)
    moved = tmp_path / "2027-01-13_02" / "B" / "xcon"
    moved.mkdir(parents=True)
    _config(moved, session_id="2027-01-13_01", deployment="cage_side")
    with pytest.raises(resume.Unresumable, match="not the lane it records"):
        resume.read(moved, None, lane=True)


def test_a_start_rows_ten_thousand_character_run_is_quoted_cut_in_why(tmp_path):
    """XC-299: why a session cannot be resumed is `Stranded.why`, shown on every idle frame and
    the page's banner, and a damaged start row without its run numbers was said with its `run`
    whole. It is quoted cut now, as `link._quoted` cuts the record's other values."""
    directory = _notes(tmp_path, "2027-01-13_01", ("departure", WALL - 900))
    _config(directory)
    value = "r" * 10_000
    (directory / "runs.jsonl").write_text(
        json.dumps({"event": "start", "run": value, "task": "t.py", "bounded": {}}) + "\n"
    )

    (found,) = stranded.find(tmp_path)

    assert (found.left_at, found.resumable) == (WALL - 900, False)
    assert found.why == (
        f"its runs.jsonl start row for run {_quoted(value)} does not record its run and task "
        f"numbers, so the next run's could repeat one in the recording; end it instead"
    )


def test_a_trial_lines_number_of_4300_digits_is_quoted_cut_in_why(tmp_path):
    """XC-299's review, I1: a `trials.jsonl` line naming a trial `trial_starts.jsonl` does not
    was said with its number whole -- 4,300 digits, the most an `int` is said in, made a why of
    4,380 characters on every idle frame. It is quoted cut now, as the record's other values
    are."""
    directory = _notes(tmp_path, "2027-01-13_01", ("departure", WALL - 900))
    _config(directory)
    (directory / "trial_starts.jsonl").write_text(json.dumps({
        "run": 0, "task": "t.py", "trial_number": 1, "trial_in_task": 1,
        "block_in_session": 1, "block_in_task": 1,
    }) + "\n")
    number = 10**4299
    (directory / "trials.jsonl").write_text(json.dumps({
        "trial_number": number, "outcome": "correct", "fluid_ml": 0.0, "last_reward_at": None,
    }) + "\n")

    (found,) = stranded.find(tmp_path)

    assert (found.left_at, found.resumable) == (WALL - 900, False)
    assert found.why == (
        f"its trials.jsonl names trial {_quoted(number)}, which trial_starts.jsonl does not; "
        f"end it instead"
    )


def test_a_folders_long_name_is_quoted_cut_in_why(tmp_path):
    """XC-299's review: a folder copied under another name is said with both names, and a file
    system lets a folder's run to 255 characters, past what a why quotes; it is quoted cut, as
    the session id `config.json` names beside it is."""
    name = "s" * 240
    _config(_notes(tmp_path, name, ("departure", WALL - 900)), session_id="2027-01-13_01")

    (found,) = stranded.find(tmp_path)

    assert (found.left_at, found.resumable) == (WALL - 900, False)
    assert found.why == (
        f"its config.json names session '2027-01-13_01' and its folder is {_quoted(name)}, so "
        f"it is not the session it records; end it instead"
    )


#: A `warnings.jsonl` row as `SessionRecord.warning` writes it, which `resume.read` reads whole.
_ACCEPTED = {
    "code": "head free", "detail": "the head is free",
    "accepted_in": ["training", "piloting", "recording"], "session_kind": "training",
    "by": {"kind": "box", "name": "jake"}, "at": WALL - 800, "at_local": "", "how": "open",
    "run": None,
}


@pytest.mark.parametrize("where", ["config.json", "trials.jsonl", "a number"])
def test_a_readers_long_sentence_is_cut_in_why(tmp_path, where):
    """XC-299: why a session cannot be resumed quoted what its reader said whole, and a reader's
    sentence can be anything: an `OSError`'s quotes the whole path, and `float()`'s every
    character it could not read. Each is cut to `link.TEXT_LIMIT` characters and "…" in
    `Stranded.why` now, as the record's quoted values are, and the sentence around it is whole.
    A damaged `warnings.jsonl` row, whose `Entry` or `actor.from_map` could say anything too,
    leaves the session resumable since XC-352's C11, its sentence cut where it is said (below;
    Task 8's review, M6)."""
    path = where in ("config.json", "trials.jsonl")
    # A folder name of 240 characters: an `OSError` quotes the path, which holds it whole.
    long = "s" * 240 if path else "e" * 10_000
    directory = _notes(tmp_path, long if path else "2027-01-13_01", ("departure", WALL - 900))
    if where == "config.json":
        (directory / "config.json").mkdir()
        start = "its config.json cannot be read ("
    else:
        _config(directory)
    if where == "trials.jsonl":
        (directory / "trials.jsonl").mkdir()
        start = "its trials.jsonl cannot be read ("
    elif where == "a number":
        (directory / "trial_starts.jsonl").write_text("{}\n")
        (directory / "trials.jsonl").write_text(json.dumps({"fluid_ml": long}) + "\n")
        start = "its record cannot be read (ValueError: could not convert string to float: "

    (found,) = stranded.find(tmp_path)

    assert (found.left_at, found.resumable) == (WALL - 900, False)
    assert found.why.startswith(start) and found.why.endswith("; end it instead")
    assert long not in found.why and "…" in found.why


@pytest.mark.parametrize("where", ["a warning", "an actor"])
def test_a_damaged_warning_rows_long_sentence_is_cut_and_the_session_stays_resumable(
    tmp_path, monkeypatch, where
):
    """XC-299's cut, for a damaged `warnings.jsonl` row, which leaves the session resumable since
    XC-352's C11 (the PI, 2026-10-11): why it is not carried quotes what its reader said cut."""
    long = "e" * 10_000
    directory = _notes(tmp_path, "2027-01-13_01", ("departure", WALL - 900))
    _config(directory)
    (directory / "warnings.jsonl").write_text(json.dumps(_ACCEPTED) + "\n")
    if where == "a warning":
        def refused(*_fields):
            raise ValueError(long)

        monkeypatch.setattr(resume, "Entry", refused)
        start = "its warnings.jsonl row 1 is not a warning as the rig lists one ("
    else:
        def not_one(_by):
            raise actor.NotAnActor(long)

        monkeypatch.setattr(resume, "actors", SimpleNamespace(
            from_map=not_one, NotAnActor=actor.NotAnActor, read=actor.read, shown=actor.shown,
        ))
        start = "its warnings.jsonl row 1 has a by that is not an actor's map or null ("

    (found,) = stranded.find(tmp_path)
    (why,) = resume.read(directory, WALL - 900).damaged

    # Resumable, so it has no why; why the row is left out is said in the resume, cut.
    assert (found.resumable, found.why) == (True, "")
    assert why.startswith(start) and long not in why and "…" in why


def test_a_restored_session_takes_its_return_under_the_rules_and_writes_its_rows(tmp_path):
    directory = _notes(tmp_path, "2027-01-13_01", ("departure", WALL - 3 * 3600))
    found = stranded.find(tmp_path)[0]
    restored = stranded.restore(found, bounds(), directory, lambda: WALL)

    with pytest.raises(marks.Owed):
        marks.take_return(restored, WALL - 2 * 3600, confirmed=False, by=Box("jake"), how="the page")
    with pytest.raises(Exceeded, match="having left it at"):
        marks.take_return(restored, WALL - 4 * 3600, confirmed=True, by=Box("jake"), how="the page")
    marks.take_return(restored, WALL - 2 * 3600, confirmed=True, by=Box("jake"), how="the page")

    rows = [json.loads(l) for l in (directory / "welfare_notes.jsonl").read_text().splitlines()]
    assert [row["kind"] for row in rows] == ["departure", "returned", "return confirmed"]
    assert rows[1]["reason"] == stranded.RESTORED
    assert stranded.find(tmp_path) == []


def test_an_unreadable_or_another_animals_stranded_session_is_refused(tmp_path):
    with pytest.raises(Exceeded, match="cannot be read"):
        stranded.restore(Stranded("x", "", None), bounds(), tmp_path, lambda: WALL)
    with pytest.raises(Exceeded, match="'B'"):
        stranded.restore(Stranded("x", "A", WALL), bounds(subject="B"), tmp_path, lambda: WALL)
