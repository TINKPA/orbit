# Vault: the fact store

`<root>/00_Vault/` holds facts: documents that say who you are, what you own,
what you are entitled to or bound by, and what you achieved. It is the single
source of truth (SSOT) for anything more than one project or area needs.
`<root>` and every path below come from `~/.config/orbit/orbit.yaml`
(default root `~/Documents`).

Test: *"a record of who I am / what I own / my qualifications / my
obligations / a filed return"* goes to the Vault. Drafts, code, notes and
working copies stay in the project or area that produces them.

## 1. Rules

- **Immutable.** A Vault file is an artifact. Never edit, re-save, re-scan,
  compress or annotate it. A corrected version is a new file with its own
  date; the old one stays. One exception: the picture of a card,
  passport, visa or register. It is brought to the true-size form of
  `references/standards/scans.md`, and a true-size scan of the same item
  replaces an older scan or photo of it; the old file goes to the Trash.
- **One copy.** Projects and areas link to Vault files; they never copy them.
- **No root clutter.** Every file sits at least two levels down
  (`<Domain>/<Subfolder>/file`). Nothing directly in `00_Vault/` or a domain
  folder.
- **Legal names, no relationships.** Folders and file names use the person's
  or organisation's legal name, never "Dad", "Mom", "Wife", "Family".
- **Mutually exclusive, collectively exhaustive.** Each document has exactly
  one home domain. If it seems to fit two, pick the one that answers "what
  right or fact does this prove?".
- **Non-destructive.** Never `rm`. Anything discarded goes to the Trash
  (`mv <file> ~/.Trash/`). When reorganising: copy, verify, then trash the
  original.
- **Unsure means ask.** A file whose home is unclear stays where it is and
  becomes a question for the owner. There is no holding folder.

## 2. Domains

Domain folders are configurable (vocabulary file, `domains:`). The default
set:

```text
00_Vault/
├── 01_Identity/<Person>/              passports, ID cards, visas, vital records
├── 02_Assets/<Kind>/                  deeds, titles, registrations, warranties
├── 03_Financial/<Kind>/               filed tax returns, credit reports, statements
├── 04_Legal/<MatterType>/<Entity>/    contracts, notices, filings, evidence
├── 05_Academic/<Person>/              diplomas, transcripts, certificates, publications
├── 06_Medical/<Person>/               records, reports, prescriptions
└── 07_Personal/<Person>/              letters and personal correspondence
```

Per-person domains get one folder per person (`Last_First`). Asset and
financial domains get one folder per kind (`Real_Estate/`, `Vehicles/`,
`Tax_Records/`, `Credit_Reports/`, ...).

**Legal** is organised by matter, then entity:

| MatterType | Holds |
|---|---|
| `Immigration` | visa and status paperwork, per person |
| `Contracts` | leases, service and employment agreements |
| `Employment` | per `Employer_Role`: offer, verification letters, background checks |
| `Litigation` | court filings and evidence for a case |
| `Incidents` | one-off events: police reports, accidents |
| `Housing` | tenant / landlord matters |

The vocabulary's `domains` block, or the Legal folder's own guide, is the
list that holds for one install; it follows the folders on disk.

File by matter, not by document type: a matter's letters, notices and
contracts sit together in its `<MatterType>/<Entity>/` folder, and there is
no `Notices/` or `Correspondence/` folder that collects one kind of paper
across matters. A standalone contract goes in `Contracts/<Person>/`.

Entity is a person (`Last_First`) for individual matters, or a case folder
(`Case_<CaseNumber>_<ShortName>`) for multi-party litigation.

**Personal** holds letters. File them under the owner's folder whether sent
or received; letters written by another person between third parties go
under the writer's folder. The file's Entity is always the *other party*
(the correspondent), not the folder owner.

**Money flow.** Receipts, paid bills, invoices and other proof of payment
are not facts about you; by default they go to `03_Financial/` like any
other financial record. If `money_flow.destination` is set in `orbit.yaml`
(a folder, or a receipts app from `addons/receipts/`), they go there
instead, except the kinds listed in `money_flow.exceptions` (or the vocabulary's
`routing.money_flow_exceptions`).
That is for proof of payment that belongs to no unit. One that belongs to a
unit has its original in that unit, and in the Vault only when two or more
units need it (§6).

## 3. VNS: the Vault Naming Standard

```text
YYYY-MM-DD_Category_Entity_description.ext
```

| Part | Rule |
|---|---|
| Date | The document's issue or effective date, not the filing date. `YYYY-MM` or `YYYY` when the day is unknown. |
| Category | One active category from the vocabulary. PascalCase, always English. |
| Entity | The issuer, counterparty or person the document is about. Legal name as the document writes it: `Last_First` (PascalCase) for people in Latin script, the short official name for organisations; a native-script name as printed (below). |
| description | `snake_case`, short, specific. |
| ext | Lowercase original extension. |

- No spaces anywhere; underscores separate parts.
- **Names as the document writes them.** Date and Category stay English;
  Entity and description are written in the document's own language, and a
  name is copied from the document itself. A romanisation is lossy (many
  characters share one spelling, tones and accents are gone) and cannot be
  turned back into the name, so it is never used for a name in a document
  of another script: it is only an ID or a search key.
  - Script variants exactly as printed (traditional or simplified Chinese,
    kanji or kana, accents): no conversion.
  - A party the document prints only in Latin letters keeps that spelling,
    even in a Chinese document; do not invent a native form, nor add a
    brand the document does not print.
  - A bilingual document is named in the language of its main text; a
    translation keeps its own language and sorts next to its original by
    date and suffix (`_zh` / `_en`, or `_translation_en`).
  - Mail (`.eml`) mixing languages is not a document of another script and
    keeps its name.
- **Folder names are IDs, not names.** Person and entity folders
  (`01_Identity/Doe_Jane/`, `04_Legal/<Type>/<Person>/`) stay ASCII
  `Last_First`: scripts, links, sharing rules and the contact store point
  at them. A person's exact native-script name lives in the contact store
  (the `password-vault` add-on's contacts, `name_zh` / `name_en`), the one
  source for it; search people there by both.
- **No date printed:** use the date it was issued, sent or received (the
  mail that carried it); failing that, the file's creation date. Never
  invent one. A scan date is not the document's date.
- **Precedent beats vocabulary.** If the target folder already names this
  kind of document one way, follow it.
- Suffixes are allowed only where defined: translations (above), §5, and
  `references/standards/scans.md` (`_pages`, `_NN_<what is on it>`).

**Allowed exceptions** (not VNS, and `scripts/fs_lint.py` accepts them):

- Tax-year forms: `YYYY_TaxForm_Entity_description.ext`, the year being the
  tax year (W-2, 1099, 1098-T).
- Sidecars: `SHA256SUMS.txt`, `MANIFEST.tsv`, a folder's own `_*.md` notes,
  `CLAUDE.md`, `README.md`, `index.html`.
- Files inside a VNS-named bundle folder (one letter with its attachments,
  one evidence set): the folder carries the name.
- A photo set in its own `*Photos*` subfolder keeps the camera's names.
- Contents of packages (`.numbers`, `.pages`, `.key`).
- Owner-specific ones: `lint.vault_exempt` globs in the vocabulary (see "The category vocabulary").

**Health check.** `uv run scripts/fs_lint.py` reports broken and absolute
links, cloud conflict copies (`<stem> 2.ext`) and Vault names that break the
rules above; `--fix-safe` repairs only what needs no judgement (absolute →
relative, identical copies and duplicate links → Trash). Paths it must never
walk, and copies checked by hand, are `lint.protected` / `lint.known_ok` in
the vocabulary. Run it weekly (a scheduled job) and after any bulk move;
fix the rest from evidence, recording each rename in a path map.

Examples (synthetic):

```text
2026-03-15_Passport_Doe_Jane_renewal.png
2025-09-01_Contract_ExampleProperties_apartment_lease.pdf
2026-04-10_TaxForm_IRS_2025_federal_return.pdf
2026-05-20_Transcript_StateUniversity_ms_final.pdf
2026-06-02_Notice_CityCourt_hearing_date_set.pdf
```

A name check is mechanical: the regex
`^\d{4}(-\d{2}){0,2}_[A-Z][A-Za-z]+_\S+_\S+\.[A-Za-z0-9]+$` plus "Category
is active in the vocabulary". Run it before every move into the Vault:
`uv run scripts/filing.py check <name>`.

## 4. The category vocabulary

Categories live in one YAML file, `vocab` in `orbit.yaml` (default
`~/.config/orbit/vocab.yaml`); start from `references/vocab.example.yaml`.
No other document keeps its own list.

- `categories.<Name>`: `domains` it may appear in, `status`
  (`active` = use for new filings; `legacy` = exists on disk, do not use),
  optional `desc`, and for legacy entries `use_instead` or `route: money_flow`.
- `project_only`: names valid inside project folders but never in the Vault.
- `domains`: domain name → folder pattern.
- `project_categories`: the project category list (`references/units.md`).
- `lint`: owner paths for `scripts/fs_lint.py` (`protected`, `known_ok`,
  `vault_exempt`; see the VNS section).

Add a category only when no active one fits and the document type will
recur. Retire one by setting `status: legacy` with `use_instead`; never
rename files already filed under it.

## 5. Dual-file archival

Some documents need both their exact appearance (evidence) and searchable
text. Which form to keep depends on whether a digital original exists.

**Email: keep the raw `.eml`.** The raw RFC 822 message is the original; it
carries headers and attachments, and any PDF or Markdown can be rendered
from it later, so do not file a render.

- One `.eml` per message, every message in the thread. Quoted history in a
  reply does not carry earlier messages' attachments.
- Plain VNS, no suffix: `YYYY-MM-DD_Correspondence_<Sender>_description.eml`,
  dated by the message's own date, Entity = sender.
- An attachment already filed elsewhere in the Vault stays there; the `.eml`
  keeps its own embedded copy.
- **Where it goes.** By default the `.eml` goes with the unit whose matter
  it is (its `correspondence/` folder, `references/mail.md` §4), not the
  Vault. It goes into the Vault only when the unit already keeps its mail
  there (precedent), or when two or more units need it (§6). A fact carried
  as an attachment is filed into the Vault on its own either way.
- **Account decisions go with the account.** A mail that opens, approves,
  denies, changes or closes an account the Vault keeps a folder for (a card,
  a bank or brokerage account, a policy) goes into that folder, beside the
  account's other documents, whichever unit also talks about it; the
  unit's calendar record names it. An account with no folder yet gets one,
  named like its siblings, when its first document arrives.
- **The record names the file.** The calendar record about a filed mail
  names each `.eml` by its path relative to the root. A `message://` link
  may stand beside it, but it dies when the mailbox copy is trashed, so it
  is never the only reference.

**Letters and documents with no digital original: keep a pair** with an
identical prefix so the two sort together.

| Suffix | Format | Role |
|---|---|---|
| `_sent` | PDF | the artifact as sent: immutable snapshot |
| `_received` | PDF | scan of an original received |
| `_source` | Markdown | the text: transcription or draft, grep-able |

```text
2026-02-14_Letter_Doe_John_on_the_lease_sent.pdf
2026-02-14_Letter_Doe_John_on_the_lease_source.md
```

- Write `_source.md` first; render the PDF from it when needed (any
  Markdown-to-PDF tool; set a font that covers the document's script).
- Images are burned into the PDF; the Markdown keeps text only. If an image
  matters on its own, file it separately.
- Meeting notes of advice received orally are filed the same way under
  `07_Personal/<Owner>/`.

**Recorded meetings: the recording and its reading text.** A recorded
meeting normally stays in its unit's `meetings/` folder. It comes to the
Vault only when it is about the matters of two or more units (§6), and is
then linked from each.

- Both files take one VNS name, category `Meeting`, Entity = the other
  party or the group that met, and differ only in extension:

```text
2026-11-04_Meeting_ExampleLab_benchmark_and_budget.m4a
2026-11-04_Meeting_ExampleLab_benchmark_and_budget.md
```

- They go in the domain the meeting's subject gives (§2); when none fits,
  `07_Personal/<Owner>/`.
- How the reading text is written, and what goes into the ledgers, is in
  `references/standards/meetings.md`.
- The `## My notes` section at the end of a reading text is the owner's and
  keeps growing after filing. It is the one part of a Vault file that is
  added to; everything above it is immutable like any other Vault file.

## 6. Vault and projects

Three layers, three roles:

- **Vault**: immutable facts and final outputs, shared by any number of
  projects and areas.
- **Project / area**: working material for one effort. A project dies with
  its folder when archived; an area keeps going.
- Links point *into* the Vault only.

| From → To | Rule |
|---|---|
| Project/area → Vault | allowed: relative symlink |
| Project → project | **forbidden**: no symlinks, no hard-coded paths. If two need the same file (an email included), it belongs in the Vault and both link to it, each with its own calendar record (§7). |
| Area → archived project | path reference in text only (read-only index) |

- **Compiled outputs go to the Vault; sources stay in the project.** The
  signed PDF, the submitted form, the published paper go to the Vault; the
  LaTeX, Markdown drafts and spreadsheets that produced them stay in the
  project.
- **Symlinks are relative**, created from the project's `admin/` folder (or
  `evidence/` in legal, immigration and claim projects), so the tree can
  move as a whole:

```bash
cd <root>/10_Projects/2026_Research_ExamplePaper/admin
ln -s ../../../00_Vault/05_Academic/Doe_Jane/2026-05-20_Transcript_StateUniversity_ms_final.pdf .
```

This keeps every project movable, renamable and archivable without breaking
another one.

## 7. Filing a document

1. **Name** it per VNS and run the name check.
2. **Dedupe**: `uv run scripts/filing.py lookup <file>` hashes it (sha256)
   and looks for the same hash among Vault files and past filing records. Same bytes already filed → do not file again.
3. **Move** it into its domain folder (copy, verify, trash the inbox
   original).
4. **Find related homes** by search, not by a mapping table. Pull
   identifiers from the document (case or claim numbers, form codes such as
   `I-797` or `SC-100`, entity names that match `01_Identity/*/` folders,
   institution names) and grep project and area shells:

   ```bash
   grep -rl "IDENTIFIER" <root>/10_Projects <root>/20_Areas --include="*.md" --include="*.html"
   ```

5. **Link** into each match: a relative symlink (§6) and a date-only record
   in that home's `admin/calendar.html` naming each file and its Vault path.
   Files linked on the same day share one record. The record format and
   sync are in `references/ek.md`.
6. **Record** the filing as one JSON line appended to `filings.jsonl`
   with `uv run scripts/filing.py record --json '{...}'` (`filings` in
   `orbit.yaml`; default `<root>/.orbit/filings.jsonl`):

   ```json
   {"schema_version": 1, "ts": "2026-06-02T10:15:00-07:00", "date": "2026-06-02",
    "source": "downloads", "original": "scan_0042.pdf", "sha256": "<64 hex>",
    "kind": "vault", "dest": "~/Documents/00_Vault/04_Legal/Litigation/Case_0000_Example/2026-06-02_Notice_CityCourt_hearing_date_set.pdf",
    "project": "2026_Litigation_ExampleCase", "ledger_id": "<calendar record id>"}
   ```

   Required: `source`, `original`, `kind`, `dest`; `sha256` for anything
   kept. Write it after the move (dest must exist). `note`, if any, stays
   under 200 characters; the story belongs in the calendar record. No match
   in step 4 → omit `project` and `ledger_id`. Any machine may run it; the
   sync host writes the line (`references/inbox.md`, step 8).

**A filing is complete only when both the `filings.jsonl` line and every
matched home's calendar record exist.** The two point at each other through
`ledger_id`.

If a matched home has no `admin/` ledgers yet, create them with the ledger
command's `init` (`references/ek.md`) as part of the filing; change nothing else about that home.
