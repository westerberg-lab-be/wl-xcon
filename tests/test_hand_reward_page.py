"""**The list beside *give reward*, in a real browser** (the reward structure plan's Task 10; its
design's §11, item 8, approved by the PI 2026-12-19): each size the rig says a press may name
(`Telemetry.hand_sizes`), with its amount now, one tap away beside the button, held with it while a
press is on its way, and gone while trials run. The polished-visuals rule (the PI, 2026-11-20): no
text overlaps or is cut at 1024, 1280 and 1440 wide.

The rig, its fake wl.works and its stand-in dispatch are `test_page_browser`'s (`rig`).
"""

from __future__ import annotations

import threading
import time

from _frames import frame
from test_page_browser import REWARD, WAIT_S, _rewards, _sign_in, rig  # noqa: F401 -- `rig`, a fixture
from wl_xcon.link import HandSize

WIDTHS = (1024, 1280, 1440)
PAUSED_AT = 1_700_000_030.0
#: A size whose name is as long as a person might give one, and two short ones.
SIZES = (HandSize("jackpot", 0.35, False),
         HandSize("reward_big_after_a_long_streak_of_correct_trials", 0.4, True),
         HandSize("reward_small", 0.05, False))
SAID = ["jackpot 0.35 mL", "reward_big_after_a_long_streak_of_correct_trials 0.4 mL · capped",
        "reward_small 0.05 mL"]
LISTED = "#controls .hand-sizes [data-size]"
BUTTON = '#controls > [data-cmd="reward"]'

#: **What the bar cuts or overlaps, measured**: each shown element in the control bar whose content
#: is wider than it is, or whose right edge passes the bar's or the window's; each pair of the
#: bar's shown controls (its buttons and its words) whose boxes overlap; and the page scrolling
#: across. Each found as words.
_FLAWS = """() => {
  const found = [];
  const bar = document.querySelector('#bar').getBoundingClientRect();
  const said = (node) => node.tagName.toLowerCase() + ' "' + node.textContent.trim().slice(0, 30) + '"';
  const shown = (node) => { const r = node.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const controls = Array.from(document.querySelectorAll('#controls *')).filter(shown);
  for (const node of controls) {
    const rect = node.getBoundingClientRect();
    if (rect.right > bar.right + 0.5 || rect.right > window.innerWidth + 0.5) {
      found.push(said(node) + ' leaves the bar');
    }
    if (node.clientWidth > 0 && node.scrollWidth > node.clientWidth + 1) {
      found.push(said(node) + ' is cut (' + node.scrollWidth + ' px in ' + node.clientWidth + ')');
    }
  }
  const pieces = controls.filter((node) => node.matches('button, .nm'))
    .concat(Array.from(document.querySelectorAll('.barline > *')).filter(shown)
      .filter((node) => node.id !== 'controls'));
  const meet = (a, b) => a.left < b.right - 0.5 && b.left < a.right - 0.5 &&
    a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5;
  for (let i = 0; i < pieces.length; i++) {
    for (let j = i + 1; j < pieces.length; j++) {
      if (pieces[i].contains(pieces[j]) || pieces[j].contains(pieces[i])) { continue; }
      if (meet(pieces[i].getBoundingClientRect(), pieces[j].getBoundingClientRect())) {
        found.push(said(pieces[i]) + ' overlaps ' + said(pieces[j]));
      }
    }
  }
  if (document.documentElement.scrollWidth > window.innerWidth) { found.push('the page scrolls across'); }
  return found;
}"""


def _listed(page) -> list[str]:
    return page.eval_on_selector_all(LISTED, "buttons => buttons.map((b) => b.textContent)")


def test_the_list_beside_the_button_shows_each_size_and_amount_uncut_at_1024_1280_1440(rig):
    """Paused, the bar lists each size with its amount, a capped one saying so, beside *give
    reward*, uncut and overlapping nothing at each width; a press of one sends its size and holds
    every hand-reward button until the answer, and *give reward* still sends none. While trials
    run the list stays, as the button is live (the PI's ruling R-A, 2026-12-21); in a frame of no
    phase, before a run, where the rig gives none, the list is gone and the button greyed."""
    rig.hub.offer(frame(paused_at=PAUSED_AT, hand_sizes=SIZES))
    page = rig.browser_page()
    _sign_in(page)
    page.wait_for_selector(LISTED)
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": 800})
        page.wait_for_timeout(100)  # housekeeping: a layout after the resize
        assert _listed(page) == SAID, width
        assert page.evaluate(_FLAWS) == [], width
        assert page.is_visible(f'{LISTED}[data-size="reward_small"]'), width

    rig.wait_for(lambda: not page.is_disabled(f'{LISTED}[data-size="jackpot"]'))
    rig.dispatch.gate = threading.Event()
    page.click(f'{LISTED}[data-size="jackpot"]')
    rig.wait_for(rig.dispatch.entered.is_set)
    held = page.eval_on_selector_all('#controls [data-cmd="reward"]',
                                     "buttons => buttons.map((b) => b.disabled)")
    assert held and all(held), "every hand-reward button is held while the press is on its way"
    rig.dispatch.gate.set()
    rig.wait_for(lambda: not page.is_disabled(BUTTON))
    assert [reward.size for reward in _rewards(rig)] == ["jackpot"]

    time.sleep(1.1)  # housekeeping: past the page's REWARD_HOLD_MS, so the next click is a press
    page.click(BUTTON)
    rig.wait_for(lambda: len(_rewards(rig)) == 2)
    assert [reward.size for reward in _rewards(rig)] == ["jackpot", None]

    rig.hub.offer(frame(hand_sizes=SIZES))
    page.wait_for_timeout(300)  # housekeeping: the running frame drawn
    assert _listed(page) == SAID, "the list stays while trials run"
    assert not page.is_disabled(REWARD)

    rig.hub.offer(frame(hand_sizes=SIZES, phase=""))
    end = time.monotonic() + WAIT_S
    while page.query_selector(LISTED) is not None and time.monotonic() < end:
        page.wait_for_timeout(50)
    assert page.query_selector(LISTED) is None, "no list where the rig gives no hand reward"
    assert page.is_disabled(REWARD)
