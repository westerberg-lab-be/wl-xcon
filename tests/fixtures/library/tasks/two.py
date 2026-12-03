"""**Two**: a fixture task of the fixture library (`tests/test_library_load.py`), showing the shared
dot alone until the time to show it runs out."""

import parts.dot
from wl_xcon.task import After, On, Outcome, P, Param, Show, State, Task, Trial

looking = Trial(
    start="show",
    view="either",
    params=[parts.dot.LUMINANCE, parts.dot.SIZE, Param("show_for", unit="s", low=0.0, start=1.0)],
    states=[
        State("show", enter=[Show(parts.dot.DOT)],
              go=[On(After(P("show_for")), Outcome.CORRECT)]),
    ],
)

TASK = Task(
    structures={"looking": looking},
    default="looking",
    name="two",
    title="Two",
    home="beta",
)
