"""The warnings list (engine spec §19.2): every imperfection a session runs with, each stating
the session kinds it is acceptable in; outside them it refuses. **Pure**: it reads what it is
given and decides nothing about a session. `taskd.Session.accept` records what a person
accepted (`warnings.jsonl`), `service.Service._open` asks for the rig's warnings at the open
and `_start` for a run's in its pre-flight (spec §19.3: "Accepted once per session, at open,
recorded"; "a warning appearing later asks again").

**What this build lists:** the default calibration and a calibration past 30 days (spec §7.1,
§7.10), and a kiosk's pump calibration record by its date, the one warning shown and never asked
(`of_pump_calibration`); a calibration that will not load -- a record, or a rig field that is no
record's path -- in whose place the default runs, and one dated after today (accepted in every kind since the
PI's rulings on XC-352, 2026-10-11, E1 and E2: no kind accepted them, and every run's pre-flight
failed on them, until then); a resumed session's calibration, when it is not the one the
session opened on (the warnings-over-refusals review's I2), and its half-IPD, when it is not
the one it opened on (Task 7's review, I1); a chaired session's free head (§5.9); a
stereoscope's setup -- the nominal half-IPD, another animal's settings, a half-IPD outside the
drawn optics -- and settings direct view ignores (the PI's rulings on XC-352, 2026-10-11, C6,
C7, C8 and H4); a pause the allocation cannot mark (D5), accepted as it is taken; a task's
warnings, its load-time findings that are warnings (`luminance-step`, `color-on-default`,
`contrast-on-default`, and, since the PI's rulings of 2026-10-11, `head-not-fixed`,
`overlapping-windows`, `crowded-array`, `wrong-eye-criterion`, `monocular-stereogram`,
`wrong-setup`, `isoluminance-on-default`, `unrealizable-color`, `cone-colors-without-spectra`,
`hold-cut-short` (engine build C2a), `windows-left-behind` (2026-10-27, an array's object
window scored after a `Show` or an `Update` that can draw it as no array), `cyclopean-windows`
(2026-10-28, an array's object window scored where the array can be drawn with a position per eye
or a disparity, its windows staying about its cyclopean position), `direction-outside-0-360` and
`negative-eccentricity` (2026-10-30, the PI's "Warn at load" twice: a setting used as a direction,
a position's or a grating's drift, that can be outside 0 to 360, and a position at an eccentricity
below 0, each written two ways, a plan condition's value included), `cut-sequence` and
`long-condition-name` (engine build C3: a sequence-balanced block a number of trials or a time
limit can cut short, unbalanced; a condition, a generated one most likely, named in more
characters than a console's clear carries, which wl-preproc's main-sequence table drops past 255),
`sequence-stage-moves-up` (engine build C3, the PI's "Only warn at load" of 2026-10-31: a
sequence-balanced stage below a training progression's top, which moves up when its sequence is
played out, eased trials or not),
`same-in-drum` and `same-wait-at-once` (engine build C3, its science review's I-5: a block that
drums drawing a clear-cut setting `same`, which a drum can hold at its hardest; a block bringing
a broken trial back at once drawing a non-aging wait `same`, which tells the animal the repeat's
wait outlasts the moment it broke), `little-time-to-answer` (engine build C3, its science review's
I-6: a hold whose state's timeout leaves less than a saccade's latency after it, which only an
anticipation answers in time), `cued-target` (engine build C3, the PI's "Refuse only odd-one-out
tasks" of 2026-10-31: an array a cue names the target of whose target can look like its
distractors, or whose looks swap, at load and at a run's start, where an odd-one-out array is
refused), `framework-code` (XC-382, 2026-11-07: a task's `Mark` of a code the allocation gives
an event the framework strobes itself, `codes.FRAMEWORK_EVENTS`, which no controls or change row
explains), `color-set-desaturated` and `color-set-without-spectra` (the pop-out search build,
2026-11-07: a color set the panel shows only with every color moved toward its apex, by the share
it names; one held in macaque luminance through wl-style's sRGB model on a calibration measured
without spectra), `answer-inside-saccade-warmup` (XC-505, the PI's "Warn when settings allow
it" of 2026-11-14: a state waiting on a saccade that a trial can enter before the saccade
detector's per-trial warm-up is over, at load and at the values set, a live change's included),
`pool-swaps-at-two-objects` (XC-475, the PI's "Check the actual settings, warn" of 2026-12-03: at
the run's values, an array that can show exactly two objects under a pool of pairings holding two
that swap, one's odd look the other's distractors', so a trial of two discs, one of each color,
has no right answer; at a run's start and at a change that brings it about, never at load),
`settle-swallows-hold` (the eye-codes review, 2026-12-08, under the PI's warnings over refusals:
the settle before `FIXATION_ACQUIRED` not shorter than the fixation hold, so the run gives the eye's
calibration nothing; at a run's start and at a change that brings it about)
and, for a value outside its declared range at a run's start or live, `outside-range` and, for a
wait longer than any the task declares, `longer-than-declared`, by his answer of 2026-10-12; and,
from the task's library (the paradigms design §5.7, `library.rig_findings`, at the pre-flight),
`task-code-shared`, another task file beside it declaring its code, and `paradigm-unread`, a home
or also-in paradigm whose file the rig cannot read, each accepted in every kind);
today's pre-flight unknowns, the pump calibration and the eye tracker (S9a §10); since build E's
Task 7, **the display's mode** against the rig file's (`of_display`): a mismatch in resolution,
refresh, bit depth or panel identity, variable refresh on or not known, an output with no 10-bit
format drawn dithered to 8 bits (`display-dithered`, `of_dither`, Task 4's), no present timing, an
output table not checked, a graphics no timing record (V1) has validated, each accepted in every
kind, and the development window, accepted in none (the plan's Call 8); and the animal's names (the
rig readings design §4; the PI, 2026-11-21, REC-29): a folder that gives no animal ID (`animal
ID`), two folders under `--subjects` that give one (`animal ID shared`), and a Nickname file that
is not used (`nickname not used`), each asked with a session's first run, never for a demo or the
test monkey `testmonk`; and since the lab-time build (its spec §4; the PI, 2026-11-20: "Warn for
unknown too"), **the host clock** (`host clock`, `of_host_clock`): this computer's clock not
confirmed synchronized -- chrony or the kernel says not, or answers without a state, or nothing
could be read, or, where wl-time's `wl-clock` is installed, its verdict is
not `ok` (XC-930) -- so a session whose sync box fails cannot place the eye tracker and cameras on its
clock, accepted in every kind and asked at the open, on the idle list and by every run's
pre-flight that finds it not yet accepted. **What later builds add**, each waiting on the build named: a timing
record older than a graphics change (V1, which `display-timing-unvalidated` stands for until it
exists); a pattern near the pixel limit and a care-feature mismatch (E); frame-clock faults (E,
F); a lossy image (A4).

**Not built: a warning appearing during a run outside its kinds** (spec §19.3's pause at the
next trial). Nothing in this build can: the calibration is loaded once, as `wlx taskd` starts;
a calibration's age is accepted in every kind; the rest are fixed when a run starts; and those
that can appear during a run since the PI's rulings on XC-352 (2026-10-11) are accepted as they
happen, in every kind, by whoever set the value or paused: a pause the allocation cannot mark
(D5), a pump that has not finished the last reward within the pour wait's bound (the reward
structure's §12, item 11, `pour unfinished`, accepted by the rig's pump as it pauses the session),
a size of the trial's table capped by a person's change (`reward capped`, the reward structure
plan's Task 13: accepted by who set a multiple as they set it, or at the boundary by nobody where a
raised base brought it about; asked with a run's pre-flight like any other, with `reward pays no
dose`, and the load-time `long-reward-delay`),
and a live value outside its declared range (D2) -- `outside-range`, `longer-than-declared`
for a wait longer than any the task declares, and each warning the task's checks give widened
to it and not as declared (`overlapping-windows`, `crowded-array`, `unrealizable-color`,
`wrong-setup` and the rest, each prefixed "with 'x' at v, outside its declared range"); one its
session's kind does not accept refuses the value instead (`taskd.Session._beyond_range`).
Build E adds none that can (a display's mode is checked as a session opens, and a display back in
another mode keeps the session paused); XC-276 is open, and build E's pause by the rig at a
boundary (`taskd.SYSTEM_DISPLAY`) is the pause it can follow.
"""

from __future__ import annotations

import re
import string
import unicodedata
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date

from wl_xcon import animals as _animals
from wl_xcon import link as _link
from wl_xcon.display import NO_DISPLAY, Mode, drawn_pixels, scaled_patch
from wl_xcon.findings import SESSION_KINDS, kind_named
from wl_xcon.geometry import Rig, SubjectSettings
from wl_xcon import hostclock as _hostclock
from wl_xcon.hostclock import Reading
from wl_xcon.photometry import SRGB_WHITE_CD_M2, Calibration
from wl_xcon.welfare import Deployment

#: The codes this module gives, as a person accepts them.
DEFAULT_CALIBRATION = "default calibration"
CALIBRATION_AGE = "calibration age"
CALIBRATION_RECORD = "calibration record"
CALIBRATION_CHANGED = "calibration changed"
SETUP_CHANGED = "setup changed"
HEAD_FREE = "head free"
NOMINAL_HALF_IPD = "nominal half-IPD"
OTHER_ANIMALS_SETTINGS = "another animal's settings"
#: A pump's calibration record past its days, or dated after today (`of_pump_calibration`).
PUMP_CALIBRATION_AGE = "pump calibration age"
HALF_IPD_OUTSIDE = "half-IPD outside the optics"
SETTINGS_NOT_READ = "settings not read"
#: A pause the allocation cannot mark (`taskd.Session._pause`; the PI, 2026-10-11, XC-352's D5).
PAUSE_UNMARKED = "pause unmarked"
#: **A pump that has not finished the last reward within the pour wait's bound** (`pour`;
#: `taskd.Session._await_pour`; the reward structure's §12, the PI's item 11): accepted as the rig's
#: pump pauses the session, in every kind, its sentence item 11's.
POUR_UNFINISHED = "pour unfinished"
#: **A size of the trial's table its maximum caps** (`of_sizes`; the reward structure's §7 and §9,
#: its plan's Task 13): a linked size, naming the contrast it actually pays; a task's own amount
#: over the animal's maximum, loudly; or an animal's value past its own maximum. Accepted in every
#: kind (the PI's warnings over refusals): asked in a run's pre-flight, and accepted as it appears
#: between trials, by who set the value or, at the boundary, by nobody (`taskd.Session`).
REWARD_CAPPED = "reward capped"
#: **A size paying no dose** (`of_sizes`; §7's "round down, record exact"): its amount below one
#: dose at a kiosk's calibration, or 0; allowed (REW-09), never refused.
REWARD_NO_DOSE = "reward pays no dose"
#: **A token balance at or below zero for the set number of trials** (`taskd.Session._tokens_warned`;
#: the token economy design's §7, item T7; the reward structure plan's Task 15): an animal that may be
#: working unpaid in fluid, accepted at the boundary by nobody in every kind; a warning, never a
#: refusal.
TOKEN_DEBT = "token debt"
#: **A kiosk lane whose largest reward and largest token exchange together pass the pump's queue**
#: (`of_exchange_room`; XC-871, the PI's welfare review item 9, 2026-12-21: "Warn when it loads"):
#: an exchange waits at a boundary while the pump's queue has no room for it (`kiosk._Charged.
#: exchange_waits`), and the trial's own reward is in that queue, so it can never be paid while
#: that reward still pours and its tokens may be lost at the run's end. Asked with the run's other
#: warnings as the lane opens, accepted in every kind: a warning, never a refusal.
EXCHANGE_NO_ROOM = "exchange no room"
#: An output with no 10-bit format, drawn dithered to 8 bits (`of_dither`; build E's design §5.4).
DITHERED = "display-dithered"
#: The display's mode against the rig file's (`of_display`; build E's Task 7).
MODE_MISMATCH = "display-mode-mismatch"
VARIABLE_REFRESH = "display-variable-refresh"
NO_PRESENT_TIMING = "display-no-present-timing"
OUTPUT_TABLE_UNCHECKED = "display-output-table-unchecked"
TIMING_UNVALIDATED = "display-timing-unvalidated"
DEVELOPMENT = "display-development"
#: **A session that is no demo on the no-op display** (`of_display`'s `demo`; build E's Task 7's
#: concern 2): `wlx taskd --display noop`, its default, paces at the rig file's rate and shows the
#: animal nothing. A warning in every kind (the PI's "warnings over refusals").
DISPLAY_NONE = "display-none"
#: **How far a reported refresh may be from the rig file's and still be its rate**, as a share of
#: the rig's (the plan's Review Focus 4): 0.01%. Above the rounding a report carries (a millihertz
#: is 0.0008% of 120 Hz), so 119.999 Hz is 120 Hz's; well below the 0.1% of a 1000/1001 rate, so
#: 119.88 Hz is not. The builder's engineering default (build E's Task 7; DISP-06's note), chosen,
#: not measured. Either way the session runs at the reported rate.
REFRESH_WITHIN = 1e-4

#: An animal's names (`of_animal`; the rig readings design §4): a folder that gives no animal ID,
#: two folders that give one, and a Nickname file there and not used.
ANIMAL_ID = "animal ID"
ANIMAL_ID_SHARED = "animal ID shared"
NICKNAME_NOT_USED = "nickname not used"
#: The code of a row saying the warnings could not be listed at all (`service.Service`'s idle
#: frame and its run's pre-flight; the engine B plan, calls 27 and 31): not a warning, so no
#: console says it as one every run refuses.
UNLISTED = "warnings"
#: The host clock not confirmed synchronized (`of_host_clock`; the lab-time spec §4).
HOST_CLOCK = "host clock"

#: **The eye calibration's** (`of_eye_calibration`; the eye-calibration block's design §3, §8, §11):
#: a task run with no block this session; a map put in force though poor; a map made on another
#: tracker speed or optical setup; and a task's windows past the outermost dot the map was made on.
EYES_NOT_CALIBRATED = "eyes not calibrated"
EYE_MAP_POOR = "eye map poor"
EYE_MAP_SETUP = "eye map setup"
WINDOWS_PAST_DOTS = "windows past the dots"
EYE_MAP_LEFT_OUT = "eye map left out"
#: No eye the tasks may use (`of_no_eye`): every trial of a task that reads gaze is a lost tracker.
NO_EYE_IN_USE = "no eye in use"

#: Past this many days a calibration is listed; it never expires (spec §7.10; the PI, N§4
#: batch 3: "never expires, but there is an age ... A warning pops after 30 days").
CALIBRATION_WARN_AFTER_DAYS = 30

#: Past this many days a pump's calibration record warns, since a pump's tube gives less as it wears
#: (`of_pump_calibration`). **A starting guess**, an engineering default no one has measured: how fast
#: a tube drifts is what will set it (XC-697).
PUMP_CALIBRATION_WARN_AFTER_DAYS = 30

#: What no warning's code holds: a run's pre-flight names the codes it asks to accept as a list
#: in parentheses, a repeated one with its count ("luminance-step ×30"; `preflight.warnings`),
#: and its rule that a cut never drops a name relies on never meeting one of these in a code.
CODE_REFUSES = (",", "(", ")", "×")


@dataclass(frozen=True, slots=True)
class Entry:
    """One warning: its code, its sentence (`detail`, as a `Finding`'s is), and the session
    kinds it is acceptable in -- none, for one no session accepts.

    **It refuses what its consumers cannot carry** (the engine B final review): an empty code,
    a code holding one of `CODE_REFUSES`, and kinds that are not a tuple of the three, each
    named once. A record read back from disk is held to this before a resume
    (`resume._accepted`), so a damaged row is left out of the resume and its warning asked again
    (XC-352's C11), never an exception."""

    code: str
    detail: str
    accepted_in: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.code, str) or not self.code.strip():
            raise ValueError("a warning's code is text, and this one is empty")
        for held in CODE_REFUSES:
            if held in self.code:
                raise ValueError(
                    f"a warning's code never holds {held!r}, which a run's pre-flight uses to "
                    f"list the codes it asks to accept"
                )
        if not isinstance(self.accepted_in, tuple):
            raise TypeError(
                f"a warning's accepted_in is a tuple of session kinds, not "
                f"{type(self.accepted_in).__name__}"
            )
        for kind in self.accepted_in:
            kind_named(kind)
            if self.accepted_in.count(kind) > 1:
                raise ValueError(f"a warning's accepted_in names {kind!r} twice")

    @property
    def key(self) -> tuple[str, str]:
        """What identifies it once accepted: its code and its sentence (call 7), so the same
        code with a new sentence is asked again."""
        return (self.code, self.detail)


def of_findings(findings: Iterable) -> list[Entry]:
    """A task's warnings: its load-time findings that are warnings, each under its code."""
    return [Entry(f.code, f.detail, f.accepted_in) for f in findings if f.is_warning]


def of_eye_calibration(task: str, *, calibrated: bool, version: int, poor: tuple = (),
                       unlike: str = "", left_out: "int | None" = None, origin=None,
                       reach_deg: "float | None" = None,
                       outermost_deg: "float | None" = None) -> list[Entry]:
    """**The eye calibration's warnings for a run of `task`** (the eye-calibration block's design
    §3, §8 and §11), each in every kind, since the PI's rule is to warn and let the run go on
    (2026-10-11): no block has put a map in force this session (`calibrated`), so the task scores
    gaze through map `version`, an earlier session's, or none at 0 -- `origin` (`eyemaps.Origin`)
    the session it was judged in and what each eye's map was called then, so the sentence names the
    day and any eye left out; the eyes named in `poor` were
    called poor as their map was put in force; `unlike` says how the tracker now differs from the
    one the last map was made on, or that no earlier map had an eye good or fair; `left_out` is the
    version a run stopped before its result was settled left out, the map before it put back; and the task's windows reach
    `reach_deg` from straight ahead,
    past the outermost dot the map was made on, `outermost_deg`, where a map is extrapolated.
    Between runs."""
    warned = []
    if not calibrated:
        # A carried map is used unshifted until the block runs (the PI, 2026-12-13, "Use
        # yesterday's map, warn"), without an eye refused when its map was judged.
        day = "last session's" if origin is None else f"judged in session {origin.session}"
        left = "" if origin is None else "".join(
            f"; the {which} eye is left out, its map {word} when last judged"
            for which, word in zip(("left", "right"), origin.quality)
            if word not in ("good", "fair"))
        warned.append(Entry(EYES_NOT_CALIBRATED, (
            f"{task} starts with no eye calibration this session, so its gaze is read through "
            + (f"map {version}, {day}, not yet shifted to today's center{left}" if version
               else "no map at all")
            + "; run the calibration block first to put today's in force"), SESSION_KINDS))
    if left_out is not None:
        warned.append(Entry(EYE_MAP_LEFT_OUT, (
            f"{task} starts with eye map {left_out} left out: its run stopped before it "
            f"had a result settled for the tasks, so "
            + (f"map {version}, the one before it, is in force" if version
               else "no map is in force")
            + "; run the calibration block again to put a better one in force"), SESSION_KINDS))
    if poor:
        warned.append(Entry(EYE_MAP_POOR, (
            f"{task} starts on an eye map called poor for the {' and '.join(poor)} eye, so its "
            f"gaze may be wrong by more than a degree; calibrate again to put a better one in "
            f"force"), SESSION_KINDS))
    if unlike:
        warned.append(Entry(EYE_MAP_SETUP, (
            f"no earlier eye map can start this session: {unlike} The calibration block makes "
            f"one from no map, every dot accepted by key until it has one"), SESSION_KINDS))
    if (reach_deg is not None and outermost_deg is not None
            and reach_deg > outermost_deg + 1e-9):
        warned.append(Entry(WINDOWS_PAST_DOTS, (
            f"{task}'s windows reach {reach_deg:.1f}° from straight ahead, past the outermost "
            f"dot the eye map was made on, {outermost_deg:.1f}°, so gaze there is read from a map "
            f"carried past its dots"), SESSION_KINDS))
    return warned


def of_no_eye(task: str, *, starting: bool, quality: "tuple[str, str]") -> Entry:
    """**A task that reads gaze starts, or goes on, with no eye in use** (the eye-calibration
    block's design §7), in every kind, warned and never refused: what will happen, why -- each eye's
    map as it is called now, `quality` -- and what to do. Between trials."""
    why = ("no eye has a map" if set(quality) == {"no map"} else " and ".join(
        f"the {which} eye has no map" if word == "no map" else f"the {which} eye's map is {word}"
        for which, word in zip(("left", "right"), quality)))
    return Entry(NO_EYE_IN_USE, (
        f"{task} {'starts' if starting else 'goes on'} with no eye in use: {why}. The rig cannot "
        f"tell where the animal looks, so every trial will end as a lost tracker, unpaid. Run the "
        f"calibration block; if its result is poor, repeat its dots, or choose 'Start anyway' to "
        f"use the better eye"), SESSION_KINDS)


def of_sizes(table, rewards, bounds) -> list[Entry]:
    """**A trial's size table's warnings** (`sizes.warnings`, each whole and in its order; the
    reward structure's §7 and §9, its plan's Task 13): each capped size's, `REWARD_CAPPED`, and each
    size paying no dose, `REWARD_NO_DOSE`, accepted in every kind. Which is which is read from the
    table, never from the words: `sizes.warnings` says, for each declared size in order, its cap
    where its entry is capped and then its dose where it pays none. The delay past 10 s is the
    task's load-time finding (`check.LONG_REWARD_DELAY`, through `of_findings`)."""
    from wl_xcon.sizes import warnings

    said = list(warnings(table, rewards, bounds))
    codes: list[str] = []
    for size in rewards.sizes:
        entry = table.sizes[size.name]
        if entry.capped:
            codes.append(REWARD_CAPPED)
        if entry.doses == 0:
            codes.append(REWARD_NO_DOSE)
    if len(codes) != len(said):
        raise ValueError(f"the size table gives {len(said)} warning(s) for {len(codes)} cap(s) "
                         f"and dose(s) it holds")
    return [Entry(code, detail, SESSION_KINDS) for code, detail in zip(codes, said)]


def of_exchange_room(table, most_doses: int) -> list[Entry]:
    """**A kiosk lane's largest reward and largest token exchange past the pump's queue together**
    (`EXCHANGE_NO_ROOM`; XC-871): `table` a size table built with the exchange entry at the most
    the run's balance can hold (`sizes.build`), `most_doses` the queue's depth (`sizes.MOST_DOSES`).
    The largest reward is the declared size paying the most whole doses, the first in the
    declaration's order on a tie; the largest exchange, the exchange entry paying the most. One
    warning naming both when their doses together pass `most_doses`, else none; none for a table
    without whole doses (no calibration) or without an exchange."""
    paid = [entry for entry in table.sizes.values() if entry.doses]
    exchanged = [entry for entry in table.exchange.values() if entry.doses]
    if not paid or not exchanged:
        return []
    reward = max(paid, key=lambda entry: entry.doses)
    exchange = max(exchanged, key=lambda entry: entry.doses)
    if reward.doses + exchange.doses <= most_doses:
        return []
    return [Entry(EXCHANGE_NO_ROOM, (
        f"the largest reward, {reward.size} at {reward.doses} doses, and the largest token "
        f"exchange, {exchange.size} at {exchange.doses} doses, together pass the pump's queue of "
        f"{most_doses} doses: the exchange can never be paid while {reward.size} is still "
        f"pouring, and the tokens it cannot pay will be lost at the run's end"), SESSION_KINDS)]


def of_calibration(calibration: Calibration, today: date, unloaded: bool = False) -> list[Entry]:
    """The calibration's: the default's, or a measured one's age past 30 days -- or, dated
    after `today`, a warning in every kind that its date or this host's clock is wrong (the PI,
    2026-10-11, XC-352's E2; no kind accepted it until then, the engine B plan's call 19). Every
    sentence an open can be asked to accept fits `link.NOTE_LIMIT`, which the open's form sends
    back (a calibration's id is at most `photometry.ID_LIMIT` characters). **`unloaded`**: the
    default stands in for a record the rig names that would not load (`of_unloaded`, listed
    first; XC-352's E1), and its sentence says so, not that the rig names none (the
    warnings-over-refusals review's M4) -- a record, or a field that is no record's path."""
    if calibration.standard:
        why = ("the calibration the rig names would not load" if unloaded
               else "the rig names no measured calibration")
        return [Entry(DEFAULT_CALIBRATION, (
            f"{why}, so colors and luminances are the sRGB "
            f"standard's (its primaries, D65 white at {SRGB_WHITE_CD_M2:g} cd/m², its transfer "
            f"curve) and no luminance here was measured; how closely the panel's sRGB mode "
            f"follows the standard is UNVERIFIED (engine spec §7.1)"), SESSION_KINDS)]
    age = calibration.age_days(today)
    if age < 0:
        return [Entry(CALIBRATION_AGE, (
            f"calibration {calibration.id} is dated {calibration.measured_on}, after today "
            f"({today.isoformat()}): its date or this host's clock is wrong; check this host's "
            f"clock, which every welfare time is anchored to, and the record's date (wlx taskd "
            f"reads both as it starts)"), SESSION_KINDS)]
    if age > CALIBRATION_WARN_AFTER_DAYS:
        return [Entry(CALIBRATION_AGE, (
            f"calibration {calibration.id} was measured on {calibration.measured_on}, {age} days "
            f"ago; past {CALIBRATION_WARN_AFTER_DAYS} days a calibration is listed, never refused "
            f"(engine spec §7.10)"), SESSION_KINDS)]
    return []


def of_pump_calibration(calibration, today: date) -> list[Entry]:
    """**A pump's calibration record by its date** (`kiosk.DoseCalibration`, the one a kiosk session
    converts its doses with), as `of_calibration` reads the display's: past
    `PUMP_CALIBRATION_WARN_AFTER_DAYS`, or dated after `today`. **Shown while it holds and asked of
    nobody** (`kiosk.Kiosk._own_warnings`; the coordinator's ruling, 2026-12-12): age never shuts a
    lane, since a lane kept shut could cost an animal its water. A date after today is asked of a
    person too, as a lane first opens (`preflight.unmeasured`), and never of one resumed."""
    age = (today - date.fromisoformat(calibration.measured_on)).days
    if age < 0:
        return [Entry(PUMP_CALIBRATION_AGE, (
            f"The pump's calibration record is dated {calibration.measured_on}, after today "
            f"({today.isoformat()}), so this computer's clock may be wrong, or the record's date is. "
            f"Check the clock first: the time of every trial and each animal's water for the day "
            f"follow it. An animal already working goes on; one starting now waits until the date is "
            f"right or a person accepts it in that animal's assignment."), SESSION_KINDS)]
    if age > PUMP_CALIBRATION_WARN_AFTER_DAYS:
        return [Entry(PUMP_CALIBRATION_AGE, (
            f"The pump's calibration record is {age} days old (measured on "
            f"{calibration.measured_on}). A pump's tube gives less as it wears, so an animal may be "
            f"getting less water than its record says. Measure the pump's dose again, and open the "
            f"next kiosk session with the new record. Trials and water go on meanwhile."),
            SESSION_KINDS)]
    return []


def of_unloaded(refusal: str) -> list[Entry]:
    """A calibration the rig names and that will not load -- a record, or a field that is no
    record's path -- as `cli._load_calibration` refused it: **a warning in every kind that the
    default runs in its place** (the PI, 2026-10-11, XC-352's E1: "fall back to the default with a
    warning"; no kind accepted it, and every run's pre-flight failed on it, until then), in
    `wlx taskd`, `wlx run` and `wlx check` alike. The refusal is quoted cut in its middle, so
    the whole sentence stays within `link.NOTE_LIMIT`, which the open's form sends back, and keeps
    why it would not load; `wlx taskd` prints it whole as it starts. **Each control character in
    it is U+FFFD** (Task 6's review, minor): the page sends the sentence back exactly as its HTML
    attribute gives it, and an attribute turns a carriage return into a line feed and a NUL into
    U+FFFD, so a record whose bad key held either could never be accepted."""
    tail = (
        "; this session runs on the default calibration, the sRGB standard, in its place, until "
        "the rig's calibration is repaired and read again (wlx taskd reads it as it starts; engine "
        "spec §7.1)"
    )
    refusal = "".join("\ufffd" if unicodedata.category(ch) == "Cc" else ch for ch in refusal)
    room = _link.NOTE_LIMIT - len(tail)
    if len(refusal) > room:
        # Its middle cut: a record's refusal names its path first and why it would not load last.
        head = room // 3
        refusal = refusal[:head] + "…" + refusal[-(room - head - 1):]
    return [Entry(CALIBRATION_RECORD, refusal + tail, SESSION_KINDS)]


def of_changed_calibration(opened_on: str | None, now: Calibration) -> list[Entry]:
    """A stranded session resumed by a service that runs `now`, not the calibration it opened on,
    whose id its `config.json` names (`opened_on`, `None` for none): **a warning in every kind,
    never a refusal** (the warnings-over-refusals review's I2; the PI's rule of 2026-10-11), asked
    with the resumed session's first run, naming both. The record stays interpretable: each run's
    start row names the calibration it ran against."""
    was = "no calibration" if opened_on is None else f"calibration {opened_on}"
    standard = ", the sRGB standard, measured by nobody," if now.standard else ""
    return [Entry(CALIBRATION_CHANGED, (
        f"this session opened on {was}, which its config.json names, and is resumed on calibration "
        f"{now.id}{standard} which this wlx taskd runs on: its runs from here are checked and "
        f"drawn against {now.id}, and each run's start row in runs.jsonl names the calibration it "
        f"ran against"), SESSION_KINDS)]


def of_changed_setup(
    opened_on_cm: float, opened_nominal: bool, now_cm: float, now_nominal: bool
) -> list[Entry]:
    """A stranded stereoscope session resumed on another half-IPD than its `config.json` names
    (Task 7's review, I1; modeled on `of_changed_calibration`): the animal's settings file was
    removed, added or changed since it opened. **A warning in every kind, never a refusal** (the PI's
    rule of 2026-10-11), asked with the resumed session's first run, naming both. `config.json`
    keeps what it opened on; the `session resumed` row in welfare_notes.jsonl names what it now
    runs on."""
    opened = "nominal" if opened_nominal else "from the animal's settings"
    # No file is read when it is nominal, so the sentence never says one was.
    now = "nominal" if now_nominal else "from the settings file now read"
    return [Entry(SETUP_CHANGED, (
        f"this session opened on a half-IPD of {opened_on_cm:g} cm ({opened}), which its "
        f"config.json names, and is resumed on {now_cm:g} cm ({now}): its runs from here are "
        f"drawn at {now_cm:g} cm, and the session resumed row in welfare_notes.jsonl names it"),
        SESSION_KINDS)]


def of_deployment(deployment: Deployment) -> list[Entry]:
    """A chaired session's: the head is free, so positions assume a nominal head (spec §5.9)."""
    if deployment is Deployment.RIG_CHAIRED:
        return [Entry(HEAD_FREE, (
            "a chaired session's head is free, so every stimulus position assumes a nominal head "
            "position (engine spec §5.9)"), SESSION_KINDS)]
    return []


def of_setup(
    rig: Rig, subject: str, half_ipd_cm: float, settings: SubjectSettings | None, path
) -> list[Entry]:
    """A stereoscope's setup for `subject`, built for `half_ipd_cm` from `settings` (read from
    `path`), or for the nominal half-IPD when there are none (the PI, 2026-10-11, XC-352's C6, C7
    and C8; each refused until then), **each a warning in every kind**: no settings file, so the
    nominal half-IPD, recorded as nominal (`config.json`'s `setup.half_ipd_nominal`); another
    animal's settings, whose half-IPD the session uses; and a half-IPD outside the optics
    drawing's table, its field extrapolated."""
    entries = []
    if settings is None:
        entries.append(Entry(NOMINAL_HALF_IPD, (
            f"{subject!r} has no settings file, so the stereoscope is built for the optics "
            f"drawing's nominal half-IPD, {half_ipd_cm:g} cm, which is not a measurement (STE-20): "
            f"disparities and the vergence offset assume it, and the session records it as "
            f"nominal"), SESSION_KINDS))
    elif settings.subject != subject:
        entries.append(Entry(OTHER_ANIMALS_SETTINGS, (
            f"{path} holds {settings.subject!r}'s settings, and this session is {subject!r}'s: "
            f"these are {settings.subject!r}'s settings, so the stereoscope is built for "
            f"{settings.subject!r}'s half-IPD of {half_ipd_cm:g} cm"), SESSION_KINDS))
    low, high = rig.half_ipd_range_cm
    if not low <= half_ipd_cm <= high:
        entries.append(Entry(HALF_IPD_OUTSIDE, (
            f"a half-IPD of {half_ipd_cm:g} cm is outside the {low:g}-{high:g} cm this "
            f"stereoscope is drawn for (IPD {20 * low:g}-{20 * high:g} mm, the optics drawing's "
            f"table): its mirrors and its field are extrapolated there, not drawn, so positions "
            f"and the off-screen check rest on an unmodeled field"), SESSION_KINDS))
    return entries


def of_ignored_settings(path) -> list[Entry]:
    """`--subject-settings` given with direct view, which reads nothing from it: a warning that
    the session ignores it (the PI, 2026-10-11, XC-352's H4; refused until then)."""
    return [Entry(SETTINGS_NOT_READ, (
        f"--subject-settings {path} holds the stereoscope's half-IPD, and direct view reads "
        f"nothing from it, so this session ignores it"), SESSION_KINDS)]


def of_dither(mode_format: str) -> list[Entry]:
    """**The display draws in `mode_format`, an 8-bit format, because its output offers no 10-bit
    one** (build E's design §5.4): each channel is dithered to 8 bits by a fixed 4 × 4 pattern, the
    same every frame, and the light shown is the one `exact.dither` models, which the display's
    codes are held to. **A warning in every kind** (warnings over refusals, the PI's rule of
    2026-10-11): the light is still known pixel by pixel; it is the finest steps that change
    (DISP-33). `mode_format` is the format the display reports in use, as it names it. Called by
    `of_display`, for a mode the display reports dithered (build E's Task 7)."""
    if not isinstance(mode_format, str) or not mode_format.strip():
        raise ValueError(f"a display's format is named, not {mode_format!r}")
    return [Entry(DITHERED, (
        f"the display draws in {mode_format.strip()}, an 8-bit format, because its output offers no "
        f"10-bit one: each channel is dithered to 8 bits by a fixed 4 × 4 ordered pattern, the same "
        f"every frame, so a step finer than one 8-bit code is a mix of neighboring codes across "
        f"pixels; the light shown is modeled by exact.dither, which the display's codes are held to "
        f"(build E design §5.4, DISP-33)"), SESSION_KINDS)]


def _hz(mhz: int | float) -> str:
    return f"{mhz / 1000:g} Hz"


def of_display(mode: Mode, rig: Rig, *, demo: bool = False) -> list[Entry]:
    """**The display's mode as it reports it, against the rig file's** (build E's design §5.6: "a
    mismatch is a warning", the PI, 2026-10-07), each a warning in every kind but the development
    window's, which is accepted in none (the plan's Call 8; spec §11.4: it "serves simulations, demo
    mode and tests only"). In order:

    - `display-mode-mismatch`, one for each of the resolution, the refresh (beyond
      `REFRESH_WITHIN`), the bit depth and, when the rig file names one, the panel's identity, its
      sentence naming the rig file's and the reported; **the resolution's says the session draws at
      the display's** (the PI's decision of 2026-11-24, "Draw at the display's"; `display.setup_for`),
      every size the same in degrees and the patches the same on the panel;
    - `display-variable-refresh`: variable refresh on, or not known;
    - `display-dithered` (`of_dither`): an output with no 10-bit format, drawn dithered to 8 bits;
    - `display-no-present-timing`: no first-pixel times (no `VK_EXT_present_timing`);
    - `display-output-table-unchecked`: the card's output table not checked to be the identity;
    - `display-timing-unvalidated`: no timing record (V1) for this graphics, always until V1 (spec
      §11.7);
    - `display-development`: the development window, not timing-valid.

    **A no-op display** (`display.NoOp`: its GPU `display.NO_DISPLAY`) draws and presents nothing, so
    only what it says of the panel's mode is held to the rig file (the mismatches and variable
    refresh; none, for `NoOp.at(rig)`), never its timing, its output table or its graphics; **and
    in a session that is no demo** (`demo` false) it is `display-none`, accepted in every kind:
    the screen shows the animal nothing, which `wlx taskd --display process` would draw on (build
    E's Task 7's concern 2: `--display noop` is `wlx taskd`'s default). A demo draws on its page,
    so it is not said there. Pure: between runs, never in a frame."""
    entries: list[Entry] = []

    def mismatch(what: str, rigs: str, reported: str | None) -> None:
        """`reported` None: the display reports none."""
        report = (f"does not report its {what}" if reported is None
                  else f"reports its {what} as {reported}")
        entries.append(Entry(MODE_MISMATCH, (
            f"the display {report}, and the rig file says "
            f"{rigs}: the session runs in the mode the display reports, drawn and timed in it, "
            f"so check the panel's mode or the rig file (build E design §5.6)"), SESSION_KINDS))

    def counted(n: int, unit: str) -> str | None:
        return f"{n} {unit}" if n > 0 else None

    width, height = rig.pixels
    if (mode.width_px, mode.height_px) != (width, height):
        drawn = drawn_pixels(rig, mode)
        if drawn == (width, height):
            # None reported (a test peer's region): drawn at the rig file's pixels.
            entries.append(Entry(MODE_MISMATCH, (
                f"the display does not report its resolution, and the rig file says "
                f"{width} × {height} px: the session draws at the rig file's, so check the panel's "
                f"mode or the rig file (build E design §5.6)"), SESSION_KINDS))
        else:
            task = scaled_patch(rig.task_patch, rig.pixels, drawn)
            flip = scaled_patch(rig.flip_patch, rig.pixels, drawn)
            entries.append(Entry(MODE_MISMATCH, (
                f"the display reports its resolution as {drawn[0]} × {drawn[1]} px, and the rig "
                f"file says {width} × {height} px: the session draws at the display's. Sizes are "
                f"worked out in degrees on the rig file's {rig.panel_width_cm:g} × "
                f"{rig.panel_height_cm:g} cm panel, so each stimulus keeps its size in degrees (its "
                f"pixels scale with the display's), and the light-sensor patches keep their size on "
                f"the panel (now {task.width_px} × {task.height_px} and {flip.width_px} × "
                f"{flip.height_px} px); check the panel's mode or the rig file (build E design "
                f"§5.6)"), SESSION_KINDS))
    rig_mhz = rig.refresh_hz * 1000
    if abs(mode.refresh_mhz - rig_mhz) > REFRESH_WITHIN * rig_mhz:
        mismatch("refresh", _hz(rig_mhz), _hz(mode.refresh_mhz))
    if mode.bits != rig.bit_depth:
        mismatch("bit depth", f"{rig.bit_depth} bits a channel", counted(mode.bits, "bits a channel"))
    if rig.panel_identity is not None and mode.panel != rig.panel_identity:
        mismatch("panel identity", repr(rig.panel_identity),
                 "none" if mode.panel is None else repr(mode.panel))
    if mode.variable_refresh is not False:
        said = "on" if mode.variable_refresh else "not known to be off"
        entries.append(Entry(VARIABLE_REFRESH, (
            f"the display reports variable refresh {said}: a panel that varies its refresh shows "
            f"each frame when it is ready rather than at a fixed period, so the frame clock the "
            f"session is timed by may not be the panel's; turn it off in the panel's settings "
            f"(build E design §5.6)"), SESSION_KINDS))
    if mode.gpu == NO_DISPLAY:
        if not demo:
            entries.append(Entry(DISPLAY_NONE, (
                "no display: the screen shows the animal nothing, each trial paced at the rig "
                "file's refresh alone; run wlx taskd --display process to draw on it"),
                SESSION_KINDS))
        return entries
    if mode.dithered:
        entries += of_dither(mode.format)
    if not mode.present_timing:
        entries.append(Entry(NO_PRESENT_TIMING, (
            "the display has no present timing (VK_EXT_present_timing), so it paces by the vblank "
            "counter or, on an output without one, by the clock, and records no first-pixel time "
            "for any refresh: when each frame reached the panel is the driver's count, or the "
            "clock's, not a timestamp (build E design §5.3)"), SESSION_KINDS))
    if mode.output_table != "identity":
        entries.append(Entry(OUTPUT_TABLE_UNCHECKED, (
            f"the card's output table is {mode.output_table}, not checked to be the identity: a "
            f"table that is not would change every level the calibration maps between the GPU's "
            f"codes and the panel's light (build E design §5.4)"), SESSION_KINDS))
    entries.append(Entry(TIMING_UNVALIDATED, (
        f"no timing record (V1) exists for this graphics, {mode.gpu} with driver {mode.driver}: "
        f"its frame timing is the driver's own report, unvalidated against light until V1 measures "
        f"it (engine spec §11.7)"), SESSION_KINDS))
    if mode.development:
        entries.append(Entry(DEVELOPMENT, (
            "the display is the development window, labeled on screen \"development: not "
            "timing-valid\": it serves simulations, demo mode and tests only, so no session kind "
            "accepts it (engine spec §11.4)"), ()))
    return entries


#: What an `animal ID` warning asks for, said once, in each of its sentences.
_RENAME = (f"name the folder at most {_animals.ID_MAX_LEN} letters or digits and keep the long "
           f"name as its Nickname, in {_animals.NICKNAME_FILE}")


def _id_sentence(folder: str, given: str) -> str:
    """The `animal ID` warning's sentence (the design §4), its two consequences said apart, from
    wl-preproc's `main` `291bbea`: only a length past 8 sets a session aside; another character
    lands as written."""
    long = len(given) > _animals.ID_MAX_LEN
    odd = any(ch not in string.ascii_lowercase + string.digits for ch in given)
    said = f"the folder {folder!r} gives the animal ID {given!r}"
    if long:
        also = ", and a character other than a to z and 0 to 9" if odd else ""
        return (f"{said}, past the {_animals.ID_MAX_LEN} characters an ID holds{also}: wl-preproc "
                f"sets the session's data aside (subject_unrepresentable) and wl.works never finds "
                f"the animal; {_RENAME}")
    # An empty name is no folder's (`service._folder_name`), and is said as what it is all the same.
    what = "a character other than a to z and 0 to 9" if given else "no character at all"
    return (f"{said}, which holds {what}: its data lands as written, but it breaks the lab's ID "
            f"rule and wl.works never finds the animal; {_RENAME}")


def _shared_sentence(folder: str, given: str, same: list[str]) -> str:
    """The `animal ID shared` warning's sentence, naming `folder` and every other folder that
    gives `given` as far as `link.NOTE_LIMIT` allows, and how many more past that."""
    tail = (f" under --subjects all give the animal ID {given!r}: wl.works matches an animal by "
            f"its ID exactly and wl-preproc's database compares names without regard to case, so "
            f"their sessions would meet there as one animal; rename all but one, keeping a long "
            f"name as a Nickname")
    for named in range(len(same), -1, -1):
        rest = len(same) - named
        names = [repr(folder), *(repr(name) for name in same[:named])]
        names += [f"{rest} more"] if rest else []
        sentence = f"the folders {', '.join(names[:-1])} and {names[-1]}{tail}"
        if len(sentence) <= _link.NOTE_LIMIT:
            break
    return sentence


def of_animal(
    folder: str, others: Iterable[str] | None, nickname: _animals.Nickname
) -> list[Entry]:
    """An animal's names (the rig readings design §4; the PI, 2026-11-21: "an ID and a
    nickname"), **each a warning in every kind, never a refusal** (his rule of 2026-10-11), asked
    with a session's first run (`taskd.SessionSpec.setup_warnings`): **`animal ID`**, the folder's
    name lowercased is no animal ID (`animals.is_id`); **`animal ID shared`**, another folder among
    `others` -- every animal folder under `--subjects`, or `None` where there is no such folder
    (`wlx run`) -- gives the same ID; and **`nickname not used`**, a Nickname file there and not
    used, saying why (`animals.read_nickname`). Never asked for a demo or for `testmonk`: its
    callers leave them out (`service.Service._build`, `cli.main`). Every sentence fits
    `link.NOTE_LIMIT` for a folder of up to 64 characters, as `service._folder_name` holds one."""
    entries = []
    given = _animals.animal_id(folder)
    if not _animals.is_id(given):
        entries.append(Entry(ANIMAL_ID, _id_sentence(folder, given), SESSION_KINDS))
    if others is not None:
        same = sorted({other for other in others
                       if other != folder and _animals.animal_id(other) == given})
        if same:
            entries.append(Entry(ANIMAL_ID_SHARED, _shared_sentence(folder, given, same),
                                 SESSION_KINDS))
    if nickname.why is not None:
        said = (f"{_animals.NICKNAME_FILE} in the folder {folder!r} is not used, so the console "
                f"names the animal by its ID alone: ")
        why = nickname.why
        room = _link.NOTE_LIMIT - len(said)
        if len(why) > room:
            why = why[:room - 1] + "…"
        entries.append(Entry(NICKNAME_NOT_USED, said + why, SESSION_KINDS))
    return entries


#: The PI's sentence (the lab-time spec §4), which ends every host-clock warning.
_SYNC_BOX = ("If the sync box fails, the eye tracker and cameras cannot be placed on this "
             "session's clock")
_NOT_SYNCHRONIZED = "this computer's clock is not synchronized"
_UNCONFIRMED = "this computer's clock could not be confirmed synchronized"
#: What each reader's state says, by `(source, synchronized)` (the lab-time spec §4's three).
_HOST_CLOCK_SAID = {
    ("chrony", False): f"{_NOT_SYNCHRONIZED} (as chrony reports it).",
    ("kernel", False): f"{_NOT_SYNCHRONIZED} (as the kernel reports it).",
    ("chrony", None): f"{_UNCONFIRMED} (chrony answered without a state).",
    ("kernel", None): f"{_UNCONFIRMED} (the kernel answered without a state).",
    ("none", None): f"{_UNCONFIRMED}: no time daemon could be read.",
}
#: A reading of nothing where `WLX_HOST_CLOCK=unread` is set (the whole-build review's M5): nothing
#: was asked, which a person diagnosing a rig must not read as no daemon answering.
_HOST_CLOCK_SUPPRESSED = (f"{_UNCONFIRMED}: {_hostclock.ENV}=unread is set, so no time daemon was "
                          f"asked.")


#: How the warning leads, by wl-clock's verdict (XC-930); an `unknown` leads as `of_host_clock` says.
_JUDGED_SAID = {
    "degraded": "this computer's clock is not fully confirmed",
    "down": "this computer's clock is not good enough for lab time",
}
#: A figure standing alone in a reason, "12" or "-3.5" and never a part of a clock's name.
_FIGURE = re.compile(r"(?<![\w.:-])[-+]?\d+(?:\.\d+)?(?![\w:]|\.\w)")


def _judged_said(reading: Reading) -> str:
    """wl-clock's judgment as the warning says it: its verdict, and its reason with every figure put
    as "…" (`of_host_clock` says why)."""
    judged = reading.judged
    said = _JUDGED_SAID.get(judged.verdict) or (
        _NOT_SYNCHRONIZED if reading.synchronized is False else _UNCONFIRMED)
    why = _FIGURE.sub("…", judged.reason or "").rstrip(".")
    return f"{said}: {why}." if why else f"{said} (as wl-clock reports it)."


def of_host_clock(reading: Reading) -> list[Entry]:
    """**The host clock not confirmed synchronized** (the lab-time spec §4; the PI, 2026-11-20:
    "Warn for unknown too"): none for a reading whose `synchronized` is `True`, and otherwise one
    entry, `host clock`, accepted in every kind -- a warning, never a refusal.

    **Its sentence is chosen by the reading's source and by whether its state is false or unknown
    alone, never by a number** (no offset, error or instant), so the idle frame and the open offer
    one key for one state (`Entry.key`; the plan's Call 5), and a reading taken again in the same
    state is not asked again. A source no rig reads (`hostclock.SOURCES` does not hold the suite's
    `"test"`) is said by its state alone.

    **A reading of nothing where `WLX_HOST_CLOCK=unread` is set says so** (the whole-build
    review's M5, `hostclock.suppressed`), not that no daemon could be read; the row it came from
    is unchanged. The open lists, refuses with and records (`warnings.jsonl`) this sentence, so
    each says so too.

    **Where wl-clock judged the clock, its verdict alone decides** (XC-930): none for `ok`, and one
    for `degraded`, `down` and `unknown`, whatever `synchronized` says, with wl-clock's reason. **The
    reason's figures are put as "…"**, since one that counts seconds or nanoseconds would make a new
    key at each reading, and the open would refuse what the idle frame had just offered; the clock
    row holds the reason whole. A `degraded` for chrony's first minute goes at the next reading."""
    if reading.judged is not None:
        if reading.judged.verdict == "ok":
            return []
        return [Entry(HOST_CLOCK, f"{_judged_said(reading)} {_SYNC_BOX}", SESSION_KINDS)]
    if reading.synchronized is True:
        return []
    said = _HOST_CLOCK_SAID.get((reading.source, reading.synchronized))
    if (reading.source, reading.synchronized) == ("none", None) and _hostclock.suppressed():
        said = _HOST_CLOCK_SUPPRESSED
    if said is None:
        said = f"{_NOT_SYNCHRONIZED if reading.synchronized is False else _UNCONFIRMED}."
    return [Entry(HOST_CLOCK, f"{said} {_SYNC_BOX}", SESSION_KINDS)]


def of_unknowns(items: Iterable) -> list[Entry]:
    """Today's pre-flight unknowns (S9a §10), each under its item's name and sentence: the
    2026-09-19 rule, a recorded acknowledgement, in every kind."""
    return [Entry(item.name, item.said, SESSION_KINDS) for item in items if item.result == "unknown"]


def refused(entries: Iterable[Entry], kind: str) -> list[Entry]:
    """The entries a session of `kind` does not accept."""
    kind_named(kind)
    return [entry for entry in entries if kind not in entry.accepted_in]


def owed(entries: Iterable[Entry], accepted: Collection[tuple[str, str]]) -> list[Entry]:
    """The entries not yet accepted, by `Entry.key`."""
    return [entry for entry in entries if entry.key not in accepted]


def sentence(entries: Iterable[Entry]) -> str:
    """The entries as a refusal or a pre-flight item says them."""
    return "; ".join(f"{entry.code}: {entry.detail}" for entry in entries)
