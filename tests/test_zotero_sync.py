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
import sys
import urllib.error
import urllib.parse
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
PREFIX = "https://api.zotero.org/groups/6787402"


class FakeZotero:
    """A Zotero group as web_api/v3 describes it (read 2026-12-03), held in memory.

    `/items/top` pages with `limit`/`start` and answers `Total-Results` and the library's
    `Last-Modified-Version`; a child (`parentItem`) or a trashed item is not top-level. A
    `POST /items` of at most 50 objects needs `If-Unmodified-Since-Version` to be the
    library's version (else 412), creates an object without a `key`, and updates one with
    a `key` by `PATCH` semantics: only the properties sent change. Any other write method
    fails the test, `DELETE` above all.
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
        assert parsed.path.endswith("/items/top"), url
        query = dict(urllib.parse.parse_qsl(parsed.query))
        top = [
            {"key": i["key"], "version": i["version"], "data": {**i["data"], "key": i["key"]}}
            for i in self.items.values()
            if not i["deleted"] and not i["data"].get("parentItem")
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


def _run(tmp_path, bib, fake, *args, env=KEY, sleep=None):
    library = tmp_path / "library.bib"
    library.write_text(bib, encoding="utf-8")
    out = io.StringIO()
    code = zs.main(
        ["--library", str(library), *args],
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
    assert "DOI 10.1017/s0952523800001917 is on 2 items (DUPE0001, DUPE0002): touched neither" in out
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
    assert "the key is on 2 items (KEYS0001, KEYS0002): touched neither" in out


def test_an_item_carrying_two_keys_is_left_alone(tmp_path):
    fake = FakeZotero()
    fake.add("TWO00001", _schnapf_data(citationKey="schnapf1988spectral",
                                       extra="Citation Key: schnapf1988other", title="x"))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0 and fake.writes() == []
    assert "item TWO00001 carries 2 keys" in out


def test_an_item_found_by_doi_that_carries_another_key_is_left_alone(tmp_path):
    """Someone's citation of that item, by another key, is not ours to rewrite."""
    fake = FakeZotero()
    fake.add("OTHER001", _schnapf_data(citationKey="Schnapf1988"))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0 and fake.writes() == []
    assert "item OTHER001 has its DOI but carries the key Schnapf1988: left alone" in out


def test_an_item_two_entries_would_claim_is_touched_by_neither(tmp_path):
    fake = FakeZotero()
    fake.add("CLAIM001", _schnapf_data())
    bib = _bib(_article(), _article(key="schnapf1988spectralb"))
    code, out = _run(tmp_path, bib, fake, "--write")
    assert code == 0 and fake.writes() == []
    assert "item CLAIM001 is claimed by schnapf1988spectral, schnapf1988spectralb" in out


def test_nothing_is_ever_deleted_and_a_key_that_left_the_file_is_reported(tmp_path):
    fake = FakeZotero()
    fake.add("GONE0001", _schnapf_data(DOI="10.1/gone", citationKey="gone2000paper"))
    fake.add("THEIRS01", _schnapf_data(DOI="10.1/theirs", title="Someone's own item"))
    code, out = _run(tmp_path, _article(), fake, "--write")
    assert code == 0, out
    assert all(method in ("GET", "POST") for method, _ in fake.requests)
    assert "item GONE0001 carries the key gone2000paper, which is not in library.bib: left alone, never deleted" in out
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
    assert "item PREPRINT is a 'preprint', the entry a 'journalArticle'" in out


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
        assert [m for m, _ in fake.requests] == ["GET"] and fake.posts == []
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
    assert [m for m, _ in fake.requests] == ["GET", "POST", "GET", "POST"]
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
    assert [m for m, _ in fake.requests].count("GET") == zs.ROUNDS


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
    starts = [dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(u).query))["start"] for _, u in fake.requests]
    assert starts == ["0", "100"]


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
    assert len(pages) == 4 and len(items) == 130 and version == fake.version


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
    """No network: `urlopen` is replaced. No personal detail goes into a request."""
    asked = []

    class Answer(io.BytesIO):
        status = 200
        headers = {"Last-Modified-Version": "5", "Total-Results": "0"}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(request, timeout):
        asked.append((request.get_method(), request.full_url, dict(request.header_items()), timeout))
        return Answer(b"[]")

    monkeypatch.setattr(zs.urllib.request, "urlopen", urlopen)
    items, version = zs.Client("the-key").read()
    assert (items, version) == ([], 5)
    method, url, headers, timeout = asked[0]
    assert (method, url) == ("GET", f"{PREFIX}/items/top?format=json&limit=100&start=0")
    assert headers == {"Zotero-api-key": "the-key", "Zotero-api-version": "3",
                       "User-agent": "wl-xcon-zotero-sync/1.0"}
    assert timeout == zs.TIMEOUT_SECONDS

    def refused(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {"X": "y"}, io.BytesIO(b"no"))

    monkeypatch.setattr(zs.urllib.request, "urlopen", refused)
    assert zs.urllib_transport("GET", PREFIX, {}, None, 1) == (403, {"X": "y"}, b"no")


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


def test_the_workflow_writes_from_main_in_the_zotero_environment():
    (job,) = _workflow()["jobs"].values()
    assert job["environment"] == "zotero"
    assert job["if"] == "github.ref == 'refs/heads/main'"
    (step,) = [s for s in job["steps"] if "tools/zotero_sync.py" in s.get("run", "")]
    assert step["run"].split() == ["python3", "tools/zotero_sync.py", "--write"]
    assert step["env"] == {"ZOTERO_API_KEY": "${{ secrets.ZOTERO_API_KEY }}"}
    assert "ci.yml" not in str(WORKFLOW)
