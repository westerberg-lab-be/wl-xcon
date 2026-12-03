"""What crosses to the display, and the display's reader of it (build E's Task 2).

`wl_xcon/display.py` writes the layout message (the setup and the screen's layout) and each frame's
live numbers; `display/scene/` (`wlx_scene`) reads them, and the test peer `wlx-peer decode` prints
what it read as canonical JSON, for these tests to hold to `screen.to_wire` field for field. The tests
marked `display` need the built `display/` binaries and Linux on x86-64 (`tests/conftest.py`); the
rest run everywhere.
"""

from __future__ import annotations

import dataclasses
import json
import math
import struct
import subprocess
from array import array
from dataclasses import replace

import msgpack
import pytest

from _rig import DIRECT, RIG, STEREOSCOPE
from wl_xcon import display, look, screen, shm, viewport
from wl_xcon.geometry import Patch
from wl_xcon.photometry import SRGB, Gray, Michelson, Transfer, Weber, to_xyz
from wl_xcon.task import Disc, Gabor, Stimulus, Trial

display_mark = pytest.mark.display

#: The blocks a resolved screen is drawn from (`test_screen`'s list): `look`'s `Flat`, `SineGrating`
#: and `Outline` are a task's, before `screen.resolve` binds them, and never an item's.
DRAWN = ("Circle", "Ellipse", "Rect", "Cross", "RegularPolygon", "Vertices", "Ring", "Path",
         "WholeScreen", "ResolvedFlat", "ResolvedGrating", "Hard", "RaisedCosine", "GaussianEdge",
         "ResolvedOutline", "Item", "Screen")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _setup(geometry=STEREOSCOPE, calibration=SRGB) -> display.Setup:
    return display.Setup(viewports=viewport.viewports(RIG, geometry), calibration=calibration,
                         task_patch=RIG.task_patch, flip_patch=RIG.flip_patch, pixels=RIG.pixels)


def _every_kind() -> screen.Screen:
    """Every block a resolved screen is made of (`DRAWN`): each shape, a flat light absolute and as a
    contrast, a grating about a mean and about what is behind it, a lightless grating (a scotoma's),
    each edge, an outline and none, a window, one eye's stimulus and a disparity, through the
    stereoscope so each eye's direction differs; a whole number where a task wrote one."""
    shapes = (
        look.Circle(size=2), look.Ellipse(width=2.0, height=1.0), look.Rect(width=1.0, height=2.0),
        look.Cross(size=0.5, thickness=0.1), look.RegularPolygon(sides=5, size=1.0),
        look.Vertices(points=((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))), look.Ring(inner=1.0, outer=2.0),
        look.Path(points=((0.0, 0.0), (1.0, 1.0), (2.0, 0.0)), width=0.1), look.WholeScreen(),
    )
    fills = (
        look.Flat(color=Gray(40.0)), look.Flat(contrast=Weber(0.5)),
        look.SineGrating(sf=2.0, phase=30.0, tf=1.0, contrast=Michelson(0.5), mean=Gray(20.0)),
        look.SineGrating(sf=3.0, contrast=Michelson(0.25)),
    )
    edges = (look.Hard(), look.RaisedCosine(width=0.1), look.GaussianEdge(sigma=0.5))
    visible = {}
    for i, shape in enumerate(shapes):
        fill, edge = fills[i % len(fills)], edges[i % len(edges)]
        if isinstance(edge, look.GaussianEdge) and isinstance(fill, look.Flat):
            edge = look.GaussianEdge(sigma=0.5, applies="opacity")
        visible[f"s{i}"] = Stimulus(
            f"s{i}", at=(float(i) - 4.0, 1.0),
            looks=look.Look(shape=shape, fill=fill, edge=edge, orientation=15.0 * i,
                            outline=look.Outline(width=0.05, color=Gray(60.0)) if i % 2 else None),
            layer=i % 3, disparity=0.1 * (i % 2), eye=("both", "left", "right")[i % 3],
            opacity=0.5 + 0.05 * i,
        )
    visible["hole"] = Stimulus("hole", at=(0.0, -3.0), looks=Disc(size=2.0), combine="window")
    visible["dark"] = Stimulus("dark", at=(3.0, -3.0), looks=Gabor(sigma=0.5, contrast=Michelson(0.5)),
                               combine="scotoma")
    trial = Trial(start="s", states=[], background=Gray(20.0))
    return screen.resolve(visible, {}, trial, STEREOSCOPE, frame_period=1 / 240, frame=9,
                          onsets={"s2": 4}, calibration=SRGB)


def _kinds(data) -> set:
    if isinstance(data, list):
        return set().union(*map(_kinds, data)) if data else set()
    if isinstance(data, dict):
        return ({data[screen.KIND]} if screen.KIND in data else set()).union(*map(_kinds, data.values()))
    return set()


def _differences(got, want, at="") -> list[str]:
    """Where `got` (JSON read back) is not `want` (the plain data sent), field for field: a word, a
    truth value and nothing as themselves, a number as the same number (a whole number the reader
    holds as a float is the same number), a list item by item, a mapping key by key."""
    if isinstance(want, bool) or want is None or isinstance(want, str):
        return [] if type(got) is type(want) and got == want else [f"{at}: {got!r} is not {want!r}"]
    if isinstance(want, (int, float)):
        same = (not isinstance(got, bool) and isinstance(got, (int, float))
                and (float(got) == float(want) or (math.isnan(got) and math.isnan(want))))
        return [] if same else [f"{at}: {got!r} is not {want!r}"]
    if isinstance(want, list):
        if not isinstance(got, list) or len(got) != len(want):
            return [f"{at}: {got!r} is not a list of {len(want)}"]
        return [d for i, (g, w) in enumerate(zip(got, want)) for d in _differences(g, w, f"{at}[{i}]")]
    if isinstance(want, dict):
        if not isinstance(got, dict) or sorted(got) != sorted(want):
            return [f"{at}: keys {sorted(got) if isinstance(got, dict) else got!r} are not "
                    f"{sorted(want)}"]
        return [d for k in want for d in _differences(got[k], want[k], f"{at}.{k}")]
    raise TypeError(f"{want!r} is no plain data")


@pytest.fixture
def decode(display_binary, tmp_path):
    """`decode(bytes)`: `wlx-peer decode --input` on them, `(exit status, its one JSON line)`;
    `decode(bytes, offscreen=True)` reads them as an off-screen input."""
    binary = str(display_binary("wlx-peer"))
    count = iter(range(1 << 30))

    def run(data: bytes, *, offscreen: bool = False):
        path = tmp_path / f"message-{next(count)}.msgpack"
        path.write_bytes(data)
        done = subprocess.run([binary, "decode", "--offscreen" if offscreen else "--input", str(path)],
                              capture_output=True, text=True, timeout=30)
        lines = done.stdout.splitlines()
        assert len(lines) == 1, (done.returncode, done.stdout, done.stderr)
        return done.returncode, json.loads(lines[0])

    run.binary = binary
    return run


# ---------------------------------------------------------------------------
# The live numbers: everywhere
# ---------------------------------------------------------------------------

#: `Item`'s fields a frame never changes, each with why: they are the layout's, and a change to any
#: of them is a new layout (an onset, an offset, a declared update), marked by the task patch.
LAYOUT_ONLY = {
    "name": "which stimulus it is",
    "order": "its place among the stimuli shown",
    "layer": "drawn below or above the others, set when it is shown",
    "combine": "how it is drawn over what is below it",
    "eye": "which eye sees it",
    "shape": "its shape and size, in its own frame",
    "fill": "its light; a grating's phase alone is live (LIVE_SOURCES)",
    "edge": "its edge",
    "outline": "its outline",
    "onset_frame": "the frame it was first shown, from which drift is timed",
}


def test_live_fields_are_the_items_per_frame_numbers():
    """`shm.LIVE_FIELDS` are the numbers a frame changes and nothing else: each one read from an `Item`
    field (an index into it where it is a direction) or a `ResolvedGrating`'s phase, and **every `Item`
    field is either live or the layout's (`LAYOUT_ONLY`, each with its reason)**, so a field added to
    `Item` fails here until someone says which it is."""
    items = {f.name: f for f in dataclasses.fields(screen.Item)}
    grating = {f.name for f in dataclasses.fields(screen.ResolvedGrating)}
    assert len(display.LIVE_SOURCES) == len(shm.LIVE_FIELDS)
    live_item_fields = set()
    for name, (source, index) in zip(shm.LIVE_FIELDS, display.LIVE_SOURCES):
        if source == "phase":
            assert name == "phase" and "phase" in grating
            continue
        assert source in items, name
        live_item_fields.add(source)
        if index is None:
            assert name == source
        else:
            assert name == f"{source}_{'xy'[index]}"
    assert live_item_fields == {"at_left", "at_right", "orientation", "opacity"}
    assert live_item_fields.isdisjoint(LAYOUT_ONLY)
    assert live_item_fields | set(LAYOUT_ONLY) == set(items), \
        "every Item field is live or the layout's, and none is both"
    # A grating's other numbers are the layout's: its drift is timed from the frame and its onset.
    assert grating - {"phase"} == {"sf", "tf", "michelson", "mean_xyz"}


def _live_screen() -> screen.Screen:
    trial = Trial(start="s", states=[], background=Gray(20.0))
    visible = {
        "fix": Stimulus("fix", at=(1.5, -2.25), looks=Disc(size=0.5, color=Gray(40.0)), opacity=0.75),
        "g": Stimulus("g", at=(-3.0, 4.0), looks=Gabor(sigma=0.5, phase=33.0, contrast=Michelson(0.5),
                                                      orientation=20.0), disparity=0.2),
        "late": Stimulus("late", at=(0.0, 6.0), looks=Disc(size=1.0, color=Gray(30.0)), layer=2),
    }
    return screen.resolve(visible, {}, trial, STEREOSCOPE, frame_period=1 / 240, frame=3,
                          calibration=SRGB)


def _block(n_items: int, fill: float = -7.0) -> memoryview:
    return memoryview(array("d", [fill] * (len(shm.LIVE_FIELDS) * n_items + 5)))


def test_live_numbers_follow_the_items_order():
    """Item after item, in the screen's own order (layer, then order shown), each item's numbers in
    `LIVE_FIELDS`' order; what follows the last item is left as it was. A block too small for the
    items, or not of f64, is refused rather than written short."""
    shown = _live_screen()
    assert [item.name for item in shown.items] == ["fix", "g", "late"]
    into = _block(3)
    display.live_numbers(shown, into)
    per = len(shm.LIVE_FIELDS)
    for i, item in enumerate(shown.items):
        got = dict(zip(shm.LIVE_FIELDS, into[i * per:(i + 1) * per]))
        assert (got["at_left_x"], got["at_left_y"]) == item.at_left
        assert (got["at_right_x"], got["at_right_y"]) == item.at_right
        assert got["orientation"] == item.orientation
        assert got["opacity"] == item.opacity
    assert shown.items[0].opacity == 0.75 and shown.items[1].orientation == 20.0
    assert shown.items[1].at_left != shown.items[1].at_right
    assert list(into[3 * per:]) == [-7.0] * 5

    with pytest.raises(ValueError, match="3 items need 21 live numbers, and the block holds 20"):
        display.live_numbers(shown, memoryview(array("d", [0.0] * 20)))
    with pytest.raises(ValueError, match=r"memoryview of f64 \('d'\), not of 'B'"):
        display.live_numbers(shown, memoryview(bytearray(8 * 21)))


def test_phase_is_nan_off_a_grating():
    shown = _live_screen()
    into = _block(3)
    display.live_numbers(shown, into)
    per, phase = len(shm.LIVE_FIELDS), shm.LIVE_FIELDS.index("phase")
    assert math.isnan(into[0 * per + phase])
    assert into[1 * per + phase] == shown.items[1].fill.phase == 33.0
    assert math.isnan(into[2 * per + phase])


def test_a_layout_message_is_the_screens_wire_without_the_frame():
    """`{"schema", "setup", "screen", "change"}`: the setup's bytes as they were given, the screen as
    `to_wire` gives it but for the frame number and the frame period, which are the frame's."""
    shown = _live_screen()
    setup_bytes = display.encode_setup(_setup(), 3)
    message = msgpack.unpackb(display.layout_message(setup_bytes, shown, change=True), raw=False)
    assert sorted(message) == ["change", "schema", "screen", "setup"]
    assert message["schema"] == display.WIRE_SCHEMA == 1
    assert message["setup"] == setup_bytes and message["change"] is True
    wire = screen.to_wire(shown)
    assert {k: v for k, v in wire.items() if k not in ("frame", "frame_period")} == message["screen"]
    assert display.FRAME_FIELDS == ("frame", "frame_period")
    assert screen.from_wire({**message["screen"], "frame": 3, "frame_period": 1 / 240}) == shown
    with pytest.raises(ValueError, match="a layout's change is True or False"):
        display.layout_message(setup_bytes, shown, change=1)


def test_the_setup_says_its_viewports_calibration_and_patches():
    setup = msgpack.unpackb(display.encode_setup(_setup(), 9), raw=False)
    assert setup["setup_id"] == 9 and setup["pixels"] == [3840, 2160]
    assert [(vp["eye"], vp["x0_px"], vp["width_px"]) for vp in setup["viewports"]] == \
        [("left", 0, 1920), ("right", 1920, 1920)]
    assert setup["primaries"] == [list(to_xyz(p)) for p in (SRGB.red, SRGB.green, SRGB.blue)]
    assert setup["task_patch"] == [0, 2060, 100, 2160] and setup["flip_patch"] == [3740, 2060, 3840, 2160]
    (direct,) = msgpack.unpackb(display.encode_setup(_setup(DIRECT), 1), raw=False)["viewports"]
    assert (direct["eye"], direct["x0_px"], direct["width_px"]) == ("both", 0, 3840)
    with pytest.raises(ValueError, match="a setup's id is a positive whole number"):
        display.encode_setup(_setup(), 0)
    with pytest.raises(ValueError, match="overlap"):
        replace(_setup(), flip_patch=Patch("bottom-left", width_px=50))


def test_an_offscreen_input_is_one_layout_and_one_frame_block():
    shown = _live_screen()
    data = msgpack.unpackb(display.offscreen_input(_setup(), shown, 5, 1 / 500), raw=False)
    assert sorted(data) == ["frame", "frame_period", "layout", "live", "schema"]
    assert (data["schema"], data["frame"], data["frame_period"]) == (1, 5, 1 / 500)
    layout = msgpack.unpackb(data["layout"], raw=False)
    assert layout["change"] is False
    assert layout["screen"] == display.layout_wire(shown)
    want = _block(3)
    display.live_numbers(shown, want)
    got = struct.unpack(f"<{3 * len(shm.LIVE_FIELDS)}d", data["live"])
    assert [x if not math.isnan(x) else "nan" for x in got] == \
        [x if not math.isnan(x) else "nan" for x in want[:3 * len(shm.LIVE_FIELDS)]]


# ---------------------------------------------------------------------------
# The reader, in Rust: Linux x86-64 with the binaries
# ---------------------------------------------------------------------------


@display_mark
def test_rusts_kind_list_is_the_wires(display_binary):
    """The reader's closed list is `screen.WIRE_KINDS`, in its order, each kind with its dataclass's
    fields (the `Screen` as a layout carries it, without the frame's two)."""
    done = subprocess.run([str(display_binary("wlx-peer")), "kinds"], capture_output=True, text=True,
                          timeout=30)
    assert done.returncode == 0, done
    kinds = json.loads(done.stdout)["kinds"]
    want = [[kind.__name__, [f.name for f in dataclasses.fields(kind)
                             if not (kind is screen.Screen and f.name in display.FRAME_FIELDS)]]
            for kind in screen.WIRE_KINDS]
    assert kinds == want


@display_mark
def test_every_wire_kind_crosses_to_rust(decode):
    """A screen holding every block a resolved screen is made of crosses in a layout message and is
    printed back by the reader **field for field as `to_wire` gave it**, through both setups."""
    shown = _every_kind()
    wire = display.layout_wire(shown)
    assert _kinds(wire) == set(DRAWN)
    assert any(type(item.shape) is look.Circle and type(item.shape.size) is int for item in shown.items)
    assert any(isinstance(item.fill, screen.ResolvedGrating) and item.fill.michelson is None
               for item in shown.items)
    for geometry, setup_id in ((STEREOSCOPE, 4), (DIRECT, 5)):
        setup_bytes = display.encode_setup(_setup(geometry), setup_id)
        status, got = decode(display.layout_message(setup_bytes, shown, change=setup_id == 4))
        assert status == 0, got
        assert _differences(got["screen"], wire) == []
        assert _differences(got["setup"], msgpack.unpackb(setup_bytes, raw=False)) == []
        assert (got["schema"], got["change"]) == (1, setup_id == 4)


def _message(shown=None, **changes) -> dict:
    data = msgpack.unpackb(display.layout_message(display.encode_setup(_setup(), 1),
                                                  shown or _live_screen(), change=False), raw=False)
    data.update(changes)
    return data


@display_mark
def test_rust_refuses_what_from_wire_refuses(decode):
    """Another schema (the message's or the screen's), a kind not on the list, a block missing a
    field and one carrying a field it has not: refused, exit 2, the sentence naming it; and each of
    the screen's is what `screen.from_wire` refuses too."""
    base = _message()
    wire = base["screen"]

    def item_changed(change) -> dict:
        items = [dict(item) for item in wire["items"]]
        change(items[0])
        return {**wire, "items": items}

    disc = item_changed(lambda item: item.update(shape={**item["shape"], "kind": "Disc"}))
    missing = item_changed(lambda item: item.pop("opacity"))
    extra = item_changed(lambda item: item.update(shape={**item["shape"], "radius": 1.0}))
    cases = (
        ({**base, "schema": 2}, None,
         "a layout message of schema 2 arrived, and this display reads schema 1"),
        ({**base, "screen": {**wire, "schema": 2}}, {**wire, "schema": 2},
         "screen: a screen description of schema 2 arrived, and this display reads schema 1"),
        ({**base, "screen": disc}, disc,
         "screen.items[0].shape: 'Disc' is no kind a screen description is made of: it is made of "
         + ", ".join(kind.__name__ for kind in screen.WIRE_KINDS)),
        ({**base, "screen": missing}, missing,
         "screen.items[0]: a Item carries name, order, layer, combine, opacity, eye, at_left, at_right, "
         "orientation, shape, fill, edge, outline, onset_frame, and this one carries "),
        ({**base, "screen": extra}, extra,
         "screen.items[0].shape: a Circle carries size, and this one carries size, radius"),
        ({k: v for k, v in base.items() if k != "change"}, None,
         "a layout message carries schema, setup, screen, change, and this one carries schema, setup, "
         "screen"),
    )
    for message, as_screen, said in cases:
        status, got = decode(msgpack.packb(message, use_bin_type=True))
        assert status == 2, (said, got)
        assert said in got["error"], (said, got["error"])
        if as_screen is not None:
            with pytest.raises(ValueError):
                screen.from_wire({**as_screen, "frame": 0, "frame_period": 1 / 240})
    # The frame's own numbers are not the layout's: a screen carrying them is refused as one with a
    # field it has not.
    status, got = decode(msgpack.packb({**base, "screen": {**wire, "frame": 3}}, use_bin_type=True))
    assert status == 2 and "a Screen carries setup, periphery" in got["error"], got
    # A task's fill before resolve is no item's fill, named so.
    task_fill = item_changed(lambda item: item.update(fill={"kind": "Flat", "color": None,
                                                            "contrast": None}))
    status, got = decode(msgpack.packb({**base, "screen": task_fill}, use_bin_type=True))
    assert status == 2 and "a Flat is no fill (a Flat is a task's block" in got["error"], got


@display_mark
def test_the_setup_carries_the_calibrations_tables_exactly(decode):
    """Each channel's transfer levels and fractions, and the primaries as XYZ, **bit for bit** after
    the round trip: thirds, a subnormal and sums with no short decimal, as a measured table has."""
    levels = tuple(i / 1023 for i in range(1024))
    odd = (0.0, 5e-324, 1 / 3, 0.1 + 0.2, *(math.nextafter((i / 1023) ** 2.2, 1.0) for i in range(4, 1023)),
           1.0)
    measured = replace(SRGB, transfer=(
        Transfer(levels=levels, fractions=tuple(sorted(odd))),
        Transfer(levels=(0.0, 1 / 7, 1.0), fractions=(0.0, math.pi / 10, 1.0)),
        SRGB.transfer[2],
    ))
    setup = _setup(calibration=measured)
    status, got = decode(display.layout_message(display.encode_setup(setup, 2), _live_screen(),
                                                change=False))
    assert status == 0, got
    for channel, transfer in enumerate(measured.transfer):
        sent = got["setup"]["transfer"][channel]
        assert [float(v).hex() for v in sent["levels"]] == [float(v).hex() for v in transfer.levels]
        assert [float(v).hex() for v in sent["fractions"]] == [float(v).hex() for v in transfer.fractions]
    assert len(got["setup"]["transfer"][0]["fractions"]) == 1024
    for row, primary in zip(got["setup"]["primaries"], (SRGB.red, SRGB.green, SRGB.blue)):
        assert [v.hex() for v in row] == [v.hex() for v in to_xyz(primary)]


@display_mark
def test_an_offscreen_input_crosses_with_its_live_numbers(decode):
    """`offscreen_input`'s frame block reaches the reader's items (`Scene::apply_live`): each item's
    numbers in order, a phase only to a grating; and a block that is not one frame of the screen's
    items is refused."""
    shown = _live_screen()
    data = msgpack.unpackb(display.offscreen_input(_setup(), shown, 5, 1 / 500), raw=False)
    per = len(shm.LIVE_FIELDS)
    moved = [float(100 * i + k) for i in range(3) for k in range(per)]
    status, got = decode(msgpack.packb({**data, "live": struct.pack(f"<{3 * per}d", *moved)},
                                       use_bin_type=True), offscreen=True)
    assert status == 0, got
    assert (got["frame"], got["frame_period"]) == (5, 1 / 500)
    items = got["scene"]["screen"]["items"]
    for i, item in enumerate(items):
        assert item["at_left"] == moved[i * per:i * per + 2]
        assert item["at_right"] == moved[i * per + 2:i * per + 4]
        assert (item["orientation"], item["opacity"]) == (moved[i * per + 4], moved[i * per + 5])
    assert items[1]["fill"]["phase"] == moved[per + 6]
    assert items[0]["fill"]["kind"] == "ResolvedFlat" and "phase" not in items[0]["fill"]
    # Unmoved, the reader's items are the layout's own numbers.
    status, got = decode(display.offscreen_input(_setup(), shown, 5, 1 / 500), offscreen=True)
    assert status == 0 and _differences(got["scene"]["screen"], display.layout_wire(shown)) == []
    status, got = decode(msgpack.packb({**data, "live": data["live"][:-8]}, use_bin_type=True),
                         offscreen=True)
    assert status == 2 and got["error"] == \
        "live is 160 bytes, and 3 items carry 7 numbers of 8 bytes each, 168 bytes"
