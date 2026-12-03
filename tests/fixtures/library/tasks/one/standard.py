"""The fixture task `one`'s standard config (`tests/test_library_load.py`)."""

from wl_xcon.library import Config

STANDARD = Config(
    name="standard",
    task="one",
    title="Standard",
    purpose="A dimmer dot than the task's own start.",
    settings={"dot_luminance": 30.0},
    designed_by=("The lab",),
)
