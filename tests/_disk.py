"""**A disk that refuses writes, for a kiosk's tests**: every way wl-xcon writes a file under a kiosk's
folder (`codelog.append_lines`, and `Path.open` for anything but reading), refused with the error a full
disk gives while `Disk.full` holds. What is already on the disk can still be read, renamed and
deleted, as on a full one."""

from __future__ import annotations

import errno
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from wl_xcon import codelog


def _every(path: Path, text: str | None) -> bool:
    return True


def rows_of(*kinds: str) -> Callable[[Path, str | None], bool]:
    """Refuses the session log's rows of `kinds` alone."""
    def refuses(path: Path, text: str | None) -> bool:
        return text is not None and any(f'"kind": "{kind}"' in text for kind in kinds)

    return refuses


def files_named(*names: str) -> Callable[[Path, str | None], bool]:
    """Refuses the files whose names start with one of `names` alone."""
    return lambda path, text: path.name.startswith(names)


class Disk:
    def __init__(self, monkeypatch) -> None:
        self.refuses: Callable[[Path, str | None], bool] | None = None
        #: The files it refused a write, in order.
        self.refused: list[str] = []
        append, opened = codelog.append_lines, Path.open

        def append_lines(path, text):
            self._asked(Path(path), text)
            return append(path, text)

        def open_(path, mode="r", *args, **kwargs):
            if set(mode) & set("wax+"):
                self._asked(path, None)
            return opened(path, mode, *args, **kwargs)

        monkeypatch.setattr(codelog, "append_lines", append_lines)
        monkeypatch.setattr(Path, "open", open_)

    def _asked(self, path: Path, text: str | None) -> None:
        if self.refuses is not None and self.refuses(path, text):
            self.refused.append(path.name)
            raise OSError(errno.ENOSPC, "No space left on device", str(path))

    @contextmanager
    def full(self, refuses: Callable[[Path, str | None], bool] = _every) -> Iterator[None]:
        """The disk full inside the block: every write refused, or those `refuses` picks."""
        self.refuses = refuses
        try:
            yield
        finally:
            self.refuses = None
