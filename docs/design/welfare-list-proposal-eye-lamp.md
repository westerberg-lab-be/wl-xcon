# The lamp at the animal's eye: the PI's welfare review of 2026-12-26

**A record, closed: nothing here waits for an answer** (XC-958). The PI reviewed the code as built (`b87c1ae7`) and decided, asked
in the UI on 2026-12-26:

1. **The lamp's rules as built are approved.** A pause because the eyes cannot be tracked has no time limit.
2. **After a restart with nobody answering, the lamp goes off after 10 minutes**, and each rig can set another time
   (`--eye-lamp-limit`). For a wl-xcon that is gone for good, "stay on until closed" stands (2026-12-25).
3. **Any named person may confirm that the head is fixed**, from any console.
4. **The protected list: proposed and declined.** None of the parts below is on it, or in `tests/welfare_manifest.json`.

**A real eye tracker, its box and its lamps must be tried before the first animal (XC-1000).** All of it was tested on a
stand-in, a program that answers as the contract says. No real eye tracker and no eye box have
been connected, nobody has seen a lamp light or go dark on a command of this code, and how long the box takes for either has not
been measured.

**Changed after the review, on the same day, and not part of what it was shown:** an End sent `close` alone, so where the eye
tracker refused it, or did not answer, the eye lamp stayed lit until a person pressed *The head is released*. Now an End sends
"free" first, every time, and `close` after it. That is what the PI approved: ending the session turns the lamp off at once,
even in the middle of a trial, and wl-xcon repeats this until the eye tracker confirms it
(`test_an_end_turns_the_eye_lamp_off_first_whatever_becomes_of_the_close`). Nothing that lights a lamp changed.

**What was proposed for the list, and declined:**

| Item | What goes wrong if it changes by mistake |
|---|---|
| `wl_xcon/eyelamp.py`, whole | It is the rule: when the lamp may be lit, what darkens it and when, and the one door to the tracker |
| `wl_xcon/xgazelink.py`, whole | A release or an End pressed in a trial waits for the trial to end |
| `xgaze.Tracker.turn` | What was left lit from before a restart is not looked at; a press is not taken in |
| `Service._tracker_opened` | The form's head goes as a person's word of now after a far departure's question |
| `link._confirmed` | A click counts for what holds now, not for what its page showed |
| `service.run`, `service._go_dark`, `service._darkened`, `service._lamp_time`, `xgaze.time_left` | A start that fails or hangs leaves a lamp lit |

**Why the proposal was this short.** A request that could light a lamp leaves only through `eyelamp.Wire.ask`, which judges it by
what it says and lets it through only on a pass made for exactly that request, once, and good for 5 s
(`Permission.lets`). For the lamp at the eye the pass is made in the same step as the permission (`Permission.give`), and
only from a click compared with what has happened since its page was drawn (`Gate._clicked`). The click's number is made
where the person's request is read (`link._confirmed`, a `PageShown`), and a plain number is refused.

**What has been shown, and no more:** 16 ways round the door (`tests/test_xgaze.py::test_no_way_round_lights_a_lamp`) and the
review's 11 light nothing. The same review found two mistakes of one line outside this list that did light the lamp: the head of
a far departure's form sent although a question had been asked, and a click answered with what holds now instead of what its page
showed. Both now light nothing (`test_a_far_departures_click_reaches_nothing_that_could_light`,
`test_a_number_that_no_request_carried_is_no_click`). **It is not shown for any mistake in `web.py`, `link.py`, `xgaze.py` or
`service.py`.** In `web.py`, a button *The head is free* that sent "fixed" did light a lamp: nothing after the page can tell that
from a person's own word. So a test holds each button to the one word it says
(`tests/test_xgaze_page.py::test_each_button_sends_exactly_what_it_says`), and another the form's choice of the head
(`test_the_form_says_of_the_head_exactly_what_was_chosen`).

**Mistakes outside the list can also keep a lamp lit.** On the ordinary way of a command, which waits for a trial to end:
`Service._tracker_close`, `Tracker.close` and `Tracker.released`. A press of *The head is released*, *The head is free* or End
on the console goes a second, direct way too (`xgazelink`), and darkens all the same. So none of the three was proposed: each of
them matters only where the direct way has failed as well.

**What the door does not guard against:** code that means to get round it, such as writing to `Permission._held`, or a wire
that is not built on `eyelamp.Wire`. Nor does it guard against code that makes a `PageShown` of its own; a test finds one anywhere in the
program (`test_what_a_page_showed_is_made_where_its_request_is_read_and_nowhere_else`).

**Whether the eye lamp goes off by itself**, with the 10 minutes decided, and on a rig that sets no limit:

| What happens | With 10 minutes | With no limit |
|---|---|---|
| `wlx taskd` is restarted and nobody answers | 10 min from the first start | never |
| The computer restarts, then `wlx taskd` | at once if an earlier start had begun the count, else 10 min from this start | never |
| A start fails, or waits for a demo | told again until it is confirmed (a failed start ends only then, or with Ctrl-C, or after 60 s where no terminal shows it), but only if this computer's last word is "fixed", unreadable, or a release that was never confirmed | the same |
| A start hangs | 10 min from the first start, at once if a release was never confirmed; told again until the eye tracker confirms it | never; the same if a release was never confirmed |
| A release was not confirmed, then a restart | the release is sent again | the release is sent again |
| Started without `--eye-tracker` | never; a warning on the terminal and on every page | never; the same warning |
| The last word cannot be read or written at a restart | yes | yes |
| wl-xcon is gone for good | no | no |
| Ctrl-C, or `wlx taskd` is killed | no | no |
| Running, the head confirmed, nobody there | no | no |
| A person closes the session at the eye tracker, or pulls the plug | yes | yes |
| The box loses power, or restarts a third time in 10 min | yes | yes |
| wl-xgaze, or its link to the box, is silent for 60 s | yes | yes |

**The 10 minutes are counted from the first start of `wlx taskd` with `--eye-tracker` after the lamp was lit, and the count,
once begun, never gets longer.** A start without `--eye-tracker` begins no count, and only warns. If the computer restarts
before any start has begun it, the first start after that gives the whole 10 minutes. If it restarts after, no time is left, and
the next start sends "free" at once. Until 2026-12-26 that was not so, twice: a start soon after the computer's own went by the
clock that can be set, and starts that hung counted 10 minutes each. A series of either could keep the lamp lit for ever.

**The warning without `--eye-tracker`** is left out only where the release was confirmed, or while a running `wlx taskd` holds
the lamp lit by a person's word; one that is only starting, or that failed and still tries to darken it, does not count. It ends
when a person says, under their name, that the lamp is off, or once a later start with the eye tracker confirms it. It has two
gaps (XC-976): the last word of another account of the computer is not seen, and a program that uses the eye tracker as this one
starts may be killed later, which only the next start says.
