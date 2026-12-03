"""**The fixture library's twin** (`tests/test_library_load.py`): a second dot, drawn as `dot`
draws its own, so a part imports a part and the two share one `dot` within a load."""

from parts import dot
from wl_xcon.task import P, Param, Stimulus

#: How far right of the dot its twin sits, a console setting.
OFFSET = Param("twin_x", unit="deg", low=-10.0, high=10.0, start=5.0)

TWIN = Stimulus("twin", at=(P("twin_x"), 0.0), looks=dot.DOT.looks)
