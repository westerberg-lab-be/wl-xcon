"""An animal's two names (the rig readings design §4; the PI, 2026-11-21): **the animal ID** and
**the Nickname**.

- **The animal ID** is what leaves the rig: element-animal's `subject`, wl-preproc's subject and
  wl.works' `rigName`, **at most 8 lowercase letters or digits**. The rig derives it from the
  animal's folder name, lowercased, A to Z only (`animal_id`), so `Ziggy/` is the animal `ziggy`.
  A folder that gives no ID, or that gives the ID another folder gives, is a warning at the
  session's first run, never a refusal (`warnlist.of_animal`).
- **The Nickname** is free text of up to 64 characters, kept on the rig in `nickname.txt` beside
  the animal's `bounds.py`, never in it (`bounds.py` is a bounded config, welfare-listed in kind).
  It never leaves the rig as a key and is not a `/health` reading; the console shows it beside the
  ID, `ziggy (Ziggy Stardust)` (`shown`). A file there that is not used (`read_nickname`) is a
  warning saying why, and the console names the animal by its ID alone.

**The folder keeps its name everywhere else** (§4.1). `config.json`'s `subject`, every trial row
and every `welfare_notes.jsonl` row name the animal by its folder, as they always have:
`stranded.find` (welfare-listed) reads the departure row's `subject` back and `stranded.restore`
compares it with the bounded config's, which holds the folder's name, so a lowercased row would stop
a capitalized animal's session from resuming. The ID is derived wherever a name leaves the rig or
is shown, never stored in place of the folder's.

**Its consumers**: `/health`'s `subject` reading (`health.py`, the rig readings build's Task 3),
and the session manifest's `subject`, which wl-preproc files a session under: the manifest writer
is XC-356 (`docs/backlog.md`), not yet written, and its backlog line names `animal_id` as the
subject's source. **Pure but for `read_nickname`**, which reads one small file and never raises; it
runs at a session's open and in the idle housekeeping pass, never in a trial's frames.
"""

from __future__ import annotations

import os
import re
import stat
import string
import unicodedata
from dataclasses import dataclass
from pathlib import Path

#: **At most 8 characters: a fixed external contract, not a setting.** element-animal's
#: `Subject` declares `subject : varchar(8)` (`element_animal/subject.py:168`, at the fork commit
#: `0d1ae2463785f19fb74f4a4b4e3710a294153e51` that wl-preproc's `pyproject.toml` pins,
#: `akshay-jaggi/element-animal`; read 2026-11-21); wl-preproc enforces it as
#: `ingest.landing.SUBJECT_MAX_LEN` and sets a longer one's session aside as
#: `subject_unrepresentable` (`ingest/watcher.py`, its `main` `291bbea`); wl.works copied it as
#: `RIG_NAME_PATTERN = "^[a-z0-9]{1,8}$"` (`src/db/schema/welfare.ts:119`, its `d947a9a3`).
ID_MAX_LEN = 8
#: The animal ID's rule, used with `fullmatch`: 1 to `ID_MAX_LEN` lowercase letters or digits,
#: wl.works' `RIG_NAME_PATTERN` (above).
ID_RULE = re.compile(rf"[a-z0-9]{{1,{ID_MAX_LEN}}}")
#: **At most 64 characters, the same contract**: element-animal's `subject_nickname=''  :
#: varchar(64)` (`element_animal/subject.py:170`, the fork commit above; read 2026-11-21).
#: wl.works' own `name` allows 100 and is sent nowhere, so this 64 stands (the design §5.3).
NICKNAME_MAX_LEN = 64
#: The Nickname's file, in the animal's folder beside `bounds.py` and `settings.py`.
NICKNAME_FILE = "nickname.txt"
#: How much of `NICKNAME_FILE` is ever read: a larger file is not used, and read no further.
NICKNAME_READ_BYTES = 4096

#: A to Z only, so the ID never depends on Unicode's case rules (the plan's call 4): a non-ASCII
#: letter is left as it is, and the ID's rule then refuses it, with a warning.
_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def animal_id(folder: str) -> str:
    """The animal ID an animal's folder name gives: the name with A to Z lowercased, every other
    character as it is. `animal_id("Ziggy") == "ziggy"`. Whether it is an ID is `is_id`'s."""
    return folder.translate(_LOWER)


def is_id(text: str) -> bool:
    """Whether `text` is an animal ID: 1 to 8 lowercase letters or digits (`ID_RULE`)."""
    return ID_RULE.fullmatch(text) is not None


@dataclass(frozen=True, slots=True)
class Nickname:
    """An animal's Nickname as its folder holds it: `text`, or `None` for none. **`why` is set
    only when a file is there and is not used**, saying why in words a warning carries; no file,
    and a file holding only whitespace, are no Nickname and nothing to say."""

    text: str | None
    why: str | None


def _bidi_control(ch: str) -> bool:
    """Whether `ch` opens or closes a bidirectional embedding, override or isolate: U+202A-U+202E
    and U+2066-U+2069, the set `cli._printable` replaces for the terminal. **Those, not every
    format character** (the rig readings review, M2): each of these reorders the text after it
    until its terminator or the paragraph's end, so in a Nickname it would reorder the rest of a
    welfare sentence (`ziggy (Zig...gy) left its cage at 09:02 in session ...`), the departure
    time and the session's id among it. The other format characters are ordinary in a person's
    name and touch only their neighbors: U+200D and U+200C (joiners, in emoji and in Persian or
    Hindi spelling), U+200E and U+200F (marks, with no scope to run on), U+00AD (a soft hyphen),
    an emoji flag's tag characters."""
    return 0x202A <= ord(ch) <= 0x202E or 0x2066 <= ord(ch) <= 0x2069


def _broken(text: str) -> str | None:
    """Why `text` is not a Nickname, or `None` when it is one."""
    for at, ch in enumerate(text, start=1):
        # A control character, a second line among them; and Unicode's own line and paragraph
        # separators, which are no control character and still a second line.
        if unicodedata.category(ch) in ("Cc", "Zl", "Zp"):
            return (f"it holds a control character or a line break (U+{ord(ch):04X}, character "
                    f"{at}), and a Nickname is one line of text")
        if _bidi_control(ch):
            return (f"it holds a bidirectional control character (U+{ord(ch):04X}, character "
                    f"{at}), which would reorder the words shown after it")
    if len(text) > NICKNAME_MAX_LEN:
        return f"it is {len(text)} characters, past {NICKNAME_MAX_LEN}"
    return None


def read_nickname(folder: Path) -> Nickname:
    """The Nickname in `folder`'s `NICKNAME_FILE`: UTF-8 (a leading byte-order mark allowed), its
    surrounding whitespace removed, an empty or missing file no Nickname. **Never raises**, and
    never blocks on a file that is no regular file. Not used, saying why: a file past
    `NICKNAME_READ_BYTES` (read no further), one that is not UTF-8, one that cannot be read (a
    folder in its place, its permissions, anything else the system refuses), text past
    `NICKNAME_MAX_LEN` characters, and text holding a control character or a line break."""
    path = folder / NICKNAME_FILE
    try:
        # Opened without blocking, so a FIFO in its place is said, never waited on.
        with open(path, "rb", buffering=0,
                  opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK)) as file:
            found = os.fstat(file.fileno())
            if not stat.S_ISREG(found.st_mode):
                return Nickname(None, f"{NICKNAME_FILE} is not a regular file")
            if found.st_size > NICKNAME_READ_BYTES:
                return Nickname(None, (f"the file is {found.st_size} bytes, past the "
                                       f"{NICKNAME_READ_BYTES} read of it"))
            data = file.read(NICKNAME_READ_BYTES)
    except FileNotFoundError:
        return Nickname(None, None)
    except IsADirectoryError:
        return Nickname(None, f"{NICKNAME_FILE} is a folder, not a file")
    except PermissionError:
        return Nickname(None, f"{NICKNAME_FILE} could not be read: permission denied")
    except Exception as refused:  # noqa: BLE001 -- never raises: an open is never stopped by it
        why = getattr(refused, "strerror", None) or type(refused).__name__
        return Nickname(None, f"{NICKNAME_FILE} could not be read: {why}")
    if data is None:
        # A read that would block returns None on an unbuffered file; a regular file never does.
        return Nickname(None, f"{NICKNAME_FILE} could not be read")
    try:
        text = data.decode("utf-8-sig").strip()
    except UnicodeDecodeError:
        return Nickname(None, "the file is not UTF-8 text")
    if not text:
        return Nickname(None, None)
    why = _broken(text)
    return Nickname(None, why) if why is not None else Nickname(text, None)


def shown(folder: str, nickname: str | None, offered: tuple[str, ...] = (), *,
          as_folder: bool = False) -> str:
    """How the console names the animal (the design §4.2, "Show both"): its ID, then its Nickname
    in parentheses, `ziggy (Ziggy Stardust)`; with no Nickname, the ID alone.

    - **When another of the `offered` folders gives the same ID**, the folder is named too
      (the rig readings review, I2): `ab1 (folder Ab1)`, or with a Nickname
      `ab1 (Nickname) · folder Ab1`. Two folders `Ab1/` and `ab1/` (a case-sensitive host's) would
      otherwise both read `ab1`, at the moment one of them is chosen for a session.
    - **`as_folder`** names it by the folder's own spelling in place of its ID: the test monkey
      `REFERENCE`, which is no animal of wl.works' and whose folder gives no ID (the review, M1);
      its caller says which folder that is."""
    given = folder if as_folder else animal_id(folder)
    named = f"{given} ({nickname})" if nickname else given
    if not any(other != folder and animal_id(other) == animal_id(folder) for other in offered):
        return named
    return f"{named} · folder {folder}" if nickname else f"{given} (folder {folder})"
