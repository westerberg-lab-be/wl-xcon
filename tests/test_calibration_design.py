"""The design tool that chose each setup's reach, held to the records it wrote.

`tools/calibration_design.py` is outside the mutation gate -- no gate mode reaches
`tools/` -- so these tests are what a hand sweep of it reads. They pin what is
deterministic: each setup's inputs, the region a run scores, the constellation section
7 lays out (against the committed record, digit for digit), and that a run prints every
section for its setup. **The Monte-Carlo tables are not compared here**: they are
reproduced by rerunning the script, which the records say how to do, and a byte-for-byte
test of them would hold CI to another machine's floating point.

The tool imports `wl-preproc`'s own conditioning metric, so without that checkout these
skip, and under `WLX_REQUIRE_PREPROC=1` they fail, as `test_calibration.py`'s do.
"""

from __future__ import annotations

import importlib.util
import math
import os
import sys
from pathlib import Path

import numpy as np
import pytest

from wl_xcon.calibration import DIRECT_REGION_DEG, REACH
from wl_xcon.geometry import separation_deg

ROOT = Path(__file__).resolve().parents[1]
RECORDS = ROOT / "docs" / "measurements" / "dev-machine"

_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"
try:
    import wl_xsavefile.eye.calibration  # noqa: F401 -- the tool measures with theirs
except ImportError as exc:  # pragma: no cover - exercised by the CI job
    if _REQUIRED:
        raise AssertionError(
            f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable ({exc}). The "
            f"design tool measures with their conditioning metric, so without it these "
            f"tests would report a tool nobody ran"
        ) from exc
    _AVAILABLE = False
else:
    _AVAILABLE = True

pytestmark = pytest.mark.skipif(
    not _AVAILABLE, reason="wl-preproc checkout not beside this repo; the tool cannot run"
)


def _tool():
    """A fresh copy of the tool for each test: `use` rebinds its module globals, and
    no test may inherit another's setup."""
    spec = importlib.util.spec_from_file_location(
        "calibration_design", ROOT / "tools" / "calibration_design.py"
    )
    module = importlib.util.module_from_spec(spec)
    # `dataclass` looks its module up here to read the tool's annotations.
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        del sys.modules[spec.name]
    return module


def _loss_tool(repeats: int = 40):
    """The tool pointed at the P4-loss setup, with few repeats: what these tests read does
    not depend on how many there are."""
    tool = _tool()
    tool.use("direct-p4-loss")
    tool.P4_REPEATS = repeats
    return tool


def _section_7(text: str) -> str:
    return text[text.index("## 7."):].strip()


def test_the_default_setup_is_the_one_the_2026_09_05_record_was_measured_on():
    tool = _tool()
    setup = tool.use("2026-09-05")

    assert setup.record == "2026-09-05-calibration-constellation.md"
    assert (tool.HALF_H, tool.HALF_V) == (
        tool.GEOMETRY.half_field_h_deg,
        tool.GEOMETRY.half_field_v_deg,
    )
    assert tool.FIELD == (tool.HALF_H, tool.HALF_V)
    assert (tool.MAX_TESTED_DEG, tool.SHOWN_REACH) == (16.0, 0.75)


def test_direct_view_is_scored_over_its_whole_disc_and_scaled_to_its_region():
    """The detection tasks' ±16° is wider than the ±15° region, so the disc must not
    be clipped to the region: it lies inside the field, and a window can land there."""
    tool = _tool()
    setup = tool.use("direct")

    assert setup.record == "2026-09-28-calibration-constellation-direct.md"
    assert (tool.HALF_H, tool.HALF_V) == (DIRECT_REGION_DEG, DIRECT_REGION_DEG)
    assert tool.FIELD is None
    assert tool.SHOWN_REACH == REACH["direct"]
    points = tool.tested_region()
    assert max(math.hypot(x, y) for x, y in points) == pytest.approx(16.0)
    assert max(abs(x) for x, _ in points) > DIRECT_REGION_DEG


def test_the_stereoscope_is_scaled_to_its_mask_and_scored_inside_it():
    tool = _tool()
    setup = tool.use("stereoscope")

    assert setup.record == "2026-09-28-calibration-constellation-stereoscope.md"
    assert (tool.HALF_H, tool.HALF_V) == (12.0, 12.0)
    assert tool.FIELD == (12.0, 12.0)
    assert tool.SHOWN_REACH == REACH["stereoscope"]
    points = tool.tested_region()
    assert max(math.hypot(x, y) for x, y in points) == pytest.approx(12.0)
    assert all(abs(x) <= 12.0 and abs(y) <= 12.0 for x, y in points)


@pytest.mark.parametrize("name", ["2026-09-05", "direct", "stereoscope"])
def test_each_records_constellation_is_what_the_tool_lays_out_now(name, capsys):
    """Section 7 is arithmetic, not simulation, so it is compared with the committed
    record digit for digit: a change to a region, a reach or the mask that leaves a
    record describing a constellation the code no longer presents fails here."""
    tool = _tool()
    setup = tool.use(name)
    tool.section_recommended()

    record = (RECORDS / setup.record).read_text()
    assert capsys.readouterr().out.strip() == _section_7(record)


@pytest.mark.parametrize(
    ("argv", "extent", "reach"),
    [
        ([], "Per-eye field: +/-17.01 deg horizontal, +/-18.99 deg vertical.", "75%"),
        (
            ["--setup", "direct"],
            "Calibration region, direct view: +/-15.00 deg horizontal, +/-15.00 deg vertical.",
            "85%",
        ),
        (
            ["--setup", "stereoscope"],
            "Calibration region, stereoscope (the mask): +/-12.00 deg horizontal, "
            "+/-12.00 deg vertical.",
            "100%",
        ),
    ],
)
def test_a_run_prints_every_section_for_its_setup(argv, extent, reach, capsys):
    tool = _tool()
    tool.main(argv)
    out = capsys.readouterr().out

    for section in range(1, 8):
        assert f"\n## {section}. " in out, f"section {section} is missing"
    assert extent in out
    assert out.count(f"| 3x3 @{reach} + 4 intermediates |") == 2
    assert out.count(f"| 3x3 @{reach} (9) |") == 2
    assert f"| 5x5 @{reach} (25) |" in out


# ---------------------------------------------------------------------------
# `--setup direct-p4-loss`: the dots added inside 10 deg.
# ---------------------------------------------------------------------------


def test_the_p4_loss_setup_is_direct_view_with_its_own_record():
    tool = _tool()
    direct, loss = tool.SETUPS["direct"], tool.use("direct-p4-loss")

    assert loss.record == "2026-12-12-calibration-constellation-p4-loss.md"
    assert (loss.half, loss.field, loss.max_tested_deg, loss.reach) == (
        direct.half, direct.field, direct.max_tested_deg, direct.reach)
    assert [name for name, setup in tool.SETUPS.items() if setup.p4_loss] == ["direct-p4-loss"]


def test_the_p4_loss_records_layout_and_conditioning_are_what_the_tool_lays_out_now(capsys):
    """Sections 1 and 10 are arithmetic, so they are compared digit for digit."""
    tool = _loss_tool()
    record = (RECORDS / tool.SETUPS["direct-p4-loss"].record).read_text()

    tool.loss_designs(tool.p4_designs())
    assert capsys.readouterr().out.strip() == record[
        record.index("## 1. The designs"):record.index("## 2. With P4")].strip()
    tool.loss_recommended()
    assert capsys.readouterr().out.strip() == record[record.index("## 10."):].strip()


def test_every_compared_design_with_dots_added_keeps_todays_thirteen():
    tool = _loss_tool()
    today = tool.augmented()

    for name, dots in tool.p4_designs().items():
        if not name.startswith("13 + "):
            continue
        added = dots[len(today):]
        assert np.array_equal(dots[: len(today)], today), name
        assert len(added) == int(name[5]), name
        assert np.hypot(added[:, 0], added[:, 1]).max() < tool.INSIDE_DEG, name


def test_a_dot_past_the_limit_is_not_usable_and_no_loss_keeps_every_dot():
    tool = _loss_tool()
    rng = np.random.default_rng(1)
    dots, optics = tool.augmented(), tool.OPTICS["moderate"]

    kept = tool.p4_runs(dots, optics, None, rng)
    assert (kept.usable == 13).all() and kept.second.all()
    assert np.isfinite(kept.p95_in).all() and np.isfinite(kept.p95_out).all()

    # The center and the intermediates at 7.66 deg are inside 9.25; the edges at 10.84 are not.
    sharp = tool.p4_runs(dots, optics, 9.25, rng, scatter=0.0, noise=0.01)
    assert (sharp.usable == 5).all()
    assert not sharp.second.any() and sharp.affine.all()
    assert np.isfinite(sharp.p95_in).all(), "five dots still give an affine map"

    lost = tool.p4_runs(dots, optics, 1.0, rng, scatter=0.0, noise=0.01)
    assert (lost.usable == 1).all()
    assert not lost.affine.any() and np.isnan(lost.p95_in).all()


def test_a_dot_counts_by_how_many_of_its_holds_kept_p4():
    """On a dot at the limit about half the holds are read, so asking for all five of them
    loses dots that asking for one keeps."""
    tool = _loss_tool(repeats=200)
    dots, optics = tool.axis_dots(10.0), tool.OPTICS["moderate"]

    one, three, five = (
        tool.p4_runs(dots, optics, 10.0, np.random.default_rng(2), min_tracked=k).usable.mean()
        for k in (1, 3, 5))
    assert one > 3.5 > three > 1.0 > five


def test_a_skipped_dot_is_never_usable():
    tool = _loss_tool()
    dots = tool.p4_designs()[tool.P4_CHOICE]

    for skip in (0, 1, 5):
        run = tool.p4_runs(dots, tool.OPTICS["moderate"], None, np.random.default_rng(3), skip=skip)
        assert (run.usable == len(dots) - skip).all()


def test_the_stacked_fit_is_the_single_fit_on_the_usable_dots():
    tool = _loss_tool()
    rng = np.random.default_rng(4)
    dots = tool.p4_designs()[tool.P4_CHOICE]
    raw = np.stack([tool.observe(dots, tool.OPTICS["moderate"], 5, rng) for _ in range(3)])
    usable = np.ones((3, len(dots)), dtype=bool)
    usable[1, 1:6] = False
    usable[2, 9:] = False

    for model in tool.CalibrationModel:
        stacked = tool.fit_many(raw, usable, dots, model)
        for k in range(3):
            alone = tool.fit(raw[k][usable[k]], dots[usable[k]], model)
            assert tool.predict(raw[k], stacked[k], model) == pytest.approx(
                tool.predict(raw[k], alone, model), abs=1e-6)


def test_the_map_scored_is_the_best_rung_the_session_reaches():
    """With no noise the second order fits the optics better than the affine, so which map was
    scored shows in the error."""
    tool = _loss_tool()
    dots, optics = tool.augmented(), tool.OPTICS["strong obliquity"]
    both, affine = (
        tool.p4_runs(dots, optics, None, np.random.default_rng(5), noise=0.001, ladder=ladder)
        for ladder in (tool.LADDER, tool.LADDER[1:]))

    assert both.p95_in.max() < affine.p95_in.min()
    assert both.p95_out.max() < affine.p95_out.min()


def test_errors_inside_and_beyond_ten_degrees_are_scored_apart():
    tool = _loss_tool()
    run = tool.p4_runs(tool.augmented(), tool.OPTICS["moderate"], 10.0, np.random.default_rng(6))

    assert run.p95_out.mean() > 1.5 * run.p95_in.mean()
    assert (run.rms_in < run.p95_in).all() and (run.rms_out < run.p95_out).all()


def test_a_p4_loss_run_prints_every_section_and_none_of_the_others(monkeypatch, capsys):
    tool = _tool()
    monkeypatch.setattr(tool, "P4_REPEATS", 4)
    tool.main(["--setup", "direct-p4-loss"])
    out = capsys.readouterr().out

    sections = [line for line in out.splitlines() if line.startswith("## ")]
    assert [line.split(".")[0] for line in sections] == [f"## {k}" for k in range(1, 11)]
    assert "What the reported residual hides" not in out
    for name in tool.p4_designs():
        assert out.count(f"| {name} |") >= 7, name


# ---------------------------------------------------------------------------
# `--setup direct-map-choice`: the map chosen by the dots left out.
# ---------------------------------------------------------------------------


def _choice_tool(repeats: int | None = None):
    tool = _tool()
    tool.use("direct-map-choice")
    if repeats is not None:
        tool.CHOICE_REPEATS = repeats
    return tool


def _table(text: str, head: str) -> list[list[str]]:
    """The rows under the first table whose header begins with `head`."""
    lines = text[text.index(head):].splitlines()[2:]
    rows = []
    for line in lines:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows


def test_the_map_choice_setup_presents_what_the_session_does():
    tool = _choice_tool()
    direct, choice = tool.SETUPS["direct"], tool.SETUPS["direct-map-choice"]

    assert choice.record == "2026-12-12-calibration-map-choice.md"
    assert (choice.half, choice.field, choice.max_tested_deg) == (
        direct.half, direct.field, direct.max_tested_deg)
    assert [name for name, setup in tool.SETUPS.items() if setup.map_choice] == [
        "direct-map-choice"]
    dots = tool.presented()
    assert len(dots) == 19
    # The layout the P4-loss record recommends, its pair at 2.709 rounded to the 2.71 approved.
    recommended = np.vstack([tool.augmented(), tool.p4_added()])
    apart = np.hypot(*(recommended[:, None] - np.array(dots)[None]).transpose(2, 0, 1))
    assert (apart.min(axis=1) < 2e-3).all() and len(set(apart.argmin(axis=1))) == 19


def test_the_tools_true_angle_is_the_rigs():
    tool = _choice_tool()
    rng = np.random.default_rng(1)
    a, b = rng.uniform(-20, 20, (2, 50, 2))

    assert tool.true_angle(a, b) == pytest.approx(
        [separation_deg(*p, *q) for p, q in zip(a, b)], abs=1e-9)


def test_a_dot_is_worked_until_its_holds_are_good_or_it_is_set_aside():
    """The block's rules (its design's §2): the holds asked for at every dot P4 is seen at, none at
    a dot past reach, and gaze, not the dot, decides which a hold is."""
    tool = _choice_tool()
    optics = tool.OPTICS["moderate"]

    def worked(limit, holds, scatter=0.0, spread=0.0):
        taken = tool.taken(optics, limit, scatter, holds, np.random.default_rng(3),
                           limit_scatter=spread)
        return [sum(hold.dot == dot for hold in taken) for dot in tool.presented()], taken

    counts, taken = worked(None, 2)
    assert counts == [2] * 19
    assert all(hold.raw == pytest.approx(tuple(tool.forward(np.array([hold.dot]), **optics)[0]))
               for hold in taken)
    counts, _ = worked(10.0, 5)
    assert counts == [5 if separation_deg(0.0, 0.0, *dot) <= 10.0 else 0
                      for dot in tool.presented()]
    # A limit that moves by a degree from hold to hold reads a dot at 10.8° on some sessions.
    read = [worked(10.0, 5, spread=1.0)[0][1]]
    read += [sum(hold.dot == tool.presented()[1] for hold in tool.taken(
        optics, 10.0, 0.35, 5, np.random.default_rng(seed))) for seed in range(40)]
    assert min(read) == 0 and max(read) > 0


def test_the_map_choice_record_is_what_the_tool_prints_now(capsys):
    """Section 1 has no chance in it, so it is compared digit for digit. One cell of section 3 is
    simulated again, from its own seed, and met to 0.002°: the machines' floating point differs far
    below that, and a fit that chooses otherwise does not."""
    tool = _choice_tool()
    record = (RECORDS / tool.SETUPS["direct-map-choice"].record).read_text()

    tool.choice_exact()
    assert capsys.readouterr().out.strip() == record[
        record.index("## 1. "):record.index("## 2. ")].strip()

    assert "%d simulated calibrations" % tool.CHOICE_REPEATS in record
    rows = _table(record, "| scatter | holds | near-axial |")
    row = next(row for row in rows if row[:2] == ["0.35°", "1"])
    cell = tool.choice_cell("moderate", 10.0, 0.35, 1)
    assert [float(value) for value in row[2 + list(tool.OPTICS).index("moderate")].split(" / ")] \
        == pytest.approx([cell[name].mean() for name in ("affine", "second", "chosen")], abs=2e-3)


def test_a_map_choice_run_prints_every_section_and_every_case(monkeypatch, capsys):
    tool = _tool()
    monkeypatch.setattr(tool, "CHOICE_REPEATS", 2)
    tool.main(["--setup", "direct-map-choice"])
    out = capsys.readouterr().out

    sections = [line for line in out.splitlines() if line.startswith("## ")]
    assert [line.split(".")[0] for line in sections] == [f"## {k}" for k in range(1, 6)]
    cases = {(limit, scatter, holds) for limit in ("8°", "10°", "12°", "no loss")
             for scatter in ("0.10°", "0.20°", "0.35°", "0.50°") for holds in ("1", "2", "5")}
    for head in ("| P4 lost past | scatter | holds | straight",
                 "| P4 lost past | scatter | holds | the score"):
        assert {tuple(row[:3]) for row in _table(out, head)} == cases
    assert "nan" not in out
