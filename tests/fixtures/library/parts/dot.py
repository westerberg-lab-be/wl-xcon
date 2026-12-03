"""**The fixture library's dot** (`tests/test_library_load.py`): one stimulus and the two settings
it is drawn with, shared by the fixture tasks `one` and `two`, so a fix to it moves both their
versions and a comment moves neither."""

from wl_xcon.photometry import Gray
from wl_xcon.task import Disc, P, Param, Stimulus

#: The dot's light, a console setting; its start is the value the version test changes.
LUMINANCE = Param("dot_luminance", unit="cd/m2", low=0.0, high=80.0, start=40.0)
#: The dot's size, a console setting.
SIZE = Param("dot_size", unit="deg", low=0.1, high=2.0, start=0.3)

DOT = Stimulus("dot", at=(0.0, 0.0),
               looks=Disc(size=P("dot_size"), color=Gray(P("dot_luminance"))))
