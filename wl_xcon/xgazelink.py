"""**Where *The head is released*, and a session's End, reach the eye tracker without waiting for a
trial** (XC-958; the contract with wl-xgaze, its part 7.3 points 2 and 3). A session's commands are
read between trials (`link.ZmqLink.drain`), and a trial may be long: an animal loose before the lamp
cannot wait for it. So `wlx taskd` listens for these two on a socket of their own (`Listener`), on a
thread that is not the trial loop's, and `wlx serve` sends them there first (`Releases`).

**Nothing that comes in here can light a lamp**: a release or an End ends the permission
(`eyelamp.Permission.end`), and anything else is refused. So it is bound where the command socket is,
for whoever may already send those. The trial loop shares no lock with it, and waits for nothing here.

`zmq` is imported lazily, as `link` does."""

from __future__ import annotations

import json
import threading

from wl_xcon import link as _link
from wl_xcon.link import EndSession, TrackerCommand

#: **How long `wlx serve` waits for the rig's word on a release** before it says that the lamps may
#: still be on: above `xgaze.DARK_SAID_S`, for which the rig itself waits. An engineering default.
ANSWER_S = 2.0
#: Until when a socket closing may still send its last answer (ms).
LINGER_MS = 200


class Listener:
    """`tracker` (`xgaze.Tracker`) told of each release and End as it comes. `beside`: the command
    socket's endpoint as bound, whose host this binds on, at a port the system picks; the port goes to
    every console on the frame (`link.TrackerFrame.release_port`)."""

    def __init__(self, tracker, beside: str):
        import zmq

        self.tracker = tracker
        self._context = zmq.Context()
        self._socket = self._context.socket(zmq.REP)
        self._socket.setsockopt(zmq.LINGER, LINGER_MS)
        host = beside.rpartition(":")[0] if beside.startswith("tcp://") else "tcp://127.0.0.1"
        self.port = self._socket.bind_to_random_port(host)
        tracker.release_port = self.port
        self._thread = threading.Thread(target=self._listen, name="wlx release listener", daemon=True)
        self._thread.start()

    def _listen(self) -> None:
        import zmq

        try:
            while True:
                came = self._socket.recv(copy=False)
                try:
                    answer = self._taken(came)
                except Exception as broken:  # noqa: BLE001 -- answered, and it listens on
                    answer = {"taken": False, "off": False,
                              "said": f"{type(broken).__name__}: {broken}"[:300]}
                self._socket.send(json.dumps(answer).encode("utf-8"))
        except zmq.ZMQError:
            pass  # The service is closing: its context has ended.
        finally:
            self._socket.close()

    def _taken(self, came) -> dict:
        command = _link._decode_command(came.bytes)
        tracker = self.tracker
        if isinstance(command, EndSession):
            return {"taken": tracker.ending(command.session_id, command.by,
                                            _link.came_from("", came)), "off": False, "said": ""}
        if isinstance(command, TrackerCommand) and command.act in ("released", "free"):
            where = _link.came_from(command.where, came)
            if command.act == "free":
                # Said to be free: a release, but where it answers the question that opens the session.
                taken = not tracker.asks_to_open
                if taken:
                    tracker.release(command.by, where, "said to be free")
                return {"taken": taken, "off": False, "said": ""}
            tracker.release(command.by, where)
            off, said = tracker.released_said()
            return {"taken": True, "off": off, "said": said}
        return {"taken": False, "off": False, "said": "only a release or an End is taken here"}

    def close(self) -> None:
        """Its thread ended and its socket freed: ending the context wakes it."""
        self.tracker.release_port = 0
        if not self._thread.is_alive():
            self._socket.close()  # Its thread did not: with one open, the context would never end.
        self._context.term()
        self._thread.join()


class Releases:
    """`wlx serve`'s side, owned by one thread (`serve.Outbox`). `beside`: the command endpoint it is
    given, whose host the listener is on."""

    def __init__(self, beside: str, answer_s: float = ANSWER_S):
        import zmq

        self._zmq, self._context = zmq, zmq.Context()
        self._host = beside.rpartition(":")[0] if beside.startswith("tcp://") else "tcp://127.0.0.1"
        self._answer_s = answer_s

    def tell(self, command, port: int) -> dict | None:
        """`command` sent, and the rig's word on it; `None` where none came in time, and it may have
        been taken all the same."""
        zmq = self._zmq
        with self._context.socket(zmq.REQ) as socket:
            socket.setsockopt(zmq.LINGER, LINGER_MS)
            socket.connect(f"{self._host}:{port}")
            socket.send(_link._encode_command(command))
            if not socket.poll(int(self._answer_s * 1000), zmq.POLLIN):
                return None
            answer = json.loads(socket.recv())
        return answer if isinstance(answer, dict) else None

    def close(self) -> None:
        self._context.term()
