"""The page's drawing library, `wl_xcon/drawings.js`, run in a real browser (the setting drawings
design of 2026-11-20, §5.7; its plan's Task 7 and Call 6).

A bare page holds the library, the page's CSS and its own fonts (`web.FONTS`, served from memory by
a route, so nothing is fetched from elsewhere), and the tests call `WLX_DRAWINGS` there: the label
placement (§5.7's rules 2-4) and the number formatter, a port of `web._figure` held to it string for
string over every pop-out row. Chromium by default; `WLX_BROWSER=webkit` for Safari's engine, as the
plan's commit chain runs it.
"""

from __future__ import annotations

import json

import pytest

from _browser import browser
from _frames import frame
from wl_xcon import drawings, web

#: A host no network answers: every request is answered by the route, from memory.
HOST = "http://wlx.test/"

#: The families the page's text is drawn in (`web.FONTS`), loaded before anything is measured.
FAMILIES = ("IBM Plex Sans", "IBM Plex Sans Condensed", "IBM Plex Mono")

#: The values the formatter is held to Python at (the plan's Task 7), each on every pop-out row.
VALUES = (0, 0.05, 0.35, 1, 1.25, 12, 36, 60, 0.123456)


def _bare() -> str:
    return ('<!doctype html><html><head><meta charset="utf-8"><title>drawings</title><style>'
            + web._FONT_FACES + web._CSS + "</style></head><body>"
            '<div class="params" id="params"><div class="editing">'
            '<div class="drawings" id="pane" style="width: 480px"></div></div></div>'
            "<script>" + web._DRAWINGS_JS + "</script></body></html>")


@pytest.fixture(scope="module")
def bare():
    """A page holding `drawings.js`, the page's CSS and its fonts, nothing else."""
    fonts = {font.file: web.font_bytes(font) for font in web.FONTS}
    document = _bare()

    def answer(route):
        name = route.request.url.rsplit("/", 1)[1]
        if "/fonts/" in route.request.url and name in fonts:
            route.fulfill(status=200, content_type="font/woff2", body=fonts[name])
        else:
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=document)

    with browser() as launched:
        context = launched.new_context()
        try:
            page = context.new_page()
            page.route("**/*", answer)
            page.goto(HOST)
            page.evaluate("(families) => Promise.all(families.map((family) => "
                          "document.fonts.load('11.5px \"' + family + '\"'))).then(() => true)",
                          list(FAMILIES))
            yield page
        finally:
            context.close()


def _place(page, labels, bounds):
    return page.evaluate("([labels, bounds]) => WLX_DRAWINGS.place(labels, bounds)", [labels, bounds])


def _box(label, spot):
    return {"x0": spot["x"], "y0": spot["y"], "x1": spot["x"] + label["w"], "y1": spot["y"] + label["h"]}


def _clear(a, b, gap):
    return (a["x1"] + gap <= b["x0"] or b["x1"] + gap <= a["x0"]
            or a["y1"] + gap <= b["y0"] or b["y1"] + gap <= a["y0"])


def _on_edge(point, box):
    """Whether (x, y) lies on `box`'s edge (within a hundredth of a pixel)."""
    x, y = point
    inside = box["x0"] - 0.01 <= x <= box["x1"] + 0.01 and box["y0"] - 0.01 <= y <= box["y1"] + 0.01
    edge = min(abs(x - box["x0"]), abs(x - box["x1"]), abs(y - box["y0"]), abs(y - box["y1"]))
    return inside and edge <= 0.01


BOUNDS = {"x0": 0, "x1": 400, "y0": -120, "y1": 140}


def test_place_puts_a_label_inside_when_it_fits_with_4px(bare):
    """§5.7, rule 2: a label goes inside its segment if it fits with 4 px to spare, on every side;
    one a pixel wider, or taller, does not."""
    room = {"x0": 10, "x1": 58, "y0": 0, "y1": 22}
    snug = {"text": "1.00 s", "w": 40, "h": 14, "anchor": {"x": 34, "y": 0}, "inside": room}

    spot = _place(bare, [snug], BOUNDS)[0]

    assert spot == {"x": 14, "y": 4, "lane": 0, "leader": None, "marker": None}
    assert bare.evaluate("WLX_DRAWINGS.SPARE") == 4
    for wider in ({**snug, "w": 41}, {**snug, "h": 15}):
        moved = _place(bare, [wider], BOUNDS)[0]
        assert moved["lane"] != 0 and moved["leader"] is not None, wider


def test_place_moves_a_crowded_label_to_a_lane_with_a_leader(bare):
    """§5.7, rule 3: a label that cannot sit inside goes to the first of three upper lanes, then
    three lower, where it clears every placed label by 6 px and stays inside the drawing, on a
    leader from its anchor to its box's edge."""
    narrow = [{"text": f"segment {n}", "w": 60, "h": 14, "anchor": {"x": 100 + 10 * n, "y": 40},
               "inside": {"x0": 95 + 10 * n, "x1": 105 + 10 * n, "y0": 40, "y1": 64}}
              for n in range(7)]

    spots = _place(bare, narrow, BOUNDS)

    assert [spot["lane"] for spot in spots[:6]] == [1, 2, 3, 4, 5, 6]
    assert bare.evaluate("[WLX_DRAWINGS.CLEAR, WLX_DRAWINGS.LANES]") == [6, 3]
    boxes = [_box(label, spot) for label, spot in zip(narrow, spots)][:6]
    for at, (label, spot, box) in enumerate(zip(narrow, spots, boxes)):
        assert spot["marker"] is None
        assert BOUNDS["x0"] <= box["x0"] and box["x1"] <= BOUNDS["x1"], at
        assert BOUNDS["y0"] <= box["y0"] and box["y1"] <= BOUNDS["y1"], at
        x1, y1, x2, y2 = spot["leader"]
        assert (x1, y1) == (label["anchor"]["x"], label["anchor"]["y"]), at
        assert _on_edge((x2, y2), box), (at, spot)
        upper = spot["lane"] <= 3
        assert (box["y1"] <= label["inside"]["y0"]) if upper else (box["y0"] >= label["inside"]["y1"])
    for a in range(6):
        for b in range(a + 1, 6):
            assert _clear(boxes[a], boxes[b], 6), (a, b)
    # The seventh, with every lane taken over its anchor, is a numbered marker (rule 4).
    assert spots[6]["marker"] == 1


def test_place_falls_back_to_a_numbered_marker_and_never_shrinks(bare):
    """§5.7, rule 4: where nothing fits, a numbered marker, the words in the key; text is never cut
    or shrunk -- the labels given are left as measured, and each one placed whole stays inside."""
    tight = {"x0": 0, "x1": 120, "y0": 0, "y1": 30}
    labels = [{"text": "a label far too long for this drawing", "w": 220, "h": 14,
               "anchor": {"x": 30, "y": 15}, "inside": {"x0": 20, "x1": 40, "y0": 8, "y1": 22},
               "marker": {"w": 8, "h": 14}},
              {"text": "another one, just as long", "w": 180, "h": 14,
               "anchor": {"x": 80, "y": 15}, "inside": None, "marker": {"w": 8, "h": 14}},
              {"text": "fits", "w": 20, "h": 14, "anchor": {"x": 100, "y": 15},
               "inside": {"x0": 86, "x1": 118, "y0": 0, "y1": 30}}]
    given = [dict(label) for label in labels]

    spots = _place(bare, labels, tight)

    assert [spot["marker"] for spot in spots] == [1, 2, None]
    assert spots[2]["lane"] == 0
    assert labels == given, "the labels are never made smaller"
    assert bare.evaluate("([labels, bounds]) => { const copy = JSON.parse(JSON.stringify(labels)); "
                         "WLX_DRAWINGS.place(copy, bounds); return copy; }", [labels, tight]) == given
    markers = [_box(label["marker"], spot) for label, spot in zip(labels[:2], spots[:2])]
    placed = markers + [_box(labels[2], spots[2])]
    for box in placed:
        assert tight["x0"] <= box["x0"] and box["x1"] <= tight["x1"], box
        assert tight["y0"] <= box["y0"] and box["y1"] <= tight["y1"], box



def _crosses(line, box, gap):
    """Whether the segment `line` passes through `box` grown by `gap` (Liang and Barsky)."""
    (x1, y1, x2, y2), enter, leave = line, 0.0, 1.0
    dx, dy = x2 - x1, y2 - y1
    for p, q in ((-dx, x1 - (box["x0"] - gap)), (dx, box["x1"] + gap - x1),
                 (-dy, y1 - (box["y0"] - gap)), (dy, box["y1"] + gap - y1)):
        if p == 0:
            if q < 0:
                return False
        elif p < 0:
            enter = max(enter, q / p)
        else:
            leave = min(leave, q / p)
        if enter > leave:
            return False
    return enter < leave - 1e-9


def test_place_apart_keeps_leaders_off_labels(bare):
    """The timeline's labels (the plan's Task 8, under §5.7's rules 2-4): with `apart`, no label's
    leader passes through another label and no label is crossed by another's leader -- a label in
    a lane may stand beside its anchor instead, and one marked `high` tries the highest lane
    first; without it, the same crowd at a drawing's right edge has a leader through a label."""
    crowd = [{"text": "a wide name", "w": 120, "h": 14, "anchor": {"x": 100, "y": 100}, "inside": None},
             {"text": "its neighbour", "w": 100, "h": 14, "anchor": {"x": 150, "y": 100}, "inside": None},
             {"text": "high", "w": 30, "h": 14, "anchor": {"x": 330, "y": 100}, "inside": None, "high": True}]
    bounds = {"x0": 0, "x1": 400, "y0": 0, "y1": 200}

    def crossings(spots):
        boxes = [_box(label, spot) for label, spot in zip(crowd, spots)]
        return [(a, b) for a, spot in enumerate(spots) if spot["leader"]
                for b, box in enumerate(boxes) if a != b and _crosses(spot["leader"], box, 2)]

    apart = bare.evaluate("([labels, bounds]) => WLX_DRAWINGS.place(labels, bounds, { apart: true })",
                          [crowd, bounds])
    plain = _place(bare, crowd, bounds)

    assert crossings(plain) == [(1, 0)] and crossings(apart) == []
    assert [spot["lane"] for spot in plain] == [1, 2, 1]
    assert [spot["lane"] for spot in apart] == [1, 4, 3]
    assert all(spot["marker"] is None for spot in apart + plain)
    assert bare.evaluate("WLX_DRAWINGS.LEAD_GAP") == 2


def _popout_rows(tmp_path):
    """The pop-out search's own rows, as its session makes them (`Session.parameters`)."""
    from _demo import ALLOCATION, POPOUT, xtasks_or_skip
    from _rig import DIRECT
    from wl_xcon.dio import Simulated as Card
    from wl_xcon.link import ParamRow
    from wl_xcon.photometry import SRGB
    from wl_xcon.taskd import Session, SessionSpec
    from wl_xcon.welfare import Deployment, Simulated as Pump

    import _sessions

    spec = SessionSpec(
        task=str(xtasks_or_skip() / POPOUT), allocation=ALLOCATION, root=tmp_path,
        session_id="2027-01-14_01", subject="A", trials=1, frame_period=1 / 240, seed=1,
        values={"pairings": 66}, bounds=_sessions.bounds(), already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=DIRECT, session_kind="training",
        calibration=SRGB, plan="training")
    session = Session(spec, card=Card(), pump=Pump())
    return tuple(ParamRow.of(*row) for row in session.parameters)


def test_figure_matches_web_figure(bare, tmp_path):
    """The plan's Call 7: numbers in drawings are formatted by `WLX_DRAWINGS.figure`, a port of
    `web._figure` (with `_step` and `_places`), held to it string for string on every pop-out
    row -- each as the drawing values give it (`web._drawing_values`) -- at 0, 0.05, 0.35, 1,
    1.25, 12, 36, 60 and 0.123456, and at none, a word, a negative and a step's own decimals."""
    from dataclasses import replace

    rows = _popout_rows(tmp_path)
    rows += (replace(rows[0], name="percent_one", percent=True, step=0.005, whole=False),
             replace(rows[0], name="fine_one", step=1e-7, whole=False),
             replace(rows[0], name="tens_one", step=10.0, whole=False))
    given = web._drawing_values(frame(params=rows))["rows"]
    values = list(VALUES) + [None, "blue", -0.35, -0.0, 0.0078125, 2.5e-7, 1234.5]
    cases = [(name, value) for name in given for value in values]
    expected = [web._figure(next(row for row in rows if row.name == name), value)
                for name, value in cases]

    # As JSON text, parsed in the page as the page parses a data block: -0.0 stays negative.
    shown = bare.evaluate("([rows, cases]) => JSON.parse(cases).map(([name, value]) => "
                          "WLX_DRAWINGS.figure(value, rows[name]))", [given, json.dumps(cases)])

    assert len(cases) >= 53 * len(VALUES)
    wrong = [(case, said, want) for case, said, want in zip(cases, shown, expected) if said != want]
    assert wrong == []


def test_the_library_draws_the_descriptions_version():
    """`drawings.js` draws the description `drawings.describe` makes (its `version`): a description
    of another version says the drawings need a newer console (the page's test of that)."""
    import re

    found = re.search(r"\n  var VERSION = (\d+);\n", web._DRAWINGS_JS)

    assert found and int(found.group(1)) == drawings.DRAWINGS_VERSION


def test_the_version_is_the_descriptions(bare):
    """The drawings' try-out revision (its plan's Task 4): the description and the library both go
    to version 2 together (an array's place, the target's fraction), the library in the page saying
    the version `drawings.describe` writes."""
    assert bare.evaluate("WLX_DRAWINGS.VERSION") == drawings.DRAWINGS_VERSION == 2


def test_layouts_and_places_match_the_rigs_rules(bare):
    """**"Array layouts" and "Target position" as the rig reads them** (the drawings' try-out
    revision, its plan's Task 4; the PI's answers of 2026-11-28): `layoutsOf` gives a person's list
    of ring turns as `geometry.shown_direction` gives each, a turn listed twice or at both 0 and 360
    once, in the list's order, and a fixed turn as itself; `placesOf` gives "any" as any place, a
    chosen position the ring has as `task.place_index` reads it, and a chosen position past the ring
    as "any", the rig's fall-back (`check.PLACE_PAST_RING`), marked past. Every pairing of the
    turns `[0]`, `[0, 45]`, `[0, 0, 360]`, `[350, 10]` with 1, 4 and 12 discs and the place "any",
    0, 6 and 11."""
    from wl_xcon.geometry import shown_direction
    from wl_xcon.task import ANY_PLACE, CHOSEN_PLACE, place_index

    assert bare.evaluate("[typeof WLX_DRAWINGS.layoutsOf, typeof WLX_DRAWINGS.placesOf]") == [
        "function", "function"]
    array = {"n": "set_size", "phase": "array_rotation", "target": "target_position",
             "place": "target_place"}
    lists = ([0.0], [0.0, 45.0], [0.0, 0.0, 360.0], [350.0, 10.0])
    places = (ANY_PLACE, 0, 6, 11)
    cases = []
    for turns in lists:
        for n in (1, 4, 12):
            for place in places:
                chosen = place != ANY_PLACE
                cases.append({"turns": turns, "n": n, "place": place, "made": {
                    "values": {"set_size": n, "array_rotation": 30.0,
                               "target_place": CHOSEN_PLACE if chosen else ANY_PLACE,
                               "target_position": place if chosen else 3},
                    "shapes": {"array_rotation": {"shape": "list", "numbers": {}, "values": turns,
                                                  "weights": [], "by": "draft"}},
                    "drawn": {"array_rotation": True}}})
    got = bare.evaluate("([array, cases]) => cases.map((one) => [WLX_DRAWINGS.layoutsOf(array, one.made), "
                        "WLX_DRAWINGS.placesOf(array, one.made, one.n)])", [array, cases])
    wrong = []
    for case, (layouts, where) in zip(cases, got):
        want = []
        for turn in case["turns"]:
            if shown_direction(turn) not in want:
                want.append(shown_direction(turn))
        if layouts != {"turns": want, "band": None}:
            wrong.append(("layouts", case["turns"], layouts))
        n, place = case["n"], case["place"]
        past = place != ANY_PLACE and not 0 <= place < n
        if where["any"] != (place == ANY_PLACE or past) or where["past"] != past:
            wrong.append(("place", n, place, where))
        if not where["any"] and where["index"] != place_index(place, n):
            wrong.append(("index", n, place, where))
    assert wrong == []
    # Not vacuous: a list of two turns gives two layouts, 0 and 360 one, and each place is seen.
    assert {len(layouts["turns"]) for layouts, _ in got} == {1, 2}
    assert any(where["past"] for _, where in got) and any(where["index"] == 11 for _, where in got)

    # A fixed turn is itself, one layout; a range its band, the discs at its least; a weight of 0
    # is never drawn; an array with no place its target's index, 0 past the ring.
    fixed = {"values": {"array_rotation": 30.0, "target_position": 2}, "shapes": {}, "drawn": {}}
    ranged = {"values": {"array_rotation": 30.0}, "drawn": {"array_rotation": True}, "shapes": {
        "array_rotation": {"shape": "uniform", "numbers": {"low": 20.0, "high": 80.0}, "by": "task"}}}
    weighted = {"values": {"array_rotation": 30.0}, "drawn": {"array_rotation": True}, "shapes": {
        "array_rotation": {"shape": "weights", "values": [-45.0, 90.0, 15.0], "weights": [1, 0, 2],
                           "by": "draft"}}}
    unplaced = {**array, "place": None}
    assert bare.evaluate("([array, unplaced, fixed, ranged, weighted]) => ["
                         "WLX_DRAWINGS.layoutsOf(array, fixed), WLX_DRAWINGS.layoutsOf(array, ranged), "
                         "WLX_DRAWINGS.layoutsOf(array, weighted), WLX_DRAWINGS.placesOf(unplaced, fixed, 4), "
                         "WLX_DRAWINGS.placesOf(unplaced, fixed, 2)]",
                         [array, unplaced, fixed, ranged, weighted]) == [
        {"turns": [30.0], "band": None}, {"turns": [20.0], "band": [20.0, 80.0]},
        {"turns": [shown_direction(-45.0), 15.0], "band": None},
        {"any": False, "index": place_index(2, 4), "past": False},
        {"any": False, "index": place_index(2, 2), "past": False}]


def _distributions():
    """The draws the profile's port is held to Python at (the plan's Task 8): the pop-out's
    non-aging fixation hold and a longer one, a uniform, truncated normals (cut both sides, one
    side, deep in a tail, uncut), a list with a repeat, a weighted set with a weight of 0, and the
    draws that give one bar or none."""
    from wl_xcon.task import Listed, NonAging, TruncatedNormal, Uniform, Weighted

    return (NonAging.between(0.75, 1.25), NonAging.between(0.5, 3.0), Uniform(1.0, 3.5),
            TruncatedNormal(1.0, 0.4, 0.5, 2.0), TruncatedNormal(2.0, 0.5, 1.2, None),
            TruncatedNormal(0.0, 1.0, 3.0, 5.0), TruncatedNormal(2.0, 0.5),
            Listed((0.5, 1.0, 1.0, 2.0, 0.25)), Weighted((0.25, 0.5, 1.0, 2.0), (1, 0, 3, 0.5)),
            Uniform(1.0, 1.0), Listed(()), Weighted((1.0, 2.0), (0, 0)), TruncatedNormal(1.0, 0.0, 0.5, 2.0))


def test_profile_matches_variation_profile(bare):
    """The setting drawings design's §5.2, item 2: the distribution is drawn by a JS port of
    `variation.profile` and `_build`, held to Python within 1e-9 -- edges, density and hazard --
    for every draw `_distributions` names, each as a card's drawn side gives it
    (`variation.shaped`), at the card's 20 bins and at 7 (relative to each number past 1: a
    hazard deep in a normal's tail runs to thousands); and `ends` is each draw's least and most
    (`variation.extremes` where both are finite). The constants it reads are Python's."""
    from wl_xcon import task, variation

    cases = [(distribution, variation.shaped(distribution), bins) for distribution in _distributions()
             for bins in (variation.PROFILE_BINS, 7)]
    shapes = [shape for _, shape, _ in cases]
    shown = bare.evaluate("([shapes, bins]) => shapes.map((shape, at) => WLX_DRAWINGS.profile(shape, bins[at]))",
                          [shapes, [bins for _, _, bins in cases]])
    ends = bare.evaluate("(shapes) => shapes.map((shape) => WLX_DRAWINGS.ends(shape))", shapes)

    assert bare.evaluate("[WLX_DRAWINGS.PROFILE_BINS, WLX_DRAWINGS.UNCUT, WLX_DRAWINGS.NONAGING_DECAY]") == [
        variation.PROFILE_BINS, variation._UNCUT, task.NONAGING_DECAY]
    wrong = []
    for (distribution, shape, bins), said in zip(cases, shown):
        want = variation.profile(distribution, bins=bins).as_dict()
        for part in ("edges", "density", "hazard"):
            if len(said[part]) != len(want[part]) or any(
                    abs(a - b) > 1e-9 * max(1.0, abs(b)) for a, b in zip(said[part], want[part])):
                wrong.append((shape, bins, part, len(said[part]), len(want[part]),
                              max((abs(a - b) / max(1.0, abs(b)) for a, b in zip(said[part], want[part])),
                                  default=None)))
    assert wrong == []
    assert sum(len(one["density"]) for one in shown) > 0
    assert [one["density"] for one in shown[-8:]] == [[1.0], [1.0], [], [], [], [], [], []]
    for distribution, end in zip(_distributions(), ends[::2]):
        least_most = variation.extremes(distribution)
        if len(least_most) == 2:
            assert end == pytest.approx(list(least_most), abs=1e-12), distribution
    assert ends[18] == [1.0, 1.0] and ends[20] is None and ends[22] is None
    assert ends[12] == pytest.approx([0.0, 4.0]), "an uncut normal's ends are its profile's"


def test_geometry_ports_match_python_on_both_setups(bare):
    """The plan's Global Constraints, "No average pixels-per-degree" (the plan's Task 9): the screen
    is drawn by JS ports of `demoscreen.cm_of`, `degrees_of` and `_circle` and of
    `geometry.on_circle_deg`, each held to Python within 1e-9 (cm or degrees) on every viewport of
    the direct view and the stereoscope, as the description gives each (`drawings.describe`), on a
    grid: x and y each at -30, -12, 0, 7.5 and 25 degrees, a circle's radius at 0.1, 1 and 6
    degrees, at five angles; and its points are `demoscreen.CIRCLE_POINTS`."""
    from _rig import DIRECT, RIG, STEREOSCOPE
    from wl_xcon import demoscreen, geometry
    from wl_xcon.viewport import viewports as viewports_of

    grid = (-30.0, -12.0, 0.0, 7.5, 25.0)
    radii = (0.1, 1.0, 6.0)
    angles = (0.0, 37.5, 90.0, 222.0, 359.0)
    places = [(x, y) for x in grid for y in grid]
    rings = [(x, y, r) for x, y in places for r in radii]
    turns = [(x, y, r, a) for x, y, r in rings for a in angles]
    checked = 0
    assert bare.evaluate("WLX_DRAWINGS.CIRCLE_POINTS") == demoscreen.CIRCLE_POINTS
    for geometry_ in (DIRECT, STEREOSCOPE):
        for vp in viewports_of(RIG, geometry_):
            given = {"eye": vp.eye, "distance_cm": vp.distance_cm}
            cms = [demoscreen.cm_of(vp, x, y) for x, y in places]
            shown = bare.evaluate("""([vp, places, cms, rings, turns]) => ({
                cm: places.map(([x, y]) => WLX_DRAWINGS.cmOf(vp, x, y)),
                deg: cms.map(([x, y]) => WLX_DRAWINGS.degreesOf(vp, x, y)),
                on: turns.map(([x, y, r, a]) => WLX_DRAWINGS.onCircleDeg(x, y, r, a)),
                circle: rings.map(([x, y, r]) => WLX_DRAWINGS.circle(vp, x, y, r)),
            })""", [given, places, cms, rings, turns])

            def near(said, want):
                return len(said) == len(want) and all(abs(a - b) <= 1e-9 for a, b in zip(said, want))

            wrong = [("cm", place, said) for place, said, want in zip(places, shown["cm"], cms)
                     if not near(said, want)]
            wrong += [("deg", cm, said) for cm, said in zip(cms, shown["deg"])
                      if not near(said, demoscreen.degrees_of(vp, *cm))]
            wrong += [("on", turn, said) for turn, said in zip(turns, shown["on"])
                      if not near(said, geometry.on_circle_deg(*turn))]
            for ring, said in zip(rings, shown["circle"]):
                want = demoscreen._circle(vp, *ring)
                if len(said) != len(want) or not all(near(a, b) for a, b in zip(said, want)):
                    wrong.append(("circle", ring, len(said), len(want)))
                checked += len(want)
            assert wrong == [], (vp.eye, wrong[:5])
    assert checked > 3 * len(rings) * demoscreen.CIRCLE_POINTS // 2


def test_srgb_matches_photometry_srgb_hex(bare):
    """§5.2, items 5 and 6 (the plan's Task 10): a pool's swatch is each hue's linear sRGB as the
    description gives it (`colors.linear`, at the set's own luminance), scaled by the draft's
    luminance over the set's and by the fraction, then encoded (`WLX_DRAWINGS.srgbHex`), held to
    `photometry.srgb_hex` of the set's own light scaled the same way, hex for hex, and its
    `clipped` to whether a weight of that light leaves [0, 1] on the sRGB standard: every pop-out
    hue at 0.5, 10, 40, 80 and 120 cd/m2, each at fraction 0, 0.3 and 1. And a light the set
    shows unmoved is the very swatch the rig's own light (`colorset_xyz`) gives."""
    from _demo import POPOUT, xtasks_or_skip
    from wl_xcon.cli import _load_task
    from wl_xcon.declarations import color_set_lights
    from wl_xcon.photometry import SRGB, ColorSetLight, colorset_xyz, realized, srgb_hex

    task = _load_task(xtasks_or_skip() / POPOUT)
    colors = drawings._colors(task)
    colorset = color_set_lights(task)[0].colorset
    shown = realized(colorset, SRGB).xyz
    cases = [(hue, luminance, fraction) for hue in sorted(colors["linear"])
             for luminance in (0.5, 10.0, 40.0, 80.0, 120.0) for fraction in (0.0, 0.3, 1.0)]
    scales = [luminance / colors["set_cd_m2"] * fraction for _, luminance, fraction in cases]

    said = bare.evaluate("([linear, cases, scales]) => cases.map(([hue], at) => "
                         "WLX_DRAWINGS.srgbHex(linear[hue], scales[at]))",
                         [colors["linear"], cases, scales])

    wrong, unmoved = [], 0
    for (hue, luminance, fraction), scale, got in zip(cases, scales, said):
        light = tuple(scale * value for value in shown[hue])
        want = {"hex": srgb_hex(light),
                "clipped": any(not 0.0 <= weight <= 1.0 for weight in SRGB.weights_of(light))}
        if got != want:
            wrong.append(((hue, luminance, fraction), got, want))
        if luminance <= 10.0:
            rig = colorset_xyz(ColorSetLight(colorset, hue, luminance=luminance, fraction=fraction), SRGB)
            assert realized(colorset, SRGB, luminance).desaturation == 0.0
            assert got.get("hex") == srgb_hex(rig), (hue, luminance, fraction)
            unmoved += 1
    assert wrong == []
    assert len(cases) == 4 * 5 * 3 and unmoved == 4 * 2 * 3
    assert {got["clipped"] for got in said} == {True, False}


def _met(bar: float, window: int, right: int) -> bool:
    """**Whether `right` of `window` answers meet `bar`, by the scheduler's own comparison**:
    `Scheduler._met_up` called on a stand-in that holds only what it reads (a confirmed
    progression, not still, a criterion `(bar, window)`, a window as long, and `bar(move)` giving
    `right` of `window`), so the test holds the port to the scheduler's code, not to a copy."""
    from types import SimpleNamespace

    from wl_xcon.scheduler import MOVE_UP, Scheduler

    held = SimpleNamespace(_confirming=True, _still=False, block=SimpleNamespace(criterion=(bar, window)),
                           _up=SimpleNamespace(maxlen=window), _criterion=(bar, window),
                           bar=lambda move: (right, window, True))
    return Scheduler._met_up(held, MOVE_UP) is not None


def test_needed_matches_the_schedulers_rule(bare):
    """§5.2, item 8 (the plan's Task 11): the bar's cell is the least count of right answers in a
    full window that the scheduler finds meets the bar (`Scheduler._met_up`, `right / of >=
    proportion`), and one past the window where none does; and a move back's comparison
    (`suggestion`, `right / of < proportion`) holds for exactly the counts below it. Every bar
    from 0 to 1 by 0.01 (as k / 100 and as k * 0.01, which differ in their last bits) by windows
    of 1, 2, 3, 7, 50, 199 and 200 answers (`move_up_window`'s whole range's ends and between)."""
    bars = sorted({k / 100 for k in range(101)} | {k * 0.01 for k in range(101)})
    windows = (1, 2, 3, 7, 50, 199, 200)

    got = bare.evaluate("([bars, windows]) => bars.map((bar) => windows.map((window) => "
                        "WLX_DRAWINGS.needed(bar, window)))", [bars, windows])

    want = [[next((right for right in range(window + 1) if _met(bar, window, right)), window + 1)
             for window in windows] for bar in bars]
    assert len(bars) > 101
    assert got == want
    for bar, row in zip(bars, got):
        for window, need in zip(windows, row):
            assert all((right / window < bar) == (right < need) for right in range(window + 1)), (bar, window)
    assert bare.evaluate("[WLX_DRAWINGS.needed(1.5, 50), WLX_DRAWINGS.needed(0.8, 0), "
                         "WLX_DRAWINGS.needed(null, 50)]") == [51, None, None]


def test_levels_match_steps(bare):
    """§5.2, item 9 (the plan's Task 11): a staircase's levels in the page are `task.Steps.levels`'
    to the last bit: the fade-in's (to 1.0) and the crowd's (to 12) from floors 0, 0.1 and 1 at
    steps 0.05, 0.1 and 1, each whole and not, and where Python refuses (a step of 0, below 0, or
    one making more than `STEPS_LIMIT` levels) the page has none."""
    from wl_xcon.task import STEPS_LIMIT, Steps

    cases = [(floor, end, step, whole) for end in (1.0, 12) for floor in (0, 0.1, 1)
             for step in (0.05, 0.1, 1) for whole in (False, True)]
    cases += [(0.1, 1.0, 0, False), (0.1, 1.0, -0.1, False), (0, 12, 1e-4, True), (0, 1.0, 1e-3, False)]

    def python(floor, end, step, whole):
        try:
            return list(Steps(floor, end, 1).levels(step, whole=whole, start=floor))
        except ValueError:
            return None

    got = bare.evaluate("(cases) => cases.map(([floor, end, step, whole]) => "
                        "WLX_DRAWINGS.levels(floor, end, step, whole))", [list(case) for case in cases])

    wrong = [(case, mine, python(*case)) for case, mine in zip(cases, got) if mine != python(*case)]
    assert wrong == []
    assert bare.evaluate("WLX_DRAWINGS.STEPS_LIMIT") == STEPS_LIMIT
    assert sum(1 for mine in got if mine is None) == 4
    assert any(mine and any(level != round(level) for level in mine) for mine in got)


# --- The estimate: the layout checks in the page (the plan's Task 12; the design's §5.5) ---------

#: The six codes the page estimates (the plan's Call 10), written here so no test reads them from
#: the module it holds.
ESTIMATED = ("stimulus-off-screen", "crowded-array", "answer-window-reaches-objects",
             "overlapping-windows", "objects-touch", "specials-over-100")
#: The special kinds' shares, in the pop-out's order.
SHARES = ("target_absent_percent", "odd_place_empty_percent", "distractor_alone_percent",
          "odd_one_alone_percent")
#: How far past or short of a check's threshold a named draft sits, relative to it.
JUST = 1e-6


def _apart_at(spacing: float, n: int) -> float:
    """The ring radius at which `n` objects on a true circle are `spacing` degrees apart
    (`geometry.ring_spacing_deg` read back)."""
    import math

    return math.degrees(math.asin(math.sin(math.radians(spacing / 2.0)) / math.sin(math.pi / n)))


def _off_screen_from(task, starts, allocation, geometry) -> float:
    """The ring radius past which the pop-out's ring leaves the field, found by halving with
    `check.laid_out` itself."""
    from wl_xcon.check import laid_out

    def off(radius: float) -> bool:
        return any(finding.code == "stimulus-off-screen" for finding in laid_out(
            task, {**starts, "ring_radius": radius}, allocation=allocation, geometry=geometry))

    near, far = 8.0, 30.0
    assert not off(near) and off(far)
    for _ in range(60):
        middle = (near + far) / 2.0
        near, far = (near, middle) if off(middle) else (middle, far)
    return far


def _named_drafts(off_from: float) -> list:
    """**The 40 named drafts**, each just on or just off one check's threshold (`JUST`) or at one
    of its edges: windows crowding (`object_window` 3, discs 1, so each window 1.5 degrees),
    discs touching (windows 0.25 degrees, so only their sizes meet), the fixation window
    reaching the discs' windows, the ring leaving the field (`off_from`), and the shares' sum."""
    def shares(*each):
        return dict(zip(SHARES, each))

    crowd = {"object_window": 3.0, "disc_size": 1.0}
    touch = {"object_window": 0.5, "disc_size": 1.0}
    drafts = []
    for n in (4, 12, 36):
        at = _apart_at(2.0 * 1.5, n)
        drafts += [(f"crowded at {n}, just inside", {**crowd, "set_size": n, "ring_radius": at * (1 - JUST)}),
                   (f"crowded at {n}, just outside", {**crowd, "set_size": n, "ring_radius": at * (1 + JUST)})]
    for n in (3, 12, 36):
        at = _apart_at(1.0, n)
        drafts += [(f"touching at {n}, just inside", {**touch, "set_size": n, "ring_radius": at * (1 - JUST)}),
                   (f"touching at {n}, just outside", {**touch, "set_size": n, "ring_radius": at * (1 + JUST)})]
    at = _apart_at(2.0 * 1.5, 2)
    drafts += [("crowded at 2, the odd one beside one", {**crowd, "set_size": 2, "ring_radius": at * (1 - JUST)}),
               ("not crowded at 2", {**crowd, "set_size": 2, "ring_radius": at * (1 + JUST)})]
    for ring in (4.0, 8.0, 15.0):
        edge = ring - 1.5
        drafts += [(f"fixation window reaching at {ring:g}", {**crowd, "ring_radius": ring, "fix_window": edge * (1 + JUST)}),
                   (f"fixation window short at {ring:g}", {**crowd, "ring_radius": ring, "fix_window": edge * (1 - JUST)})]
    for past in (1e-3, JUST):
        drafts += [(f"off screen, {past:g} past", {"ring_radius": off_from * (1 + past)}),
                   (f"on screen, {past:g} short", {"ring_radius": off_from * (1 - past)})]
    drafts += [("shares at 100", shares(25, 25, 25, 25)),
               ("shares just past 100", shares(25, 25, 25, 25.000001)),
               ("one share at 100", shares(100, 0, 0, 0)),
               ("two shares past 100", shares(60, 40.001, 0, 0)),
               ("a share below 0 counts none", shares(-5, 60, 46, 0)),
               ("two halves", shares(50, 50.0, 0, 0)),
               ("one disc on a small ring", {"set_size": 1, "ring_radius": 0.5}),
               ("a ring of no radius", {"ring_radius": 0.0}),
               ("windows of no width", {"object_window": 0.0, "set_size": 12, "ring_radius": 2.0}),
               ("discs six degrees across", {"disc_size": 6.0, "set_size": 12}),
               ("a narrow fixation window on a small ring", {"fix_window": 0.5, "ring_radius": 1.0}),
               ("the most discs on a small ring", {"set_size": 36, "ring_radius": 2.0}),
               ("the most discs on the widest ring", {"set_size": 36, "ring_radius": 30.0}),
               ("every share 30", shares(30, 30, 30, 30)),
               ("two tiny discs close in", {"set_size": 2, "ring_radius": 0.5, "disc_size": 0.1}),
               ("the widest fixation window", {"fix_window": 12.0})]
    return drafts


def _drawn_values(count: int = 100) -> list:
    """**The 100 drawn drafts** (`random.Random(20261120)`): a set size from 1 to 36, a ring from
    0.5 to 30 degrees, discs 0.1 to 6, their windows 0.5 to 6 radii, the fixation window 0.5 to 12,
    and each share 0 to 60."""
    import random

    draw = random.Random(20261120)
    return [{"set_size": draw.randint(1, 36), "ring_radius": draw.uniform(0.5, 30.0),
             "disc_size": draw.uniform(0.1, 6.0), "object_window": draw.uniform(0.5, 6.0),
             "fix_window": draw.uniform(0.5, 12.0), **{name: draw.uniform(0.0, 60.0) for name in SHARES}}
            for _ in range(count)]


def _said(task, values, allocation, geometry) -> set:
    """What `check.laid_out` says of the estimated codes at `values`, each finding by its code and
    each of its subjects (the structures' merged as `check.in_structures` merges them)."""
    from wl_xcon.check import laid_out

    return {(finding.code, subject)
            for finding in laid_out(task, values, allocation=allocation, geometry=geometry)
            if finding.code in ESTIMATED for subject in (finding.subjects or ("",))}


def _as_the_page_holds(values: dict) -> dict:
    """Each setting's value as the page's merged rows hold it (`web._drawn_value` of the row
    `ParamRow.of` makes of it): a number or a word as it is, an appearance as its words. A task's
    own `Disc` is no value the page ever holds, and Playwright 1.65 refuses to serialize one
    (1.63 sent it as `undefined`)."""
    from wl_xcon.link import ParamRow

    return {name: web._drawn_value(ParamRow.of(name, "", None, None, value, False))
            for name, value in values.items()}


def _estimated(page, description, cases) -> list:
    found = page.evaluate("([desc, cases]) => cases.map((values) => WLX_DRAWINGS.estimate(desc, "
                          "values))", [description, [_as_the_page_holds(case) for case in cases]])
    return [{(one["code"], one["subject"]) for one in each} for each in found]


def test_the_estimate_matches_check_laid_out(bare):
    """**The estimate is the layout checks, held to Python** (the design's §5.5; the plan's Task
    12): `WLX_DRAWINGS.estimate(desc, values)` over the description's `estimate` relations says,
    by code and subject, exactly what `check.laid_out` says of the six estimated codes at the same
    values, on both setups: at 40 named drafts each just on or just off one check, and at 100
    drawn. **Every setting is given its value**, as the page's merged rows hold them: a setting
    `laid_out` is not given is read over its whole declared range (Task 4's finding). A draw's two
    ends are read as `laid_out` reads a span, at eight more. And on a small task whose one state scores two hand-written windows, `overlapping-windows`, which the
    pop-out never gives."""
    from _demo import ALLOCATION, POPOUT, xtasks_or_skip
    from _rig import DIRECT, RIG, STEREOSCOPE
    from wl_xcon.cli import _load_allocation, _load_task
    from wl_xcon.task import After, Disc, Entered, On, Outcome, P, Param, Show, State, Stimulus
    from wl_xcon.task import Task, Trial, Window
    from wl_xcon.viewport import viewports as viewports_of

    from pathlib import Path

    task = _load_task(xtasks_or_skip() / POPOUT)
    allocation = _load_allocation(Path(ALLOCATION))
    starts = {param.name: param.start for param in task.params}
    drawn = _drawn_values()
    seen = set()
    for geometry in (DIRECT, STEREOSCOPE):
        description = drawings.describe(task, viewports_of(RIG, geometry), allocation=allocation,
                                        geometry=geometry)
        off_from = _off_screen_from(task, starts, allocation, geometry)
        named = _named_drafts(off_from)
        assert len(named) == 40 and len({name for name, _ in named}) == 40
        cases = [{**starts, **case} for _, case in named] + [{**starts, **case} for case in drawn]
        labels = [name for name, _ in named] + [f"drawn {at}" for at in range(len(drawn))]
        estimated = _estimated(bare, description, cases)
        wrong = []
        for label, values, mine in zip(labels, cases, estimated):
            want = _said(task, values, allocation, geometry)
            if mine != want:
                wrong.append((geometry.view, label, sorted(mine ^ want)))
            seen |= {code for code, _ in want}
        assert wrong == []
        # The drawings' try-out revision (its plan's Task 4): a turn of "Array layouts" and a place
        # of "Target position" each held to Python too, and a place moves nothing the estimate
        # says (it moves only which disc is the target).
        turned = [{**starts, "array_rotation": turn, "set_size": n, "ring_radius": radius}
                  for turn in (0.0, 15.0, 45.0, 350.0)
                  for n, radius in ((4, 8.0), (12, 2.4), (4, off_from * (1 - 1e-3)))]
        placed = [{**case, "target_place": place, "target_position": position}
                  for case in turned for place, position in (("any", 0), ("chosen", 2), ("chosen", 11))]
        assert len(turned) == 12 and len(placed) == 36
        for values, mine in zip(turned + placed, _estimated(bare, description, turned + placed)):
            want = _said(task, values, allocation, geometry)
            if mine != want:
                wrong.append((geometry.view, "turned or placed", values["array_rotation"],
                              values.get("target_position"), sorted(mine ^ want)))
        assert wrong == []
        by_place = _estimated(bare, description, placed)
        for at in range(0, len(placed), 3):
            assert by_place[at] == by_place[at + 1] == by_place[at + 2], placed[at]
        assert any(by_place) and not all(by_place)
        # Not vacuous: each named threshold is met on one side and missed on the other.
        on_off = dict(zip(labels, estimated))
        assert ("crowded-array", "search: array 'search'") in on_off["crowded at 12, just inside"]
        assert ("crowded-array", "search: array 'search'") not in on_off["crowded at 12, just outside"]
        assert ("stimulus-off-screen", "") in on_off["off screen, 1e-06 past"]
        assert ("stimulus-off-screen", "") not in on_off["on screen, 1e-06 short"]
    assert seen == set(ESTIMATED) - {"overlapping-windows"}

    # A draw's two ends (the page reads a setting drawn each trial at `ends`), each read at its
    # worst as `check.laid_out` reads a span: the most objects, the smallest ring, the widest
    # windows and discs.
    spans = [{"ring_radius": (2.0, 8.0)}, {"set_size": (4, 12)}, {"set_size": (2, 36), "ring_radius": (6.0, 9.0)},
             {"disc_size": (0.5, 2.5), "ring_radius": (3.0, 4.0)}, {"fix_window": (1.0, 7.0)},
             {"ring_radius": (8.0, 30.0)}, {"object_window": (0.5, 4.0), "set_size": (8, 12)},
             {"ring_radius": (-1.0, 1.0)},
             # A person's list of layouts (the drawings' try-out revision): read at its ends.
             {"array_rotation": (0.0, 45.0)}, {"array_rotation": (0.0, 45.0), "ring_radius": (8.0, 30.0)}]
    for geometry in (DIRECT, STEREOSCOPE):
        description = drawings.describe(task, viewports_of(RIG, geometry), allocation=allocation,
                                        geometry=geometry)
        cases = [{**starts, **case} for case in spans]
        estimated = _estimated(bare, description, cases)
        wrong = [(geometry.view, case, sorted(mine ^ _said(task, values, allocation, geometry)))
                 for case, values, mine in zip(spans, cases, estimated)
                 if mine != _said(task, values, allocation, geometry)]
        assert wrong == []
        assert any(each for each in estimated) and not all(each for each in estimated)

    # Two hand-written windows one state scores: they overlap when their radii pass their centers'
    # 3 degrees apart.
    trial = Trial(
        start="between",
        params=[Param("iti", unit="s", low=0.0, start=1.0), Param("acq", unit="s", start=2.0),
                Param("dot", unit="deg", start=0.3), Param("win", unit="deg", start=2.0)],
        windows=[Window("fix", at=(0.0, 0.0), radius=P("win"), on="fix"),
                 Window("near", at=(3.0, 0.0), radius=1.0, on="fix")],
        states=[State("between", go=[On(After(P("iti")), "find")]),
                State("find", enter=[Show(Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=P("dot"))))],
                      go=[On(Entered("fix"), Outcome.CORRECT),
                          On(Entered("near"), Outcome.WRONG_TARGET),
                          On(After(P("acq")), Outcome.NO_FIXATION)])])
    small = Task(structures={"main": trial}, default="main")
    description = drawings.describe(small, viewports_of(RIG, DIRECT), allocation=allocation,
                                    geometry=DIRECT)
    cases = [{"iti": 1.0, "acq": 2.0, "dot": 0.3, "win": win}
             for win in (0.5, 2.0 * (1 - JUST), 2.0 * (1 + JUST), 2.5, 40.0)]
    estimated = _estimated(bare, description, cases)
    wanted = [_said(small, values, allocation, DIRECT) for values in cases]
    assert estimated == wanted
    assert wanted[3] == {("overlapping-windows", "state 'find': 'fix' and 'near'")}
    assert wanted[1] == set()


def test_the_estimates_words_are_plain_and_name_every_code():
    """The estimate's words (`web.DRAWING_WORDS`; the plan's Task 12): marked "estimate", saying
    what it checked and what it does not judge, and one short phrase for each estimated code, with
    no number in it."""
    words = web.DRAWING_WORDS
    assert words.get("estimate") == "estimate, from the layout alone"
    # Its "checked" and "limits" lines, trimmed by the drawings' try-out revision (its Task 5), are
    # held word for word by tests/test_web.py's test_the_trimmed_words_are_the_plans.
    assert words.get("checked", "").startswith("checked: off screen, crowding, gaze windows")
    assert words.get("limits", "").startswith("not judged: whether trials can be completed")
    assert words.get("none_found") == "none of these found"
    assert sorted(words.get("codes", {})) == sorted(ESTIMATED) == sorted(drawings.ESTIMATED)
    for code, phrase in words["codes"].items():
        assert phrase and not any(ch.isdigit() for ch in phrase), code
        assert "nothing to warn of" not in phrase.lower()
