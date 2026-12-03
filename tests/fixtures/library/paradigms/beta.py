"""The fixture library's second paradigm (`tests/test_library_load.py`)."""

from wl_xcon.library import Paradigm

PARADIGM = Paradigm(
    name="beta",
    title="Beta",
    summary="The fixture library's second paradigm.",
    description="Home of the fixture task `two`; `one` is also in it.",
    designed_by=("The lab",),
    design_documents=("wl-xcon:tests/test_library_load.py",),
)
