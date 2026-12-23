"""**A lane's link, `kiosk.Inbox`, through the lane that holds it** (the nine survivors of the
mutation sweep of run 49005462356): what its session publishes at a boundary is what `latest`
keeps, what is queued comes out of `drain` once and in order, and a session that asks it for a
mark, a wait or a gaze report is told there is none -- each as a real lane's session link, parked
at its first boundary, and not as a bare object."""

from __future__ import annotations

import _cage
from test_kiosk_lanes import _at, _opened
from wl_xcon import kiosk, link


def _lane_link(tmp_path):
    cage, service = _opened(tmp_path, [_cage.arrive(5.0, "ab01")])
    _at(service, cage, 5.0)
    return service.kiosk.lanes["ab01"].session.link


def test_a_lane_keeps_the_last_frame_its_session_published(tmp_path):
    inbox = _lane_link(tmp_path)

    assert isinstance(inbox, kiosk.Inbox)
    # The boundary that opened the lane ran its first trial and published at it.
    assert isinstance(inbox.latest, link.Telemetry)
    first = inbox.latest
    marker = object()
    inbox.publish(marker)
    assert inbox.latest is marker and inbox.latest is not first


def test_a_lane_link_hands_over_what_is_queued_once_in_order(tmp_path):
    inbox = _lane_link(tmp_path)
    assert inbox.drain() == []
    one, two = link.Stop(by=_cage.STAFF), link.Stop(by=_cage.STAFF)

    inbox.queue(one)
    inbox.queue(two)

    taken = inbox.drain()
    assert len(taken) == 2 and taken[0] is one and taken[1] is two
    assert inbox.drain() == []


def test_a_lane_link_has_no_marks_no_waits_and_no_gaze(tmp_path):
    inbox = _lane_link(tmp_path)
    buffer = bytearray(b"\x07" * 8)

    for answer in (inbox.mark_signal(), inbox.idle(0.5), inbox.gaze_into(buffer)):
        assert answer == 0 and type(answer) is int
    assert bytes(buffer) == b"\x07" * 8, "no report is read into the buffer"
    assert inbox.refused == () and inbox.gaze_endpoint is None
