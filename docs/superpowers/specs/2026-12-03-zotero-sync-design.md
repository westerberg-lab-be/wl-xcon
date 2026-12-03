# Zotero sync: `library.bib` to the lab's Zotero group, one way

- **Approved 2026-12-03**: the PI, "Yes, build it". The contract below was settled by the PI with wl.works and
  is recorded here as wl-xcon's.
- **Amends** [ADR-0010](../../design/decisions/ADR-0010-reference-library.md) ("Amended 2026-12-03"); the
  published contract is in [the references README](../../references/README.md#the-published-contract).
- **Built in** `tools/zotero_sync.py`, `.github/workflows/zotero.yml`, `docs/references/published-keys.txt`;
  tested in `tests/test_zotero_sync.py` and `tests/test_references.py`.

## 1. What it does

`docs/references/library.bib` stays the record (ADR-0010). On a push to `main` that changes it, or on a hand
dispatch, a workflow copies it into the lab's Zotero group (`6787402`), one way: file to group, never back.
Nothing in the group is ever deleted, and nothing the group holds beyond our fields is changed.

## 2. The contract

**Matching**, for each entry, in this order:

1. **By our key**: an item whose native `citationKey` field is the key, or whose Extra has the line
   `Citation Key: <key>`.
2. **By DOI**: case-insensitive, with any `https://doi.org/` (or `http://`, `dx.`) or `doi:` prefix stripped,
   read from the item's `DOI` field or a `DOI:` line in its Extra. An entry without a DOI (31 of 258 on
   2026-12-03) matches by key only.
3. **Otherwise the item is created.**

**Never touched, and reported**: a key on two items; a DOI on two items (even when one of them matches by key:
"touch neither"); an item that carries two different keys; an item found by DOI that already carries a key that
is not this entry's (it belongs to someone's citation); an item two entries would both claim. A person resolves
each in Zotero; the next run picks it up.

**Adopting or updating** an item:

- our key is written as `citationKey` (every regular item type has the field in schema version 42, read
  2026-12-03; only `annotation`, `attachment` and `note` lack it, and the sync never touches those), and always
  as an Extra line too;
- only the fields `library.bib` carries for that entry are compared and sent (§3); a field the entry does not
  carry is left as the group has it;
- Extra's other lines stay as they are; a missing `Citation Key:` line is appended;
- attachments, child notes, collections, tags and relations are never sent, so never changed: an update is a
  multi-object `POST` of `key`, `version` and the changed fields, which follows `PATCH` semantics (§5);
- an item whose type differs from the entry's (a `report` the entry calls `@misc`) gets the key lines only, and
  is reported: changing its type is a person's call.

**Never delete**, even an item whose key left the file: it is reported as `not in the file`. A Zotero key with
write access can delete, so this rule is the script's own, held by a test (a fake server that fails the test on
any `DELETE`).

**Published keys are permanent** from wl.works' first read: `docs/references/published-keys.txt` holds every
key published, and `tests/test_references.py` fails if `library.bib` lacks one. A withdrawn entry stays in the
file, its note saying `withdrawn YYYY-MM-DD: <why>`.

A published paper and its preprint have different DOIs, so they stay two items.

## 3. BibTeX to Zotero: the table

Every value has its LaTeX undone first: brace groups are dropped (`{Macaca}` is `Macaca`), the accents the
library uses become letters (`{\'e}` is `é`), `\&` is `&`, `\emph{x}` is `x`, `$\lambda$` is `λ`, and `--` is
an en dash (a plain hyphen in `pages`). An entry whose value keeps a backslash after that is refused with its
key, so the table grows rather than a command reaching Zotero.

| BibTeX type | Zotero `itemType` |
|---|---|
| `article` | `journalArticle` |
| `incollection` | `bookSection` |
| `inproceedings` | `conferencePaper` |
| `book` | `book` |
| `techreport` | `report` |
| `misc` | `document` |

| BibTeX field | Zotero field | Types |
|---|---|---|
| `author` | `creators`, type `author` | all |
| `editor` | `creators`, type `editor` | all |
| `bookauthor` | `creators`, type `bookAuthor` | `incollection` |
| `title` | `title` | all |
| `year` (and `month`) | `date`: `YYYY`, or `YYYY-MM` when a month macro is given | all |
| `journal` | `publicationTitle` | `article` |
| `volume` | `volume` | `article`, `incollection`, `inproceedings`, `book` |
| `number` | `issue` / `reportNumber` | `article` / `techreport` |
| `pages` | `pages` | `article`, `incollection`, `inproceedings` |
| `booktitle` | `bookTitle` / `proceedingsTitle` | `incollection` / `inproceedings` |
| `publisher` | `publisher` | `incollection`, `book`, `misc`, `inproceedings` |
| `institution` | `institution` | `techreport` |
| `address` | `place` | `incollection`, `inproceedings`, `book`, `techreport`, `misc` |
| `edition` | `edition` | `incollection`, `book` |
| `isbn` | `ISBN` | `incollection`, `inproceedings`, `book`, `techreport` |
| `doi` | `DOI` | all |
| `url` | `url` | all |
| key | `citationKey`, and `Citation Key: <key>` in `extra` | all |

A creator written `Family, Given` is `lastName`/`firstName`; a body in braces (`{CIE}`) is one `name`; a name
with no comma is split at its last word.

**Dropped**: `note` (never sent: it is the lab's own record of what was opened); `shortauthor` (the key
carries it); `howpublished` (no `document` field holds it); `chapter` (`bookSection` has no such field);
`publisher` on a `techreport` (`report` has `institution`); `volume` and `pages` on a `misc` (`document` has
neither). Anything not in the table is dropped: the table is an allowlist.

## 4. Runs

- `.github/workflows/zotero.yml`, its own file: on `push` to `main` with `docs/references/library.bib` in the
  paths, and on `workflow_dispatch`; never on `pull_request`, never on a schedule. The job runs only on
  `refs/heads/main`, in the GitHub environment `zotero`, whose secret `ZOTERO_API_KEY` the PI creates and
  whose deployment branches he limits to `main`. Runs queue in one concurrency group.
- **No key, sync off**: with `ZOTERO_API_KEY` empty or unset, the script prints that sync is off and exits 0,
  so CI stays green until the key exists.
- **Dry run first**: `--dry-run` (the default by hand) reads the group and lists what it would create, adopt,
  update, leave alone and report, and writes nothing. The workflow passes `--write`.
- Exit codes: 0 when everything planned was written (or, dry, planned), whether or not anything was reported;
  1 when a write failed or the group could not be read; 2 on a malformed `library.bib`.

## 5. The API, verified 2026-12-03

Read from Zotero's documentation (www.zotero.org/support/dev/web_api/v3/basics, /write_requests,
/types_and_fields, /oauth) and its unauthenticated schema endpoints (api.zotero.org/itemTypeFields,
/items/new, /schema), all on 2026-12-03, with no key and no personal detail in any request.

- Base `https://api.zotero.org`; a group's data under `/groups/<groupID>`; key in `Zotero-API-Key`;
  `Zotero-API-Version: 3`.
- Reads: `/items/top` is the top-level items, trashed ones excluded; `limit` 1-100; `start`; a `Total-Results`
  header; `Last-Modified-Version` on multi-object responses is the library's version. An item's JSON has `key`,
  `version`, `library`, `links`, `meta`, `data`; on upload only `data` is processed.
- Writes: `POST <prefix>/items` with a JSON array, up to 50 objects a request; an update carries `key` and
  `version`, or the library's last version in `If-Unmodified-Since-Version`; `POST` "follows `PATCH` semantics,
  meaning that any properties not specified will be left untouched"; a stale version answers `412 Precondition
  Failed`; `Zotero-Write-Token` "is redundant" for versioned writes and is not sent. The answer keys
  `successful`, `unchanged` and `failed` by the index in the array; a failure carries `key`, `code`, `message`.
- Creating an item: a template from `/items/new?itemType=`; "all properties other than `itemType`, `tags`,
  `collections`, and `relations` are optional", so a new item is sent with those three empty.
- `citationKey` and `DOI` are fields of every regular item type (schema 42, §2).
- `429` is a rate limit and `503` may carry `Retry-After`; a response may carry `Backoff`.

**UNVERIFIED**: whether a per-object `version` mismatch inside a batch fails that object (a `failed` entry
with code 412) rather than the whole request (the page shows codes per object but does not say), so the sync
uses the documented library-level header and treats either as a conflict; whether the multi-object answer's
`successful` entries include the new `version` (the page shows `<saved object>`), so the sync reads the
library's next version from the response's `Last-Modified-Version` header, and re-reads if it is absent;
whether a write answer always carries `Last-Modified-Version` (the page says it is "the version that has been
assigned to any Zotero objects" in the write); the key settings page's per-group permission choices (the
documented key permissions are `library_access`, `notes_access`, `write_access` and `all_groups`
none/read/write).

## 6. Conflicts, bounded

Each write goes with the library version read in `If-Unmodified-Since-Version`. A `412`, or a `failed` entry
with code 412, means the group changed after the read: the sync re-reads the whole group and plans again, at
most three rounds, then stops with exit 1 and says so. A `429` or `503` waits for `Retry-After` (or `Backoff`)
up to 60 s and tries once more, at most three times; then exit 1. Every request has a 30 s timeout.

## 7. Tests

Against a fake Zotero in `tests/test_zotero_sync.py`, never the network: create; adopt by key (native and
Extra); adopt by DOI with prefixes and case; a DOI on two items and a key on two items reported and untouched;
never delete (any `DELETE` fails the fake); tags, collections, relations, attachments and child notes
untouched; other Extra lines kept; dry run writes nothing; the batch limit (51 creates are two posts); a 412
re-read, and the bound; no key, sync off, exit 0; the table, entry by entry; the transport's headers; the
workflow's triggers, environment and `--write`. Each check was hand-broken in a scratch copy and seen to fail.
`tools/` is not swept by the mutation gate (`tools/mutation_gate.py` declares `wl_xcon/` only), so this
module follows `tools/check_references.py`: tested in the suite, its checks shown to fail by hand.
