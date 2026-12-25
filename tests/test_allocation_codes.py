"""The reference allocation's codes: the pop-out revision's seven and the four token codes are
allocated by name, fixed and unique.

They are told to wl-preproc before any record shape is written
(docs/pending-wl-preproc-amendments.md, the pop-out revision's section). The codes are
wl-xtasks' to own, held in `tasks/allocation.py` until it publishes its own (ADR-0007).
"""

from __future__ import annotations

import pytest

from tasks.allocation import ALLOCATION

#: Every code the allocation held before the revision, 4096-4138, which no allocation
#: may renumber: a recording made under them would be relabeled silently. But 4107 and 4108,
#: `GONE`.
BEFORE = {
    4096: "FIX_ON",
    4097: "TARGET_ON",
    4098: "SACCADE_ONSET",
    4099: "TARGET_ACQUIRED",
    4100: "ABORT_NO_FIXATION",
    4101: "ABORT_FIXATION_BREAK",
    4102: "REWARD_COMMANDED",
    4103: "ARRAY_ON",
    4104: "DISTRACTOR_ACQUIRED",
    4105: "CALIBRATION_TARGET_ON",
    4106: "CALIBRATION_TARGET_HELD",
    4110: "OUTCOME_CORRECT",
    4111: "OUTCOME_EARLY_RESPONSE",
    4112: "OUTCOME_LATE_RESPONSE",
    4113: "OUTCOME_WRONG_TARGET",
    4114: "OUTCOME_EARLY_ERROR",
    4115: "OUTCOME_LATE_ERROR",
    4116: "OUTCOME_NO_FIXATION",
    4117: "OUTCOME_NO_RESPONSE",
    4118: "OUTCOME_ABORT",
    4119: "OUTCOME_FIXATION_BREAK",
    4120: "OUTCOME_TARGET_BREAK",
    4121: "OUTCOME_CATCH_BREAK",
    4122: "OUTCOME_MOTION_BREAK",
    4123: "OUTCOME_CORRECT_REJECT",
    4124: "OUTCOME_FALSE_ALARM",
    4125: "OUTCOME_BLINK_BREAK",
    4126: "OUTCOME_TRACKER_LOST",
    4127: "OUTCOME_FAULT",
    4128: "HEAD_FIXED",
    4129: "HEAD_RELEASED",
    4130: "PARAM_CHANGED",
    4131: "PAUSE",
    4132: "RESUME",
    4133: "OPERATOR_MARK",
    4134: "MANUAL_REWARD",
    4135: "RUN_START",
    4136: "RUN_END",
    4137: "SESSION_RESUMED",
    4138: "TIMEOUT_ON",
}

#: **Strobed by nothing and taken out** (the eye-calibration block's design §12; its plan's Task 7):
#: a rerun of the dots is bounded by wl-preproc's own 258 and 259. No recording holds them, and no
#: code may take either number again under another name.
GONE = {4107: "CALIBRATION_START", 4108: "CALIBRATION_END"}

REVISION = {
    4139: "GO_CUE", 4140: "CATCH_FIXATION_HELD", 4141: "CATCH_FIXATION_BREAK",
    4142: "SPECIAL_TARGET_ABSENT", 4143: "SPECIAL_ODD_PLACE_EMPTY",
    4144: "SPECIAL_DISTRACTOR_ALONE", 4145: "SPECIAL_ODD_ONE_ALONE",
}


def test_the_revisions_seven_codes_are_allocated_by_name_and_new():
    held = ALLOCATION.task_events
    for code, name in REVISION.items():
        assert held.get(code) == name, (
            "code " + str(code) + " should be " + name + ", the allocation has "
            + str(held.get(code)))
        assert 4096 <= code <= 32767
    for code, name in BEFORE.items():
        assert held.get(code) == name, (
            "the earlier code " + str(code) + " " + name + " moved or went: "
            + str(held.get(code)))
    assert len(set(held.values())) == len(held), "two codes share a name"


#: **The four token codes** (XC-873, 2026-12-21), numbered by wl-xtasks on its branch
#: `reward-structure-design` (its HANDOVER-wl-xcon.md, XC-289's answer), the next free after the
#: revision's 4145, and named to wl-xpreproc. Never renumbered.
TOKENS = {4146: "TOKEN_GAINED", 4147: "TOKEN_LOST", 4148: "TOKEN_EXCHANGED", 4149: "HAND_TOKEN"}


def test_the_four_token_codes_are_allocated_by_name_fixed_and_unique():
    """**Each token event at its number, once** (`codes.TOKEN_EVENTS`): no other code shares a
    number or a name with them, every code is in ADR-0007's task-specific range, none of the
    earlier codes moved, and none of the four is still listed as unnumbered (`codes.UNNUMBERED`:
    a name leaves it in the commit that loads its number)."""
    from wl_xcon.codes import TASK_SPECIFIC, TOKEN_EVENTS, UNNUMBERED

    held = ALLOCATION.task_events
    assert tuple(TOKENS.values()) == TOKEN_EVENTS
    for code, name in TOKENS.items():
        assert held.get(code) == name, (code, name, held.get(code))
        assert ALLOCATION.code_for(name) == code
        assert [other for other, named in held.items() if named == name] == [code]
        assert name not in UNNUMBERED
    for code, name in {**BEFORE, **REVISION}.items():
        assert held.get(code) == name, (code, name, held.get(code))
    assert all(code in TASK_SPECIFIC for code in held)
    assert len(set(held.values())) == len(held), "two codes share a name"


def test_response_touch_is_named_and_not_numbered_here():
    """**`RESPONSE_TOUCH` is named and never numbered here** (the kiosk plan's Call 10): a
    framework event (`codes.FRAMEWORK_EVENTS`) and one a kiosk's allocation must give
    (`service.KIOSK_CODES`), whose number is asked of wl-xtasks, which ADR-0007 gives `TaskEvent`
    numbering (`codes.UNNUMBERED`, naming the ask). Neither this allocation nor the provisional one
    gives it a number, and the strobe a kiosk would build from either refuses, naming the ask."""
    from wl_xcon import dio, service, touch
    from wl_xcon.codes import FRAMEWORK_EVENTS, PROVISIONAL, UNNUMBERED

    assert "RESPONSE_TOUCH" in FRAMEWORK_EVENTS
    assert service.KIOSK_CODES == ("RESPONSE_TOUCH",)
    assert "pending-wl-xtasks-amendments.md" in UNNUMBERED["RESPONSE_TOUCH"]
    for allocation in (ALLOCATION, PROVISIONAL):
        assert "RESPONSE_TOUCH" not in allocation.task_events.values()
        with pytest.raises(touch.NotAllocated) as refused:
            touch.response_touch(dio.Simulated(), allocation)
        assert UNNUMBERED["RESPONSE_TOUCH"] in str(refused.value)


def test_the_calibration_blocks_unused_bounds_are_gone_and_never_reused():
    """4107 and 4108 were strobed by nothing (the eye-calibration block's design §12): the
    allocation holds neither number, and neither name under another."""
    held = ALLOCATION.task_events
    for code, name in GONE.items():
        assert code not in held, f"{code} is allocated again: {held.get(code)}"
        assert name not in held.values(), f"{name} is allocated under another code"
