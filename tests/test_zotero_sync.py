"""`tools/zotero_sync.py` against a fake Zotero group: never the network.

The sync copies `docs/references/library.bib` into the lab's Zotero group one way, under the
contract the PI settled with wl.works (`docs/superpowers/specs/2026-12-03-zotero-sync-design.md`).
What could go wrong without anyone seeing it is the group losing what people put there --
an item deleted, a tag or a collection cleared, an Extra line overwritten -- or two items
merged into one by a DOI match, so each of those has a test here against `FakeZotero`, which
keeps a group as the API describes one (web_api/v3, read 2026-12-03) and fails the test on any
`DELETE`, `PUT` or `PATCH`.

`tools/` is not swept by the mutation gate (`tools/mutation_gate.py` declares `wl_xcon/`), so,
as for `tools/check_references.py`, each check here was shown to fail with the module
deliberately broken in a scratch copy and then restored (2026-12-03).
"""

from __future__ import annotations

import importlib.util
import io
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "docs" / "references" / "library.bib"
WORKFLOW = ROOT / ".github" / "workflows" / "zotero.yml"

_SPEC = importlib.util.spec_from_file_location("wlx_zotero_sync", ROOT / "tools" / "zotero_sync.py")
zs = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = zs  # `dataclass` looks its module up while building `Target`
_SPEC.loader.exec_module(zs)

KEY = {"ZOTERO_API_KEY": "not-a-real-key"}


#: The real one, for the one test that builds the module's opener against local servers.
_BUILD_OPENER = urllib.request.build_opener


class _NoNetwork:
    """In place of the module's opener in every test: a request that reaches it fails the test.
    A test of the real transport replaces it with its own (2026-12-03: one request went out
    while the transport moved to `_OPENER` and its test still replaced `urlopen`)."""

    def open(self, request, timeout=None):
        pytest.fail(f"a test reached the network: {request.get_method()} {request.full_url}")


def _refuse(*args, **kwargs):
    pytest.fail(f"a test reached urllib past the module's opener: {args!r}")


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """No request leaves a test: through the module's opener, or past it through `urlopen` or a
    fresh opener (the re-review's Minor 1)."""
    monkeypatch.setattr(zs, "_OPENER", _NoNetwork())
    monkeypatch.setattr(urllib.request, "urlopen", _refuse)
    monkeypatch.setattr(urllib.request, "build_opener", _refuse)
PREFIX = "https://api.zotero.org/groups/6787402"


class FakeZotero:
    """A Zotero group as web_api/v3 describes it (read 2026-12-03), held in memory.

    `/items/top` pages with `limit`/`start` and answers `Total-Results` and the library's
    `Last-Modified-Version`; a child (`parentItem`) or a trashed item is not top-level, and
    `/items/trash` holds every trashed item, children included. A
    `POST /items` of at most 50 objects needs `If-Unmodified-Since-Version` to be the
    library's version (else 412), creates an object without a `key`, and updates one with
    a `key` by `PATCH` semantics: only the properties sent change. Any other write method
    fails the test, `DELETE` above all.

    It does not refuse a field the item type lacks, as Zotero would (a 400 for that object):
    `SCHEMA_42` and the table's test hold the table to the schema instead (the review's M8).
    """

    def __init__(self, items=(), version=10):
        self.version = version
        self.items: dict[str, dict] = {}
        for item in items:
            self.items[item["key"]] = {"version": version, "deleted": False, **item}
        self.requests: list[tuple[str, str]] = []
        self.posts: list[list[dict]] = []
        self.answer_412 = 0  # the next N writes answer 412, as if someone else wrote first
        self.object_412 = 0  # the next N writes fail their first object with code 412
        self.answer_429 = 0
        self.fail_with: dict[str, dict] = {}  # entry key -> a `failed` entry for its object
        self.next_key = 0

    def add(self, key, data, **extra):
        self.items[key] = {"key": key, "version": self.version, "data": data, "deleted": False, **extra}

    def __call__(self, method, url, headers, body, timeout):
        self.requests.append((method, url))
        assert url.startswith(PREFIX), url
        assert headers["Zotero-API-Version"] == "3"
        if method not in ("GET", "POST"):
            pytest.fail(f"the sync sent {method} {url}: it never deletes, puts or patches")
        if self.answer_429:
            self.answer_429 -= 1
            return 429, {"Retry-After": "7"}, b""
        if method == "GET":
            return self._read(url)
        return self._write(headers, json.loads(body))

    def _read(self, url):
        parsed = urllib.parse.urlsplit(url)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        if parsed.path.endswith("/items/top"):
            wanted = lambda i: not i["deleted"] and not i["data"].get("parentItem")  # noqa: E731
        else:
            assert parsed.path.endswith("/items/trash"), url
            wanted = lambda i: i["deleted"]  # noqa: E731
        top = [
            {"key": i["key"], "version": i["version"], "data": {**i["data"], "key": i["key"]}}
            for i in self.items.values()
            if wanted(i)
        ]
        start, limit = int(query.get("start", 0)), int(query.get("limit", 25))
        assert 1 <= limit <= 100
        page = top[start : start + limit]
        headers = {"Last-Modified-Version": str(self.version), "Total-Results": str(len(top))}
        return 200, headers, json.dumps(page).encode()

    def _write(self, headers, objects):
        if len(objects) > 50:
            return 413, {}, b"Too many items submitted"
        if headers.get("If-Unmodified-Since-Version") != str(self.version):
            return 412, {}, b"Library has been modified since specified version"
        if self.answer_412:
            self.answer_412 -= 1
            self.version += 1  # someone else wrote
            return 412, {}, b"Library has been modified since specified version"
        self.posts.append(objects)
        self.version += 1
        answer = {"successful": {}, "unchanged": {}, "failed": {}}
        for index, obj in enumerate(objects):
            ours = obj.get("citationKey") or ""
            if self.object_412 and index == 0:
                self.object_412 -= 1
                answer["failed"][str(index)] = {"key": obj.get("key", ""), "code": 412, "message": "changed"}
                continue
            if ours in self.fail_with:
                answer["failed"][str(index)] = self.fail_with[ours]
                continue
            if "key" in obj:
                item = self.items[obj["key"]]
                item["data"].update({k: v for k, v in obj.items() if k not in ("key", "version")})
                item["version"] = self.version
            else:
                self.next_key += 1
                key = f"NEW{self.next_key:05d}"
                self.items[key] = {"key": key, "version": self.version, "data": dict(obj), "deleted": False}
            answer["successful"][str(index)] = {"key": obj.get("key", ""), "version": self.version}
        return 200, {"Last-Modified-Version": str(self.version)}, json.dumps(answer).encode()

    def writes(self) -> list[dict]:
        return [obj for post in self.posts for obj in post]


def _bib(*entries: str) -> str:
    return "\n".join(entries)


def _article(key="schnapf1988spectral", doi="10.1017/S0952523800001917", extra=""):
    doi_line = f"  doi = {{{doi}}},\n" if doi else "  url = {https://example.org/paper},\n"
    return (
        f"@article{{{key},\n"
        "  author = {Schnapf, J. L. and Kraft, T. W. and Nunn, B. J. and Baylor, D. A.},\n"
        "  title = {Spectral sensitivity of primate photoreceptors},\n"
        "  journal = {Visual Neuroscience},\n  year = {1988},\n  volume = {1},\n"
        "  pages = {255--261},\n"
        f"{doi_line}{extra}"
        "  note = {checked 2026-10-08: full text PRIVATE-NOTE-TEXT},\n}\n"
    )


def _run(tmp_path, bib, fake, *args, env=KEY, sleep=None, published=None):
    """`main` on `bib`, its published list every key in it unless `published` says otherwise."""
    library = tmp_path / "library.bib"
    library.write_text(bib, encoding="utf-8")
    keys = published if published is not None else [e.key for e in zs.references.parse(bib)]
    listed = tmp_path / "published-keys.txt"
    listed.write_text("# published\n" + "".join(f"{key}\n" for key in keys), encoding="utf-8")
    out = io.StringIO()
    code = zs.main(
        ["--library", str(library), "--published", str(listed), *args],
        transport=fake,
        env=env,
        sleep=sleep or (lambda seconds: None),
        out=out,
    )
    return code, out.getvalue()


def _schnapf_data(**changes):
    """The group's copy of Schnapf et al. as the sync would have written it."""
    target = zs.target(zs.references.parse(_article())[0])
    data = {"itemType": "journalArticle", **target.fields, "creators": target.creators,
            "tags": [], "collections": [], "relations": {}}
    data.update(changes)
    return data


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------

#: Fields of each item type in Zotero's schema version 42, from
#: `https://api.zotero.org/itemTypeFields?itemType=<type>` and `/schema`, read 2026-12-03
#: (no key needed). Only the fields the table could name are listed.
SCHEMA_42 = {
    "journalArticle": {"title", "publicationTitle", "volume", "issue", "pages", "date", "DOI",
                       "citationKey", "url", "extra", "publisher", "place"},
    "bookSection": {"title", "bookTitle", "volume", "edition", "date", "publisher", "place",
                    "pages", "ISBN", "DOI", "citationKey", "url", "extra"},
    "conferencePaper": {"title", "proceedingsTitle", "publisher", "place", "date", "volume",
                        "pages", "DOI", "ISBN", "citationKey", "url", "extra"},
    "book": {"title", "volume", "edition", "date", "publisher", "place", "ISBN", "DOI",
             "citationKey", "url", "extra"},
    "report": {"title", "reportNumber", "institution", "place", "date", "pages", "DOI", "ISBN",
               "citationKey", "url", "extra"},
    "document": {"title", "date", "publisher", "place", "DOI", "citationKey", "url", "extra"},
}
#: Creator types of each, the same source and date.
CREATOR_TYPES_42 = {
    "journalArticle": {"author", "contributor", "editor", "translator", "reviewedAuthor"},
    "bookSection": {"author", "contributor", "editor", "bookAuthor", "translator", "seriesEditor"},
    "conferencePaper": {"author", "contributor", "editor", "translator", "seriesEditor"},
    "book": {"author", "contributor", "editor", "translator", "seriesEditor"},
    "report": {"author", "editor", "contributor", "translator", "seriesEditor"},
    "document": {"author", "contributor", "editor", "translator", "reviewedAuthor"},
}


def test_the_table_names_only_fields_and_creators_each_item_type_has():
    """A field the item type lacks is a 400 for the whole batch, so the table holds to schema 42."""
    for bib, item_type in zs.TYPES.items():
        fields = set(zs.TABLE[bib].values()) | {"date", "citationKey", "extra"}
        assert fields <= SCHEMA_42[item_type], (bib, fields - SCHEMA_42[item_type])
        assert set(zs.CREATORS[bib].values()) <= CREATOR_TYPES_42[item_type], bib


def test_every_field_the_library_carries_is_mapped_or_dropped_by_name():
    """A new kind of field in `library.bib` fails here rather than vanishing on the way to
    Zotero: each is in the table, a creator, the date, or `DROPPED` with its reason."""
    entries = zs.references.parse(LIBRARY.read_text(encoding="utf-8"))
    assert [(e.key, zs.unmapped(e)) for e in entries if zs.unmapped(e)] == []
    targets = [zs.target(e) for e in entries]  # and every entry maps
    assert len(targets) == len(entries)
    entry = zs.references.parse(_article(extra="  keywords = {cones},\n"))[0]
    assert zs.unmapped(entry) == {"keywords"}


def test_the_note_and_the_short_name_are_never_sent():
    entry = zs.references.parse(_article(extra="  shortauthor = {SKNB},\n  howpublished = {x},\n"))[0]
    sent = json.dumps(zs._new_item(zs.target(entry)))
    assert "PRIVATE-NOTE-TEXT" not in sent and "checked 2026" not in sent
    assert "SKNB" not in sent and "howpublished" not in sent


@pytest.mark.parametrize(
    "value, pages, expected",
    [
        ("Allard, R{\\'e}my", False, "Allard, Rémy"),
        ("Correa, {\\'A}ngel", False, "Correa, Ángel"),
        ('Sch{\\"o}lvinck', False, "Schölvinck"),
        ("Est\\'{e}vez", False, "Estévez"),
        ("the rhesus macaque (\\emph{Macaca mulatta})", False, "the rhesus macaque (Macaca mulatta)"),
        ("A function, {V*($\\lambda$)}, for daylight", False, "A function, V*(λ), for daylight"),
        ("Research \\& Development", False, "Research & Development"),
        ("Axes -- Part 1", False, "Axes – Part 1"),
        ("523--525", True, "523-525"),
        ("On {Macaca} cones", False, "On Macaca cones"),
    ],
)
def test_latex_is_undone(value, pages, expected):
    assert zs.delatex(value, pages=pages) == expected


def test_a_url_and_a_doi_are_sent_as_written():
    """An address is not text: `--` in a URL is two hyphens, not an en dash."""
    entry = zs.references.parse(_article(doi="").replace(
        "https://example.org/paper", "https://example.org/a--b_{c}"))[0]
    assert zs.target(entry).fields["url"] == "https://example.org/a--b_{c}"


def test_a_latex_command_the_table_does_not_know_is_refused_with_its_key(tmp_path):
    with pytest.raises(ValueError, match="does not know"):
        zs.delatex("\\textsc{CIE}")
    bad = _article().replace("Spectral sensitivity", "\\textsc{Spectral} sensitivity")
    fake = FakeZotero()
    code, out = _run(tmp_path, bad, fake)
    assert code == 2 and "schnapf1988spectral" in out and fake.requests == []


def test_creators():
    assert zs.creator("Schnapf, J. L.", "author") == {
        "creatorType": "author", "firstName": "J. L.", "lastName": "Schnapf"}
    assert zs.creator("{CIE}", "author") == {"creatorType": "author", "name": "CIE"}
    assert zs.creator("van Norren, Dirk", "author")["lastName"] == "van Norren"
    assert zs.creator("J. L. Schnapf", "editor") == {
        "creatorType": "editor", "firstName": "J. L.", "lastName": "Schnapf"}
    assert zs.creator("{Smith} Jones, A.", "author")["lastName"] == "Smith Jones"
    entry = zs.references.parse(
        "@article{ibl2021standardized,\n"
        "  author = {{The International Brain Laboratory} and Doe, Jane},\n  title = {T},\n"
        "  year = {2021},\n}\n"
    )[0]
    assert zs.target(entry).creators == [
        {"creatorType": "author", "name": "The International Brain Laboratory"},
        {"creatorType": "author", "firstName": "Jane", "lastName": "Doe"},
    ]


def test_a_month_macro_is_the_dates_month():
    entry = zs.references.parse(_article(extra="\tmonth = mar,\n"))[0]
    assert zs.target(entry).fields["date"] == "1988-03"
    assert zs.target(zs.references.parse(_article())[0]).fields["date"] == "1988"


@pytest.mark.parametrize(
    "raw", ["10.1017/S0952523800001917", "https://doi.org/10.1017/s0952523800001917",
            "doi:10.1017/S0952523800001917", "DOI: 10.1017/S0952523800001917",
            "http://dx.doi.org/10.1017/S0952523800001917", " 10.1017/S0952523800001917 "],
)
def test_a_doi_is_read_without_its_prefix_or_its_case(raw):
    assert zs.normalize_doi(raw) == "10.1017/s0952523800001917"


# ---------------------------------------------------------------------------
# The contract, against the fake group
# ---------------------------------------------------------------------------


def test_an_empty_group_gets_every_entry_created_with_its_key_twice(tmp_path):
    fake = FakeZotero()
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0, out
    (sent,) = fake.writes()
    assert sent["itemType"] == "journalArticle"
    assert sent["citationKey"] == "schnapf1988spectral"
    assert sent["extra"] == "Citation Key: schnapf1988spectral"
    assert (sent["tags"], sent["collections"], sent["relations"]) == ([], [], {})
    assert sent["pages"] == "255-261" and sent["date"] == "1988"
    assert sent["creators"][0] == {"creatorType": "author", "firstName": "J. L.", "lastName": "Schnapf"}


@pytest.mark.parametrize(
    "carries",
    [{"citationKey": "schnapf1988spectral"}, {"extra": "Citation Key: schnapf1988spectral"}],
)
def test_an_item_carrying_our_key_is_found_by_it_and_updated_in_place(tmp_path, carries):
    """By the native field or the Extra line, even with no DOI and a stale title."""
    fake = FakeZotero()
    fake.add("ABCD2345", _schnapf_data(title="Old title", DOI="", **carries))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0, out
    (sent,) = fake.writes()
    assert sent["key"] == "ABCD2345" and sent["title"] == "Spectral sensitivity of primate photoreceptors"
    assert "update     schnapf1988spectral -> item ABCD2345" in out
    assert len(fake.items) == 1


@pytest.mark.parametrize("doi", ["https://doi.org/10.1017/s0952523800001917", "doi:10.1017/S0952523800001917"])
def test_an_item_with_our_doi_and_no_key_is_adopted(tmp_path, doi):
    fake = FakeZotero()
    fake.add("WXYZ6789", _schnapf_data(DOI=doi, extra="PMID: 3154798"))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0, out
    (sent,) = fake.writes()
    assert sent["key"] == "WXYZ6789"
    assert sent["citationKey"] == "schnapf1988spectral"
    assert sent["extra"] == "PMID: 3154798\nCitation Key: schnapf1988spectral"
    assert sent["DOI"] == "10.1017/S0952523800001917"
    assert "adopt      schnapf1988spectral -> item WXYZ6789" in out


def test_a_doi_in_an_extra_line_is_matched_too(tmp_path):
    fake = FakeZotero()
    data = _schnapf_data(extra="DOI: 10.1017/S0952523800001917")
    data.pop("DOI")
    fake.add("WXYZ6789", data)
    code, out = _run(tmp_path, _article(), fake)
    assert code == 0 and "adopt      schnapf1988spectral -> item WXYZ6789" in out


def test_an_entry_without_a_doi_matches_by_key_only(tmp_path):
    """31 entries of 258 have no DOI (2026-12-03); a URL is not matched on."""
    fake = FakeZotero()
    fake.add("URLONLY1", _schnapf_data(DOI="", url="https://example.org/paper"))
    code, out = _run(tmp_path, _article(doi=""), fake, "--write")
    assert code == 0, out
    (sent,) = fake.writes()
    assert "key" not in sent and len(fake.items) == 2


def test_a_doi_on_two_items_touches_neither_and_is_reported(tmp_path):
    fake = FakeZotero()
    fake.add("DUPE0001", _schnapf_data(DOI="10.1017/S0952523800001917", title="x"))
    fake.add("DUPE0002", _schnapf_data(DOI="https://doi.org/10.1017/s0952523800001917", title="y"))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0, out
    assert fake.writes() == []
    assert ("DOI 10.1017/s0952523800001917 is on 2 items (item DUPE0001 (journalArticle), "
            "item DUPE0002 (journalArticle)): touched neither") in out
    assert {i["data"]["title"] for i in fake.items.values()} == {"x", "y"}


def test_a_doi_on_two_items_touches_neither_even_when_one_carries_our_key(tmp_path):
    fake = FakeZotero()
    fake.add("DUPE0001", _schnapf_data(citationKey="schnapf1988spectral", title="x"))
    fake.add("DUPE0002", _schnapf_data(title="y"))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0 and fake.writes() == [] and "touched neither" in out


def test_a_key_on_two_items_touches_neither_and_is_reported(tmp_path):
    fake = FakeZotero()
    fake.add("KEYS0001", _schnapf_data(DOI="", citationKey="schnapf1988spectral", title="x"))
    fake.add("KEYS0002", _schnapf_data(DOI="", extra="Citation Key: schnapf1988spectral", title="y"))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0 and fake.writes() == []
    assert ("the key is on 2 items (item KEYS0001 (journalArticle), item KEYS0002 (journalArticle)): "
            "touched neither") in out


def test_an_item_carrying_two_keys_is_left_alone(tmp_path):
    fake = FakeZotero()
    fake.add("TWO00001", _schnapf_data(citationKey="schnapf1988spectral",
                                       extra="Citation Key: schnapf1988other", title="x"))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0 and fake.writes() == []
    assert "schnapf1988spectral: item TWO00001 (journalArticle) carries more than one key: left alone" in out
    assert "schnapf1988other" not in out  # the other key is not ours to print (the review's I4)


def test_an_item_found_by_doi_that_carries_another_key_is_left_alone(tmp_path):
    """Someone's citation of that item, by another key, is not ours to rewrite."""
    fake = FakeZotero()
    fake.add("OTHER001", _schnapf_data(citationKey="Schnapf1988"))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0 and fake.writes() == []
    assert "item OTHER001 (journalArticle) has its DOI but carries another key: left alone" in out
    assert "Schnapf1988" not in out


def test_an_item_two_entries_would_claim_is_touched_by_neither():
    """Two entries with one DOI are refused before any request (`preflight`), so this is the
    plan's own guard, held directly: neither entry touches the item."""
    item = zs.Item("CLAIM001", 1, _schnapf_data())
    one, two = (zs.target(e) for e in zs.references.parse(
        _bib(_article(), _article(key="schnapf1988spectralb"))))
    result = zs.plan([one, two], [item])
    assert result.writes() == []
    assert result.reports == [
        "item CLAIM001 (journalArticle) is claimed by schnapf1988spectral, schnapf1988spectralb: "
        "touched by neither"
    ]


def test_nothing_is_ever_deleted_and_a_key_that_left_the_file_is_reported(tmp_path):
    fake = FakeZotero()
    fake.add("GONE0001", _schnapf_data(DOI="10.1/gone", citationKey="gone2000paper"))
    fake.add("THEIRS01", _schnapf_data(DOI="10.1/theirs", title="Someone's own item"))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0, out
    assert all(method in ("GET", "POST") for method, _ in fake.requests)
    assert "item GONE0001 (journalArticle) carries a key not in library.bib: left alone, never deleted" in out
    assert "gone2000paper" not in out
    assert {"GONE0001", "THEIRS01"} <= set(fake.items)
    assert not any(obj.get("key") in ("GONE0001", "THEIRS01") for obj in fake.writes())
    assert "1 other items not ours" in out


def test_tags_collections_relations_attachments_and_notes_are_untouched(tmp_path):
    fake = FakeZotero()
    fake.add("WXYZ6789", _schnapf_data(
        title="Old title", tags=[{"tag": "cones"}], collections=["COLL0001"],
        relations={"dc:replaces": "http://zotero.org/groups/6787402/items/OLD00001"},
        extra="tex.howpublished: x\nOriginal Date: 1988-05"))
    fake.add("ATTACH01", {"itemType": "attachment", "parentItem": "WXYZ6789", "title": "PDF",
                          "linkMode": "imported_file", "tags": [], "relations": {}})
    fake.add("NOTE0001", {"itemType": "note", "parentItem": "WXYZ6789", "note": "<p>read</p>",
                          "tags": [], "relations": {}})
    fake.add("STANDNOT", {"itemType": "note", "note": "<p>standalone</p>", "tags": [], "relations": {}})
    before = json.loads(json.dumps(fake.items))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0, out
    (sent,) = fake.writes()
    assert not {"tags", "collections", "relations"} & set(sent), sent
    item = fake.items["WXYZ6789"]["data"]
    assert item["tags"] == [{"tag": "cones"}] and item["collections"] == ["COLL0001"]
    assert item["relations"] == before["WXYZ6789"]["data"]["relations"]
    assert item["extra"] == "tex.howpublished: x\nOriginal Date: 1988-05\nCitation Key: schnapf1988spectral"
    for key in ("ATTACH01", "NOTE0001", "STANDNOT"):
        assert fake.items[key] == before[key], key


def test_only_the_fields_the_entry_carries_are_sent(tmp_path):
    """The group's `issue`, `abstractNote` and `ISSN` are not in the entry: left as they are."""
    fake = FakeZotero()
    fake.add("WXYZ6789", _schnapf_data(volume="2", issue="3", abstractNote="Cones.", ISSN="0952-5238",
                                       citationKey="schnapf1988spectral",
                                       extra="Citation Key: schnapf1988spectral"))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0, out
    (sent,) = fake.writes()
    assert sent == {"key": "WXYZ6789", "volume": "1"}
    data = fake.items["WXYZ6789"]["data"]
    assert (data["issue"], data["abstractNote"], data["ISSN"]) == ("3", "Cones.", "0952-5238")


def test_an_item_of_another_type_gets_the_key_only_and_is_reported(tmp_path):
    fake = FakeZotero()
    fake.add("PREPRINT", _schnapf_data(itemType="preprint", title="A different title"))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0, out
    (sent,) = fake.writes()
    assert set(sent) == {"key", "citationKey", "extra"}
    assert "item PREPRINT (preprint) is not a 'journalArticle' as the entry is" in out


def test_an_item_as_the_entry_has_it_is_left_alone(tmp_path):
    fake = FakeZotero()
    fake.add("SAME0001", _schnapf_data(citationKey="schnapf1988spectral",
                                       extra="Citation Key: schnapf1988spectral"))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0 and fake.posts == []
    assert "unchanged  schnapf1988spectral = item SAME0001" in out


def test_the_dry_run_is_the_default_and_writes_nothing(tmp_path):
    for args in ((), ("--dry-run",)):
        fake = FakeZotero()
        fake.add("WXYZ6789", _schnapf_data(title="Old title"))
        code, out = _run(tmp_path, _bib(_article(), _article(key="baylor1987spectral", doi="10.1/b")),
                         fake, *args)
        assert code == 0, out
        assert [m for m, _ in fake.requests] == ["GET", "GET"] and fake.posts == []
        assert "dry run, nothing is written" in out
        assert "1 to create, 1 to adopt" in out


def test_the_write_and_the_dry_run_flags_exclude_each_other(tmp_path):
    with pytest.raises(SystemExit):
        _run(tmp_path, _article(), FakeZotero(), "--write", "--dry-run")


def test_writes_go_in_batches_of_at_most_fifty(tmp_path):
    entries = [_article(key=f"schnapf1988spectral{chr(98 + i // 26)}{chr(97 + i % 26)}",
                        doi=f"10.1/{i}") for i in range(51)]
    fake = FakeZotero()
    code, out = _run(tmp_path, _bib(*entries), fake, "--write")
    assert code == 0, out
    assert [len(post) for post in fake.posts] == [50, 1]
    assert len(fake.items) == 51
    with pytest.raises(ValueError, match="51 objects"):
        zs.Client("k", transport=fake).write([{}] * 51, fake.version)


def test_the_library_round_trips(tmp_path):
    """The whole library into an empty group, then again: the second run has nothing to do."""
    fake = FakeZotero()
    bib = LIBRARY.read_text(encoding="utf-8")
    code, out = _run(tmp_path, bib, fake, "--write")
    entries = len(zs.references.parse(bib))
    assert code == 0, out
    assert f"{entries} to create" in out and len(fake.items) == entries
    assert [len(p) for p in fake.posts] == [50] * (entries // 50) + [entries % 50]
    code, out = _run(tmp_path, bib, fake, "--write")
    assert code == 0, out
    assert f"0 to create, 0 to adopt, 0 to update, {entries} left alone" in out


def test_a_version_conflict_is_read_again_and_planned_again(tmp_path):
    fake = FakeZotero()
    fake.answer_412 = 1
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0, out
    assert "the group changed after it was read (412); reading it again (round 1 of 3)" in out
    assert [m for m, _ in fake.requests] == ["GET", "GET", "POST", "GET", "GET", "POST"]
    assert len(fake.items) == 1


def test_a_conflict_on_one_object_is_read_again_without_creating_twice(tmp_path):
    fake = FakeZotero()
    fake.object_412 = 1
    code, out = _run(tmp_path, _bib(_article(), _article(key="baylor1987spectral", doi="10.1/b")),
                     fake, "--write")
    assert code == 0, out
    assert "reading it again" in out
    keys = sorted(i["data"]["citationKey"] for i in fake.items.values())
    assert keys == ["baylor1987spectral", "schnapf1988spectral"]


def test_conflicts_are_bounded(tmp_path):
    fake = FakeZotero()
    fake.answer_412 = 99
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 1
    assert "gave up: the group changed under every one of 3 rounds" in out
    assert [m for m, _ in fake.requests].count("GET") == 2 * zs.ROUNDS  # top and trash, a round


def test_a_failed_object_fails_the_run_and_says_which(tmp_path):
    fake = FakeZotero()
    fake.fail_with["schnapf1988spectral"] = {"key": "", "code": 400, "message": "Invalid field"}
    code, out = _run(tmp_path, _bib(_article(), _article(key="baylor1987spectral", doi="10.1/b")),
                     fake, "--write")
    assert code == 1
    assert "FAILED     create schnapf1988spectral: {'key': '', 'code': 400" in out
    assert "written: 1 of 2" in out


def test_a_rate_limit_is_waited_out_and_bounded(tmp_path):
    slept = []
    fake = FakeZotero()
    fake.answer_429 = 2
    code, out = _run(tmp_path, _article(), fake, sleep=slept.append)
    assert code == 0 and slept == [7.0, 7.0]
    fake = FakeZotero()
    fake.answer_429 = 99
    code, out = _run(tmp_path, _article(), fake)
    assert code == 1 and "HTTP 429" in out
    assert len(fake.requests) == zs.RETRIES + 1


def test_a_long_wait_is_capped():
    client = zs.Client("k")
    assert client._wait({"Retry-After": "3600"}) == 60  # the design's cap, not the constant
    assert client._wait({"backoff": "12"}) == 12


def test_reading_pages_through_the_group(tmp_path):
    fake = FakeZotero()
    for i in range(130):
        fake.add(f"OTHER{i:03d}", {"itemType": "book", "title": f"b{i}", "tags": []})
    items, version = zs.Client("k", transport=fake).read()
    assert len(items) == 130 and version == fake.version
    read = [(urllib.parse.urlsplit(u).path.rsplit("/", 1)[1],
             dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(u).query))["start"]) for _, u in fake.requests]
    assert read == [("top", "0"), ("top", "100"), ("trash", "0")]


def test_a_group_that_moves_under_the_read_is_read_again():
    fake = FakeZotero()
    for i in range(130):
        fake.add(f"OTHER{i:03d}", {"itemType": "book", "title": f"b{i}"})
    pages = []

    def moving(method, url, headers, body, timeout):
        status, answer, payload = fake(method, url, headers, body, timeout)
        pages.append(url)
        if len(pages) == 1:
            fake.version += 1  # someone writes between the first and second page
        return status, answer, payload

    items, version = zs.Client("k", transport=moving).read()
    assert len(pages) == 6 and len(items) == 130 and version == fake.version


# ---------------------------------------------------------------------------
# No key, and the transport
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("env", [{}, {"ZOTERO_API_KEY": ""}, {"ZOTERO_API_KEY": "  "}])
def test_without_a_key_the_sync_is_off_and_succeeds(tmp_path, env):
    """CI stays green until the PI adds the secret: nothing is read or written."""
    fake = FakeZotero()
    summary = tmp_path / "summary.md"
    code, out = _run(tmp_path, _article(), fake, "--write", env={**env, "GITHUB_STEP_SUMMARY": str(summary)})
    assert code == 0
    assert out.startswith("Zotero sync is off: ZOTERO_API_KEY is not set")
    assert fake.requests == []
    assert "Zotero sync is off" in summary.read_text()


def test_the_transport_sends_the_key_the_version_and_a_neutral_agent(monkeypatch):
    """No network: the opener is replaced. No personal detail goes into a request."""
    asked = []

    class Answer(io.BytesIO):
        status = 200
        headers = {"Last-Modified-Version": "5", "Total-Results": "0"}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class Opener:
        def open(self, request, timeout):
            asked.append((request.get_method(), request.full_url, dict(request.header_items()), timeout))
            return Answer(b"[]")

    monkeypatch.setattr(zs, "_OPENER", Opener())
    items, version = zs.Client("the-key").read()
    assert (items, version) == ([], 5)
    assert [(m, u) for m, u, _, _ in asked] == [
        ("GET", f"{PREFIX}/items/top?format=json&limit=100&start=0"),
        ("GET", f"{PREFIX}/items/trash?format=json&limit=100&start=0"),
    ]
    _, _, headers, timeout = asked[0]
    assert headers == {"Zotero-api-key": "the-key", "Zotero-api-version": "3",
                       "User-agent": "wl-xcon-zotero-sync/1.0"}
    assert timeout == zs.TIMEOUT_SECONDS

    class Refusing:
        def open(self, request, timeout):
            raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {"X": "y"}, io.BytesIO(b"no"))

    monkeypatch.setattr(zs, "_OPENER", Refusing())
    assert zs.urllib_transport("GET", PREFIX, {}, None, 1) == (403, {"X": "y"}, b"no")


def test_a_redirect_is_refused_and_the_key_never_follows_it(monkeypatch):
    """The review's M7, on two local servers and no other network: the first answers a POST
    with a 302 to the second, on another port. The real opener must not follow it, so the second
    never sees the key, and the run stops on the 302."""
    import http.server
    import threading

    seen = []

    class Target(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(dict(self.headers))  # a followed 302 arrives here as a GET
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    class Redirect(Target):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))  # read it all, or the
            self.send_response(302)  # client's send can meet a reset socket
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/elsewhere")
            self.end_headers()

    target = http.server.HTTPServer(("127.0.0.1", 0), Target)
    redirect = http.server.HTTPServer(("127.0.0.1", 0), Redirect)
    for server in (target, redirect):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(zs, "_OPENER", _BUILD_OPENER(zs._NoRedirect))
        status, _, _ = zs.urllib_transport(
            "POST", f"http://127.0.0.1:{redirect.server_port}/items",
            {"Zotero-API-Key": "the-key"}, b"[]", 5)
    finally:
        for server in (target, redirect):
            server.shutdown()
            server.server_close()
    assert status == 302 and seen == []
    client = zs.Client("k", transport=lambda *a: (302, {"Location": "x"}, b""))
    with pytest.raises(zs.SyncError, match="HTTP 302"):
        client.write([{}], 1)


def test_a_write_answer_that_is_not_an_object_stops_the_run():
    client = zs.Client("k", transport=lambda *a: (200, {"Last-Modified-Version": "2"}, b"[]"))
    with pytest.raises(zs.SyncError, match="not Zotero's write answer"):
        client.write([{}], 1)


def test_a_refused_read_stops_the_run(tmp_path):
    def forbidden(method, url, headers, body, timeout):
        return 403, {}, b"Forbidden"

    code, out = _run(tmp_path, _article(), forbidden, "--write")
    assert code == 1 and "stopped: reading the group: HTTP 403" in out


def test_the_writes_carry_the_librarys_version(tmp_path):
    seen = []
    fake = FakeZotero(version=41)

    def watching(method, url, headers, body, timeout):
        if method == "POST":
            seen.append((headers["If-Unmodified-Since-Version"], headers["Content-Type"]))
            assert "Zotero-Write-Token" not in headers
        return fake(method, url, headers, body, timeout)

    entries = [_article(key=f"schnapf1988spectral{chr(98 + i // 26)}{chr(97 + i % 26)}",
                        doi=f"10.1/{i}") for i in range(51)]
    code, out = _run(tmp_path, _bib(*entries), watching, "--write")
    assert code == 0, out
    assert seen == [("41", "application/json"), ("42", "application/json")]


# ---------------------------------------------------------------------------
# The workflow
# ---------------------------------------------------------------------------


def _workflow() -> dict:
    import yaml  # the `contract` extra, which every CI job installs

    return yaml.safe_load(WORKFLOW.read_text())


def test_the_workflow_runs_on_main_pushes_of_the_library_and_by_hand_only():
    spec = _workflow()
    triggers = spec.get("on", spec.get(True))  # YAML 1.1 reads a bare `on` as true
    assert set(triggers) == {"push", "workflow_dispatch"}, "never pull_request, never a schedule"
    assert triggers["push"]["branches"] == ["main"]
    assert triggers["push"]["paths"] == ["docs/references/library.bib"]
    assert spec["permissions"] == {"contents": "read"}


MODE = "${{ (github.event_name == 'push' || inputs.write) && '--write' || '--dry-run' }}"


def _mode(event: str, write: bool | None) -> str:
    """`MODE` as GitHub evaluates it: `a && b || c` is `b` when `a` is truthy, else `c`; an
    input not given (a push) is null, which is falsy."""
    return "--write" if (event == "push" or bool(write)) else "--dry-run"


def test_the_workflow_writes_from_main_in_the_zotero_environment():
    (job,) = _workflow()["jobs"].values()
    assert job["environment"] == "zotero"
    assert job["if"] == "github.ref == 'refs/heads/main'"
    (step,) = [s for s in job["steps"] if "tools/zotero_sync.py" in s.get("run", "")]
    assert step["run"] == 'python3 tools/zotero_sync.py "$MODE"'
    assert step["env"] == {"ZOTERO_API_KEY": "${{ secrets.ZOTERO_API_KEY }}", "MODE": MODE}
    assert "ci.yml" not in str(WORKFLOW)


def test_the_button_is_a_dry_run_unless_its_box_is_ticked_and_a_push_writes():
    """The PI's ruling on the review's I1: pressing Run workflow shows what would happen."""
    spec = _workflow()
    write = spec.get("on", spec.get(True))["workflow_dispatch"]["inputs"]["write"]
    assert (write["type"], write["default"]) == ("boolean", False)
    assert _mode("push", None) == "--write"
    assert _mode("workflow_dispatch", False) == "--dry-run"
    assert _mode("workflow_dispatch", True) == "--write"


def test_the_actions_holding_the_key_are_pinned_by_commit():
    """The review's M6: a moved tag would run new code beside the write key."""
    (job,) = _workflow()["jobs"].values()
    uses = [step["uses"] for step in job["steps"] if "uses" in step]
    assert uses and all(re.fullmatch(r"actions/[a-z-]+@[0-9a-f]{40}", use) for use in uses), uses
    (checkout,) = [step for step in job["steps"] if step.get("uses", "").startswith("actions/checkout@")]
    assert checkout["with"]["persist-credentials"] is False


# ---------------------------------------------------------------------------
# Refused before any request: the published contract (the review's I2 and I3)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bib, published, said",
    [
        (_article(), ["schnapf1988spectral", "gone2000paper"],
         "published key 'gone2000paper' is not in library.bib"),
        (_article(), [], "key 'schnapf1988spectral' is not in published-keys.txt"),
        (_article(extra="  note2 = {x},\n").replace("note2", "keywords"), None,
         "schnapf1988spectral: the table would drop keywords without a word"),
        (_article().replace("full text PRIVATE", "full text; withdrawn PRIVATE"), None,
         "schnapf1988spectral: says withdrawn, but not `withdrawn YYYY-MM-DD: <why>`"),
        (_bib(_article(), _article(key="schnapf1988spectralb", doi="https://doi.org/10.1017/s0952523800001917")),
         None, "DOI 10.1017/s0952523800001917 is on 2 entries (schnapf1988spectral, schnapf1988spectralb)"),
    ],
)
def test_a_library_that_breaks_the_contract_is_refused_before_any_request(tmp_path, bib, published, said):
    """`zotero.yml` runs beside CI, not after it, so the sync holds itself to the suite's rules:
    published keys both ways, the withdrawn note's form, one DOI to an entry, and no field
    dropped without a word."""
    fake = FakeZotero()
    code, out = _run(tmp_path, bib, fake, "--write", published=published)
    assert code == 2, out
    assert fake.requests == []
    assert "refused, nothing read or written" in out and said in out


def test_the_preflight_passes_the_library_as_it_stands():
    entries = zs.references.parse(LIBRARY.read_text(encoding="utf-8"))
    published = zs.references.published_keys(zs.references.PUBLISHED.read_text(encoding="utf-8"))
    assert zs.preflight(entries, published) == []


def test_a_drop_that_depends_on_the_type_is_not_a_drop_for_another():
    """The review's M2: `pages` is dropped on a `@misc` (`document` has none) but a
    `@techreport`'s `report` has pages, so there it is a field the table would lose."""
    misc, report = zs.references.parse(
        "@misc{a2000b,\n  pages = {1--2},\n}\n\n@techreport{c2001d,\n  pages = {1--2},\n}\n")
    assert zs.unmapped(misc) == set() and zs.unmapped(report) == {"pages"}
    (article,) = zs.references.parse("@article{e2002f,\n  publisher = {P},\n}\n")
    assert zs.unmapped(article) == {"publisher"}


# ---------------------------------------------------------------------------
# What a report may name (the review's I4)
# ---------------------------------------------------------------------------


def test_reports_name_the_groups_items_by_opaque_key_and_type_only(tmp_path):
    """The run log of this public repository is public, and the group may not be: a lab
    member's citation keys, titles and creators never reach it. Our own keys may."""
    fake = FakeZotero()
    secret = {"title": "UNPUBLISHED-TITLE", "creators": [{"creatorType": "author", "lastName": "PRIVATE-AUTHOR"}]}
    fake.add("FOREIGN1", {"itemType": "book", "citationKey": "smith2027secret", **secret})
    fake.add("FOREIGN2", {"itemType": "book", "extra": "Citation Key: doe2027hidden\nCitation Key: doe2027other", **secret})
    fake.add("FOREIGN3", {"itemType": "journalArticle", "DOI": "10.1017/S0952523800001917",
                          "citationKey": "roe2027private", **secret})
    fake.add("FOREIGN4", {"itemType": "preprint", "citationKey": "schnapf1988spectralb", **secret})
    summary = tmp_path / "summary.md"
    code, out = _run(tmp_path, _bib(_article(), _article(key="schnapf1988spectralb", doi="10.1/b")),
                     fake, env={**KEY, "GITHUB_STEP_SUMMARY": str(summary)})
    assert code == 0, out
    for text in (out, summary.read_text()):
        for private in ("smith2027secret", "doe2027hidden", "doe2027other", "roe2027private",
                        "UNPUBLISHED-TITLE", "PRIVATE-AUTHOR"):
            assert private not in text, private
    assert "item FOREIGN1 (book) carries a key not in library.bib" in out
    assert "item FOREIGN2 (book) carries more than one key: left alone" in out
    assert "item FOREIGN3 (journalArticle) has its DOI but carries another key" in out
    assert "schnapf1988spectralb: item FOREIGN4 (preprint) is not a 'journalArticle'" in out


# ---------------------------------------------------------------------------
# The minor findings
# ---------------------------------------------------------------------------


def test_and_others_is_not_an_author():
    """The review's M1: `siegle2021survey` ends `and others`, BibTeX's et al."""
    (entry,) = zs.references.parse(
        "@article{a2000b,\n  author = {Doe, Jane and Roe, Rick and others},\n  title = {T},\n}\n")
    assert [c["lastName"] for c in zs.target(entry).creators] == ["Doe", "Roe"]
    library = zs.references.parse(LIBRARY.read_text(encoding="utf-8"))
    for entry in library:
        assert all(c.get("lastName") != "others" for c in zs.target(entry).creators), entry.key


def test_a_short_page_with_more_to_come_is_read_on():
    """The review's M3: `Total-Results`, when given, decides when the read is done."""
    fake = FakeZotero()
    for i in range(130):
        fake.add(f"OTHER{i:03d}", {"itemType": "book", "title": f"b{i}"})

    def short_pages(method, url, headers, body, timeout):
        status, answer, payload = fake(method, url, headers, body, timeout)
        return status, answer, json.dumps(json.loads(payload)[:40]).encode()

    items, _ = zs.Client("k", transport=short_pages).read()
    assert len(items) == 130


def test_a_read_that_comes_out_short_of_its_total_stops_the_run():
    fake = FakeZotero()
    for i in range(130):
        fake.add(f"OTHER{i:03d}", {"itemType": "book", "title": f"b{i}"})

    def lying(method, url, headers, body, timeout):
        status, answer, payload = fake(method, url, headers, body, timeout)
        return status, {**answer, "Total-Results": "500"}, payload

    with pytest.raises(zs.SyncError, match="130 items of 500"):
        zs.Client("k", transport=lying).read()


@pytest.mark.parametrize("carries", [{"citationKey": "schnapf1988spectral"}, {}])
def test_an_item_in_the_trash_is_not_created_again(tmp_path, carries):
    """The review's M4: trashing it was a person's call, found by our key or our DOI."""
    fake = FakeZotero()
    fake.add("BINNED01", _schnapf_data(**carries), deleted=True)
    fake.add("CHILD001", {"itemType": "note", "parentItem": "BINNED01", "note": "x"}, deleted=True)
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0, out
    assert fake.posts == [] and len(fake.items) == 2
    assert "schnapf1988spectral: item BINNED01 (journalArticle) in the group's trash: not created again" in out
    assert "1 in the trash" in out  # the item; its child note counts for nothing


def test_a_write_answer_without_the_next_version_stops_the_run(tmp_path):
    """The review's M8: without the library's next version a second batch could only guess."""
    fake = FakeZotero()

    def forgetful(method, url, headers, body, timeout):
        status, answer, payload = fake(method, url, headers, body, timeout)
        return status, ({} if method == "POST" else answer), payload

    code, out = _run(tmp_path, _article(), forgetful, "--write")
    assert code == 1
    assert "stopped: a write's answer carried no Last-Modified-Version; stopping" in out


def test_a_conflict_on_the_second_batch_creates_nothing_twice(tmp_path):
    """The review's M8: the first batch is written, someone writes, the second batch meets a
    412; the re-read finds the first fifty by key and creates only the one left."""
    fake = FakeZotero()
    original = fake._write

    def someone_writes_between(headers, objects):
        if len(fake.posts) == 1 and not getattr(fake, "bumped", False):
            fake.bumped = True
            fake.version += 1
        return original(headers, objects)

    fake._write = someone_writes_between
    entries = [_article(key=f"schnapf1988spectral{chr(98 + i // 26)}{chr(97 + i % 26)}",
                        doi=f"10.1/{i}") for i in range(51)]
    code, out = _run(tmp_path, _bib(*entries), fake, "--write")
    assert code == 0, out
    assert "reading it again (round 1 of 3)" in out
    assert len(fake.items) == 51
    assert [len(post) for post in fake.posts] == [50, 1]
