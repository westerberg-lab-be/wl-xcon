"""Every eye map of a session, what was done to it and why; and the maps earlier sessions left.

The eye-calibration block's design
(`docs/superpowers/specs/2026-12-12-eye-calibration-block-design.md`), sections 3, 4, 7, 8 and 12.

- **`EyeMaps` keeps the session's maps**: a new version where the map changes (a fit put in force, a
  shift), and one row of `eye_maps.jsonl` for that and for every decision about it. It writes no
  file: each row goes to the function it was given, as plain JSON values, a figure that is no number
  as null.
- **`past`** finds the map a session starts from, the last one the animal had in force on the same
  tracker, at the same speed, on the same optical setup and in the same setup; **`last`** the one a
  stopped session had.

**A record is read as if it were damaged.** A map put on the animal's gaze that is not the one it
was fitted to is worse than none, so a map is taken only where its row reads whole, and a shift only
where it follows the version it was made on. Whatever does not read is passed over with a sentence,
never an exception.

Pure logic between trials: no clock (each instant is handed in), no socket, no session.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping as Dict, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from wl_xcon import actor as actors
from wl_xcon.actor import Actor
from wl_xcon.calblock import EYES, Hold, Settings
from wl_xcon.calibration import (
    FEWEST_JUDGED, DotHold, EyeFit, EyeMap, Mapping, MappingLog, Model, quality, score_map,
)
from wl_xcon.eye import SourceFacts
from wl_xcon.eyes import EyeRule
from wl_xcon.record import XCON_DIRNAME, _local

#: The session's rows, in its `xcon` folder (the design's section 12).
EYE_MAPS = "eye_maps.jsonl"

#: What a source that does not say its speed or its optical setup is recorded as. It matches only
#: another that does not.
NOT_STATED = "not stated"

#: What a person may choose of a poor result (the design's section 7). `anyway` alone changes which
#: eyes the tasks use; the maps the others ask for are put in force as any map is.
CHOICES = ("repeat", "simpler", "last", "anyway")

#: **What a person may choose of a rerun's new map** (the design's section 9): put it in force, or
#: keep the old one. Neither is a choice of a poor result, so neither touches "start anyway": the
#: new map put in force is judged as any map is, and keeping the old one changes nothing.
RERUN_CHOICES = ("use_new", "keep_old")

_NO_MAP = "no map"
_NOT_JUDGED = "not judged"
_QUALITIES = ("good", "fair", "poor", _NOT_JUDGED, _NO_MAP)


@dataclass(frozen=True, slots=True)
class Standing:
    """**The map in force and what was said of it**, as `EyeMaps.standing` gives it, for
    `EyeMaps.put_back`: the map, its shift among it, each eye's quality and miss, whether a person
    said to start anyway, and whether it was carried from an earlier session."""

    mapping: Mapping
    quality: tuple[str, str]
    miss: tuple[float | None, float | None]
    anyway: bool
    carried: bool


class _Log(MappingLog):
    """A session's versions, gone on with from `first` rather than from no map."""

    def __init__(self, first: Mapping) -> None:
        super().__init__(first.targets)
        self._versions = [first]


class EyeMaps:
    """**A session's eye maps**, from no map at version 0.

    `write` is given each row. `targets` are the dots the block presents, which the map's file names
    (`GazeCalibration.targets`); where they are not given, the dots of the holds are."""

    def __init__(self, facts: SourceFacts, view: str, write: Callable[[dict], None],
                 targets: Sequence[tuple[float, float]] = ()) -> None:
        self.facts = facts
        self.view = view
        self.log = MappingLog(tuple(targets))
        self._write = write
        self._targets = tuple(targets)
        #: Each eye's map in force as it was called when it was put in force, and its miss.
        self._quality = [_NO_MAP, _NO_MAP]
        self._miss: list[float | None] = [None, None]
        #: Whether a person has said to start on this map though it is poor.
        self._anyway = False
        #: **Whether the map in force was carried from an earlier session** (`install`'s `carried`;
        #: the PI, 2026-12-13, "Use yesterday's map, warn"): the tasks use it, not judged today,
        #: until the block puts today's in force.
        self._carried = False
        #: **The version a stopped run left out** (`put_back`), while the map put back in its place
        #: is in force; `None` otherwise.
        self.left_out: int | None = None

    @classmethod
    def resumed(cls, directory: Path, facts: SourceFacts, view: str,
                write: Callable[[dict], None],
                targets: Sequence[tuple[float, float]] = ()) -> "EyeMaps":
        """**The maps of a session that stopped, gone on with**: the map its record in `directory`
        ends on, its net shift, what it was called and the choice made of it (`last`'s rules). No
        row is written, and the next version is one above the record's highest. Where its last map
        does not read, it goes on with none."""
        maps = cls(facts, view, write, targets)
        kept = _read(Path(directory) / EYE_MAPS)
        if kept.mapping is not None:
            maps._quality = list(kept.quality)
            maps._miss = list(kept.miss)
            maps._anyway = kept.anyway
            maps._carried = kept.carried
            maps.left_out = kept.left_out
            maps.log = _Log(kept.mapping)
        elif kept.highest:
            maps.log = _Log(Mapping(kept.highest, maps._targets, why="no map could be read back"))
        return maps

    @property
    def current(self) -> Mapping:
        """The map in force."""
        return self.log.current

    @property
    def carried(self) -> bool:
        """Whether the map in force was carried from an earlier session (`install`)."""
        return self._carried

    def net_shift(self, which: str) -> tuple[float, float]:
        """What eye `which` has been shifted by since its map was put in force, in degrees."""
        return self.current.offsets[_index(which)]

    def quality(self, which: str) -> str:
        """What eye `which`'s map was called as it was put in force: `"good"`, `"fair"`, `"poor"`,
        `"not judged"` or `"no map"`."""
        return self._quality[_index(which)]

    def rule(self, settings: Settings) -> EyeRule:
        """**Which eyes the tasks use** (the design's section 4): those whose map is good or fair,
        by the limits in `settings` as they stand now. With neither, none, unless the person chose
        to start anyway: then the better one alone. **A map carried from an earlier session**
        (`install`'s `carried`) is used though today has not judged it (the PI, 2026-12-13, "Use
        yesterday's map, warn"), each eye that has one.

        **Not for the block's own trials**, which run on whatever map there is, judged or not."""
        words = [word if word in (_NO_MAP, _NOT_JUDGED) else
                 quality(miss, FEWEST_JUDGED, settings.good_deg, settings.fair_deg)
                 for word, miss in zip(self._quality, self._miss)]
        use = [word in ("good", "fair") or (self._carried and word == _NOT_JUDGED)
               for word in words]
        if self._anyway and not any(use):
            mapped = [eye for eye in (0, 1) if words[eye] != _NO_MAP]
            if mapped:
                # A map that was judged before one that was not; then the smaller miss.
                use[min(mapped, key=lambda eye: (
                    words[eye] == _NOT_JUDGED, self._miss[eye] is None,
                    self._miss[eye] or 0.0))] = True
        return EyeRule(left=use[0], right=use[1], return_after_s=settings.return_after_s,
                       difference_over_s=settings.difference_over_s)

    # --- Changes -------------------------------------------------------------------------------

    def install(self, fits: tuple[EyeFit, EyeFit], why: str, by: Actor | None, at: float,
                trial: int, holds: tuple[Sequence[Hold], Sequence[Hold]], *,
                carried: bool = False) -> None:
        """**Puts the two eyes' maps in force**, as one version with no shift. `holds` are each
        eye's, used and refused, as `Chooser.holds` gives them. **`carried`**: the map an earlier
        session left, put in force as a session starts (`past`), which the tasks use unjudged until
        today's (`rule`); its row says so. Raises where neither eye has a map: the map in force then
        stands, and there is nothing to put in its place."""
        if all(fit.map is None for fit in fits):
            raise ValueError("there is no map to put in force: neither eye has one")
        was = self.current.version
        targets = self._targets or tuple(dict.fromkeys(hold.dot for one in holds for hold in one))
        self.log.install(at, targets, fits[0].map, fits[1].map, why)
        self._quality = [fit.quality for fit in fits]
        self._miss = [fit.miss_deg for fit in fits]
        self._anyway = False
        self._carried = carried
        self.left_out = None
        self._row("map", was, at, trial, by, why, {
            "targets": targets,
            "carried": carried,
            **{which: _fit_row(fit, one) for which, fit, one in zip(EYES, fits, holds)},
        })

    def shift(self, left: "tuple[float, float] | None", right: "tuple[float, float] | None",
              why: str, by: Actor | None, at: float, trial: int,
              fixations: tuple[Sequence, Sequence]) -> None:
        """**Moves each eye's map by this much**, in degrees, added to what it was shifted by
        before: where the dot was less where the map put gaze. `None`, and an eye with no map, is
        not moved. `fixations` are what each eye's was measured on. Raises where there is no map or
        a shift is no number."""
        was = self.current
        moved, net = [], []
        for eye_map, before, by_deg in zip((was.left, was.right), was.offsets, (left, right)):
            by_deg = (0.0, 0.0) if eye_map is None or by_deg is None else tuple(by_deg)
            total = (before[0] + by_deg[0], before[1] + by_deg[1])
            if not all(map(math.isfinite, total)):
                raise ValueError(f"a shift is two numbers of degrees, not {by_deg}")
            moved.append(by_deg)
            net.append(total)
        # `recenter` replaces the offset, so it is given the new total.
        self.log.recenter(at, net[0], net[1], why)
        self._row("shift", was.version, at, trial, by, why, {
            which: None if eye_map is None else
            {"offset": moved[eye], "net": net[eye], "fixations": fixations[eye]}
            for eye, (which, eye_map) in enumerate(zip(EYES, (was.left, was.right)))
        })

    def choose(self, choice: str, by: Actor | None, at: float, trial: int, scores: dict) -> None:
        """Records a person's choice about a poor result, one of `CHOICES`, or of a rerun's new map,
        one of `RERUN_CHOICES`, and the scores it was made on. `anyway` holds until another map is
        put in force (`rule`); **a rerun's choice leaves it as it was**, and its row changes no
        version: the new map, if used, is `install`'s."""
        if choice not in CHOICES + RERUN_CHOICES:
            raise ValueError(f"a choice is one of {', '.join(CHOICES + RERUN_CHOICES)}, "
                             f"not {choice!r}")
        if choice in CHOICES:
            self._anyway = choice == "anyway"
        self._row("choice", self.current.version, at, trial, by,
                  "a poor result" if choice in CHOICES else "a rerun's new map beside the old",
                  {"choice": choice, "scores": scores})

    def standing(self) -> Standing:
        """The map in force and what was said of it, to be put back (`put_back`)."""
        return Standing(self.current, (self._quality[0], self._quality[1]),
                        (self._miss[0], self._miss[1]), self._anyway, self._carried)

    def put_back(self, standing: Standing, why: str, by: Actor | None, at: float,
                 trial: int | None) -> None:
        """**Leaves the map in force out and puts `standing` back in its place** (the design's
        section 7: a run stopped while a poor result awaited a choice), as a new version, with the
        map, shift, qualities and choice it had; the version left out is `left_out` until another
        map is put in force. Its `unused` row holds the map put back whole, as a map's row does, so
        a resumed session reads it back (`resumed`). A map put back that maps no eye is no map."""
        was = self.current.version
        mapping = replace(standing.mapping, version=was + 1, why=why)
        self.log._versions.append(mapping)  # noqa: SLF001 -- `MappingLog` has no put-back of its own
        self._quality = list(standing.quality)
        self._miss = list(standing.miss)
        self._anyway = standing.anyway
        self._carried = standing.carried
        self.left_out = was
        self._row("unused", was, at, trial, by, why, {
            "left_out": was,
            "anyway": standing.anyway,
            "carried": standing.carried,
            "targets": mapping.targets,
            **{which: _standing_row(eye_map, offset, word, miss)
               for which, eye_map, offset, word, miss in zip(
                   EYES, (mapping.left, mapping.right), mapping.offsets, standing.quality,
                   standing.miss)},
        })

    def note(self, row: dict) -> None:
        """A row of another kind (`"switch"`, `"setting"`), about the map in force: what `row` says,
        with the keys every row has where it does not say them. It holds at least `row` and `at`."""
        version = self.current.version
        row = dict(row)
        by = row.pop("by", None)
        self._row(row.pop("row"), version, row.pop("at"), row.pop("trial_number", None), by,
                  row.pop("why", ""), row)

    def _row(self, kind: str, was: int, at: float, trial: int | None, by: Actor | None, why: str,
             detail: dict) -> None:
        facts = self.facts
        self._write(_plain({
            "row": kind,
            "version": self.current.version,
            "was": was,
            "at": at,
            "at_local": _local(at),
            "trial_number": trial,
            "by": actors.to_map_or_none(by),
            "why": why,
            "source": facts.name,
            "speed_hz": _stated(facts.speed_hz),
            "optical_setup": _stated(facts.optical_setup),
            "view": self.view,
            **detail,
        }))


def _index(which: str) -> int:
    if which not in EYES:
        raise ValueError(f"{which!r} is not an eye; expected 'left' or 'right'")
    return EYES.index(which)


def _stated(value: object) -> object:
    return NOT_STATED if value is None else value


def _plain(value: object) -> object:
    """`value` as JSON has it: a pair a list, and **a number that is none null**, since `NaN` is no
    JSON and a reader would refuse the whole line."""
    if isinstance(value, Dict):
        return {key: _plain(one) for key, one in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(one) for one in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _standing_row(eye_map: EyeMap | None, offset: tuple[float, float], word: str,
                  miss: float | None) -> dict:
    """One eye of a map put back (`EyeMaps.put_back`), as a map's row has it, with no holds: they
    are in the row that first put it in force."""
    return {
        "kind": None if eye_map is None else eye_map.model.value,
        "x": None if eye_map is None else eye_map.x,
        "y": None if eye_map is None else eye_map.y,
        "offset": offset,
        "quality": word,
        "miss_deg": {} if eye_map is None else {eye_map.model.value: miss},
        "holds": [],
        "conditioning": None if eye_map is None else eye_map.conditioning,
        "rms_residual_deg": None if eye_map is None else eye_map.rms_residual_deg,
        "n_points": None if eye_map is None else eye_map.n_points,
    }


def _fit_row(fit: EyeFit, holds: Sequence[Hold]) -> dict:
    """One eye of a map's row: its map, how good it is, and every hold. **One eye's `kind` is null
    where it has no map.** The last three figures of the map are what rebuilds it."""
    eye_map = fit.map
    rows = []
    good = 0
    for hold in holds:
        why = hold.why
        if hold.good:
            # `dropped` counts among the holds the fit was given, the good ones.
            why = "left out of the fit" if good in fit.dropped else why
            good += 1
        rows.append({"dot": hold.dot, "raw": hold.raw, "good": hold.good, "why": why,
                     "by_hand": hold.by_hand, "trial_number": hold.trial_number})
    return {
        "kind": None if eye_map is None else eye_map.model.value,
        "x": None if eye_map is None else eye_map.x,
        "y": None if eye_map is None else eye_map.y,
        "offset": (0.0, 0.0),
        "quality": fit.quality,
        "miss_deg": {
            Model.AFFINE.value: None if fit.affine is None else fit.affine.miss_deg,
            Model.SECOND_ORDER.value: None if fit.second is None else fit.second.miss_deg,
        },
        "holds": rows,
        "conditioning": None if eye_map is None else eye_map.conditioning,
        "rms_residual_deg": None if eye_map is None else eye_map.rms_residual_deg,
        "n_points": None if eye_map is None else eye_map.n_points,
    }


def scored(mapping: Mapping, holds: tuple[Sequence[Hold], Sequence[Hold]],
           settings: Settings) -> tuple[EyeFit, EyeFit]:
    """**A map fitted earlier, with its shift, judged on these holds**, in the form `install` takes:
    last session's on today's dots (the design's section 7, choice 3), the old map beside a rerun's
    new one (section 9), and, on no holds, the map a session starts from, not judged.

    The fits' maps are `mapping`'s without its shift, which is for `EyeMaps.shift`."""
    fits = []
    for eye_map, offset, one in zip((mapping.left, mapping.right), mapping.offsets, holds):
        if eye_map is None:
            fits.append(EyeFit(None, _NO_MAP, None, None, "only one possible", (), ()))
            continue
        score = score_map(eye_map, offset,
                          [DotHold(hold.dot, hold.raw) for hold in one if hold.good])
        if not score.per_dot:
            score = None
        curved = eye_map.model is Model.SECOND_ORDER
        fits.append(EyeFit(
            eye_map,
            quality(None if score is None else score.miss_deg,
                    0 if score is None else len(score.per_dot),
                    settings.good_deg, settings.fair_deg),
            None if curved else score, score if curved else None, "only one possible", (), ()))
    return fits[0], fits[1]


# ---------------------------------------------------------------------------
# Reading a record back
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Kept:
    """What a session's rows leave."""

    #: The map in force at their end, its shift apart; `None` where there was none, or where it
    #: cannot be known.
    mapping: Mapping | None = None
    #: The highest version any readable row names.
    highest: int = 0
    quality: tuple[str, str] = (_NO_MAP, _NO_MAP)
    miss: tuple[float | None, float | None] = (None, None)
    anyway: bool = False
    #: Whether the map was carried from an earlier session (`EyeMaps.install`'s `carried`).
    carried: bool = False
    #: The version a stopped run left out, while the map put back in its place is in force.
    left_out: int | None = None
    #: What the map was made on, as its row says: source, speed, optical setup and view.
    facts: tuple = ()
    #: The first thing that did not read since the last whole map, or `""`.
    damage: str = ""


class _Damage(Exception):
    """A row that is not what `EyeMaps` writes; its message says how."""


def _read(path: Path) -> _Kept:
    """**What the rows at `path` leave, never raising.** A map's row stands alone, so damage before
    it is no matter. After it, the map in force is known only while each row follows the version
    before: a shift of a map that does not read is never put on the map before it."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return _Kept()
    except OSError as error:
        return _Kept(damage=f"{path.name} cannot be read ({type(error).__name__})")
    kept = _Kept()
    unread = 0
    # Split at the row's own end alone: `splitlines` would also cut inside a name.
    for number, line in enumerate(text.split("\n"), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise _Damage("is no row")
        except (ValueError, RecursionError, _Damage):
            unread += 1
            kept = replace(kept, damage=kept.damage or f"row {number} does not read")
            continue
        try:
            kept = _after(kept, row)
            unread = 0
        except _Damage as damage:
            unread = 0
            version = row.get("version")
            kept = _Kept(highest=max(kept.highest, version if _whole(version) else 0),
                         damage=kept.damage or f"row {number} {damage}")
    # The last row may be half written, which no trial cites; a second one unread may be a version.
    return kept if unread < 2 else replace(kept, mapping=None)


def _after(kept: _Kept, row: dict) -> _Kept:
    """What is left after one more row, or `_Damage` where it cannot be known."""
    version = row.get("version")
    if not _whole(version):
        raise _Damage("has no version")
    kind = row.get("row")
    if kind == "map":
        return replace(_map_of(row, max(version, kept.highest)),
                       carried=row.get("carried") is True)
    if kind == "unused" and "left_out" in row:
        return _put_back_of(row, max(version, kept.highest), kept)
    known = kept.mapping.version if kept.mapping is not None else 0
    highest = max(version, kept.highest)
    if kind == "shift":
        if kept.mapping is None or row.get("was") != known:
            raise _Damage(f"shifts version {row.get('was')!r}, which does not read")
        offsets = []
        for which, eye_map in zip(EYES, (kept.mapping.left, kept.mapping.right)):
            eye = row.get(which)
            if eye_map is None:
                offsets.append((0.0, 0.0))
            elif isinstance(eye, dict):
                offsets.append(_numbers(eye.get("net"), 2, f"the {which} eye's shift"))
            else:
                raise _Damage(f"has no shift of the {which} eye")
        why = row.get("why")
        mapping = replace(kept.mapping, version=version, offsets=tuple(offsets),
                          why=why if isinstance(why, str) else "")
        _folded(mapping)
        return replace(kept, mapping=mapping, highest=highest)
    if version != known:
        raise _Damage(f"names version {version}, which does not read")
    if kind == "choice":
        # A rerun's choice (`RERUN_CHOICES`) leaves "start anyway" as it was.
        chosen = row.get("choice")
        return replace(kept, anyway=chosen == "anyway" if chosen in CHOICES else kept.anyway,
                       highest=highest)
    return replace(kept, highest=highest)


def _put_back_of(row: dict, highest: int, kept: _Kept) -> _Kept:
    """**A map put back in force** (`EyeMaps.put_back`): the map it holds, whole, or no map, where
    it maps no eye; it follows the version it left out, as a shift follows its map."""
    known = kept.mapping.version if kept.mapping is not None else 0
    if row.get("was") != known or row.get("left_out") != known:
        raise _Damage(f"leaves out version {row.get('left_out')!r}, which does not read")
    if all(isinstance(row.get(which), dict) and row[which].get("kind") is None
           for which in EYES):
        if not all(key in row for key in ("source", "speed_hz", "optical_setup", "view")):
            raise _Damage("has no source")
        targets = row.get("targets")
        if not isinstance(targets, list):
            raise _Damage("has no targets")
        why = row.get("why")
        mapping = Mapping(row["version"], tuple(_numbers(dot, 2, "a target") for dot in targets),
                          why=why if isinstance(why, str) else "")
        return _Kept(mapping, highest, left_out=known,
                     facts=tuple(row[key] for key in ("source", "speed_hz", "optical_setup",
                                                      "view")))
    put = _map_of(row, highest)
    return replace(put, anyway=row.get("anyway") is True, carried=row.get("carried") is True,
                   left_out=known)


def _map_of(row: dict, highest: int) -> _Kept:
    """A map's row, whole."""
    facts = []
    for key in ("source", "speed_hz", "optical_setup", "view"):
        if key not in row:
            raise _Damage(f"has no {key}")
        facts.append(row[key])
    targets = row.get("targets")
    if not isinstance(targets, list):
        raise _Damage("has no targets")
    maps, offsets, words, misses = [], [], [], []
    for which in EYES:
        eye = row.get(which)
        if not isinstance(eye, dict) or "kind" not in eye:
            raise _Damage(f"has no {which} eye")
        eye_map = None if eye["kind"] is None else _eye_map(eye, which)
        miss = eye.get("miss_deg")
        word = eye.get("quality")
        maps.append(eye_map)
        offsets.append((0.0, 0.0) if eye_map is None
                       else _numbers(eye.get("offset"), 2, f"the {which} eye's offset"))
        words.append(_NO_MAP if eye_map is None
                     else word if word in _QUALITIES[:-1] else _NOT_JUDGED)
        miss = miss.get(eye["kind"]) if eye_map is not None and isinstance(miss, dict) else None
        misses.append(float(miss) if _is_number(miss) else None)
    if maps == [None, None]:
        raise _Damage("maps neither eye")
    why = row.get("why")
    mapping = Mapping(row["version"],
                      tuple(_numbers(dot, 2, "a target") for dot in targets), maps[0], maps[1],
                      tuple(offsets), why if isinstance(why, str) else "")
    _folded(mapping)
    return _Kept(mapping, highest, tuple(words), tuple(misses), facts=tuple(facts))


def _eye_map(eye: dict, which: str) -> EyeMap:
    """An eye's map from its part of a row."""
    kind = eye["kind"]
    if kind not in [model.value for model in Model]:
        raise _Damage(f"has a {which} map of no known kind")
    model = Model(kind)
    terms = 6 if model is Model.SECOND_ORDER else 3
    x, y = (_numbers(eye.get(axis), terms, f"the {which} map's {axis}") for axis in ("x", "y"))
    figures = _numbers([eye.get("conditioning"), eye.get("rms_residual_deg")], 2,
                       f"the {which} map's fit")
    points = eye.get("n_points")
    if not _whole(points):
        raise _Damage(f"has no count of the {which} map's dots")
    return EyeMap(model, x, y, *figures, points)


def _folded(mapping: Mapping) -> Mapping:
    """`mapping` with its shift in its maps' first coefficients, as the map's file has it
    (`Mapping.as_calibration`), and none beside them."""
    folded = mapping.as_calibration()
    for eye_map in (folded.left, folded.right):
        if eye_map is not None and not (math.isfinite(eye_map.x[0])
                                        and math.isfinite(eye_map.y[0])):
            raise _Damage("shifts a map past any number")
    return replace(mapping, left=folded.left, right=folded.right,
                   offsets=((0.0, 0.0), (0.0, 0.0)))


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_number(value: object) -> bool:
    """Whether `value` is a number a float holds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _numbers(value: object, count: int, what: str) -> tuple[float, ...]:
    """`value` as `count` numbers, or `_Damage` naming `what`."""
    if not isinstance(value, list) or len(value) != count or not all(map(_is_number, value)):
        raise _Damage(f"has no {count} numbers for {what}")
    return tuple(float(one) for one in value)


def last(directory: Path) -> tuple[Mapping | None, int]:
    """**The map in force at the end of the record in `directory`**, a session's `xcon` folder, its
    shift apart, and the highest version the record names. No map where there was none, or where it
    cannot be told which it was. Half a last row is passed over: a process died writing it, before
    any trial ran on it."""
    kept = _read(Path(directory) / EYE_MAPS)
    return kept.mapping, kept.highest


def past(root: Path, subject: str, other_than: str, view: str,
         facts: SourceFacts) -> tuple[Mapping | None, str]:
    """**The map an animal's session starts from** (the design's section 3): the last in force in
    its newest session under `root` but `other_than`, whose tracker, speed, optical setup and setup
    (`view`) are these, its shift folded in, and that session's number. Or `None`, and a sentence
    saying why there is none.

    A newer session's map that does not fit, or does not read, is passed over for an older one, and
    the map's `why` names it. **Any damage since the session's last whole map passes the session
    over**, half a last row too: yesterday's map is a convenience, and today's dots make another."""
    try:
        folders = sorted((path for path in Path(root).iterdir()
                          if path.is_dir() and path.name != other_than),
                         key=lambda path: path.name, reverse=True)
    except OSError:
        folders = []
    now = (facts.name, _stated(facts.speed_hz), _stated(facts.optical_setup), view)
    passed = []
    for folder in folders:
        directory = folder / XCON_DIRNAME
        try:
            config = json.loads((directory / "config.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            # Whose session it was cannot be told.
            continue
        if not isinstance(config, dict) or config.get("subject") != subject:
            continue
        kept = _read(directory / EYE_MAPS)
        if kept.damage:
            passed.append(f"session {folder.name}'s record is damaged ({kept.damage})")
        elif kept.mapping is not None and kept.mapping.left is None and kept.mapping.right is None:
            # A session that ended with its block's map left out and no map put back.
            passed.append(f"session {folder.name} ended with no map in force")
        elif kept.mapping is not None:
            unlike = _unlike(kept.facts, now)
            if not unlike:
                why = f"the last map of session {folder.name}"
                if passed:
                    why += f"; passed over: {_listed(passed)}"
                return replace(_folded(kept.mapping), why=why), folder.name
            passed.append(f"session {folder.name}'s map is from {unlike}")
    if not passed:
        return None, f"No earlier session of {subject} left an eye map."
    return None, f"No earlier eye map of {subject} can be used: {_listed(passed)}."


def _unlike(was: tuple, now: tuple) -> str:
    """How what a map was made on differs from what runs now, or `""`."""
    return " and ".join(
        f"{what} {before!r}, where this one has {after!r}"
        for what, before, after in zip(
            ("the tracker", "the tracker speed (images a second)", "the optical setup",
             "the setup"), was, now)
        if before != after)


def _listed(reasons: list[str]) -> str:
    """The newest three, and how many more: an animal may have hundreds of sessions."""
    more = len(reasons) - 3
    return "; ".join(reasons[:3]) + (f"; and {more} older" if more > 0 else "")
