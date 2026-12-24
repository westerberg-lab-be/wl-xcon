"""The fixture library's first paradigm (`tests/test_library_load.py`)."""

from wl_xcon.library import Paradigm

PARADIGM = Paradigm(
    name="alpha",
    title="Alpha",
    summary="The fixture library's first paradigm.",
    description="Home of the fixture task `one`.",
    designed_by=("The lab",),
    design_documents=("wl-xcon:tests/test_library_load.py",),
)
