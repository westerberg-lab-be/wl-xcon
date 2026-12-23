"""**The ask for a missing size, in a real browser** (the reward structure plan's Task 11; its
design's §8, item 10, approved by the PI 2026-12-19: "Any signed-in person, warn high"): in the
run's start pre-flight, for each size the task pays that the animal's limits lack
(`Preflight.missing`), its starting value and maximum and *save*, which sends a `link.AddSize` as
the person signed in; a maximum above 10 mL shows its warning and the box that accepts it; once
sent, the pre-flight is taken again. The polished-visuals rule (the PI, 2026-11-20): no text
overlaps or is cut at 1024, 1280 and 1440 wide.

The rig, its fake wl.works and its stand-in dispatch are `test_page_browser`'s (`rig`).
"""

from __future__ import annotations

from test_page_browser import (  # noqa: F401 -- `rig`, a fixture
    ONE_TASK, _between_runs, _checks, _sign_in, rig,
)
from wl_xcon.link import Preflight, PreflightItem

WIDTHS = (1024, 1280, 1440)
#: A size whose name is as long as a person might give one, and a short one.
MISSING = ("jackpot", "reward_big_after_a_long_streak_of_correct_trials_in_the_crowded_block")
ITEMS = (
    PreflightItem("task checks", "pass", "planned.py passes its load-time checks"),
    PreflightItem("reward sizes", "fail",
                  "'jackpot', 'reward_big_after_a_long_streak_of_correct_trials_in_the_crowded_"
                  "block' have no maximum in testmonk's limits (subjects/testmonk/bounds.py), and "
                  "a size is never paid unbounded: a person enters each one's starting value and "
                  "maximum before the run starts"),
    PreflightItem("out of cage", "pass", "out 1:23:45 of 8:00:00"),
)
ROW = '#ask-sizes [data-ask="{}"]'
CHANGE = '#change-sizes [data-ask="{}"]'

#: **What the pre-flight panel cuts or overlaps, measured**: each shown element in it whose content
#: is wider than it is, or whose right edge passes the panel's or the window's; each pair of the
#: ask's shown pieces in one row (each line of its words, each field and each box) whose boxes
#: overlap; and the page scrolling across. Each found as words.
_FLAWS = """() => {
  const found = [];
  const panel = document.querySelector('#pf-panel').getBoundingClientRect();
  const said = (node) => node.tagName.toLowerCase() + ' "' + node.textContent.trim().slice(0, 30) + '"';
  const shown = (node) => { const r = node.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  for (const node of Array.from(document.querySelectorAll('#pf-panel *')).filter(shown)) {
    const rect = node.getBoundingClientRect();
    if (rect.right > panel.right + 0.5 || rect.right > window.innerWidth + 0.5) {
      found.push(said(node) + ' leaves the panel');
    }
    if (node.clientWidth > 0 && node.scrollWidth > node.clientWidth + 1 && node.tagName !== 'INPUT') {
      found.push(said(node) + ' is cut (' + node.scrollWidth + ' px in ' + node.clientWidth + ')');
    }
  }
  const meet = (a, b) => a.left < b.right - 0.5 && b.left < a.right - 0.5 &&
    a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5;
  for (const row of document.querySelectorAll('#ask-sizes [data-ask], #change-sizes [data-ask]')) {
    // Each run of words, by its own box, and each field, box and button.
    const pieces = [];
    const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
    for (let text = walker.nextNode(); text; text = walker.nextNode()) {
      if (!text.textContent.trim() || !shown(text.parentElement)) { continue; }
      const range = document.createRange();
      range.selectNodeContents(text);
      for (const box of range.getClientRects()) {
        pieces.push(['"' + text.textContent.trim().slice(0, 30) + '"', box]);
      }
    }
    for (const node of Array.from(row.querySelectorAll('input, button')).filter(shown)) {
      if (node.tagName === 'BUTTON') { continue; }  // its words are counted above
      pieces.push([said(node), node.getBoundingClientRect()]);
    }
    for (let i = 0; i < pieces.length; i++) {
      for (let j = i + 1; j < pieces.length; j++) {
        if (meet(pieces[i][1], pieces[j][1])) {
          found.push(pieces[i][0] + ' overlaps ' + pieces[j][0]);
        }
      }
    }
  }
  if (document.documentElement.scrollWidth > window.innerWidth) { found.push('the page scrolls across'); }
  return found;
}"""


def _sizes_sent(rig) -> list:
    from wl_xcon.link import AddSize

    return [seen for seen in rig.dispatch.seen if isinstance(seen, AddSize)]


def test_the_form_fits_uncut_at_1024_1280_1440(rig):
    """Each missing size is asked for in the pre-flight, uncut and overlapping nothing at each
    width, its warning shown too. A maximum above 10 mL shows the warning; ticked, *save* sends the
    size, its numbers and the acceptance as the person signed in, and the pre-flight is taken
    again; a size saved under 10 mL sends no acceptance."""
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK, preflight=Preflight(
        "planned.py", ITEMS, missing=MISSING, missing_unit="mL")))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-setup"]')
    long = ROW.format(MISSING[1])
    page.wait_for_selector(f"{long} [data-ask-maximum]:not([disabled])")
    assert page.is_hidden(f"{long} .ask-high"), "no warning before a maximum above 10 mL"
    page.fill(f"{long} [data-ask-value]", "0.4")
    page.fill(f"{long} [data-ask-maximum]", "12")
    page.wait_for_selector(f"{long} .ask-high", state="visible")
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_timeout(100)  # housekeeping: a layout after the resize
        assert page.evaluate(_FLAWS) == [], width
        assert page.is_visible(f"{long} [data-cmd='add_size']"), width

    checks = len(_checks(rig))
    page.check(f"{long} [data-ask-high]")
    page.click(f"{long} [data-cmd='add_size']")
    rig.wait_for(lambda: len(_sizes_sent(rig)) == 1)
    rig.wait_for(lambda: len(_checks(rig)) == checks + 1)
    (sent,) = _sizes_sent(rig)
    assert (sent.name, sent.value, sent.maximum, sent.accept_high) == (MISSING[1], 0.4, 12, True)
    assert sent.by.name == "Jake Westerberg"

    short = ROW.format("jackpot")
    page.fill(f"{short} [data-ask-value]", "0.35")
    page.fill(f"{short} [data-ask-maximum]", "0.5")
    page.wait_for_timeout(1100)  # housekeeping: past the page's double-click hold
    page.click(f"{short} [data-cmd='add_size']")
    rig.wait_for(lambda: len(_sizes_sent(rig)) == 2)
    assert (_sizes_sent(rig)[1].name, _sizes_sent(rig)[1].accept_high) == ("jackpot", False)


def test_the_change_of_an_added_size_fits_uncut_and_sends_the_new_values(rig):
    """The PI's ruling R-E: each size people added is offered on the start page at the values in
    force, uncut and overlapping nothing at 1024, 1280 and 1440 wide, beside the ask for a missing
    one; *save change* sends an `AddSize` naming it with the values typed, as the person signed
    in. A maximum above 10 mL shows its warning, already above it as here."""
    from wl_xcon.link import AddedRow

    added = (AddedRow(MISSING[1], 0.4, 12.0, "mL"), AddedRow("bonus", 0.2, 0.5, "mL"))
    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK, preflight=Preflight(
        "planned.py", ITEMS, missing=("jackpot",), missing_unit="mL", added=added)))
    page = rig.browser_page()
    _sign_in(page)
    page.click('label[for="t-setup"]')
    long = CHANGE.format(MISSING[1])
    page.wait_for_selector(f"{long} [data-ask-maximum]:not([disabled])")
    assert page.input_value(f"{long} [data-ask-value]") == "0.4"
    assert page.input_value(f"{long} [data-ask-maximum]") == "12"
    assert page.is_visible(f"{long} .ask-high")
    assert page.is_hidden(f"{CHANGE.format('bonus')} .ask-high")
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_timeout(100)  # housekeeping: a layout after the resize
        assert page.evaluate(_FLAWS) == [], width
        assert page.is_visible(f"{long} [data-cmd='add_size']"), width

    bonus = CHANGE.format("bonus")
    page.fill(f"{bonus} [data-ask-value]", "0.3")
    page.click(f"{bonus} [data-cmd='add_size']")
    rig.wait_for(lambda: len(_sizes_sent(rig)) == 1)
    (sent,) = _sizes_sent(rig)
    assert (sent.name, sent.value, sent.maximum, sent.accept_high) == ("bonus", 0.3, 0.5, False)
    assert sent.by.name == "Jake Westerberg"
