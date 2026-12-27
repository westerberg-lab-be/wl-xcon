"""**The eye tracker on the console** (XC-958; `web._tracker`): its lamps, its questions with nothing
chosen, and one whole path -- the page's own command bodies, read by `wlx serve`, sent as the link
sends them, acted on by `wlx taskd` against the stand-in, and shown again. In a browser:
`test_page_browser`'s tests of the same name."""

from __future__ import annotations

import re
from dataclasses import replace

import pytest

from _bounds import bounded  # noqa: F401 -- holds for every test here
from _frames import frame, idle, tracker, view
from test_service import BY, _end, _open, _step
from test_xgaze_service import opened, quick, until  # noqa: F401 -- `quick` is a fixture
from wl_xcon import link, serve, web
from wl_xcon.link import Question
from wl_xcon.xgazesim import Simulated


def shown(over=None, *, base=frame, pane="tracker", **fields):
    return web.fragments(replace(base(), tracker=over or tracker(**fields)), view(can_write=True))[pane]


def acts(html: str) -> list:
    return re.findall(r'data-act="(\w+)"(?: data-eye="(\w+)")?', html)


def words(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_each_lamp_by_itself_and_never_off_when_it_is_not_known():
    said = words(shown())
    assert "Eye lamp on level 3.25 W/m²" in said and "Head head-fixed" in said
    assert "Behavior lamps off" in said and "Behavior video on" in said
    gone = shown(answers=False, silent_why="no answer came", head="not known", eye_lamp="not known",
                 level_w_m2=None, behavior_lamps="not known", behavior_video="not known",
                 may_be_on=True)
    assert "Eye lamp not known" in words(gone) and "Behavior lamps not known" in words(gone)
    assert '<span class="pill neutral">' not in gone, "nothing here reads as off"
    assert "The lamps may still be on." in gone and "no answer came" in gone


def test_a_rig_with_no_tracker_shows_nothing_of_it():
    for made in (frame(), idle(), None):
        panes = web.fragments(made, view(can_write=True))
        assert [panes[k] for k in ("tracker", "tracker-wait", "dn-tracker", "dn-tracker-wait")] == [
            ""] * 4


def test_the_lamps_as_the_page_says_them_once_it_has_lost_the_rig():
    lit = lambda **f: re.search(r'data-lit="(\w*)"', shown(**f)).group(1)  # noqa: E731
    assert lit() == "on" and lit(eye_lamp="off", behavior_lamps="on") == "on"
    assert lit(eye_lamp="not known") == "maybe" and lit(eye_lamp="off") == ""
    assert lit(session="", phase="", eye_lamp="off") == "" and lit(session="", phase="") == "on"


def test_going_on_without_eyes_only_where_it_is_allowed():
    assert acts(shown()) == [("released", "")]
    refused = dict(question="choose", phase="choose", said="The drive is full.", may_release=False)
    assert acts(shown(**refused)) == [("fixed", ""), ("free", ""), ("restart", "")]
    assert ("without_eyes", "") in acts(shown(**refused, may_go_without=True))
    assert "The drive is full." in shown(**refused) and "No run starts until you choose" in shown(**refused)
    checked = acts(shown(**refused | dict(must_check=True, may_fix=False, may_free=False)))
    assert checked == [("check", ""), ("restart", "")]


def test_box_memory_has_no_try_again():
    html = shown(question="head", may_fix=False, may_free=False, may_go_without=True)
    assert acts(html) == [("released", ""), ("without_eyes", "")] and "try again" not in html


def test_an_eye_in_doubt_is_a_persons_choice_for_that_eye():
    html = shown(doubted=("left",))
    assert acts(html)[1:] == [("start_eye", "left"), ("go_on_unmatched", "left")]
    assert acts(shown(doubted=("left",), not_looked_for="the head is free")) == [("released", "")]


def test_warnings_and_the_wait_are_shown_and_escaped():
    html = shown(warnings=("<b>low</b>", "the box restarts"), warning_codes=("", "box_restarts"))
    assert "&lt;b&gt;low" in html and "the box restarts" in html
    assert "for 1:05" in shown(waited_s=65.0, pane="tracker-wait")
    checking = shown(check="running", check_s=7.0, pane="tracker-wait")
    assert "0:07" in checking


def test_no_button_is_redrawn_by_the_wait():
    one, two = (tracker(check="running", check_s=s, waited_s=s) for s in (1.0, 2.0))
    assert shown(one) == shown(two)
    assert shown(one, base=idle, pane="dn-tracker") == shown(two, base=idle, pane="dn-tracker")


@pytest.mark.parametrize(("check", "act"), [
    ("", "check"), ("running", "stop_check"), ("failed", "check"), ("stopped", "check")])
def test_the_dialogs_check(check, act):
    html = shown(base=idle, pane="dn-tracker", session="", phase="", eye_lamp="off", check=check,
                 check_why="The left eye's counts do not match.")
    assert acts(html) == [(act, "")] and f'data-check="{check}"' in html and "Lamps" not in html
    assert "The lamps may still be on." in shown(base=idle, pane="dn-tracker", may_be_on=True)


def test_a_far_departures_question_says_the_head_is_asked_again():
    asked = Question(mark="departure", said="far", at=0.0, answers=("confirm", "amend"), session_id="")
    for told in (tracker(), None):
        html = web.fragments(replace(idle(), question=asked, tracker=told),
                             view(can_write=True))["banners"]
        assert (web._e(web.HEAD_ASKED_AGAIN) in html) is (told is not None)


def test_after_a_restart_the_page_asks_whether_the_head_is_still_fixed():
    html = shown(question="still", said="It was started again.", changes=9, dark_in_s=125.0)
    assert acts(html)[-2:] == [("fixed", ""), ("free", "")] and 'data-confirmed="9"' in html
    assert "Is the head still fixed?" in html and web.STILL_FIXED in html
    left = shown(pane="tracker-wait", dark_in_s=125.0)
    assert "2:05" in left and "still fixed" in left
    both = shown(pane="tracker-wait", dark_in_s=125.0, waited_s=3.0)
    assert "2:05" in both and "0:03" in both


def test_what_is_wrong_on_our_side_is_an_alert():
    html = shown(faults=("The word was not kept.", "Nobody said."))
    assert html.count('class="banner crit"') == 2 and "The word was not kept." in html


def test_the_dialog_gives_back_what_it_showed():
    assert 'data-changes="9"' in shown(base=idle, pane="dn-tracker", changes=9)


#: **What each button says, and the one word it sends.** A button that said *free* and sent "fixed" lit
#: a lamp in the review of 2026-12-26: nothing after the page can tell that from a person's own word.
SAYS = {
    "The head is fixed: I have looked": "fixed", "The head is still fixed: I have looked": "fixed",
    "The head is free": "free", "The head is released": "released",
    "Go on without eye tracking": "without_eyes", "Start the tracker again": "restart",
    "Check the eye cameras": "check", "Check": "check", "Check again": "check", "Stop waiting": "stop_check",
    "Start the left eye again": "start_eye", "Start the right eye again": "start_eye",
    "Go on with the left eye unmatched": "go_on_unmatched",
    "Go on with the right eye unmatched": "go_on_unmatched", "The lamp is off": "said_off",
    "Close it without marking it finished": "close_unfinished",
}


def test_each_button_sends_exactly_what_it_says():
    import itertools

    found, places = {}, set()
    flags = ("may_fix", "may_free", "may_go_without", "must_check", "eyes_back", "answers", "may_release")
    for question, check, lit in itertools.product(
            ("", "choose", "head", "still"), ("", "running", "passed", "failed", "stopped"), ("on", "off")):
        for given in itertools.product((False, True), repeat=len(flags)):
            told = tracker(question=question, check=check, eye_lamp=lit, doubted=("left", "right"), changes=9,
                           **dict(zip(flags, given)))
            for base, panes in ((frame, ("tracker",)), (idle, ("dn-tracker", "standing"))):
                if base is idle and any(given):
                    continue  # What these say is not in its panes.
                shows = web.fragments(replace(base(), tracker=told, lamp_left="It may be on."),
                                      view(can_write=True)) if base is idle else {
                    "tracker": web._tracker(replace(told, close_refused="Refused.", may_close_unfinished=lit == "on"),
                                            view(can_write=True))}
                for pane in panes:
                    for said in re.finditer(r"<button([^>]*)>([^<]*)</button>", shows[pane]):
                        sent = re.search(r'data-act="(\w+)"', said[1])[1]
                        confirmed = re.search(r'data-confirmed="(\d+)"', said[1])
                        eye = re.search(r'data-eye="(\w+)"', said[1])
                        assert (sent == "fixed") == (confirmed is not None), said[0]
                        assert eye is None or f"the {eye[1]} eye" in said[2], said[0]
                        found.setdefault(said[2], set()).add(sent)
                        places.add((question, said[2]))
    assert found == {words: {act} for words, act in SAYS.items()}
    assert {question for question, words in places if words == "The head is free"} >= {
        "choose", "head", "still"}
    assert set(SAYS.values()) == set(link.TRACKER_ACTS)


# ---- the whole path ----


def pressed(html: str, act: str) -> link.TrackerCommand:
    """The button's press as the page posts it, read by `wlx serve` and carried by the link."""
    assert act in [name for name, _ in acts(html)], acts(html)
    eye = dict(acts(html)).get(act)
    body = {"kind": "tracker", "act": act} | ({"eye": eye} if eye else {})
    shown_as = re.search(rf'data-act="{act}"[^>]* data-confirmed="(\d+)"', html)
    if shown_as:
        body["confirmed"] = int(shown_as.group(1))
    made = serve.parse_command(body, BY)
    return link._decode_command(link._encode_command(made))


def test_from_the_page_to_the_lamp_and_back(tmp_path):
    sim = Simulated()
    sim.refuse["open"] = ["drive_silent"]
    service, sim = opened(tmp_path, sim)
    page = lambda f: web.fragments(f, view(can_write=True))["tracker"]  # noqa: E731
    first = page(_step(service))
    assert "Eye lamp off" in words(first) and "The drive for the video does not answer" in first
    lit = until(service, lambda f: f.tracker.eye_lamp == "on", commands=[pressed(first, "fixed")])
    assert "Eye lamp on" in words(page(lit)) and "Head head-fixed" in words(page(lit))
    dark = until(service, lambda f: f.tracker.eye_lamp == "off",
                 commands=[pressed(page(lit), "released")])
    assert "Head head free" in words(page(dark)) and "not looked for" in page(dark)
    assert "released" not in [name for name, _ in acts(page(dark))]
    _step(service, _end())
    until(service, lambda f: sim.names("close"))
    assert [name for name, _ in sim.asked if name in ("open", "head", "close")] == [
        "open", "open", "head", "head", "close"]


def test_a_session_the_tracker_will_not_finish_is_closed_from_the_page(tmp_path):
    """`open` and `close` refused for a reason that this console has no word for: the whole sentence is on
    the page each time, and the session is closed with the button there."""
    why = "A file in this session's folder is of a version not known here. " * 8 + "END"
    page = lambda f: web.fragments(f, view(can_write=True))["tracker"]  # noqa: E731
    sim = Simulated()
    sim.odd = why
    service, sim = opened(tmp_path, sim)
    first = _step(service)
    assert web._e(why) in page(first)
    sim.odd = ""
    until(service, lambda f: sim.eye_lamp, commands=[pressed(page(first), "fixed")])
    sim.odd, sim.recorded = why, False
    _step(service, _end())
    refused = until(service, lambda f: f.tracker.may_close_unfinished and not sim.eye_lamp)
    assert isinstance(refused, link.Idle) and web._e(why) in page(refused) and sim.held is not None
    until(service, lambda f: sim.held is None and not f.tracker.close_refused,
          commands=[pressed(page(refused), "close_unfinished")])
    assert sim.names("close")[-1]["over"] is False


def test_the_dialogs_open_sends_the_head_it_says(tmp_path):
    for deployment, head in (("rig_fixed", "fixed"), ("rig_chaired", "free")):
        body = {"kind": "open", "session_id": "", "animal": "testmonk", "deployment": deployment,
                "view": "direct", "session_kind": "training", "departure": "now",
                "delivered_today": 0.0, "answer": None, "amend_to": None, "amend_reason": "",
                "accepted": [list(one) for one in _open().accepted], "demo": False, "systems": [],
                "confirmed": 12}
        made = serve.parse_command(body, BY)
        assert (made.deployment, made.confirmed) == (deployment, 12)
        assert link._decode_command(link._encode_command(made)) == made
        _, sim = opened(tmp_path / deployment, deployment=made.deployment)
        assert sim.names("open")[0]["head"] == head
