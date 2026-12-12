"""One gaze position from both eyes, or from the one that still tracks, every frame.

The eye-calibration block's design, section 6, for direct view (the PI, 2026-12-12; XC-001):

- **Both eyes good and valid: their mean.** One lost, or left out for its quality: the other alone.
  Neither: no position.
- **No jump at a switch.** The two eyes' maps never agree exactly, so going from the mean to one
  eye would move the position by half their difference, which could look like a saccade or leave a
  window. Alone, an eye is corrected by half the mean difference over the last 0.1 s that both were
  in use in this trial. **Two moves are left**: where one eye was alone from the trial's first
  frame there is no difference to correct by, so the other's first return moves the position by
  half of it; and where the difference has changed while an eye was lost, its return moves it by
  half the change.
- **No flicker.** A lost eye is dropped at once and returns only after 0.05 s of valid samples.
  Until it returns nothing of it is used, its difference from the other included.

**A frame with no sample is not a loss.** A poll-based tracker is late now and then
(`eye.Tracker.staleness`), and an eye dropped by one late datagram would be out for 0.05 s. So
`settle` is told "no word" apart from "lost", keeps the eyes it had, and leaves it to
`gaze.Tracked` to say when the silence has lasted too long.

**What the rig used, not what an analysis should**: the raw signal of both eyes is recorded beside
this, unaltered (EYE-12).

`gaze.Tracked` settles these each frame when it is given them. Without them it keeps the
stereoscope's rule, each eye on its own and both required where a window asks for both.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

#: Taken from a number of frames before it is rounded up, so 0.05 s at 240 Hz is 12 frames whatever
#: the division's last digit.
_ROUNDING = 1e-6


@dataclass(frozen=True, slots=True)
class EyeRule:
    """Which eyes may be used, and how one is lost and returns. The two times are engineering
    starts (the design's section 13), not from the literature."""

    #: Whether the eye may be used at all: `False` leaves it out for its map's quality.
    left: bool = True
    right: bool = True
    #: How long a lost eye must be valid before it is used again.
    return_after_s: float = 0.05
    #: How much of the time both were in use the difference between them is averaged over.
    difference_over_s: float = 0.1
    #: How many changes a trial has room for.
    room: int = 256

    def __post_init__(self) -> None:
        if not (self.return_after_s >= 0.0 and math.isfinite(self.return_after_s)):
            raise ValueError(f"return_after_s is a number of seconds from 0, "
                             f"not {self.return_after_s!r}")
        if not (self.difference_over_s > 0.0 and math.isfinite(self.difference_over_s)):
            raise ValueError(f"difference_over_s is a number of seconds above 0, "
                             f"not {self.difference_over_s!r}")
        if self.room < 1:
            raise ValueError(f"room is a number of changes, 1 or more, not {self.room!r}")


@dataclass(frozen=True, slots=True)
class EyeChange:
    """**From `frame` on, `eyes` were used**, until the next change. Two may share a frame, when
    each eye changed on it: the last is the state, and the first held for no frame."""

    frame: int
    #: `"both"`, `"left"`, `"right"` or `"none"`.
    eyes: str
    #: `"start"`, the trial's first frame; `"left lost: <reason>"`, the reason one of `eye.WHY`;
    #: `"both lost"`, neither left of two that may be used; `"left back"`; and the right's.
    why: str


class Eyes:
    """**The eyes in use, and the one position they give.** One for a session's rule, readied
    between trials (`new_trial`), told each frame's two positions (`settle`), and read after the
    trial (`changes`).

    **On the trial loop's path**, so `settle` builds nothing: the last differences and the changes
    are written into lists made here, and the one loop, over those differences, runs on a frame
    that had both eyes and lost one, or both."""

    def __init__(self, rule: EyeRule, frame_period: float) -> None:
        if not (frame_period > 0.0 and math.isfinite(frame_period)):
            raise ValueError(f"a frame lasts a number of seconds above 0, not {frame_period!r}")
        self.rule = rule
        self.frame_period = frame_period
        #: How many valid frames in a row bring a lost eye back.
        self._needed = math.ceil(rule.return_after_s / frame_period - _ROUNDING)
        #: **Half of left less right, on the last frames both were in use, a ring.** Halved before
        #: they are subtracted, so no two finite positions give an infinity.
        held = max(1, round(rule.difference_over_s / frame_period))
        self._dx = [0.0] * held
        self._dy = [0.0] * held
        #: The changes, in the order they came: the frame, the eyes, what happened and why.
        self._at = [0] * rule.room
        self._eyes = [""] * rule.room
        self._what = [""] * rule.room
        self._reason = [""] * rule.room
        self.new_trial()

    def new_trial(self) -> None:
        """Ready for a trial: no eye seen, no difference known, no change recorded. What `changes`
        gave of the last trial is gone."""
        #: **The position**, in degrees: the last one while neither eye is in use, and before any,
        #: no number, never the center.
        self.x = math.nan
        self.y = math.nan
        #: The eyes in use: `"both"`, `"left"`, `"right"` or `"none"`.
        self.using = "none"
        #: The frame of the first change there was no room for, or `None`: from it on the record
        #: does not say which eyes were used.
        self.incomplete_from: int | None = None
        #: How many frames of this trial have been settled.
        self.settled = 0
        self._left_in = False
        self._right_in = False
        #: Each eye's valid frames in a row. **Enough from the start**, so one valid in the first
        #: sample is used at once, and one lost there waits as any lost eye does.
        self._left_valid = self._needed
        self._right_valid = self._needed
        #: The frame the present silence began on, or `None`.
        self._silent_from: int | None = None
        self._known = 0
        self._next = 0
        #: What an eye alone is corrected by: half the mean difference.
        self._half_x = 0.0
        self._half_y = 0.0
        self._changes = 0

    def settle(self, frame: int, left: "tuple[float, float] | None",
               right: "tuple[float, float] | None", why_left: str, why_right: str) -> None:
        """**Frame `frame`'s two positions**, in degrees, each `None` where that eye is lost, with
        why (`eye.WHY`): sets `x`, `y` and `using`, once a frame. **`None` for both and no reason
        for either is no word of them**, a sample that did not come: the eyes in use stay, and the
        frame counts neither toward a lost eye's return nor against it."""
        first = self.settled == 0
        self.settled += 1
        if left is None and right is None and not why_left and not why_right:
            if self._silent_from is None:
                self._silent_from = frame
            if first:
                self._record(frame, "none", "start", "")
            return
        rule = self.rule
        had_left = self._left_in
        had_right = self._right_in
        use_left = False
        use_right = False
        if rule.left:
            if left is None:
                self._left_valid = 0
            else:
                self._left_valid += 1
                use_left = self._left_valid >= self._needed
        if rule.right:
            if right is None:
                self._right_valid = 0
            else:
                self._right_valid += 1
                use_right = self._right_valid >= self._needed
        self._left_in = use_left
        self._right_in = use_right
        self.using = (("both" if use_right else "left") if use_left
                      else "right" if use_right else "none")
        if first:
            self._record(frame, self.using, "start", "")
        elif use_left != had_left or use_right != had_right:
            self._changed(frame, had_left, had_right, why_left, why_right)
        self._silent_from = None

        if use_left and use_right:
            at = self._next
            self._dx[at] = left[0] * 0.5 - right[0] * 0.5
            self._dy[at] = left[1] * 0.5 - right[1] * 0.5
            self._next = at + 1 if at + 1 < len(self._dx) else 0
            if self._known < len(self._dx):
                self._known += 1
            # Halved, then summed, as `gaze.Tracked.gaze_cyclopean` takes the mean.
            self.x = left[0] * 0.5 + right[0] * 0.5
            self.y = left[1] * 0.5 + right[1] * 0.5
            return
        if had_left and had_right:
            # Neither left counts too: the one that returns first is corrected by this.
            self._average()
        if use_left:
            x = left[0] - self._half_x
            y = left[1] - self._half_y
            # Two finite numbers near a float's largest can still make an infinity, which would
            # raise in a window's angle: the eye's own position then.
            self.x = x if math.isfinite(x) else left[0]
            self.y = y if math.isfinite(y) else left[1]
        elif use_right:
            x = right[0] + self._half_x
            y = right[1] + self._half_y
            self.x = x if math.isfinite(x) else right[0]
            self.y = y if math.isfinite(y) else right[1]

    def _average(self) -> None:
        """Half the mean difference over what the ring holds. **Summed afresh**, a fixed number of
        steps on the frame the two are no longer both in use, rather than kept as a running sum,
        in which one huge reading would leave its rounding for the rest of the trial; each divided
        before it is added, so the sum is finite."""
        known = self._known
        x = 0.0
        y = 0.0
        index = 0
        while index < known:
            x += self._dx[index] / known
            y += self._dy[index] / known
            index += 1
        self._half_x = x
        self._half_y = y

    def _changed(self, frame: int, had_left: bool, had_right: bool, why_left: str,
                 why_right: str) -> None:
        """A change for each eye that returned or was lost since the last frame: returns first, so
        one eye taking over from the other never reads as neither."""
        use_left = self._left_in
        use_right = self._right_in
        if use_left and not had_left:
            self._record(frame, "both" if had_right else "left", "left back", "")
        if use_right and not had_right:
            self._record(frame, "both" if had_left or use_left else "right", "right back", "")
        lost_left = had_left and not use_left
        lost_right = had_right and not use_right
        if not (lost_left or lost_right):
            return
        if not (use_left or use_right):
            # **From where no eye was seen**: a silence that ends without one began the loss.
            if self._silent_from is not None:
                frame = self._silent_from
            if self.rule.left and self.rule.right:
                self._record(frame, "none", "both lost", "")
                return
        if lost_left:
            self._record(frame, self.using, "left lost", why_left)
        else:
            self._record(frame, self.using, "right lost", why_right)

    def _record(self, frame: int, eyes: str, what: str, reason: str) -> None:
        at = self._changes
        if at == len(self._at):
            if self.incomplete_from is None:
                self.incomplete_from = frame
            return
        self._at[at] = frame
        self._eyes[at] = eyes
        self._what[at] = what
        self._reason[at] = reason
        self._changes = at + 1

    def changes(self) -> "tuple[EyeChange, ...]":
        """**This trial's changes, in order**, the first its first frame's state: between trials,
        before `new_trial`. They are all of them unless `incomplete_from` says otherwise."""
        return tuple(
            EyeChange(self._at[index], self._eyes[index],
                      f"{self._what[index]}: {self._reason[index]}" if self._reason[index]
                      else self._what[index])
            for index in range(self._changes))
