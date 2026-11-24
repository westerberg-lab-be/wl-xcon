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
