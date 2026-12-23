"""Turning events into the 16-bit strobed word stream.

The protocol is `wl-preproc`'s and is frozen (ADR-0007): escape word, payload
words, then an XOR checksum over the escape and its payload. This module produces
that stream; **it never reads one.** Decoding is theirs, and a second decoder here
would be a second definition of the framing, free to drift from the one the
recordings are actually written against.

Tests assert the agreement by round-tripping through their own `decode_stream`
(S2 §6.2), which is why this file may be written independently without becoming a
second source of truth.
"""

from __future__ import annotations

WORD_MASK = 0xFFFF


#: The two escapes whose payload is one uint32, by `wl-preproc`'s names. `taskd`
#: strobes each trial's number behind `TRIAL_NUMBER` (XC-155). `CONDITION` is framed
#: here and emitted by nothing yet (XC-197): a task's plans give runs real conditions
#: since engine build C2b, and their numbers wait for the lab's condition registry,
#: build C5 (the PI, 2026-10-19, "Wait for the registry": names only until then).
TRIAL_NUMBER = 0x8001
CONDITION = 0x8003

#: wl-preproc's `Escape.BLOCK_START`: two payload words, `(block_number,
#: task_type_code)`, each a 16-bit word of its own, not one uint32. `taskd` strobes it
#: as each block opens, with the block's `block_in_session` (session-levels spec §4).
BLOCK_START = 0x8002

#: wl-preproc's `Escape.RUN_START` (XC-205): two payload words, `(run_number,
#: task_type_code)`, `BLOCK_START`'s layout. `taskd` strobes it as each run starts, with
#: the run's `run_in_session` (session-levels spec §4). **Named apart from the
#: allocation's `RUN_START`** (4135, which `taskd` looks up by name and still strobes
#: just before it): that one is a task event in the allocation, and this is the
#: framework's escape, the run wl-preproc measures.
RUN_ESCAPE = 0x8006

#: wl-preproc's `Escape.TARGET_POSITION`: three payload words, `(role, x_dva, y_dva)`, each axis
#: offset-binary hundredths of a degree (their `encode_dva`), +x rightward, +y upward, straight
#: ahead `(0, 0)`. `run._Loop` strobes it for the fixation point, role `FIXATION_POINT`, each time
#: the point is shown or moved (`eyecodes`; the eye-calibration codes design, 2026-12-08).
TARGET_POSITION = 0x8004

#: wl-preproc's `TargetRole.FIXATION_POINT`: the role word of a fixation point's position, the
#: one their calibration pairs a `FIXATION_ACQUIRED`/`FIXATION_END` window with.
FIXATION_POINT = 0

#: Their `DVA_SCALE` and `DVA_OFFSET`, mirrored as `PAYLOAD_WORD_COUNTS` is: a position in
#: hundredths of a degree, offset so straight ahead is 32768 and no sign is carried.
DVA_SCALE = 100
DVA_OFFSET = 32768

#: The task type code strobed for a task declaring none (`Task.code`'s default; the
#: paradigms design §5.10; spec §4). wl-preproc's `TaskTypeCode` namespace is 1-255
#: (`contracts/events.py`), so 0 names no task: it says "not allocated" rather than
#: naming another.
UNALLOCATED_TASK_CODE = 0

#: Payload word counts, mirroring `wl-preproc`'s `PAYLOAD_WORD_COUNTS`. Mirrored
#: rather than imported so the rig carries no pipeline dependency; the round-trip
#: tests are what keep the mirror honest, and a drift fails there rather than in a
#: recording.
_UINT32_ESCAPES = (TRIAL_NUMBER, CONDITION)

#: Their range allocation: 32768+ introduces a multi-word payload. Any word at or
#: above this is structural, never a plain code.
_ESCAPE_FLOOR = 0x8000


def words_for_code(code: int) -> list[int]:
    """One word for a simple event code.

    **Refuses an escape value.** Their decoder treats a word at or above
    `_ESCAPE_FLOOR` as the start of a payload and consumes the following words as
    its body, so a bare escape emitted as a plain code swallows the events after
    it and then fails a checksum against words that were never a payload. The
    damage is the rest of the trial's codes, not this one -- which is why it is
    refused where it is written rather than detected where it is read.
    """
    value = int(code)
    if not 0 < value <= WORD_MASK:
        raise ValueError(f"event code out of 16-bit range: {value}")
    if value >= _ESCAPE_FLOOR:
        raise ValueError(
            f"code {value:#06x} is an escape value; emitting it as a plain code "
            f"would make the decoder consume the following events as its payload"
        )
    return [value]


def _checksum(escape: int, words: list[int]) -> int:
    accumulator = escape
    for word in words:
        accumulator ^= word
    return accumulator & WORD_MASK


def words_for(escape: int, value: int) -> list[int]:
    """The full word sequence for a uint32-payload escape.

    High word first, matching their `TRIAL_NUMBER: 2  # uint32, high word first`.
    """
    if escape not in _UINT32_ESCAPES:
        raise ValueError(f"not a uint32-payload escape: {escape:#06x}")
    if not 0 <= value <= 0xFFFFFFFF:
        raise ValueError(f"value out of uint32 range: {value}")
    payload = [(value >> 16) & WORD_MASK, value & WORD_MASK]
    return [escape, *payload, _checksum(escape, payload)]


def _numbered(escape: int, level: str, number: int, task_code: int) -> list[int]:
    """The full word sequence of an escape whose payload is `(number, task_type_code)`:
    the escape, the number (counting from 1), the task's type code, and the checksum
    every escape carries. `BLOCK_START` and `RUN_START` share this layout in wl-preproc's
    `PAYLOAD_WORD_COUNTS`, so they share one framing, and one set of refusals, here.
    `level` names the number in a refusal: `block` or `run`."""
    if not 0 <= number <= WORD_MASK:
        raise ValueError(f"{level} number out of 16-bit range: {number}")
    if number < 1:
        raise ValueError(f"a {level} number counts from 1: {number}")
    if not 0 <= task_code <= WORD_MASK:
        raise ValueError(f"task code out of 16-bit range: {task_code}")
    payload = [number, task_code]
    return [escape, *payload, _checksum(escape, payload)]


def words_for_block(block_number: int, task_code: int) -> list[int]:
    """`BLOCK_START`'s full word sequence: the escape, the block's number in the
    session, the task's type code, and the checksum every escape carries.

    Called before anything of the block is strobed, as `words_for` is for a trial's
    number (XC-155): a value that cannot be framed raises ahead of the stream."""
    return _numbered(BLOCK_START, "block", block_number, task_code)


def words_for_run(run_number: int, task_code: int) -> list[int]:
    """wl-preproc's `RUN_START` (`RUN_ESCAPE` here): the escape, the run's number in the
    session, the task's type code, and the checksum (XC-205).

    Called before anything of the run is strobed, as `words_for_block` is for a block:
    a value that cannot be framed raises ahead of the stream."""
    return _numbered(RUN_ESCAPE, "run", run_number, task_code)


def _dva(degrees: float, axis: str) -> int:
    """One axis of a position as a payload word: wl-preproc's `encode_dva`, refusing as theirs
    does, on the degrees, a position outside -327.68° to 327.67° (a NaN too, by the same compare),
    **never clamped**: a clamped target reports a position the task did not use. Their `round`, so
    a half-hundredth rounds to even as theirs."""
    if not -DVA_OFFSET / DVA_SCALE <= degrees <= (WORD_MASK - DVA_OFFSET) / DVA_SCALE:
        raise ValueError(
            f"target position {axis} = {degrees} deg is out of range for a payload word "
            f"({-DVA_OFFSET / DVA_SCALE:g} to {(WORD_MASK - DVA_OFFSET) / DVA_SCALE:g} deg); refused "
            f"rather than clamped"
        )
    return round(degrees * DVA_SCALE) + DVA_OFFSET


def words_for_target(role: int, x_deg: float, y_deg: float) -> list[int]:
    """`TARGET_POSITION`'s full word sequence: the escape, the role, x and y in degrees as their
    `encode_dva` frames them, and the checksum every escape carries.

    **Degrees per axis, as the rig places the point** (`task.position_of`; a `Polar` converted
    exactly by `geometry.polar_deg`): the frame wl-preproc fits gaze in, +x rightward, +y upward,
    straight ahead `(0, 0)`. Called between trials (`eyecodes.target_words`), so a position that
    cannot be framed raises before the trial's first frame, never in one."""
    if not 0 <= role <= WORD_MASK:
        raise ValueError(f"target role out of 16-bit range: {role}")
    payload = [role, _dva(x_deg, "x"), _dva(y_deg, "y")]
    return [TARGET_POSITION, *payload, _checksum(TARGET_POSITION, payload)]
