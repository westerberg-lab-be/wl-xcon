"""An animal's two names (the rig readings design §4; the PI, 2026-11-21): the animal ID, its
folder's name lowercased, at most 8 lowercase letters or digits, which leaves the rig; and the
Nickname, up to 64 characters in `nickname.txt`, which stays on it and is shown beside the ID."""

from __future__ import annotations

import builtins
import importlib.util
import os
import re
from pathlib import Path

import pytest

from wl_xcon import animals
from wl_xcon.animals import Nickname

#: Under `WLX_REQUIRE_PREPROC=1` (CI's, and every commit's chain) the limits are held to
#: wl-preproc's checkout as well as to our constants: its pin of element-animal and its own
#: `SUBJECT_MAX_LEN`, read as text.
_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"
_ROOT = Path(__file__).resolve().parents[1]
#: The commit of element-animal the design cites (§4), the one wl-preproc's pyproject pins.
_ELEMENT_ANIMAL_PIN = "akshay-jaggi/element-animal.git@0d1ae2463785f19fb74f4a4b4e3710a294153e51"


def test_the_id_is_the_folder_lowercased_a_to_z_only():
    assert animals.animal_id("Ziggy") == "ziggy"
    assert animals.animal_id("AB12") == "ab12"
    assert animals.animal_id("Ab_1") == "ab_1"
    # A to Z only (the plan's call 4): Unicode's case rules never decide an ID.
    assert animals.animal_id("ÄB") == "Äb"


@pytest.mark.parametrize("text, an_id", [
    ("a", True), ("ziggy", True), ("abcd1234", True),
    ("", False), ("abcd12345", False), ("ab_1", False), ("ab.1", False), ("ab-1", False),
    ("Ziggy", False), ("zíggy", False), ("ziggy\n", False),
])
def test_an_id_is_at_most_8_lowercase_letters_or_digits(text, an_id):
    assert animals.is_id(text) is an_id


def _preproc() -> Path | None:
    """wl-preproc's checkout, where `tests/conftest.py` finds it, or `None`."""
    for candidate in (_ROOT.parent / "wl-preproc", _ROOT / "wl-preproc"):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return None


#: The checkout's package folder, newest name first: wl-preproc became wl-xpreproc on 2026-12-06
#: (its `6f39f2e`) and becomes wl-xsavefile next, each old name left an alias with no source files in
#: it. An old name is read only while a checkout from before its rename is still about.
_PACKAGES = ("wl_xsavefile", "wl_xpreproc", "wl_preproc")


def _source(checkout: Path, *parts: str) -> Path:
    """A source file of wl-preproc's, in the first package folder that holds it; the newest
    name's path where none does, so the read fails on the name that ought to be there."""
    for package in _PACKAGES:
        path = checkout.joinpath(package, *parts)
        if path.is_file():
            return path
    return checkout.joinpath(_PACKAGES[0], *parts)


def test_the_limits_are_element_animals():
    """**8 and 64 are a fixed external contract, not settings** (the design §4): element-animal's
    `subject : varchar(8)` and `subject_nickname : varchar(64)`, at the fork commit wl-preproc
    pins. Where element-animal is importable, or installed in wl-preproc's own `.venv`, its
    `subject.py` is read as text, never imported or activated, so no database is needed; under
    `WLX_REQUIRE_PREPROC=1` wl-preproc's checkout must pin that commit and hold the 8 as
    `SUBJECT_MAX_LEN`. **Neither CI nor this suite's venv installs wl-preproc's own dependencies**
    (`.github/workflows/ci.yml`: wl-sync alone), so element-animal's source is read where it is
    installed and the pin holds it everywhere else."""
    assert (animals.ID_MAX_LEN, animals.NICKNAME_MAX_LEN) == (8, 64)
    assert animals.ID_RULE.pattern == "[a-z0-9]{1,8}"
    read = 0
    preproc = _preproc()
    sources = []
    found = importlib.util.find_spec("element_animal")
    if found is not None and found.submodule_search_locations:
        sources.append(Path(next(iter(found.submodule_search_locations))) / "subject.py")
    if preproc is not None:
        # wl-preproc's own environment, where a laptop has made one: its element-animal is the pin.
        sources += sorted(preproc.glob(".venv/lib/python*/site-packages/element_animal/subject.py"))
    for source in sources:
        text = source.read_text()
        assert "subject                 : varchar(8)" in text, source
        assert "subject_nickname=''     : varchar(64)" in text, source
        read += 1
    if preproc is not None:
        assert _ELEMENT_ANIMAL_PIN in (preproc / "pyproject.toml").read_text(), (
            "wl-preproc pins another element-animal: read its Subject table again, and the "
            "design's citation with it")
        landing = _source(preproc, "ingest", "landing.py").read_text()
        assert re.search(r"^SUBJECT_MAX_LEN = 8$", landing, re.MULTILINE)
        read += 1
    if not read:
        if _REQUIRED:
            raise AssertionError("WLX_REQUIRE_PREPROC=1 but no wl-preproc checkout is found")
        pytest.skip("neither element-animal nor a wl-preproc checkout is here")


def _nickname(tmp_path: Path, data: bytes | str) -> Nickname:
    path = tmp_path / animals.NICKNAME_FILE
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_bytes(data)
    return animals.read_nickname(tmp_path)


def test_a_nickname_is_read_stripped_and_absent_when_empty(tmp_path):
    assert animals.read_nickname(tmp_path) == Nickname(None, None)
    assert _nickname(tmp_path, "") == Nickname(None, None)
    assert _nickname(tmp_path, " \n\t ") == Nickname(None, None)
    assert _nickname(tmp_path, "  Ziggy Stardust\n") == Nickname("Ziggy Stardust", None)
    # UTF-8, a leading byte-order mark allowed (a Windows editor writes one).
    assert _nickname(tmp_path, "﻿Zíggy") == Nickname("Zíggy", None)


def test_a_nickname_is_not_used_past_64_characters_or_with_a_control_character(tmp_path):
    exactly = "Z" * 63 + "é"
    assert _nickname(tmp_path, exactly) == Nickname(exactly, None)

    long = _nickname(tmp_path, "Z" * 65)
    assert long.text is None and long.why == "it is 65 characters, past 64"
    for text, at in (("Ziggy\nStardust", "U+000A, character 6"), ("Zig\tgy", "U+0009, character 4"),
                     ("Zig gy", "U+2028, character 4")):
        found = _nickname(tmp_path, text)
        assert found.text is None and at in found.why and "one line" in found.why
    # A bidirectional control (the rig readings review, M2) would reorder the welfare sentence after
    # it on the page: an embedding, override or isolate, each end of both ranges, is refused; the
    # joiners and marks a person's name may hold are not.
    for ch in ("\u202a", "\u202e", "\u2066", "\u2069"):
        found = _nickname(tmp_path, f"Zig{ch}gy")
        assert found.text is None and f"U+{ord(ch):04X}, character 4" in found.why, ch
        assert "bidirectional control" in found.why
    for kept in ("Zig\u200dgy", "Zig\u200cgy", "Zig\u200egy", "Zig\u200fgy"):
        assert _nickname(tmp_path, kept) == Nickname(kept, None), kept


class _Counted:
    """`open`, wrapped: every byte the files it opens return is counted."""

    def __init__(self) -> None:
        self.opened, self.read = 0, 0

    def __call__(self, *args, **kwargs):
        file = builtins.open(*args, **kwargs)
        self.opened += 1
        counted = self

        class _File:
            def __enter__(self):
                file.__enter__()
                return self

            def __exit__(self, *exc):
                return file.__exit__(*exc)

            def fileno(self):
                return file.fileno()

            def read(self, *a):
                data = file.read(*a)
                counted.read += len(data or b"")
                return data

        return _File()


def test_a_bad_nickname_file_never_raises(tmp_path, monkeypatch):
    """Review Focus 1's piece: each bad file is `Nickname(None, why)`, never an exception, and a
    huge one is read no further than `NICKNAME_READ_BYTES`."""
    assert _nickname(tmp_path, b"\xff\xfe") == Nickname(None, "the file is not UTF-8 text")

    (tmp_path / animals.NICKNAME_FILE).unlink()
    (tmp_path / animals.NICKNAME_FILE).mkdir()
    assert animals.read_nickname(tmp_path) == Nickname(None, "nickname.txt is a folder, not a file")
    (tmp_path / animals.NICKNAME_FILE).rmdir()

    os.mkfifo(tmp_path / animals.NICKNAME_FILE)
    assert animals.read_nickname(tmp_path) == Nickname(None, "nickname.txt is not a regular file")
    (tmp_path / animals.NICKNAME_FILE).unlink()

    if os.geteuid() != 0:
        path = tmp_path / animals.NICKNAME_FILE
        path.write_text("Ziggy")
        path.chmod(0o000)
        try:
            assert animals.read_nickname(tmp_path) == Nickname(
                None, "nickname.txt could not be read: permission denied")
        finally:
            path.chmod(0o600)
        path.unlink()

    counted = _Counted()
    monkeypatch.setattr(animals, "open", counted, raising=False)
    huge = _nickname(tmp_path, b"a" * 1_000_000)
    assert huge.text is None and huge.why == "the file is 1000000 bytes, past the 4096 read of it"
    assert counted.opened == 1 and counted.read <= animals.NICKNAME_READ_BYTES
    # The counter counts: a file at the limit is read whole.
    at_limit = _nickname(tmp_path, b"a" * animals.NICKNAME_READ_BYTES)
    assert at_limit.why == "it is 4096 characters, past 64"
    assert counted.read == animals.NICKNAME_READ_BYTES


def test_a_nickname_never_raises_whatever_the_system_refuses(tmp_path, monkeypatch):
    def refusing(*args, **kwargs):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(animals, "open", refusing, raising=False)
    assert animals.read_nickname(tmp_path) == Nickname(
        None, "nickname.txt could not be read: Input/output error")


def test_shown_puts_the_nickname_after_the_id():
    assert animals.shown("Ziggy", "Ziggy Stardust") == "ziggy (Ziggy Stardust)"
    assert animals.shown("Ziggy", None) == "ziggy"


def test_shown_names_the_folder_too_when_another_offered_folder_gives_its_id():
    """The rig readings review, I2: `Ab1/` and `ab1/` would both read `ab1`; each is named with its
    folder, and an animal whose ID no other folder gives is named as before."""
    offered = ("Ab1", "ab1", "Ziggy")
    assert animals.shown("Ab1", None, offered) == "ab1 (folder Ab1)"
    assert animals.shown("ab1", "Abby", offered) == "ab1 (Abby) · folder ab1"
    assert animals.shown("Ziggy", "Ziggy Stardust", offered) == "ziggy (Ziggy Stardust)"
    assert animals.shown("Ab1", None, ("Ab1",)) == "ab1"


def _bounded(name: str):
    spec = importlib.util.spec_from_file_location(f"_tasks_{name}", _ROOT / "tasks" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_test_monkey_is_an_animal_id_and_named_by_it():
    """XC-639: the test monkey's folder is its animal ID, `testmonk`, so every name a demo sends
    off the rig is one and its session can land in wl-xpreproc. Every copy of the name agrees: the
    service's, the terminal's, the page's, and the subject of the checkout's files a demo is
    written from. It is named by its ID, as any animal is."""
    from wl_xcon import cli, service, web

    folder = service.TEST_MONKEY
    assert animals.is_id(folder) and animals.animal_id(folder) == folder
    assert cli.TEST_MONKEY == web.TEST_MONKEY == folder
    assert _bounded("reference_bounds").BOUNDS.subject == folder
    assert _bounded("eight_hour_bounds").BOUNDS.subject == folder
    assert _bounded("reference_subject").SETTINGS.subject == folder
    assert animals.shown(folder, None) == folder
    assert animals.shown(folder, "the test monkey") == f"{folder} (the test monkey)"
