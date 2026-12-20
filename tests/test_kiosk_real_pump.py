"""**A kiosk on its real pump is refused until wl-touchtrain's protocol 2 is built in** (XC-746; the
PI, 2026-12-19: "Merge, real kiosk pump refuses").

The USB bridge paces a kiosk's doses by a timer, which can overrun wl-juicer's queue of 15 doses
(the PI held the kiosk's merge for it on 2026-12-14), until wl-touchtrain's protocol 2 paces them by
the pump's witness line. Until then:

- **a kiosk session on the bridge, its real pump, is refused as it opens** (`Service._route`), in a
  sentence naming what it waits for and the backlog item, before its pump is built, the sync box is
  asked or anything is written, so no frame reaches the bridge and its dose line is never armed;
- **a kiosk found open as such a service starts restarts held** (`Service._restart_kiosk`): it takes
  no trial and gives no dose, and its dose line is never armed;
- **the simulated kiosk and the demo kiosk open and dose as before**: their pumps give nothing.

Each through the service's own path, `Service.step` over the link, as the page sends, never the
guard alone. The bridge is `tests/_bridge.py`'s simulated cable and board, on the simulated cage's
clock (`tests/_cage.py`).
"""

from __future__ import annotations

import _cage
from _bridge import on_cage
from _rig import PATH as RIG_FILE
from _rig import RIG
from test_bridge import _until
from test_kiosk_demo import TARGET
from test_kiosk_demo import _kiosk as _demo_kiosk
from test_kiosk_demo import _log as _demo_log
from test_kiosk_demo import _open as _demo_open
from test_kiosk_demo import _plays
from test_kiosk_lanes import _rows
from test_kiosk_open import ALLOCATION, _allocation, _block, _kiosk_open, _Kiosked, _service
from test_service import _refused, _step
from wl_xcon import link
from wl_xcon import service as services

#: What the bridge is told that would open its session or move its dose line.
DOSE_FRAMES = ("Session", "Dose")


def _cage_at(tmp_path) -> _cage.Cage:
    """ab01, at the screen from 5 s, and cd02, each right at every trial."""
    return _cage.Cage(tmp_path, [_cage.Animal("ab01", accuracy=1.0, rt_s=0.3),
                                 _cage.Animal("cd02", accuracy=1.0, rt_s=0.3)],
                      [_cage.arrive(5.0, "ab01")], {})


def _on_bridge(cage):
    """**A kiosk computer's service on the USB bridge, as it ships**: the refusal not lifted
    (`Service.real_pump_waits_for` its class's own), its card and its pump the bridge's; and a count
    of each time its pump is built."""
    cable, port = on_cage(cage)
    service = _Kiosked(
        cage, rig=RIG, rig_path=RIG_FILE, subjects=cage.subjects, tasks=cage.tasks,
        allocation=_allocation(), allocation_path=ALLOCATION, root=cage.sessions,
        link=link.Simulated(), wall_clock=cage.clock.wall, display=cage.display,
        sync_box=cage.box, identity=cage.identity, panel=cage.panel, reservoir=cage.reservoir,
        bridge=port.open())
    service.dose_calibration = cage.dose_calibration
    built, make = [], service._pump
    service._pump = lambda: (built.append(1), make())[1]
    return service, cable, port, built


def _moved(cable, since: int) -> list[dict]:
    """The frames since the `since`th that would open the bridge's session or give a dose."""
    return [message for _, message in cable.frames[since:] if message["type"] in DOSE_FRAMES]


def test_a_kiosk_on_its_real_pump_is_refused_and_nothing_reaches_the_pump(tmp_path):
    """The page's kiosk open, on the bridge: refused in the sentence, naming protocol 2 and XC-746;
    no kiosk; nothing written; the box never asked; the pump never built; no frame sent to the
    bridge at all; its dose line never armed, then or after."""
    cage = _cage_at(tmp_path)
    service, cable, port, built = _on_bridge(cage)
    listed = sorted(cage.sessions.iterdir())
    asked, opening = [], cage.box.open
    cage.box.open = lambda *args, **kw: (asked.append(args), opening(*args, **kw))[1]
    sent = len(cable.frames)

    frame = _step(service, _kiosk_open(kiosk=_block()))

    assert _refused(frame) == [services.REAL_PUMP_REFUSED]
    said = services.REAL_PUMP_REFUSED
    assert "wl-touchtrain's protocol 2 (witness pacing)" in said and "XC-746" in said
    assert service.kiosk is None and service.session is None
    assert sorted(cage.sessions.iterdir()) == listed and asked == []
    assert built == [] and cable.frames[sent:] == []
    for _ in range(20):
        _step(service)
    assert cable.frames[sent:] == [] and cable.doses() == 0 and cable.pulses == []
    assert not cable.board.session and not cable.board.armed


def test_a_kiosk_found_open_on_the_real_pump_restarts_held_and_arms_nothing(tmp_path):
    """A kiosk opened on the simulator and paying, its process stopped, and then started again on
    the bridge: it restarts held, saying why in the sentence's words, takes no trial, gives no dose
    and never arms the bridge's dose line."""
    cage = _cage_at(tmp_path)
    simulated = _service(cage)
    _step(simulated, _kiosk_open(kiosk=_block()))
    _until(simulated, cage, lambda: _rows(cage, "charged") != [])
    number = simulated.kiosk.session_id
    simulated.shutdown()
    paid = len(_rows(cage, "charged"))

    service, cable, port, built = _on_bridge(cage)
    sent = len(cable.frames)
    for _ in range(40):
        _step(service)

    kiosk = service.kiosk
    assert kiosk is not None and kiosk.session_id == number
    assert kiosk.held is not None and services.REAL_PUMP_WAITS_FOR in kiosk.held
    assert any(services.REAL_PUMP_WAITS_FOR in control.said for control in service.controls)
    assert kiosk.lanes == {} and len(_rows(cage, "charged")) == paid
    assert _moved(cable, sent) == [] and cable.doses() == 0 and cable.pulses == []
    assert not cable.board.session and not cable.board.armed


def test_the_simulated_kiosk_still_opens_and_doses(tmp_path):
    """No bridge: the page's kiosk open opens, and ab01's right trials are paid by the cage's
    simulated pump."""
    cage = _cage_at(tmp_path)
    service = _service(cage)
    frame = _step(service, _kiosk_open(kiosk=_block()))
    assert service.kiosk is not None and _refused(frame) == []
    _until(service, cage, lambda: _rows(cage, "charged") != [])
    assert cage.pump.delivered != []


def test_the_demo_kiosk_still_opens_and_doses(tmp_path):
    """`wlx demo --kiosk`'s service: its kiosk opens, and ab01's right trial is paid by the
    simulator."""
    service, page, root = _demo_kiosk(tmp_path)
    _demo_open(service, page)
    page.point(0.0, 0.0, key=1)
    _plays(page, TARGET)
    service.step()
    assert [row for row in _demo_log(root) if row["kind"] == "charged"] != []
