# Structure: the Orbit file system

Orbit keeps a life's files in five domains under one root, with one inbox
in front of them. This reference says what each domain holds, how to decide
where a file goes, how files move between domains, how everything is backed
up, and the safety rules every move obeys.

Paths below use the defaults. Real values come from `~/.config/orbit/orbit.yaml`
(`root` defaults to `~/Documents`, `inbox_dir` to `~/Downloads`,
`workspace_dir` to `~/Developer`; see `references/config.md`). Never
hard-code them.

## Layout

```text
<inbox_dir>             # ~/Downloads: every new file enters here
<root>
├── 00_Vault/           # Facts. Immutable, single source of truth
├── 10_Projects/        # Work with an end: active projects
├── 20_Areas/           # Work without an end: capabilities, systems, responsibilities
├── 30_Resources/       # Collection: external material gathered for reference
└── 99_Archives/        # Cold storage: finished projects, retired areas
<workspace_dir>         # ~/Developer: heavy artifacts, one git repo each
```

Nothing lives loose at the top of a domain: every file sits in a subfolder.

| Domain | Holds | Mutability |
|--------|-------|------------|
| `00_Vault` | Official records: identity, assets, filed tax returns, contracts, legal, academic, medical, personal letters | Read-only once filed |
| `10_Projects` | One folder per project (drafts, notes, admin ledgers) | Read-write |
| `20_Areas` | One folder per area (same shell as a project) | Evolving |
| `30_Resources` | Articles, books, papers, quotes, lists, manuals, standards | Read-only |
| `99_Archives` | Closed projects and retired areas, frozen as they ended | Frozen |

## The decision questions

Ask in order; the first yes decides.

1. **Is it proof that money moved?** (receipt, paid bill, invoice, refund)
   Its original follows its matter: with the one unit it belongs to, in the
   Vault when two or more units need it, at the money-flow destination when
   it belongs to none. See below.
2. **Is it a fact?** A record of who someone is, what they own, what they
   are qualified for, what was filed or signed.
   **Fact vs. creation:** facts go to `00_Vault`; anything still being
   written, edited, built or compiled is creation and goes to a project or
   area. A compiled final output (the signed PDF, the submitted form) is a
   fact; its sources (LaTeX, Markdown drafts) stay with the project.
3. **Is it work with an end** (a deadline, a deliverable, a case that will
   close)? It belongs to a project in `10_Projects`.
4. **Is it an ongoing responsibility or capability with no end?** It belongs
   to an area in `20_Areas`.
   **Capability vs. collection:** what you produced, maintain or think
   (your own syntheses and essays included) is capability and goes to an
   area. Material someone else produced that you only gathered is
   collection and goes to `30_Resources`.
5. **Is it finished or no longer maintained?** `99_Archives`.
6. **None of the above, or unsure?** Leave it where it is and ask
   (skip-and-ask, below).

### Apps are intake, not homes

An app is where a thing is captured, not where it is kept. The test is about
the **kind** of thing, not the single item: does this kind go on being
sorted and changed inside the app?

| Kind | Home | The app's copy |
|---|---|---|
| **Finished files**: recordings, scans, exported PDFs, and photos of a document, ticket, receipt or piece of evidence | The unit, area or Vault folder the questions above give | Cleared once the filed copy is verified, where the owner has turned that on (`addons/apple-sources/README.md`) |
| **Live collections**: a photo library, the text of notes | The app | Is the original. No second exported copy, only backup |
| **Finished files the app cannot let go of**: chat attachments | The filed copy | A cache: never linked to, never counted as filed |

- Calendar, reminders and contacts are not live collections of their app: the
  ledgers are the home of dated entries (`references/ek.md`), and contacts
  belong to the people store when there is one.
- A live item that a unit needs as a record (a note a closing project relied
  on) has become finished: file it, and the filed copy is the original.
- File the original bytes. A converted or joined version is a derivative
  beside it, never a replacement.
- **A backup is not a home.** Nothing links to one, and being in one does
  not count as filed.
- The receipts service is not an app in this sense: it is the money-flow
  destination (below).

### Money-flow rule (configurable)

Money-flow documents are receipts and other proof of payment. They are not
facts about identity or ownership. **One that belongs to a unit has its
original there**, whatever form it came in (mail, scan, photo, PDF); one
that two or more units need has it in the Vault, linked from each. The
destination then only books it (`addons/receipts/README.md`, "Who holds the
original"). One that belongs to no unit goes to the destination, set in
`orbit.yaml` under `money_flow`:

- `destination`: a folder, or an external receipts app supplied by the
  `receipts` add-on. Unset (the default): they are filed in the Vault under
  `03_Financial/` like any other financial record.
- `exceptions`: a list of document kinds that stay in a Vault folder anyway.
  The list in use is `money_flow.exceptions`, or the vocabulary's
  `routing.money_flow_exceptions` when that is unset. Each entry has `kind`, `to`, `category` and a one-line `why`. Typical entries:
  periodic account statements kept as a series, or a government fee receipt
  that serves as evidence of legal status.

Test: "proof I paid, money moved" is money-flow (its unit first, else the destination); "a
record of who I am, what I own, what I am qualified for, a filed return or a
credit report" goes to the Vault. Add or retire an exception in the config,
not in prose.

## Domains in detail

### 00_Vault

Default top level (the instance list lives in the vocabulary config):

```text
00_Vault/
├── 01_Identity/<Person>/      # passports, IDs, vital records
├── 02_Assets/                 # deeds, titles, registrations, warranties
├── 03_Financial/              # filed tax returns, credit reports, statement exceptions
├── 04_Legal/<MatterType>/     # contracts, immigration, employment, notices, litigation
├── 05_Academic/<Person>/      # transcripts, diplomas, publications
├── 06_Medical/<Person>/       # records, reports, prescriptions
└── 07_Personal/<Person>/      # personal correspondence
```

- Files are artifacts: never edit one after filing. A corrected version is a
  new file.
- People are named by legal name, never by relationship ("Mom", "Dad").
- Every file uses the Vault naming standard (VNS):
  `YYYY-MM-DD_Category_Entity_description.ext`; see `references/vault.md`.
- One copy only. A project that needs a Vault file links to it (below).
- Every filing is logged and linked to the projects it concerns; see
  `references/inbox.md` and `references/vault.md`.

### 10_Projects and 20_Areas

A project and an area are the same unit with the same shell:

```text
<Name>/
├── CLAUDE.md          # agent rules for this unit
├── README.md          # what it is, Definition of Done, links
├── notes/             # dated records: YYYY-MM-DD_<kind>_<topic>.md
├── admin/
│   ├── calendar.html  # events and dated records (synced to Calendar)
│   ├── reminder.html  # to-dos, dated or not (synced to Reminders)
│   └── people.html    # who is involved (only once anyone else is)
└── code/ docs/ ...    # content folders, grown as needed, declared in CLAUDE.md
```

Only the shell is fixed. Content folders are chosen per unit by lifecycle
(record, living document, received, output, working material) and listed
in that unit's `CLAUDE.md` under `## Layout`; see `references/units.md`.

- **Project:** has an end. Named `YYYY_Category_Entity_Description`
  (for example `2026_Research_ExamplePaper`, `2026_Course_EX101`). When it
  ends it is closed out and moved to `99_Archives`.
- **Area:** keeps going. Named by topic (for example `Finance_Planning`).
  With `areas_vocab` set, areas sit inside a short fixed list of groups
  (`20_Areas/<Group>/<Area>`); principles in `references/units.md`.
  Reviewed periodically instead of closed: demote to `30_Resources` if it
  became pure collection, merge into a stronger area if they overlap, spin
  off a project if a deadline appears, retire to `99_Archives` if it stopped.
- Status is never kept in a plan file. It is derived from the two ledgers;
  decisions and dates are ledger entries. See `references/ek.md`; the unit model and its
  commands are in `references/units.md`.
- The folders are the inventory of a domain; `ek_put.py homes` lists them with
  their purpose. If the user also keeps a list in the domain's `README.md`,
  update it whenever a unit is added, renamed, archived or revived.

### 30_Resources

- One subfolder per kind (Articles, Books, Papers, Quotes, Lists, Manuals,
  Standards, ...). No files at the root.
- Captured items follow the templates in the capture registry; list-type
  kinds append to one file, the rest get one file each.
- Read-only: you collect it, you do not rewrite it.

### 99_Archives

- Holds closed projects and retired areas under their original names.
- Before archiving, close out with the 3R protocol (Refine, Reduce,
  Record): `references/standards/closeout.md`.
- To revive a unit, move it back (`household move` for a shared one;
  never copy, or two ledgers hold the same ids), add a dated record to its
  `admin/calendar.html` saying why, and add it back to the inventory
  if the user keeps one.

## Flow

```text
inbox, apps ──► 10_Projects / 20_Areas ──► 00_Vault        (final facts)
         │                │
         │                └──────────────► 99_Archives      (closed / retired)
         ├──► 00_Vault          (a fact that arrives finished)
         ├──► 30_Resources      (collected material)
         └──► money-flow destination
```

1. Everything new lands in the inbox, or is collected from the app that
   captured it.
2. Inbox processing routes each file by the decision questions and leaves
   the inbox empty except for files waiting on a question.
3. Active work happens in a project or area.
4. Final artifacts that are facts move to the Vault; the unit keeps a link.
5. A finished project, or a retired area, moves to Archives.

### Links between domains

- **Unit to Vault:** symlink with a relative path, from the unit's `admin/`
  (`../../../00_Vault/...`). Allowed.
- **Unit to unit:** forbidden. If two units need the same file, it is a fact:
  file it in the Vault and have both link to it.
- **Unit to workspace repo:** symlink (below).

## Backup model

Recovery procedures: `references/standards/backup.md`.

Two layers, backed up independently, together covering everything.

| Layer | What | Where | Backed up by |
|-------|------|-------|--------------|
| Domain tree | Vault, shells of projects and areas, resources, archives | `<root>`, placed in a synced location | The sync service (for example iCloud Drive) plus a local snapshot backup (for example Time Machine) |
| Workspace repos | Code, papers, project pages, experiment data | `<workspace_dir>/<repo>/`, one git repo each | `git push` to a remote |

- The domain tree is never a git repo, and a unit shell never contains a
  nested repo or submodule.
- Each heavy artifact is its own repo in `<workspace_dir>`, reached from the unit
  by a symlink (`code/<repo>`, `paper/<repo>`, `release/<repo>`,
  `experiments/<repo>`) and listed in the unit's README repository map.
- Units without heavy artifacts (legal, admin, assets, most areas) have no
  workspace layer.
- The Vault belongs on an encrypted volume where possible.

## Safety rules

These hold for every person and script touching the tree.

- **No `rm`.** Discarding a file means moving it to the Trash
  (`mv <file> ~/.Trash/`). Never `rm -rf` a folder that holds user files.
- **Copy, verify, then trash.** To move or reorganize: `cp` to the new place,
  verify the copy (size and checksum, or open it), then move the original to
  the Trash. Never move a file that is still downloading or not fully local
  in the sync service; wait until it is present.
- **Skip and ask.** A file you are not sure about stays exactly where it is
  and becomes a question to the owner. There is no holding or "to review"
  folder.
- **Vault files are not edited.** Rename only to fix a VNS violation;
  never change contents. The one exception is the picture of a card,
  passport, visa or register (`references/standards/scans.md`).
- **No personal data in CLAUDE.md files.** Use placeholders; identifiers
  live in the owner's private stores, read on demand.
