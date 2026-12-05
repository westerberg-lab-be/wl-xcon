#!/usr/bin/env python3
"""Copy `docs/references/library.bib` into the lab's Zotero group, one way: file to group.

The file stays the record (ADR-0010, amended 2026-12-03); the group is a convenience the
lab reads and wl.works reads from. The contract, settled by the PI with wl.works and
approved 2026-12-03 ("Yes, build it"), is `docs/superpowers/specs/2026-12-03-zotero-sync-design.md`:

- **Matching**, in order: by our key (the item's `citationKey`, or an Extra line
  `Citation Key: <key>`); by DOI, case-insensitive, `https://doi.org/` or `doi:` stripped;
  otherwise the item is created.
- **Adopting or updating** writes our key as `citationKey` and as the Extra line, sends only
  the fields `library.bib` carries (`TABLE`), keeps Extra's other lines, and never sends
  attachments, notes, collections, tags or relations.
- **Never deletes**, even an item whose key left the file: it is reported. A key on two
  items, a DOI on two items, an item carrying two keys: touched by nobody, reported. A report
  names a group item by its opaque Zotero key and type only (`Item.name`): the run log is public.
- **No key, sync off**: without `ZOTERO_API_KEY` it says so and exits 0.

    python3 tools/zotero_sync.py              # a dry run: reads, plans, writes nothing
    python3 tools/zotero_sync.py --write      # what the workflow runs

Exit 0 when the plan was written (or, dry, listed), reports or not; 1 when the group could
not be read or a write failed; 2, before any request, when `library.bib` is malformed, holds
what the table cannot map or would drop without a word, or breaks the published contract
(`preflight`: published keys both ways, a withdrawn note's form, one DOI to an entry). Standard library only (urllib), as `tools/check_references.py` is; it reads the
library with that file's parser, so the sync, the checker and the test read one format.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, TextIO

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "docs" / "references" / "library.bib"
#: The lab's Zotero group (the PI with wl.works, 2026-12-03).
GROUP = "6787402"
API = "https://api.zotero.org"
#: The environment variable the workflow fills from the `zotero` environment's secret.
KEY_ENV = "ZOTERO_API_KEY"
#: A neutral tool identifier and nothing else: no person's name, address or account goes
#: into a request (the lab's rule from 2026-10-08).
USER_AGENT = "wl-xcon-zotero-sync/1.0"
#: Zotero: "Up to 50 collections, saved searches, or items can be created in a single
#: request" (web_api/v3/write_requests, read 2026-12-03).
BATCH = 50
#: Zotero: `limit` is "integer 1-100" (web_api/v3/basics, read 2026-12-03).
PAGE = 100
#: How many times the group is read and planned again after a version conflict (412).
ROUNDS = 3
#: How many times one request is tried again after a 429 or 503, and the longest wait.
RETRIES = 3
WAIT_CAP_SECONDS = 60
TIMEOUT_SECONDS = 30
#: Schema version 42 (api.zotero.org/schema, read 2026-12-03) gives `citationKey` and `DOI`
#: to every item type but these, which the sync never reads as items of the library.
NOT_REGULAR = frozenset({"annotation", "attachment", "note"})


def _load_references():
    """`tools/check_references.py`, loaded by path: `tools/` is not a package."""
    spec = importlib.util.spec_from_file_location(
        "wlx_zotero_sync_references", Path(__file__).resolve().parent / "check_references.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # `dataclass` looks its module up while building `Entry`
    spec.loader.exec_module(module)
    return module


references = _load_references()


# ---------------------------------------------------------------------------
# BibTeX to Zotero: the table
# ---------------------------------------------------------------------------

#: BibTeX entry type -> Zotero `itemType`.
TYPES: dict[str, str] = {
    "article": "journalArticle",
    "incollection": "bookSection",
    "inproceedings": "conferencePaper",
    "book": "book",
    "techreport": "report",
    "misc": "document",
}
_EVERY = {"title": "title", "doi": "DOI", "url": "url"}
#: BibTeX field -> Zotero field, per entry type. An allowlist: nothing else is sent.
#: Every Zotero field here is one schema 42 gives that item type (`tests/test_zotero_sync.py`).
TABLE: dict[str, dict[str, str]] = {
    "article": {
        **_EVERY,
        "journal": "publicationTitle",
        "volume": "volume",
        "number": "issue",
        "pages": "pages",
    },
    "incollection": {
        **_EVERY,
        "booktitle": "bookTitle",
        "publisher": "publisher",
        "address": "place",
        "edition": "edition",
        "volume": "volume",
        "pages": "pages",
        "isbn": "ISBN",
    },
    "inproceedings": {
        **_EVERY,
        "booktitle": "proceedingsTitle",
        "publisher": "publisher",
        "address": "place",
        "volume": "volume",
        "pages": "pages",
        "isbn": "ISBN",
    },
    "book": {
        **_EVERY,
        "publisher": "publisher",
        "address": "place",
        "edition": "edition",
        "volume": "volume",
        "isbn": "ISBN",
    },
    "techreport": {
        **_EVERY,
        "institution": "institution",
        "number": "reportNumber",
        "address": "place",
        "isbn": "ISBN",
    },
    "misc": {**_EVERY, "publisher": "publisher", "address": "place"},
}
#: BibTeX name field -> Zotero creator type, per entry type.
CREATORS: dict[str, dict[str, str]] = {
    kind: {"author": "author", "editor": "editor"} for kind in TYPES
}
CREATORS["incollection"]["bookauthor"] = "bookAuthor"
#: Sent as written: an address, not text (`--` in a URL is two hyphens).
RAW = frozenset({"url", "doi"})
#: Read into `date` rather than mapped one to one.
DATE_FIELDS = frozenset({"year", "month"})
#: What is not sent, and why, by `(entry type, field)`; `None` is every type. `note` above
#: all: the lab's record of what was opened. A drop that depends on the type names the type, so
#: `pages` on a `@techreport` (Zotero's `report` has pages) is not dropped without a word.
DROPPED: dict[tuple[str | None, str], str] = {
    (None, "note"): "never sent: the lab's own record of what was opened",
    (None, "shortauthor"): "the key carries it; Zotero has no such field",
    ("misc", "howpublished"): "no field of `document` holds it",
    ("incollection", "chapter"): "`bookSection` has no chapter field",
    ("techreport", "publisher"): "`report` has `institution`, which the entry carries",
    ("misc", "volume"): "`document` has no volume",
    ("misc", "pages"): "`document` has no pages",
}
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


class Unmappable(ValueError):
    """An entry the table cannot carry into Zotero as it stands. Names the key."""


# Undoing the LaTeX the library uses. Small on purpose: a command left over refuses the
# entry (`delatex`), and the table grows when the library first needs it to.
_COMMANDS = {"\\&": "&", "\\%": "%", "\\_": "_", "\\lambda": "λ"}
_ACCENTS = {"'": "\u0301", '"': "\u0308", "`": "\u0300", "^": "\u0302", "~": "\u0303"}
_ACCENT = re.compile(r"\\(['\"`^~])\{?([A-Za-z])\}?")
_STYLE = re.compile(r"\\(?:emph|textit|textbf)\{([^{}]*)\}")


def delatex(value: str, *, pages: bool = False) -> str:
    """`value` as Zotero should hold it: `{\\'e}` is `é`, `\\&` is `&`, `\\emph{x}` is `x`,
    `$\\lambda$` is `λ`, brace groups dropped, `--` an en dash (a hyphen in `pages`).
    Raises `ValueError` when a backslash survives: a command the table does not know."""
    for command, text in _COMMANDS.items():
        value = value.replace(command, text)
    value = _ACCENT.sub(lambda m: unicodedata.normalize("NFC", m[2] + _ACCENTS[m[1]]), value)
    value = _STYLE.sub(lambda m: m[1], value)
    value = value.replace("$", "").replace("{", "").replace("}", "")
    if "\\" in value:
        raise ValueError(f"a LaTeX command the table does not know in {value!r}")
    value = value.replace("---", "\u2014")
    value = value.replace("--", "-" if pages else "\u2013")
    return " ".join(value.split())


def _split_top(text: str, separator: re.Pattern) -> list[str]:
    """`text` split at `separator` where no brace is open."""
    parts, depth, start, index = [], 0, 0, 0
    while index < len(text):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        elif depth == 0 and (found := separator.match(text, index)):
            parts.append(text[start:index])
            start = index = found.end()
            continue
        index += 1
    parts.append(text[start:])
    return [part.strip() for part in parts if part.strip()]


_AND = re.compile(r"\s+and\s+")
_COMMA = re.compile(r",\s*")


#: BibTeX's "et al.": a last name `others` is not an author.
ET_AL = "others"


def creators_of(names: str, kind: str) -> list[dict[str, str]]:
    """Every name in a BibTeX name list as a creator, a trailing `and others` dropped."""
    split = _split_top(names, _AND)
    if split and split[-1] == ET_AL:
        split = split[:-1]
    return [creator(name, kind) for name in split]


def creator(name: str, kind: str) -> dict[str, str]:
    """One BibTeX name as a Zotero creator: `Family, Given` is `lastName`/`firstName`, a
    body wholly in braces (`{CIE}`) is one `name`, and a name with no comma is split at
    its last word."""
    name = name.strip()
    if name.startswith("{") and name.endswith("}") and _split_top(name, _AND) == [name]:
        inner = name[1:-1]
        if references.balanced(inner):
            return {"creatorType": kind, "name": delatex(inner)}
    parts = _split_top(name, _COMMA)
    if len(parts) >= 2:
        family, given = parts[0], " ".join(parts[1:])
    else:
        words = name.split()
        family, given = words[-1], " ".join(words[:-1])
    return {"creatorType": kind, "firstName": delatex(given), "lastName": delatex(family)}


#: One definition of a DOI's identity, the one `library.bib`'s uniqueness test reads.
normalize_doi = references.normalize_doi


@dataclass(frozen=True)
class Target:
    """One entry as the group should hold it."""

    key: str
    item_type: str
    fields: dict[str, str]
    creators: list[dict[str, str]]
    doi: str


def target(entry) -> Target:
    """`entry` through the table. Raises `Unmappable` with its key."""
    if entry.type not in TYPES:
        raise Unmappable(f"{entry.key}: entry type {entry.type!r} is not in the table")
    fields: dict[str, str] = {}
    try:
        for bib, zotero in TABLE[entry.type].items():
            value = entry.fields.get(bib, "").strip()
            if value and bib in RAW:
                fields[zotero] = value
            elif value:
                fields[zotero] = delatex(value, pages=bib == "pages")
        year = entry.fields.get("year", "").strip()
        month = entry.fields.get("month", "").strip()
        if year:
            fields["date"] = f"{year}-{MONTHS.index(month) + 1:02d}" if month else year
        creators = [
            one
            for bib, kind in CREATORS[entry.type].items()
            for one in creators_of(entry.fields.get(bib, ""), kind)
        ]
    except ValueError as error:
        raise Unmappable(f"{entry.key}: {error}") from error
    return Target(entry.key, TYPES[entry.type], fields, creators, normalize_doi(fields.get("DOI", "")))


def unmapped(entry) -> set[str]:
    """The fields of `entry` that neither the table, the creators, the date nor `DROPPED`
    accounts for: what a new kind of field in the library would silently lose."""
    known = set(TABLE.get(entry.type, {})) | set(CREATORS.get(entry.type, {})) | DATE_FIELDS
    dropped = {name for kind, name in DROPPED if kind in (None, entry.type)}
    return set(entry.fields) - known - dropped


def preflight(entries, published: list[str]) -> list[str]:
    """Why this library must not be published, before any request: the published-keys rules
    both ways, the withdrawn-note form and one DOI to an entry (`tools/check_references.py`,
    which `tests/test_references.py` holds the repository to), and any field the table would
    drop without a word. `zotero.yml` runs on a push to main beside CI, not after it, so the
    sync holds itself to what the suite would."""
    problems = references.published_problems(entries, published)
    problems += references.withdrawal_problems(entries)
    problems += references.doi_problems(entries)
    problems += [
        f"{entry.key}: the table would drop {', '.join(sorted(unmapped(entry)))} without a word; "
        "map it or add it to DROPPED"
        for entry in entries
        if unmapped(entry)
    ]
    return problems


# ---------------------------------------------------------------------------
# What the group holds
# ---------------------------------------------------------------------------

_KEY_LINE = re.compile(r"^\s*citation key:\s*(\S+)\s*$", re.IGNORECASE)
_DOI_LINE = re.compile(r"^\s*doi:\s*(\S+)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Item:
    """A top-level item of the group: its Zotero key, its version, its `data`, and whether it
    was read from the trash."""

    key: str
    version: int
    data: dict
    trashed: bool = False

    @property
    def name(self) -> str:
        """How a report names it: the opaque Zotero key and the item type, nothing a person
        wrote. Run logs of this public repository are public, and the group may not be (the
        review's I4): its citation keys, titles and creators stay out of them."""
        return f"item {self.key} ({self.data.get('itemType') or '?'})"

    @property
    def keys(self) -> set[str]:
        """Every citation key the item carries, native field and Extra lines."""
        found = {str(self.data.get("citationKey") or "").strip()}
        for line in str(self.data.get("extra") or "").splitlines():
            if match := _KEY_LINE.match(line):
                found.add(match[1])
        return found - {""}

    @property
    def dois(self) -> set[str]:
        found = {normalize_doi(str(self.data.get("DOI") or ""))}
        for line in str(self.data.get("extra") or "").splitlines():
            if match := _DOI_LINE.match(line):
                found.add(normalize_doi(match[1]))
        return found - {""}


def with_key_line(extra: str, key: str) -> str:
    """`extra` with a `Citation Key: <key>` line, every other line kept as it was."""
    if any((m := _KEY_LINE.match(line)) and m[1] == key for line in extra.splitlines()):
        return extra
    return f"{extra.rstrip(chr(10))}\nCitation Key: {key}" if extra.strip() else f"Citation Key: {key}"


def _creator_tuple(one: Mapping) -> tuple:
    if one.get("name"):
        return (one.get("creatorType", ""), str(one["name"]))
    return (one.get("creatorType", ""), str(one.get("lastName", "")), str(one.get("firstName", "")))


# ---------------------------------------------------------------------------
# The plan
# ---------------------------------------------------------------------------

CREATE, ADOPT, UPDATE, UNCHANGED = "create", "adopt", "update", "unchanged"


@dataclass
class Action:
    kind: str
    key: str
    item: str = ""  # the Zotero item's key; empty for a create
    changed: list[str] = field(default_factory=list)
    payload: dict | None = None


@dataclass
class Plan:
    actions: list[Action] = field(default_factory=list)
    reports: list[str] = field(default_factory=list)
    others: int = 0  # items in the group that are not ours and carry no key

    def of(self, kind: str) -> list[Action]:
        return [action for action in self.actions if action.kind == kind]

    def writes(self) -> list[Action]:
        return [action for action in self.actions if action.payload is not None]


def _new_item(t: Target) -> dict:
    """A create: the table's fields, the key twice, and the three properties the API does
    not call optional (`tags`, `collections`, `relations`) empty."""
    return {
        "itemType": t.item_type,
        **t.fields,
        "creators": t.creators,
        "citationKey": t.key,
        "extra": f"Citation Key: {t.key}",
        "tags": [],
        "collections": [],
        "relations": {},
    }


def _changes(t: Target, item: Item) -> tuple[dict, str]:
    """What to send `item` for `t`, and a report if its type differs from the entry's."""
    data, changes, report = item.data, {}, ""
    if data.get("itemType") == t.item_type:
        for name, value in t.fields.items():
            if str(data.get(name) or "") != value:
                changes[name] = value
        if [_creator_tuple(c) for c in data.get("creators") or []] != [
            _creator_tuple(c) for c in t.creators
        ]:
            changes["creators"] = t.creators
    else:
        report = (
            f"{t.key}: {item.name} is not a {t.item_type!r} as the entry is; key written, "
            "fields left as they are"
        )
    if data.get("itemType") not in NOT_REGULAR and str(data.get("citationKey") or "") != t.key:
        changes["citationKey"] = t.key
    extra = str(data.get("extra") or "")
    if with_key_line(extra, t.key) != extra:
        changes["extra"] = with_key_line(extra, t.key)
    return changes, report


def plan(targets: list[Target], items: list[Item]) -> Plan:
    """What the sync would do: pure, so every rule of the contract is testable.

    A report names our own keys (library.bib is public) and the group's items only by
    `Item.name`, never by a key, title or creator of theirs."""
    result = Plan()
    live = [i for i in items if i.data.get("itemType") not in NOT_REGULAR and not i.trashed]
    trash = [i for i in items if i.data.get("itemType") not in NOT_REGULAR and i.trashed
             and not i.data.get("parentItem")]

    def index(group: list[Item]) -> tuple[dict, dict]:
        by_key: dict[str, list[Item]] = {}
        by_doi: dict[str, list[Item]] = {}
        for item in group:
            for key in item.keys:
                by_key.setdefault(key, []).append(item)
            for doi in item.dois:
                by_doi.setdefault(doi, []).append(item)
        return by_key, by_doi

    by_key, by_doi = index(live)
    trash_key, trash_doi = index(trash)
    ours = {t.key for t in targets}
    two_keys = {item.key for item in live if len(item.keys) > 1}
    reported: set[str] = set()  # items a report already names

    def names(group: list[Item]) -> str:
        return ", ".join(i.name for i in sorted(group, key=lambda i: i.key))

    matches: list[tuple[Target, Item, str]] = []
    for t in targets:
        key_items = by_key.get(t.key, [])
        doi_items = by_doi.get(t.doi, []) if t.doi else []
        if len(key_items) > 1:
            result.reports.append(f"{t.key}: the key is on {len(key_items)} items ({names(key_items)}): touched neither")
        elif len(doi_items) > 1:
            result.reports.append(f"{t.key}: DOI {t.doi} is on {len(doi_items)} items ({names(doi_items)}): touched neither")
        elif key_items:
            matches.append((t, key_items[0], "key"))
        elif doi_items:
            if doi_items[0].keys - {t.key}:
                result.reports.append(f"{t.key}: {doi_items[0].name} has its DOI but carries another key: left alone")
                reported.add(doi_items[0].key)
            else:
                matches.append((t, doi_items[0], "doi"))
        elif binned := trash_key.get(t.key, []) or (trash_doi.get(t.doi, []) if t.doi else []):
            result.reports.append(
                f"{t.key}: {names(binned)} in the group's trash: not created again (a person trashed it; "
                "restore it, or empty it from the trash for the next run to create it)"
            )
        else:
            result.actions.append(Action(CREATE, t.key, payload=_new_item(t)))

    claims: dict[str, list[str]] = {}
    for t, item, _ in matches:
        claims.setdefault(item.key, []).append(t.key)
    for t, item, how in matches:
        if item.key in two_keys:
            result.reports.append(f"{t.key}: {item.name} carries more than one key: left alone")
            reported.add(item.key)
            continue
        if len(claims[item.key]) > 1:
            if claims[item.key][0] == t.key:
                result.reports.append(f"{item.name} is claimed by {', '.join(claims[item.key])}: touched by neither")
            continue
        changes, report = _changes(t, item)
        if report:
            result.reports.append(report)
        kind = ADOPT if how == "doi" else (UPDATE if changes else UNCHANGED)
        payload = {"key": item.key, **changes} if changes else None
        result.actions.append(Action(kind, t.key, item.key, sorted(changes), payload))

    matched = {item.key for _, item, _ in matches}
    for item in live:
        if item.key in reported or item.key in matched:
            continue
        if item.key in two_keys:
            result.reports.append(f"{item.name} carries more than one key: left alone")
        elif item.keys - ours:
            result.reports.append(f"{item.name} carries a key not in library.bib: left alone, never deleted")
        elif not item.keys:
            result.others += 1
    return result


# ---------------------------------------------------------------------------
# The API
# ---------------------------------------------------------------------------

#: `(method, url, headers, body, timeout) -> (status, headers, body)`: urllib by default,
#: a fake in the tests.
Transport = Callable[[str, str, dict, "bytes | None", float], "tuple[int, dict, bytes]"]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect. urllib's own handler copies the request's headers, the API key
    among them, to wherever a 3xx points, another host included, and turns a redirected POST
    into a GET (the review's M7). Refused, a 3xx comes back as its status and stops the run."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def urllib_transport(method, url, headers, body, timeout):
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return response.status, dict(response.headers.items()), response.read()
    except urllib.error.HTTPError as error:
        return error.code, dict((error.headers or {}).items()), error.read() or b""


class SyncError(RuntimeError):
    """The group could not be read or written as the contract needs. Exit 1."""


class Conflict(Exception):
    """The group changed after it was read (412): read it again and plan again."""


def _header(headers: Mapping, name: str) -> str:
    return next((str(v) for k, v in headers.items() if k.lower() == name.lower()), "")


class Client:
    """The group's items over Zotero's web API v3: read them all, write a batch."""

    def __init__(self, key: str, group: str = GROUP, transport: Transport = urllib_transport,
                 sleep: Callable[[float], None] = time.sleep):
        self.prefix = f"{API}/groups/{group}"
        self.headers = {
            "Zotero-API-Key": key,
            "Zotero-API-Version": "3",
            "User-Agent": USER_AGENT,
        }
        self.transport, self.sleep = transport, sleep

    def _wait(self, headers: Mapping) -> float:
        for name in ("Retry-After", "Backoff"):
            value = _header(headers, name)
            if value.strip().isdigit():
                return min(float(value), WAIT_CAP_SECONDS)
        return 0.0

    def request(self, method: str, url: str, body: bytes | None = None,
                extra: Mapping[str, str] | None = None) -> tuple[int, dict, bytes]:
        """One request, tried again after a 429 or 503 at most `RETRIES` times; a `Backoff`
        on any answer is waited out before the next request."""
        headers = {**self.headers, **(extra or {})}
        for attempt in range(RETRIES + 1):
            status, answer, payload = self.transport(method, url, headers, body, TIMEOUT_SECONDS)
            wait = self._wait(answer)
            if status in (429, 503) and attempt < RETRIES:
                self.sleep(wait or 5.0)
                continue
            if wait:
                self.sleep(wait)
            return status, answer, payload
        raise AssertionError("unreachable")  # pragma: no cover

    def _pages(self, path: str, trashed: bool) -> tuple[list[Item], set[str]]:
        """Every item at `path`, in pages of `PAGE`, and the library versions the pages gave.
        `Total-Results`, when given, decides when the read is done, and the count must come out
        to it: a short page with more to come is a part of the group (the review's M3), and a
        plan against part of the group creates what it did not see."""
        items: list[Item] = []
        versions: set[str] = set()
        while True:
            query = urllib.parse.urlencode({"format": "json", "limit": PAGE, "start": len(items)})
            status, headers, body = self.request("GET", f"{self.prefix}/{path}?{query}")
            if status != 200:
                raise SyncError(f"reading the group: HTTP {status} {body[:200]!r}")
            versions.add(_header(headers, "Last-Modified-Version"))
            page = json.loads(body or b"[]")
            if not isinstance(page, list):
                raise SyncError(f"reading the group: {path} did not answer a list")
            items += [Item(o["key"], int(o["version"]), o.get("data") or {}, trashed) for o in page]
            total = _header(headers, "Total-Results")
            if total.isdigit():
                if len(items) >= int(total) or not page:
                    if len(items) != int(total):
                        raise SyncError(f"reading the group: {len(items)} items of {total} in {path}")
                    return items, versions
            elif len(page) < PAGE:
                return items, versions

    def read(self) -> tuple[list[Item], int]:
        """Every top-level item, `/items/top` (which leaves the trash out), and every item in
        the trash, `/items/trash` (web_api/v3/basics, read 2026-12-03), with the library's
        version. Pages that disagree on the version mean the group moved under the read: read
        again, at most `ROUNDS` times."""
        for _ in range(ROUNDS):
            top, versions = self._pages("items/top", False)
            trash, more = self._pages("items/trash", True)
            trash = [i for i in trash if not i.data.get("parentItem")]  # a child counts for nothing
            versions |= more
            if "" in versions:
                raise SyncError("reading the group: no Last-Modified-Version in the answer")
            if len(versions) == 1 and next(iter(versions)).isdigit():
                return top + trash, int(next(iter(versions)))
        raise SyncError(f"the group kept changing while it was read ({ROUNDS} tries)")

    def write(self, objects: list[dict], version: int) -> tuple[int, dict]:
        """One batch of at most `BATCH`, with the library's version as the precondition.
        Returns the library's next version and the answer's `failed`. Raises `Conflict` on a
        412, for the request or for any object in it."""
        if len(objects) > BATCH:
            raise ValueError(f"{len(objects)} objects in one write; Zotero takes {BATCH}")
        status, headers, body = self.request(
            "POST",
            f"{self.prefix}/items",
            json.dumps(objects).encode(),
            {"Content-Type": "application/json", "If-Unmodified-Since-Version": str(version)},
        )
        if status == 412:
            raise Conflict()
        if status != 200:
            raise SyncError(f"writing to the group: HTTP {status} {body[:200]!r}")
        answer = json.loads(body or b"{}")
        if not isinstance(answer, dict):
            raise SyncError("writing to the group: the answer is not Zotero's write answer")
        failed = answer.get("failed") or {}
        if any(int((f or {}).get("code") or 0) == 412 for f in failed.values()):
            raise Conflict()
        after = _header(headers, "Last-Modified-Version")
        if not after.isdigit():
            raise SyncError("a write's answer carried no Last-Modified-Version; stopping")
        return int(after), failed


# ---------------------------------------------------------------------------
# Running it
# ---------------------------------------------------------------------------


def describe(result: Plan, *, entries: int, items: list[Item], version: int) -> list[str]:
    """The plan as lines a person reads: counts, then each action and each report."""
    trashed = sum(item.trashed for item in items)
    lines = [
        f"library.bib: {entries} entries; the group: {len(items) - trashed} items and {trashed} in "
        f"the trash (library version {version})",
        f"  {len(result.of(CREATE))} to create, {len(result.of(ADOPT))} to adopt, "
        f"{len(result.of(UPDATE))} to update, {len(result.of(UNCHANGED))} left alone as they are, "
        f"{len(result.reports)} reported, {result.others} other items not ours",
    ]
    for action in result.actions:
        if action.kind == CREATE:
            lines.append(f"create     {action.key} ({action.payload['itemType']})")
        elif action.kind == UNCHANGED:
            lines.append(f"unchanged  {action.key} = item {action.item}")
        else:
            lines.append(f"{action.kind:<10} {action.key} -> item {action.item}: {', '.join(action.changed)}")
    lines += [f"REPORT     {report}" for report in result.reports]
    return lines


def _summary(env: Mapping[str, str], lines: list[str]) -> None:
    """The run's lines on the workflow run's page, when GitHub gives a summary file."""
    path = env.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as summary:
            summary.write("## Zotero sync\n\n```\n" + "\n".join(lines) + "\n```\n")


def main(argv: list[str] | None = None, *, transport: Transport = urllib_transport,
         env: Mapping[str, str] | None = None, sleep: Callable[[float], None] = time.sleep,
         out: TextIO | None = None) -> int:
    env = os.environ if env is None else env
    out = out or sys.stdout
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true",
                      help="list what would be created, adopted, updated and reported (the default)")
    mode.add_argument("--write", action="store_true", help="write to the group (the workflow)")
    parser.add_argument("--library", type=Path, default=LIBRARY)
    parser.add_argument("--published", type=Path, default=references.PUBLISHED)
    parser.add_argument("--group", default=GROUP)
    args = parser.parse_args(argv)
    say = lambda line="": print(line, file=out, flush=True)  # noqa: E731

    key = (env.get(KEY_ENV) or "").strip()
    if not key:
        say(f"Zotero sync is off: {KEY_ENV} is not set (the `zotero` environment's secret). "
            "Nothing was read or written.")
        _summary(env, ["Zotero sync is off: no key."])
        return 0

    try:
        entries = references.parse(args.library.read_text(encoding="utf-8"))
        targets = [target(entry) for entry in entries]
    except (references.Malformed, Unmappable) as error:
        say(f"{args.library}: {error}")
        return 2
    problems = preflight(entries, references.published_keys(args.published.read_text(encoding="utf-8")))
    if problems:
        say(f"refused, nothing read or written: {args.library} breaks the published contract")
        for problem in problems:
            say(f"  {problem}")
        _summary(env, ["Refused: library.bib breaks the published contract."] + problems)
        return 2

    client = Client(key, args.group, transport, sleep)
    write = args.write
    say(f"Zotero sync, group {args.group}: " + ("writing" if write else "dry run, nothing is written"))
    try:
        for round_ in range(1, ROUNDS + 1):
            items, version = client.read()
            result = plan(targets, items)
            lines = describe(result, entries=len(entries), items=items, version=version)
            for line in lines:
                say(line)
            if not write:
                _summary(env, lines)
                return 0
            failures: list[str] = []
            try:
                batch = result.writes()
                for start in range(0, len(batch), BATCH):
                    chunk = batch[start : start + BATCH]
                    version, failed = client.write([a.payload for a in chunk], version)
                    for index, why in sorted(failed.items(), key=lambda kv: int(kv[0])):
                        action = chunk[int(index)]
                        failures.append(f"{action.kind} {action.key}: {why}")
            except Conflict:
                say(f"the group changed after it was read (412); reading it again "
                    f"(round {round_} of {ROUNDS})")
                continue
            for failure in failures:
                say(f"FAILED     {failure}")
            written = len(result.writes()) - len(failures)
            say(f"written: {written} of {len(result.writes())}; library version now {version}")
            _summary(env, lines + [f"FAILED     {f}" for f in failures])
            return 1 if failures else 0
        say(f"gave up: the group changed under every one of {ROUNDS} rounds")
        return 1
    except (SyncError, OSError, ValueError) as error:
        say(f"stopped: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
