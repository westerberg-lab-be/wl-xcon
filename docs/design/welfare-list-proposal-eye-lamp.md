# Proposed for the welfare list: the lamp at the animal's eye

**A proposal of 2026-12-26 (XC-958), not approved.** Nothing here is in `tests/welfare_manifest.json`. The PI decides
whether it joins, after reviewing the code as built.

| Item | What goes wrong if it changes by mistake |
|---|---|
| `wl_xcon/eyelamp.py`, whole | It is the rule: when the lamp may be lit, what darkens it and when, and the one door to the tracker |
| `wl_xcon/xgazelink.py`, whole | A release or an End pressed in a trial waits for the trial to end |
| `xgaze.Tracker.turn` | What was left lit from before a restart is not looked at; a press is not taken in |
| `Service._tracker_opened` | The form's head goes as a person's word of now after a far departure's question |
| `link._confirmed` | A click counts for what holds now, not for what its page showed |
| `service.run` and `service._go_dark` | A start that fails leaves a lamp lit |

**Why the list is this short.** A request that could light a lamp leaves only through `eyelamp.Wire.ask`, which judges it by
what it says and lets it through only on a pass made for exactly that request, once, and good for 5 s
(`Permission.lets`). For the lamp at the eye the pass is made in the same step as the permission (`Permission.give`), and
only from a click compared with what has happened since its page was drawn (`Gate._clicked`). The click's number is made
where the person's request is read (`link._confirmed`, a `PageShown`), and a plain number is refused.

**What has been shown, and no more:** 16 ways round the door (`tests/test_xgaze.py::test_no_way_round_lights_a_lamp`) and the
review's 11 light nothing. The same review found two mistakes of one line outside this list that did light the lamp: the head of
a far departure's form sent although a question had been asked, and a click answered with what holds now instead of what its page
showed. Both now light nothing (`test_a_far_departures_click_reaches_nothing_that_could_light`,
`test_a_number_that_no_request_carried_is_no_click`). It is not shown that no other mistake in `xgaze.py`, `service.py` or
`link.py` could.

**What the door does not guard against:** code that means to get round it, such as writing to `Permission._held`, or a wire
that is not built on `eyelamp.Wire`. Nor does it guard against code that makes a `PageShown` of its own; a test finds one anywhere in the
program (`test_what_a_page_showed_is_made_where_its_request_is_read_and_nowhere_else`).

**For the PI with it: how long may the lamp stay lit after a restart of `wlx taskd` with nobody saying that the head is still
fixed** (`--eye-lamp-limit`)? 10 minutes as proposed, or no limit. Whether the eye lamp goes off by itself, in each case:

| What happens | With 10 minutes | With no limit |
|---|---|---|
| `wlx taskd` is restarted and nobody answers | 10 min from the first start | never |
| A start fails, or waits for a demo | off only if this computer's last word is "fixed", unreadable, or a release that was never confirmed | the same |
| A start hangs | 10 min from each start | never |
| A release was not confirmed, then a restart | the release is sent again | the release is sent again |
| Started without `--eye-tracker` | never; a warning on the terminal and on every page | never; the same warning |
| The last word cannot be read or written at a restart | yes | yes |
| wl-xcon is gone for good | no | no |
| Ctrl-C, or `wlx taskd` is killed | no | no |
| Running, the head confirmed, nobody there | no | no |
| A person closes the session at the eye tracker, or pulls the plug | yes | yes |
| The box loses power, or restarts a third time in 10 min | yes | yes |
| wl-xgaze, or its link to the box, is silent for 60 s | yes | yes |

The 10 minutes are counted from the first start after the lamp was lit. If the computer restarts before any start has begun the
count, that first start gives the whole 10 minutes; if it restarts after, no time is left.
