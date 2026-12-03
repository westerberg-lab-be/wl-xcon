"""What the fixture library is designing (`tests/test_library_load.py`)."""

from wl_xcon.library import Designing

DESIGNING = (
    Designing(level="task", name="three", title="Three",
              design_documents=("wl-xcon:tests/test_library_load.py",), home="alpha"),
    Designing(level="config", name="bright", title="Bright", task="one",
              design_documents=("wl-xcon:tests/test_library_load.py",)),
)
