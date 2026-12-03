"""The warnings list's sources and rules (engine spec §19.2): each entry says what is imperfect
and the session kinds it is acceptable in."""

import re
import unicodedata
from datetime import date, timedelta

import pytest

from _calibrations import measured
from wl_xcon import warnlist
from wl_xcon.animals import Nickname
from _rig import RIG
from wl_xcon.findings import NOT_RECORDING, SESSION_KINDS, Finding
from wl_xcon.geometry import SubjectSettings
from wl_xcon.link import NOTE_LIMIT, PreflightItem
from wl_xcon.photometry import SRGB, Calibration
from wl_xcon.warnlist import Entry
from wl_xcon.welfare import Deployment

TODAY = date(2027, 1, 20)


def _measured(days_before: int) -> Calibration:
    """The shared measured test panel (`_calibrations.measured`), measured `days_before` days
    before `TODAY`."""
    return measured(measured_on=(TODAY - timedelta(days=days_before)).isoformat())


def test_the_default_calibration_is_one_entry_acceptable_in_every_kind():
    (entry,) = warnlist.of_calibration(SRGB, TODAY)

    assert (entry.code, entry.accepted_in) == ("default calibration", SESSION_KINDS)
    assert "sRGB standard" in entry.detail and "80 cd/m²" in entry.detail and "UNVERIFIED" in entry.detail


@pytest.mark.parametrize("days, listed", [(0, False), (30, False), (31, True), (400, True)])
def test_a_calibration_is_listed_past_thirty_days_and_never_refused(days, listed):
    found = warnlist.of_calibration(_measured(days), TODAY)

    assert bool(found) is listed
    if listed:
        (entry,) = found
        assert (entry.code, entry.accepted_in) == ("calibration age", SESSION_KINDS)
        assert f"{days} days ago" in entry.detail and "rig1" in entry.detail


def test_a_calibration_dated_after_today_is_a_warning_in_every_kind_to_check_the_clock():
    """XC-352's E2 (the PI, 2026-10-11): its date or this host's clock is wrong, which a warning
    says, in every session kind, never a refusal (until then no kind accepted it)."""
    (entry,) = warnlist.of_calibration(_measured(-1), TODAY)

    assert (entry.code, entry.accepted_in) == ("calibration age", SESSION_KINDS)
    assert [warnlist.refused([entry], kind) for kind in SESSION_KINDS] == [[]] * 3
    assert "after today" in entry.detail and "check this host's clock" in entry.detail


def test_a_calibration_that_will_not_load_is_a_warning_that_the_default_runs_in_its_place():
    """XC-352's E1 (the PI, 2026-10-11): the session falls back to the sRGB default with a
    warning, in every kind, quoting why the record would not load -- cut, so the whole sentence
    stays within what an open's form sends back (`link.NOTE_LIMIT`)."""
    refusal = "refused: the calibration tests/_rig.py names, cal.json: it is not JSON (Expecting value)"

    (entry,) = warnlist.of_unloaded(refusal)
    (long,) = warnlist.of_unloaded("refused: " + "x" * 2_000)

    assert (entry.code, entry.accepted_in) == ("calibration record", SESSION_KINDS)
    assert entry.detail.startswith(refusal)
    assert "this session runs on the default calibration, the sRGB standard" in entry.detail
    # Said so it fits a rig whose calibration is no path as well as a record (the final review,
    # row 13): `wlx run` and `wlx check` fall back for either, as `wlx taskd` does.
    assert "until the rig's calibration is repaired and read again" in entry.detail
    assert len(long.detail) <= NOTE_LIMIT and "…" in long.detail
    # Cut in its middle: a record's refusal names its path first and why it would not load last.
    assert long.detail.startswith("refused: xxx")
    # The default's own warning says why it stands in, never that the rig names none (the
    # warnings-over-refusals review's M4).
    (default,) = warnlist.of_calibration(SRGB, TODAY, unloaded=True)
    assert default.detail.startswith("the calibration the rig names would not load, so ")


def test_a_refusal_too_long_to_quote_whole_keeps_its_head_and_its_tail():
    """Task 6's minor (the final review, row 14): the middle cut was pinned by a refusal all of
    one letter, whose kept tail cannot be told from its head. A record's refusal names its path
    first and why it would not load last: the head keeps the first, the tail the second, and
    the cut is between them, the sentence exactly `link.NOTE_LIMIT` long."""
    refusal = ("refused: the calibration rig.py names, " + "/deep" * 200
               + "/cal.json: it is not JSON (Expecting value)")

    (entry,) = warnlist.of_unloaded(refusal)
    head, cut, tail = entry.detail.partition("…")

    assert cut and len(entry.detail) == NOTE_LIMIT
    assert head.startswith("refused: the calibration rig.py names, /deep")
    assert "/deep/deep/cal.json: it is not JSON (Expecting value); this session runs on the " \
        "default" in tail


def test_a_refusal_an_open_quotes_carries_no_control_character():
    """Task 6's minor (the final review, row 15): the page sends an open's warning back exactly as
    its HTML attribute gives it, and an attribute turns a carriage return into a line feed and a
    NUL into U+FFFD, so a record whose bad key held either could never be accepted. Each control
    character is U+FFFD before the cut, as the terminal says one (`cli._printable`)."""
    (entry,) = warnlist.of_unloaded(
        "refused: the calibration rig.py names, cal.json: it has a key 'a\rb\x00c\x1b\n'")

    assert not [ch for ch in entry.detail if unicodedata.category(ch) == "Cc"]
    assert "a key 'a\ufffdb\ufffdc\ufffd\ufffd'; this session runs on" in entry.detail


def test_a_stereoscope_built_without_settings_is_a_warning_that_records_the_half_ipd_as_nominal():
    """XC-352's C6 (the PI, 2026-10-11: "a warning; the nominal 1.6 cm is recorded as nominal")."""
    (entry,) = warnlist.of_setup(RIG, "A", 1.6, None, "")

    assert (entry.code, entry.accepted_in) == ("nominal half-IPD", SESSION_KINDS)
    assert "'A' has no settings file" in entry.detail and "not a measurement" in entry.detail
    assert "records it as nominal" in entry.detail


def test_another_animals_settings_are_a_warning_naming_whose_half_ipd_the_session_uses():
    """XC-352's C8 (the PI, 2026-10-11)."""
    theirs = SubjectSettings(subject="B", half_ipd_cm=1.7)

    (entry,) = warnlist.of_setup(RIG, "A", 1.7, theirs, "subjects/A/settings.py")

    assert (entry.code, entry.accepted_in) == ("another animal's settings", SESSION_KINDS)
    assert "these are 'B''s settings" in entry.detail and "half-IPD of 1.7 cm" in entry.detail
    assert warnlist.of_setup(RIG, "B", 1.7, theirs, "subjects/B/settings.py") == []


@pytest.mark.parametrize("half", [1.4, 2.0])
def test_a_half_ipd_outside_the_drawn_optics_is_a_warning_that_they_are_extrapolated(half):
    """XC-352's C7 (the PI, 2026-10-11: "outside the drawn optics, extrapolated")."""
    (entry,) = warnlist.of_setup(RIG, "A", half, SubjectSettings(subject="A", half_ipd_cm=half), "s.py")

    assert (entry.code, entry.accepted_in) == ("half-IPD outside the optics", SESSION_KINDS)
    assert f"a half-IPD of {half:g} cm is outside the 1.5-1.9 cm" in entry.detail
    assert "extrapolated" in entry.detail


def test_settings_direct_view_reads_nothing_from_are_a_warning_that_they_are_ignored():
    """XC-352's H4 (the PI, 2026-10-11)."""
    (entry,) = warnlist.of_ignored_settings("tasks/reference_subject.py")

    assert (entry.code, entry.accepted_in) == ("settings not read", SESSION_KINDS)
    assert "direct view reads nothing from it" in entry.detail


def test_a_chaired_session_lists_its_free_head_and_a_fixed_one_lists_nothing():
    (entry,) = warnlist.of_deployment(Deployment.RIG_CHAIRED)

    assert (entry.code, entry.accepted_in) == ("head free", SESSION_KINDS)
    assert warnlist.of_deployment(Deployment.RIG_FIXED) == []


def test_only_a_findings_warnings_join_the_list():
    findings = [Finding("unlit", "no light"),
                Finding("custom-component-needs-review", "review", blocking=False),
                Finding("color-on-default", "names colors", blocking=False, accepted_in=NOT_RECORDING)]

    assert warnlist.of_findings(findings) == [Entry("color-on-default", "names colors", NOT_RECORDING)]


def test_only_an_unknown_pre_flight_item_joins_the_list_under_its_own_name_and_sentence():
    items = [PreflightItem("pump calibration", "unknown", "no pump calibration"),
             PreflightItem("task checks", "pass", "passes"),
             PreflightItem("bounded config", "fail", "gone")]

    assert warnlist.of_unknowns(items) == [Entry("pump calibration", "no pump calibration", SESSION_KINDS)]


def test_refused_and_owed_answer_by_kind_and_by_what_was_accepted():
    a = Entry("a", "one", NOT_RECORDING)
    b = Entry("b", "two", SESSION_KINDS)

    assert warnlist.refused([a, b], "recording") == [a]
    assert warnlist.refused([a, b], "training") == []
    assert warnlist.owed([a, b], {("a", "one")}) == [b]
    assert warnlist.owed([a, b], {("a", "a different sentence")}) == [a, b]
    assert warnlist.sentence([a, b]) == "a: one; b: two"


def test_an_entry_names_only_the_three_kinds():
    with pytest.raises(ValueError, match="training, piloting or recording"):
        Entry("a", "one", ("demo",))
    with pytest.raises(TypeError, match="a tuple of session kinds, not list"):
        Entry("a", "one", list(SESSION_KINDS))
    with pytest.raises(ValueError, match="names 'training' twice"):
        Entry("a", "one", ("training", "piloting", "training"))


@pytest.mark.parametrize("code", ["", "   "])
def test_an_entry_refuses_an_empty_code(code):
    with pytest.raises(ValueError, match="this one is empty"):
        Entry(code, "one", SESSION_KINDS)


@pytest.mark.parametrize("held", [",", "(", ")", "×"])
def test_an_entry_refuses_a_code_holding_what_the_preflight_lists_codes_with(held):
    """The engine B final review: a run's pre-flight names the codes it asks to accept as a
    list in parentheses, a repeated one with its count ("luminance-step ×30"), and its rule
    that a cut never drops a name relies on no code holding one of these."""
    with pytest.raises(ValueError, match=f"never holds {re.escape(repr(held))}"):
        Entry(f"luminance{held}step", "one", SESSION_KINDS)
    with pytest.raises(ValueError, match="training, piloting or recording"):
        warnlist.refused([], "demo")


def test_a_resume_on_another_half_ipd_is_a_warning_naming_both_that_fits_a_note():
    """Task 7's review, I1: modeled on the calibration's; the longest wording (both from the
    animal's settings, widest numbers) still fits `link.NOTE_LIMIT`."""
    (entry,) = warnlist.of_changed_setup(1.7, False, 1.6, True)

    assert (entry.code, entry.accepted_in) == ("setup changed", SESSION_KINDS)
    assert "opened on a half-IPD of 1.7 cm (from the animal's settings)" in entry.detail
    assert "resumed on 1.6 cm (nominal): its runs" in entry.detail
    assert "settings file now read" not in entry.detail, "no file is read for the nominal one"
    (read,) = warnlist.of_changed_setup(1.6, True, 1.8, False)
    assert "resumed on 1.8 cm (from the settings file now read): its runs" in read.detail
    (longest,) = warnlist.of_changed_setup(1.234567, False, 3.456789, False)
    assert len(longest.detail) <= NOTE_LIMIT


def test_a_dithered_display_is_a_warning_in_every_kind_naming_its_format_and_the_model():
    """An output with no 10-bit format, drawn dithered (build E's design §5.4): `display-dithered`,
    its sentence naming the format in use and that the light is `exact.dither`'s, accepted in every
    kind (warnings over refusals), within what an open's form sends back."""
    (entry,) = warnlist.of_dither("b8g8r8a8-dithered")
    assert entry.code == warnlist.DITHERED == "display-dithered"
    assert entry.accepted_in == SESSION_KINDS
    assert "b8g8r8a8-dithered" in entry.detail and "exact.dither" in entry.detail
    assert "8-bit" in entry.detail and "10-bit" in entry.detail
    assert len(entry.detail) <= NOTE_LIMIT
    assert warnlist.of_dither("B8G8R8A8_UNORM")[0].detail != entry.detail
    for kind in SESSION_KINDS:
        assert warnlist.refused([entry], kind) == []
    for bad in ("", "  ", None, 8):
        with pytest.raises(ValueError, match="a display's format is named"):
            warnlist.of_dither(bad)


# --- the display's mode against the rig file's (build E's Task 7) --------------------------------

#: A display in the rig file's mode, timing-valid as far as the mode says: what `of_display` finds
#: nothing to say of but the graphics no V1 record has validated.
def _shown(**change):
    from wl_xcon.display import Mode

    fields = dict(width_px=3840, height_px=2160, refresh_mhz=240_000, format="a2b10g10r10",
                  bits=10, dithered=False, variable_refresh=False, panel=None,
                  present_timing=True, development=False, output_table="identity",
                  gpu="NVIDIA RTX A2000", driver="550.54")
    fields.update(change)
    return Mode(**fields)


def _codes(entries) -> list[str]:
    return [entry.code for entry in entries]


def test_a_display_in_the_rig_files_mode_says_only_that_its_timing_is_unvalidated():
    (entry,) = warnlist.of_display(_shown(), RIG)
    assert entry.code == warnlist.TIMING_UNVALIDATED == "display-timing-unvalidated"
    assert "NVIDIA RTX A2000" in entry.detail and "550.54" in entry.detail and "V1" in entry.detail
    assert entry.accepted_in == SESSION_KINDS


@pytest.mark.parametrize("change, rig_change, rigs, reported", [
    ({"width_px": 1920, "height_px": 1080}, {}, "3840 × 2160 px", "1920 × 1080 px"),
    ({"width_px": 0, "height_px": 0}, {}, "3840 × 2160 px", None),
    ({"refresh_mhz": 144_000}, {}, "240 Hz", "144 Hz"),
    ({"bits": 8}, {}, "10 bits a channel", "8 bits a channel"),
    ({"bits": 0}, {}, "10 bits a channel", None),
    ({"panel": "DEL U2723QE"}, {"panel_identity": "AUS PG27UCDM 0123"}, "'AUS PG27UCDM 0123'",
     "'DEL U2723QE'"),
    ({"panel": None}, {"panel_identity": "AUS PG27UCDM 0123"}, "'AUS PG27UCDM 0123'", "none"),
])
def test_each_mode_mismatch_is_a_warning_naming_both(change, rig_change, rigs, reported):
    """`display-mode-mismatch` (design §5.6: "a mismatch is a warning", the PI, 2026-10-07), one
    for each part of the mode that disagrees, its sentence naming the rig file's and the reported,
    accepted in every kind. A part the display reports nothing for (`None` here) is said plainly,
    "does not report its resolution", never "reports its resolution as not reported"."""
    from dataclasses import replace

    found = warnlist.of_display(_shown(**change), replace(RIG, **rig_change))
    (entry,) = [e for e in found if e.code == warnlist.MODE_MISMATCH]
    assert entry.code == "display-mode-mismatch" and entry.accepted_in == SESSION_KINDS
    if reported is None:
        what = "resolution" if "width_px" in change else "bit depth"
        assert entry.detail.startswith(
            f"the display does not report its {what}, and the rig file says {rigs}:")
        assert "not reported" not in entry.detail
    else:
        assert f"as {reported}, and the rig file says {rigs}" in entry.detail
    assert len(entry.detail) <= NOTE_LIMIT
    for kind in SESSION_KINDS:
        assert warnlist.refused([entry], kind) == []


def test_every_mismatch_is_its_own_warning_and_a_panel_the_rig_names_none_of_is_not_checked():
    found = warnlist.of_display(_shown(width_px=1920, refresh_mhz=60_000, bits=8, panel="X"), RIG)
    mismatches = [e.detail for e in found if e.code == warnlist.MODE_MISMATCH]
    assert [d.split(" as ")[0] for d in mismatches] == [
        "the display reports its resolution", "the display reports its refresh",
        "the display reports its bit depth"]


@pytest.mark.parametrize("hz, mhz, mismatch", [
    (120.0, 119_999, False), (120.0, 120_001, False), (120.0, 120_012, False),
    (120.0, 119_880, True), (120.0, 119_987, True), (240.0, 239_976, False),
    (240.0, 239_760, True), (500.0, 499_950, False), (500.0, 499_500, True),
])
def test_a_refresh_within_rounding_is_not_a_mismatch(hz, mhz, mismatch):
    """**The plan's Review Focus 4**: 119.999 Hz reported for the rig file's 120 is its rate, no
    warning, while 119.88 Hz (120/1.001) is not; `REFRESH_WITHIN`, 0.01% of the rig's. The
    session's frame period is the reported one either way (`Mode.frame_period`)."""
    from dataclasses import replace

    mode = _shown(refresh_mhz=mhz)
    found = warnlist.of_display(mode, replace(RIG, refresh_hz=hz))
    assert (warnlist.MODE_MISMATCH in _codes(found)) is mismatch
    assert mode.frame_period == 1000 / mhz
    if mismatch:
        assert f"refresh as {mhz / 1000:g} Hz, and the rig file says {hz:g} Hz" in found[0].detail


@pytest.mark.parametrize("vrr, says", [(True, "on"), (None, "not known to be off")])
def test_variable_refresh_on_is_a_warning(vrr, says):
    """`display-variable-refresh`: on, or not known to be off, a warning in every kind; off says
    nothing."""
    found = warnlist.of_display(_shown(variable_refresh=vrr), RIG)
    (entry,) = [e for e in found if e.code == warnlist.VARIABLE_REFRESH]
    assert entry.code == "display-variable-refresh" and entry.accepted_in == SESSION_KINDS
    assert f"variable refresh {says}" in entry.detail
    assert warnlist.VARIABLE_REFRESH not in _codes(warnlist.of_display(_shown(), RIG))


def test_the_development_window_is_accepted_in_no_kind():
    """**The plan's Call 8** (spec §11.4: it "serves simulations, demo mode and tests only"):
    `display-development`, accepted in none, so every kind refuses it; tools and tests drive a
    windowed session through `taskd.Session` directly."""
    found = warnlist.of_display(_shown(development=True), RIG)
    (entry,) = [e for e in found if e.code == warnlist.DEVELOPMENT]
    assert entry.code == "display-development" and entry.accepted_in == ()
    assert "development: not timing-valid" in entry.detail
    for kind in SESSION_KINDS:
        assert warnlist.refused(found, kind) == [entry]
    assert warnlist.DEVELOPMENT not in _codes(warnlist.of_display(_shown(), RIG))


def test_no_present_timing_is_a_warning_accepted_everywhere():
    found = warnlist.of_display(_shown(present_timing=False), RIG)
    (entry,) = [e for e in found if e.code == warnlist.NO_PRESENT_TIMING]
    assert entry.code == "display-no-present-timing" and entry.accepted_in == SESSION_KINDS
    assert "VK_EXT_present_timing" in entry.detail and "vblank" in entry.detail
    # `direct` paces by the clock on an output with no vblank counter either (`pacing_for`), and the
    # mode does not say which, so the sentence names both (build E's whole-build review, M9).
    assert "or, on an output without one, by the clock" in entry.detail
    for kind in SESSION_KINDS:
        assert warnlist.refused(found, kind) == []


def test_a_dithered_output_and_an_unchecked_table_are_warnings_of_a_reported_mode():
    found = warnlist.of_display(_shown(format="b8g8r8a8-dithered", bits=8, dithered=True,
                                       output_table="unchecked"), RIG)
    assert _codes(found) == [warnlist.MODE_MISMATCH, warnlist.DITHERED,
                             warnlist.OUTPUT_TABLE_UNCHECKED, warnlist.TIMING_UNVALIDATED]
    assert found[1] == warnlist.of_dither("b8g8r8a8-dithered")[0]
    assert "unchecked" in found[2].detail and found[2].code == "display-output-table-unchecked"
    assert all(e.accepted_in == SESSION_KINDS for e in found)


def test_a_noop_display_is_held_to_the_rig_file_in_its_mode_alone():
    """A no-op display draws and presents nothing, so of its mode only what it says of the panel
    is held to the rig file: never its timing, its table or its graphics. In a demo, which draws
    on its page, that is all; in any other session `display-none` follows (below)."""
    from dataclasses import replace

    from wl_xcon.display import NO_DISPLAY, NoOp

    assert warnlist.of_display(NoOp.at(RIG).mode(), RIG, demo=True) == []
    off = NoOp.at_period(1 / 500).mode()
    assert off.gpu == NO_DISPLAY
    # One at a period alone says nothing of the panel: three parts disagree, its variable
    # refresh not known.
    assert _codes(warnlist.of_display(off, RIG, demo=True)) == [warnlist.MODE_MISMATCH] * 3 + [
        warnlist.VARIABLE_REFRESH]
    assert _codes(warnlist.of_display(NoOp.at(replace(RIG, variable_refresh=True)).mode(),
                                      RIG, demo=True)) == [warnlist.VARIABLE_REFRESH]
    assert _codes(warnlist.of_display(off, RIG)) == [warnlist.MODE_MISMATCH] * 3 + [
        warnlist.VARIABLE_REFRESH, warnlist.DISPLAY_NONE]


def test_a_session_on_no_display_is_warned_that_the_screen_shows_the_animal_nothing():
    """**`display-none`** (build E's Task 7's concern 2): a session that is no demo on the no-op
    display -- `wlx taskd --display noop`, its default -- is warned, accepted in every kind, that
    the screen shows the animal nothing, naming `wlx taskd --display process`; a demo, which draws
    on its page, and a real display are not."""
    from wl_xcon.display import NoOp
    from wl_xcon.findings import SESSION_KINDS

    (entry,) = warnlist.of_display(NoOp.at(RIG).mode(), RIG)
    assert entry.code == warnlist.DISPLAY_NONE == "display-none"
    assert "shows the animal nothing" in entry.detail
    assert "wlx taskd --display process" in entry.detail
    assert tuple(entry.accepted_in) == tuple(SESSION_KINDS)
    assert warnlist.of_display(NoOp.at(RIG).mode(), RIG, demo=True) == []
    for demo in (False, True):
        assert warnlist.DISPLAY_NONE not in _codes(warnlist.of_display(_shown(), RIG, demo=demo))


# --- an animal's names (the rig readings design §4) ------------------------------------------


_NONE = Nickname(None, None)


def test_a_folder_too_long_for_an_id_is_warned_of_never_refused():
    (entry,) = warnlist.of_animal("ZiggyStardust", ["ZiggyStardust"], _NONE)

    assert (entry.code, entry.accepted_in) == (warnlist.ANIMAL_ID, SESSION_KINDS)
    for said in ("ziggystardust", "ZiggyStardust", "subject_unrepresentable", "wl.works",
                 "Nickname"):
        assert said in entry.detail
    assert "a character other than" not in entry.detail, "letters only: no second clause"


def test_a_folder_with_other_characters_is_warned_its_data_lands_but_wl_works_never_finds_it():
    (entry,) = warnlist.of_animal("Ab_1", ["Ab_1"], _NONE)

    assert (entry.code, entry.accepted_in) == (warnlist.ANIMAL_ID, SESSION_KINDS)
    for said in ("ab_1", "lands", "wl.works"):
        assert said in entry.detail
    assert "subject_unrepresentable" not in entry.detail
    # Both at once: past 8 sets the data aside, and the clause names the other characters.
    (both,) = warnlist.of_animal("Ziggy_Stardust", None, _NONE)
    assert "subject_unrepresentable" in both.detail and "a character other than" in both.detail


def test_two_folders_with_one_id_are_warned_of():
    others = ["Ziggy", "ziggy", "nala"]

    shared = [e for e in warnlist.of_animal("Ziggy", others, _NONE)]
    (entry,) = shared
    assert (entry.code, entry.accepted_in) == (warnlist.ANIMAL_ID_SHARED, SESSION_KINDS)
    assert "'Ziggy'" in entry.detail and "'ziggy'" in entry.detail and "nala" not in entry.detail
    assert warnlist.of_animal("nala", others, _NONE) == []
    assert warnlist.of_animal("Ziggy", None, _NONE) == []
    # Every other folder giving the ID is named, the folder itself once.
    (three,) = warnlist.of_animal("ab1", ["AB1", "Ab1", "ab1"], _NONE)
    assert three.detail.startswith("the folders 'ab1', 'AB1' and 'Ab1' under --subjects all give")


def test_a_good_folder_and_nickname_give_no_warning():
    assert warnlist.of_animal("ziggy", ["ziggy"], Nickname("Ziggy Stardust", None)) == []
    assert warnlist.of_animal("Ziggy", ["Ziggy", "nala"], _NONE) == [], "the folder lowercased"


def test_a_nickname_not_used_is_warned_of_with_why():
    why = "it is 70 characters, past 64"

    (entry,) = warnlist.of_animal("ziggy", ["ziggy"], Nickname(None, why))

    assert (entry.code, entry.accepted_in) == (warnlist.NICKNAME_NOT_USED, SESSION_KINDS)
    assert entry.detail.endswith(": " + why) and "'ziggy'" in entry.detail


def test_every_animal_warning_fits_the_note_limit_and_its_code_is_listable():
    """The open's form and a run's pre-flight carry each sentence whole (call 25's bound): for a
    64-character folder, the longest `service._folder_name` takes, each fits, however many other
    folders share its ID and however long the Nickname's why."""
    folder = "X" * 63 + "_"
    others = [folder] + [folder[:i].lower() + folder[i:] for i in range(1, 64)]

    entries = warnlist.of_animal(folder, others, Nickname(None, "w" * 2_000))

    assert [e.code for e in entries] == [
        warnlist.ANIMAL_ID, warnlist.ANIMAL_ID_SHARED, warnlist.NICKNAME_NOT_USED]
    for entry in entries:
        assert len(entry.detail) <= NOTE_LIMIT, entry.code
        assert not any(held in entry.code for held in warnlist.CODE_REFUSES)
    assert entries[1].detail.count("'") >= 4 and " more under --subjects" in entries[1].detail
