# Units: projects and areas

A **unit** is one folder that answers the W's on its own: why it exists,
what happened, what is due, who is involved. There are two kinds, built
the same way:

| Kind | Lives in | Ends? | End of life |
|---|---|---|---|
| **Project** | `10_Projects/` | yes, has a Definition of Done | `archive` → `99_Archives/` (3R closeout) |
| **Area** | `20_Areas/` | no, an ongoing responsibility or capability | periodic `review`; `retire` when it stops |

Test: *"Is this an ongoing responsibility with no deadline?"* Yes → area.
It has an end → project. Someone else's material I only collect →
`30_Resources/`. Stopped → `99_Archives/`.

Paths below are relative to the Orbit root (`root` in
`~/.config/orbit/orbit.yaml`, default `~/Documents`). The workspace root
for repos is `workspace_dir` (default `~/Developer`). Project categories
are listed in the vocabulary file (`project_categories`, see
[Categories](#categories)); which calendar an event goes to is set in
`references/ek.md` (the `data-calendar` row).

---

## Naming

**Project:** `YYYY_Category_Entity_Description`

- `YYYY` = the year it starts.
- `Category` = the most specific name that fits: a subtype when one
  applies (`2026_Course_…`, `2026_Travel_…`), otherwise the pillar
  (`2026_Admin_…`, `2026_Dev_…`). Never stack pillar and subtype.
- `Entity` and `Description` are PascalCase, joined by underscores:
  `2026_Research_ExamplePaper`, `2026_Course_EX101`,
  `2026_Claim_Acme_WaterDamage`.
- The **last token** becomes the prefix Apple shows on every synced item
  (`2026_Course_EX101` → `[EX101]`), so make it short and recognisable.

**Area:** `PascalCase_Words`, no year, no category: `Finance_Planning`,
`Health`, `Home_Network`. Name the responsibility, not an event.

With area groups (below) the path is `20_Areas/<Group>/<Area>`.

**Home tag** (ledger id prefix): a short lowercase token unique across
the whole system (`ex101`, `finplan`). Every ledger id starts with it
(`ex101-hw3-due-20260915`). Before picking one, grep
`10_Projects`, `20_Areas`, `99_Archives` for `id="<tag>-`.

---

## The shell

Every unit has the same fixed part. Scripts and the sync read it, so it
does not vary:

```
<Unit_Name>/
├── CLAUDE.md          # rules for agents: overview, home tag, layout, repo map, IDs
├── README.md          # for humans: what / why, Definition of Done, links
├── notes/             # dated records, frozen once written
├── admin/
│   ├── calendar.html  # what happened, decisions, events   (ek-event)
│   ├── reminder.html  # to-dos, dated or not                (ek-reminder)
│   └── people.html    # who is involved, as pointers        (ek-person)
└── archive/           # superseded and dead-end content, on first need only
```

Skeletons: `references/templates/`. Everything else in a unit, the
content folders, is not prescribed: it follows the principles in
[Content](#content-where-a-file-goes) and is declared in the unit's own
`CLAUDE.md`.

- **Status lives in the ledgers.** No `PLAN.md`, no `Status:` line, no
  hand-written progress, no timeline table in `README.md`. Decisions and
  dated facts are date-only `ek-event`s in `calendar.html`; deadlines
  are `ek-reminder`s in `reminder.html`; the Definition of Done is in
  `README.md`.
- **Ledgers are written only through the ledger command**
  (`references/ek.md`), never with an editor. A write counts only when
  the command reports `ok: true` for that id. Which calendar an
  `ek-event` without `data-calendar` goes to: `references/ek.md`, the
  `data-calendar` row.
- **`admin/` is overhead, not content**: ledgers, people, contracts, case
  numbers, Vault links to paperwork. A file that is the unit's content
  (medical record → `records/`, exhibit → `evidence/`) goes in a content
  folder.
- **The shell is never a git repo.** No `git init`, `.gitignore`,
  submodules or nested repos. It syncs as plain files (iCloud by
  default).

### Always / never

- One fact, one file; others link to it. No `_index.md`, `OVERVIEW.md` or
  extra plan files beside `CLAUDE.md` / `README.md` / the ledgers.
- No empty content folders; create one when its content arrives.
  `notes/` may start with a one-line `.gitkeep`.
- No numeric prefixes on folders (`02_Drafts/`), no dump files at the
  root (`tree.txt`).
- Vault links are relative symlinks (`../../../00_Vault/…` from
  `admin/`). **A unit never links to another unit**: shared material
  belongs in the Vault and both link there.
- Never `rm`; move to `~/.Trash/<YYYY-MM-DD>_<reason>/`.

### Areas: same shell, grown on demand

An area gets the shell at `init`, but its content folders grow only as
needed; a thin area is fine. Its `README.md` is an **index**: what is
here and where, plus, for an event-driven area (health, a long dispute),
its **milestones** (a diagnosis, a ruling, a change of provider) each
with a pointer to the Vault file or project that holds the evidence. It
never keeps a hand copy of the ledger's timeline: dates and visits live
in `admin/calendar.html` and `reminder.html`, which a README copy only
falls behind. Point to evidence, never copy it.

### Areas on two levels: groups

With more than about ten areas a flat list stops answering "where does this
go". `areas_vocab` in the config then names a short, closed list of groups:
`20_Areas/<Group>/<Area>`. Without it areas sit directly in `20_Areas/`,
and everything else here still holds.

**Seven principles.** They outrank any particular folder: when something
does not fit, correct the principle or the list first and the folders
after, never add a special case.

1. **Something with an end is not an area.** It is a project.
2. **First whose matter it is, then what kind.** Separate households keep
   separate groups; their money, health and paperwork are never mixed.
3. **The first level only groups.** The second level is the unit, with the
   shell and ledgers. A group holds nothing but areas; there is no third
   level (inside an area there are content folders).
4. **A name must still be right in thirty years.** Name the lasting
   responsibility (`Phone`), never a person, brand, employer or event.
5. **One original per thing.** Where two areas touch, one keeps it and the
   other has a one-line pointer; official documents stay in the Vault.
6. **Split only when the rhythm or the rules differ** (yearly tax against
   monthly spending, a matter with its own confidentiality). Many files
   alone make a content folder, not a new area.
7. **Create an area when something is really going on, archive it when it
   stops.** No empty areas prepared in advance.

**Placing something new.** Ask in order and stop at the first answer:

1. Does it end? → a project.
2. Whose matter is it? Another household's → that household's group.
3. Does an existing area cover it? → put it there. Most cases end here.
4. Does it have its own rhythm or rules? → a new area inside the group
   whose line in the list fits.
5. No group fits? → **ask the owner** before adding one, with the reason in
   writing. Two or three things that do not fit are the sign that the list
   needs a change; one is not.

**Who may change what:**

| Content | Lives in | Changed by |
|---|---|---|
| The principles and steps above | this file | the owner's consent |
| The groups, one line each: what goes in, what does not | `areas_vocab` | the owner's consent |
| An area's own rules and folders | that area's `CLAUDE.md` | the agent, reported afterwards |

`20_Areas/CLAUDE.md` only points to these; it never repeats the list. The
ledger command refuses the first ledger of an area outside a listed group,
so a new first-level name cannot appear by accident. `system` in the list
names the few flat folders that run the system itself.

**Splitting or regrouping an area.** Follow
[Bringing an existing unit in line](#bringing-an-existing-unit-in-line), and:

- Move the folder on the sync host, then `init <new home>`: it corrects the
  title and stylesheet link of the ledgers that came along.
- Send entries that belong elsewhere with `move <home> <id> …`. Ids stay
  as they are, an old prefix included: the Apple item hangs on them.
- One level deeper means one more `../` in every relative link: Vault
  links in `admin/`, links in ledger bodies, script paths.

---

## Workspace repos

Every heavy artifact (code, paper source, released page, experiment
data) is its own git repo at `<workspace_dir>/<repo>/` with a remote,
and the shell reaches it with a symlink in the matching folder:

| Link in shell | Points to |
|---|---|
| `code/<repo>` | a codebase (several links when several repos) |
| `paper` | the paper source repo (e.g. an Overleaf git clone) |
| `release/<repo>` | project page or public release |
| `experiments/<repo>` | an experiments/results repo |

- Each link is a row in the `CLAUDE.md` **Repository Map** with its
  remote URL. A dangling link means "not cloned on this machine": clone
  it from the URL; the unit is not broken.
- Ignore rules go in the repo's own `.gitignore`.
- Categories with no heavy artifacts (most Legal, Admin, Asset, Event)
  have no workspace repos; the shell is everything.

### Large binaries

The shell stays docs-sized. Any file over ~1 GB or folder over ~10 GB
(video, checkpoints, datasets, photo dumps) lives elsewhere:

1. Data that belongs to code → the workspace repo's ignored folders
   (`outputs/`, `data/`) or an experiments repo.
2. Media with no code → external or network storage.
3. The shell folder keeps a `README.md` naming the canonical location
   (optionally one-line `.stub` files for grep). Small derived artifacts
   (summary tables, a few plots, the final cut) may stay.

Typical repo ignores: video `*.mp4 *.mov *.prproj`; audio `*.wav
*.flac`; ML `*.ckpt *.pt *.safetensors outputs/ wandb/`. Git LFS is fine
under ~5 GB per file when every collaborator has it.

To fix an oversized shell: `du -sh <shell>/*`, copy each offender to its
new home, verify (count + size or checksum), move the shell copy to the
Trash, leave the pointer `README.md`, and record the move as a date-only
calendar record.

---

## Content: where a file goes

Outside the shell, no folder is prescribed. The agent working in a unit
decides its content folders, by these principles, and writes the result
down so the next session follows the same layout instead of inventing
another.

### 1. Sort by lifecycle, not by project type

Ask what will happen to the file next, not what category the project is:

| The file is | Test | Goes in |
|---|---|---|
| A **record** | I wrote it; it is tied to a date; once written it is not edited | `notes/` |
| A **living document** | It describes how things are *now* and is edited when they change (design, spec, runbook, glossary, reading list) | a content folder such as `docs/`, no date in the name, one current copy |
| **Received material** | Someone else made it; it is kept as it arrived (mail, a handout, their paper, a record from an office) | a content folder named for what it is (`correspondence/`, `records/`, `papers/`) |
| An **output** | It was sent or submitted to someone | a content folder (`submissions/`, `filings/`), named with the date it went out |
| **Working material** | A queue to work through, a dry-run, a scratch export, screenshots taken to check something | a content folder named for the job (`review/`, `qa/`); goes to `archive/` or the Trash when the job is done |
| A **recorded meeting** | It was recorded; the recording and its reading text stay together | `meetings/` (`references/standards/meetings.md`) |
| **Generated or heavy** | A tool can make it again, or it is large | not in the shell: a workspace repo or its ignored folders (below) |

A file that is two of these is two files: the dated decision in `notes/`,
the current design in `docs/`. A list put in front of the owner for a decision
is working material while it waits and a record once it is decided: it
gets its date and kind and stops changing.

### 2. `notes/` holds records only

`notes/` is not the default destination. A file belongs there only when
all three hold: the owner or the agent wrote it, it has a date, and it
will not be edited after that day (a correction is a new note that names
the old one). Experiment write-ups, analyses, call logs, session logs and
literature notes are records. A runbook, the current design, a to-review
list, a screenshot folder, a received `.eml` and a recorded meeting's
reading text are not.

### 3. The current version is findable without reading dates

One living document per subject. When a design is replaced, the old one
moves to `archive/<YYYY-MM-DD>_<reason>/`; no `-v2` / `-v3` siblings. If
a record's conclusion was later overturned, its first line under the
title says so and names the note that replaced it.

### 4. Folders grow when content arrives and split when they blur

- Name a folder for what is in it, lowercase kebab-case, a plain noun
  (`evidence/`, `reading/`, `review/`). See
  [Common folder names](#common-folder-names) before inventing one.
- Split a folder when it passes about 30 entries or holds two kinds of
  thing. A long `notes/` splits by subject or phase into subfolders
  (`notes/round1/`), each file keeping its date prefix.
- No numeric prefixes, no empty folders, no catch-alls (`misc/`,
  `other/`, `files/`).

### 5. The unit declares its own layout

Every unit's `CLAUDE.md` has a `## Layout` section: one line per content
folder saying what goes in it, and what does not when that is the likely
mistake. It is the unit's local rule and wins over the examples in this
file.

- Read it before placing a file. Follow it even where you would have
  chosen differently.
- Adding, renaming or splitting a folder means editing `## Layout` in the
  same change. A folder not listed there is a defect.
- A layout change that moves existing files is recorded as a date-only
  calendar record (`<tag>-layout-YYYYMMDD`: what moved where and why).

### Bringing an existing unit in line

An older unit is not rebuilt. Its ledgers, a frozen `PLAN.md` and its own
notes cite files by path, and a moved record breaks those citations for
little gain. So:

1. Check nobody is working in it: files changed in the last hour or two
   mean another session is; come back later.
2. Write `## Layout` for the folders as they are. This alone stops new
   files from landing in the wrong place.
3. Move only what is not a record: screenshots, queues, generated
   output, living documents. Keep each filename, so an old citation
   still names the file, and add one line to the folder's `## Layout`
   entry saying where such files used to be.
4. Leave cited records where they are, crowded or not. If one must
   move, rewrite the ledger entries that cite it (ledger command `get`,
   then `put`) in the same change.
5. Before moving a folder, grep the unit's skills, scripts and scheduled
   jobs for its path; a path a tool writes to stays.
6. Copy, verify checksums, trash the originals; then the
   `<tag>-layout-YYYYMMDD` record.

---

## notes/

- Name: `YYYY-MM-DD_<kind>_<kebab-topic>.md`. The date is the day the
  thing happened or was written.
- Kinds: `log`, `experiment`, `analysis`, `literature`, `review`, `plan`,
  `lab-note`, `pitch`, `proposal`, `transcript`, `retrospective`, and
  `note` when nothing more specific is true. Pick the
  most specific; a new kind is fine when none fits: one lowercase word or
  kebab phrase.
- A multi-file note is a dated folder with the same pattern
  (`2026-03-18_lab-note_cache-eviction/`). Its figures live inside it;
  build output and dependencies (`node_modules/`, rendered decks) do not.
- Assets shared by several notes go in an underscore folder
  (`notes/_round1_figures/`).
- One topic per note, first line `# Title`.

---

## people.html: the Who file

One `ek-person` div per person or organisation the unit involves. The
div is a **pointer**, not a contact record: `data-card-uid` (the Apple
Contacts card's iCloud CardDAV UID, identical on every device of the
account), the name as it was when added, `data-since` / `data-until`,
and a `<p>` with the role in *this* unit. Phone, e-mail and address stay
on the card. Ledger bodies refer to a person as `@<id>`.

- **A solo unit has no `people.html`.** It appears once anyone besides
  the owner is involved. No file means "nobody but the owner".
- **Write it only through `scripts/people.py`:**

  | Command | Does |
  |---|---|
  | `find <text>` | card UIDs matching a name, organisation, phone or e-mail |
  | `add <home> <uid> --role "…" [--slug S] [--since D]` | append a div (id `<tag>-<slug>`, globally unique) |
  | `set <id> [--role …] [--since …] [--until YYYY-MM-DD]` | change a div |
  | `list <home> [--json]` | resolve every pointer live: current name, org, phones, e-mails |
  | `check [<home> …]` | dangling pointers (default: all units) |

  It reads a temporary copy of the local address book (never the live
  file), uses only the standard library, and is local: nothing syncs
  this file. Exit 0 ok, 1 not found, 2 dangling pointers found.
- **No card, no entry.** Create the Contacts card first; a new card has
  no UID until iCloud assigns one, so wait and `find` again.
- A person leaves → `set <id> --until YYYY-MM-DD`; never delete a div.
  Their details change → edit the card, never this file.
- Never store the AppleScript `id` of a card: it is a per-device row
  number that changes when a Mac is reinstalled.

---

## Commands

### `init <keywords> [--type project|area]`

1. **Infer** the type (default project), year, category and name, the
   Definition of Done and deliverables. Gate quietly: no end → suggest
   `--type area`; trivial → suggest just doing it. An area goes through
   the steps in [Areas on two levels](#areas-on-two-levels-groups) first.
2. **Pick the home tag**; check it is unused.
3. **Skeleton:** create `<parent>/<Name>/notes/.gitkeep`, then run the
   ledger command's `init <parent>/<Name>` (creates `admin/` with both
   ledgers). Add only the content folders whose content is arriving now.
4. **`CLAUDE.md` and `README.md`** from `references/templates/`, filling
   `{{NAME}}`, `{{TYPE}}`, `{{CATEGORY}}`, `{{TAG}}`, `{{HOME}}`
   (`10_Projects/<Name>`, `20_Areas/<Name>` or, with groups,
   `20_Areas/<Group>/<Name>`). `## Layout` in
   `CLAUDE.md` lists the content folders just created (none yet is fine).
   The ledgers come only
   from the ledger command's `init`; `templates/admin/people.html` is the
   skeleton `people.py` writes on its first `add`. Sensitive categories add the confidentiality notice.
5. **Workspace repos**, only when an artifact exists: clone or create the
   repo in `<workspace_dir>/`, symlink it into `code/` (or `paper`,
   `release/`, `experiments/`), add the Repository Map row.
6. **Vault linkage** (`link` below) for files that already exist.
7. **Start record:** one date-only `ek-event` `<tag>-init-YYYYMMDD`
   ("Project created: <Name>" / "Area created: <Name>"), one first-person
   paragraph on why it exists, naming any linked Vault files. Known
   deadlines → `ek-reminder`s. Known people → `people.py add`.

Report the tree, the inferred name / category / DoD, Vault files linked,
and the start record's `ok: true` (or why not).

### `reorg <path>`

Turn a loose folder (a Downloads batch, an old directory) or a
non-conforming unit into the shell.

1. **Read everything**, `find . -type f` with no depth cap. Open PDFs
   (first pages for classification) and every image: screenshots often
   hold the only record of a portal status, fee or timestamp.
2. **Infer** the unit and run `init`.
3. **Place each file:**

   Sort by lifecycle ([Content](#content-where-a-file-goes)), using the
   unit's `## Layout` when it has one and writing one when it does not:

   | What | Where |
   |---|---|
   | Dated records the owner or agent wrote | `notes/` with a kind |
   | Living documents (design, runbook, spec) | a content folder such as `docs/`, undated, one current copy |
   | Received material, references | a content folder named for what it is |
   | Outputs that were sent | a content folder (`submissions/`, `filings/`) |
   | Queues, dry-runs, check screenshots | a job folder while live; `archive/` or Trash when done |
   | Build output, dependencies, large data | out of the shell (workspace repo, Trash if regenerable) |
   | Contracts, case paperwork | `admin/` unless a content folder fits |
   | Proof of payment | stays in this unit, in a content folder (`receipts/`, `evidence/`, `correspondence/` for mail); the money-flow destination books it (`addons/receipts/README.md`) |
   | Dead ends, superseded material | `archive/<YYYY-MM-DD>_<reason>/` |

   Rename records to the Vault naming scheme.
4. **Dedup** by checksum (`md5 -q`): already in the Vault → symlink, do
   not copy; identical copies inside the folder → Trash.
5. **Facts from images onto the timeline:** each becomes a date-only
   calendar record naming the image as source, or a reminder if it is an
   open deadline.
6. PDFs that need to be searchable may get a Markdown sibling folder of
   the same name (`Doc.pdf` + `Doc/Doc.md` + `Doc/images/`), from any
   PDF-to-Markdown tool.
7. A non-conforming unit ends in the same state: no `.git` in the shell,
   repos in `<workspace_dir>/` and symlinked, relative Vault links, both
   ledgers, and a `## Layout` in `CLAUDE.md` that matches the folders.
   Reorganising an existing unit's content folders is the same job at
   smaller scale: move by copy-verify-trash, fix links that pointed at the
   old paths, update `## Layout`, write the `<tag>-layout-YYYYMMDD` record. Do not back-fill old history into the ledgers.
8. People found while reading → cards, then `people.py add`; a retired
   contacts file goes to the Trash once every person resolves via
   `people.py list`.

Close with one date-only record `<tag>-reorg-YYYYMMDD` (what moved where,
what was trashed) and the checks `find . -type d -empty`,
`find -L . -type l` (explain each dangling link), `du -sh .`.

### `archive [name]` (projects)

1. **Check** against the Definition of Done. `reminder.html` has no
   reminder with empty `data-completed` and no `data-deleted` (read each
   open-looking one through the ledger command: a tick on the phone may
   not have arrived yet); `calendar.html` has no future event. If not
   done, warn; reminders the user drops get `data-deleted=YYYY-MM-DD`.
   **Nothing that runs may use the path.** On every machine, search for the
   folder name in what starts by itself and the scripts it calls: launchd
   plists, schedulers, agent jobs and prompts, compose files
   (`grep -rIl <name> <those places>`; the owner notes list them). Any hit
   stops the move until the job is repointed or retired. The same check
   comes before renaming a unit.
2. **Closeout (3R)**:
   - **Refine** — reusable tools and templates are generalised and copied
     to `30_Resources/`; final outputs (published paper, judgment,
     signed contract) go to the Vault (`references/vault.md`).
   - **Reduce** — remove noise: build products, logs, `node_modules`,
     virtualenvs, re-downloadable datasets (keep the manifest that
     regenerates them). Proprietary formats that matter get an open copy
     beside them (PDF/A, CSV/JSON, Markdown).
   - **Record** — the context capsule, as the `<p>` of a date-only
     `<tag>-archive-YYYYMMDD` record ("Project archived: <Name>"): final
     state (delivered / abandoned and why), entry points (where the final
     data and the code that made it are), open threads, and what it
     needs to run again. Read back `ok: true`.
3. **Workspace repos:** each has a clean `git status`, nothing ahead of
   its remote, and a Repository Map row. Then the shell link and, if the
   user agrees, the local clone go to the Trash. The remote is the
   archive; no zips in the shell.
4. **Move** only after the archive record is present in the local copy
   of `calendar.html` (moving while sync is still delivering creates a
   conflict copy): `mv <root>/10_Projects/<name> <root>/99_Archives/`.
   Ledgers in `99_Archives/` keep syncing, without the title prefix.
   An archived unit still takes a late original (a recording, a receipt)
   that belongs to it, with a dated line in its `admin/calendar.html`.

### `review [name]` and `retire <name>` (areas)

Areas are not archived on a date; they are distilled on a cycle
(default quarterly, `area_review` in the config). `review` walks each
area (or one) and proposes:

- **Demote** — it has become pure collection → `30_Resources/`.
- **Retire** — it has stopped → `retire`.
- **Merge** — it overlaps another, or stayed thin; keep one, link from the
  other.
- **Promote** — part of it has grown a deadline → `init --type project`.
- **Clean** — empty shells, build junk, misfiled files → Trash or their
  right home.

Each change is a date-only `<tag>-review-YYYYMMDD` record in that area.
`retire` = the archive steps 1–4 above with "Area retired: <Name>", moving
`20_Areas/<name>` to `99_Archives/` (out of a group:
`99_Archives/<Group>_<Name>`).

### `link [name]` (Vault linkage)

1. **Unit** from the name, the current directory, or a pick list.
2. **Search terms:** dates in the ledgers, names in `people.html`, case
   numbers in `CLAUDE.md`, keywords from the Definition of Done.
3. **Search** `00_Vault/` by entity, date prefix, case number; show the
   candidates and let the user pick.
4. **Link** with a relative symlink: into `evidence/` for Litigation /
   Immigration / Claim, `admin/` otherwise.
   `cd <unit>/admin && ln -s ../../../00_Vault/<path>/<file> .`
5. **Record** one date-only `<tag>-vault-link-YYYYMMDD` (same-day links
   share one) naming each file and its Vault path. When filing *into*
   the Vault, the Vault side of the linkage is in `references/vault.md`.

---

## Categories

The category list (pillars, their subtypes, whether a category gets
workspace repos, and what it is for) lives in one place: the
`project_categories` block of the vocabulary file (`vocab` in
`orbit.yaml`; start from `references/vocab.example.yaml`). A project's
calendar comes from the `calendars` map in `orbit.yaml`, keyed by the
category token of the folder name.

### Common folder names

Not a requirement. These are names that have worked, listed so that the
same thing gets the same name across units; a unit uses the ones it has
content for and adds its own. `→ repo` = holds symlinks to workspace
repos only (that part is fixed, see [Workspace repos](#workspace-repos)).

| Category | Names in use | README sections |
|---|---|---|
| Research | `code/`→repo, `paper`→repo, `experiments/`, `papers/`, `figures/`, `presentations/`, `recordings/`, `submissions/`, `release/`→repo | Deliverables, Resources |
| Dev | `code/`→repo, `docs/`, `ops/`, `release/`→repo | Deliverables, Roadmap, Resources |
| Course | `syllabus/`, `lectures/`, `assignments/`, `projects/`, `lab/`, `exams/`, `code/`→repo | Grade Targets, Resources |
| Litigation | `evidence/`, `correspondence/`, `filings/`, `opposing-party/`, `budget/` | — (case numbers in CLAUDE.md) |
| Immigration | `evidence/`, `correspondence/`, `filings/`, `notices/` | — |
| Claim | `evidence/`, `correspondence/`, `filings/` | Resolution Target |
| Admin | `records/`, `correspondence/`, `bills/` | — |
| Asset | `title-and-registration/`, `insurance/`, `maintenance/`, `warranty/`, `photos/`, `correspondence/` | Retention Policy (CLAUDE.md) |
| Sale | `listings/{drafts,photos,comps}/`, `correspondence/{pre-sale,post-sale}/`, `shipping/`, `tax/` | Target Buyer / Price |
| Travel | `itinerary/`, `bookings/`, `receipts/{pre_trip,during_trip,post_trip}/`, `presentation/` | Reimbursement Budget |
| Event (hosting) | `venue/`, `guestlist/`, `schedule/`, `budget/`, `contracts/`, `correspondence/`, `speeches/` | Budget |
| Creation | video: `raw/`, `drafts/`, `assets/`, `licenses/`, `production/`, `exports/`, `release/`; writing: `manuscript/`, `drafts/`, `submissions/`; design: `sources/`, `drafts/`, `exports/` | Deliverables, Rights / Venues |
| Career | `onboarding/`, `deliverables/`, `handover/` | — |

Any category: `docs/` (living documents), `review/` or `qa/` (working
queues), `correspondence/` (mail as received), `meetings/` (a recorded
meeting's recording and its reading text under one name, one subfolder per
recurring series; `references/standards/meetings.md`), `recordings/` (audio
and video as recorded that is not a meeting,
`YYYY-MM-DD_HHMM_<topic>.<ext>`, original bytes; a converted copy keeps the
name with a suffix; the transcript goes to `notes/`).

Where category facts go: key dates, schedules, roadmaps and logs → the
ledgers; people → `people.html`; case numbers and retention policy →
`CLAUDE.md`; everything else above → a `## ` section of `README.md`.

Habits worth keeping in specific categories:

- **Research** — `papers/` is other people's work (one folder per paper),
  `paper` is yours. `figures/` keeps one source folder per figure;
  exports are copied into the paper repo. `submissions/` holds what was
  sent to a venue; tag the paper repo at the same commit.
- **Course** — one folder per assignment holding handout, work and a
  `submitted/` copy. Syllabus deadlines become reminders. `CLAUDE.md`
  states the course's academic-integrity rule.
- **Litigation** — `evidence/` items are symlinks into the Vault.
  `opposing-party/` holds their pleadings and discovery only.
- **Immigration** — the agency is an adjudicator: one-way notices go in
  `notices/`, not `correspondence/`. An expected document not yet
  received gets a `FUTURE_` prefix.
- **Asset / Sale** — a sale spawns a sibling Sale project; each records
  the other; both archive together. Sale tax forms go to the Vault at
  archive.
- **Travel** moves you; **Event** brings people to you.

Cross-cutting names to reach for before inventing one: `budget/`,
`receipts/` (with phase subfolders), `notices/`, `contracts/`,
`photos/`, `licenses/`. Inside any folder, a `_`-prefixed subfolder holds
infrastructure shared by its siblings (`assignments/_styles/`,
`figures/_lib/`).

### Confidentiality defaults

A unit handling sensitive data carries a notice and a retention bullet
under `## Unit-Specific Rules` in its `CLAUDE.md`:

| Category | Notice |
|---|---|
| Litigation / Immigration | Privileged: do not share paths, case numbers, party names or strategy outside this session |
| Medical (Admin) | Health records: keep symptoms and diagnoses out of agent prompts |
| Sale | Buyer address is transient PII: redact 30 days after shipping |
| Event | Guest contact info needs consent before reuse elsewhere |
| Course | Other students' grades or performance are protected |
| Career | Employer-confidential material stays where the employer allows |
