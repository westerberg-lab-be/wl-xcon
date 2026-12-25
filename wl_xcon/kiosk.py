"""**The kiosk session**: one home-cage session in which several face-identified animals each run their
own task (the kiosk design `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md` §5.2;
its plan's Task 7, after the PI's welfare approval of 2026-12-06, items 1 and 7).

**One session, one number.** `service.Service._open` takes the kiosk's number from the sync box
exactly as it takes a rig session's, after every refusal it has, then builds a `Kiosk` and opens it
(`Kiosk.open`): `<sid>/kiosk/` is made and its session log, `session.jsonl`, starts with `opened`.
`Service._end` ends it (`Kiosk.end`, a `closed` row) and the box is told. "One open session" and
"none while one is stranded" hold for the kiosk as a whole.

**What a `Kiosk` holds** (the plan's Interfaces): the cage and group it serves (`identity.Group`),
its `Settings`, the apparatus every lane shares -- identity, the touch panel, the card, the pump,
the display -- and the box; its session log (`log`); its lanes, one per animal that has worked
(`lanes`, empty until the plan's Task 8 opens them: `Kiosk.open_lane`); and **one trial counter for
the whole session** (`next_index`), so trial numbers are unique across every lane (§5.7).

**`step()`** is one trial boundary, and at most one trial: the display refreshes once
(`display.idle`), identity is read once, and the session log gets a `seen` row whenever who is at the
kiosk changes (`identity.confirmed` at the threshold), never one per boundary. **Each arrival of an
animal with no lane asks for one** (`open_lane`). **Then the trial is bound** (the plan's Task 10,
after the PI's welfare approval of 2026-12-06, items 10 and 11; `bind`): exactly one animal
confirmed -- by the camera at the threshold, or by a staff assertion (D17) -- of the group and its
roster, with a running lane; and that lane's next trial runs (`turn`), its `Binding` saying who and
how, on its line (`identity_source`, `asserted_by`). Nobody, an unknown face, several faces or a
confidence below the threshold bind nothing, and **a lane switches only here**, between trials.
**During the trial its lane's `Watch`** ends it `animal_changed` when another animal is confirmed --
unpaid, counted for neither, a `swap` row naming both -- or `left` once nobody has been in view for
the grace, a finger down on the panel keeping it; unsure is ignored. **An unknown face between
trials** is an `unknown_face` row with the camera's frame, in `faces/`, the frames bounded per session
(`Settings.frames`, `Settings.frame_bytes`). **While a staff assertion holds** the camera is still
read, its changes `seen` rows overriding nothing, and its confirming another animal is warned, naming
both, once for each assertion (Review Focus 4); the assertion's changes are `assertion` rows, and it
ends with the session (`end`). **A lane's world is the kiosk's touch panel**, which is not built
(XC-640): a lane whose session has no world is refused (`NO_WORLD`), never played by the simulated
animal. No trial of a kiosk reaches an animal yet: `wlx taskd --kiosk` refuses
(`service.refuse_kiosk`), and only a service given a camera and a panel opens a kiosk.

**A lane** (`Lane`; the plan's Task 8, after the PI's welfare approval of 2026-12-06, item 2) is one
animal's `taskd.Session` in lane form (the plan's Call 1), opened the first time the animal is
confirmed (`open_lane`) from what is the animal's alone: `subjects/<animal>/bounds.py`, held to
`bounds.subject == animal` as `service.Service._build` holds a rig's; a `Welfare` cage-side, built by
the lane's session, whose refusal of an `out_of_cage` ceiling stands; and its **approved standing
assignment** (`assignment`), whose acknowledged pre-flight items are what `preflight.gate` asks of
the pre-flight taken as the lane opens (the design §5.1: "a lane starts from an approved assignment
with no person present", for the kiosk only). Its run starts there, and is parked at its first
boundary (`Lane.trials`), **where the animal's last kiosk session under the same assignment left
it** (`assignment.carried`), or from the assignment as it stands. **A last kiosk record that cannot
be read** (`assignment.Torn`) is warned by name and the lane starts from the assignment as it
stands: the controller's ruling, warnings over refusals, the animal still works. **A kiosk reward is
a whole number of doses** (the PI's item 12): a lane's bounds holding a reward ceiling in mL, or a
fraction of a dose, refuse the lane; its mL, from the pump's calibration record in the session
snapshot (`calibrate`), is shown on the kiosk's page, not here.

**An animal refused a lane** gets no trials, a `lane_refused` row and **one warning by name** for
each reason it is refused (Review Focus 5: once a session, not once per arrival), and its arrivals
are still `seen` rows; nothing is written in its folder. Each later arrival asks again, so a lane
opens once what refused it is mended. **What a kiosk opens lanes with is its service's**
(`LaneParts`, `lanes_from`): the lane's session as the service builds one, the pre-flight as the
service takes one, the feed a warning goes to; a kiosk without them refuses to open a lane rather
than open one from nothing.

**Each animal's controls** (the plan's Task 9, after the PI's welfare approval of 2026-12-06, items
4, 5 and 6). A command for one animal is sent inside a `link.ToLane` naming it (`route`); a kiosk
refuses one that names no animal (`service.Service._route`). **Its pause, resume and stop are the
kiosk's** (`Lane.state`, with `lane_paused`, `lane_resumed` and `lane_stopped` rows), never its
`Session`'s pause, which would hold every animal: a paused lane takes no turn and its arrivals are
still `seen` rows; a stopped one ends its run there and takes none again this session. **Every other
command goes to that lane's `Session`** at the boundary its run is parked at, so a setting is judged
against that animal's own bounds (`Session.set`, item 4) and applies from its next trial, and a
scheduled stop -- by clock, trial count or fluid -- is that lane's alone (`Session._ends`, item 5),
with no duration bound cage-side. **An assignment edited mid-session** is proposed as a new version;
a change to its settings alone is staged for the lane's next trial and the version recorded in the
lane's `config.json`, so the animal's next kiosk session carries on from it (the controller's ruling
for Tasks 9 and 14); a change to its task, plan, stage or run length is its next session's
(`assignment_edit` says which). **`turn(animal, binding)`** is one pass of a running lane's run, the
one way a lane's trial runs: `step` turns the lane of the animal bound at each boundary. A lane whose
run ends -- its stop, its plan, a fault of its own -- is stopped.

**A fault pauses the whole kiosk, and it resumes by itself** (the plan's Task 16; the design §5.6):
identity refusing to answer, the camera stopping, the touch panel stopping, a pump fault, or the
reservoir reading empty (`FAULT_SOURCES`, read by `_Faults`). Each is read at every boundary
(`_sense`) and in every frame of a trial by its `Watch`, which ends the trial `fault`, unpaid. While
one is open `paused_for` says why: no lane takes a turn, so no animal gets water from the kiosk, and
the screen keeps its between-trials look. Each pause is a `fault` row by its source's own system actor
(`PAUSED_BY`) and each end a `fault_cleared` row, both warned on the console. A pump that raises giving
a charged dose pauses the kiosk too, never stopping that one lane: the pump is every lane's; it is
tried again after the console's wait (`pump_retry_s`; the PI, 2026-12-10: "Retry after a set time"),
whether or not it reads clear before (the PI, 2026-12-12: "Always wait the set time"). A lane a person paused stays paused when the kiosk resumes.

**A manual reward names no animal** (the PI's item 6 as he changed it, 2026-12-06): it is given at the
spout and charged to the animal the camera sees drinking it, or recorded unattributed, `received_by`
empty and `basis` `unattributed`, when it sees none or cannot tell which (`welfare.attribute`), for
the staff view to list; one addressed to a lane is refused, and a lane's `Session` gives none of its own. **A
press is capped** (the PI, 2026-12-06, asked in the UI: "Animal's reward limit";
`welfare.manual_cap`) by the per-trial reward limit of the animal confirmed at the spout, or, with
none confirmed, the smallest among the lanes; past it, or with no lane's limit, it is refused
(`ManualRefused`), never trimmed. It strobes `MANUAL_REWARD` first, as a rig's press does.
**A trial's reward is charged only to the lane its trial is bound to** (`charge`, the only path to a
dose; the PI's item 11): a lane's `Session.rig` hands it to the kiosk with the binding of the trial
in flight, and any other binding, or none, is refused (`Unbound`). **No kiosk reward is a dose count
charged as mL** (the controller's ruling on Task 8's concern 1; the PI's item 12): a dose turns into
mL through the pump's calibration record (the plan's Task 11), and with none a manual reward
(`manual_reward`) and a lane's trial reward (`charge`) each raise `Uncalibrated` before anything is
given or charged.

**The record** (the plan's Task 14; the design §5.7): `<sid>/kiosk/` holds the session log, the word
log every lane strobes through (`words.jsonl`, written at each boundary) and the clock log
(`clock.jsonl`), the kiosk's and never a lane's; `<sid>/<animal>/xcon/` holds each animal's own. **A
gap row** goes into a lane's `trials.jsonl` before its trial that follows a break -- other animals'
trials, a spell with nobody confirmed, a fault, a pause of its own, a restart, a lab day entered --
saying what the break held (`_gap`, `record.Gap`), written by the lane at its trial's start, never in a
frame; back-to-back trials of one animal get none. Its lines carry `trial_in_animal`, the animal's own
count. Runs and blocks take session-wide numbers on the card (`_wire_number`, XC-685), each record
keeping its own. An animal enrolled as `kiosk`, the shared folder's name, gets no lane (XC-683).
**A lane's own file that refuses a row stops nothing** (the plan's Task 15b; the PI, 2026-12-09, asked
in the UI: "Keep going, rebuild later"): the animal goes on working and drinking, the row and every
later row of that file carried on the session log as `lane_row` rows (`_LaneFiles`), said once, and
the file given them back, in order, each once, at the first boundary it takes them (`_catch_up`) or
at a restart before its lane is rebuilt (`_mend_lane`); an End lists what it leaves behind.

**Each animal's water, per lab day** (the plan's Task 15; the design §5.5): a dose is a `charged`
row of its earner's `doses.jsonl`, written at the end of the trial that earned it, and an
`attributed` row once identity answers who drank it, in the earner's and, when another animal drank
it, in the drinker's too -- a drinker with no lane in a folder of its own (`_dose_row`,
`_flush_doses`, `record.SessionRecord.dose`): each total is read from its own side, so no dose counts
twice. **The lab day** (the plan's Call 7) is the local date in `Europe/Brussels` (`LAB_ZONE`),
wl.works' own rule: it turns at local midnight, not every 24 h. `lab_day(wall)` is the day a wall
instant falls on; the first boundary past midnight writes a `lab_day` row; a trial is filed to the
day it started on, a dose to the day it was charged on; each animal's figures start again each day
(`day_figures`); and the shared reservoir's water is reconciled for the session as a whole, per lab
day (`reconciliation`). **And each dose is on the disk before the pump is told of it**
(`dosing.Recorded`; the PI, 2026-12-13; the design §5.5a): a restart files one whose rows a stop
lost as `uncertain`, charged and received by nobody (`_Doses`).

**No timing claim** (CLAUDE.md): every number of `Settings` is a console setting whose default is an
engineering default, unmeasured (the plan's Call 8). Standard library only.
"""

from __future__ import annotations

import dataclasses
import functools
from collections import Counter, deque
import inspect
import json
import math
import shutil
import time
from collections.abc import Callable, Generator, Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from wl_xcon import assignment as _assignment
from wl_xcon import bridge as _bridge
from wl_xcon import codelog
from wl_xcon import dosing as _dosing
from wl_xcon import hostclock
from wl_xcon import identity as _identity
from wl_xcon import link as _link
from wl_xcon import picturelog as _picturelog
from wl_xcon import pour as _pour
from wl_xcon import preflight as _preflight
from wl_xcon import resume as _resume
from wl_xcon import sizes as _sizes
from wl_xcon import software as _software
from wl_xcon import touch as _touch
from wl_xcon import warnlist
from wl_xcon import welfare as _welfare
from wl_xcon.actor import Actor, System
from wl_xcon.actor import read as _actor_read
from wl_xcon.actor import to_map as _actor_map
from wl_xcon.animals import is_id
from wl_xcon.assignment import KIOSK_DIRNAME
from wl_xcon.bounds import Bounds, Ceiling, Reconciliation, reconcile_report
from wl_xcon.cli import _load_bounds, _load_task
from wl_xcon.declarations import is_reward_setting
from wl_xcon.library import file_stamp as _stamp
from wl_xcon.library import library_stamp
from wl_xcon import record as _record
from wl_xcon.record import (
    ACCEPTED_WARNINGS,
    CONFIG,
    DOSE_ROWS,
    LANE_ROW,
    RUNS,
    TRIAL_STARTS,
    TRIALS,
    WHOLE,
    XCON_DIRNAME,
    Gap,
    SessionRecord,
    _local,
)
from wl_xcon.rewardrules import Pick
from wl_xcon.run import EXCHANGED, Interrupted, longest_trial_frames, payments
from wl_xcon.task import EndOfBlock, EveryN, Outcome, Rewards, Tokens, Trial, rewards_of
from wl_xcon.taskd import INTERRUPTED, MANUAL_REWARD_ENTRY, RunSpec, Session, Turn, carry_dropped
from wl_xcon.tokens import ACTION as TOKEN_ACTION

#: **The lab day's zone** (the plan's Call 7): wl.works' own rule, the next local midnight in
#: Brussels (its plan 16 spec §4.3, read at wl-works `5d974d84`, 2026-12-06). `welfare`'s since the
#: plan's Task 11, whose daily figures reset on it (`welfare.LAB_ZONE`).
LAB_ZONE = _welfare.LAB_ZONE
#: The session log's file, in `<sid>/kiosk/`.
SESSION_LOG = "session.jsonl"
#: **The kinds of row the session log takes** (the plan's Interfaces, across its tasks): anything
#: else is refused, so a misspelled kind never becomes a row no reader looks for.
KINDS = (
    "opened", "closed", "seen", "unknown_face", "swap", "lane_opened", "lane_refused",
    "lane_paused", "lane_resumed", "lane_stopped", "assignment_edit", "fault", "fault_cleared",
    "restarted", "lab_day", "assertion", "scale", "calibration", "manual_reward",
    "charged", "attributed", "service_stopped", "numbered", "lane_row", "mended",
    "restart_acknowledged", "ended", "picture_log",
)
#: **Who a restart's own rows name** (the plan's Task 12): the rig itself, `wlx taskd` starting
#: again with nobody pressing anything -- its `restarted` row, the doses it credits, the staff
#: assertion it ends, the lanes it resumes.
RESTART = System("taskd")
#: **Who a fault at a kiosk's boundary names** (XC-688; the plan's Call 11's system actors): the
#: kiosk itself, the part of the rig that raised.
KIOSK = System("kiosk")
#: **What pauses the whole kiosk** (the design §5.6; the plan's Task 16 and Call 11), each read at
#: every boundary and in every frame of a trial, in this order (`_Faults`): identity refusing to
#: answer at all (`identity.Absent`, a stream gone), the camera stopped (`alive()` false), the touch
#: panel stopped, a pump fault, the reservoir reading empty, and the USB bridge at fault
#: (`bridge.Port.fault`; the plan's Task 21). Each is named in its `fault` and `fault_cleared` rows by
#: its own system actor (`PAUSED_BY`). **An animal's own record that cannot be written is no pause**
#: (the PI, 2026-12-09: "Warn loudly, keep going", "Keep going, rebuild later"): its rows name the
#: animal and the file instead.
IDENTITY, CAMERA, TOUCH, PUMP, RESERVOIR = "identity", "camera", "touch", "pump", "reservoir"
BRIDGE = "bridge"
FAULT_SOURCES = (IDENTITY, CAMERA, TOUCH, PUMP, RESERVOIR, BRIDGE)
#: Each pause's actor (the plan's Call 11), built once.
PAUSED_BY = {source: System(source) for source in FAULT_SOURCES}
#: **How much of a fault's cause its sentence quotes**, in characters: the sentence's own words
#: come first, the cause is cut to this (`link.cut`), and so the whole sentence fits the console's
#: `link.NOTE_LIMIT` whatever a source raised.
CAUSE_LIMIT = 160
#: What stopped, as a pause's sentence starts (`_paused_sentence`), and what it waits for.
_STOPPED = {IDENTITY: "Identity stopped answering", CAMERA: "The camera stopped",
            TOUCH: "The touch panel stopped", PUMP: "The pump failed",
            RESERVOIR: "The reservoir reads empty", BRIDGE: "The USB bridge failed"}
#: How a pause begins where it was the disk that refused a dose, not the pump (`dosing.Unrecorded`).
_NOT_RECORDED = "A dose was not given"
_UNTIL = {IDENTITY: "identity answers again", CAMERA: "the camera answers again",
          TOUCH: "the touch panel answers again", PUMP: "the pump reads clear",
          RESERVOIR: "the reservoir reads above empty", BRIDGE: "the USB bridge answers again"}
#: **The USB bridge's own log**, in `<sid>/kiosk/` (the plan's Task 21): what it said of itself, each
#: of its sessions' opens and closes with its monotonic send instant, each fault and recovery, and
#: each word or answer that went missing (`bridge.Port.notes`).
BRIDGE_LOG = "bridge.jsonl"


#: **A kiosk reward's unit** (the PI, 2026-12-06, item 12): a whole number of doses, each the
#: pump's calibrated volume (`welfare.DOSES`).
DOSES = _welfare.DOSES
#: **The unit a kiosk reward is never in**: a rig's reward volume.
MILLILITERS = "mL"
#: **A lane's states** (`Lane.state`; the plan's Task 9): trials run, none run until it is resumed,
#: or none run again this session.
RUNNING, PAUSED, STOPPED = "running", "paused", "stopped"
#: **How a lane's run ended by its kiosk session's End begins its end row's `stopped_because`**
#: (`Kiosk.end`), the End's actor following. A restart reads it back (`_restore`, `_ended_by_end`):
#: an End refused after it, its `closed` row unwritten, has still ended that lane for the session.
ENDED_BY_END = "the kiosk session was ended by "
#: **Who received a dose** (`welfare.attribute`; the PI's item 6 as he changed it, 2026-12-06): the animal
#: seen drinking it, or nobody it can be charged to (`welfare`'s bases).
SEEN_DRINKING, UNATTRIBUTED = _welfare.SEEN_DRINKING, _welfare.UNATTRIBUTED
#: **The pump's calibration record's snapshot**, in `<sid>/kiosk/` (the design §5.4a: "both come
#: from the session snapshot's calibration record"), written at the kiosk's open (`Kiosk.calibrate`).
DOSE_CALIBRATION = "dose_calibration.json"
#: **A dose calibration record's fields** (`DoseCalibration`), each required and no other taken.
CALIBRATION_FIELDS = ("revolutions_per_dose", "ul_per_revolution", "fluid", "tube_batch",
                      "measured_on", "measured_by")
#: **Revolutions per dose, as wl-juicer's dose sequencer takes them**: 1 to 4 (its DIP setting,
#: announced on the witness line; `wl_juicer/supervisor.py` `MIN_REVOLUTIONS, MAX_REVOLUTIONS = 1,
#: 4`, read at wl-juicer `4f3ed4a`, 2026-12-06).
REVOLUTIONS = (1, 4)
#: **Why a kiosk with no calibration record converts nothing** (`Uncalibrated`; the PI's item 12).
UNCALIBRATED = (
    "no dose calibration record was given to this kiosk, so no dose has a known volume: a kiosk "
    "reward is a whole number of doses, each the pump's calibrated volume (revolutions per dose "
    "times the gravimetric uL per revolution, wl-juicer §9), and none is guessed")


#: **Why a lane opens with no world of its own** (XC-640): a lane's trials play the kiosk's touch
#: panel, a `touch.World` over it whose windows are each trial's at its values, and that is not built;
#: a lane never plays the simulated animal a session falls back on (`taskd.Session._agent`), so one
#: whose session was built with no world is refused.
NO_WORLD = ("its trials have no world: a lane plays the kiosk's touch panel (touch.World, each "
            "trial's windows at its values), which is not built yet (XC-640), and a lane never plays "
            "the simulated animal")
#: **The unknown-face frames' folder**, in `<sid>/kiosk/` (the plan's Call 6).
FACES = "faces"


class Uncalibrated(RuntimeError):
    """**A kiosk reward refused for want of a dose's volume, nothing given and nothing charged**
    (the PI's item 12; `UNCALIBRATED`): raised by every kiosk reward path -- a manual reward
    (`Kiosk.manual_reward`) and a lane's trial reward (`Kiosk.charge`) -- when the kiosk holds no
    calibration record, as `welfare.Absent` refuses rather than quietly doing nothing. No lane opens
    without one, so a trial's reward reaches it only if the record is taken away under a lane."""


class ManualRefused(RuntimeError):
    """**A manual press refused, nothing given, charged or strobed** (`Kiosk.manual_reward`):
    past its cap, or with no lane's limit to cap it (the PI, 2026-12-06, asked in the UI:
    "Animal's reward limit"; `welfare.manual_cap`), or with no `MANUAL_REWARD` code to show it
    in the recording, as a rig's press is refused (`taskd.Session._manual_reward`). The message is
    a sentence for the console."""


class Unbound(RuntimeError):
    """**A reward refused for want of exactly one bound animal** (the design §5.3; the PI's welfare
    approval of 2026-12-06, items 10 and 11): `Kiosk.charge` charges a dose only to the lane its
    trial in flight is bound to, and refuses any other, nothing given and nothing charged."""


#: **The lab day `wall` (POSIX seconds) falls on**: its date in `LAB_ZONE`, `YYYY-MM-DD`
#: (`welfare.lab_day`, whose daily figures reset on it).
lab_day = _welfare.lab_day


def open_kiosks(root: Path) -> list[str]:
    """**The kiosk sessions under `root` left open** (the plan's Task 12; the design §5.6 and §5.7:
    "a kiosk session writes no departure row, so `stranded.find` does not find it. The
    open-without-close rule is its signal"): each session folder holding a `kiosk/session.jsonl`
    with no `closed` row, by folder name. **A log a crash tore is still found** -- a line that is
    not a row is passed over -- and so is one whose `opened` row cannot be read, since its number
    was taken: never resumed silently, and never left open unseen (`Kiosk.resume` holds it)."""
    found = []
    try:
        folders = sorted(folder for folder in Path(root).iterdir() if folder.is_dir())
    except FileNotFoundError:
        return found
    for folder in folders:
        log = folder / KIOSK_DIRNAME / SESSION_LOG
        if not log.is_file():
            continue
        rows, _ = _log_rows(log)
        if not any(row.get("kind") == "closed" for row in rows):
            found.append(folder.name)
    return found


def _log_rows(path: Path) -> tuple[list[dict], int]:
    """A session log's or a lane file's rows, in order, and how many of its lines are not rows (a
    crash tears the last), by the one rule every reader of a lane's files keeps
    (`resume.passing_over`); `([], 0)` for a file that cannot be read, said by its caller."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return [], 0
    read = _resume.passing_over(text)
    return read.rows, read.passed


def _log_lines(path: Path) -> list[tuple[int, dict | None]]:
    """**A session log's lines with their numbers**, from 1 as an editor counts them: each its row, or
    `None` for one that is not a row (`resume.passing_over`'s rule), blank lines left out, so a
    damaged dose can be warned about by its line. Raises `OSError` or `ValueError` for a file that
    cannot be read."""
    lines = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip():
            rows = _resume.passing_over(line).rows
            lines.append((number, rows[0] if rows else None))
    return lines


#: What a damaged dose that is skipped means, in its warning (`_Doses`).
UNCOUNTED = ", so it is counted in no animal's water"
#: What a damaged dose means when `dose_intents.jsonl` holds it (`_Doses`; the write-first review,
#: M1): its line there charges it, uncertain.
FROM_INTENT = (f", so it is counted from its line in {_dosing.INTENTS}, written before it was given, "
               f"as uncertain: toward every limit, and never as received")
#: And when a later line of the log, one that can be read, charges it.
COUNTED_LATER = ", and a later line of the log that can be read charges it"


class _Doses:
    """**A session log's doses, read back** (`Kiosk._restore_water`, `_Earlier`): each charged,
    and attributed where its `attributed` row is there, in a ledger of their own; the pump's commanded
    mL by lab day; the rows they were read from, in order (`rows`); who earned each and any drinker
    bound as it was given (`owed`); and each dose's mL, count and lab day (`info`).

    **A dose is accounted for only by a `charged` row that can be read** (the write-first review,
    M1). Each dose recorded before it was given that no such row names (`intents`, `dosing.read`;
    the design §5.5a) is **uncertain** -- charged, earned and never received (`found`, the `charged`
    rows the log lacks; `uncertain`, with those an earlier restart found), and a press's own row
    with it (`presses`) -- **whether the log names it nowhere, or only in a damaged `charged` row or
    in an `attributed` row with no `charged` row that can be read**: the process died between the
    two, or the log was damaged after. An `attributed` row read before any `charged` row of its dose
    is held until both files are read, then taken as who drank it.

    **A damaged dose that no line of either file can charge is skipped and never counted** (the
    final review, M1): a `charged` row whose figures cannot be read, and an `attributed` row of a dose
    with no `charged` row that can be, each said in `skipped` by its line. The first row of each kind
    for a dose stands, as `wlx serve`'s listing reads them (`listing._Session`)."""

    __slots__ = ("ledger", "commanded", "raised", "rows", "owed", "info", "last", "skipped",
                 "passed_over", "uncertain", "found", "presses")

    def __init__(self, lines: list[tuple[int, dict | None]],
                 intents: list[tuple[int, dict]] = ()) -> None:
        self.ledger = _welfare.Ledger()
        self.commanded: dict[str, float] = {}
        self.raised: set[int] = set()
        self.rows: list[dict] = []
        self.owed: dict[int, tuple[tuple | None, tuple | None]] = {}
        self.info: dict[int, tuple[float, float, str]] = {}
        #: The largest dose number any row of the log names, a damaged dose's too: never given again.
        self.last = 0
        self.skipped: list[str] = []
        #: The `attributed` rows skipped, by identity, which the page must not list either.
        self.passed_over: set[int] = set()
        self.uncertain: set[int] = set()
        self.found: list[dict] = []
        self.presses: list[dict] = []
        answered: set[int] = set()
        pressed: set[int] = set()
        unread: list[int] = []
        #: What is said of each damaged dose, in order, its ending chosen once both files are read:
        #: `(dose, words)`, or `(None, words)` for a line that names no dose.
        said: list[tuple[int | None, str]] = []
        damaged: set[int] = set()
        #: `attributed` rows of a dose no `charged` row read so far charges: `(line, row, unread)`.
        held: list[tuple[int, dict, tuple[int, ...]]] = []
        for number, row in lines:
            if row is None:
                unread.append(number)
                continue
            kind = row.get("kind")
            if kind not in ("charged", "attributed", "manual_reward"):
                continue
            dose = row.get("dose")
            if not _whole(dose):
                if kind != "manual_reward":
                    said.append((None, f"line {number} names no dose that can be read{UNCOUNTED}"))
                    self.passed_over.add(id(row))
                continue
            self.last = max(self.last, dose)
            if kind == "manual_reward":
                pressed.add(dose)
            elif kind == "charged" and dose not in self.info:
                try:
                    self._charged(dose, row)
                except (KeyError, TypeError, ValueError, _welfare.Exceeded):
                    damaged.add(dose)
                    said.append((dose, f"dose {dose}: line {number}, where it was charged, "
                                       f"cannot be read"))
            elif kind == "attributed" and dose not in answered:
                if dose not in self.info:
                    held.append((number, row, tuple(unread)))
                    continue
                self._attributed(dose, number, row, answered, said)
        from_intent: set[int] = set()
        for number, row in intents:
            dose = row.get("dose")
            if not _whole(dose):
                continue
            self.last = max(self.last, dose)
            press = row.pop("press", None)
            if isinstance(press, dict) and dose not in pressed:
                pressed.add(dose)
                self.presses.append({**press, "at": row.get("at")})
            # **Accounted for only by a `charged` row that reads** (the write-first review, M1).
            if dose in self.info:
                continue
            lost = {**row, "kind": "charged", "pump_raised": True, "uncertain": True}
            try:
                self._charged(dose, lost)
            except (KeyError, TypeError, ValueError, _welfare.Exceeded):
                damaged.add(dose)
                said.append((dose, f"dose {dose}: line {number} of {_dosing.INTENTS}, written "
                                   f"before it was given, cannot be read"))
            else:
                self.found.append(lost)
                from_intent.add(dose)
        # Who drank each dose whose `attributed` row came before any `charged` row of it.
        for number, row, before in held:
            dose = row["dose"]
            if dose in answered:
                continue
            if dose not in self.info:
                if dose not in damaged:
                    damaged.add(dose)
                    gone = "" if not before else (
                        f" (line{'' if len(before) == 1 else 's'} "
                        f"{', '.join(map(str, before[-5:]))} before it cannot be read)")
                    said.append((dose, f"dose {dose}: line {number} says who drank it, and no "
                                       f"line that can be read says it was charged{gone}"))
                self.passed_over.add(id(row))
                continue
            if dose in from_intent and dose not in damaged:
                damaged.add(dose)
                said.append((dose, f"dose {dose}: line {number} says who drank it, and no line of "
                                   f"the log that can be read says it was charged"))
            self._attributed(dose, number, row, answered, said)
        for dose, words in said:
            if dose is None:
                self.skipped.append(words)
            elif dose not in self.info:
                self.skipped.append(words + UNCOUNTED)
            elif dose in from_intent:
                self.skipped.append(words + FROM_INTENT)
            else:
                self.skipped.append(words + COUNTED_LATER)

    def _attributed(self, dose: int, number: int, row: dict, answered: set[int],
                    said: list[tuple[int | None, str]]) -> None:
        """Who drank `dose`, from its `attributed` row on line `number`, its `charged` row read."""
        try:
            self.ledger.attributed(_welfare.Attribution(
                dose, row["earned_by"], row["received_by"], row["basis"],
                row["identity_source"], _actor_read(row["asserted_by"])))
        except (KeyError, TypeError, ValueError, _welfare.Exceeded):
            said.append((None, f"dose {dose}: line {number}, who drank it, cannot be read, so it "
                               f"is credited as if nobody had been seen"))
            self.passed_over.add(id(row))
            return
        answered.add(dose)
        self.rows.append(row)

    def _charged(self, dose: int, row: dict) -> None:
        earner = None if row["earned_by"] is None else (
            row["earned_by"], row["source"], _actor_read(row["asserted_by"]))
        drinker = row.get("drinker")
        if drinker is not None:
            drinker = (drinker["animal"], drinker["source"], _actor_read(drinker["by"]))
        ml, doses = row["ml"], row["doses"]
        # Its lab day, as its row says it; a row written before the plan's Task 15 says none.
        day = row.get("lab_day") or lab_day(row["at"])
        date.fromisoformat(day)
        self.ledger.charged(dose, row["earned_by"], ml, row["at"], doses=doses)
        if row.get("pump_raised") is True:
            # Never received water (the PI, 2026-12-11, asked in the UI: "Don't count it").
            self.ledger.pump_raised(dose)
            self.raised.add(dose)
            if row.get("uncertain") is True:
                self.uncertain.add(dose)
        self.commanded[day] = self.commanded.get(day, 0.0) + ml
        self.info[dose] = (ml, _dose_count(doses), day)
        self.owed[dose] = (earner, drinker)
        self.rows.append(row)


def _uncertain_ml(ledger: _welfare.Ledger, uncertain: set[int], animal: str, day: str) -> float:
    """**What `animal` may have drunk on lab day `day` of doses a stop left uncertain** (the design
    §5.5a), mL: those credited to it, a part of its `pump_raised_ml`, never of what it received."""
    total = 0.0
    for dose in uncertain:
        charge, drank = ledger._charges[dose], ledger._attributions.get(dose)
        if charge.day == day and drank is not None and drank.received_by == animal:
            total += charge.ml
    return total


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


@dataclass(frozen=True, slots=True)
class SettingForm:
    """**How the console shows a kiosk setting** (CLAUDE.md: every number is a console setting): its
    label, its unit, the least it may be and the step it moves by; and, for the kiosk page's open
    form (the plan's Task 18), the most it may be, whether it is a whole number, the scale its box
    shows it at (a box in MiB holds bytes), whether it may be left blank, what it is (`help`), and
    **the value above which the console warns, never refuses** (`warn_above`, `warn`; the PI's
    warnings over refusals, 2026-10-11)."""

    label: str
    unit: str
    minimum: float
    step: float
    maximum: float | None = None
    whole: bool = False
    scale: float = 1.0
    optional: bool = False
    help: str = ""
    warn_above: float | None = None
    warn: str = ""
    #: Whether it must lie above `minimum` rather than at or above it, as `Settings` holds a
    #: threshold and a finger's width (the Task 18 review, M13: the page refuses no value the
    #: kiosk takes).
    above: bool = False


#: **The pump retry wait above which the console warns** (the PI, 2026-12-10, asked in the UI: "Warn
#: above 15 min"): never a refusal; the animals could go that long without kiosk water after a pump
#: fault.
PUMP_RETRY_WARN_S = 900.0

#: **Each kiosk setting's form, as the console shows it** (`SettingForm`), in the open form's order.
#: `pump_retry_s`: ten minutes to start is the PI's (2026-12-10); its minimum, a minute, and its
#: step, a minute, are engineering defaults, unmeasured: a shorter wait would let a dead pump cost a
#: dose a minute. The other steps and labels are the page's (the plan's Task 18), engineering
#: defaults; each minimum is `Settings`' own rule.
SETTING_FORMS = {
    "threshold": SettingForm(
        label="Confirms at", unit="confidence", minimum=0.0, above=True, step=0.01, maximum=1.0,
        help="face ID's confidence at or above which an animal counts as at the kiosk; an "
             "engineering default, not measured"),
    "grace_s": SettingForm(
        label="Walk-away grace", unit="s", minimum=0.0, step=0.5,
        help="how long an animal may be out of view before its trial ends as left; an "
             "engineering default, not measured"),
    "manual_doses": SettingForm(
        label="Manual reward", unit="doses", minimum=1.0, step=1.0, whole=True,
        help="the doses one press of give reward gives, still capped by the animal's own reward "
             "limit; three to start, the PI's number"),
    "finger_mm": SettingForm(
        label="Finger width", unit="mm", minimum=0.0, above=True, step=0.5, optional=True,
        help="Its 15 mm start (touch.FINGER_MM) is a placeholder that no one measured: the lab "
             "should measure its animals' fingertip contact width on the panel and set it here. "
             "It feeds only the dot-under-finger warning (TSK-84), which a held dot no wider than "
             "this gives."),
    "pump_retry_s": SettingForm(
        label="Pump retry wait", unit="s", minimum=60.0, step=60.0,
        help="how long a pump that failed a dose keeps the kiosk paused before the next dose tries "
             "it again, though it may read clear sooner; ten minutes to start, the PI's number",
        warn_above=PUMP_RETRY_WARN_S,
        warn="above 15 min: after a pump fault the animals could go that long without kiosk "
             "water"),
    "frames": SettingForm(
        label="Unknown-face frames kept", unit="frames", minimum=0.0, step=10.0, whole=True,
        help="the most camera frames of unknown faces the session keeps; past it, unknown faces "
             "are logged without a frame"),
    "frame_bytes": SettingForm(
        label="Their size at most", unit="MiB", minimum=0.0, step=1.0, whole=True,
        scale=float(2**20),
        help="the most those frames may take on disk in the session"),
}


@dataclass(frozen=True, slots=True)
class Settings:
    """**A kiosk session's settings**, each a console setting at the start and each an engineering
    default, unmeasured (the plan's Call 8): the confirmation `threshold`, above 0 and at most 1;
    the walk-away grace, `grace_s` seconds, at least 0; the unknown-face frames kept, at most
    `frames` and `frame_bytes` in a session, whole numbers from 0; and the bridge's heartbeat,
    `heartbeat_s`, and its timeout, `heartbeat_timeout_s`, above 0 and the timeout not below the
    heartbeat nor past the 1 s after which the bridge turns its dose line off (wl-xarcade's
    interface note, §4; §5.4a). And the doses a manual reward's press gives,
    `manual_doses`, a whole number from 1: **three to start, the PI's number** (2026-12-06), not an
    engineering default. And **how wide a finger is on the panel**, `finger_mm`, above 0, which a
    lane's pre-flight warns a held dot no wider than (`preflight.finger`; the PI, 2026-12-07, the
    dot "larger than the finger"), or `None` where none was given: then `touch.FINGER_MM` is used
    (`finger_width_mm`), **a placeholder, not a measurement**, which the lab should measure (the
    kiosk plan's Task 13b). `None` is kept, not filled in, so a width staff sent -- 15 mm measured
    included -- is told from the placeholder (the Task 13b review's concern 3). And **how long a pump
    that failed a dose keeps the kiosk paused before the next dose tries it again**, `pump_retry_s`
    (the PI, 2026-12-10, asked in the UI: "Retry after a set time"), a pump that reads clear before
    then included (the PI, 2026-12-12: "Always wait the set time"): ten minutes to start, the PI's number, at least a minute (`SETTING_FORMS`). **Refuses what cannot
    be** (`ValueError`), the one rule the wire's kiosk block is held to too
    (`link._command_from`)."""

    threshold: float = 0.90
    grace_s: float = 2.0
    frames: int = 200
    frame_bytes: int = 64 * 2**20
    heartbeat_s: float = 0.25
    heartbeat_timeout_s: float = 1.0
    manual_doses: int = 3
    finger_mm: float | None = None
    pump_retry_s: float = _link.PUMP_RETRY_S

    def __post_init__(self) -> None:
        if not _number(self.threshold) or not 0.0 < self.threshold <= 1.0:
            raise ValueError(f"a kiosk's threshold is a confidence above 0 and at most 1, and "
                             f"{self.threshold!r} is not one")
        if not _number(self.grace_s) or self.grace_s < 0.0:
            raise ValueError(f"a kiosk's grace_s is seconds from 0, and {self.grace_s!r} is not")
        for name in ("frames", "frame_bytes"):
            if not _whole(getattr(self, name)):
                raise ValueError(f"a kiosk's {name} is a whole number from 0, and "
                                 f"{getattr(self, name)!r} is not one")
        for name in ("heartbeat_s", "heartbeat_timeout_s"):
            value = getattr(self, name)
            if not _number(value) or value <= 0.0:
                raise ValueError(f"a kiosk's {name} is seconds above 0, and {value!r} is not")
        if not self.heartbeat_s < self.heartbeat_timeout_s <= _bridge.HEARTBEAT_TIMEOUT_S:
            raise ValueError(f"a kiosk's heartbeat_timeout_s ({self.heartbeat_timeout_s!r}) is "
                             f"above its heartbeat_s ({self.heartbeat_s!r}) and at most the "
                             f"{_bridge.HEARTBEAT_TIMEOUT_S:g} s after which the bridge turns its "
                             f"dose line off")
        if not _whole(self.manual_doses) or self.manual_doses < 1:
            raise ValueError(f"a kiosk's manual_doses is a whole number of doses from 1, and "
                             f"{self.manual_doses!r} is not one")
        if self.finger_mm is not None and (not _number(self.finger_mm) or self.finger_mm <= 0.0):
            raise ValueError(f"a kiosk's finger_mm is a width in mm above 0, and "
                             f"{self.finger_mm!r} is not one")
        retry = SETTING_FORMS["pump_retry_s"]
        if not _number(self.pump_retry_s) or self.pump_retry_s < retry.minimum:
            raise ValueError(f"a kiosk's pump_retry_s is seconds from {retry.minimum:g}, and "
                             f"{self.pump_retry_s!r} is not")

    @property
    def finger_width_mm(self) -> float:
        """The finger width the kiosk judges by: `finger_mm` as given, or the placeholder,
        `touch.FINGER_MM`, where none was."""
        return _touch.FINGER_MM if self.finger_mm is None else self.finger_mm


@dataclass(frozen=True, slots=True)
class DoseCalibration:
    """**The pump's calibration record, as a kiosk takes it** (the design §5.4a; the PI's item 12):
    a dose is `revolutions_per_dose` revolutions of wl-juicer's pump (its DIP setting, 1 to 4), each
    `ul_per_revolution` uL, measured gravimetrically for one `fluid` and one `tube_batch`
    (wl-juicer §9: "run 100 doses into a tared vessel, weigh, divide"), on `measured_on` (an ISO
    date) by `measured_by`. **The smallest record that converts a dose**, defined here (the plan's
    Task 11) until the real one reaches the session snapshot from wl-juicer's calibration (XC-642).
    **Refuses what cannot be** (`ValueError`, naming the field)."""

    revolutions_per_dose: int
    ul_per_revolution: float
    fluid: str
    tube_batch: str
    measured_on: str
    measured_by: str

    def __post_init__(self) -> None:
        low, high = REVOLUTIONS
        if not _whole(self.revolutions_per_dose) or not low <= self.revolutions_per_dose <= high:
            raise ValueError(f"a dose calibration's revolutions_per_dose is a whole number from "
                             f"{low} to {high} (wl-juicer's), not {self.revolutions_per_dose!r}")
        if not _number(self.ul_per_revolution) or self.ul_per_revolution <= 0.0:
            raise ValueError(f"a dose calibration's ul_per_revolution is a volume above 0, not "
                             f"{self.ul_per_revolution!r}")
        for name in ("fluid", "tube_batch", "measured_by"):
            value = getattr(self, name)
            if not (isinstance(value, str) and value.strip()):
                raise ValueError(f"a dose calibration's {name} is named, not {value!r}")
        try:
            date.fromisoformat(self.measured_on)
        except (TypeError, ValueError):
            raise ValueError(f"a dose calibration's measured_on is an ISO date, not "
                             f"{self.measured_on!r}") from None

    @property
    def ml_per_dose(self) -> float:
        """One dose's volume in mL: revolutions per dose times uL per revolution."""
        return self.revolutions_per_dose * self.ul_per_revolution / 1000.0


def read_dose_calibration(path: Path) -> DoseCalibration:
    """**A dose calibration record from `path`**: one JSON object holding exactly
    `CALIBRATION_FIELDS`. `ValueError` saying why for anything else -- not JSON, a field missing,
    unknown or not what it must be -- and `OSError` for a file that cannot be read."""
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as broken:
        raise ValueError(f"{path} is not JSON ({broken})") from None
    if not isinstance(record, dict):
        raise ValueError(f"{path} is not one JSON object of {', '.join(CALIBRATION_FIELDS)}")
    missing = [name for name in CALIBRATION_FIELDS if name not in record]
    unknown = sorted(set(record) - set(CALIBRATION_FIELDS))
    if missing or unknown:
        raise ValueError(f"{path} is a dose calibration of exactly "
                         f"{', '.join(CALIBRATION_FIELDS)}; "
                         + "; ".join(([f"missing {', '.join(missing)}"] if missing else [])
                                     + ([f"unknown {', '.join(unknown)}"] if unknown else [])))
    return DoseCalibration(**{name: record[name] for name in CALIBRATION_FIELDS})


@dataclass(frozen=True, slots=True)
class Binding:
    """**Whose trial this is** (the design §5.3; the plan's Task 10): the one `animal` confirmed at
    the boundary the trial started at, by `source` -- `"camera"`, or `"staff_asserted"` (D17; the
    PI's welfare approval of 2026-12-06, item 10) with `by`, who asserted it, and only then. A trial
    is bound once, as it starts, and its reward is charged to that lane alone (`Kiosk.charge`)."""

    animal: str
    source: str
    by: Actor | None

    def __post_init__(self) -> None:
        if not (isinstance(self.animal, str) and is_id(self.animal)):
            raise ValueError(f"a trial is bound to an animal by its ID, not {self.animal!r}")
        if self.source not in _identity.SOURCES:
            raise ValueError(f"a binding's source is one of {_identity.SOURCES}, not "
                             f"{self.source!r}")
        if (self.source == "staff_asserted") != (self.by is not None):
            raise ValueError("a staff-asserted binding names who asserted it, and only it names "
                             "anyone")


def bind(reading: _identity.Reading, kiosk: "Kiosk") -> Binding | None:
    """**The binding of a trial starting now, or `None` and no trial** (the design §5.3; the PI's
    welfare approval of 2026-12-06, items 10 and 11): exactly one animal confirmed by `reading` --
    the camera's at the kiosk's threshold, or a staff assertion (`identity.confirmed`) -- that may
    work in the kiosk's group (enrolled, and on its roster when the roster names anyone;
    `identity.Group.may_work`), with a lane that is running. Nobody, an unknown face, several faces,
    a confidence below the threshold, an animal outside the group or its roster, and an animal with
    no lane or a lane paused or stopped bind nothing.

    Welfare-critical (`docs/design/architecture.md`): no reward without exactly one bound animal."""
    animal = _identity.confirmed(reading, kiosk.settings.threshold)
    if animal is None or not kiosk.group.may_work(animal):
        return None
    lane = kiosk.lanes.get(animal)
    if lane is None or lane.state != RUNNING:
        return None
    return Binding(animal, reading.source, reading.by)


class Watch:
    """**Who is at the kiosk during a trial** (the design §5.3; the plan's Call 3): a lane's
    `taskd.Session.each_frame_also`, asked once each frame of the lane's trials, which ends the
    trial bound to `binding` by raising one of `ended`'s prebuilt `run.Interrupted`:

    - **another animal confirmed** (the camera's at the threshold, or a staff assertion):
      `ANIMAL_CHANGED`, unpaid and counted for neither (who it was is kept in `to`);
    - **nobody in view for longer than the grace** (`settings.grace_s`, counted in frames at
      `frame_period` seconds, as the trial loop counts its own graces): `LEFT`. **A finger down on
      the panel during the grace keeps the trial** (the design's call: the grace exists so that a
      brief loss of the face changes nothing): the grace starts again from the frame the finger
      lifts, and the touch is the trial's, judged by its guards;
    - **unsure** -- a confidence below the threshold, an unknown face, several faces: ignored, the
      trial runs on for the bound animal; someone is in view, so the grace starts again.

    **And first, given the kiosk's `faults`** (`_Faults`; the plan's Task 16, the design §5.6: "a
    running trial ends without reward and is recorded as `fault`"): any source of `FAULT_SOURCES`
    faulted -- identity refusing, the camera or the touch panel stopped, a pump fault, the reservoir
    empty -- ends the trial `FAULT`, unpaid, on that frame, before it is drawn or a guard judged,
    and is marked `seen` for the boundary after, which writes its `fault` row and pauses the kiosk.

    With no binding (`arm(None)`) it does nothing. `also`, a per-frame hook the lane's session was
    built with, is called after it. **Hot path**: reads a few references and compares; builds
    nothing, and ends a trial with an exception built once, at the kiosk's open."""

    __slots__ = ("binding", "identity", "panel", "threshold", "grace", "changed", "left", "also",
                 "gone", "to", "faults", "faulted")

    def __init__(self, binding: Binding | None, identity: _identity.Identity, panel,
                 settings: Settings, ended: Mapping[Outcome, Interrupted], *,
                 frame_period: float, also: Callable[[int], None] | None = None,
                 faults: "_Faults | None" = None) -> None:
        self.binding = binding
        self.identity = identity
        self.panel = panel
        self.threshold = settings.threshold
        #: The grace in frames, as `run`'s blink and tracker-loss graces are.
        self.grace = settings.grace_s / frame_period
        self.changed = ended[Outcome.ANIMAL_CHANGED]
        self.left = ended[Outcome.LEFT]
        self.also = also
        #: The kiosk's faults, read each frame, and the end a fault gives a trial; `None` for none.
        self.faults = faults
        self.faulted = ended.get(Outcome.FAULT)
        if faults is not None and self.faulted is None:
            raise ValueError("a watch that reads the kiosk's faults ends a trial `fault`, and was "
                             "given no prebuilt end for it")
        #: The frame of this trial nobody has been in view since (no finger down), or 0.
        self.gone = 0
        #: The animal whose confirmation ended the trial `animal_changed`, or `None`.
        self.to: str | None = None

    def arm(self, binding: Binding | None) -> None:
        """Watch a trial bound to `binding` (between trials), or none."""
        self.binding = binding
        self.gone = 0
        self.to = None

    def __call__(self, frame: int) -> None:
        binding = self.binding
        if binding is not None:
            faults = self.faults
            if faults is None:
                reading = self.identity.latest()
            else:
                found = faults.first()
                if found >= 0:
                    faults.seen[found] = True
                    raise self.faulted
                try:
                    reading = self.identity.latest()
                except Exception as refused:  # noqa: BLE001 -- identity's fault, ended below
                    faults.causes[0] = refused.with_traceback(None)
                    faults.seen[0] = True
                    reading = None
                if reading is None:
                    raise self.faulted
            seen = reading.seen
            if seen == "nobody":
                touch = self.panel.latest()
                if touch is not None and touch.down:
                    self.gone = 0
                elif self.gone == 0:
                    self.gone = frame
                elif frame - self.gone >= self.grace:
                    raise self.left
            else:
                self.gone = 0
                if seen == "confirmed":
                    animal = _identity.confirmed(reading, self.threshold)
                    if animal is not None and animal != binding.animal:
                        self.to = animal
                        raise self.changed
        also = self.also
        if also is not None:
            also(frame)


@dataclass(slots=True)
class Lane:
    """**One animal's lane** (the module docstring): its `session`, a `taskd.Session` in lane form,
    and its run's generator, `trials`, parked at a boundary (`Session.trials`); its `state`,
    `RUNNING`, `PAUSED` or `STOPPED` (the plan's Task 9); the trials it has run (`count`), the
    kiosk's number of its last (`last_index`), when it was last confirmed (`last_seen`), and when the
    break it is on began (`break_began`), each `None` until there is one; how many restarts that break
    holds (`restarts`), the gap row its next trial owes counting them (the plan's Task 12); **what
    the break is measured from** (the plan's Task 14, `Kiosk._gap`): the kiosk's idle seconds, its
    trials by animal and its faults as the break began (`idle_base`, `ran_base`, `faults_base`), the
    lane's own pauses in it (`pauses`), and, after a restart, the other animals' trials between its
    last trial and the restart, from their records (`before_restart`); the index of the boundary
    its run is parked at, the trial its next pass would run (`boundary`); the assignment it runs
    under, as its `config.json` records it (`assigned`, `assignment.recorded`'s map); its
    `watch`, its session's per-frame hook (`Watch`; the plan's Task 10); and its task's trial
    `structures`, with the most one of its trials can pay (`pays`; `Kiosk._room`). **`count` takes no trial
    ended `animal_changed`**, which counts for neither animal (the design §5.3)."""

    animal: str
    session: Session
    trials: Generator
    state: str = RUNNING
    count: int = 0
    last_index: int | None = None
    last_seen: float | None = None
    break_began: float | None = None
    restarts: int = 0
    boundary: int = 0
    assigned: dict | None = None
    watch: Watch | None = None
    idle_base: float = 0.0
    ran_base: dict = dataclasses.field(default_factory=dict)
    faults_base: int = 0
    pauses: list = dataclasses.field(default_factory=list)
    before_restart: dict = dataclasses.field(default_factory=dict)
    structures: tuple = ()
    #: The lane's rewards in doses as they were last read, and the most doses one trial can pay
    #: under them (`Kiosk._pays`).
    pays: tuple | None = None
    #: Its task's reward declaration (`task.rewards_of`), which its trial tables are built from
    #: (`Kiosk._pays`); `None` until its run starts.
    rewards: Rewards | None = None
    #: Its task's token declaration (`task.Tokens`), whose exchange size the room count reads
    #: (`Kiosk._pays`); `None` for a task declaring none, and until its run starts.
    tokens: Tokens | None = None


@dataclass(frozen=True, slots=True)
class LaneParts:
    """**What a kiosk opens its lanes with, its service's** (`service.Service`, `Kiosk.lanes_from`):
    `tasks`, the folder an assignment's task is named in; `session(kiosk, animal, bounds,
    bounds_path, assigned)`, the lane's `taskd.Session`, built and not opened, `assigned` the
    assignment as its `config.json` holds it (`assignment.recorded`); `preflight(session, task,
    values, plan, start_block, resumed=False)`, the pre-flight taken now and the run's warnings not
    yet accepted, as a console's start takes them, `resumed` for a lane a restart left;
    `warn(sentence)`, the feed a warning goes to; `seed()`, a run's seed; and `manual_code`, the code
    the service's allocation gives `MANUAL_REWARD`, which a manual press strobes (XC-644), or `None`
    when it gives none."""

    tasks: Path
    session: Callable[..., Session]
    preflight: Callable[..., tuple]
    warn: Callable[[str], None]
    seed: Callable[[], int]
    manual_code: int | None


class Inbox:
    """**A lane's link** (`taskd.Session.link`), drained at its boundaries. Nothing the kiosk routes
    waits here: `Kiosk.route` hands a lane's commands to its session at the boundary it is parked at
    (the plan's Task 9), since one drained at its next pass would be staged after that pass applies
    what is staged, and so apply a trial late. It keeps only the last frame its session published
    (`latest`), since the page is the kiosk's, never waits, and has no marks, no gaze and no refusals
    of its own."""

    refused: tuple = ()
    refused_dropped: int = 0
    gaze_endpoint = None

    def __init__(self) -> None:
        self._queued: list = []
        self.latest = None

    def queue(self, command) -> None:
        self._queued.append(command)

    def publish(self, telemetry) -> None:
        self.latest = telemetry

    def publish_gaze(self, packet: bytearray) -> None:
        # A lane has no gaze, so it never sends one (the calibration plan's Call 11).
        return None

    def drain(self) -> list:
        taken, self._queued = self._queued, []
        return taken

    def mark_signal(self) -> int:
        return 0

    def idle(self, timeout: float) -> int:
        return 0

    def gaze_into(self, buffer: bytearray) -> int:
        return 0


class _Charged:
    """**A lane's trial effects** (`run.Effects`, its `Session.rig`): its marks strobed on the
    kiosk's card, and its reward the kiosk's to charge (`Kiosk.charge`), with the binding of the
    trial in flight when that trial is this lane's, and none otherwise -- so a reward reaches no
    `Welfare` but through the one lane its trial is bound to (the PI's welfare approval of
    2026-12-06, item 11)."""

    def __init__(self, kiosk: "Kiosk", animal: str, card) -> None:
        self.kiosk = kiosk
        self.animal = animal
        self.card = card
        #: What this trial paid, `(entry, at)` per reward charged, as `welfare.Rig.paid`: cleared
        #: by the lane's session as each trial starts.
        self.paid: list = []
        #: **The lane's run's token bank** (`tokens.Bank`), as `welfare.Rig.bank`: its own animal's
        #: (the token design's §16), set by the lane's session as a run of a task declaring tokens
        #: starts, `None` otherwise.
        self.bank = None

    def mark(self, code: int) -> None:
        self.card.emit(code)

    def token(self, count: int, frame: int, name: str | None = None) -> None:
        """**A `Token`'s count, to the lane's own bank** (the token design's §16; the reward
        structure plan's Task 15, the controller's ruling F20), as `welfare.Rig.token`, its row's
        reason `action:<name>`: no fluid, no charge. With no bank open it is refused, never
        dropped."""
        if self.bank is None:
            raise RuntimeError(f"a task commanded {count} tokens on frame {frame} in {self.animal}'s "
                               f"lane, and no run's token bank is open to keep them; nothing was "
                               f"kept")
        self.bank.change(count, frame, TOKEN_ACTION if name is None else f"{TOKEN_ACTION}:{name}")

    def exchange_waits(self, entry) -> "str | None":
        """**Why the pump cannot pour exchange `entry` now**, or `None` (the final review's I-7): its
        queue has room for fewer doses than the entry (`bridge.Pump.room`; wl-juicer's queue holds
        15 and drops what is past them), the trial's own reward still in it. A pump that says
        nothing of its room has it, as `Kiosk._room` reads it."""
        room = getattr(self.kiosk.pump, "room", None)
        if room is None or entry.doses is None:
            return None
        free = room()
        if free >= entry.doses:
            return None
        return (f"the pump's queue has room for {free} doses, and the exchange is {entry.doses}, so "
                f"it waits for the pour")

    def exchange(self, balance: int):
        """**A token exchange at `balance`, charged as a reward** (the token design's §6 and §16,
        item T1; the reward structure plan's Task 16, the controller's ruling F20): the lane table's
        exchange entry for it (`sizes.Exchanged`), through `Kiosk.charge` and its binding rule,
        exactly as `reward` charges a size, and kept in `paid`. Returns the entry paid."""
        self.reward(_sizes.Exchanged(balance))
        return self.paid[-1][0]

    def reward(self, ref: str) -> None:
        kiosk = self.kiosk
        bound = kiosk.bound
        binding = bound if bound is not None and bound.animal == self.animal else None
        before = kiosk._issued_doses
        # The wall as the charge is asked (`Kiosk.charge` reads the same wall next), the instant a
        # dose its trial did not see given is kept with, since its `Welfare` keeps none then. Read a
        # moment before the ledger's own, so within that moment of midnight its row's lab day could
        # be the day before the ledger's (the Task 15 re-review, N2): negligible, and a restart
        # realigns.
        kiosk._asked_at = kiosk.wall()
        try:
            ml = kiosk.charge(binding, ref)
        except Exception as fault:
            dose = kiosk._issued_doses
            if dose == before or dose not in kiosk.ledger.pending():
                raise
            # **A dose the ledger charged is kept whatever the pump did** (the Task 15 review, I1):
            # `Welfare.deliver_doses` charges before the pump runs, so a pump that raises leaves the
            # dose charged, and its `charged` row is written at the trial's end as any other's --
            # never a dose the ledger counts and the record holds no volume for.
            #
            # **And a pump that fails giving a charged dose is a pump fault, and pauses the whole
            # kiosk** (the plan's Task 16; the design §5.6), never the end of this lane's run: the
            # pump is every lane's, so stopping the one lane whose trial met it would stop each
            # animal's water in turn, for the session. Charged, so it got past every refusal of
            # `charge` -- the pump is what raised. Kept for the boundary (`_Faults.pump_raised`),
            # which writes its `fault` row; the trial ends `fault` at its next frame (`Watch`) unless
            # it ended on this one. A stop of the process that cuts the charge short is kept at the
            # trial's end (`Kiosk._settle`).
            #
            # **And it is on its trial's line** (the reward structure's §13; its plan's Task 9): the
            # line's `fluid_ml` counts it, so its `rewards` holds the entry it was charged, with the
            # instant the charge was asked, the lane's `Welfare` keeping none for a pump that raised.
            self.paid.append((kiosk.lanes[self.animal].session.table.entry(ref), kiosk._asked_at))
            kiosk._keep_charged(fault)
            return
        # **The dose, kept for the session log** (`Kiosk._charged`; the plan's Task 12), once
        # charged and given, so a restart before its drinker is known credits it to its earner: in a
        # slot made before the trial (`_Charges`), this being a frame, and written at the trial's
        # end (`Kiosk.turn`; the PI, 2026-12-07, asked in the UI). **Its instant is the charge's**,
        # the wall its lane's `Welfare` read before the pump ran and kept once it returned
        # (`last_delivery_wall_at`), so its row's lab day is the ledger's whatever the pump took
        # (the plan's Task 15; Call 7: a dose belongs to the day it was charged).
        dose = kiosk._issued_doses
        kiosk._given.append(dose)
        session = kiosk.lanes[binding.animal].session
        held = session.welfare
        # **The entry the charge paid, from the lane's trial table** (the PI's item 5): its doses
        # for the row, and kept in this trial's `paid`, as a rig's `Rig.reward` keeps it.
        entry = session.table.entry(ref)
        self.paid.append((entry, held.last_delivery_wall_at))
        kiosk._charges.keep(dose, binding, entry.doses, ml,
                            held.last_delivery_wall_at, kiosk._owed.get(dose, _NO_OWED)[1])


#: A dose `Kiosk._owed` no longer holds: no earner, no drinker bound.
_NO_OWED = (None, None)


def _dose_count(value: Any) -> Any:
    """**A count of doses as the records write it: a whole number as an `int`** (the Task 19
    review, I1). A reward the console set arrives as a float (`link._setting` gives `float(value)`),
    and its lane's ceiling keeps it so, here and after a restart, which reads the recorded value
    back; the listing types `doses` as an integer, and wl.works files it so. Anything else is
    written as it came, for the reader to refuse."""
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return value

#: **The `charged` rows one trial keeps before its end** (`_Charges`), made with the kiosk; a trial
#: paying more than this keeps the rest too, its slot made in the frame. An engineering default,
#: unmeasured: a trial pays once, or a few times at most.
CHARGE_SLOTS = 8


def _dose_fields(dose: int, earner: tuple | None, doses: Any, ml: float, at: float,
                 drinker: tuple | None) -> dict:
    """**A dose as charged, as its rows hold it**: who earned it, `(animal, source, by)`, or nobody
    for a manual reward; its count written whole (`_dose_count`) and its mL; its lab day; and the
    drinker a staff assertion had named, if one did. The session log's `charged` row and the line
    written before the dose is given (`_intent`) are both made here."""
    return {
        "dose": dose, "earned_by": None if earner is None else earner[0],
        "source": None if earner is None else earner[1],
        "asserted_by": None if earner is None or earner[2] is None else _actor_map(earner[2]),
        "doses": _dose_count(doses), "ml": ml, "lab_day": lab_day(at),
        "drinker": None if drinker is None else {
            "animal": drinker[0], "source": drinker[1],
            "by": None if drinker[2] is None else _actor_map(drinker[2])}}


def _intent(handed: "_dosing.Handed") -> dict:
    """**A dose's line in `dose_intents.jsonl`** (`dosing.Recorded`; the design §5.5a), made on its
    thread from what the frame handed over alone: the dose's fields, its instant, the trial it was
    earned in, and, for a press, the fields of its `manual_reward` row."""
    fields = _dose_fields(handed.dose, handed.earner, handed.doses, handed.ml, handed.at,
                          handed.drinker)
    if handed.press is not None:
        fields["press"] = handed.press
    return {"kind": "dose", "at": handed.at, "at_local": _local(handed.at), **fields,
            "trial_number": handed.trial}


class _Charges:
    """**A trial's `charged` rows, kept until its end** (the Task 12 review, I2; the PI, 2026-12-07,
    asked in the UI: write them at the end of each trial, at its boundary). The session log is a
    file, and a trial's frames write none (the hot-path rule), so each dose given in a frame fills a
    slot made before the trial (`keep`), and the trial's boundary writes them in order (`flush`). A
    crash inside a trial loses these rows and no dose: each was on the disk before it was given
    (`dosing.Recorded`), and the restart writes its row. A write that fails keeps the rows not yet
    written for the next boundary."""

    __slots__ = ("slots", "count", "written", "last")

    def __init__(self, size: int = CHARGE_SLOTS) -> None:
        self.slots: list[list] = [[0, None, 0, 0.0, 0.0, None] for _ in range(size)]
        self.count = 0
        self.written = 0
        #: The last dose written, a restart's among them.
        self.last = 0

    def holds(self, dose: int) -> bool:
        """Whether dose `dose` has its row, kept or written: doses are kept in their numbers' order."""
        return dose <= (self.slots[self.count - 1][0] if self.count else self.last)

    def keep(self, dose: int, binding: "Binding | None", doses: float, ml: float, at: float,
             drinker: tuple | None) -> None:
        """Dose `dose`, kept in the next slot: its earner's binding, doses, mL, instant and the
        drinker a staff assertion bound at its charge."""
        if self.count == len(self.slots):
            self.slots.append([0, None, 0, 0.0, 0.0, None])
        slot = self.slots[self.count]
        slot[0], slot[1], slot[2], slot[3], slot[4], slot[5] = dose, binding, doses, ml, at, drinker
        self.count += 1

    def flush(self, kiosk: "Kiosk") -> None:
        """Every row kept, written in order (`Kiosk._charged`), at a boundary; a write that raises
        leaves those after it kept, and the next `flush` goes on from there. First those of the
        doses
        a restart found recorded and never filed (`Kiosk._restore_water`)."""
        found = kiosk._found
        while found:
            kiosk.log.row("charged", found[0]["at"], **{
                name: value for name, value in found[0].items()
                if name not in ("kind", "at", "at_local")})
            found.pop(0)
        while self.written < self.count:
            slot = self.slots[self.written]
            kiosk._charged(slot[0], slot[1], slot[2], slot[3], slot[4], slot[5])
            self.last = slot[0]
            self.written += 1
            # Only now: a row a stop has written twice is the same row both times.
            slot[1] = slot[5] = None
        self.count = self.written = 0


class _LaneFiles:
    """**A kiosk lane's record, kept whole through a write its disk refuses** (the kiosk plan's Task
    15b; the PI, 2026-12-09, asked in the UI: "Keep going, rebuild later"): the keeper of one
    animal's files under `<sid>/<animal>/xcon/` (`record.LANE_FILES`), its lane's
    `record.SessionRecord.keeper` and its welfare notes' (`taskd.Session.keeper`).

    **Every row is handed to it** (`row`) and written; **a file that refuses one** -- the disk full,
    the folder's permissions -- **never stops the lane**: the row, and every later row of that file,
    is kept here in order (`owed`) and carried on the kiosk's session log as a `lane_row` row
    (`Kiosk._carried`), so the animal goes on working and drinking and nothing of its record is lost.
    The file gets its rows back, in order, each once, at the first boundary it takes them
    (`Kiosk._catch_up`), or at a restart, rebuilt from the session log before the lane is
    (`Kiosk._mend_lane`). A failed write of the session log itself still stops trials. At a boundary
    only, never in a trial's frames: a row is written as its trial ends."""

    __slots__ = ("kiosk", "animal", "directory", "owed")

    def __init__(self, kiosk: "Kiosk", animal: str, directory: Path) -> None:
        self.kiosk, self.animal, self.directory = kiosk, animal, directory
        #: **The rows each file has not taken**, by file, in order: the first it refused and every
        #: later one of it, each as its file holds it (`record.line_of`); a whole file's last alone.
        self.owed: dict[str, list[str]] = {}

    def row(self, name: str, line: str, write: Callable[[str, str], None]) -> None:
        """Row `line` of file `name`: written by `write`, unless that file owes rows already, which go
        first; or, the write refused, kept and carried on the session log, said once."""
        owed = self.owed.get(name)
        if owed is None:
            try:
                write(name, line)
                return
            except OSError as refused:
                owed = self.owed[name] = []
                self.kiosk._lane_file_refused(self.animal, name, refused)
        if name in WHOLE:
            owed[:] = [line]
        else:
            owed.append(line)
        self.kiosk._carried(self.animal, name, line)


class _Faults:
    """**What pauses the kiosk, read from its own apparatus** (the design §5.6; the plan's Task 16):
    `check(index)`, whether source `FAULT_SOURCES[index]` is faulted now, what it said or raised
    kept in `causes`; `first()`, the first faulted, or -1. Read by the boundary (`Kiosk._sense`),
    which writes the rows and pauses; and in every frame of a trial by its watch
    (`Watch`), which ends the trial `fault` on the first it finds and marks it `seen`, so the
    boundary after says it even if it has cleared by then.

    - **identity**: its `alive()` or its reading (`latest()`) raising -- `identity.Absent`, a stream
      gone -- latched while either does (the Task 16 review, I1);
    - **the camera**: `identity.alive()` false (a stopped camera holds its last reading);
    - **the touch panel**: its `alive()` false or raising;
    - **the pump**: **a pump that raised giving a dose** (`pump_raised`, kept by `_Charged.reward`,
      `Kiosk.manual_reward` and `Kiosk._settle`) **is latched until the console's wait is over**
      (`Settings.pump_retry_s`, ten minutes to start; `Kiosk._pump_retry_at`), when trials resume and
      the next dose tests it: one dose the pump failed, charged and recorded, for each wait, never a
      burst (the PI, 2026-12-10, asked in the UI: "Retry after a set time"), **whether or not the
      pump has a reading that says it is clear** (the PI, 2026-12-12: "Always wait the set time"). And
      a pump with a `fault()` reading -- a reading, or `None` when clear; the bridge's, from its
      witness line -- is faulted while that says so, wait or no wait;
    - **the reservoir**: `Kiosk.reservoir.empty()` true or raising, for a kiosk given a reading of it
      (`service.Service`'s `reservoir`); none is read until one is;
    - **the USB bridge**: `Kiosk.bridge.fault()` saying why (`bridge.Port`; the plan's Task 21), for a
      kiosk that runs on one: a frame it refused or never answered, a dose among them, a write its
      port did not take, its port gone, or its heartbeats lost.

    **Each source's reading is called in every frame of a trial** (the Task 16 review, M7): a pump's
    `fault()`, a reservoir's `empty()`, the bridge's `fault()`, and identity's and the panel's
    `alive()` must answer from state already held -- no I/O, no wait, nothing built -- as
    `identity.Identity`, the panel's readers and the bridge's port do; the reservoir's reader (XC-389)
    is held to it.

    **Hot path**: a clear read calls each source's method and builds nothing; a faulted one keeps a
    reference to what the source said or raised, for the boundary -- an exception with its traceback
    let go, so one a source raises again and again (built once) never grows a chain of frames."""

    __slots__ = ("kiosk", "reads_pump", "causes", "seen", "pump_raised")

    def __init__(self, kiosk: "Kiosk") -> None:
        self.kiosk = kiosk
        #: Whether the kiosk's pump says when it is faulted (`fault()`), asked once.
        self.reads_pump = callable(getattr(kiosk.pump, "fault", None))
        #: What each source said or raised as it was last found faulted, or `None`.
        self.causes: list = [None] * len(FAULT_SOURCES)
        #: Each source found faulted in a trial's frames since the last boundary.
        self.seen: list[bool] = [False] * len(FAULT_SOURCES)
        #: What the pump raised giving a dose since the last boundary, or `None`.
        self.pump_raised: BaseException | None = None

    def check(self, index: int) -> bool:
        """Whether source `FAULT_SOURCES[index]` is faulted now, what it said kept in `causes`."""
        kiosk = self.kiosk
        causes = self.causes
        if index == 0:
            identity = kiosk.identity
            try:
                identity.alive()
                identity.latest()
            except Exception as refused:  # noqa: BLE001 -- identity's fault, said at the boundary
                causes[0] = refused.with_traceback(None)
                return True
            return False
        if index == 1:
            try:
                alive = kiosk.identity.alive()
            except Exception:  # noqa: BLE001 -- identity's, read as such (index 0)
                return False
            if alive:
                return False
            causes[1] = None
            return True
        if index == 2:
            try:
                alive = kiosk.panel.alive()
            except Exception as refused:  # noqa: BLE001 -- the panel's fault
                causes[2] = refused.with_traceback(None)
                return True
            if alive:
                return False
            causes[2] = None
            return True
        if index == 3:
            raised = self.pump_raised
            if raised is None and kiosk.pump is not None:
                # A dose handed over in this trial and known not to be given (`dosing.Recorded`).
                raised = kiosk.pump.failed
            if raised is not None:
                causes[3] = raised
                return True
            if self.reads_pump:
                try:
                    reading = kiosk.pump.fault()
                except Exception as refused:  # noqa: BLE001 -- the pump's fault
                    causes[3] = refused.with_traceback(None)
                    return True
                if reading is not None:
                    causes[3] = reading
                    return True
            # **Latched until the console's wait is over** (the PI, 2026-12-10: "Retry after a set
            # time"), a pump that reads clear included (the PI, 2026-12-12: "Always wait the set
            # time").
            retry = kiosk._pump_retry_at
            return retry is not None and kiosk.wall() < retry
        if index == 5:
            port = kiosk.bridge
            if port is None:
                return False
            why = port.fault()
            if why is None:
                return False
            causes[5] = why
            return True
        reservoir = kiosk.reservoir
        if reservoir is None:
            return False
        try:
            empty = reservoir.empty()
        except Exception as refused:  # noqa: BLE001 -- the reservoir's reading's fault
            causes[4] = refused.with_traceback(None)
            return True
        if not empty:
            return False
        causes[4] = None
        return True

    def first(self) -> int:
        """The index of the first source faulted now, or -1."""
        index = 0
        count = len(self.causes)
        while index < count:
            if self.check(index):
                return index
            index += 1
        return -1


class _Wall:
    """The kiosk's one wall as a lane's anchored clock (`taskd.Session.anchored`)."""

    def __init__(self, wall: Callable[[], float]) -> None:
        self.now = wall


class _NoLane(Exception):
    """Why an animal gets no lane, in a sentence."""


#: **How often the kiosk page's camera image is taken**, in seconds of the wall (the kiosk plan's
#: Task 18: "a low rate, outside the trial loop"): at most one `Identity.frame()` a period, at a
#: housekeeping pass, never in a trial's frames. Housekeeping, not a measurement.
IMAGE_EVERY_S = 2.0
#: **How often the kiosk page is rebuilt with nothing new in the session log**, in seconds of the
#: wall: a row written rebuilds it at the next pass (`Kiosk.frame`). Housekeeping, not a measurement.
PAGE_EVERY_S = 1.0
#: **How often the assignments and accepted warnings the page shows are read again** with no row
#: that changes them, in seconds of the wall. Housekeeping, not a measurement.
FILES_EVERY_S = 5.0
#: **The rows of the session log that change what the assignments and warnings say**.
_FILE_ROWS = ("lane_opened", "assignment_edit", "opened", "restarted")
#: **The rows the page's recent list shows** (`_event_words`).
_RECENT_ROWS = frozenset({
    "opened", "calibration", "seen", "unknown_face", "swap", "lane_opened", "lane_refused",
    "lane_paused", "lane_resumed", "lane_stopped", "assignment_edit", "fault", "fault_cleared",
    "restarted", "lab_day", "assertion", "manual_reward", "mended", "restart_acknowledged",
})


class _LogMemory:
    """**What the kiosk page reads of its session log** (the plan's Task 18), fed each row as it is
    written (`SessionLog.row`) and, at a restart, each row the log held (`Kiosk.resume`): bounded
    lists of the newest rows the page lists (`link.KIOSK_LIST_LIMIT` each), and counts by kind. A
    housekeeping pass's work, never a trial's: a row is written at a boundary."""

    __slots__ = ("written", "counts", "opened", "recent", "faces", "unattributed", "shared",
                 "last_seen", "seen_since", "said", "several", "asserted", "frames", "frame_bytes",
                 "files_at", "behind", "here", "broken", "restarted_at", "pauses", "last_pause",
                 "last_resumed_at")

    def __init__(self) -> None:
        limit = _link.KIOSK_LIST_LIMIT
        #: Every row taken, and each kind's.
        self.written = 0
        self.counts: Counter = Counter()
        #: The session's `opened` row, once taken.
        self.opened: dict | None = None
        self.recent: deque = deque(maxlen=limit)
        self.faces: deque = deque(maxlen=limit)
        self.unattributed: deque = deque(maxlen=limit)
        self.shared: deque = deque(maxlen=limit)
        #: **When each animal was last seen** (the Task 18 review, I5): the instant of the `seen` row
        #: that ended its confirmation -- what was seen changed from it -- or, while it is still the
        #: one confirmed, the row that confirmed it (the page says it is at the kiosk now). `here`,
        #: the animal the last `seen` row confirmed. And when what is seen now began.
        self.last_seen: dict[str, float] = {}
        self.here: str | None = None
        self.seen_since: float | None = None
        #: Each lane's last pause, resume or stop, by animal: `(kind, by in words, at, why)`.
        self.said: dict[str, tuple] = {}
        self.several = 0
        self.asserted = 0
        self.frames = 0
        self.frame_bytes = 0
        #: How many rows of `_FILE_ROWS` kinds were taken, so the page reads its files again.
        self.files_at = 0
        #: Each animal's own record that a `fault` row says is behind, by `(animal, file name)`: the
        #: sentence; a `fault_cleared` row naming the same file takes it away.
        self.behind: dict[tuple[str, str], str] = {}
        #: Why a row could not be read for the page, if one could not (`taken`).
        self.broken: str | None = None
        #: **The latest restart no person has acknowledged** (the plan's Task 19; the field draft
        #: §1.4): the last `restarted` row's instant, until a `restart_acknowledged` row after it,
        #: which covers every restart before it. Read from the log, so a process restarted again
        #: holds it.
        self.restarted_at: float | None = None
        #: **How many pauses the log holds** (`fault` rows with `pauses` true; the plan's Task 19):
        #: `/health` stays `down` for one answer after a pause opened since its last (the field
        #: draft §1.3, row 4).
        self.pauses = 0
        #: **The newest pause's sentence, and the instant the kiosk resumed from it** (`None`
        #: while open): the `fault` and `fault_cleared` rows with `pauses` true, never an animal's
        #: file fault, which pauses nothing -- what `/health` names when a pause opened and cleared
        #: between two answers (the Task 19 review, m6).
        self.last_pause: str | None = None
        self.last_resumed_at: float | None = None

    def taken(self, row: dict) -> None:
        """`take`, **contained** (the Task 18 review, M10): the page's bookkeeping runs in the
        record's write and a restart's read, and a fault in it must never read as either failing.
        One that raises leaves the page short of that row, and the page says so (`broken`)."""
        try:
            self.take(row)
        except Exception as fault:  # noqa: BLE001 -- see the docstring
            self.broken = f"a {row.get('kind')} row could not be read for the page: {_cause(fault)}"

    def take(self, row: dict) -> None:
        kind = row.get("kind")
        self.written += 1
        self.counts[kind] += 1
        at = row.get("at")
        if kind in _FILE_ROWS:
            self.files_at += 1
        if kind == "opened" and self.opened is None:
            self.opened = row
        if kind == "fault" and row.get("pauses") is True:
            self.pauses += 1
            self.last_pause, self.last_resumed_at = str(row.get("why") or ""), None
        elif kind == "fault_cleared" and row.get("pauses") is True \
                and isinstance(at, (int, float)) and not isinstance(at, bool):
            self.last_resumed_at = float(at)
        if kind in _RECENT_ROWS:
            self.recent.append(row)
        if kind == "seen":
            self.seen_since = at
            animal = row.get("animal")
            if self.here is not None and at is not None:
                self.last_seen[self.here] = at
            self.here = animal
            if animal is not None and at is not None:
                self.last_seen[animal] = at
            if row.get("seen") == "several":
                self.several += 1
        elif kind == "unknown_face":
            self.faces.append(row)
            if row.get("frame"):
                self.frames += 1
                self.frame_bytes += row.get("bytes") or 0
        elif kind == "swap":
            self.faces.append(row)
        elif kind == "assertion" and row.get("what") == "asserted":
            self.asserted += 1
        elif kind in ("lane_paused", "lane_resumed", "lane_stopped") and row.get("animal"):
            # And whether a fault stopped it (the plan's Task 19: `/health` is `down` for it).
            self.said[row["animal"]] = (kind, _words_of(row.get("by")), at, row.get("why"),
                                        kind == "lane_stopped" and row.get("fault") is True)
        elif kind == "restarted":
            self.restarted_at = at
        elif kind == "restart_acknowledged":
            self.restarted_at = None
        elif kind == "attributed":
            earned, received = row.get("earned_by"), row.get("received_by")
            if row.get("basis") == _welfare.UNATTRIBUTED:
                self.unattributed.append(row)
            elif earned is not None and received is not None and earned != received:
                self.shared.append(row)
        elif kind in ("fault", "fault_cleared") and row.get("animal") and row.get("file"):
            key = (row["animal"], Path(str(row["file"])).name)
            if kind == "fault":
                self.behind[key] = str(row.get("why") or "")
            else:
                self.behind.pop(key, None)


class _Tally:
    """**One animal's trials by lab day, read from its own trial lines on disk** (the plan's Task
    18; the Task 15 review's M4): each pass reads only the bytes written since the last, from where
    it stopped, a partial last line left for the next pass. A line counts as `Kiosk._counted` counts
    one -- a trial, not a gap, not ended `animal_changed` -- toward its own `lab_day`; correct is the
    strip's rollup, `correct` and `correct_reject`."""

    __slots__ = ("path", "offset", "rest", "days")

    def __init__(self, path: Path) -> None:
        self.path, self.offset, self.rest = path, 0, b""
        #: `{lab_day: [trials, correct]}`.
        self.days: dict[str, list[int]] = {}

    def read(self) -> None:
        try:
            with self.path.open("rb") as handle:
                handle.seek(self.offset)
                data = handle.read()
        except OSError:
            return
        if not data:
            return
        self.offset += len(data)
        lines = (self.rest + data).split(b"\n")
        self.rest = lines.pop()
        for line in lines:
            self.count(line)

    def count(self, line: bytes | str) -> None:
        try:
            row = json.loads(line)
        except ValueError:
            return
        if not isinstance(row, dict) or row.get("kind", "trial") != "trial":
            return
        outcome = row.get("outcome")
        if outcome == Outcome.ANIMAL_CHANGED.value or not isinstance(row.get("lab_day"), str):
            return
        day = self.days.setdefault(row["lab_day"], [0, 0])
        day[0] += 1
        if outcome in (Outcome.CORRECT.value, Outcome.CORRECT_REJECT.value):
            day[1] += 1


#: **How much of the end of an earlier session's log is read to find whether it closed before today**
#: (`_closed_before`), in bytes: far more than one `closed` row. An engineering default, unmeasured.
_LAST_LINE_BYTES = 1 << 16


class _Earlier:
    """**What this host's earlier kiosk sessions gave on lab day `day`** (the final review, I2; the PI's
    page shows water and trials *today*, whichever session gave them): each animal's water
    (`figures`, its `welfare.DayFigures`) and its trials and those correct (`trials`), the pump's
    commanded mL, and the `attributed` rows the page lists, each with its session. **Read once, as a
    kiosk opens or resumes** (`Kiosk._read_earlier`), from the sessions' own logs by the rules the
    kiosk's own is read by (`_Doses`, `_Tally`), never in a trial's frames. For the page alone: what
    a lane stops at counts its own session, as before.

    **A session that cannot be read is never taken as nothing**: one whose log cannot be read is in
    `unread`, and one that lacks some of it -- a damaged line, a dose never answered for, an animal's
    trials -- in `short`, and `said` is the sentence the page puts beside the figures."""

    __slots__ = ("day", "figures", "uncertain", "trials", "commanded", "unattributed", "shared",
                 "unread", "short")

    def __init__(self, day: str) -> None:
        self.day = day
        self.figures: dict[str, _welfare.DayFigures] = {}
        #: The part of each one's `pump_raised_ml` a stop left uncertain (`_uncertain_ml`).
        self.uncertain: dict[str, float] = {}
        self.trials: dict[str, list[int]] = {}
        self.commanded = 0.0
        self.unattributed: list[tuple[dict, str]] = []
        self.shared: list[tuple[dict, str]] = []
        self.unread: list[str] = []
        self.short: list[str] = []

    def read(self, root: Path, session_id: str) -> None:
        """Every kiosk session under `root` but `session_id` that may hold something of the day: none
        that closed before it, and no demo's."""
        try:
            folders = sorted(folder for folder in Path(root).iterdir() if folder.is_dir())
        except FileNotFoundError:
            return
        for folder in folders:
            log = folder / KIOSK_DIRNAME / SESSION_LOG
            if folder.name == session_id:
                continue
            try:
                log.stat()
            except (FileNotFoundError, NotADirectoryError):
                continue  # no kiosk session's folder
            except OSError:
                pass  # it is there, and cannot be read: said below
            try:
                if not _closed_before(log, self.day):
                    self._session(folder, _log_lines(log))
            except Exception:  # noqa: BLE001 -- said beside the figures, never the open's end
                if _may_be_of(folder.name, log, self.day):
                    self.unread.append(folder.name)

    def _session(self, folder: Path, lines: list[tuple[int, dict | None]]) -> None:
        rows = [row for _, row in lines if row is not None]
        opened = next((row for row in rows if row.get("kind") == "opened"), None)
        if opened is None:
            raise ValueError("it holds no opened row that can be read")
        if opened.get("demo") is True:
            return
        day = self.day
        doses = _Doses(lines, _dosing.read(folder / KIOSK_DIRNAME / _dosing.INTENTS))
        short = bool(doses.skipped or doses.found) or any(row is None for _, row in lines)
        short = short or any(doses.info[dose][2] == day for dose in doses.ledger.pending())
        self.commanded += doses.commanded.get(day, 0.0)
        animals = {row.get("animal") for row in rows if row.get("kind") == LANE_ROW}
        animals |= {path.parent.parent.name for path in folder.glob(f"*/{XCON_DIRNAME}/{TRIALS}")}
        for row in doses.rows:
            animals |= {row.get("earned_by"), row.get("received_by")}
            if row["kind"] != "attributed" or doses.info[row["dose"]][2] != day:
                continue
            if row["basis"] == UNATTRIBUTED:
                self.unattributed.append((row, folder.name))
            elif row["earned_by"] not in (None, row["received_by"]):
                self.shared.append((row, folder.name))
        for animal in sorted(name for name in animals if isinstance(name, str) and is_id(name)
                             and name != KIOSK_DIRNAME):
            self.figures[animal] = _summed(self.figures.get(animal), doses.ledger.day(animal, day))
            self.uncertain[animal] = (self.uncertain.get(animal, 0.0)
                                      + _uncertain_ml(doses.ledger, doses.uncertain, animal, day))
            tally = _Tally(folder / animal / XCON_DIRNAME / TRIALS)
            try:
                held = _record.whole_lines(tally.path.parent, TRIALS, rows, animal)
            except OSError:
                short = True
                continue
            for line in held:
                tally.count(line)
            ran = self.trials.setdefault(animal, [0, 0])
            for index, count in enumerate(tally.days.get(day, (0, 0))):
                ran[index] += count
        of_the_day = any(_number(row.get("at")) and lab_day(row["at"]) == day for row in rows)
        if short and (of_the_day or _may_be_of(folder.name, folder / KIOSK_DIRNAME / SESSION_LOG,
                                               day)):
            self.short.append(folder.name)

    def said(self) -> str:
        """**What the page says beside today's figures** when they may be too low, or `""`."""
        if not (self.unread or self.short):
            return ""
        named = sorted(self.unread + self.short)
        which = "an earlier session" if len(named) == 1 else "earlier sessions"
        return _link.cut(f"{which} today could not be read{' in full' if self.short else ''} "
                         f"({', '.join(named)})", _link.NOTE_LIMIT)


def _summed(one: _welfare.DayFigures | None, two: _welfare.DayFigures) -> _welfare.DayFigures:
    """Two sessions' figures for one animal on one lab day, together; the floor is `two`'s."""
    if one is None:
        return two
    return _welfare.DayFigures(
        one.received_seen_ml + two.received_seen_ml,
        one.received_credited_ml + two.received_credited_ml, one.earned_ml + two.earned_ml,
        two.floor_ml, one.pump_raised_ml + two.pump_raised_ml)


def _closed_before(log: Path, day: str) -> bool:
    """**Whether a session closed on a lab day before `day`**, from its log's last lines alone (only
    the camera's `picture_log` rows are written after a `closed` row; `picturelog`), so a host's old
    sessions are not read through at every open. One with more of those than fit in
    `_LAST_LINE_BYTES` is read through."""
    with log.open("rb") as raw:
        size = raw.seek(0, 2)
        raw.seek(max(0, size - _LAST_LINE_BYTES))
        lines = raw.read().strip().split(b"\n")
    for line in reversed(lines):
        rows = _resume.passing_over(line.decode("utf-8", errors="replace")).rows
        if rows and rows[0].get("kind") == _picturelog.ROW:
            continue
        if not rows or rows[0].get("kind") != "closed" or not _number(rows[0].get("at")):
            return False
        return lab_day(rows[0]["at"]) < day
    return False


def _may_be_of(name: str, log: Path, day: str) -> bool:
    """**Whether a session whose log cannot be read may hold something of `day`**: its number is of that
    day, or its log was written that day or later. So an old damaged log is not said for ever."""
    if name.startswith(day):
        return True
    try:
        return lab_day(log.stat().st_mtime) >= day
    except OSError:
        return True


class _Page:
    """**What the kiosk page was last built from** (`Kiosk.frame`): the frame, the log's count and
    wall instant it was built at, the files' read, the camera image and when it was taken, each
    animal's trial tally, and the boundary's reading of who is at the kiosk."""

    __slots__ = ("frame", "written", "built_at", "files_at", "files_read_at", "assignments",
                 "warnings", "image", "image_at", "tallies", "reading", "stale", "previews")

    def __init__(self) -> None:
        self.frame = None
        self.written = -1
        self.built_at: float | None = None
        self.files_at = -1
        self.files_read_at: float | None = None
        self.assignments: tuple = ()
        self.warnings: tuple = ()
        self.image: bytes | None = None
        self.image_at: float | None = None
        self.tallies: dict[str, _Tally] = {}
        self.reading = None
        #: Set by a command that changed a file the page reads (`Kiosk.page_changed`).
        self.stale = False
        #: Each assignment version's pre-flight as the page shows it (`Kiosk._preview`), by
        #: `(animal, version, task, plan, start_block)`: taken once per version, at housekeeping.
        self.previews: dict[tuple, tuple] = {}


def _words_of(by: object) -> str | None:
    """Who a row names, in words (`actor.read`), or `None` for nobody."""
    if by is None:
        return None
    read = _actor_read(by)
    return None if read is None else str(read)


#: The rows of one dose, each in the session log once (`SessionLog.row`).
_ONCE = frozenset({"charged", "attributed", "manual_reward"})


def _ends_with(path: Path, text: str) -> bool:
    """Whether `path`'s last bytes are `text`'s."""
    told = text.encode("utf-8")
    try:
        with open(path, "rb") as held:
            held.seek(max(0, held.seek(0, 2) - len(told)))
            return held.read() == told
    except OSError:
        return False


class SessionLog:
    """**A kiosk session's log**, `<sid>/kiosk/session.jsonl` (§5.7): one JSON row a line, each its
    `kind` (one of `KINDS`), its wall instant `at` with `at_local` beside it, and its fields as
    given, appended as it happens, on a line of its own, and never rewritten. A row a boundary writes
    for something earlier keeps that thing's instant: a `charged` row's `at` is its charge's, written
    at its trial's end or a later boundary (`_Charges`), and a kept row's the instant it was kept."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.path = self.directory / SESSION_LOG
        #: **What the kiosk page reads of the log** (`_LogMemory`; the plan's Task 18): each row as
        #: written, and at a restart each row the log held (`Kiosk.resume`), so the page is read from
        #: the rows the record holds and never from a count kept beside them.
        self.memory = _LogMemory()
        #: **Why the last write was refused**, or `None` once one succeeds (the plan's Task 19):
        #: trials stop while the log cannot be written, and `/health` says so, with the path.
        self.refused: str | None = None
        #: **Each dose's rows written by this process, `(kind, dose)`, each written once** (`_ONCE`;
        #: the
        #: design §5.5a); and one a stop cut short as it was written, with its line, until the file
        #: is
        #: asked whether it holds it.
        self._filed: set[tuple[str, object]] = set()
        self._doubted: tuple[tuple[str, object], str] | None = None

    def row(self, kind: str, at: float, **fields: Any) -> None:
        if kind not in KINDS:
            raise ValueError(f"a kiosk's session log takes rows of {', '.join(KINDS)}, not "
                             f"{kind!r}")
        if {"kind", "at", "at_local"} & set(fields):
            raise ValueError("a row's kind, at and at_local are the log's own")
        self.directory.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"kind": kind, "at": at, "at_local": _local(at), **fields},
                          sort_keys=True)
        # **A dose's row is written once, however often a stop has it asked for**: Ctrl-C can fall
        # between
        # a write and its caller's knowing of it, and the kiosk's own stop asks again.
        once = (kind, fields.get("dose")) if kind in _ONCE else None
        if self._doubted is not None:
            (doubted, text), self._doubted = self._doubted, None
            if _ends_with(self.path, text):
                self._filed.add(doubted)
        if once in self._filed:
            return
        if once is not None:
            self._doubted = once, line + "\n"
        # **On a line of its own** (`docs/pitfalls.md` P38; the kiosk plan's Task 14): a last row a
        # killed process left torn is ended first, so a restart's `restarted` row is never glued
        # onto it and lost with it.
        try:
            codelog.append_lines(self.path, line + "\n")
        except OSError as refused:
            self.refused = f"{_cause(refused)} ({self.path})"
            self._doubted = None
            raise
        self.refused = None
        if once is not None:
            self._filed.add(once)
            self._doubted = None
        self.memory.taken({"kind": kind, "at": at, **fields})


class Kiosk:
    """**One kiosk session** (the module docstring). Built with nothing written; `open` makes its
    folder and writes `opened`, `end` writes `closed`. `wall` is the service's wall
    (`Service.wall_now`), each row's `at`."""

    def __init__(self, session_id: str, root: Path, subjects: Path, group: _identity.Group,
                 settings: Settings, identity: _identity.Identity, panel, card, pump, display,
                 box, *, wall: Callable[[], float]) -> None:
        self.session_id = session_id
        self.root, self.subjects = Path(root), Path(subjects)
        self.group, self.settings = group, settings
        self.identity, self.panel = identity, panel
        self.card, self.display, self.box = card, display, box
        self.wall = wall
        #: `<sid>/kiosk/`: the shared files (§5.7).
        self.directory = self.root / session_id / KIOSK_DIRNAME
        #: **The pump, each dose on the disk before it is told** (`dosing.Recorded`; the design
        #: §5.5a):
        #: the only way to it, for every lane's `Welfare` and for a press.
        self.pump = None if pump is None else _dosing.Recorded(
            pump, self.directory / _dosing.INTENTS, self._hand_over, _intent)
        #: The session log's rows when it was last synced (`step`).
        self._synced = 0
        self.log = SessionLog(self.directory)
        #: The lanes, by animal: one per animal whose lane opened this session (`open_lane`).
        self.lanes: dict[str, Lane] = {}
        #: Why each animal refused a lane was last refused, by animal: a reason warned once.
        self._refused: dict[str, str] = {}
        #: **Each animal whose lane its pre-flight's gate refused** (the Task 18 re-review, R3): the
        #: version and acknowledgements it was refused under, so the page offers that version's
        #: pre-flight and approval again until it is approved with others.
        self._gate_refused: dict[str, tuple] = {}
        #: What lanes open with (`lanes_from`), the kiosk's kind of session (`open`), its word log
        #: over the shared card (`words`), made with the first lane, and the lanes' one clock.
        self.parts: LaneParts | None = None
        self.session_kind: str | None = None
        self._words: codelog.Timed | None = None
        self.anchored = _Wall(wall)
        self._issued = 0
        #: The animal confirmed at the last boundary, or `None`; what that reading saw; its source.
        self._seen: tuple[str | None, str, str] | None = None
        #: **The two ends of a trial a watch raises** (the plan's Call 3), built once, here, so
        #: ending a trial makes nothing: one each, shared by every lane's watch.
        self._ended = {outcome: Interrupted(outcome)
                       for outcome in (Outcome.ANIMAL_CHANGED, Outcome.LEFT, Outcome.FAULT)}
        #: **A reading of the reservoir** (the design §5.6: "the reservoir reading empty" pauses the
        #: kiosk), an object whose `empty()` says so, given by the service after the kiosk is built
        #: (`service.Service`'s `reservoir`), or `None`: none is read until one is (XC-389).
        self.reservoir = None
        #: **The USB bridge the kiosk strobes and doses through** (`bridge.Port`; the plan's Task 21),
        #: given by the service after the kiosk is built (`bridged`), or `None` on the simulators;
        #: its scale's log, its own log's rows not yet written, and whether a failed write of either
        #: has been said.
        self.bridge = None
        self._scale: _bridge.ScaleLog | None = None
        self._bridge_owed: list[dict] = []
        self._bridge_unwritten = False
        #: **The doses handed to the pump since the last `_settle`**, in order, so a pump that says
        #: later what became of each (`bridge.Pump.settle`) is heard.
        self._given: list[int] = []
        #: The wall as the last dose was asked for, and the last manual press's row, made before it is
        #: charged: what `_keep_charged` keeps of a dose.
        self._asked_at = 0.0
        self._press: tuple[str, float, dict] | None = None
        #: **What pauses the kiosk, read** (`_Faults`; the plan's Task 16), and **each pause open**,
        #: by source, its sentence, in the order they began: no new trial starts while any is.
        #: **When a pump that raised may be tried again** (`Settings.pump_retry_s`; the PI,
        #: 2026-12-10 and 2026-12-12), a wall instant, or `None` while no such pause holds.
        self._pump_retry_at: float | None = None
        #: **The pour wait in progress** (`_room`; the reward structure's §12, the controller's ruling
        #: F13): the wall instant it began and its bound, or `None` while no trial waits on the pump.
        self._pour_wait: tuple[float, float] | None = None
        #: Each open pause's entry in `_faults`, by source, given its end when it clears (the gap
        #: rows' faults, the Task 16 review's M5).
        self._fault_entries: dict[str, dict] = {}
        #: **The doses the pump raised on**, charged and recorded but not given: each one's
        #: `charged` row says so (`pump_raised`; the Task 16 review, M2), so a reconciliation can
        #: tell them from water given; kept for the session, and read back at a restart, so staff
        #: are never told one was given (the Task 19 review, m1). Rare: one per pump fault.
        self._undelivered: set[int] = set()
        #: **Those of them a stopped process left uncertain** (the design §5.5a): recorded before
        #: they
        #: were given, and nothing more known. And their `charged` rows not yet written.
        self._uncertain: set[int] = set()
        self._found: list[dict] = []
        self._faulting = _Faults(self)
        self._paused: dict[str, str] = {}
        #: **Why the kiosk is paused** (the plan's Task 16): the sentence of the first pause still
        #: open -- what stopped and why, and what it waits for -- or `None` while trials may run.
        self.paused_for: str | None = None
        #: **The binding of the trial in flight** (`turn`), or `None` between trials: the one lane a
        #: reward may be charged to (`charge`).
        self.bound: Binding | None = None
        #: **Whether a lane's pass is in flight** (`turn`), set and cleared beside `bound`, which a
        #: pass given no binding leaves `None`: the session log is written in no trial's frames, so a
        #: row asked for meanwhile is kept for its end (`_wire_number`; the Task 14 review's M4).
        self._in_trial = False
        #: While a staff assertion holds: what the camera saw at the last boundary, logged as `seen`
        #: rows overriding nothing; and the animals the camera confirmed against each assertion,
        #: each warned once (the plan's Review Focus 4).
        self._camera_seen: tuple[str | None, str] | None = None
        self._disagreed: tuple[object, set[str]] | None = None
        #: How many of the staff's assertion changes (`identity.Asserted.log`) are in the log.
        #: **A kiosk's are its own** (the Task 18 re-review, R1): the service's identity outlives
        #: each kiosk session it opens, so this one reads from where its log stands now, never an
        #: earlier session's changes again; and an enrollment an earlier one left on -- its End
        #: turns it off (`end`), so only one that never ended can -- is turned off here, by the
        #: kiosk, said in this session's log at its first boundary, so no assertion is carried in.
        changes = getattr(identity, "log", None)
        self._assertions = 0 if changes is None else len(changes)
        if getattr(identity, "enrolling", False) is True:
            identity.enroll(False, KIOSK)
        #: The unknown-face frames kept, their bytes, the last one's number, and whether their bound
        #: has been warned. Counted on across a restart, from the session log (`_restore`).
        self._frames = 0
        self._frame_bytes = 0
        self._last_face = 0
        self._frames_warned = False
        #: **The session's doses** (`welfare.Ledger`; the plan's Task 11, the PI's items 6, 8, 10 and
        #: 12): each charged before the pump runs, attributed once identity answers who drank it.
        self.ledger = _welfare.Ledger()
        #: **The pump's calibration record, as snapshotted at the open** (`calibrate`), or `None`,
        #: with why (`uncalibrated`): no dose has a volume without it.
        self.calibration: DoseCalibration | None = None
        self.uncalibrated = UNCALIBRATED
        #: The doses issued, one counter for the session, from 1; and, for each dose owed an
        #: attribution, its earner -- the trial's binding as `(animal, source, by)`, or `None` for a
        #: manual reward -- and its drinker if a staff assertion held when it was given (bound then;
        #: the Task 1 carry), else `None`, for identity to answer (`_attribute`).
        self._issued_doses = 0
        self._owed: dict[int, tuple[tuple | None, tuple | None]] = {}
        #: **Each dose's mL, count of doses and lab day, from its `charged` row until its `attributed`
        #: row is written** (`_charged`, `_attributed_row`; the plan's Task 15), so the attribution
        #: carries them into every record that holds it.
        self._dose_info: dict[int, tuple[float, float, str]] = {}
        #: **Who drank each dose, known and not yet in the session log** (`_attributed`,
        #: `_flush_attributions`; the final review, I1), `(attribution, by, at)` in order, `at` the
        #: instant it was known: a write that fails keeps each for the next boundary, as `_Charges`
        #: keeps a `charged` row.
        self._attributions_owed: list[tuple[_welfare.Attribution, Actor | None, float]] = []
        #: **The rows of each animal's `doses.jsonl` not yet written** (`_dose_row`, `_flush_doses`;
        #: the plan's Task 15), `(animal, kind, row)` in order, written at a boundary, never in a
        #: trial's frames; a write that fails keeps them for the next. Each animal's record by animal,
        #: once made, and the animals whose dose rows have no folder of their own, each warned once.
        self._doses_owed: list[tuple[str, str, dict]] = []
        #: Those written by this process, `(animal, kind, dose)`, so none is written twice, and
        #: whether
        #: a stop cut a flush of them short, whose last is asked of the files.
        self._doses_filed: set[tuple[str, str, int]] = set()
        self._doses_cut = False
        self._dose_records: dict[str, SessionRecord] = {}
        self._dose_unfiled: set[str] = set()
        #: Animals whose own water record could not be written, warned once until it can be
        #: (`_flush_doses`; the PI, 2026-12-09).
        self._dose_failing: set[str] = set()
        #: **The last lane fault, and the sentence that tells staff** (`turn`; the Task 15
        #: re-review, R1): `(fault, sentence)`, taken by `Service._kiosk_fault` when it contains
        #: that fault, or `None`.
        self.lane_fault: tuple[BaseException, str] | None = None
        #: **Each lane's record files' keeper, by animal** (`_LaneFiles`; the plan's Task 15b): made
        #: with its lane, or at a restart for an animal whose rows the session log carries.
        self._keepers: dict[str, _LaneFiles] = {}
        #: **The pump's commanded mL per lab day** (`reconciliation`; the plan's Task 15), from the
        #: `charged` rows written, every lane's and every manual reward's; and the delivered line's
        #: figure for a day, when one is given (`reconcile`; read from nowhere yet, XC-384).
        self._commanded: dict[str, float] = {}
        self._delivered: dict[str, float] = {}
        #: **What the day's earlier kiosk sessions on this host gave** (`_Earlier`; `_read_earlier`),
        #: for the page's figures of today alone, or `None` before `open` or `resume` reads it.
        self._earlier: _Earlier | None = None
        #: **The lab day the session log last said** (`open`'s `opened`, or a `lab_day` row), and the
        #: wall instant its next local midnight falls at (`_lab_day_boundary`), `None` before `open`.
        self._day: str | None = None
        self._day_ends: float | None = None
        #: **The trial's `charged` rows, until its end** (`_Charges`), made here, before any trial.
        self._charges = _Charges()
        self.ended = False
        #: **Who asked this kiosk's End, while it is pending** (`end`), or `None`: set as an End
        #: begins, so an End a write refused leaves it set, and while it is no lane opens
        #: (`_lane`): no animal starts trials in a session staff are ending.
        self.ending: Actor | None = None
        #: **Why this kiosk is held, not resumed, after a restart** (`resume`; the plan's Task 12), or
        #: `None`: a held kiosk takes no boundary, opens no lane and gives no reward, and its End
        #: closes it.
        self.held: str | None = None
        #: **The lanes a restart left to rebuild** (`resume`), by animal: each animal's lane as the
        #: session log left it -- its state, the restarts since its last trial and the instant its
        #: break began (`_restore`, XC-646) -- rebuilt from its own record as its animal next arrives
        #: (`open_lane`), and the instant of the last restart.
        self._resumed: dict[str, tuple[str, int, float]] = {}
        #: **Why each animal's lane that ran before a restart could not be rebuilt after it**, by animal
        #: (`open_lane`; the final review, I3), read only while it has none: the animal can earn no water
        #: here, so `/health` is `down`. Read back from the session log at the next restart.
        self._unrebuilt: dict[str, str] = {}
        self._restarted_at: float | None = None
        #: **The fluid each animal earned in this session before a restart**, from the `charged` rows,
        #: a resumed lane's own fluid so far never below it (`_lane`).
        self._earned_before: dict[str, float] = {}
        #: The last fault a boundary raised, said once while it repeats (`fault`; XC-688).
        self._fault_said: str | None = None
        #: **What a lane's gap row is measured with** (`_gap`; the plan's Task 14, the design §5.7),
        #: each since this process began: the seconds nobody was confirmed at a boundary
        #: (`_idle_s`), and since when nobody has been (`_idle_since`), `None` while someone is; the
        #: trials each animal's lane ran here, counted as `Lane.count` counts them (`_ran`); each
        #: fault the log holds, `{"at", "why"}` (`_faults`); and the trial counter as a restart left
        #: it (`_restart_issued`), the last number a stopped process can have taken.
        self._idle_s = 0.0
        self._idle_since: float | None = None
        self._ran: dict[str, int] = {}
        self._faults: list[dict] = []
        self._restart_issued = 0
        #: **The restarts this session has had** (`_restore`), this one included: each can leave at
        #: most one torn line in each of a lane's files, so lines passed over past that many were
        #: damaged some other way (`_said_passed`; the Task 14 re-review's R2).
        self._restarts_here = 0
        #: **The last run and block numbers the card carried** (XC-685; `_wire_number`), one counter
        #: each for every lane, as the trial numbers are.
        self._wired = {"run": 0, "block": 0}
        #: **Each run's and block's number on the card, by its lane's animal, level and own number**
        #: (`_wire_number`), this process's, which an `ended` row names (`_wire_ended`).
        self._wires: dict[tuple[str, str, int], int] = {}
        #: The `numbered` rows asked for inside a trial, kept and written at its end
        #: (`_flush_numbered`), as its `charged` rows are, so the session log is written at no frame
        #: of a trial (the PI, 2026-12-07).
        self._numbered_owed: list[tuple] = []
        self._rows_owed: list[tuple[str, float, dict]] = []
        #: **This process's number in the kiosk's `words.jsonl` and `clock.jsonl`** (lab-time spec
        #: §3.2; the plan's Call 1 and Task 14), `None` before `open` or `resume` gives it; the
        #: instant of its last clock row; and whether a failed write of either has been warned, so
        #: each outage is said once (`_lab_time`).
        self._process: int | None = None
        self._last_clock_row_at: float | None = None
        #: Its `open` clock row while its reading is awaited (`hostclock.Opening`; `_settle_open`).
        self._opening: hostclock.Opening | None = None
        self._words_unwritten = False
        self._clock_unwritten = False
        #: **What the kiosk page was last built from** (`frame`; the plan's Task 18).
        self._page = _Page()

    def open(self, by: Actor, *, session_kind: str, accepted: tuple = (),
             demo: bool = False) -> None:
        """**Make `<sid>/kiosk/` and write `opened`**: who opened it, the cage, the group, its
        enrolled animals and roster, its settings, what it is for, and the warnings accepted;
        **`finger_mm_placeholder`**, true where the open sent no finger width, so the kiosk judges
        by the start value (`touch.FINGER_MM`), a placeholder no one measured, and **`finger_width_mm`**,
        the width it judges by (the Task 13b review, M1 and its concern 3): a width staff sent is
        never the placeholder, 15 mm included; and
        **`demo` true, for a demo kiosk alone** (`wlx demo --kiosk`; the kiosk plan's Task 13), as a
        demo session's `config.json` carries `demo` and no other session's does. The folder must be
        new (`FileExistsError` otherwise), so a kiosk never writes into another session's."""
        self.directory.mkdir(parents=True, exist_ok=False)
        self.session_kind = session_kind
        if self.pump is not None:
            # Its doses' own record, made and synced before any (the design §5.5a).
            self.pump.begin()
        group = self.group
        at = self.wall()
        self.log.row("opened", at, by=_actor_map(by), cage=group.cage,
                     group=group.group, enrolled=sorted(group.enrolled),
                     roster=sorted(group.roster), settings=asdict(self.settings),
                     finger_mm_placeholder=self.settings.finger_mm is None,
                     finger_width_mm=self.settings.finger_width_mm,
                     session_kind=session_kind,
                     accepted=[list(pair) for pair in accepted],
                     software=_software.taken().as_record(),
                     **({"demo": True} if demo else {}))
        _dosing.keep(self.log.path)
        # **This process is the kiosk's first in its lab-time logs** (`_lab_time`; the plan's Task
        # 14): its `open` clock row, joined to the `opened` row by its instant.
        self._process = 0
        self._clock_row("open", opened=at)
        # The lab day it opened on, which its first `lab_day` row turns from (`_lab_day_boundary`).
        self._said_day(lab_day(at))
        self._read_earlier()

    def _software_warned(self) -> None:
        """One warning, for the kiosk and all its lanes, where which wl-xcon this is cannot be known
        (`software`; XC-340)."""
        why = _software.warning()
        if why is not None:
            self._warn(why)

    @property
    def opened_at(self) -> float | None:
        """**When this kiosk session opened**: its `opened` row's `at`, as written or as a restart
        read it back (`_LogMemory.opened`); `None` before `open`. Each lane's manifest starts there
        (`taskd.SessionSpec.kiosk_opened_at`; XC-678)."""
        opened = self.log.memory.opened
        at = None if opened is None else opened.get("at")
        return at if isinstance(at, (int, float)) and not isinstance(at, bool) else None

    def _read_earlier(self) -> None:
        """**What today's earlier kiosk sessions gave, read once**, as the kiosk opens or resumes
        (`_Earlier`; the final review, I2), so the page's *today* is the day's and not this session's.
        A demo kiosk's folder holds demos alone, so it finds none."""
        earlier = _Earlier(lab_day(self.wall()))
        try:
            earlier.read(self.root, self.session_id)
        except Exception:  # noqa: BLE001 -- said beside the figures, never the open's end
            earlier.unread.append("its folder")
        self._earlier = earlier

    def _today(self, animal: str, today: str) -> _welfare.DayFigures:
        """**`animal`'s water on lab day `today` at this host's kiosk**, for the page: this session's
        (`day_figures`) and, on the day they were read for, its earlier sessions' (`_Earlier`)."""
        own, earlier = self.day_figures(animal, today), self._earlier
        if earlier is None or earlier.day != today:
            return own
        return _summed(earlier.figures.get(animal), own)

    def _uncertain_today(self, animal: str, today: str) -> float:
        """The part of `_today`'s `pump_raised_ml` that a stop left uncertain (`_uncertain_ml`)."""
        own, earlier = _uncertain_ml(self.ledger, self._uncertain, animal, today), self._earlier
        if earlier is None or earlier.day != today:
            return own
        return own + earlier.uncertain.get(animal, 0.0)

    def _ml_per_dose(self) -> float | None:
        """The calibrated volume of one dose a lane's trial table is built at (`calibration`), or
        `None` with no calibration record, when no dose has a volume."""
        return None if self.calibration is None else self.calibration.ml_per_dose

    def _lane_ml_per_dose(self, animal: str) -> float:
        """**The volume of one dose `animal`'s lane builds its trial's table at**, read as each is
        built: a lane's sizes are whole doses, so with the calibration record gone under an open
        lane its next trial is refused at its boundary (`Uncalibrated`), before it opens and before
        anything is given or charged, as the charge refuses one; its run ends on it as a fault and
        the lane stops, saying why (`turn`)."""
        if self.calibration is None:
            raise Uncalibrated(f"each reward for {animal} is refused: {self.uncalibrated}; its "
                               f"next trial's sizes cannot be built, so no reward was given and "
                               f"nothing was charged")
        return self.calibration.ml_per_dose

    def _no_water(self) -> str | None:
        """**Why this kiosk can give no animal water**, for its page and `/health`: no pump calibration
        (`uncalibrated`, without its aside on how a dose is measured); `None` while it has one."""
        if self.calibration is not None:
            return None
        return _link.cut(self.uncalibrated.partition(": a kiosk reward is")[0], _link.NOTE_LIMIT)

    def _earlier_said(self, today: str) -> str:
        """What the page says beside today's figures where an earlier session of it could not be read."""
        earlier = self._earlier
        return "" if earlier is None or earlier.day != today else earlier.said()

    def lanes_from(self, parts: LaneParts) -> None:
        """**What this kiosk opens its lanes with**: its service's (`LaneParts`). The first given is the
        first a warning can go to, so which wl-xcon this is, where it is not known, is said here."""
        first, self.parts = self.parts is None, parts
        if first:
            self._software_warned()

    def calibrate(self, path: Path | None) -> None:
        """**The pump's calibration record, snapshotted for the session** (the design §5.4a; the
        PI's item 12), called once, as the kiosk opens: read from `path`, kept as `calibration`,
        copied whole into `<sid>/kiosk/dose_calibration.json` and said in a `calibration` row with
        the volume of a dose. A record changed afterwards changes nothing in this session. **With no
        record, or one that cannot be read**, the kiosk converts nothing (`uncalibrated` says why):
        a `calibration` row and one warning, no lane opens, and no manual reward is given; never a
        guessed volume."""
        at = self.wall()
        if path is None:
            self.calibration, self.uncalibrated = None, UNCALIBRATED
        else:
            try:
                self.calibration = read_dose_calibration(path)
            except (OSError, ValueError) as unread:
                self.calibration = None
                self.uncalibrated = (f"the dose calibration record {path} cannot be read ({unread}), "
                                     f"so no dose has a known volume and none is guessed")
        calibration = self.calibration
        if calibration is None:
            self.log.row("calibration", at, record=None, ml_per_dose=None, why=self.uncalibrated)
            self._warn(f"kiosk session {self.session_id} gives no reward: {self.uncalibrated}. No "
                       f"lane opens and no manual reward is given until a kiosk opens with one")
            return
        record = asdict(calibration)
        with (self.directory / DOSE_CALIBRATION).open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(record, indent=2, sort_keys=True))
        _dosing.keep(self.directory / DOSE_CALIBRATION)
        self.log.row("calibration", at, record=record, ml_per_dose=calibration.ml_per_dose,
                     why=None, source=str(path))

    def taken_back(self) -> None:
        """**This kiosk's open undone, its folder removed** (`service.Service._not_opened_after_all`; the
        final review, M2): `<sid>/kiosk/`, which `open` made new and nothing but this open has
        written to, and `<sid>/` with it if nothing else is there. Raises the disk's `OSError`."""
        shutil.rmtree(self.directory)
        try:
            self.directory.parent.rmdir()
        except OSError:
            pass  # something else is in it, and it holds no session log now
        self.ended = True

    def words(self, frame_period: float) -> codelog.Timed:
        """**The kiosk's word log**: every lane strobes through this one `codelog.Timed` over the
        shared card (the plan's Call 1), sized as a session sizes its own, from the longest trial
        at `frame_period`, and made once, with the first lane."""
        if self._words is None:
            self._words = codelog.Timed(
                self.card, clock=self.wall,
                capacity=longest_trial_frames(frame_period) + 256)
        return self._words

    def open_lane(self, animal: str, at: float) -> Lane | None:
        """**`animal`'s lane, opened from its bounds and its approved assignment** (the module
        docstring), its run started and parked at its first boundary, with a `lane_opened` row;
        or `None`, with a `lane_refused` row and one warning by name for each reason it is
        refused. Its lane, if it has one already. **One that ran before a restart and cannot be
        rebuilt** is kept in `_unrebuilt`, its row saying `rebuilding`, for `/health`. Raises
        `RuntimeError` without its service's parts (`lanes_from`)."""
        if self.parts is None:
            raise RuntimeError(
                f"kiosk session {self.session_id} has no lane parts: a kiosk opens lanes only "
                f"with what its service gives it (Kiosk.lanes_from), so no lane opens for "
                f"{animal}")
        lane = self.lanes.get(animal)
        if lane is not None:
            return lane
        if self.held is not None:
            return None
        # **A lane the restart left running, or paused by a person** (the final review, I3): one that
        # cannot be rebuilt leaves its animal without the water it was earning. Not while staff are
        # ending the session, when no lane opens.
        rebuilding = (self.ending is None and animal in self._resumed
                      and self._resumed[animal][0] != STOPPED)
        try:
            lane, opened = self._lane(animal, at)
        except _NoLane as refused:
            why = str(refused)
            if rebuilding:
                self._unrebuilt[animal] = why
            if self._refused.get(animal) != why:
                self._refused[animal] = why
                self.log.row("lane_refused", at, animal=animal, why=why,
                             **({"rebuilding": True} if rebuilding else {}))
                self.parts.warn(f"{animal} gets no lane and no trials in kiosk session "
                                f"{self.session_id}: {why}. Its arrivals are logged")
            return None
        except Exception as broken:
            if rebuilding:
                self._unrebuilt[animal] = _cause(broken)
            raise
        self._refused.pop(animal, None)
        self._gate_refused.pop(animal, None)
        self._resumed.pop(animal, None)
        self.lanes[animal] = lane
        # Its floor beside its daily figures (`welfare.DayFigures`), from its own bounds.
        self.ledger.floor(animal, lane.session.welfare.bounds.minima[_welfare.DAILY_FLUID].value)
        self.log.row("lane_opened", at, **opened)
        return lane

    def _limits(self, animal: str, bounds_path: Path) -> tuple:
        """**`animal`'s bounds, and its reward ceilings in doses (`_doses`), as a lane opens on
        them**, or `_NoLane` saying why none would: a file that does not load or is another
        animal's, a ceiling not in whole doses or past the pump's most, an added size nobody
        accepted. One rule for the lane (`_lane`) and the approval page's pre-flight (`_preview`),
        so staff are shown the refusal before they approve. Needs the calibration
        (`self.calibration`), which both ask for first."""
        try:
            bounds = _load_bounds(bounds_path)
        except SystemExit as refused:
            raise _NoLane(f"{bounds_path} did not load: {refused}") from None
        except Exception as broken:  # noqa: BLE001 -- a bounds file is code
            raise _NoLane(f"{bounds_path} did not load: {_cause(broken)}") from None
        if bounds.subject != animal:
            raise _NoLane(f"{bounds_path} holds {bounds.subject!r}'s bounded config, and this "
                          f"folder is {animal!r}'s; ceilings belong to an animal")
        rewards = _doses(bounds, bounds_path, getattr(self.pump, "most", None))
        # **An added size in doses past 10 mL at this calibration, never accepted** (the final
        # review's M-9): the file's reader cannot judge a dose's volume, so the lane does.
        try:
            unwarned = _sizes.unwarned_high(_sizes.read_added(bounds_path.parent / _sizes.ADDED),
                                            self.calibration.ml_per_dose)
        except (_sizes.Unreadable, OSError) as unread:
            raise _NoLane(f"its added sizes did not load: {unread}") from None
        if unwarned:
            raise _NoLane("; ".join(unwarned))
        return bounds, rewards

    def _lane(self, animal: str, at: float) -> tuple[Lane, dict]:
        """`open_lane`'s lane and its row's fields, or `_NoLane` saying why not."""
        if self.ending is not None:
            raise _NoLane(f"the session is being ended: {self.ending}'s End was refused, so no "
                          f"lane opens in it; send End again once its folder can be written")
        parts = self.parts
        if not (isinstance(animal, str) and is_id(animal)):
            raise _NoLane(f"{animal!r} is not an animal ID")
        if animal == KIOSK_DIRNAME:
            # XC-683 (the ledger's Task 14 ruling): its record, `<sid>/kiosk/xcon/`, would sit
            # inside the kiosk's shared folder, which `assignment.carried` and every reader of the
            # session take for the kiosk's own.
            raise _NoLane(f"{KIOSK_DIRNAME!r} is the name of the kiosk session's shared folder, so "
                          f"no animal of that ID has a record in a kiosk session; enroll it under "
                          f"another ID")
        group = self.group
        if animal not in group.enrolled:
            raise _NoLane(f"it is not enrolled in group {group.group}, cage {group.cage}")
        if not group.may_work(animal):
            raise _NoLane(f"it is not on this session's roster ({', '.join(sorted(group.roster))})")
        if self.calibration is None:
            # The PI's item 12: no dose has a volume, so no trial is run that a reward would end.
            raise _NoLane(self.uncalibrated)
        bounds_path = self.subjects / animal / "bounds.py"
        if not bounds_path.is_file():
            raise _NoLane(f"it has no bounds file, {bounds_path}")
        bounds, rewards = self._limits(animal, bounds_path)
        resumed = self._resumed.get(animal)
        # The lines of its record read past, by file (`_said_passed`), none until one is.
        passed: dict = {}
        if resumed is not None:
            # **A lane a restart left keeps the assignment it was running** (the PI, 2026-12-07,
            # asked in the UI): the one its record's `config.json` holds, never the file's as it now
            # stands, so an edit approved for its next session never takes effect early because of
            # a crash.
            try:
                held = _assignment.from_record(self._assigned_in(animal), animal)
            except ValueError as why:
                raise _NoLane(f"its record in kiosk session {self.session_id} holds no assignment "
                              f"it was running ({why}), so its lane is not rebuilt") from None
        else:
            try:
                held = _assignment.load(self.subjects, animal)
            except _assignment.Torn as torn:
                raise _NoLane(f"its assignment cannot be read ({torn})") from None
            if held is None:
                raise _NoLane(f"it has no assignment ({_assignment.path(self.subjects, animal)})")
            if not held.approved:
                raise _NoLane(f"its assignment, version {held.version}, is not approved: a lane "
                              f"starts only from an approved assignment")
        task_path = parts.tasks / held.task
        if not task_path.is_file():
            raise _NoLane(f"its assignment's task {held.task!r} is not a task file under "
                          f"{parts.tasks}")
        try:
            task = _load_task(task_path)
        except SystemExit as refused:
            raise _NoLane(f"its assignment's task {held.task!r} did not load: {refused}") from None
        except Exception as broken:  # noqa: BLE001 -- a task file is code
            raise _NoLane(f"its assignment's task {held.task!r} did not load: "
                          f"{_cause(broken)}") from None
        try:
            session = parts.session(self, animal, bounds, bounds_path,
                                    _assignment.recorded(held))
        except Exception as refused:  # noqa: BLE001 -- the welfare refusals among them
            raise _NoLane(f"its session could not be built: {refused}") from None
        if session.world is None and session.run_world is None:
            raise _NoLane(NO_WORLD)
        # **Its rewards are the kiosk's to charge** (`_Charged`, `charge`), to the lane its trial is
        # bound to alone; and **its watch** asks who is at the kiosk each frame of its trials
        # (`Watch`), keeping any hook its session was built with. Both before its run starts, which
        # reads them.
        session.rig = _Charged(self, animal, session.card)
        # **Its trial tables in whole doses, at the kiosk's calibration** (the reward structure's
        # item 5; `taskd.Session.ml_per_dose`), read as each table is built.
        session.dose_volume = functools.partial(self._lane_ml_per_dose, animal)
        # **Its record's files kept whole through a write the disk refuses** (`_LaneFiles`; the
        # plan's Task 15b), before it opens or resumes, which write its first rows.
        session.keeper = self._keeper(animal)
        watch = Watch(None, self.identity, self.panel, self.settings, self._ended,
                      frame_period=session.spec.frame_period, also=session.each_frame_also,
                      faults=self._faulting)
        session.each_frame_also = watch
        # **Its runs and blocks numbered on the card from the kiosk's counters** (XC-685), before its
        # run starts, which strobes the first.
        session.wire_number = functools.partial(self._wire_number, animal)
        # **And each end word it sends named in the session log** (`_wire_ended`), for the same reason.
        session.wire_ended = functools.partial(self._wire_ended, animal)
        # **A lane a restart left** (the plan's Task 12; the design §5.6): its session is resumed from
        # its own record -- its fluid, its numbers and its bounded values -- rather than opened, its
        # fluid never below what the session log says it earned before the restart.
        restoration = None
        if resumed is not None:
            try:
                # Its files as they stand: what they hold, then the rows the session log carries for
                # them that they do not (`_LaneFiles.owed`; the plan's Task 15b).
                restoration = _resume.read(session.directory, None, lane=True,
                                           extra=self._owing(animal))
            except _resume.Unresumable as unread:
                raise _NoLane(f"its record in kiosk session {self.session_id} cannot be read back "
                              f"after the restart ({unread}), so its fluid and trial numbers so far "
                              f"are unknown") from None
            if restoration.torn:
                # **A line a killed process left half written** (`docs/pitfalls.md` P38): passed over,
                # warned by name, the lane rebuilt -- warnings over refusals (`resume.lane_rows`).
                parts.warn(f"{animal}'s record in kiosk session {self.session_id} holds "
                           f"{restoration.torn} line(s) its stopped process left half written; each "
                           f"was passed over and its lane goes on")
                # **And ended on disk at once** (the Task 14 re-review's R1): a lane that runs no
                # further trial -- paused, stopped, its run over, the session ended -- leaves no torn
                # last line, which the next session's carry would take for a record cut short.
                for name in restoration.torn_files:
                    if name in self._owing(animal):
                        # Its keeper owes it rows, and writing them cuts the half line first
                        # (`record.catch_up`; the Task 15b review's M2): never end it here.
                        continue
                    try:
                        codelog.append_lines(session.directory / name, "")
                    except OSError as why:
                        parts.warn(f"{animal}'s {name} in kiosk session {self.session_id} could not "
                                   f"have its half-written line ended ({why}); the next session may "
                                   f"start {animal} from its assignment rather than where it left off")
            passed = dict(restoration.passed)
            # Each earlier restart of this session can have left one torn line in each file, ended
            # since; this one, the torn last line it just ended.
            self._said_passed(animal, f"its record in kiosk session {self.session_id}", passed,
                              {name: self._restarts_here - 1 + (name in restoration.torn_files)
                               for name in passed})
            earned = self._earned_before.get(animal, 0.0)
            if earned > restoration.commanded:
                restoration = dataclasses.replace(restoration, commanded=earned)
            # Resumed now, before its pre-flight, so what its run goes on from -- its last run,
            # which stopped with its process (`Session._going_on`) -- is the session's to say.
            self._resume_session(session)(restoration)
            # **Its stop by count goes on** (the Task 12 review, I1): a plain run plays what is left
            # of the assignment's length, the trials its record holds already counted (`_counted`:
            # none ended `animal_changed`, item 5), and a lane that ran them all comes back stopped.
            # A plan's block goes on with its count (`Session.trials`; the PI, 2026-12-07).
            left = None if held.plan is not None else held.trials - self._counted(animal)
            if resumed[0] == STOPPED or (left is not None and left <= 0):
                # Stopped for the session before the restart, or its trials all run: it stays
                # stopped, and no run starts.
                stopped = _no_run()
                lane = Lane(animal=animal, session=session, trials=stopped, state=STOPPED,
                            last_seen=at, assigned=_assignment.recorded(held), watch=watch)
                self._restored(lane, restoration, resumed)
                return lane, self._opened_row(animal, held, None, None, rewards, lane)
        torn = None
        if restoration is not None:
            # **Rebuilt after a restart, it goes on from its own last run** (`Session._going_on`:
            # the run its process stopped in, of the same task and plan) -- its stage and, in
            # `Session.trials`, its block's count and a staff member's scheduled stop -- never from
            # an earlier session's.
            went = None if held.plan is None else session._going_on(task, held.plan, None)
            session.carried_on = None
            if went is None:
                # **Its task file changed while the kiosk was down** (the PI, 2026-12-07, asked
                # in the UI: "start fresh"): nothing of its last run's plan is carried, and the
                # console says why (`taskd.carry_dropped`, a rig's resume's words too).
                dropped = carry_dropped(
                    restoration.last_run, task, held.plan, held.task,
                    starts=f"{animal}'s lane starts", at=held.start_block, down="the kiosk",
                    stop="stop its lane")
                if dropped is not None:
                    parts.warn(dropped)
        else:
            seen: dict = {}
            try:
                went = _assignment.carried(self.root, animal, held, task, seen=seen)
                # A line of the record it read past is said whatever it carries: never silence.
                if seen.get("passed"):
                    record = seen["record"]
                    passed = {"trials.jsonl": seen["passed"]}
                    restarts = sum(1 for row in _rows(record.parent.parent / KIOSK_DIRNAME
                                                      / SESSION_LOG)
                                   if row.get("kind") == "restarted")
                    if seen.get("torn_last"):
                        # **A torn last line, read past with a warning naming it** (the
                        # controller's Task 8 ruling as revised, 2026-12-08): no resume ended it,
                        # since the animal never came back before that session closed, and its
                        # stage follows its record, not whether it came back.
                        torn = (f"{record / 'trials.jsonl'}: its last line, half written by a "
                                f"process that stopped, was read past")
                        parts.warn(f"{animal}'s last kiosk record, {record}, ends in a line half "
                                   f"written by a process that stopped; the line was read past "
                                   f"and {animal}'s lane goes on from where the record left it")
                        restarts = max(restarts, 1)
                    self._said_passed(animal, f"its last kiosk record, {record}", passed,
                                      {"trials.jsonl": restarts})
                self._said_mended(animal, seen.get("mended", ()))
            except _assignment.Torn as unread:
                self._said_mended(animal, seen.get("mended", ()))
                # The controller's ruling (Task 3's call 3): never a refusal; warned by name.
                torn, went = str(unread), None
                parts.warn(f"{animal}'s last kiosk record cannot be read ({unread}); its lane "
                           f"starts from its assignment as it stands, version {held.version}")
            if went is not None and went.position is None:
                went = None
            session.carried_on = went
        start_block = None if went is not None else held.start_block
        values = dict(held.values)
        checked, owed = parts.preflight(session, task_path, values, held.plan, start_block,
                                        resumed=resumed is not None)
        why = _preflight.gate(checked, held.acknowledged)
        if why is not None:
            if resumed is None:
                self._gate_refused[animal] = (held.version, tuple(held.acknowledged))
                self._page.previews.clear()
                self._page.stale = True
            raise _NoLane(f"{why} (its assignment's approval, version {held.version}, "
                          f"acknowledges {', '.join(held.acknowledged) or 'nothing'})")
        session.preflight = checked
        named = set(held.acknowledged)
        accepted = list(owed) if _preflight.WARNINGS in named else []
        accepted += warnlist.of_unknowns(
            item for item in checked.items
            if item.name in named and item.name != _preflight.WARNINGS)
        if restoration is None:
            session.open(how="kiosk")
        # A plain run plays the assignment's own length (XC-689): a console setting; after a
        # restart, what is left of it (`left`, above).
        length = held.trials if resumed is None or left is None else left
        run = RunSpec(task=str(task_path), trials=length, seed=parts.seed(), values=values,
                      plan=held.plan, start_block=start_block)
        trials = session.trials(
            run, preflight_rows=_preflight.rows(checked, held.approved_by, held.acknowledged),
            by=held.approved_by, accepted=accepted)
        try:
            boundary = next(trials)
        except Exception as refused:  # noqa: BLE001 -- the run's own backstop refusals
            raise _NoLane(f"its run did not start: {refused}") from None
        lane = Lane(animal=animal, session=session, trials=trials, last_seen=at,
                    boundary=boundary, assigned=_assignment.recorded(held), watch=watch,
                    structures=tuple(task.structures.values()), rewards=rewards_of(task),
                    tokens=task.tokens)
        if resumed is not None:
            lane.state = resumed[0]
            self._restored(lane, restoration, resumed)
        return lane, self._opened_row(animal, held, went, torn, rewards, lane, passed)

    def _said_passed(self, animal: str, record: str, passed: dict, explained: dict) -> None:
        """**Lines of a lane's record read past, said in plain words where no crash explains them**
        (the Task 14 re-review's R2; warnings over refusals: a warning, never silence): each restart
        can leave one torn line in each file, so a file holding more lines that are not rows than
        `explained` gives it -- the crashes it has been through -- holds one damaged some other way,
        edited by hand or a disk error, and its trial there is in no count. Every one is on the
        `lane_opened` row (`passed`) either way."""
        extra = sum(max(0, count - explained.get(name, 0)) for name, count in passed.items())
        if extra:
            self.parts.warn(
                f"{animal}'s lane read past {extra} line(s) of {record} that are not records of a "
                f"trial and that no crash of the kiosk left; something else damaged them, and the "
                f"trials they held are not counted. Its lane goes on")

    def _opened_row(self, animal: str, held, went, torn, rewards: dict, lane: Lane,
                    passed: dict | None = None) -> dict:
        """A `lane_opened` row's fields: the assignment it runs, where it goes on from, a last record
        that could not be read, its rewards in doses, whether a restart's lane was resumed
        (`resumed`), in its state, and the lines of its record read past, by file (`passed`; the
        Task 14 re-review's R2), none where none were."""
        return {
            "passed": {name: count for name, count in (passed or {}).items() if count},
            "animal": animal, "version": held.version, "task": held.task, "plan": held.plan,
            "approved_by": _actor_map(held.approved_by), "approved_at": held.approved_at,
            "acknowledged": list(held.acknowledged), "goes_on": None if went is None else went.stage,
            "torn": torn, "rewards": rewards, "resumed": animal in self._resumed,
            "state": lane.state,
        }

    def _resume_session(self, session: Session) -> Callable[[object], None]:
        """A lane's `Session.resume`, by the restart (`RESTART`), its welfare's refusal of a value
        from the record -- a reward past its maximum, a fluid that is no number -- the lane's
        refusal, nothing given."""

        def resumed(restoration) -> None:
            try:
                session.resume(restoration, by=RESTART, how="kiosk restart")
            except (_welfare.Exceeded, TypeError, ValueError) as refused:
                raise _NoLane(f"its record in kiosk session {self.session_id} cannot be resumed "
                              f"after the restart ({refused})") from None

        return resumed

    def _restored(self, lane: Lane, restoration, resumed: tuple[str, int]) -> None:
        """**A lane rebuilt after a restart, where its record left it**: its count of trials (none
        ended `animal_changed`, which counts for neither animal), its last number, and the gap it
        owes, counting the restarts in its break since its last trial (the plan's Task 12; the
        plan's Task 14 writes the row)."""
        lane.count = self._counted(lane.animal)
        lane.last_index = restoration.levels.trials or None
        lane.restarts = resumed[1]
        lane.break_began = resumed[2]
        # **Its gap goes on from before the restart** (the plan's Task 14): what this process counts,
        # from its start, and the other animals' trials between its last and the restart, which only
        # their records hold.
        lane.idle_base, lane.ran_base, lane.faults_base = 0.0, {}, 0
        lane.before_restart = self._before_restart(lane.animal, lane.last_index)

    def _before_restart(self, animal: str, last: int | None) -> dict[str, int]:
        """**The other animals' trials between `animal`'s last trial, number `last`, and the restart**
        (`_restart_issued`), by animal, from their own records, each counted as `Lane.count` counts
        it: none ended `animal_changed`, and no gap row. None where `animal` ran no trial."""
        if last is None:
            return {}
        others: dict[str, int] = {}
        top = self._restart_issued
        for other in self._recorded(TRIALS):
            if other == animal:
                continue
            count = 0
            for line in self._record_rows(other, TRIALS):
                number = line.get("trial_number")
                if (line.get("kind", "trial") == "trial"
                        and line.get("outcome") != Outcome.ANIMAL_CHANGED.value
                        and isinstance(number, int) and not isinstance(number, bool)
                        and last < number <= top):
                    count += 1
            if count:
                others[other] = count
        return others

    def _ended_by_end(self, animal: str) -> bool:
        """**Whether `animal`'s lane's last run was ended by this session's End** (`ENDED_BY_END`):
        its record's last end row says so. An End sent again after the restart closes the session
        as any End does."""
        ends = [row for row in self._record_rows(animal, RUNS) if row.get("event") == "end"]
        because = ends[-1].get("stopped_because") if ends else None
        return isinstance(because, str) and because.startswith(ENDED_BY_END)

    def _lab_time(self) -> None:
        """**Lab time's step at a boundary** (lab-time spec §3.5; the plan's Call 1 and Task 14): the
        words every lane sent since the last boundary through the kiosk's one word log, written to
        `<sid>/kiosk/words.jsonl` as this process's, then a `pair` row in `<sid>/kiosk/clock.jsonl`
        when `hostclock.PAIR_EVERY_S` has passed since this process's last clock row -- a lane writes
        neither (`taskd.Session`, the plan's Call 1). Never in a trial's frames; nothing before
        `open` or `resume` numbers the process, nor after its `close`."""
        if self._process is None:
            return
        self._flush_words()
        self._settle_open()
        last = self._last_clock_row_at
        if last is None or self.wall() - last >= hostclock.PAIR_EVERY_S:
            self._clock_row("pair")

    def _settle_open(self) -> None:
        """The `open` clock row's reading put in its row once it has come, never waiting for it (as
        `taskd.Session._settle_open`; XC-930)."""
        if self._opening is None:
            return
        try:
            if self._opening.settle():
                self._opening = None
        except OSError as failed:
            self._opening = None
            self._warn(f"what the clock program said as kiosk session {self.session_id} opened could "
                       f"not be written to its clock log ({hostclock.CLOCK}; {_cause(failed)}); its "
                       f"open row stands without it, and the kiosk goes on")

    def _flush_words(self) -> None:
        """The word log's new rows written (`codelog.Timed.flush`). **A failed write never stops the
        kiosk**: the words are kept and written first at the next boundary that can, and the failure
        is said once on the console until a write succeeds again (as `taskd.Session._flush_words`)."""
        words = self._words
        if self._process is None or words is None:
            return
        try:
            words.flush(self.directory, self._process)
        except OSError as failed:
            if not self._words_unwritten:
                self._words_unwritten = True
                self._warn(f"kiosk session {self.session_id}'s word log ({codelog.WORDS}) could not be "
                           f"written ({_cause(failed)}); its words are kept and "
                           f"written at the next boundary that can, and the kiosk goes on")
            return
        self._words_unwritten = False

    def _clock_row(self, kind: str, opened: float | None = None) -> None:
        """This process's `open`, `pair` or `close` row of `<sid>/kiosk/clock.jsonl`
        (`hostclock.write_row`). **A failed write never stops the kiosk**: the row is lost, its
        absence the record, said once on the console until a write succeeds again, and the next pair
        is due `PAIR_EVERY_S` after the try."""
        if self._process is None:
            return
        try:
            if kind == "open":
                self._opening = hostclock.Opening(self.directory, self._process, wall_now=self.wall,
                                                  host_time=time.time, opened=opened)
                self._last_clock_row_at = self._opening.at
            else:
                self._last_clock_row_at = hostclock.write_row(
                    self.directory, kind, self._process, wall_now=self.wall, host_time=time.time,
                    opening=self._opening if kind == "close" else None)
        except OSError as failed:
            self._last_clock_row_at = self.wall()
            if not self._clock_unwritten:
                self._clock_unwritten = True
                self._warn(f"kiosk session {self.session_id}'s clock log ({hostclock.CLOCK}) could "
                           f"not be written ({_cause(failed)}); its {kind} row is "
                           f"lost, and the kiosk goes on")
            return
        finally:
            if kind == "close":
                self._opening = None    # Nothing is put in the log after its `close`, lost or not.
        self._clock_unwritten = False

    def _close_lab_time(self) -> None:
        """**This process's lab time, closed** (`end`, `stopped`), its words written before: its `close`
        clock row; nothing after. **The last thing either does**, since its reading may take
        `hostclock.LONGEST_WAIT_S`: the session log has its last row by then, and the pump is closed."""
        self._clock_row("close")
        self._process = None

    def _idle_now(self, now: float) -> float:
        """**The seconds nobody has been confirmed at a boundary**, this process, to `now`."""
        since = self._idle_since
        return self._idle_s + (0.0 if since is None else max(0.0, now - since))

    def _gap(self, lane: Lane, now: float) -> Gap | None:
        """**The gap `lane`'s next trial owes** (the design §5.7, "Gap rows"; the plan's Task 14), its
        break ending `now`; `None` while the lane has run no trial since it opened, and when nothing
        broke its trials: no other animal's trial, no spell with nobody confirmed, no fault, no pause
        of its own, no restart and no lab day turned since its last. Its others' trials are those
        counted as `Lane.count` counts them, `animal_changed` for neither, with, after a restart, those
        between its last trial and the restart that their records hold (`before_restart`). Idle
        time, faults and pauses are this process's: a stopped one's are in the session log."""
        began = lane.break_began
        if began is None:
            return None
        others = dict(lane.before_restart)
        base = lane.ran_base
        for animal, count in self._ran.items():
            if animal != lane.animal and count > base.get(animal, 0):
                others[animal] = others.get(animal, 0) + count - base.get(animal, 0)
        idle = self._idle_now(now) - lane.idle_base
        faults = self._faults[lane.faults_base:]
        days = _days_entered(began, now)
        if not (others or idle > 0.0 or faults or lane.pauses or lane.restarts or days):
            return None
        return Gap(began=began, ended=now, others=others, idle_s=idle,
                   faults=[dict(fault) for fault in faults],
                   pauses=[dict(pause) for pause in lane.pauses], restarts=lane.restarts,
                   lab_days=days, after_trial=lane.last_index, before_trial=self._issued + 1,
                   # After a restart its start is the stopped process's last row (`_restore`).
                   began_from="restart" if lane.restarts else "trial")

    def _broke(self, lane: Lane, ended: float) -> None:
        """**`lane`'s break begins**: its trial ended at `ended`, and what its next gap counts is
        measured from here."""
        lane.break_began = ended
        lane.restarts = 0
        lane.idle_base = self._idle_now(ended)
        lane.ran_base = dict(self._ran)
        lane.faults_base = len(self._faults)
        lane.pauses = []
        lane.before_restart = {}

    def upcoming_index(self) -> int:
        """**The number the next trial will take**, none taken (`next_index` takes it): what a demo
        kiosk's field between trials is drawn as (the kiosk plan's Task 13, its review's M7)."""
        return self._issued + 1

    def next_index(self) -> int:
        """**The next trial's number**: one counter for the whole session, from 1 (§5.7)."""
        self._issued += 1
        return self._issued

    def _wire_number(self, animal: str, level: str, own: int) -> int:
        """**The number `animal`'s run or block takes on the card** (XC-685; the ledger's Task 4
        ruling, built in Task 14), asked by its lane as the run starts or the block opens, a
        boundary (`taskd.Session.wire_number`): one counter for each level across the kiosk's
        lanes, as for trials, since a code carries no animal and two lanes' runs each numbered
        from 1 would read in the recording as one nested in another. Its own number, `own`, stays
        its record's; a `numbered` row in the session log maps the two, and a restart counts on
        from the largest those rows hold (`_restore`)."""
        self._wired[level] += 1
        wire = self._wired[level]
        self._wires[(animal, level, own)] = wire
        # A block opens as its trial starts, inside the trial: its row is kept for the trial's end.
        self._numbered_owed.append((self.wall(), animal, level, own, wire))
        if not self._in_trial:
            self._flush_numbered()
        return wire

    def _wire_ended(self, animal: str, level: str, own: int, word: int) -> None:
        """**An end word `animal`'s lane just sent** (`taskd.Session.wire_ended`; the kiosk wire
        answers' Q1b, 2026-12-13): `BLOCK_END` or `RUN_END` carries no number, and two lanes' ends
        interleave on the shared card, so its `ended` row names the lane by its animal, the run or
        block it ends (`level`, `own`, and `wire`, its number on the card), the `word`, and the
        word's place in `kiosk/words.jsonl` (`process`, `n`): wl-xpreproc joins the row to the
        stream there and checks the word. Kept and written at the next boundary
        (`_flush_numbered`), never between the end words of one run, which it may fall among."""
        words = self._words
        self._rows_owed.append(("ended", self.wall(), {
            "animal": animal, "level": level, "own": own,
            "wire": self._wires.get((animal, level, own)), "word": word,
            "process": self._process, "n": None if words is None else words.sent - 1}))

    def _flush_numbered(self) -> None:
        """The `numbered` rows kept (`_wire_number`), then any other row a failed write kept (a
        manual reward's, `manual_reward`), each written once; a write that fails keeps it and the
        rest for the next boundary, and raises."""
        owed = self._numbered_owed
        while owed:
            at, animal, level, own, wire = owed[0]
            self.log.row("numbered", at, animal=animal, level=level, own=own, wire=wire)
            owed.pop(0)
        rows = self._rows_owed
        while rows:
            kind, at, fields = rows[0]
            self.log.row(kind, at, **fields)
            rows.pop(0)

    def step(self) -> None:
        """**One trial boundary, and at most one trial** (the module docstring; the plan's Task 10):
        the display refreshes once and identity is read once; the session log gets a `seen` row
        when who is at the kiosk changes -- the animal confirmed, what the camera saw, or its source
        -- never one per boundary, an `unknown_face` row with a camera frame when an unknown face
        arrives (`_unknown_face`), and an arrival with no lane asks for one (`open_lane`). While a
        staff assertion holds, the camera is read too, its changes `seen` rows overriding nothing
        (`_under_assertion`). Then **the trial is bound** (`bind`): exactly one animal confirmed,
        that may work, with a running lane; and that lane's next trial runs (`turn`). Nothing else
        binds a trial, and a lane switches only here, between trials.

        **A fault pauses the kiosk** (the plan's Task 16; the design §5.6): each boundary reads
        what pauses it (`_sense`) after the display's refresh, so while any source is faulted the
        screen keeps its between-trials look, no trial is bound and no lane's turn is taken, the
        animals' arrivals and the staff's assertions still logged; **the kiosk resumes by itself**
        at the first boundary that finds every source clear. Identity that refuses to answer is not
        asked who is at the screen, nor who drank a dose, until it answers again."""
        if self.ended:
            raise RuntimeError(f"kiosk session {self.session_id} has ended; it takes no boundary")
        if self.held is not None:
            # Held after a restart (`resume`): no boundary, so no lane and no trial.
            return
        # A lane fault the service never took is let go here, its exception with it (the Task 15
        # re-review 2, M1): the next is this boundary's own.
        self.lane_fault = None
        # A trial's `charged` and `numbered` rows that a failed write left kept (`_Charges.flush`,
        # `_flush_numbered`), who drank each dose where that was not written
        # (`_flush_attributions`), the `lane_row` rows a lane's refused record left, and each animal's
        # dose rows (`_flush_doses`), written first: the session log's raising, an animal's own
        # record's warned and passed (the PI, 2026-12-09). Then each lane file that owes rows is
        # given them if it takes them now (`_catch_up`; the plan's Task 15b).
        self._charges.flush(self)
        self._flush_attributions()
        self._flush_numbered()
        self._flush_doses()
        self._catch_up()
        # The words sent since the last boundary, and a clock pair when one is due (`_lab_time`).
        self._lab_time()
        # The bridge's log and the scale's samples since then (`_flush_bridge`).
        self._flush_bridge()
        # The first boundary past local midnight says the lab day turned (`_lab_day_boundary`).
        self._lab_day_boundary()
        self.display.idle()
        # Who is at the screen, read before what pauses the kiosk: identity that refuses to say is
        # its fault, said by `_sense` with the rest.
        faults = self._faulting
        try:
            reading = self.identity.latest()
        except Exception as refused:  # noqa: BLE001 -- identity's fault, said by `_sense`
            faults.causes[0] = refused.with_traceback(None)
            faults.seen[0] = True
            reading = None
        # The reading the page shows, with its confidence (`frame`), as this boundary read it.
        self._page.reading = reading
        # **What pauses the kiosk, read** (`_sense`): a fault's rows and its warning, or its clearing.
        self._sense()
        paused = self._paused
        if reading is None or IDENTITY in paused:
            # Nobody can be said to be at the screen, or not: the staff's assertions are still
            # logged, and nothing else is asked of identity until it answers again.
            self._staff(None)
            self._attribute(ask=False)
            self._flush_doses()
            self._fault_said = None
            return
        animal = _identity.confirmed(reading, self.settings.threshold)
        seen = (animal, reading.seen, reading.source)
        last = self._seen
        if last is None or last[0] != animal or last[2] != seen[2] or (
                animal is None and last[1] != reading.seen):
            self._seen = seen
            at = self.wall()
            # **Idle time** (the design §5.7: a gap counts "idle time with nobody confirmed"): from
            # the boundary that first sees nobody confirmed to the one that next sees an animal.
            if animal is None:
                if self._idle_since is None:
                    self._idle_since = at
            elif self._idle_since is not None:
                self._idle_s += max(0.0, at - self._idle_since)
                self._idle_since = None
            self.log.row("seen", at, animal=animal, seen=reading.seen,
                         confidence=reading.confidence, source=reading.source,
                         by=None if reading.by is None else _actor_map(reading.by))
            if reading.seen == "unknown":
                self._unknown_face(at)
            if animal is not None and animal not in self.lanes:
                # An arrival with no lane asks for one (the module docstring).
                self.open_lane(animal, at)
        self._staff(reading)
        # A dead camera's answer is its last reading's: who drank a dose waits until it answers.
        self._attribute(ask=CAMERA not in paused)
        self._flush_doses()
        # **No new trial while the kiosk is paused** (the plan's Task 16): `turn` takes none.
        binding = bind(reading, self)
        if binding is not None and self._room(binding.animal):
            self.turn(binding.animal, binding)
        # A boundary that raised nothing: the next fault is a new one (`fault`; XC-688).
        self._fault_said = None
        if self._synced != self.log.memory.written and self.pump is not None:
            # What the log has gained, synced by the doses' thread and not waited for: a power cut
            # then
            # leaves the outcomes and the drinkers of every trial but the last (the design §5.5a).
            self._synced = self.log.memory.written
            self.pump.sync(self.log.path)

    def ready(self) -> bool:
        """**Whether the next boundary binds a trial** (`bind`, read now), so its service takes the
        next pass at once rather than after a console's wait: trials run back to back, each paced
        by the display (XC-687). **Never while the kiosk is paused** (the plan's Task 16), nor
        while identity refuses to say who is there: the service then waits between passes as for an
        idle kiosk, and each boundary reads the faults again, so it resumes by itself without
        spinning. **Nor while the pump is still pouring** (`_poured`; the reward structure's §12): the
        service then waits no longer than the pour has left (`pour_left_s`), so the trial starts as
        the pour ends, and no pass is taken in between, since a display's idle does not wait."""
        if self.ended or self.held is not None or self.paused_for is not None:
            return False
        try:
            reading = self.identity.latest()
        except Exception:  # noqa: BLE001 -- identity's fault, said at the next boundary
            return False
        binding = bind(reading, self)
        return binding is not None and self._room(binding.animal)

    def pour_left_s(self) -> float:
        """**How long the service may wait before its next pass while the pump pours** (the reward
        structure's §12): no longer than the pump says it still owes, nor past the wait's bound, so
        the next boundary asks again as the pour ends or as the bound passes; `math.inf` when no
        wait is running."""
        if self._pour_wait is None or self.pump is None:
            return math.inf
        began, bound = self._pour_wait
        return max(0.0, min(_pour.pouring(self.pump), began + bound - self.wall()))

    def _room(self, animal: str) -> bool:
        """**Whether `animal`'s next trial may start: the pump has finished pouring, and its queue
        has room for all that trial can pay** (`bridge.Pump.room`; wl-touchtrain's note §4: wl-juicer's
        queue holds 15 doses, drops what is past them, and only wl-xcon's pacing keeps it from
        filling). With either not so, no trial starts at this boundary.

        **No trial starts until the pump has finished every dose before it** (the reward structure's
        §12, the PI's item 11, 2026-12-19; stricter than the room this asked alone until then), so
        every trial starts with the queue empty, whatever room it has (`_poured`). **A trial that can
        pay more than the queue holds**, or whose most cannot be told (`_pays`), is still told to staff,
        once: a reward it earns past what the pump then has room for is refused, never dropped unsaid
        -- charged, marked `pump_raised`, and the kiosk paused for the pump (`bridge.Port.ready`). A
        pump that says nothing of its room has it."""
        if not self._poured():
            return False
        room = getattr(self.pump, "room", None)
        if room is None:
            return True
        most = getattr(self.pump, "most", None)
        owed = self._pays(animal)
        return room() >= (owed if most is None else min(owed, most))

    def _poured(self) -> bool:
        """**Whether the pump has finished pouring** (`pour.finished`; item 11), asked by `_room` at a
        boundary that would bind a trial. **A thin call site, off the welfare list** (the plan's Call
        6): what is decided -- the bound and the sentence -- is `pour`'s. **A wait has the same bound
        as a rig's** (the controller's ruling F13): it begins at the first boundary that finds the
        pump still pouring, bounded by the doses it still owed then, at its own pace, plus the margin
        (`pour.still_owed_bound_s`), on the kiosk's wall. **Past the bound the kiosk pauses for the
        pump**, item 11's sentence its cause, as a pump that failed a dose pauses it
        (`_Faults.pump_raised`, read by the next boundary's `_sense`): its `fault` row by the pump,
        the sentence warned, until the console's pump retry wait is over, when a new wait begins. No
        pump, nothing to wait for."""
        pump = self.pump
        if pump is None:
            return True
        now = self.wall()
        if self._pour_wait is None:
            if _pour.finished(pump):
                return True
            self._pour_wait = (now, _pour.still_owed_bound_s(pump))
        began, bound = self._pour_wait
        said = _pour.check(pump, now - began, bound)
        if said is None:
            return False
        self._pour_wait = None
        if isinstance(said, _pour.NotPoured):
            self._faulting.pump_raised = RuntimeError(said.sentence)
            return False
        return True

    def _pays(self, animal: str) -> float:
        """**The most doses one trial of `animal`'s task can pay**, by its rewards as they stand now
        (`_most_paid`, over every trial structure the task has, since its plan may play any);
        infinite where a trial could pay again and again. **At the rewards that trial will play with**:
        one staged now applies as its pass begins, before it starts (`taskd.Session._apply_staged`),
        the last staged of one name standing. Worked out again only when a reward changes.

        **Counted from the trial's size table** (the reward structure's §10; the controller's
        ruling F4): a table built as the lane's session builds one (`sizes.build`), at the kiosk's
        calibration and with the values staged now in place of their sizes' own, each size its
        whole doses there; and the task's default size, whose entry the trial's rule has not yet
        picked, at the most of every declared size, so it is never too few. One that cannot be
        built, the most cannot be told: infinite.

        **And a token task's exchange** (the reward structure plan's Task 14; the controller's
        ruling F41): each `Exchange` and each `Token` gaining tokens counts as the dearest exchange
        entry (`run.EXCHANGED`), its size's maximum in doses; an exchange size with no maximum to
        read, infinite. **An exchange at the trial's boundary** (every N trials or a block's end;
        the plan's Task 16) counts the same once more, since it is paid in the trial's turn."""
        lane = self.lanes[animal]
        session = lane.session
        rewards = lane.rewards
        held = session.welfare.bounds
        staged = {name: now for name, _, now, _, bounded, *_ in session.staged if bounded}
        ceilings = dict(held.ceilings)
        for name, now in staged.items():
            ceiling = ceilings.get(name)
            if ceiling is not None:
                ceilings[name] = Ceiling(now, ceiling.maximum, ceiling.unit)
        # And each reward setting staged (the reward structure plan's Task 8), over those in force.
        settings = {**session.reward_settings(),
                    **{name: now for name, _, now, *_ in session.staged
                       if is_reward_setting(name)}}
        try:
            if rewards is None:
                raise ValueError("no run")
            table = _sizes.build(rewards, settings,
                                 Bounds(held.subject, ceilings, held.minima),
                                 Pick(rewards.default, "default"),
                                 ml_per_dose=self._ml_per_dose())
        except (ValueError, TypeError):
            return math.inf
        doses = {name: entry.doses for name, entry in table.sizes.items()}
        doses[rewards.default] = max(doses.values(), default=0)
        if lane.tokens is not None:
            exchanged = held.ceilings.get(getattr(lane.tokens.exchange, "size", None))
            doses[EXCHANGED] = math.inf if exchanged is None else exchanged.maximum
        if lane.pays is None or lane.pays[0] != doses:
            most = max((_most_paid(structure, doses) for structure in lane.structures),
                       default=math.inf)
            # **And an exchange its boundary pays** (the plan's Task 16, item T3): a lane whose
            # tokens exchange every N trials or at a block's end pays it before its trial's line,
            # in the same turn, so its trial's room counts the dearest exchange once more.
            if lane.tokens is not None and any(isinstance(trigger, (EveryN, EndOfBlock))
                                               for trigger in lane.tokens.triggers):
                most += doses[EXCHANGED]
            lane.pays = (doses, most)
            held = getattr(self.pump, "most", None)
            if held is not None and most > held:
                said = (f"{animal}'s task can pay {most:g} doses in one trial"
                        if math.isfinite(most) else
                        f"{animal}'s task can pay again and again in one trial")
                self._warn(f"{said}, and the pump's queue holds {held}. Each of its trials starts "
                           f"only once the pump has given every dose before it, and a dose past what "
                           f"the queue has room for is not given: it is recorded as not received, "
                           f"and the kiosk pauses for the pump")
        return lane.pays[1]

    def _sense(self) -> None:
        """**What pauses the kiosk, read at a boundary** (the plan's Task 16; the design §5.6): each
        source of `FAULT_SOURCES` read now (`_Faults.check`), or found faulted in the trial's frames
        since the last boundary (`_Faults.seen`), or the pump having raised giving a dose
        (`_Faults.pump_raised`). **A fault that begins** is a `fault` row named by its source's own
        system actor (`PAUSED_BY`), its sentence -- what stopped and why, and what it waits for --
        warned on the console and kept as one of the faults each lane's next gap names; **a pump that
        raises again while it is paused** begins its wait again, in a `fault` row of its own with the
        new `retry_at`, which a restart reads, its sentence the pause's from then and warned too;
        **one that clears** is a `fault_cleared` row and a warning saying the kiosk goes on.
        `paused_for` is the first pause still open. A fault found only in a trial and clear by its
        boundary is both rows, at once: the trial it ended is accounted for. Both rows carry `source` and `pauses`,
        and never `animal` or `file`, which an animal's own record's fault rows carry (the plan's
        Tasks 15 and 15b), so no reader takes one for the other. Written with the boundary's other
        kept rows (`_flush_numbered`): a session log that refuses them keeps them and raises, as
        its failures do."""
        faults = self._faulting
        raised, faults.pump_raised = faults.pump_raised, None
        paused = self._paused
        if raised is not None:
            # **A pump that failed a dose is latched for the console's wait** (the PI, 2026-12-10:
            # "Retry after a set time"), **a pump that says it is clear included** (the PI,
            # 2026-12-12: "Always wait the set time").
            at = self.wall()
            self._pump_retry_at = at + self.settings.pump_retry_s
            if PUMP in paused:
                # Already paused for it, by its reading or by an earlier raise, and a press given
                # meanwhile raised: the wait begins again, and a restart must find the last one.
                sentence = _paused_sentence(
                    PUMP, raised, self.session_id, self._until(PUMP), at, self._pump_retry_at,
                    self.settings.pump_retry_s)
                paused[PUMP] = sentence
                entry = self._fault_entries.get(PUMP)
                if entry is not None:
                    entry["why"] = sentence
                self._rows_owed.append(("fault", at, {
                    "by": _actor_map(PAUSED_BY[PUMP]), "source": PUMP, "pauses": True,
                    "retry_at": self._pump_retry_at, "why": sentence}))
                self._warn(sentence)
        index = 0
        for source in FAULT_SOURCES:
            now = faults.check(index)
            seen = faults.seen[index]
            cause = faults.causes[index]
            if source == PUMP and raised is not None:
                seen, cause = True, raised
            faults.seen[index] = False
            faults.causes[index] = None
            index += 1
            if (now or seen) and source not in paused:
                at = self.wall()
                retry_at = self._pump_retry_at if source == PUMP else None
                sentence = _paused_sentence(source, cause, self.session_id, self._until(source),
                                            at, retry_at, self.settings.pump_retry_s)
                paused[source] = sentence
                entry = {"at": at, "why": sentence}
                self._faults.append(entry)
                self._fault_entries[source] = entry
                fields = {"by": _actor_map(PAUSED_BY[source]), "why": sentence, "source": source,
                          "pauses": True}
                if source == PUMP and self._pump_retry_at is not None:
                    fields["retry_at"] = self._pump_retry_at
                self._rows_owed.append(("fault", at, fields))
                self._warn(sentence)
            if not now and source in paused:
                del paused[source]
                at = self.wall()
                retried = source == PUMP and self._pump_retry_at is not None
                if source == PUMP:
                    self._pump_retry_at = None
                sentence = _resumed_sentence(source, self.session_id, paused, retried,
                                             self.settings.pump_retry_s)
                entry = self._fault_entries.pop(source, None)
                if entry is not None:
                    entry["until"] = at
                self._rows_owed.append(("fault_cleared", at, {
                    "by": _actor_map(PAUSED_BY[source]), "why": sentence, "source": source,
                    "pauses": True}))
                self._warn(sentence)
        self.paused_for = next(iter(paused.values()), None)
        self._flush_numbered()

    def _until(self, source: str) -> str:
        """What a pause of `source` waits for, in words: a pump that raised waits for the console's
        retry wait (the PI, 2026-12-10 and 2026-12-12), and one with no reading of its own never for a
        reading it does not have."""
        if source == PUMP and not self._faulting.reads_pump:
            return (f"its pump retry wait of {_wait(self.settings.pump_retry_s)} is over (the "
                    f"pump cannot say it is clear, so the next reward tests it)")
        return _UNTIL[source]

    def _staff(self, reading: _identity.Reading | None) -> None:
        """**The staff's assertions, in the session log** (D17; the plan's Task 10): each change
        `identity.Asserted.log` holds since the last boundary an `assertion` row; and while an
        assertion holds, the camera read too (`_under_assertion`). An identity with no staff
        source has neither. **With no `reading`** -- identity refusing to answer, a pause (the
        plan's Task 16) -- the changes alone."""
        changes = getattr(self.identity, "log", None)
        if changes is not None and len(changes) > self._assertions:
            at = self.wall()
            for change in changes[self._assertions:]:
                self.log.row("assertion", at, what=change.what, animal=change.animal,
                             by=_actor_map(change.by), mono=change.at)
            self._assertions = len(changes)
        if reading is None:
            return
        camera = getattr(self.identity, "camera", None)
        if reading.source == "staff_asserted" and camera is not None:
            self._under_assertion(reading, camera())
        else:
            self._camera_seen = None
            self._disagreed = None

    def _under_assertion(self, asserted: _identity.Reading, reading: _identity.Reading) -> None:
        """**The camera while a staff assertion holds** (the design §5.3): its answers are logged,
        a `seen` row naming the assertion each time what it saw changes, and override nothing.
        **When it confirms another animal than the one asserted** (the plan's Review Focus 4: an
        assertion left on), a warning names both, on the console and as an `assertion` row, once
        per spell: the spell ends when the camera sees nobody, confirms the animal asserted or
        confirms a third, or the assertion changes; a reading it is unsure of ends none."""
        animal = _identity.confirmed(reading, self.settings.threshold)
        seen = (animal, reading.seen)
        if self._camera_seen != seen:
            self._camera_seen = seen
            self.log.row("seen", self.wall(), animal=animal, seen=reading.seen,
                         confidence=reading.confidence, source=reading.source, by=None,
                         asserted=asserted.animal)
        if animal is None:
            if reading.seen == "nobody":
                self._disagreed = None
            return
        if animal == asserted.animal:
            self._disagreed = None
            return
        spell = self._disagreed
        if spell is not None and spell[0] is asserted and spell[1] == animal:
            return
        self._disagreed = (asserted, animal)
        by = asserted.by
        at = self.wall()
        self.log.row("assertion", at, what="camera_disagrees", animal=asserted.animal,
                     by=_actor_map(by), camera=animal)
        self._warn(f"{by} asserts {asserted.animal} is at the kiosk, and the camera confirms "
                   f"{animal}: trials and doses go to {asserted.animal} while the assertion "
                   f"holds; end it if {asserted.animal} is not there")

    def _unknown_face(self, at: float) -> None:
        """**An unknown face between trials** (the design §5.3): an `unknown_face` row, with the
        camera's frame kept in `<sid>/kiosk/faces/` while the session's frames are within their
        bounds (`Settings.frames` frames and `Settings.frame_bytes` bytes); past them, rows without
        frames, saying so, and one warning for the session."""
        settings = self.settings
        try:
            frame = self.identity.frame()
        except Exception:  # noqa: BLE001 -- identity's fault, said by `_sense`; the row says no frame
            frame = None
        kept = why = None
        if frame is None:
            why = "the camera gave no frame"
        elif (self._frames >= settings.frames
              or self._frame_bytes + len(frame) > settings.frame_bytes):
            why = (f"the session's unknown-face frames are at their bounds ({settings.frames} "
                   f"frames, {settings.frame_bytes} bytes)")
            if not self._frames_warned:
                self._frames_warned = True
                self._warn(f"kiosk session {self.session_id} keeps no more unknown-face frames: "
                           f"{why}; unknown faces are still logged, without a frame")
        else:
            try:
                kept = self._kept_face(frame)
            except OSError as failed:
                why = f"its frame could not be written ({_cause(failed)})"
            else:
                self._frames += 1
                self._frame_bytes += len(frame)
        self.log.row("unknown_face", at, frame=kept, bytes=None if frame is None else len(frame),
                     why=why)

    def _kept_face(self, frame: bytes) -> str:
        """**A camera frame kept in `<sid>/kiosk/faces/`**, and its name there: numbered after the last,
        and **never over one already there** (the final review, I4) -- one whose number is taken, by a
        picture the session log does not hold, gets the next after every picture in the folder. A
        frame half written is taken back. Raises the disk's `OSError`."""
        folder = self.directory / FACES
        folder.mkdir(exist_ok=True)
        ending = "pgm" if frame.startswith(b"P5") else "bin"
        for _ in range(2):
            self._last_face += 1
            path = folder / f"face-{self._last_face:04d}.{ending}"
            try:
                handle = path.open("xb")
            except FileExistsError as taken:
                held = taken
                self._last_face = _last_face(folder)
                continue
            try:
                with handle:
                    handle.write(frame)
            except OSError:
                path.unlink(missing_ok=True)
                raise
            return f"{FACES}/{path.name}"
        raise held

    def _warn(self, sentence: str) -> None:
        """A warning on the console, through its service (`LaneParts.warn`); a kiosk given no parts
        has its session log alone."""
        if self.parts is not None:
            self.parts.warn(sentence)

    def route(self, command: _link.ToLane) -> None:
        """**A command for one animal's lane** (the module docstring; the plan's Task 9, items 4 and
        5): `Pause`, `Resume` and `Stop` set the lane's state, each with its row, a stop ending its
        run there; an `EditAssignment` proposes a new version of the animal's assignment (`_edit`);
        every other command is handed to the lane's `Session` at the boundary its run is parked at,
        which judges it as a rig's judges it, against the lane's own bounds, and stages it for the
        lane's next trial. Refused (`link.CommandRefused`, with nothing done): a manual reward, which
        names no animal here (item 6); an animal with no lane; and any command for a lane stopped
        for the session."""
        if self.ended:
            raise RuntimeError(f"kiosk session {self.session_id} has ended; it routes nothing")
        inner, animal = command.command, command.animal
        by = getattr(inner, "by", None)
        name = inner.name if isinstance(inner, _link.SetParameter) else inner.KIND

        def refused(why: str) -> _link.CommandRefused:
            return _link.CommandRefused(name, by, why)

        if self.held is not None:
            raise refused(f"kiosk session {self.session_id} is held, not resumed: {self.held}; "
                          f"nothing was done")
        if isinstance(inner, _link.ManualReward):
            raise refused(
                f"a manual reward in a kiosk names no animal: it is given at the spout and charged "
                f"to the animal seen at the spout drinking it, or recorded unattributed when the "
                f"camera sees none or cannot tell which (the PI, 2026-12-06), so one sent to "
                f"{animal}'s lane is refused; no reward was given")
        lane = self.lanes.get(animal)
        if lane is None:
            raise refused(f"{animal} has no lane in kiosk session {self.session_id}: a lane opens "
                          f"as its animal is first confirmed, from its bounds and its approved "
                          f"assignment; nothing was done")
        if lane.state == STOPPED:
            raise refused(f"{animal}'s lane is stopped for the rest of kiosk session "
                          f"{self.session_id}; nothing was done")
        at = self.wall()
        if isinstance(inner, _link.Pause):
            if lane.state == PAUSED:
                raise refused(f"{animal}'s lane is paused already; nothing was done")
            lane.state = PAUSED
            # One of its break's pauses, for its next gap row (`_gap`), until it is resumed.
            lane.pauses.append({"began": at, "ended": None, "by": _actor_map(by)})
            self.log.row("lane_paused", at, animal=animal, by=_actor_map(by))
        elif isinstance(inner, _link.Resume):
            if lane.state != PAUSED:
                raise refused(f"{animal}'s lane is not paused, so there is nothing to resume; "
                              f"nothing was done")
            lane.state = RUNNING
            if lane.pauses and lane.pauses[-1]["ended"] is None:
                lane.pauses[-1]["ended"] = at
            self.log.row("lane_resumed", at, animal=animal, by=_actor_map(by))
        elif isinstance(inner, _link.Stop):
            # The lane's run ends here, at the boundary it is parked at, with who stopped it: its
            # `Session` takes the stop and one pass ends the run, with no trial.
            self._stopped(lane, at, by, f"stopped by {by}")
            lane.session._command(inner, lane.boundary)
            try:
                lane.trials.send(Turn.RUN)
            except StopIteration:
                return
            raise RuntimeError(f"{animal}'s lane took its stop and its run did not end")
        elif isinstance(inner, _link.EditAssignment):
            self._edit(lane, inner, at, refused)
        else:
            lane.session._command(inner, lane.boundary)
            lane.session.publish()

    def _edit(self, lane: Lane, edit: _link.EditAssignment, at: float,
              refused: Callable[[str], _link.CommandRefused]) -> None:
        """**An assignment edited mid-session** (`route`): judged as `assignment.propose` judges it,
        then -- when it changes the lane's settings alone -- its changed settings handed to the
        lane's `Session` as one apply (`link.ApplyMany`), judged together and refused whole, staged
        for its next trial; only then proposed, the lane's `config.json` recording the version it
        now runs under (the controller's ruling for Tasks 9 and 14), and an `assignment_edit` row
        saying it applies from the lane's next trial. A change to the run itself -- its task, plan,
        stage or length -- or a setting taken away is its next session's: proposed, the lane
        playing on under the version its `config.json` keeps. Refused whole, nothing proposed: an
        edit of another animal's assignment, one `propose` refuses, one the lane refuses."""
        animal, by = lane.animal, edit.by
        if edit.animal != animal:
            raise refused(f"an edit of {edit.animal}'s assignment was sent to {animal}'s lane; "
                          f"nothing was proposed")
        if not isinstance(edit.fields, Mapping):
            raise refused("an assignment edit is a map of the fields it sets; nothing was proposed")
        try:
            new = _assignment.recorded(_assignment.proposed(self.subjects, animal, edit.fields, by))
        except (_assignment.Refused, _assignment.Torn) as why:
            raise refused(f"{animal}'s assignment is not edited: {why}; nothing was proposed") \
                from None
        runs = lane.assigned
        changed = [field for field in _assignment.FIELDS if new[field] != runs[field]]
        live = (set(changed) <= {"values"} and set(runs["values"]) <= set(new["values"]))
        if live:
            values = runs["values"]
            changes = tuple(_link.SetParameter(name, value, by)
                            for name, value in new["values"].items() if values.get(name) != value)
            session = lane.session
            heard = len(session.refusals) + session.refusals_dropped
            if changes:
                session._command(_link.ApplyMany(changes=changes, cid=f"assignment-v{new['version']}",
                                                 by=by), lane.boundary)
            if len(session.refusals) + session.refusals_dropped != heard:
                raise refused(f"{animal}'s lane refused the edit's settings ({session.refusals[-1][2]}); "
                              f"nothing was proposed")
        held = _assignment.recorded(
            _assignment.propose(self.subjects, animal, edit.fields, by, clock=self.wall))
        if live:
            self._rerecord(lane.animal, held)
            lane.assigned = held
            lane.session.publish()
        self.log.row("assignment_edit", at, animal=animal, by=_actor_map(by),
                     version=held["version"], was=runs["version"], fields=changed,
                     applies="next_trial" if live else "next_session")

    def turn(self, animal: str, binding: Binding | None = None) -> bool:
        """**One pass of `animal`'s lane's run** (the module docstring): whether it took one. A lane
        paused or stopped, or none, takes none. **Its trial is bound to `binding`** (`bind`; `step`
        gives it): the lane's watch watches for it (`Watch`), a reward is charged to it alone
        (`charge`), and the trial's row says who it was bound to and how (`identity_source`, and
        `asserted_by` for a staff assertion); a pass with none binds nothing, and a reward in it is
        refused. A trial it runs is the lane's `count` unless it ended `animal_changed`, which
        counts for neither animal and is a `swap` row naming both. A run that ends at its pass --
        its own scheduled stop, its plan or its trials done -- stops the lane, saying why; one that
        raises -- a fault, a reward refused (`Uncalibrated`, `Unbound`, a dose past its ceiling)
        -- stops it too, and the exception goes on; but Ctrl-C at `wlx taskd`, the process
        stopping, stops no lane (the Task 12 re-review 2, I4), and neither does a row its own
        record's file refuses, which its keeper carries on the session log (`_LaneFiles`; the plan's
        Task 15b), nor a pump that raises giving a charged dose, which pauses the whole kiosk.

        **While the kiosk is paused no lane takes a turn** (the plan's Task 16), and **a fault in a
        trial's frames ends it `fault`, unpaid** (`Watch`); the trial's end reads what pauses the
        kiosk (`_sense`), so its `fault` row is written at that boundary and the lane goes on,
        running, once the fault clears."""
        if self.ended:
            raise RuntimeError(f"kiosk session {self.session_id} has ended; no lane takes a turn")
        if binding is not None and binding.animal != animal:
            raise ValueError(f"a trial bound to {binding.animal} cannot be {animal}'s")
        lane = self.lanes.get(animal)
        if lane is None or lane.state != RUNNING or self.paused_for is not None:
            return False
        # A lane fault from an earlier pass that nothing took (the Task 15 re-review 2, M1).
        self.lane_fault = None
        session, watch = lane.session, lane.watch
        # A boundary: the lab day turned past local midnight is said before the trial
        # (`_lab_day_boundary`), and the trial is filed to the day it starts on.
        self._lab_day_boundary()
        now = self.wall()
        session.trial_identity = {
            "identity_source": None if binding is None else binding.source,
            "asserted_by": None if binding is None or binding.by is None
            else _actor_map(binding.by),
            # The animal's own count, which the trial takes unless it ends `animal_changed`
            # (`taskd.Session.trials` writes null then; the design §5.7).
            "trial_in_animal": lane.count + 1,
            # **The lab day it starts on** (the plan's Call 7: a trial belongs to the day it
            # started; Task 15), whatever day its dose is charged on.
            "lab_day": lab_day(now),
            # **And the instant it starts**, on its start row (the plan's Task 19: an animal's
            # first and last activity of a lab day, which wl.works files).
            "at": now}
        # **The gap its trial owes** (`_gap`; the design §5.7), written by its session as the trial
        # starts, at the boundary, and by none if the pass runs no trial.
        session.trial_gap = self._gap(lane, now)
        issued = self._issued
        self.bound = binding
        self._in_trial = True
        watch.arm(binding)
        faulted = False
        try:
            lane.boundary = lane.trials.send(Turn.RUN)
        except StopIteration:
            self._stopped(lane, self.wall(), None, session.stopped_because,
                          fault=session.stop_kind == "fault")
        except KeyboardInterrupt:
            # **Ctrl-C at `wlx taskd` mid-trial is the process stopping** (the Task 12 re-review 2,
            # I4; the coordinator's ruling, 2026-12-07): the trial and its run end as a rig's do
            # (`INTERRUPTED`), and the lane is not stopped -- no `lane_stopped` row -- so the
            # restart goes on from that run, as from one between trials.
            faulted = True
            raise
        except BaseException as fault:
            faulted = True
            self._stopped(lane, self.wall(), None, session.stopped_because
                          or _cause(fault), fault=True)
            # **What staff are told, naming the animal** (the Task 15 re-review, R1): said by the
            # service that contains the fault (`Service._kiosk_fault`), in place of its "still open".
            self.lane_fault = (fault, _lane_faulted(animal, self.session_id, fault))
            raise
        else:
            if self._issued != issued:
                ended = self.wall()
                lane.last_index = self._issued
                if watch.to is not None:
                    self.log.row("swap", ended, animal=animal, to=watch.to, index=self._issued)
                # **Counted unless it ended `animal_changed`**, which counts for neither animal
                # (the design §5.3), as its line's `trial_in_animal` says: by its outcome.
                outcomes = session.recent_outcomes
                if not (outcomes and outcomes[-1] == Outcome.ANIMAL_CHANGED.value):
                    lane.count += 1
                    self._ran[animal] = self._ran.get(animal, 0) + 1
                # Its break begins: the next gap is measured from this trial's end (`_broke`).
                self._broke(lane, ended)
        finally:
            self.bound = None
            self._in_trial = False
            session.trial_gap = None
            watch.arm(None)
            # **The trial's `charged` rows, at its end** (`_Charges`; the PI, 2026-12-07), never in
            # its frames. A write that fails keeps them for the next boundary; it is said unless the
            # trial's own fault is already on its way, which it would hide.
            try:
                # What the pump says became of the trial's doses, before their rows are written.
                self._settle()
                self._charges.flush(self)
                self._flush_numbered()
                self._flush_doses()
                # What pauses the kiosk, read at the trial's end: a fault its frames met, said now.
                self._sense()
            except OSError:
                if not faulted:
                    raise
            finally:
                # Its words, and a clock pair when due, at its end (`_lab_time`); and the bridge's
                # log and scale (`_flush_bridge`): neither raises.
                self._lab_time()
                self._flush_bridge()
        return True

    def charge(self, binding: Binding | None, ref: str) -> float:
        """**The only path from a trial's reward to a dose** (the design §5.3 and §5.5; the PI's
        welfare approval of 2026-12-06, items 8, 10, 11 and 12): the reward `ref` of the trial in
        flight, charged to the lane that trial is bound to and no other, through that lane's own
        `Welfare.deliver_doses` -- its own ceiling, its value a whole number of doses, each the
        volume the pump's calibration record gives (`calibration.ml_per_dose`) -- and in the
        session's `ledger` as the next dose, earned by the bound animal, before the pump runs. Its
        mL are returned. **Who drank it** is asked of identity at the boundaries after
        (`_attribute`), unless a staff assertion holds now, whose animal is bound as its drinker
        here, at the charge (item 10). **Refused**, nothing given or charged: no binding, one that is
        not the trial in flight's, or one whose lane is gone or not running (`Unbound`); no
        calibration record (`Uncalibrated`): a dose count is never charged as mL; and a `ref` not
        in the lane's trial size table, or no table (`Exceeded`). **What it pays is that table's
        entry** (`taskd.Session.table`, built at the trial's boundary; the PI's item 5,
        2026-12-19): its whole doses, checked again against their maximum by `deliver_doses`.

        Welfare-critical (`docs/design/architecture.md`): it is how a reward reaches fluid."""
        if self.ended:
            raise RuntimeError(f"kiosk session {self.session_id} has ended; it charges nothing")
        lane = None if binding is None else self.lanes.get(binding.animal)
        if binding is None or binding is not self.bound or lane is None or lane.state != RUNNING:
            raise Unbound(f"{ref!r} is refused: a reward is charged only to the animal the trial in "
                          f"flight is bound to, and {binding!r} is not that trial's binding; no "
                          f"reward was given and nothing was charged")
        calibration = self.calibration
        if calibration is None:
            raise Uncalibrated(f"{ref!r} for {binding.animal} is refused: {self.uncalibrated}; no "
                               f"reward was given and nothing was charged")
        # **Its doses are the lane's trial table's** (the PI's item 5, 2026-12-19): `ref` resolved
        # in the table its session built at this trial's boundary, a name not in it refused here,
        # before a dose is numbered.
        table = lane.session.table
        try:
            if table is None:
                raise KeyError(f"{ref!r} is refused: no trial's size table is in force")
            entry = table.entry(ref)
        except KeyError as missing:
            raise _welfare.Exceeded(f"{missing.args[0]} for {binding.animal}; no reward was "
                                    f"given and nothing was charged") from None
        self._issued_doses += 1
        dose = self._issued_doses
        self._owed[dose] = ((binding.animal, binding.source, binding.by), self._asserted())
        return lane.session.welfare.deliver_doses(
            entry, calibration.ml_per_dose, lane.session.wall_now(), dose=dose, ledger=self.ledger)

    def _stopped(self, lane: Lane, at: float, by: Actor | None, why: str,
                 fault: bool = False) -> None:
        """The lane stopped for the session, with its row: who stopped it, if a person did, why, and
        `fault` true where a fault stopped it, not a person or its own stop (the plan's Task 19:
        `/health` is `down` while that animal can no longer earn water)."""
        lane.state = STOPPED
        self.log.row("lane_stopped", at, animal=lane.animal,
                     by=None if by is None else _actor_map(by), why=why,
                     **({"fault": True} if fault else {}))

    def manual_reward(self, by: Actor) -> float:
        """**A manual reward at the kiosk** (the PI's item 6 as he changed it, 2026-12-06): the
        setting's doses (`Settings.manual_doses`, three to start), given at the spout, whoever is
        there, through `welfare.Ledger.give` -- charged in the session's ledger as the next dose,
        earned by nobody, before the pump runs -- with a `manual_reward` row saying who pressed,
        the cap, whose limit it was and who was seen. It is received by the animal seen drinking
        it, or, with none seen or none told apart, recorded unattributed, in no animal's figures,
        listed for staff (`ledger.unattributed()`) and warned on the console (`_attribute`); a staff
        assertion holding now binds its animal as the drinker, here. Its mL are returned. No lane's
        `Welfare` is charged: it names no animal and nobody earned it.

        **Capped** (the PI, 2026-12-06, asked in the UI: "Animal's reward limit";
        `welfare.manual_cap`): never past the per-trial reward limit -- `reward_correct`'s maximum,
        in doses (`taskd.MANUAL_REWARD_ENTRY`) -- of the animal confirmed at the spout now (the
        camera's at the threshold, or a staff assertion: `identity.confirmed`); with nobody
        confirmed, or one with no limit, the smallest among the kiosk's lanes. **`MANUAL_REWARD` is
        strobed first** on the shared card, through the kiosk's word log, as a rig's press strobes
        it (XC-644); it names no animal, as the press names none.

        **Refused**, nothing given, charged or strobed: with no calibration record
        (`Uncalibrated`); and (`ManualRefused`) with no lane's limit to cap it, past its cap --
        never trimmed -- or with no `MANUAL_REWARD` code in the allocation."""
        if self.ended:
            raise RuntimeError(f"kiosk session {self.session_id} has ended; it gives no reward")
        if self.held is not None:
            raise ManualRefused(f"kiosk session {self.session_id} is held, not resumed: "
                                f"{self.held}; no reward was given")
        calibration = self.calibration
        if calibration is None:
            raise Uncalibrated(f"a manual reward is given at the spout and charged to the animal "
                               f"seen drinking it, and {self.uncalibrated}; no reward was given")
        doses = self.settings.manual_doses
        # Identity that refuses to answer, or a stopped camera holding the reading it stopped on (a
        # pause, the plan's Task 16; its review's M1), sees nobody: the press is staff's to give,
        # capped as for nobody seen, and who drank it is asked once it answers.
        try:
            seen = (None if IDENTITY in self._paused or CAMERA in self._paused
                    else _identity.confirmed(self.identity.latest(), self.settings.threshold))
        except Exception:  # noqa: BLE001 -- identity's fault, said by `_sense`
            seen = None
        try:
            cap, cap_of = _welfare.manual_cap(
                MANUAL_REWARD_ENTRY, doses, seen,
                {animal: lane.session.welfare for animal, lane in self.lanes.items()})
        except _welfare.Exceeded as refused:
            raise ManualRefused(f"{refused}; no reward was given") from None
        code = None if self.parts is None else self.parts.manual_code
        if code is None:
            raise ManualRefused("this session's allocation has no MANUAL_REWARD event code, so "
                                "the recording could not show the reward; no reward was given")
        # A pump that can say beforehand why it cannot give them now (`bridge.Pump.ready`: the bridge
        # at fault, or its queue still full) is asked before anything is charged.
        ready = getattr(self.pump, "ready", None)
        unready = None if ready is None else ready(doses)
        if unready is not None:
            raise ManualRefused(f"{unready}; no reward was given")
        self._issued_doses += 1
        dose = self._issued_doses
        at = self._asked_at = self.wall()
        self._owed[dose] = (None, self._asserted())
        self._words.emit(code)
        self._press = ("manual_reward", at, {
            "by": _actor_map(by), "dose": dose, "doses": _dose_count(doses),
            "ml": _welfare.dose_ml(doses, calibration.ml_per_dose),
            "cap": cap, "cap_of": cap_of, "seen": seen, "event_code": code})
        try:
            try:
                ml = self.ledger.give(dose, doses, calibration.ml_per_dose, at, self.pump, cap=cap)
                self._given.append(dose)
            except Exception as failed:
                # **A dose the ledger charged is kept whatever the pump did** (the Task 15 review,
                # I1): `Ledger.give` charges before the pump runs, so a pump that raises leaves the
                # dose charged.
                self._keep_charged(failed)
                raise
            undelivered = self._settle()
            if undelivered is not None:
                # Given to the pump, which did not take it: a raise, as one it refuses at once is.
                raise undelivered
        except BaseException:
            # Its rows are written now, those of a dose a stop of the process cut short too, or kept
            # for the next boundary, which pauses the kiosk if the pump failed it (the plan's Task
            # 16; the PI, 2026-12-10), or for the kiosk's own stop (`stopped`).
            try:
                self._settle()
                self._charges.flush(self)
                self._flush_numbered()
            except OSError:
                pass
            raise
        # **Its `charged` and `manual_reward` rows, kept for the next boundary if this write fails**
        # (`_Charges`, `_flush_numbered`; the Task 15 review, I1), as a trial's are: the dose is
        # given and counted, so the press is not refused, and staff are told the log is behind,
        # whose next boundary that cannot write it stops trials as any failed log write does.
        try:
            self._charges.flush(self)
            self._flush_numbered()
        except OSError as failed:
            self._warn(f"a manual reward in kiosk session {self.session_id} was given (dose {dose}, "
                       f"{ml:g} mL), but its session log could not be written ({failed}): its "
                       f"rows are kept and written at the next boundary that can")
        if RESERVOIR in self._paused:
            # Staff's call, but said (the Task 16 review, M1): the pump ran on a reservoir that reads
            # empty, so the animal may have got less than was charged.
            self._warn(f"a manual reward in kiosk session {self.session_id} was given (dose {dose}, "
                       f"{ml:g} mL) while the reservoir reads empty: the animal may have got less "
                       f"than that; refill the reservoir")
        return ml

    def _hand_over(self, handed: "_dosing.Handed", ml: float) -> None:
        """**The dose just charged, for its line and the pump** (`dosing.Recorded`; the design
        §5.5a), in
        a trial's frame: what the ledger charged and what was asked with it. Refused, so nothing is
        given: `ml` of no dose charged and waiting."""
        dose = self._issued_doses
        charge = self.ledger._charges.get(dose)
        if charge is None or charge.ml != ml or dose in self._given or self._charges.holds(dose):
            raise _dosing.Unrecorded("no dose was charged for it")
        press = self._press
        handed.dose, handed.doses, handed.ml, handed.at = dose, charge.doses, ml, self._asked_at
        handed.earner, handed.drinker = self._owed[dose]
        handed.trial = self._issued if self._in_trial else None
        handed.press = press[2] if press is not None and press[2]["dose"] == dose else None

    def _keep_charged(self, failed: Exception | None = None) -> None:
        """**Every dose charged with no row kept, kept** (`_Charges`), with its press's own
        `manual_reward` row if it has one: what its charge in the ledger holds, and the wall it was
        asked at. So a dose is in the session log once it is charged, whatever became of it after:
        `failed`, the pump's failure giving it; or, with none, a stop of the process that cut it
        short between its charge and its row, wherever that fell. **Whether the pump took one cut
        short is asked of the pump** (`_settle`)."""
        for dose in range(self._charges.last + 1, self._issued_doses + 1):
            # A number whose charge was refused was never charged, and has no row.
            if self._charges.holds(dose) or dose not in self.ledger.pending():
                continue
            if failed is not None:
                self._not_given(dose, failed)
            elif dose not in self._given:
                self._given.append(dose)
            charge = self.ledger._charges[dose]
            earner, drinker = self._owed.get(dose, _NO_OWED)
            press = self._press
            if press is not None and press[2]["dose"] == dose and press not in self._rows_owed:
                self._rows_owed.append(press)
            self._charges.keep(dose, None if earner is None else Binding(*earner), charge.doses,
                               charge.ml, self._asked_at, drinker)

    def _not_given(self, dose: int, failed: Exception) -> None:
        """**Charged dose `dose` is not known to be given**: charged and earned, never counted as
        received water (the PI, 2026-12-11, asked in the UI: "Don't count it"; WEL-30), and the
        kiosk paused for the pump's wait, from the next boundary or, after a stop, from the restart
        (`_Faults.pump_raised`)."""
        self._undelivered.add(dose)
        self.ledger.pump_raised(dose)
        self._faulting.pump_raised = failed

    def _settle(self) -> Exception | None:
        """**The doses given to the pump since the last call that it did not take, marked as a pump
        that raised** (the plan's Task 21), and the last one's reason, or `None`: at a trial's end or
        a press's, before their `charged` rows are written, since it waits for each dose's own
        record and
        then for the pump's answers (`dosing.Recorded.settle`): each dose its disk or its pump
        refused, or
        that the pump never said it took (`_not_given`), exactly as when the pump raises in the
        frame
        (`_Charged.reward`). A dose a stop cut short before its row was kept is kept first, and
        asked
        about too (`_keep_charged`).

        **A stop that cuts the wait short** -- Ctrl-C, or the process exiting -- goes on only once
        each dose not known to be taken by then is marked: its `charged` row is written as the
        process stops, and a restart counts what it says. One that cuts that short too leaves the
        rest to `stopped`, which asks again: a dose leaves `_given` only once it is decided."""
        self._keep_charged()
        given = self._given
        if not given:
            return None
        said: dict[int, object] = {}
        try:
            said = self.pump.settle()
        except BaseException:
            said = self.pump.settle(wait=False)
            raise
        finally:
            failed = None
            while given:
                why = said.get(given[0], _dosing.CUT_SHORT)
                if why is not None:
                    failed = why if isinstance(why, Exception) else _bridge.Failed(why)
                    self._not_given(given[0], failed)
                del given[0]
        return failed

    def bridged(self, port: "_bridge.Port") -> None:
        """**The kiosk runs on the USB bridge** (`bridge.Port`; the plan's Task 21), given by its
        service once the kiosk is open, or resumed, and its calibration read: the pump told what a
        dose is from the session's own snapshot, the heartbeat paced by the kiosk's settings, and the
        bridge's session opened, which arms its dose line. A bridge that does not take the opening is
        said at once, and is a fault (`bridge.Port.session`), so the first boundary pauses the kiosk
        for it (`_sense`). A held kiosk gives no reward, so it arms nothing."""
        self.bridge = port
        port.paced(self.settings.heartbeat_s, self.settings.heartbeat_timeout_s)
        self._scale = _bridge.ScaleLog(self.directory, port, self.wall, lab_day, self._process)
        calibration = self.calibration
        if self.held is not None or calibration is None:
            return
        self.pump.calibrated(calibration.ml_per_dose, calibration.revolutions_per_dose)
        why = port.session(True)
        if why is not None:
            self._warn(f"The USB bridge did not take the session's opening "
                       f"({_link.cut(why, CAUSE_LIMIT)}), so its dose line is off: kiosk session "
                       f"{self.session_id} is open, and no trial starts until the bridge answers")

    def _unbridged(self) -> None:
        """**The bridge's session closed** with the kiosk's (`end`, `stopped`), before the sync box's
        (the note §5), once every pulse it has taken is sent; then the last of its log and scale. **A
        bridge that does not take the close** is said, on the console and in a `fault` row of its own
        that pauses nothing: its dose line turns itself off, 1 s after the last heartbeat it heard."""
        port = self.bridge
        if port is None:
            return
        why = port.session(False)
        if why is not None:
            sentence = (f"The USB bridge did not take the session's close "
                        f"({_link.cut(why, CAUSE_LIMIT)}) as kiosk session {self.session_id} "
                        f"stopped: its dose line turns itself off "
                        f"{_bridge.HEARTBEAT_TIMEOUT_S:g} s after it last hears from this "
                        f"computer. Check the bridge's cable")
            self._rows_owed.append(("fault", self.wall(), {
                "by": _actor_map(PAUSED_BY[BRIDGE]), "source": BRIDGE, "why": sentence}))
            self._warn(sentence)
        self._flush_bridge(final=True)

    def _flush_bridge(self, final: bool = False) -> None:
        """**The bridge's log and its scale's samples, written** at a boundary, never in a trial's
        frames (`BRIDGE_LOG`; `bridge.ScaleLog`, one file per lab day), each stretch of samples said
        in a `scale` row of the session log. **A failed write never stops the kiosk**: the rows are
        kept for the next boundary, the samples while there is room for them, and it is said once on
        the console until a write succeeds again."""
        port = self.bridge
        if port is None:
            return
        try:
            if not self._bridge_owed:
                self._bridge_owed = port.notes()
            if self._bridge_owed:
                codelog.append_lines(self.directory / BRIDGE_LOG, "".join(
                    json.dumps({**row, "process": self._process, "at_local": _local(row["at"])},
                               sort_keys=True) + "\n"
                    for row in self._bridge_owed))
                self._bridge_owed = []
            for row in self._scale.flush(final):
                self._rows_owed.append(("scale", self.wall(), row))
        except OSError as failed:
            if not self._bridge_unwritten:
                self._bridge_unwritten = True
                self._warn(f"kiosk session {self.session_id}'s bridge log or scale samples could not "
                           f"be written ({_cause(failed)}); they are kept and written at the next "
                           f"boundary that can, and the kiosk goes on")
            return
        self._bridge_unwritten = False

    def _asserted(self) -> tuple | None:
        """**The drinker a staff assertion names now** (item 10; the Task 1 carry: bound when the
        dose is given, never at a later ask), as `(animal, "staff_asserted", by)`; or `None`, when
        none holds, for identity to answer at a later boundary. **Identity that refuses to answer**
        holds no assertion (`identity.Asserted` answers one without asking its camera): `None`, its
        fault the boundary's to say (the plan's Task 16)."""
        try:
            reading = self.identity.latest()
        except Exception:  # noqa: BLE001 -- identity's fault, said by `_sense`
            return None
        if reading.source != "staff_asserted":
            return None
        return (reading.animal, reading.source, reading.by)

    def _attribute(self, final: bool = False, ask: bool = True, by: Actor | None = None) -> None:
        """**Who drank each dose still owed an attribution** (the design §5.5; the PI's items 6, 8 and
        10), asked at each boundary: the drinker bound when it was given (a staff assertion), else
        identity's answer (`identity.drank`) -- the animal seen at the spout, or nobody. An answer
        that has not come waits for a later boundary; so does a staff assertion's, which did not hold
        when the dose was given and so does not take it. Each answered dose is attributed once
        (`welfare.attribute`, `Ledger.attributed`): seen drinking, credited to its earner, or, for a
        manual reward nobody was seen drinking, unattributed, warned on the console for staff to
        assign. **Its row is owed until it is written** (`_attributed`, `_flush_attributions`; the
        final review, I1): a write that fails raises with every dose answered, none forgotten.
        **`final`** (the kiosk's end): every dose still unanswered is attributed as if
        nobody was seen -- credited to its earner, or unattributed -- so none is left uncounted.
        **Not `ask`** (the plan's Task 16: identity refusing, the camera stopped): identity is not
        asked, and a dose its staff assertion did not bind waits; **identity that raises as it is
        asked** answers nothing, its fault the boundary's to say (`_sense`), so a final attribution
        -- the End -- is never refused by it."""
        ledger = self.ledger
        for dose in ledger.pending():
            earner, drinker = self._owed.get(dose, (None, None))
            if drinker is None:
                answer = None
                if ask and self.identity is not None:
                    try:
                        answer = self.identity.drank(dose)
                    except Exception:  # noqa: BLE001 -- identity's fault, said by `_sense`
                        answer = None
                if answer is not None and answer.source != "staff_asserted":
                    if answer.animal is not None:
                        drinker = (answer.animal, answer.source, answer.by)
                elif not final:
                    continue
            self._attributed(_welfare.attribute(dose, earner, drinker), by)
        self._flush_attributions()

    def _attributed(self, attribution: _welfare.Attribution, by: Actor | None) -> None:
        """**Who drank a dose, known**: in the ledger, so the page shows it now, and its row owed to the
        session log from now until it is written (`_flush_attributions`; the final review, I1) --
        `by` the restart when it was the restart that credited it. **A manual reward nobody was seen
        drinking is warned here**, before any write, so a disk that refuses its row never costs staff
        the warning."""
        dose = attribution.dose
        self.ledger.attributed(attribution)
        self._owed.pop(dose, None)
        self._attributions_owed.append((attribution, by, self.wall()))
        if attribution.basis == UNATTRIBUTED:
            self._warn(f"dose {dose}, a manual reward in kiosk session {self.session_id}, was "
                       + ("charged before the restart and " if by == RESTART else "")
                       + "seen drunk by no animal: it is recorded unattributed, in no animal's "
                         "figures, for staff to assign"
                       + (", and wlx taskd stopped as it was given, so it may not have been"
                          if dose in self._uncertain else
                          ", and the pump raised on it, so it is not known to have been given"
                          if dose in self._undelivered else ""))

    def _flush_attributions(self) -> None:
        """**Each `attributed` row owed, written once, in order** (`_attributed`), at a boundary, an End
        or a stop, never in a trial's frames, and only after the `charged` rows (`_Charges.flush`), so
        none is in the log before its dose's. A write that fails keeps it and the rest for the next,
        and raises."""
        self._charges.flush(self)
        owed = self._attributions_owed
        while owed:
            attribution, by, at = owed[0]
            self._attributed_row(attribution, by, at)
            owed.pop(0)
            self._dose_info.pop(attribution.dose, None)

    def unwritten(self) -> str:
        """**What of the kiosk's water its session log does not hold yet**, in plain words for a
        refused End (`service.Service._ended`; the final review, I1): the doses whose own rows are kept
        (`_Charges`), and those whose drinkers are known and not written (`_attributions_owed`); `""`
        when it holds them all."""
        charges = self._charges
        given = [row["dose"] for row in self._found]
        given += [slot[0] for slot in charges.slots[charges.written:charges.count]]
        drank = [attribution.dose for attribution, _, _ in self._attributions_owed]
        parts = []
        if given:
            parts.append(f"{_doses_named(given)} {'itself' if len(given) == 1 else 'themselves'}")
        if drank:
            parts.append(f"who drank {_doses_named(drank)}")
        if not parts:
            return ""
        one = len(parts) == 1 and (bool(drank) or len(given) == 1)
        return (f"{' and '.join(parts)} {'is' if one else 'are'} not yet written to its session "
                f"log, and {'is' if one else 'are'} kept and written once it can be")

    def _charged(self, dose: int, binding: Binding | None, doses: float, ml: float,
                 at: float, drinker: tuple | None) -> None:
        """**Dose `dose` in the session log, as charged** (the plan's Task 12, for the restart): who
        earned it -- the trial's binding, or nobody for a manual reward -- its doses and mL, its lab
        day, and the drinker a staff assertion bound at the charge, if one did (item 10). Written
        after the dose is charged and given (the PI, 2026-12-07, asked in the UI, in place of Call
        6's "before the pump"): a manual reward's at once, a trial's at the trial's end
        (`_Charges`). **What a crash in between would lose is on the disk already**
        (`dosing.Recorded`;
        the PI, 2026-12-13), and the restart writes this row for it. A restart before identity
        answers
        who drank one credits it to its earner (`resume`).

        **And in its earner's own record** (`doses.jsonl`, `record.DOSE_ROWS`; the plan's Task 15),
        the same row, kept for the boundary's `_flush_doses`; a manual reward, which nobody earned,
        is in no animal's. Its mL count toward its lab day's commanded total (`reconciliation`).
        Its count of doses is written whole (`_dose_count`)."""
        fields = _dose_fields(
            dose, None if binding is None else (binding.animal, binding.source, binding.by), doses, ml,
            at, drinker)
        doses, day = fields["doses"], fields["lab_day"]
        if dose in self._undelivered:
            # **Charged and counted, but the pump raised**: never water a reconciliation should
            # take as given (the Task 16 review, M2).
            fields["pump_raised"] = True
        self.log.row("charged", at, **fields)
        self._dose_info[dose] = (ml, doses, day)
        self._commanded[day] = self._commanded.get(day, 0.0) + ml
        if binding is not None:
            self._dose_row(binding.animal, "charged", {"at": at, "at_local": _local(at), **fields})

    def _attributed_row(self, attribution: _welfare.Attribution, by: Actor | None,
                        at: float) -> None:
        """**Who drank a dose, in the session log** (the plan's Task 12): its attribution, and `by`,
        the restart when it was the restart that credited it (`resume`), else nobody, at `at`, the
        instant it was known (`_attributed`), however late the disk takes it; with its mL, its count
        of doses and the lab day it was charged on (`lab_day`), the day it counts toward whenever it
        is attributed (the plan's Call 7).

        **And in each animal's own record that holds it** (`doses.jsonl`; the design §5.5, "It goes
        in both records when they differ"; the plan's Task 15): its earner's, which shows it earned
        and drunk by the other, and its drinker's, which shows it received; one row where they are
        the same animal, none for a manual reward nobody was seen drinking. Kept for the boundary's
        `_flush_doses`."""
        dose = attribution.dose
        ml, doses, day = self._dose_info.get(dose, (None, None, None))
        fields = {
            "dose": dose, "earned_by": attribution.earned_by,
            "received_by": attribution.received_by, "basis": attribution.basis,
            "identity_source": attribution.identity_source,
            "asserted_by": None if attribution.asserted_by is None
            else _actor_map(attribution.asserted_by),
            "by": None if by is None else _actor_map(by),
            "ml": ml, "doses": doses, "lab_day": day}
        if dose in self._uncertain:
            fields["uncertain"] = True  # as its `charged` row says: it may not have been given
        self.log.row("attributed", at, **fields)
        row = {"at": at, "at_local": _local(at), **fields}
        for animal in dict.fromkeys((attribution.earned_by, attribution.received_by)):
            if animal is not None:
                self._dose_row(animal, "attributed", row)

    def _dose_row(self, animal: str, kind: str, row: dict) -> None:
        """**A row of `animal`'s `doses.jsonl`, kept for the next boundary** (`_flush_doses`): never
        written in a trial's frames (the PI, 2026-12-07). **An animal whose record cannot be a folder
        of its own** -- `kiosk`, the shared folder's name (XC-683; the Task 14 review's M6, as
        `_lane` refuses it a lane), or a name that is no animal ID -- gets none: its row stays in
        the session log alone, and staff are warned once, by name (warnings over refusals: the dose
        is given and counted either way)."""
        if animal == KIOSK_DIRNAME or not (isinstance(animal, str) and is_id(animal)):
            if animal not in self._dose_unfiled:
                self._dose_unfiled.add(animal)
                why = (f"{KIOSK_DIRNAME!r} is the name of the kiosk session's shared folder"
                       if animal == KIOSK_DIRNAME else "it is not an animal ID")
                self._warn(f"{animal!r}'s doses in kiosk session {self.session_id} are filed in no "
                           f"record of its own, since {why}; they are counted, and are in the "
                           f"session log ({KIOSK_DIRNAME}/{SESSION_LOG}) alone")
            return
        self._doses_owed.append((animal, kind, row))

    def _flush_doses(self) -> None:
        """**Each animal's dose rows kept** (`_dose_row`), written in order, each once, into
        `<sid>/<animal>/xcon/doses.jsonl` (`record.SessionRecord.dose`), the folder made for an
        animal with no lane (the design §5.5: "A drinker with no lane ... still gets its received
        rows, in its own folder under the session"). At a boundary only.

        **A file that cannot be written stops nothing** (the PI, 2026-12-09, asked in the UI: "Warn
        loudly, keep going"; the Task 15 review, I2): the file is a copy of rows the session log
        holds, rebuilt from it at a restart (`_mend_doses`), so trials and water go on for every
        animal. Its rows, and every later one of that animal's, are kept for the next boundary;
        other animals' rows are written past them; and staff are warned on the console, naming the
        animal and the file, with a `fault` row, once until a write of that animal's succeeds again
        (a `fault_cleared` row). A failed write of the session log itself still stops trials."""
        owed = self._doses_owed
        if not owed:
            return
        filed = self._doses_filed
        if self._doses_cut:
            for animal in {entry[0] for entry in owed}:
                try:
                    filed |= {(animal, line.get("kind"), line.get("dose")) for line in _rows(
                        self.root / self.session_id / animal / XCON_DIRNAME / DOSE_ROWS)}
                except OSError:
                    pass
        self._doses_cut = True
        kept: list[tuple[str, str, dict]] = []
        failed: dict[str, OSError] = {}
        written: set[str] = set()
        for entry in owed:
            animal, kind, row = entry
            if (animal, kind, row["dose"]) in filed:
                continue
            if animal in failed:
                kept.append(entry)
                continue
            try:
                record = self._dose_records.get(animal)
                if record is None:
                    directory = self.root / self.session_id / animal / XCON_DIRNAME
                    directory.mkdir(parents=True, exist_ok=True)
                    record = self._dose_records[animal] = SessionRecord(directory=directory,
                                                                        subject=animal)
                record.dose(kind, row)
            except OSError as error:
                failed[animal] = error
                kept.append(entry)
            else:
                written.add(animal)
                filed.add((animal, kind, row["dose"]))
        self._doses_owed, self._doses_cut = kept, False
        for animal, error in failed.items():
            if animal not in self._dose_failing:
                self._dose_failing.add(animal)
                path = self.root / self.session_id / animal / XCON_DIRNAME / DOSE_ROWS
                sentence = (f"{animal}'s own water record, {path}, could not be written ({error}): "
                            f"trials and water go on for every animal, its rows are kept and "
                            f"written when the file can be, and a restart rebuilds it from the "
                            f"session log; until then {animal}'s own record is behind. Check the "
                            f"disk and the folder's permissions")
                self._warn(sentence)
                self._dose_fault_row("fault", sentence, animal, path)
        for animal in written - failed.keys():
            if animal in self._dose_failing:
                self._dose_failing.discard(animal)
                path = self.root / self.session_id / animal / XCON_DIRNAME / DOSE_ROWS
                sentence = f"{animal}'s own water record, {path}, is written again, and caught up"
                self._warn(sentence)
                self._dose_fault_row("fault_cleared", sentence, animal, path)

    def _dose_fault_row(self, kind: str, sentence: str, animal: str, path: Path) -> None:
        """A `fault` or `fault_cleared` row for an animal's own water record (`_flush_doses`), when
        the session log can be written; one it cannot is said by the boundary's next log write.
        **It names the animal and the file** (`animal`, `file`; the Task 15 re-review, N4), which a
        boundary's fault row never does, so no reader takes an unpaired one for a kiosk pause."""
        try:
            self.log.row(kind, self.wall(), by=_actor_map(KIOSK), why=sentence, animal=animal,
                         file=str(path))
        except OSError:
            pass

    def _mend_doses(self, rows: list[dict]) -> None:
        """**Each animal's `doses.jsonl` made whole from the session log, at a restart** (the plan's
        Task 15): a row the stopped process kept and never wrote -- a write that failed, then the
        stop -- or left half written, kept again for `_flush_doses` in the session log's order, so
        each animal's record holds every dose of its own that the session log holds. A row there
        already is never written twice. An `attributed` row written before the plan's Task 15 takes
        its mL, doses and lab day from its dose's `charged` row. `rows` are the doses' alone, a
        damaged one left out (`_Doses.rows`)."""
        charges = {row["dose"]: row for row in rows if row["kind"] == "charged"}
        expected: list[tuple[str, str, dict]] = []
        for row in rows:
            kind = row.get("kind")
            if kind == "charged" and row.get("earned_by") is not None:
                expected.append((row["earned_by"], "charged", row))
            elif kind == "attributed":
                charge = charges.get(row.get("dose"), {})
                filled = {"ml": charge.get("ml"), "doses": _dose_count(charge.get("doses")),
                          "lab_day": charge.get("lab_day"), **row}
                for animal in dict.fromkeys((row.get("earned_by"), row.get("received_by"))):
                    if animal is not None:
                        expected.append((animal, "attributed", filled))
        held: dict[str, set | None] = {}
        for animal, kind, row in expected:
            if animal not in held:
                # A name that is no animal's folder is read from nowhere (`_dose_row` refuses it;
                # the Task 15 review, M5).
                held[animal] = set()
                if animal != KIOSK_DIRNAME and isinstance(animal, str) and is_id(animal):
                    path = self.root / self.session_id / animal / XCON_DIRNAME / DOSE_ROWS
                    try:
                        held[animal] = {(line.get("kind"), line.get("dose"))
                                        for line in _rows(path)}
                    except OSError as error:
                        # **A file that cannot be read is not mended, and holds nothing** (the PI,
                        # 2026-12-09): its rows stay in the session log, and staff are told.
                        held[animal] = None
                        self._warn(f"{animal}'s own water record, {path}, could not be read at "
                                   f"the restart ({error}), so it is not made whole from the "
                                   f"session log, which holds its rows; trials and water go on")
            if held[animal] is not None and (kind, row.get("dose")) not in held[animal]:
                held[animal].add((kind, row.get("dose")))
                self._dose_row(animal, kind, {name: value for name, value in row.items()
                                              if name != "kind"})

    # --- a lane's record kept whole (the plan's Task 15b) -----------------------------------------

    def _keeper(self, animal: str) -> _LaneFiles:
        """`animal`'s lane record's keeper (`_LaneFiles`), made the first time it is asked for."""
        keeper = self._keepers.get(animal)
        if keeper is None:
            keeper = self._keepers[animal] = _LaneFiles(
                self, animal, self.root / self.session_id / animal / XCON_DIRNAME)
        return keeper

    def _owing(self, animal: str) -> dict[str, list[str]]:
        """**The rows of `animal`'s lane record its files do not hold yet**, by file, each as its file
        would hold it: none where nothing is owed (`_LaneFiles.owed`)."""
        keeper = self._keepers.get(animal)
        return {} if keeper is None else {name: list(lines) for name, lines in keeper.owed.items()}

    def _record_rows(self, animal: str, name: str) -> list[dict]:
        """**File `name` of `animal`'s lane record as it stands** (the plan's Task 15b): the rows on
        disk, a torn line passed over, then those its keeper still owes the file -- what every count
        and carry of the kiosk reads, so a file the disk refused reads as whole."""
        rows = _rows(self.root / self.session_id / animal / XCON_DIRNAME / name)
        return rows + [json.loads(line) for line in self._owing(animal).get(name, ())]

    def _recorded(self, name: str) -> list[str]:
        """**The animals whose lane record has file `name`**, on disk or owed by its keeper, by ID;
        the kiosk's own folder never one."""
        found = {path.parent.parent.name
                 for path in (self.root / self.session_id).glob(f"*/{XCON_DIRNAME}/{name}")}
        found |= {animal for animal, keeper in self._keepers.items() if keeper.owed.get(name)}
        found.discard(KIOSK_DIRNAME)
        return sorted(found)

    def _counted(self, animal: str) -> int:
        """**The trials `animal`'s lane record counts** (`Lane.count`): its trial lines, but those
        ended `animal_changed`, which count for neither animal (item 5)."""
        return sum(1 for line in self._record_rows(animal, TRIALS)
                   if line.get("kind", "trial") == "trial"
                   and line.get("outcome") != Outcome.ANIMAL_CHANGED.value)

    def _assigned_in(self, animal: str) -> dict | None:
        """The assignment `animal`'s lane's `config.json` records, the one its keeper owes the file
        if it owes one; `None` where it records none."""
        owed = self._owing(animal).get(CONFIG)
        if owed:
            config = json.loads(owed[-1])
            return config.get(_assignment.CONFIG_KEY) if isinstance(config, dict) else None
        return _config_assignment(self.root / self.session_id / animal / XCON_DIRNAME)

    def _rerecord(self, animal: str, assigned: dict) -> None:
        """**The assignment `animal`'s lane now runs under, in its `config.json`** (`_edit`; the
        controller's ruling for Tasks 9 and 14): the one key `assignment.carried` reads, replaced,
        the file written whole to a temporary file beside it and renamed over it, so a crash leaves
        the old one (`record.write_whole`) -- or, the disk refusing it, carried on the session log by
        the lane's keeper (the plan's Task 15b), from the `config.json` it owes if it owes one. The
        session log's `assignment_edit` rows keep what it ran under before."""
        keeper = self._keeper(animal)
        owed = keeper.owed.get(CONFIG)
        directory = keeper.directory
        config = json.loads(owed[-1] if owed
                            else (directory / CONFIG).read_text(encoding="utf-8"))
        config[_assignment.CONFIG_KEY] = assigned
        keeper.row(CONFIG, _record.line_of(CONFIG, config),
                   lambda name, text: _record.write_whole(directory, name, text))

    def _said_mended(self, animal: str, mended) -> None:
        """**A closed session's record of `animal`'s made whole as its lane opens, recorded** (the
        Task 15b review, I2; `assignment.carried`): a `mended` row in this session's log for each --
        the closed session, the animal, and the rows written to each file -- and a note on the
        console, so the lab record says which process changed a closed record, when, and what it
        wrote. The closed session's own log is never written: it is closed. A reader takes the
        rows after it from the file alone (the design §5.7)."""
        for done in mended:
            folder = done["session"]
            files = done["files"]
            listed = ", ".join(f"{name} ({count} row{'' if count == 1 else 's'})"
                               for name, count in files.items())
            sentence = (f"{animal}'s record in closed kiosk session {folder} was made whole from "
                        f"that session's log as {animal}'s lane opened: {listed}")
            self.log.row("mended", self.wall(), by=_actor_map(KIOSK), animal=animal,
                         session=folder, files=dict(files), why=sentence)
            self._warn(sentence)

    def _lane_file_refused(self, animal: str, name: str, refused: OSError) -> None:
        """**File `name` of `animal`'s lane record refused a row** (`_LaneFiles.row`; the PI,
        2026-12-09, asked in the UI: "Keep going, rebuild later"): staff are told once, loudly, on
        the console -- the animal and that it goes on first, so a long path never cuts them -- and a
        `fault` row naming the animal and the file is kept for the boundary's session-log write
        (`_flush_numbered`), never written in a trial's frames. Said once until the file takes its
        rows again (`_catch_up`'s `fault_cleared`)."""
        path = self.root / self.session_id / animal / XCON_DIRNAME / name
        sentence = _lane_file_sentence(animal, name, self.session_id, path, refused)
        self._warn(sentence)
        self._rows_owed.append(("fault", self.wall(), {"by": _actor_map(KIOSK), "why": sentence,
                                                       "animal": animal, "file": str(path)}))

    def _carried(self, animal: str, name: str, line: str) -> None:
        """**One row of `animal`'s lane record its file did not take, carried on the session log**
        (`_LaneFiles.row`; the plan's Task 15b): a `lane_row` row -- the animal, the file and the row
        as the file holds it -- kept for the boundary's session-log write (`_flush_numbered`), which
        writes the session log's rows in their order. A failed write of the session log keeps it, and
        stops trials as such a failure always has.

        **A trial's start row and its gap row are written at once** (the Task 15b review, I1): they
        are written as the trial starts, at the boundary before its first strobe, and the trial's
        number goes out on the card with that strobe, so a process killed in the trial must leave
        the number in the session log, or the restart, which counts on from the numbers the record
        holds (`_restore`), would give it out again. Every row kept before them goes first, in
        order. A session log that refuses them keeps them for the trial's end, which raises as
        ever."""
        row = json.loads(line)
        self._rows_owed.append((LANE_ROW, self.wall(), {"animal": animal, "file": name, "row": row}))
        if name == TRIAL_STARTS or (name == TRIALS and row.get("kind") == _record.GAP):
            try:
                self._flush_numbered()
            except OSError:
                pass

    def _catch_up(self) -> None:
        """**Each lane file that owes rows given them, at a boundary** (the plan's Task 15b): in order,
        each once (`record.catch_up`). A file that takes them is said on the console and as a
        `fault_cleared` row naming the animal and the file, and goes on taking rows as written; one
        that still refuses them keeps them, said nothing more. **Called only after
        `_flush_numbered`**, which raises unless every kept row is in the session log: the log then
        holds each `lane_row` row before the `fault_cleared` row saying its file took it, which is
        how a restart knows which rows a file holds (`record.behind`). A failed write of that row
        keeps the rows owed, and raises, as the session log's failures do."""
        if not any(keeper.owed for keeper in self._keepers.values()):
            return
        for animal, keeper in sorted(self._keepers.items()):
            for name in sorted(keeper.owed):
                try:
                    _record.catch_up(keeper.directory, name, keeper.owed[name])
                except OSError:
                    continue
                path = keeper.directory / name
                sentence = (f"{animal}'s {name} in kiosk session {self.session_id} is written again: "
                            f"every row the session log carried for it is in it, in order ({path})")
                self.log.row("fault_cleared", self.wall(), by=_actor_map(KIOSK), why=sentence,
                             animal=animal, file=str(path))
                del keeper.owed[name]
                self._warn(sentence)

    def _mend_lane(self, animal: str, owed: dict[str, list[str]]) -> None:
        """**`animal`'s lane record made whole from the session log, at a restart** (the plan's Task
        15b), before its lane is rebuilt: each file given the rows the log carried for it that it
        does not hold, in order, each once (`record.mend`), and a `fault_cleared` row for it. **A file
        that still refuses them** keeps them owed by the animal's keeper, which writes them first when
        it takes rows again; its lane is rebuilt from the file and those rows together
        (`_record_rows`, `resume.read`'s `extra`) and goes on, and staff are told. A name that is no
        animal's folder is passed over."""
        if animal == KIOSK_DIRNAME or not is_id(animal):
            return
        keeper = self._keeper(animal)
        left = _record.mend(keeper.directory, owed)
        at = self.wall()
        for name in sorted(owed):
            path = keeper.directory / name
            if name in left:
                keeper.owed[name] = left[name]
                self._warn(f"{animal} goes on working and drinking: its {name} in kiosk session "
                           f"{self.session_id} still cannot be written at the restart, so its lane "
                           f"is rebuilt from the file and the {len(left[name])} row(s) the session "
                           f"log carries for it together, and they are written to it once it can "
                           f"be ({path})")
                continue
            sentence = (f"{animal}'s {name} in kiosk session {self.session_id} is whole again: the "
                        f"restart wrote it every row the session log carried for it, in order "
                        f"({path})")
            self.log.row("fault_cleared", at, by=_actor_map(RESTART), why=sentence, animal=animal,
                         file=str(path))
            self._warn(sentence)

    def _said_day(self, day: str) -> None:
        """The lab day the session log has said, and the wall instant of its next local midnight."""
        self._day, self._day_ends = day, _midnight_after(day)

    def _lab_day_boundary(self) -> None:
        """**The lab day turned, said at the first boundary past local midnight** (the design §5.7:
        the session log holds "lab-day boundaries"; the plan's Call 7 and Task 15): a `lab_day` row
        naming the day it is now (`day`), the day before it the log said (`was`) and each day
        entered (`entered`: more than one where no boundary fell on a day, a restart's down time
        among them), once, not once per boundary. Each animal's figures reset there
        (`day_figures`): a dose counts toward the day it was charged on and a trial toward the day it
        started on. A float compare at every other boundary; nothing before `open` or `resume`."""
        ends = self._day_ends
        if ends is None or self.wall() < ends:
            return
        at = self.wall()
        day = lab_day(at)
        was = self._day
        if day != was:
            self.log.row("lab_day", at, day=day, was=was, entered=_days_after(was, day))
        self._said_day(day)

    def day_figures(self, animal: str, lab_day: str) -> _welfare.DayFigures:
        """**`animal`'s water on `lab_day`** (`YYYY-MM-DD`; the design §5.5, "Each animal's daily
        figures"; the plan's Task 15): received while seen drinking, received as credited to it as
        the earner, earned, and its floor beside them (`None` for an animal with no lane), from the
        session's ledger (`welfare.Ledger.day`): earned from the charges alone, received from the
        attributions alone, so a dose drunk by another animal counts once in each sum, toward the
        day it was charged on. Every figure starts at nothing on each lab day. Tracked, not
        enforced: no limit reads these (the PI chose track only). Refused (`ValueError`): a day
        that is not an ISO date."""
        date.fromisoformat(lab_day)
        return self.ledger.day(animal, lab_day)

    def reconcile(self, lab_day: str, delivered: float) -> None:
        """**The sync box's delivered-line figure for `lab_day`**, in mL, for `reconciliation`, as
        `welfare.Welfare.reconcile` takes a session's (read from nowhere yet: XC-384). Refused
        (`ValueError`): a day that is not an ISO date, and a figure that is not a volume."""
        date.fromisoformat(lab_day)
        if (isinstance(delivered, bool) or not isinstance(delivered, (int, float))
                or not math.isfinite(delivered) or delivered < 0):
            raise ValueError(f"the delivered line's figure for {lab_day} is a volume in mL, 0 or "
                             f"more, not {delivered!r}")
        self._delivered[lab_day] = float(delivered)

    def reconciliation(self, lab_day: str) -> Reconciliation:
        """**The pump's water reconciled for the kiosk as a whole on `lab_day`** (the design §5.5,
        "The reservoir": the reservoir is shared, so reconciliation runs for the session as a whole,
        per lab day; the plan's Task 15), by `Welfare.report`'s rule (`bounds.reconcile_report`):
        every dose charged on that day -- each lane's and each manual reward's, from the `charged`
        rows written, a trial's at its end -- against the delivered line's figure for the day
        (`reconcile`), nothing where none was given, a divergence reported, never absorbed.
        Per-animal figures come only from the attribution (`day_figures`). **The reservoir's own
        reading** -- its drop compared with commanded -- waits on XC-389's design."""
        date.fromisoformat(lab_day)
        return reconcile_report(self._commanded.get(lab_day, 0.0),
                                self._delivered.get(lab_day, 0.0))

    def stopped(self, why: str, how: str) -> None:
        """**The service stopped with this kiosk open** (XC-688): a `service_stopped` row saying
        why, and no `closed` row, since the next start resumes it with its number (`resume`;
        the design §5.6). Nothing else is done: its doses owed an answer are credited at the
        restart, and its lanes' records are complete to the last row written.

        **Each lane's run is ended first, as the process stopping** (the Task 12 re-review 2, I4;
        the coordinator's ruling, 2026-12-07: Ctrl-C at `wlx taskd` is the process stopping, never
        a person ending a lane, as on a rig): its end row `INTERRUPTED` (`Session.close_run`),
        written here rather than left to the collector, so the restart goes on from it -- its stage,
        its block's count, a staff member's scheduled stop. A run that cannot write its end row
        leaves it unwritten, which reads the same; the first such error is raised once the rest
        are done and the row written.

        **A trial's `charged` rows a failed write left kept are written next** (`_Charges.flush`;
        the Task 12 re-review 1, N2), before `service_stopped`: they are the water record, and a
        stop never drops them. One that fails again stays kept, and its error is raised as the
        others are.

        **A dose the stop cut short is settled first** (`_settle`): charged and with no row yet, or
        its answer still waited for, it is marked as not known to be given, and the pump's wait it
        begins is written as any failed dose's is (`_sense`), so the restart begins paused for the
        pump, with the instant it may be tried again."""
        unwritten = None
        self._settle()
        if self.pump is not None:
            self.pump.close()
        for lane in self.lanes.values():
            try:
                # Its open block and its run closed on the card first (the kiosk wire answers' Q1a).
                lane.session.close_run(lane.trials, INTERRUPTED, "operator", ends=True)
            except OSError as error:
                unwritten = unwritten or error
            except Exception as broken:  # noqa: BLE001 -- the run has ended; said, never the stop's
                self._warn(_ends_unsent(lane.animal, self.session_id, broken))
        try:
            self._charges.flush(self)
            # Who drank each dose where it is known and not written: a restart, which cannot know
            # it, would credit the earner (`_flush_attributions`; the final review, I1).
            self._flush_attributions()
        except OSError as error:
            unwritten = unwritten or error
        if self._faulting.pump_raised is not None:
            try:
                self._sense()
            except OSError as error:
                unwritten = unwritten or error
        # The USB bridge's dose line turned off, and its last rows kept (`_unbridged`).
        self._unbridged()
        try:
            self._flush_numbered()
            # Each lane file given what it owes, if it takes it now; the rest is rebuilt from the
            # session log at the restart (`_catch_up`, `_mend_lane`; the plan's Task 15b).
            self._catch_up()
        except OSError as error:
            unwritten = unwritten or error
        # Each animal's own dose rows: one that cannot be written is warned, never raised, and
        # made whole from the session log at the restart (`_flush_doses`, `_mend_doses`).
        self._flush_doses()
        # This process's words, before it goes; and once the stop is recorded, its `close` clock row,
        # whose reading may take seconds (`_close_lab_time`).
        self._flush_words()
        try:
            self.log.row("service_stopped", self.wall(), why=why, how=how)
        finally:
            self._close_lab_time()
        if unwritten is not None:
            raise unwritten

    def acknowledge_restart(self, by: Actor) -> None:
        """**A person acknowledges the kiosk's restart** (the plan's Task 19; the field draft §1.4,
        which wl.works accepted on 2026-12-11): a `restart_acknowledged` row naming who, and the
        latest restart's instant it covers -- every restart up to its own instant -- so `/health`
        stops publishing `restarted_at`. Held or not: a held kiosk stays `down` for being held.
        Refused (`ValueError`), nothing written: no restart waits for one. Raises the log's
        `OSError`."""
        restarted = self.log.memory.restarted_at
        if restarted is None:
            raise ValueError(f"kiosk session {self.session_id} has no restart waiting to be "
                             f"acknowledged")
        self.log.row("restart_acknowledged", self.wall(), by=_actor_map(by),
                     restarted_at=restarted)

    def fault(self, sentence: str) -> bool:
        """**A fault out of a boundary, contained** (XC-688): whether it is new -- not the one said
        at the last boundary that raised, with none clean between -- and so to be said on the
        console; a new one is a `fault` row too, naming the kiosk (`KIOSK`), when the log can be
        written. The kiosk stays open and takes its next boundary."""
        if sentence == self._fault_said:
            return False
        self._fault_said = sentence
        at = self.wall()
        # One of the faults each lane's next gap row names (`_gap`; the design §5.7).
        self._faults.append({"at": at, "why": sentence})
        try:
            self.log.row("fault", at, by=_actor_map(KIOSK), why=sentence)
        except OSError:
            pass
        return True

    @classmethod
    def resume(cls, session_id: str, root: Path, subjects: Path, identity, panel, card, pump,
               display, box, *, wall: Callable[[], float], parts: LaneParts,
               held: str | None = None, resumed_code: int | None = None) -> "Kiosk":
        """**A kiosk session found open at a restart, resumed with its number** (the plan's Task 12;
        the design §5.6, "Restarts", and §5.9, item 3, the PI's welfare approval of 2026-12-06:
        "crash resume, same number, staff alert"). Its service has already asked the box which
        session it holds, as a rig's resume asks it, and gives `held`, why it is held rather than
        resumed -- the box holding another, or no camera or panel here -- or `None`. Read from its
        own folder:

        - its group and settings, from its `opened` row; a log that cannot give them holds it;
        - the pump's calibration, from the snapshot taken at its open (`DOSE_CALIBRATION`);
        - **the trial counter above every number in any lane's `trial_starts.jsonl`**, so no number
          is issued twice, a trial that died after its start included; and the dose counter above
          every dose the log holds;
        - **its doses** (`charged` and `attributed` rows) into its ledger, and each charged with no
          attribution credited to its earner once -- the drinker a staff assertion bound at its
          charge, if one did; a manual reward nobody earned, unattributed and warned -- each an
          `attributed` row by the restart (Review Focus 3); **and each dose recorded before it was
          given that no `charged` row of the log that reads names** (`dosing`; the design §5.5a),
          uncertain: charged and earned, never received;
        - **each lane as the log left it** -- running, paused or stopped -- rebuilt from its own
          record as its animal next arrives (`open_lane`), owing a gap that counts the restarts in
          its break.

        Then a `restarted` row; **any staff assertion ended** (the plan's Call 9: never restored),
        enrollment with it, an `assertion` row by the restart naming the animal; `SESSION_RESUMED`
        strobed once on the shared card through the kiosk's word log (`resumed_code`, its
        allocation's; a lane's resume strobes none); and a warning on the console. **A held kiosk**
        takes no boundary, opens no lane and gives no reward, and its End closes it: its doses are
        still credited, so its End leaves none uncounted."""
        directory = Path(root) / session_id / KIOSK_DIRNAME
        try:
            lines = _log_lines(directory / SESSION_LOG)
        except (OSError, ValueError):
            lines = []  # It holds no `opened` row that can be read, so it is held, below.
        rows = [row for _, row in lines if row is not None]
        opened = next((row for row in rows if row.get("kind") == "opened"), None)
        group, settings, unread = None, Settings(), None
        try:
            if opened is None:
                raise ValueError("it holds no opened row that can be read")
            group = _identity.Group(opened["cage"], opened["group"], frozenset(opened["enrolled"]),
                                    frozenset(opened["roster"]))
            settings = Settings(**opened["settings"])
        except (KeyError, TypeError, ValueError) as why:
            unread = f"its session log cannot give the group and settings it opened with ({why})"
        kiosk = cls(session_id, root, subjects, group, settings, identity, panel, card, pump,
                    display, box, wall=wall)
        kiosk.parts = parts
        kiosk.session_kind = None if opened is None else opened.get("session_kind")
        kiosk.held = "; ".join(why for why in (unread, held) if why is not None) or None
        # **Its doses, before anything is written** (the final review, I1): a restart the disk then
        # refuses still holds every one, so its End leaves none uncounted.
        doses = kiosk._restore_water(lines)
        # The page's memory of the log, from every row it holds but a damaged dose's (`_LogMemory`),
        # before the restart writes its own.
        for row in rows:
            if id(row) not in doses.passed_over:
                kiosk.log.memory.taken(row)
        kiosk._read_earlier()
        try:
            kiosk._restore(rows, [number for number, row in lines if row is None], resumed_code)
        except Exception as broken:  # noqa: BLE001 -- held and said, never the service's end
            # **Its folder could not be written, or its record read** (the service's own words for a
            # resume that raises): held with its doses, and its End closes it once it can be written.
            kiosk.held = "; ".join(why for why in (
                kiosk.held, f"it could not be resumed from its folder ({_cause(broken)})")
                if why is not None)
            kiosk._warn(f"kiosk session {session_id} was open when wlx taskd stopped, and it "
                        f"restarted held, not resumed: {kiosk.held}. End it to close it")
        return kiosk

    def _intents(self) -> list[tuple[int, dict]]:
        """The doses recorded before they were given (`dosing.read`). **Where the file cannot be
        read, the kiosk is held** (the write-first review, M2), as for a session log it cannot read:
        the dose counter starts above every number in either file (the design §5.5a), and with one
        file unread no number above it is known to be free, so a held kiosk gives no dose and no
        number is given twice. Its End closes it; a later restart that reads the file resumes it."""
        path = self.directory / _dosing.INTENTS
        try:
            return _dosing.read(path)
        except (OSError, ValueError) as unread:
            # What it means first, then the cause and the path, so a cut warning loses the path.
            why = (f"the doses given just before wlx taskd stopped could not be read back, so its "
                   f"water may be too low by the last trial's and a dose's number could be given "
                   f"twice ({_cause(unread)}; the file is {path})")
            self.held = why if self.held is None else f"{self.held}; {why}"
            return []

    def _restore_water(self, lines: list[tuple[int, dict | None]]) -> _Doses:
        """**`resume`'s doses, read from the session log** (`_Doses`), nothing written: the ledger, what
        each animal earned, the day's commanded water, the dose counter above every number the log
        holds, what each dose still owed an answer is credited by, and the rows each animal's
        `doses.jsonl` lacks, kept for the next flush (`_mend_doses`). **A damaged dose is warned about
        by its line** (the final review, M1), and the kiosk goes on without it."""
        intents = self._intents()
        doses = _Doses(lines, intents)
        self.ledger, self._undelivered = doses.ledger, doses.raised
        self._uncertain, self._found = doses.uncertain, list(doses.found)
        self._rows_owed += [("manual_reward", press["at"], {
            name: value for name, value in press.items() if name != "at"}) for press in doses.presses]
        # A trial number a power cut lost from its lane's own files is not given again.
        self._issued = max([0, *(row["trial_number"] for _, row in intents
                                 if _whole(row.get("trial_number")))])
        self._commanded, self._dose_info = doses.commanded, doses.info
        self._charges.last = self._issued_doses = doses.last
        for row in doses.rows:
            if row["kind"] == "charged" and row["earned_by"] is not None:
                earned = self._earned_before.get(row["earned_by"], 0.0)
                self._earned_before[row["earned_by"]] = earned + row["ml"]
        pending = set(self.ledger.pending())
        self._owed = {dose: owed for dose, owed in doses.owed.items() if dose in pending}
        for dose in [dose for dose in self._dose_info if dose not in pending]:
            del self._dose_info[dose]
        for said in doses.skipped:
            self._warn(f"A dose in kiosk session {self.session_id}'s session log is damaged: "
                       f"{said}. The log is {self.log.path}")
        self._mend_doses(doses.rows)
        return doses

    def _restore(self, rows: list[dict], torn: list[int], resumed_code: int | None) -> None:
        """The rest of `resume`'s reading and its writing, in its order; `torn`, the numbers of the
        log's lines that are no rows."""
        at = self._restarted_at = self.wall()
        self._recalibrate(rows)
        # The trial counter, above every number any lane took (the design §5.7: unique across the
        # session).
        # And each animal's last number, which its break is counted from (XC-646).
        last_of: dict[str, int] = {}
        # **Each lane's record made whole from the session log first** (`_mend_lane`; the plan's
        # Task 15b), so every number, count and stage read below is the record's as written.
        for animal in sorted({row.get("animal") for row in rows if row.get("kind") == LANE_ROW
                              and isinstance(row.get("animal"), str)}):
            owed = _record.behind(rows, animal)
            if owed:
                self._mend_lane(animal, owed)
        # **The last trial any lane started**, which a kill may have cut short after its block's
        # number went out on the card (the kiosk wire answers' Q3): `(number, animal, its row)`.
        last_start: tuple[int, str, dict] | None = None
        for animal in self._recorded(TRIAL_STARTS):
            for row in self._record_rows(animal, TRIAL_STARTS):
                number = row.get("trial_number")
                if isinstance(number, int) and not isinstance(number, bool):
                    self._issued = max(self._issued, number)
                    last_of[animal] = max(last_of.get(animal, 0), number)
                    if last_start is None or number > last_start[0]:
                        last_start = (number, animal, row)
        # The last number a stopped process can have taken: a gap counts the trials before it from
        # the records (`_before_restart`), and those after it as this process runs them.
        self._restart_issued = self._issued
        # Each lane by animal: its state, the restarts its break holds, and when that break began --
        # the last instant the process stopped by the first of them wrote (`_gap`). **Counted from
        # the animal's last trial, never from its lane's last opening** (XC-646): a lane rebuilt
        # after a restart and running no trial before the next still owes both, so a `restarted`
        # row counts for an animal when the numbers taken before it (its `issued`) reach the
        # animal's last trial's.
        lanes: dict[str, list] = {}
        #: The blocks a `numbered` row maps, by animal and own number.
        blocks: set[tuple] = set()
        asserted: str | None = None
        last_at: float | None = None
        said_day: str | None = None
        for row in rows:
            kind, animal = row.get("kind"), row.get("animal")
            if kind == "lab_day" and isinstance(row.get("day"), str):
                said_day = row["day"]
            elif kind == "opened" and said_day is None and isinstance(row.get("at"), (int, float)):
                said_day = lab_day(row["at"])
            if kind == "restarted":
                issued = row.get("issued")
                for held_by, held in lanes.items():
                    if (isinstance(issued, int) and not isinstance(issued, bool)
                            and issued < last_of.get(held_by, 0)):
                        continue
                    held[1] += 1
                    if held[2] is None:
                        held[2] = last_at
            when = row.get("at")
            if isinstance(when, (int, float)) and not isinstance(when, bool) and math.isfinite(when):
                last_at = float(when)
            if kind == "restarted" and isinstance(row.get("skipped"), dict):
                # **A number an earlier restart skipped is never given either** (the kiosk wire
                # answers' Q3): a process after it took the next, and its row may never have come.
                for level, wire in row["skipped"].items():
                    if level in self._wired and _whole(wire):
                        self._wired[level] = max(self._wired[level], wire)
            if kind == "numbered" and row.get("level") in self._wired:
                wire = row.get("wire")
                if isinstance(wire, int) and not isinstance(wire, bool):
                    self._wired[row["level"]] = max(self._wired[row["level"]], wire)
                if row["level"] == "block":
                    blocks.add((animal, row.get("own")))
            elif kind == "lane_opened":
                lanes.setdefault(animal, [RUNNING, 0, None])[0] = row.get("state", RUNNING)
                self._unrebuilt.pop(animal, None)
            elif kind == "lane_refused" and row.get("rebuilding") is True and animal in lanes:
                self._unrebuilt[animal] = str(row.get("why") or "")
            elif kind in ("lane_paused", "lane_resumed", "lane_stopped") and animal in lanes:
                lanes[animal][0] = {"lane_paused": PAUSED, "lane_resumed": RUNNING,
                                    "lane_stopped": STOPPED}[kind]
            elif kind == "assertion":
                if row.get("what") == "asserted":
                    asserted = animal
                elif row.get("what") in ("assertion_ended", "enrolling_ended"):
                    asserted = None
            elif kind in ("fault", "fault_cleared") and row.get("pauses") is True \
                    and row.get("source") in FAULT_SOURCES:
                # **A pause the stopped process left open** (the plan's Task 16) stays open: the
                # first boundary reads its source again and clears it, or keeps it, one row each.
                if kind == "fault" and isinstance(row.get("why"), str):
                    # The last row of an open pause is what it says, and the first when it began
                    # (`_sense`; the final review, M4): `paused_since` outlives a restart.
                    if row["source"] not in self._paused:
                        self._fault_entries[row["source"]] = {"at": row.get("at")}
                    self._fault_entries[row["source"]]["why"] = row["why"]
                    self._paused[row["source"]] = row["why"]
                    retry = row.get("retry_at")
                    if row["source"] == PUMP and isinstance(retry, (int, float)) \
                            and not isinstance(retry, bool):
                        # The pump's retry wait goes on across the restart (the PI, 2026-12-10).
                        self._pump_retry_at = float(retry)
                else:
                    self._paused.pop(row["source"], None)
                    self._fault_entries.pop(row["source"], None)
                    if row["source"] == PUMP:
                        self._pump_retry_at = None
        # The lab day the log last said, which the next `lab_day` row turns from.
        if said_day is not None:
            self._said_day(said_day)
        # **A lane whose run an End ended stays stopped** (the reviewer, 2026-12-07): the End was
        # refused after its lanes' end rows were written, and its pending mark (`ending`) died with
        # the process; its animal, seen again, gets no run at its plan's first stage, as a lane
        # stopped by staff.
        for animal, held in lanes.items():
            if self._ended_by_end(animal):
                held[0] = STOPPED
        # **One number skipped at each level** (XC-685): a stopped process may have opened a block
        # inside a trial whose end, which writes its `numbered` row, never came; the card may hold
        # that number, and no number is strobed twice. Each is on the `restarted` row (`skipped`;
        # the kiosk wire answers' Q3), which the next restart counts on from.
        skipped = {}
        for level in self._wired:
            self._wired[level] += 1
            skipped[level] = self._wired[level]
        # **And that block named, when the last trial any lane started opened one with no `numbered`
        # row** (the kiosk wire answers' Q3): its number was taken as it started, and is the one
        # skipped; its `BLOCK_START` may be on the card, framing that trial. Its row is written
        # before the `restarted` row, so a kill between the two finds it next time.
        killed = None
        if last_start is not None:
            number, animal, start = last_start
            own = start.get("block_in_session")
            if start.get("trial_in_block") == 1 and _whole(own) and (animal, own) not in blocks:
                killed = {"animal": animal, "level": "block", "own": own, "wire": skipped["block"],
                          "trial": number}
        # **The unknown-face frames kept, counted on** (the final review, I4): how many and their bytes,
        # from the rows that say so, and the last one's number, from the folder.
        memory = self.log.memory
        self._frames, self._frame_bytes = memory.frames, memory.frame_bytes
        self._last_face = _last_face(self.directory / FACES)
        self._restarts_here = 1 + sum(1 for row in rows if row.get("kind") == "restarted")
        self.paused_for = next(iter(self._paused.values()), None)
        if self._pump_retry_at is not None:
            # **Never longer than one wait from now** (the Task 16 re-review, R2): the instant was
            # the stopped process's, and a clock set back between the two would stretch the pause.
            self._pump_retry_at = min(self._pump_retry_at, at + self.settings.pump_retry_s)
        stopped_at = at if last_at is None else last_at
        self._resumed = {animal: (state, restarts + 1, stopped_at if began is None else began)
                         for animal, (state, restarts, began) in lanes.items()}
        if self.held is None and self.pump is not None:
            self.pump.begin()
        found = list(self._found)
        if killed is not None:
            self.log.row("numbered", at, by=_actor_map(RESTART), **killed)
        self.log.row("restarted", at, by=_actor_map(RESTART), held=self.held, torn=len(torn),
                     software=_software.taken().as_record(),
                     issued=self._issued, doses=self._issued_doses, skipped=skipped,
                     lanes={animal: state for animal, (state, _, _) in sorted(self._resumed.items())},
                     **({"uncertain": [{"dose": row["dose"], "earned_by": row["earned_by"],
                                        "ml": row["ml"]} for row in found]} if found else {}))
        # **This process's number in the kiosk's lab-time logs** (`_lab_time`; lab-time spec §3.2):
        # one past the largest either holds, and its `open` clock row, joined to `restarted`.
        self._process, skipped = hostclock.next_process(self.directory)
        self._clock_row("open", opened=at)
        self._end_assertion(asserted, at)
        # **Every dose still owed an answer, credited now** -- to the drinker a staff assertion bound as
        # it was given, else to its earner -- identity not asked: it saw nothing of them.
        try:
            self._attribute(final=True, ask=False, by=RESTART)
            # A press's own row, where the stop came before it.
            self._flush_numbered()
        except OSError as failed:
            # Kept, and tried first at the next boundary, which starts no trial until it can be
            # written (`_flush_attributions`).
            self._warn(f"kiosk session {self.session_id} restarted, and who drank its last doses "
                       f"could not be written to its session log ({_cause(failed)}): it is kept, and "
                       f"no trial starts until it is written")
        # Each animal's dose rows, the mended and the restart's own, written now (`_flush_doses`).
        self._flush_doses()
        if found:
            self._warn(_uncertain_sentence(self.session_id, found))
        self._software_warned()
        if self.held is not None:
            self._warn(f"kiosk session {self.session_id} was open when wlx taskd stopped, and it "
                       f"restarted held, not resumed: {self.held}. It takes no trial and gives no "
                       f"reward; end it to close it")
            return
        said = []
        if resumed_code is not None:
            try:
                self.words(self.display.mode().frame_period).emit(resumed_code)
            except Exception as broken:  # noqa: BLE001 -- said, never the restart's end
                said.append(f"its resumption's event code was not strobed ({_cause(broken)})")
        if torn:
            lines = (f"line {torn[0]}" if len(torn) == 1 else
                     f"{len(torn)} lines ({', '.join(map(str, torn[:10]))}"
                     f"{', and more' if len(torn) > 10 else ''})")
            said.append(f"{lines} of its session log could not be read and "
                        f"{'was' if len(torn) == 1 else 'were'} passed over")
        said += skipped
        if self._paused:
            # **A restart into an open pause says so first** (the Task 16 review, I2): what it is
            # paused for and what it waits for, never that it resumes.
            first = next(iter(self._paused))
            self._warn(f"Kiosk session {self.session_id} restarted still paused, since "
                       f"{_lower(_stopped(first, self._paused[first]))}: no trial starts, so no animal gets water from the "
                       f"kiosk, until {self._until(first)}; wlx taskd stopped with it open, it "
                       f"keeps its number, and each animal's lane is rebuilt from its own record "
                       f"as the animal next arrives"
                       + "".join(f"; {sentence}" for sentence in said))
            return
        self._warn(f"Kiosk session {self.session_id} restarted: wlx taskd stopped with it open, and "
                   f"it resumes with the same number; each animal's lane is rebuilt from its own "
                   f"record as the animal next arrives"
                   + "".join(f"; {sentence}" for sentence in said))

    def _recalibrate(self, rows: list[dict]) -> None:
        """**The pump's calibration as the session took it at its open** (`calibrate`), read back from
        its snapshot, never from the service's file now; with none, or one that cannot be read,
        the kiosk converts nothing, saying why."""
        snapshot = self.directory / DOSE_CALIBRATION
        taken = next((row for row in rows if row.get("kind") == "calibration"), None)
        if snapshot.is_file():
            try:
                self.calibration = read_dose_calibration(snapshot)
                return
            except (OSError, ValueError) as unread:
                self.uncalibrated = (f"its dose calibration snapshot {snapshot} cannot be read "
                                     f"({unread}), so no dose has a known volume and none is "
                                     f"guessed")
        elif taken is not None and isinstance(taken.get("why"), str):
            self.uncalibrated = taken["why"]

    def _end_assertion(self, asserted: str | None, at: float) -> None:
        """**A staff assertion never survives a restart** (the plan's Call 9; Review Focus 4): on an
        identity that holds one still, it is ended by the restart, enrollment with it, each an
        `assertion` row; one the log says held when the process stopped and that is not there to
        end is an `assertion` row too, ended by the restart, naming its animal."""
        identity = self.identity
        changes = getattr(identity, "log", None)
        ended = False
        if changes is not None:
            # What the identity logged before the restart is the stopped process's.
            self._assertions = len(changes)
            enroll = getattr(identity, "enroll", None)
            if enroll is not None:
                enroll(False, RESTART)
                ended = any(change.what == "assertion_ended"
                            for change in changes[self._assertions:])
                try:
                    reading = identity.latest()
                except Exception:  # noqa: BLE001 -- a pause's fault, read at the first boundary
                    reading = None
                self._staff(reading)
        if asserted is not None and not ended:
            self.log.row("assertion", at, what="assertion_ended", animal=asserted,
                         by=_actor_map(RESTART), mono=None)

    def parked(self) -> list[str]:
        """**The animals whose lane's run is still parked at a boundary**, by ID: those whose runs
        go on, never ended (`Session.close_run` ends only these). Every other lane's run has ended:
        stopped by a staff member, by its own stops, by a fault, or by an End."""
        return sorted(animal for animal, lane in self.lanes.items()
                      if lane.trials is not None
                      and inspect.getgeneratorstate(lane.trials) == inspect.GEN_SUSPENDED)

    def end(self, by: Actor) -> None:
        """**Write `closed`**, with who ended it, once. The service tells the box. **Every dose is
        attributed first** (`_attribute`, final): none is left uncounted. **A staff assertion ends
        with it** (the plan's Call 9): enrollment is turned off, which ends the assertion, each an
        `assertion` row, so none outlives the session.

        **A write of the session log that fails refuses the End** (`OSError`, raised;
        `Service._ended` says so) with no `closed` row -- one of an animal's own water record never
        does (the PI, 2026-12-09: warned, the session log holding its rows) -- and sent again the
        End goes on from there. Every lane's run is ended before one lane's failed end row is raised
        (the Task 12 re-review 3, N1), as `stopped` does, so a refused End leaves no lane half-way:
        each run has ended, the failed one's without its end row, which reads back as stopped with its process (`parked` says which still run). **A
        restart before the End is sent again keeps each lane it ended stopped** (`_ended_by_end`),
        never reopened at its plan's first stage when its animal is seen."""
        if self.ended:
            raise RuntimeError(f"kiosk session {self.session_id} has already ended")
        # Pending from here until `closed` is written: no lane opens meanwhile (`_lane`).
        self.ending = by
        # A trial's `charged` and `numbered` rows, and who drank each dose, that a failed write left
        # kept, written before the close (`_Charges`, `_flush_attributions`, `_flush_numbered`).
        self._charges.flush(self)
        self._flush_attributions()
        self._flush_numbered()
        # **Each lane's run still parked ends with the session, saying so** (`Session.close_run`;
        # the Task 12 re-review 2, I4): never left to the collector, which writes it no end row.
        unwritten = None
        for lane in self.lanes.values():
            try:
                # Its open block and its run closed on the card first (the kiosk wire answers' Q1a).
                lane.session.close_run(lane.trials, f"{ENDED_BY_END}{by}", "operator", ends=True)
            except OSError as error:
                unwritten = unwritten or error
            except Exception as broken:  # noqa: BLE001 -- the run has ended; said, never the End's
                self._warn(_ends_unsent(lane.animal, self.session_id, broken))
        if unwritten is not None:
            raise unwritten
        # The USB bridge's session closed before the sync box's, its last rows kept (`_unbridged`).
        self._unbridged()
        # **The rows the close's end rows left carried, then each lane file given what it owes**
        # (`_catch_up`; the plan's Task 15b), the last try before the close.
        self._flush_numbered()
        self._catch_up()
        # Every dose given is attributed before the close, identity asked a last time, and one it
        # never answered for credited to its earner, or unattributed (`_attribute`).
        self._attribute(final=True)
        # Each animal's dose rows, written before the close (`_flush_doses`). **One that cannot be
        # is no reason to refuse the End** (the PI, 2026-12-09): the session log holds it, and staff
        # are told which animal's own record the close leaves behind.
        self._flush_doses()
        if self._doses_owed:
            behind = sorted(dict.fromkeys(animal for animal, _, _ in self._doses_owed))
            self._warn(f"kiosk session {self.session_id} ends with the own water record of "
                       f"{', '.join(behind)} behind ({len(self._doses_owed)} rows not written): its "
                       f"session log, {self.log.path}, holds every one of them")
        # **A lane file still refusing its rows is no reason to refuse the End** (the plan's Task
        # 15b; the PI, 2026-12-09: "Keep going, rebuild later"): the session log holds every row,
        # staff are told exactly whose file is behind, by how many rows, and where they are, and
        # the `closed` row lists them (`behind`). They are made whole when that animal's next kiosk
        # lane reads the record for its carry (`assignment.carried`), or from the log (XC-660).
        # Each count is of the rows its file does not hold (`record.unwritten`; the Task 15b
        # review's M5): a catch-up refused partway has written some.
        behind = {animal: {name: _still_owed(keeper.directory, name, lines)
                           for name, lines in sorted(keeper.owed.items())}
                  for animal, keeper in sorted(self._keepers.items()) if keeper.owed}
        # **One warning for each animal, the animal first** (the Task 15b review, I3): every file
        # behind and its rows, then where they are, never cut (`link.NOTE_LIMIT`) with all nine.
        for animal, files in behind.items():
            self._warn(_behind_at_end(animal, self.session_id, files))
        enroll = getattr(self.identity, "enroll", None)
        if enroll is not None:
            enroll(False, by)
            # Identity that refuses to answer (the plan's Task 16) never refuses the End: the
            # assertion's end is logged all the same.
            try:
                reading = self.identity.latest()
            except Exception:  # noqa: BLE001 -- a pause's fault, said at the boundaries
                reading = None
            self._staff(reading)
        # The last words its lanes sent.
        self._flush_words()
        self.log.row("closed", self.wall(), by=_actor_map(by), **({"behind": behind} if behind
                                                                   else {}))
        self.ended = True
        if self.pump is not None:
            self.pump.close()
        # This process's `close` clock row, last: its reading may take seconds (`_close_lab_time`).
        self._close_lab_time()

    # --- the kiosk page (the plan's Task 18; the design §5.8) ---------------------------------------

    def page_changed(self) -> None:
        """**A file the page reads changed** -- an assignment approved or proposed by the service
        (`service.Service._route`) -- so the next `frame` reads them again, each approval's pre-flight
        taken afresh (`_preview`; the Task 18 re-review, R3)."""
        self._page.stale = True
        self._page.previews.clear()

    def frame(self) -> _link.KioskFrame:
        """**What the kiosk page shows** (`link.KioskFrame`), built at a housekeeping pass
        (`service.Service.publish`), never in a trial's frames. **Rebuilt** when the session log took
        a row since the last build, or a command changed a file it reads, or `PAGE_EVERY_S` has
        passed; else the last one is given again. The camera image is taken at most once each
        `IMAGE_EVERY_S`; the assignments and each lane's accepted warnings are read again when a row
        that changes them was written, or each `FILES_EVERY_S`; each animal's trials are read from
        its trial lines' new bytes alone (`_Tally`)."""
        page, memory, now = self._page, self.log.memory, self.wall()
        if (page.frame is not None and memory.written == page.written and not page.stale
                and page.built_at is not None and 0 <= now - page.built_at < PAGE_EVERY_S):
            return page.frame
        if page.image_at is None or not 0 <= now - page.image_at < IMAGE_EVERY_S:
            page.image_at = now
            try:
                image = self.identity.frame()
            except Exception:  # noqa: BLE001 -- identity's fault, said by `_sense`; no image
                image = None
            page.image = (image if isinstance(image, bytes)
                          and len(image) <= _link.KIOSK_IMAGE_LIMIT else None)
        if (page.stale or memory.files_at != page.files_at or page.files_read_at is None
                or not 0 <= now - page.files_read_at < FILES_EVERY_S):
            page.files_at, page.files_read_at, page.stale = memory.files_at, now, False
            page.assignments = tuple(self._assignment_row(animal) for animal in self._animals())
            page.warnings = self._lane_warnings()
        page.frame = self._build(now)
        page.written, page.built_at = memory.written, now
        return page.frame

    def _animals(self) -> list[str]:
        """The animals the page names: the group's enrolled, each with a lane and each the camera
        confirmed, by ID, at most `link.KIOSK_ANIMALS_LIMIT`."""
        group = self.group
        found = set(self.lanes) | set(self._refused) | set(self.log.memory.last_seen)
        if group is not None:
            found |= set(group.enrolled)
        return sorted(animal for animal in found if is_id(animal))[:_link.KIOSK_ANIMALS_LIMIT]

    def _build(self, now: float) -> _link.KioskFrame:
        memory, settings, page = self.log.memory, self.settings, self._page
        today = lab_day(now)
        here = None if self._seen is None else self._seen[0]
        lanes, trials_today = [], 0
        for animal in self._animals():
            row = self._lane_row(animal, today, here)
            trials_today += row.trials
            lanes.append(row)
        # The day's earlier sessions at this kiosk (`_Earlier`): their water, their doses to list, and
        # the trials of an animal this session has no row for.
        earlier = self._earlier
        if earlier is None or earlier.day != today:
            earlier = _Earlier(today)
        named = {row.animal for row in lanes}
        trials_today += sum(count for animal, (count, _) in earlier.trials.items()
                            if animal not in named)
        opened = memory.opened or {}
        group = self.group
        paused_source = next(iter(self._paused), None)
        entry = None if paused_source is None else self._fault_entries.get(paused_source)
        return _link.KioskFrame(
            session_id=self.session_id,
            cage="" if group is None else group.cage,
            group="" if group is None else group.group,
            enrolled=() if group is None else tuple(sorted(group.enrolled)),
            roster=() if group is None else tuple(sorted(group.roster)),
            opened_at=opened.get("at"), opened_by=_words_of(opened.get("by")),
            lab_day=today, threshold=settings.threshold, grace_s=settings.grace_s,
            manual_doses=settings.manual_doses,
            ml_per_dose=None if self.calibration is None else self.calibration.ml_per_dose,
            pump_retry_s=settings.pump_retry_s, finger_mm=settings.finger_mm,
            finger_width_mm=settings.finger_width_mm, frames=settings.frames,
            frame_bytes=settings.frame_bytes,
            paused_for=self.paused_for, paused_source=paused_source,
            paused_since=None if entry is None else entry.get("at"),
            resume_at=self._pump_retry_at if paused_source == PUMP else None,
            held=self.held,
            devices=self._devices(),
            lanes=tuple(lanes),
            at_kiosk=self._at_kiosk(page.image, page.image_at),
            faces=_link.Faces(
                unknown=memory.counts["unknown_face"], swaps=memory.counts["swap"],
                several=memory.several, asserted=memory.asserted, frames_kept=memory.frames,
                frame_bytes_kept=memory.frame_bytes,
                rows=tuple(_face_row(row) for row in reversed(memory.faces))),
            recent=tuple(event for event in (_event_words(row) for row in reversed(memory.recent))
                         if event is not None),
            # Today's alone, as the page heads them (the Task 18 review, M4): each by the lab day its
            # dose was charged on.
            unattributed=_dose_events(memory.unattributed, earlier.unattributed, today),
            shared=_dose_events(memory.shared, earlier.shared, today),
            behind=self._behind(),
            warnings=(*self._own_warnings(now), *page.warnings)[:_link.KIOSK_LIST_LIMIT],
            assignments=page.assignments,
            trials_today=trials_today,
            water_today_ml=self._commanded.get(today, 0.0) + earlier.commanded,
            earlier_unread=self._earlier_said(today),
            uncalibrated=self._no_water(),
            restarted_at=memory.restarted_at,
            pauses=memory.pauses,
            log_refused=self.log.refused,
            last_pause=memory.last_pause,
            last_resumed_at=memory.last_resumed_at,
        )

    def _lane_row(self, animal: str, today: str, here: str | None) -> _link.LaneRow:
        """`animal`'s row: its water today from the ledger and the day's earlier sessions (`_today`), its
        trials today from its own trial lines and theirs, its run's task and stage from its lane's
        last frame, its state and who set it."""
        figures = self._today(animal, today)
        tally = self._page.tallies.get(animal)
        if tally is None:
            tally = self._page.tallies[animal] = _Tally(
                self.root / self.session_id / animal / XCON_DIRNAME / TRIALS)
        tally.read()
        trials, correct = tally.days.get(today, (0, 0))
        # Rows its keeper still owes the file are its record too (`_record_rows`), counted here.
        owed = _Tally(tally.path)
        for line in self._owing(animal).get(TRIALS, ()):
            owed.count(line)
        more = owed.days.get(today, (0, 0))
        trials, correct = trials + more[0], correct + more[1]
        earlier = self._earlier
        if earlier is not None and earlier.day == today:
            ran, right = earlier.trials.get(animal, (0, 0))
            trials, correct = trials + ran, correct + right
        uncertain = self._uncertain_today(animal, today)
        lane = self.lanes.get(animal)
        task = stage = nickname = None
        state, said, faulted = self._lane_state(animal)
        if lane is not None:
            latest = getattr(lane.session.link, "latest", None)
            assigned = lane.assigned or {}
            task = getattr(latest, "task", None) or assigned.get("task")
            task = None if task is None else Path(str(task)).name
            stage = getattr(latest, "block", None) or assigned.get("start_block")
            nickname = getattr(latest, "nickname", None)
        behind = tuple(sorted({name for (who, name) in self.log.memory.behind if who == animal}
                              | set(self._owing(animal))
                              | ({DOSE_ROWS} if animal in self._dose_failing else set())))
        return _link.LaneRow(
            animal=animal, nickname=nickname,
            received_seen_ml=figures.received_seen_ml,
            received_credited_ml=figures.received_credited_ml, earned_ml=figures.earned_ml,
            floor_ml=figures.floor_ml, trials=trials,
            percent_correct=None if trials == 0 else 100.0 * correct / trials,
            task=task, stage=stage, state=state,
            last_seen=self.log.memory.last_seen.get(animal), said=said,
            here=animal == here, behind=behind, faulted=faulted,
            # A dose the pump failed and one a stop left uncertain, each shown as itself.
            pump_raised_ml=max(0.0, figures.pump_raised_ml - uncertain), uncertain_ml=uncertain)

    def _lane_state(self, animal: str) -> tuple[str, str, bool]:
        """**`animal`'s lane as it is now** (`_lane_row`, `kept_frame`): its state, who paused or
        stopped it or why it has none, and whether a fault stopped it or a restart could not rebuild
        it (`_unrebuilt`; the final review, I3), which `/health` answers `down` for, whether or not
        the restart was acknowledged."""
        lane = self.lanes.get(animal)
        last = self.log.memory.said.get(animal)
        if lane is None:
            unrebuilt = self._unrebuilt.get(animal)
            if unrebuilt is not None:
                return "no_lane", unrebuilt, True
            resumed = self._resumed.get(animal)
            if resumed is None or resumed[0] != STOPPED or last is None or not last[4]:
                return "no_lane", self._refused.get(animal) or (
                    "not at the kiosk yet this session" if animal not in self.log.memory.last_seen
                    else "no lane"), False
        # A lane a fault stopped before a restart is stopped still, its animal back or not.
        state, said, faulted = STOPPED if lane is None else lane.state, "", False
        if state != RUNNING and last is not None:
            kind, by, at, why, faulted = last
            said = why if kind == "lane_stopped" and why else (
                f"by {by}" if by else "by the kiosk")
        return state, said, bool(faulted) and state == STOPPED

    def _at_kiosk(self, image: bytes | None, image_at: float | None) -> _link.AtKiosk:
        """Who the last boundary confirmed, with the reading's confidence and source, and the image."""
        seen = self._seen
        reading = self._page.reading
        enrolling = getattr(self.identity, "enrolling", None)
        if not isinstance(enrolling, bool):
            enrolling = None
        if seen is None:
            return _link.AtKiosk(None, None, None, None, image_at if image else None,
                                 seen="absent" if IDENTITY in self._paused else "nobody",
                                 since=None, image=image, enrolling=enrolling)
        animal, what, source = seen
        confidence = by = None
        if reading is not None and reading.animal == animal:
            confidence = reading.confidence
            by = None if reading.by is None else str(reading.by)
        return _link.AtKiosk(animal, confidence, source, by, image_at if image else None,
                             seen="absent" if IDENTITY in self._paused else what,
                             since=self.log.memory.seen_since, image=image, enrolling=enrolling)

    def _devices(self) -> tuple:
        """The kiosk's devices, each as `_sense` last read it: faulted while its pause is open. The
        USB bridge's is a row only of a kiosk that runs on one."""
        paused = self._paused
        rows = []
        for source, name, fine in ((CAMERA, "camera", "taking frames"),
                                   (IDENTITY, "identity", "answering"),
                                   (TOUCH, "touch panel", "alive"),
                                   (PUMP, "pump", "ready"),
                                   (RESERVOIR, "reservoir", "not empty"),
                                   (BRIDGE, "USB bridge", "answering")):
            if source == BRIDGE and self.bridge is None:
                continue
            if source in paused:
                why = ""
                if source == PUMP and self._pump_retry_at is not None:
                    why = "retried after the wait"
                rows.append(_link.DeviceRow(name, "fail", "fault", why))
            elif source == RESERVOIR and self.reservoir is None:
                rows.append(_link.DeviceRow(name, "untested", "not read yet"))
            else:
                rows.append(_link.DeviceRow(name, "pass", fine))
        return tuple(rows)

    def _behind(self) -> tuple:
        """Each animal's own files behind: what its keeper owes (`_LaneFiles.owed`), its water record
        (`_dose_failing`), with the sentence staff were warned with."""
        said = self.log.memory.behind
        rows = []
        for animal, keeper in sorted(self._keepers.items()):
            for name, lines in sorted(keeper.owed.items()):
                rows.append(_link.BehindRow(animal, name, len(lines), _link.cut(
                    said.get((animal, name)) or f"{animal}'s {name} is behind", _link.NOTE_LIMIT)))
        for animal in sorted(self._dose_failing):
            owed = sum(1 for entry in self._doses_owed if entry[0] == animal)
            rows.append(_link.BehindRow(animal, DOSE_ROWS, owed, _link.cut(
                said.get((animal, DOSE_ROWS)) or f"{animal}'s {DOSE_ROWS} is behind",
                _link.NOTE_LIMIT)))
        return tuple(rows[:_link.KIOSK_LIST_LIMIT])

    def _own_warnings(self, now: float) -> tuple:
        """**The kiosk's own warnings, in force at `now`** (`link.KIOSK_ITSELF`), read as each page is
        built, so one comes and goes by itself: its pump calibration record past its days, or dated
        after today on this host's calendar, as `service.Service._today` reads it
        (`warnlist.of_pump_calibration`). Nobody is asked to accept one. **A demo kiosk's record is
        never judged by its date** (the final re-review, N2): it is a placeholder nobody measured
        (`service.DEMO_KIOSK_CALIBRATION`), on a simulated pump, and each lane's pre-flight says
        that no pump calibration has been measured."""
        if self.calibration is None or (self.log.memory.opened or {}).get("demo") is True:
            return ()
        return tuple(_link.KioskWarning(_link.KIOSK_ITSELF, entry.code,
                                        _link.cut(entry.detail, _link.NOTE_LIMIT))
                     for entry in warnlist.of_pump_calibration(self.calibration,
                                                               date.fromtimestamp(now)))

    def _lane_warnings(self) -> tuple:
        """**Each lane's accepted run warnings** (its `warnings.jsonl`, `preflight.WARNINGS`' row),
        named by animal, every one of them, at most `link.KIOSK_LIST_LIMIT` in all."""
        rows = []
        for animal in sorted(self.lanes):
            seen = set()
            for row in self._record_rows(animal, ACCEPTED_WARNINGS):
                code, detail = row.get("code"), row.get("detail")
                if not isinstance(code, str) or not isinstance(detail, str):
                    continue
                if (code, detail) in seen:
                    continue
                seen.add((code, detail))
                rows.append(_link.KioskWarning(animal, _link.cut(code, _link.TEXT_LIMIT),
                                               _link.cut(detail, _link.NOTE_LIMIT)))
        return tuple(rows[:_link.KIOSK_LIST_LIMIT])

    def _assignment_row(self, animal: str) -> _link.AssignmentRow:
        """`animal`'s standing assignment as its file holds it, with its history, newest first."""
        try:
            held = _assignment.load(self.subjects, animal)
            changes = _assignment.history(self.subjects, animal)
        except (_assignment.Torn, _assignment.Refused, OSError) as why:
            return _link.AssignmentRow(animal, None, False, None, None, None, None, None, (), None,
                                       (), (), said=_link.cut(f"its file cannot be read: {why}",
                                                              _link.NOTE_LIMIT))
        if held is None:
            return _link.AssignmentRow(animal, None, False, None, None, None, None, None, (), None,
                                       (), (), said="no assignment yet")
        history = tuple(
            _link.HistoryRow(change.version, change.at, str(change.by),
                             _link.cut(_change_words(change.what), _link.NOTE_LIMIT))
            for change in reversed(changes[-_link.KIOSK_LIST_LIMIT:]))
        values = tuple((str(name), _link.cut(_value_words(value), _link.TEXT_LIMIT))
                       for name, value in sorted(held.values.items()))[:_link.KIOSK_LIST_LIMIT]
        checks, warned, said, plans, stages = self._preview(animal, held)
        raw = tuple((str(name), json.dumps(value, sort_keys=True))
                    for name, value in sorted(held.values.items()))
        whole = (len(raw) <= _link.KIOSK_LIST_LIMIT
                 and all(len(name) <= _link.TEXT_LIMIT and len(value) <= _link.TEXT_LIMIT
                         for name, value in raw))
        return _link.AssignmentRow(
            animal, held.version, held.approved,
            None if held.approved_by is None else str(held.approved_by), held.approved_at,
            held.task, held.plan, held.start_block, values, held.trials,
            tuple(held.acknowledged)[:_link.KIOSK_LIST_LIMIT], history, checks=checks,
            run_warnings=warned, checks_said=said, plans=plans, stages=stages,
            values_json=raw if whole else (), values_whole=whole,
            reapprove=held.approved and self._gate_refused.get(animal) == (
                held.version, tuple(held.acknowledged)))

    def _preview(self, animal: str, held: _assignment.Assignment) -> tuple:
        """**An assignment version's pre-flight, as its lane's start would take it** (the Task 18
        review, I3; the design §5.1: its checks acknowledged at the approval, by name, as at a rig's
        start): the items (`link.KioskCheck`), the run's warnings by code and sentence, what kept it
        from being taken (`""` when nothing did), and the plans its task declares and the stages of
        its plan. **Taken where the lane would start** (the Task 18 re-review, R3): at the stage its
        last kiosk record carries it to (`assignment.carried`, read and never written), else its
        assignment's own, on a session built as its lane's is and never opened, so nothing is
        written. **Kept while what it reads stands**: its version, its bounds file and the sizes added
        beside it (`sizes.ADDED`), its task file, the library beside its task -- its neighbors,
        whose names and codes the rig judges its own by, its configs, paradigms, parts and stimuli
        (`library.library_stamp`) -- and the calibration; dropped when a command changes a file the
        page reads (`page_changed`) and when a lane's gate refuses (`_lane`). A lane's open takes
        its own again, which its gate judges."""
        parts = self.parts
        key = (animal, held.version, held.task, held.plan, held.start_block,
               _stamp(self.subjects / animal / "bounds.py"),
               _stamp(self.subjects / animal / _sizes.ADDED),
               None if parts is None else (_stamp(parts.tasks / held.task),
                                           library_stamp(parts.tasks / held.task)),
               id(self.calibration))
        cached = self._page.previews.get(key)
        if cached is not None:
            return cached
        try:
            if parts is None:
                raise _NoLane("the kiosk's service has not given it its lanes' parts")
            if self.calibration is None:
                raise _NoLane(self.uncalibrated)
            bounds_path = self.subjects / animal / "bounds.py"
            if not bounds_path.is_file():
                raise _NoLane(f"{animal} has no bounds file, {bounds_path}")
            bounds, _ = self._limits(animal, bounds_path)
            task_path = parts.tasks / held.task
            if not task_path.is_file():
                raise _NoLane(f"its task {held.task!r} is not a task file under {parts.tasks}")
            task = _load_task(task_path)
            session = parts.session(self, animal, bounds, bounds_path,
                                    _assignment.recorded(held))
            try:
                went = _assignment.carried(self.root, animal, held, task, write=False)
            except _assignment.Torn:
                went = None  # as the lane's open: it starts from its assignment, warned there
            if went is not None and went.position is None:
                went = None
            session.carried_on = went
            # Its first trial's sizes, which its task checks build, in doses at the kiosk's
            # calibration as its lane's are (`_lane`; the reward structure's item 5).
            session.dose_volume = functools.partial(self._lane_ml_per_dose, animal)
            checked, owed = parts.preflight(session, task_path, dict(held.values), held.plan,
                                            None if went is not None else held.start_block)
        except SystemExit as refused:
            found = ((), (), _link.cut(f"its pre-flight could not be taken: {refused}",
                                       _link.NOTE_LIMIT), (), ())
        except Exception as broken:  # noqa: BLE001 -- the page's; the lane's open judges again
            found = ((), (), _link.cut(f"its pre-flight could not be taken: {_cause(broken)}",
                                       _link.NOTE_LIMIT), (), ())
        else:
            limit = _link.KIOSK_LIST_LIMIT
            found = (
                tuple(_link.KioskCheck(_link.cut(item.name, _link.TEXT_LIMIT), item.result,
                                       _link.cut(item.said, _link.NOTE_LIMIT))
                      for item in checked.items)[:limit],
                tuple((_link.cut(entry.code, _link.TEXT_LIMIT),
                       _link.cut(entry.detail, _link.NOTE_LIMIT)) for entry in owed)[:limit],
                "",
                tuple(_link.cut(str(plan), _link.TEXT_LIMIT) for plan in checked.plans)[:limit],
                tuple(_link.cut(stage.name, _link.TEXT_LIMIT) for stage in checked.stages)[:limit])
        self._page.previews[key] = found
        return found

    def _live(self) -> dict:
        """**What `/health` reads of the page, as it is now** (the Task 20 review, I3): the lab day,
        the pause, its source, since when and when trials resume, the hold, the session log's
        refusal, the restart and the pauses counted -- read from the kiosk itself, never from the
        last page built, so a page that cannot be built never hides one of them."""
        memory, now = self.log.memory, self.wall()
        paused_source = next(iter(self._paused), None)
        entry = None if paused_source is None else self._fault_entries.get(paused_source)
        return dict(
            lab_day=lab_day(now), earlier_unread=self._earlier_said(lab_day(now)),
            uncalibrated=self._no_water(),
            paused_for=self.paused_for, paused_source=paused_source,
            paused_since=None if entry is None else entry.get("at"),
            resume_at=self._pump_retry_at if paused_source == PUMP else None, held=self.held,
            restarted_at=memory.restarted_at, pauses=memory.pauses, last_pause=memory.last_pause,
            last_resumed_at=memory.last_resumed_at, log_refused=self.log.refused)

    def kept_frame(self) -> _link.KioskFrame:
        """**The page's frame when it cannot be built** (`service.Service._kiosk_frame`; the Task
        20 review, I3): the last one built, or one with nothing read (`bare_frame`), with what
        `/health` reads taken from the kiosk now (`_live`), who is at the kiosk and the files behind
        read again where they can be (the re-review, n2), and each animal's row built again, or,
        where that raises too, its last row with its lane's state and fault now (`_lane_state`):
        a pause, a hold, an unwritable log or a lane a fault stopped after the page broke is
        `down`, never the `ok` of the last page built. **A row built that way takes its water from
        the ledger** (`_today`); where that raises too, its `said` tells staff its figures are
        not today's (the re-review, n1): the last page's, or, for an animal it did not name, none."""
        base = self._page.frame or self.bare_frame()
        today = lab_day(self.wall())
        here = None if self._seen is None else self._seen[0]
        before = {row.animal: row for row in base.lanes}
        lanes = []
        for animal in self._animals():
            try:
                lanes.append(self._lane_row(animal, today, here))
                continue
            except Exception:  # noqa: BLE001 -- the page's, said by the service once
                pass
            state, said, faulted = self._lane_state(animal)
            last = before.get(animal)
            row = last or _link.LaneRow(
                animal=animal, nickname=None, received_seen_ml=0.0, received_credited_ml=0.0,
                earned_ml=0.0, floor_ml=None, trials=0, percent_correct=None, task=None,
                stage=None, state=state, last_seen=self.log.memory.last_seen.get(animal))
            try:
                figures = self._today(animal, today)
                uncertain = self._uncertain_today(animal, today)
                row = dataclasses.replace(
                    row, received_seen_ml=figures.received_seen_ml,
                    received_credited_ml=figures.received_credited_ml,
                    earned_ml=figures.earned_ml, floor_ml=figures.floor_ml,
                    pump_raised_ml=max(0.0, figures.pump_raised_ml - uncertain),
                    uncertain_ml=uncertain)
            except Exception:  # noqa: BLE001 -- the page's: its figures said not to be today's
                unread = _link.WATER_AS_LAST_SHOWN if last is not None else _link.WATER_NOT_READ
                said = f"{said} · {unread}" if said else unread
            lanes.append(dataclasses.replace(row, state=state, said=said, faulted=faulted))
        read: dict = {}
        try:
            read["at_kiosk"] = self._at_kiosk(self._page.image, self._page.image_at)
        except Exception:  # noqa: BLE001 -- the page's: the last page's reading kept
            pass
        try:
            read["behind"] = self._behind()
        except Exception:  # noqa: BLE001 -- the page's: the last page's list kept
            pass
        return dataclasses.replace(base, lanes=tuple(lanes), **read, **self._live())

    def bare_frame(self) -> _link.KioskFrame:
        """**The page's frame with nothing read** (the Task 18 review, M11): the session, its
        settings and its pause, every list empty -- for a page that could not be built before it
        ever was, so the kiosk's page, never the console's, is what staff see; what `/health`
        reads of it taken now (`_live`)."""
        settings, group = self.settings, self.group
        return _link.KioskFrame(
            session_id=self.session_id, cage="" if group is None else group.cage,
            group="" if group is None else group.group,
            enrolled=() if group is None else tuple(sorted(group.enrolled)),
            roster=() if group is None else tuple(sorted(group.roster)),
            opened_at=None, opened_by=None, threshold=settings.threshold,
            grace_s=settings.grace_s, manual_doses=settings.manual_doses, ml_per_dose=None,
            pump_retry_s=settings.pump_retry_s, finger_mm=settings.finger_mm,
            finger_width_mm=settings.finger_width_mm, frames=settings.frames,
            frame_bytes=settings.frame_bytes,
            devices=(), lanes=(), at_kiosk=_link.AtKiosk(None, None, None, None, None),
            faces=_link.Faces(0, 0, 0, 0, 0, 0), recent=(), unattributed=(), shared=(),
            behind=(), warnings=(), assignments=(), trials_today=0, water_today_ml=0.0,
            **self._live())


def _value_words(value: object) -> str:
    """A setting's value as the page shows it: a number as written, a word, anything else as JSON."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return json.dumps(value, sort_keys=True)
    return f"{value:g}" if isinstance(value, float) else str(value)


def _change_words(what: object) -> str:
    """**An assignment change in words** (`assignment.Change.what`): an approval as who approved it
    acknowledging which items; a proposal as each field it moved, `name was → now`, a setting each by
    its own name, a first version's fields as they were set."""
    if not isinstance(what, Mapping) or not what:
        return "changed"
    stamp = {"acknowledged", "approved_by", "approved_at"}
    if set(what) <= stamp:
        moved = what.get("acknowledged")
        items = moved.get("now") if isinstance(moved, Mapping) else None
        return "approved" + (f", acknowledging {', '.join(map(str, items))}"
                             if isinstance(items, list) and items else "")
    parts = []
    for name, moved in what.items():
        if name in stamp or not isinstance(moved, Mapping):
            continue
        was, now = moved.get("was"), moved.get("now")
        if name == "values" and isinstance(now, Mapping):
            was = was if isinstance(was, Mapping) else {}
            for key in sorted(set(was) | set(now)):
                if was.get(key) != now.get(key):
                    parts.append(_moved(str(key), was.get(key), now.get(key)))
        else:
            parts.append(_moved(str(name), was, now))
    return "; ".join(parts) or "changed"


def _moved(name: str, was: object, now: object) -> str:
    """One field of a change: `name now` where it was nothing, else `name was → now`."""
    if was is None:
        return f"{name} {'—' if now is None else _value_words(now)}"
    return f"{name} {_value_words(was)} → {'—' if now is None else _value_words(now)}"


def _last_face(folder: Path) -> int:
    """The largest number of a picture in an unknown-face folder, or 0."""
    numbers = [path.stem.rpartition("-")[2] for path in folder.glob("face-*")]
    return max((int(number) for number in numbers if number.isdecimal()), default=0)


def _face_row(row: dict) -> _link.FaceRow:
    """A row of the faces list from an `unknown_face` or `swap` row of the session log."""
    if row.get("kind") == "swap":
        return _link.FaceRow("swap", float(row.get("at") or 0.0), row.get("animal"), row.get("to"),
                             row.get("index"), None, "")
    return _link.FaceRow("unknown_face", float(row.get("at") or 0.0), None, None, None,
                         row.get("frame"), _link.cut(str(row.get("why") or ""), _link.NOTE_LIMIT))


def _dose_events(own, earlier: list[tuple[dict, str]], today: str) -> tuple:
    """**Today's lines of the unattributed or the drunk-by-another list**, newest first: this session's
    rows, then the day's earlier sessions', each naming its session, whose doses have their own
    numbers; at most `link.KIOSK_LIST_LIMIT`."""
    lines = [_dose_event(row) for row in reversed(own) if row.get("lab_day") == today]
    lines += [_dose_event(row, session) for row, session in reversed(earlier)]
    return tuple(lines[:_link.KIOSK_LIST_LIMIT])


def _dose_event(row: dict, session: str | None = None) -> _link.KioskEvent:
    """An `attributed` row as a line of the unattributed or the drunk-by-another list; `session`, the
    earlier session it is from."""
    ml, doses = row.get("ml"), row.get("doses")
    amount = ("" if doses is None else f"{_value_words(doses)} doses") + (
        "" if ml is None else f" · {ml:.2f} mL")
    earned, received = row.get("earned_by"), row.get("received_by")
    if received is None:
        said = f"dose {row.get('dose')} · {amount.strip(' ·')} · nobody was seen drinking it"
        if earned is None:
            said = (f"manual reward, dose {row.get('dose')} · {amount.strip(' ·')} · recorded "
                    f"unattributed")
    else:
        said = (f"{earned} earned dose {row.get('dose')} ({amount.strip(' ·')}); {received} was "
                f"seen drinking it")
    if row.get("uncertain") is True:
        said += " · uncertain: wlx taskd stopped as it was given"
    if session is not None:
        said += f" · earlier today, in session {session}"
    return _link.KioskEvent(float(row.get("at") or 0.0), "dose", "warn",
                            _link.cut(said, _link.NOTE_LIMIT))


def _event_words(row: dict) -> _link.KioskEvent | None:
    """**A session log row in plain words** for the page's recent list: its kind in a word, a tone
    and a sentence; `None` for a row the list does not show."""
    kind, at = row.get("kind"), float(row.get("at") or 0.0)
    animal, by = row.get("animal"), _words_of(row.get("by"))
    said, word, tone = None, kind, ""
    if kind == "seen":
        seen = row.get("seen")
        if animal is not None:
            confidence = row.get("confidence")
            word, tone = "confirmed", "ok"
            said = f"{animal}" + ("" if confidence is None else f" · {confidence:.2f}") + (
                f" · {row.get('source') or 'camera'}")
        elif seen == "unknown":
            word, tone, said = "unknown", "warn", "an unknown face · no trial"
        elif seen == "several":
            word, tone, said = "two faces", "warn", "more than one face in view · no trial"
        elif seen == "confirmed":
            word, said = "below", "a face seen below the threshold · no trial"
        else:
            word, said = "nobody", "nobody in view"
    elif kind == "unknown_face":
        word, tone = "unknown", "warn"
        said = ("frame kept · " + row["frame"]) if row.get("frame") else (
            f"no frame kept: {row.get('why') or 'none'}")
    elif kind == "swap":
        word, tone = "swap", "warn"
        said = (f"{row.get('to')} confirmed during {animal}'s trial {row.get('index')} · aborted as "
                f"animal changed")
    elif kind == "lane_opened":
        word, tone, said = "lane", "ok", f"{animal}'s lane opened"
    elif kind == "lane_refused":
        word, tone, said = "no lane", "warn", f"{animal}: {row.get('why')}"
    elif kind == "lane_paused":
        word, tone, said = "paused", "warn", f"{animal}'s lane paused" + (f" by {by}" if by else "")
    elif kind == "lane_resumed":
        word, tone, said = "resumed", "ok", f"{animal}'s lane resumed" + (f" by {by}" if by else "")
    elif kind == "lane_stopped":
        word, tone = "stopped", "warn"
        said = f"{animal}'s lane stopped for the session" + (
            f": {row.get('why')}" if row.get("why") else "")
    elif kind == "assignment_edit":
        word = "assignment"
        said = (f"{animal}'s assignment v{row.get('version')} proposed by {by}, from its "
                f"{'next trial' if row.get('applies') == 'next_trial' else 'next session'}")
    elif kind in ("fault", "fault_cleared"):
        word, tone = ("fault", "crit") if kind == "fault" else ("cleared", "ok")
        said = str(row.get("why") or "")
    elif kind == "assertion":
        word, tone = "staff", "warn"
        what = row.get("what")
        said = {"enrolling": f"enrollment turned on by {by}",
                "enrolling_ended": f"enrollment turned off by {by}",
                "asserted": f"{by} asserted {animal} is at the kiosk",
                "assertion_ended": f"{by} ended the assertion of {animal}",
                "camera_disagrees": f"the camera confirms {row.get('camera')} while {animal} is "
                                    f"asserted"}.get(what, f"{what}")
    elif kind == "manual_reward":
        word = "reward"
        said = (f"manual reward · {_value_words(row.get('doses'))} doses"
                + ("" if row.get("ml") is None else f" · {row['ml']:.2f} mL")
                + (f" · pressed by {by}" if by else ""))
    elif kind == "opened":
        word, said = "opened", f"kiosk session opened by {by}"
    elif kind == "calibration":
        word = "calibration"
        said = ("no dose calibration: no reward is given" if row.get("ml_per_dose") is None
                else f"pump calibration read · {row['ml_per_dose'] * 1000:.0f} µL a dose")
        tone = "crit" if row.get("ml_per_dose") is None else ""
    elif kind == "restarted":
        word, tone = "restarted", "warn"
        # Said as staff read it (the Task 18 review's m1): no program's name opening the sentence.
        said = ("This kiosk session restarted, and wlx taskd held it" if row.get("held")
                else "This kiosk session restarted, and wlx taskd resumed it")
    elif kind == "restart_acknowledged":
        word, tone = "restart", "ok"
        said = f"restart acknowledged by {by}" if by else "restart acknowledged"
    elif kind == "lab_day":
        word, said = "lab day", f"the lab day turned to {row.get('day')}"
    elif kind == "mended":
        word, tone, said = "mended", "warn", str(row.get("why") or "")
    if said is None:
        return None
    return _link.KioskEvent(at, _link.cut(str(word), _link.TEXT_LIMIT), tone,
                            _link.cut(said, _link.NOTE_LIMIT))

def _doses_named(doses: list[int]) -> str:
    """Doses by number, in words: `dose 3`, `doses 1 and 2`, `doses 1, 2 and 5`."""
    if len(doses) == 1:
        return f"dose {doses[0]}"
    return f"doses {', '.join(map(str, doses[:-1]))} and {doses[-1]}"


def _days_entered(began: float, ended: float) -> list[str]:
    """**The lab days a break from `began` to `ended` entered** (`lab_day`), each a boundary crossed,
    in order; none within one day."""
    return _days_after(lab_day(began), lab_day(ended))


def _days_after(was: str, now: str) -> list[str]:
    """**The lab days after `was`, up to `now`**, each `YYYY-MM-DD`, in order; none where `now` is
    not after `was`."""
    first, last = date.fromisoformat(was), date.fromisoformat(now)
    days, day = [], first + timedelta(days=1)
    while day <= last:
        days.append(day.isoformat())
        day += timedelta(days=1)
    return days


def _midnight_after(day: str) -> float:
    """**The wall instant `day`'s lab day ends**: the next local midnight in `LAB_ZONE` (the plan's
    Call 7: the next local midnight, not 24 h on), so a day of a clock change is 23 h or 25 h
    long. POSIX seconds."""
    after = date.fromisoformat(day) + timedelta(days=1)
    return datetime(after.year, after.month, after.day, tzinfo=LAB_ZONE).timestamp()


def _no_run() -> Generator:
    """**A stopped lane's run**: none, ended before it starts (`Kiosk._lane`)."""
    run = (_ for _ in ())
    run.close()
    return run


def _cause(fault: BaseException) -> str:
    """**A fault in plain words, for staff** (the Task 18 review, I4): its own message, an `OSError`'s
    reason and the file it names, never its class's name; one with no message says so. Should
    saying it raise, a sentence saying that: saying a fault must not become a second one."""
    try:
        if isinstance(fault, OSError) and fault.strerror:
            said = str(fault.strerror) + ("" if fault.filename is None else f" ({fault.filename})")
        else:
            said = str(fault).strip()
    except Exception:  # noqa: BLE001
        said = ""
    return said or "it gave no reason"


def _lower(sentence: str) -> str:
    """A sentence's first letter made small, for its use inside another."""
    return sentence[:1].lower() + sentence[1:]


def _clock(at: float) -> str:
    """A wall instant as staff read a clock: local `HH:MM:SS`."""
    try:
        return datetime.fromtimestamp(at).strftime("%H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "an unknown time"


def _lane_faulted(animal: str, session_id: str, fault: BaseException) -> str:
    """**A lane stopped by its trial's fault, in a sentence for staff** (the Task 15 re-review, R1):
    the animal, that it gets no more trials and so no water from the kiosk this session, that the
    others go on and what restores it -- **then the cause, last** (the Task 15 re-review 2, M2): a
    warning is cut at `link.NOTE_LIMIT`, and a cause naming a long path must never cut the water
    fact. In plain words, no class name (the Task 18 review, I4). **A write its own record refused
    is no such fault** (the plan's Task 15b): the lane goes on (`_lane_file_sentence`)."""
    return (f"{animal}'s lane stopped: {animal} gets no more trials, and so no water from the kiosk, "
            f"for the rest of kiosk session {session_id}; the other animals go on. To give {animal} "
            f"trials again, fix the cause, then End this session and open a new one. Its trial "
            f"failed: {_cause(fault)}")


def _paused_sentence(source: str, cause: object, session_id: str, until: str, at: float,
                     retry_at: float | None = None, wait_s: float = 0.0) -> str:
    """**A pause, in sentences for staff** (the plan's Task 16; the Task 18 review, I4: plain prose,
    as the approved mock-up has it): **what stopped, when, and why first** -- the source, the clock
    time, and what it said, cut to `CAUSE_LIMIT`, no class name -- then what the pause does and
    until when, then that it resumes by itself; so the whole is within `link.NOTE_LIMIT` and never
    cut. **A pump that failed a dose** waits for the console's retry wait, `retry_at`, and its next
    reward tests it (the PI, 2026-12-10 and 2026-12-12)."""
    if cause is None:
        why = ""
    else:
        said = _cause(cause) if isinstance(cause, BaseException) else str(cause)
        why = f" ({_link.cut(said, CAUSE_LIMIT)})"
    stopped = (_NOT_RECORDED if isinstance(cause, _dosing.Unrecorded) else _STOPPED[source])
    stopped += f" at {_clock(at)}{why}."
    effect = ("so no animal gets water from the kiosk; a trial in flight ends unpaid, recorded as "
              "a fault.")
    if retry_at is not None:
        return (f"{stopped} No trial starts until {_clock(retry_at)}, when its pump retry wait of "
                f"{_wait(wait_s)} is over, {effect} Then kiosk session {session_id} resumes by "
                f"itself, and the next reward tests the pump.")
    return (f"{stopped} No trial starts until {until}, {effect} Then kiosk session {session_id} "
            f"resumes by itself.")


def _ends_unsent(animal: str, session_id: str, broken: BaseException) -> str:
    """**A lane whose run's end words the card refused as its kiosk ended or stopped** (`end`,
    `stopped`): the run has ended, its end row saying the fault; the animal first."""
    return (f"{animal}'s run in kiosk session {session_id} ended, but the card refused its end "
            f"words, so the recording may hold its run and block open ({_cause(broken)})")


def _stopped(source: str, sentence: str) -> str:
    """What stopped, as the pause of `source` that says `sentence` puts it."""
    return _NOT_RECORDED if sentence.startswith(_NOT_RECORDED) else _STOPPED[source]


def _uncertain_sentence(session_id: str, found: list[dict]) -> str:
    """**The doses a restart found uncertain, in a sentence for staff** (the design §5.5a): how
    much, whose, and what is done with it."""
    by: dict[str | None, float] = {}
    for row in found:
        by[row["earned_by"]] = by.get(row["earned_by"], 0.0) + row["ml"]
    whose = " and ".join(f"{ml:.2f} mL " + ("of a manual reward" if animal is None
                                            else f"earned by {animal}")
                         for animal, ml in sorted(by.items(), key=lambda item: str(item[0] or "")))
    return _link.cut(f"The kiosk's program stopped while it was giving water, so {whose} may or may not "
                     f"have been given in kiosk session {session_id}. It is counted toward every limit, "
                     f"never as received, and shown as uncertain", _link.NOTE_LIMIT)


def _resumed_sentence(source: str, session_id: str, still: Mapping[str, str],
                      retried: bool = False, wait_s: float = 0.0) -> str:
    """**A pause cleared, in a sentence for staff** (the plan's Task 16): what came back first, then
    whether the kiosk resumes or stays paused for another, named. **A pump retried after the
    console's wait** says only that (the PI, 2026-12-10): it never claims a reading it has not got."""
    back = (f"The pump retry wait of {_wait(wait_s)} is over, and the next reward tests the pump"
            if retried else _UNTIL[source][:1].upper() + _UNTIL[source][1:])
    if not still:
        return f"{back}; kiosk session {session_id} resumes by itself."
    return (f"{back}; kiosk session {session_id} stays paused, since "
            f"{_lower(_stopped(*next(iter(still.items()))))}.")


def _wait(seconds: float) -> str:
    """A wait in words: whole minutes as minutes, else seconds."""
    if seconds % 60 == 0:
        minutes = int(seconds // 60)
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    return f"{seconds:g} s"


def _lane_file_sentence(animal: str, name: str, session_id: str, path: Path,
                        refused: OSError) -> str:
    """**A lane file that refused a row, in a sentence for staff** (the plan's Task 15b; the PI,
    2026-12-09: "Keep going, rebuild later"): the animal and that it goes on working and drinking
    first, then the file and what becomes of its rows, then what to check -- **the cause and the
    path last**, so a long path is what a cut warning loses (`link.NOTE_LIMIT`), never the animal or
    its water."""
    return (f"{animal} goes on working and drinking: its {name} in kiosk session {session_id} "
            f"could not be written, so its rows are carried on the kiosk's session log and written "
            f"to the file once it can be, or rebuilt from the log at a restart. Check the disk and "
            f"the folder's permissions ({_cause(refused)}; {path})")


def _behind_at_end(animal: str, session_id: str, files: Mapping[str, int]) -> str:
    """**An animal's own record left behind at a kiosk session's End, in a sentence for staff** (the
    plan's Task 15b; its review's I3): the animal first, then each file and the rows it lacks, then
    where the rows are and when they are written -- one sentence for each animal, within
    `link.NOTE_LIMIT` with all nine of its files behind and a session's own number, so nothing is
    cut; the session log's path is said from the sessions folder, the `closed` row naming each."""
    listed = ", ".join(f"{name} ({count} row{'' if count == 1 else 's'})"
                       for name, count in files.items())
    return (f"{animal}'s own record is behind at the End: {listed}. The rows are in "
            f"{session_id}/{KIOSK_DIRNAME}/{SESSION_LOG}, and are written to {animal}'s files when "
            f"its next kiosk lane opens")


def _still_owed(directory: Path, name: str, lines: list[str]) -> int:
    """How many of `lines`, owed to file `name` in `directory`, it does not hold (`record.unwritten`);
    all of them where it cannot be read, and one for a whole file."""
    if name in WHOLE:
        return 1
    try:
        return len(_record.unwritten(directory / name, lines)[0])
    except OSError:
        return len(lines)


def _rows(path: Path) -> list[dict]:
    """A record's rows, one a line, or none where it is not there; a line that is not a row is
    passed over (a crash tears the last)."""
    return _log_rows(path)[0] if path.exists() else []


def _config_assignment(directory: Path) -> dict | None:
    """The assignment a lane's `config.json` records, or `None` where it records none."""
    try:
        config = json.loads((directory / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return config.get(_assignment.CONFIG_KEY) if isinstance(config, dict) else None


def _most_paid(structure: Trial, doses: Mapping[str, float]) -> float:
    """**The most doses one trial of `structure` can pay**, `doses` giving each reward's: what it
    pays as it starts, and the dearest way through its states from there, or infinite where a trial
    can come round to a reward again. What each step pays is the engine's own account
    (`run.payments`), rewards paid on entering a state among them. Counted over every way the states
    allow, whether or not a trial could meet it, so it is never too few. **Each `Exchange`, and each
    `Token` gaining tokens**, which can fill a row, counts as `doses[run.EXCHANGED]`, the dearest
    exchange entry (the reward structure plan's Task 14), and nothing where `doses` gives none."""
    start, taken = payments(structure)

    def paid(refs: tuple) -> float:
        return sum(doses.get(ref, 0) for ref in refs)

    most: dict = dict.fromkeys(taken, 0)
    # The dearest way visits each state at most once, so one more pass than there are states finds
    # nothing dearer, unless a loop pays.
    for _ in range(len(taken) + 1):
        before = dict(most)
        for name, edges in taken.items():
            most[name] = max((paid(refs) + (0 if isinstance(to, Outcome) else most[to])
                              for refs, to in edges), default=0)
        if most == before:
            return paid(start) + most[structure.start]
    return math.inf


def _whole_doses(value: object) -> bool:
    return _number(value) and float(value).is_integer()


def _doses(bounds, bounds_path: Path, most: int | None = None) -> dict:
    """**A kiosk reward is a whole number of doses** (the PI, 2026-12-06, item 12): each reward
    ceiling of a lane's bounds, by name, `{"doses": value, "maximum": maximum}`; `_NoLane` for
    one in mL, a value or a maximum that is not a whole number of doses, a value past its maximum,
    or a maximum past `most`, the doses the kiosk's pump takes at once (`bridge.Pump.most`)."""
    rewards = {}
    for name, ceiling in bounds.ceilings.items():
        if ceiling.unit == MILLILITERS:
            raise _NoLane(f"{bounds_path}'s {name!r} is in mL, and a kiosk reward is a whole "
                          f"number of doses (unit {DOSES!r}; the PI, 2026-12-06)")
        if ceiling.unit != DOSES:
            continue
        for what, value in (("value", ceiling.value), ("maximum", ceiling.maximum)):
            if not _whole_doses(value):
                raise _NoLane(f"{bounds_path}'s {name!r} has the {what} {value!r}, and a kiosk "
                              f"reward is a whole number of doses (the PI, 2026-12-06)")
        if ceiling.value > ceiling.maximum:
            # A dose past the animal's ceiling is refused (the plan's Global Constraints); the
            # charge refuses it too (`welfare.Welfare.deliver_doses`), where the dose is.
            raise _NoLane(f"{bounds_path}'s {name!r} is {ceiling.value!r} doses, past its own "
                          f"maximum of {ceiling.maximum!r}")
        if most is not None and ceiling.maximum > most:
            raise _NoLane(f"{bounds_path}'s {name!r} allows {int(ceiling.maximum)} doses in one "
                          f"reward, and the kiosk's pump takes at most {most} at once")
        rewards[name] = {"doses": int(ceiling.value), "maximum": int(ceiling.maximum)}
    return rewards


__all__ = ["Binding", "CALIBRATION_FIELDS", "DOSES", "DOSE_CALIBRATION", "DoseCalibration",
           "ENDED_BY_END", "FACES", "Inbox", "KINDS", "KIOSK", "LAB_ZONE", "Kiosk", "Lane",
           "LaneParts", "ManualRefused",
           "NO_WORLD", "PAUSED", "RESTART",
           "REVOLUTIONS", "RUNNING", "SEEN_DRINKING", "SESSION_LOG", "STOPPED", "SessionLog",
           "Settings", "UNATTRIBUTED", "UNCALIBRATED", "Unbound", "Uncalibrated", "Watch", "bind",
           "lab_day", "open_kiosks", "read_dose_calibration"]
