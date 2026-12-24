"""The eye-calibration codes: which window a trial fixates, and where its fixation point is.

wl-xpreproc fits each session's gaze map from three things in the strobed stream (its
`schema/eye.py`, `EyeCalibration.make`, read at its main `f2cec1a`): a `TARGET_POSITION` of role
`FIXATION_POINT` saying where the point is, then `FIXATION_ACQUIRED` and `FIXATION_END` bounding
a completed hold on it. It averages raw gaze between the two and pairs the mean with the last
role-0 position strobed **before** `FIXATION_ACQUIRED`. Design:
`docs/superpowers/specs/2026-12-08-eye-calibration-codes-design.md`.

**The framework strobes them, never a task** (the design's §3). A task author writes no code for
them and cannot forget them: `run._Loop` reads the trial's structure between trials through this
module and strobes the three on the frames below whenever `taskd` asks it to (`fixation_codes`):
for every trial of a session of one animal, and **for none of a kiosk lane's** (the merge of
2026-12-12), whose animal is head-free and answers by touch with no eye tracker reading it. A touch
task has no fixation here anyway (`Touched`, `HoldTouch` and `Untouched` are no `Entered` or `Hold`);
a gaze task assigned to a lane has one, and would have strobed a fixation no eye made.

- **The fixation window** (`fixation`): following the trial's states from its start, breadth
  first, each state's edges in their order, the window of the first `Entered` or `Hold`, if it is
  a hand-written `Window` that scores a stimulus (`on` names one). That stimulus is the fixation
  point. A trial with none -- no gaze criterion, or a first one on an array's objects or on a
  remembered place -- strobes none of the three.
- **`TARGET_POSITION`** (`target_words`): its words are built here, between trials, for every
  `Show` of the fixation point and every `Update` that moves it (`at`), and strobed by the loop
  with that action, as a `Mark` is: so on the frame the point is put up or moved, before any
  hold on it can begin.
- **The fixation holds** (`fixation_holds`): in each state, its first `Hold` on any hand-written
  `Window` that scores the fixation point -- the window acquisition used, or a second, tighter one
  around the same point (a large acquisition window and a tight hold window, the eye-codes review's
  Minor 2) -- never a hold on another stimulus's window, which their calibration would pair with
  the point's place.
- **`FIXATION_ACQUIRED`**: on the frame a fixation hold has run the settle, the
  console setting `task.FIXATION_SETTLE` (start `SETTLE_S`), counted as the loop counts a
  `Hold`, if that frame is before the hold completes. **`FIXATION_END`**: on
  the frame that hold completes, its edge taken, for a hold that was acquired; never on a break.

**The windows are taken to be gaze's** (the eye-codes review's Minor 4). `Window` is documented as
gaze, a joystick or a touch, and no world today scores a window by anything but gaze where this
runs (a touch is its own guard, `Touched`); a future joystick world reusing `Entered` and `Hold`
would be framed here as fixation and paired with the eye, and needs `fixation` to say no for it.
"""

from __future__ import annotations

from collections import deque
from typing import NamedTuple

from wl_xcon.encode import FIXATION_POINT, words_for_target
from wl_xcon.task import Entered, Hold, P, Show, Trial, Update, Window, position_of

#: **How long a hold on the fixation point runs before the eye counts as settled on it, at the
#: start** (the design's §2): the start of the console setting `task.FIXATION_SETTLE`, on every task
#: that fixates (the PI's rule of 2026-11-07, every number a console setting), which a person may
#: change as any timing. `FIXATION_ACQUIRED` is strobed on the frame the hold has run the setting's
#: value, as a
#: `Hold` counts (the frame gaze is first inside counts), so wl-xpreproc's mean of raw gaze over
#: the window leaves out the landing. **An engineering default, unmeasured** (docs/references/
#: decisions.md, EYE-31): the dual-Purkinje signal rings as the lens settles at a saccade's end
#: [@ressmeyer2026openirisdpi, §4.1; @deubel1995fourth], for a time no source in the library
#: gives; the bench's eye loop (V3, XC-072) is where it is to be measured. A hold of this or less
#: gives no window.
SETTLE_S = 0.05


class Fixation(NamedTuple):
    """A trial's fixation window and the stimulus it scores, by name."""

    window: str
    stimulus: str


def fixation(trial: Trial) -> "Fixation | None":
    """The trial's fixation window and point (module docstring), or `None` when it has none.

    Between trials: it walks the trial's states, so it builds as it goes."""
    windows = {window.name: window for window in trial.windows if isinstance(window, Window)}
    states = {state.name: state for state in trial.states}
    seen = {trial.start}
    queue = deque([trial.start])
    while queue:
        state = states.get(queue.popleft())
        if state is None:
            continue
        for edge in state.go:
            guard = edge.guard
            if isinstance(guard, (Entered, Hold)):
                window = windows.get(guard.window)
                if window is None or not isinstance(window.on, str):
                    return None
                return Fixation(window.name, window.on)
        for edge in state.go:
            if isinstance(edge.to, str) and edge.to not in seen:
                seen.add(edge.to)
                queue.append(edge.to)
    return None


def fixation_holds(trial: Trial, fixed: "Fixation | None") -> "dict[str, Hold | None]":
    """**Each state's fixation hold** (module docstring), by state name: its first `Hold` edge on
    a hand-written `Window` whose `on` is the fixation point, else `None`; every state `None` for a
    trial with no fixation. Between trials."""
    if fixed is None:
        return {state.name: None for state in trial.states}
    on_point = {window.name for window in trial.windows
                if isinstance(window, Window) and window.on == fixed.stimulus}
    return {state.name: next((edge.guard for edge in state.go if isinstance(edge.guard, Hold)
                              and edge.guard.window in on_point), None)
            for state in trial.states}


def seconds_at(value: object, values: dict, starts: dict) -> "tuple[float, float] | None":
    """A hold's or the settle's seconds at `values`, else at its setting's start (`starts`), as
    `(least, most)`: a number, or a draw's or a staircase's pair as `check.laid_out` reads one;
    `None` for anything else. Between trials, for the check (`check.settle_swallows_hold`)."""
    if isinstance(value, P):
        value = values.get(value.name, starts.get(value.name))
    if isinstance(value, tuple) and len(value) == 2:
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
            return float(min(value)), float(max(value))
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value), float(value)
    return None


def target_words(trial: Trial, fixed: Fixation, values: dict) -> "tuple[tuple[object, tuple[int, ...]], ...]":
    """**Each action that puts the fixation point up or moves it, with the `TARGET_POSITION`
    words that say where** (role `FIXATION_POINT`), resolved at `values`: every `Show` of it and
    every `Update` of it that sets `at`, on a state's entry or an edge. The loop strobes an
    action's words as it takes the action (`run._emit`), finding it by identity, so a frame
    builds nothing.

    **Where the point is drawn**, its own position (`task.position_of`: a `Polar` converted
    exactly, `geometry.polar_deg`, a pair as per-axis degrees), cyclopean, never its window's
    center; and never a mean pixels per degree. Between trials, so a position that cannot be
    framed raises before the trial's first frame (`encode.words_for_target`)."""
    found: list[tuple[object, tuple[int, ...]]] = []
    for state in trial.states:
        actions = [*state.enter, *(action for edge in state.go for action in edge.do)]
        for action in actions:
            if isinstance(action, Show) and action.stimulus.name == fixed.stimulus:
                at = action.stimulus.at
            elif (isinstance(action, Update) and action.stimulus == fixed.stimulus
                  and "at" in action.changes()):
                at = action.at
            else:
                continue
            x, y = position_of(at, values)
            found.append((action, tuple(words_for_target(FIXATION_POINT, x, y))))
    return tuple(found)
