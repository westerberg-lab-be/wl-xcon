# The reference library

Every science-facing choice in wl-xcon names the papers it rests on, and the tasks in wl-xtasks cite
the same library (the PI, 2026-10-08; [ADR-0010](../design/decisions/ADR-0010-reference-library.md)).
It serves two uses: a reader can check a claim against its source where the choice is made, and a
methods section can be written from the same entries.

- [`library.bib`](library.bib) — one BibTeX entry per paper.
- [`decisions.md`](decisions.md) — one entry per decision: when and by whom, where it is recorded,
  and its basis, published or not.
- [`published-keys.txt`](published-keys.txt) — every key published to the lab's Zotero group, each
  permanent ("The published contract", below).
- `tools/zotero_sync.py` copies the library into that group, one way ("The lab's Zotero group", below).
- `tests/test_references.py` keeps the library, the decisions and every citation in `docs/` consistent; `tools/check_references.py` checks each DOI
  against Crossref on demand.

**The rule** (CLAUDE.md): a choice that rests on the literature names its papers by key from
`library.bib` and has an entry in `decisions.md`; one that rests on an institutional rule, a PI's
decision or an engineering default says so there instead. A paper is never cited for a decision it
does not support, and a decision without a published basis is not given one.

**No PDFs here.** The repository is public under Apache-2.0: citations, DOIs and the lab's notes only.

## Citing

In a document's prose, Pandoc's bracketed forms: `[@schnapf1988spectral]`, with a locator
`[@brainard1996cone, p. 571]`, several at once `[@baylor1987spectral; @schnapf1988spectral]`, without
the author's name `[-@horwitz2015what]`. The test reads these at any depth of brackets
(`[@key, p. 3 [sic]]` included), and outside brackets anything shaped like a library key after an `@`
that does not sit inside a word — Pandoc's author-in-text form, `@schnapf1988spectral says` — so a bare
citation of a key the library lacks fails too. Other bare `@` words (`@dataclass`, a handle) are not
read, and nothing in a code span or a fenced block is, which is where examples of citing belong.

To render a document with its references:

```
pandoc --citeproc --bibliography docs/references/library.bib in.md -o out.docx
```

What Pandoc does with that (its manual, pandoc.org/MANUAL.html, read 2026-10-08): `--citeproc` replaces
the citations and adds a bibliography; without `--csl` the style is `chicago-author-date`; a `.bib`
file is read as BibLaTeX, and the extension `.bibtex` forces BibTeX. The command above was run on
`decisions.md` with pandoc 3.8 on 2026-10-08 and rendered every citation in it.

## Keys

`<firstauthor><year><firstword>`, lowercase ASCII letters and the year: the first author's family name
without particles or accents, and the title's first word that is not an article or a preposition.
Schnapf, Kraft, Nunn & Baylor 1988, "Spectral sensitivity of primate photoreceptors", is
`schnapf1988spectral`; Stockman & Sharpe 2000, "The spectral sensitivities of ...", is
`stockman2000spectral`.

A body that is the author is written whole in braces (`{Video Electronics Standards Association}`)
and carries its usual short name in BibLaTeX's `shortauthor` field (`shortauthor = {VESA}`); the
key's author part is that short name lowercased, letters and digits kept: VESA's page on Display Stream
Compression is `vesa2026dsc`, and CIE 170-1:2006 (`{CIE}`, `shortauthor = {CIE}`) is
`cie2006fundamental`. A short name keeps its digits (`NC3Rs` gives `nc3rs`); the year is the four
digits just before the title word, so a digit in a short name does not move it, and a digit in a key's
author part comes only from a `shortauthor`. Without `shortauthor` the author is taken whole, letters
only. (The rule since 2026-10-08: VESA's name in full is a thirty-six-letter author part, no use in a
sentence or a methods section.) `shortauthor` is for a body only: the first author must be written
whole in braces, alone or leading a list of people (`{The International Brain Laboratory} and
Aguillon-Rodriguez, Valeria and ...`). Beside a person it would let a paper by Smith be keyed `jones`,
so the test refuses it.

A second paper that would take the same key appends `b`, then `c`, and a suffixed key stands only
beside the key it collided with. The test derives each key from its entry and fails one that
disagrees, so a key never says 1987 for a 1988 paper.

## Adding a paper

1. **Open it.** The full text if you can reach it, otherwise the publisher's abstract page or PubMed.
   Never enter a paper from another paper's reference list, and never a claim from a summary of it.
   If no source can be reached, do not enter it: list the claim for the PI as unsourced.
2. **Enter it** in `library.bib`, in key order, in the format below: `author`, `title`, `year`, what the
   type needs (`journal`, `volume`, `pages` for an article, with the issue's `number` in place of a
   volume for a journal that numbers only its issues, as JoVE does; `booktitle`, `publisher`, `pages`
   for a chapter; `publisher` or `organization` for a standard, data set, preprint or web page,
   `@misc`, whose author is often the issuing body written whole in braces, `{CIE}`, with its short
   name in `shortauthor`), a bare `doi` (`10.xxxx/...`) or else a `url`, and `note = {checked
   YYYY-MM-DD: full text ...}` or `{checked YYYY-MM-DD: abstract ...}` followed by what you opened
   (PubMed ID, PMC ID, the publisher's page, which table or page you read).
3. **Add or extend the decision** in `decisions.md`: each key with the claim it supports and where in
   the paper (page, table, figure, or "abstract"). An entry is a `### ` heading that starts with its
   id, then **Decided** (starting with its date), **Where** and **Basis**, which the test requires,
   and a **Caveat** where there is one: what the literature says against or beside a decision that
   was made knowing it. A new decision takes the next free id in its area (after COL-31, the next
   color decision is COL-32); an id already given is never reused.
4. **List its key** in [`published-keys.txt`](published-keys.txt): the first push to `main` publishes it to
   the lab's Zotero group, and from then it is permanent ("The published contract", below).
5. **Run the test:** `python -m pytest -q tests/test_references.py`.
6. **Run the checker** (it needs the network, so it is not part of the suite):
   `python3 tools/check_references.py`. One line per entry — `ok`, `MISMATCH` with what disagreed
   (year, first author or title against Crossref's record of the DOI), `unreachable` with why, or
   `no DOI` — and a count. It exits 1 on any mismatch, 2 if nothing mismatched but something could not
   be checked, and 0 only when every DOI was fetched and agreed. A DOI Crossref does not know (HTTP 404)
   may be registered elsewhere, such as DataCite, or may be wrong: open it at `https://doi.org/` to see.

## The format the test reads

A subset of BibTeX, chosen so the test needs nothing beyond Python's standard library: blank lines
between entries; `@type{key,` alone on its line; one `field = {value},` per line, indented, braces
balanced, each field once; `}` alone on the line that closes the entry. The one unbraced value allowed
is `month` as one of BibTeX's twelve month macros (`month = mar`), which is how Zotero's stock exporter
writes it. A value in quotes, any other bare value (`month = march`, `year = 1988`), a field running
onto a second line, `@string` and `@comment` are refused with their line number. The entry types the
test knows are `article`, `incollection`, `inproceedings`, `book`, `techreport` and `misc`; another is
added to the test with the fields it needs when the library first holds one.

## The lab's Zotero group

The lab uses Zotero, so the library is also in the lab's Zotero group (`6787402`), and wl.works reads it
there (the PI's "1 and, as an option, 3", ADR-0010; the sync, ADR-0010 amended 2026-12-03, approved by the
PI "Yes, build it"). **The file in this repository is the record.** The group is filled from it **one
way**: nothing comes back, and a correction made in Zotero to a field the file carries is overwritten by
the next sync. Make it here instead.

`tools/zotero_sync.py` does it, and `.github/workflows/zotero.yml` runs it: with `--write` on every push
to `main` that changes `library.bib`, and by hand (Actions → zotero → Run workflow) as a **dry run unless
the `write` box is ticked** (the PI, 2026-12-03); never on a pull request. A dry run reads the group and
lists what it would create, adopt, update, leave alone and report, and writes nothing; the list is on the
run's summary page.

```
ZOTERO_API_KEY=... python3 tools/zotero_sync.py            # dry run
ZOTERO_API_KEY=... python3 tools/zotero_sync.py --write    # what the workflow runs
```

Without `ZOTERO_API_KEY` it prints that sync is off and exits 0, so CI stays green until the key exists.

**Before any request it refuses** (exit 2, naming the problem) a library that breaks the published
contract below: a published key missing, a key not on the published list, a withdrawn note without its
date, two entries with one DOI, or a field the table would drop without a word. The workflow runs beside
CI, not after it, so the sync holds itself to the suite's rules (`tools/check_references.py` holds them
for both).

**Switching it on** (the PI; nothing is written until step 4 is ticked):

1. **The environment.** GitHub → `westerberg-lab-be/wl-xcon` → Settings → Environments → New environment,
   named exactly `zotero`. Set "Deployment branches and tags" to "Selected branches and tags", add a
   Branch rule `main`. This rule is the real boundary: the workflow's own `if:` is part of a file a
   branch could edit.
2. **The key.** zotero.org → Settings → Security → API keys → "Create new private key": no access to the
   personal library; read and write to group 6787402 only, not "All groups" (that the page offers a
   per-group choice is UNVERIFIED, design §5).
3. **The secret.** In the `zotero` environment, "Add secret": `ZOTERO_API_KEY`, the key.
4. **A dry run first.** Actions → zotero → Run workflow on `main`, the `write` box unticked. Read its
   summary: what it would create, adopt and update, and every report. Then run it again with the box
   ticked. After the first write, and after a lab member's Zotero has synced the group, run a dry run once
   more and expect `0 to update`: whether Zotero's desktop client moves the `Citation Key:` Extra line into
   the native field is UNVERIFIED, and if it does, each run would append the line again.

- **Matching**, in order: by our key, in the item's `citationKey` field or an Extra line
  `Citation Key: <key>`; then by DOI, case-insensitive, any `https://doi.org/` or `doi:` prefix stripped;
  otherwise the item is created. An entry without a DOI (31 of 258 on 2026-12-03) matches by key only. A
  published paper and its preprint have different DOIs, so they stay two items.
- **Adopting or updating** writes our key as `citationKey` and as the Extra line, and only the fields the
  entry carries, through the table in the design (`docs/superpowers/specs/2026-12-03-zotero-sync-design.md`
  §3). Attachments, child notes, collections and tags are never touched, nor Extra's other lines. `note` is
  never sent.
- **Never deleted, and reported instead**: an item whose key is no longer in the file. **Not created
  again, and reported**: an entry whose item is in the group's trash (a person trashed it). **Touched by
  nobody, and reported**: a key on two items, a DOI on two items, an item that carries two keys, an item
  found by DOI that carries someone else's key. A person resolves each in Zotero by hand, keeping the item
  that holds the attachments and notes; **the sync never merges**. The next run picks up what was
  resolved. Reports are printed and written to the workflow run's summary; they do not fail the run.
- **What a report names.** This repository is public, so its run logs are too, and the group may not be:
  a report names an item of the group by its opaque Zotero item key and its type only, never its citation
  key, title or creators. Our own keys appear, since `library.bib` is public.
- **The API**, what was verified in Zotero's documentation and schema on 2026-12-03 and what was not:
  the design, §5.

The route before 2026-12-03, importing `library.bib` by hand through Better BibTeX and exporting back, is
superseded as the way in (ADR-0010 keeps its account). A person may still export from Zotero; an export is
never the record, and comes back only through a commit that passes the test.

## The published contract

What wl.works and anything else reading the library may rely on (the PI with wl.works, 2026-12-03):

1. **The path**: `docs/references/library.bib` in `westerberg-lab-be/wl-xcon`, branch `main`; and the same
   entries in the lab's Zotero group `6787402`, each carrying its key as `citationKey` and as
   `Citation Key: <key>` in Extra.
2. **The format**: the BibTeX subset in "The format the test reads", above, which
   `tools/check_references.py`'s `parse` reads with Python's standard library: `@type{key,` alone on its
   line, one braced `field = {value},` a line, `month` as a bare month macro the one unbraced value, `}`
   alone on its line, blank lines between entries; the types `article`, `incollection`, `inproceedings`,
   `book`, `techreport` and `misc`. **Any change to the subset is told to wl.works first**, before the
   commit that makes it.
3. **Keys are permanent** from wl.works' first read. `published-keys.txt` lists every key published;
   `tests/test_references.py` fails if `library.bib` lacks one of them, or holds a key the list does not,
   so a new entry's key goes on the list in the commit that adds it. A key is never renamed and never
   reused. A paper that should no longer be cited stays in the file with a dated note:
   `note = {checked YYYY-MM-DD: ...; withdrawn YYYY-MM-DD: <why>}` (the test reads the date).
   **What no test catches**: one commit removing a key from both `library.bib` and `published-keys.txt`.
   A reviewer reads every removed line of `published-keys.txt`; a key may leave it only while it has not
   reached `main`.
4. **Never deleted** from the group by the sync, even when an entry is withdrawn.
