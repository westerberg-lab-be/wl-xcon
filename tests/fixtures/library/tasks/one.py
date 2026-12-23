"""**One**: a fixture task of the fixture library (`tests/test_library_load.py`), showing the shared
dot and its twin until the time to show them runs out."""

from parts import twin
from parts.dot import DOT, LUMINANCE, SIZE
from wl_xcon.task import After, On, Outcome, P, Param, Show, State, Task, Trial

looking = Trial(
    start="show",
    view="either",
    params=[LUMINANCE, SIZE, twin.OFFSET, Param("show_for", unit="s", low=0.0, start=1.0)],
    states=[
        State("show", enter=[Show(DOT), Show(twin.TWIN)],
              go=[On(After(P("show_for")), Outcome.CORRECT)]),
    ],
)

TASK = Task(
    structures={"looking": looking},
    default="looking",
    name="one",
    title="One",
    home="alpha",
    also_in=("beta",),
)
