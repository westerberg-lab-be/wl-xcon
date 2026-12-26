# Proposed for the welfare list: the lamp at the animal's eye

**A proposal of 2026-12-26 (XC-958), not approved.** Nothing here is in `tests/welfare_manifest.json`. The PI decides
whether it joins, after reviewing the code as built.

| Item | What goes wrong if it changes by mistake |
|---|---|
| `wl_xcon/eyelamp.py`, whole | It is the rule: when the lamp may be lit, what darkens it and when, and the one door to the tracker |
| `wl_xcon/xgazelink.py`, whole | A release or an End pressed in a trial waits for the trial to end |
| `xgaze.Tracker.turn` | What was left lit from before a restart is not looked at; a press is not taken in |
| `Service._tracker_opened` | The form's head goes as a person's word of now after a far departure's question |
| `service.run` and `service._go_dark` | A start that fails leaves a lamp lit |

**Why the list is this short.** A request that could light a lamp leaves only through `eyelamp.Wire.ask`, which judges it by
what it says and lets it through only on a pass made for exactly that request, once, and good for 5 s
(`Permission.lets`). For the lamp at the eye the pass is made in the same step as the permission (`Permission.give`), and
only from a click compared with what has happened since its page was drawn (`Gate._clicked`). So a mistake in the rest of
`xgaze.py` or `service.py` can keep a lamp dark or show a wrong sentence, but does not light one:
`tests/test_xgaze.py::test_no_way_round_lights_a_lamp` tries it in 16 ways.

**What the door does not guard against:** code that means to get round it, such as writing to `Permission._held`, or a wire
that is not built on `eyelamp.Wire`.

**For the PI with it:** how long the lamp may stay lit after a restart of `wlx taskd` with nobody saying that the head is
still fixed (`--eye-lamp-limit`): 10 minutes as proposed, or no limit.
