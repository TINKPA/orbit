# Inbox: processing new files to zero

Every new file enters through one inbox (`inbox_dir` in `orbit.yaml`,
default `~/Downloads`) and leaves it for its permanent home. A run ends with
the inbox empty except for files waiting on a question.

Paths below use the defaults; real values come from `~/.config/orbit/orbit.yaml`.
Run `uv run scripts/filing.py config` to see what is in effect.

## The pipeline

Every item goes through the same eight steps, whatever its source.

| # | Step | What happens |
|---|---|---|
| 1 | **collect** | List new items in the inbox (and any other source asked for) |
| 2 | **normalize** | Local copy of the bytes, SHA-256, source name, sender, received date |
| 3 | **context** | Which active project or area is it about? |
| 4 | **classify** | Money-flow destination, Vault, project, area or resource |
| 5 | **dedup** | `filing.py lookup`: already filed? |
| 6 | **place** | Name it, move it (copy, verify, trash the original) |
| 7 | **verify** | Destination exists and its SHA-256 matches |
| 8 | **record** | `filing.py record`, plus the matched home's ledger record |

Then the original leaves its source (inbox files go to `~/.Trash/`), and
the run ends with one report.

### 1-2 · collect and normalize

- List the inbox: `ls -la ~/Downloads`. Globs are case-sensitive; use
  `*.[pP][dD][fF]`.
- Archives (`.zip`): unpack into a fresh `mktemp -d` folder; each file is
  its own item, the archive goes to the Trash once every part is filed.
- iCloud placeholders: `brctl download <file>` and wait before reading.
- Read before deciding: PDFs and images with the Read tool (it OCRs scans;
  `pages: "1-3"` is enough to classify), HTML with
  `textutil -convert txt -stdout`.
- A scan holding several documents: read every page, write the page map
  (`pages 1-3 → A, 4 blank, 5-9 → B`), then split with
  `qpdf in.pdf --pages in.pdf 1-3 -- A.pdf`. Each part is its own item
  (`original`: `scan.pdf#p1-3`).
- A password-protected PDF: keep the encrypted original as received;
  decrypt a copy (`qpdf --decrypt --password-file=<(…) in.pdf out.pdf`)
  and file that. Never write the password into a file, log or ledger.

### 3 · context

List the homes (`ls ~/Documents/10_Projects ~/Documents/20_Areas`) and grep
their `CLAUDE.md` / `README.md` for the item's identifiers (company,
person, case, order or policy number, course code, address):

```bash
grep -rl "IDENTIFIER" ~/Documents/10_Projects ~/Documents/20_Areas --include="*.md" --include="*.html"
```

A file about an active home is that home's material: read its `CLAUDE.md`
and follow where it already keeps this kind of document. Its precedent
beats the generic table below. Name the matched home in the report, or say
"no home matched".

### 4 · classify (first match wins)

1. **Proof that money moved** (receipt, paid bill, invoice, refund)?
   → the **money-flow destination** (`money_flow.destination` in
   `orbit.yaml`; unset means a Vault folder under `03_Financial/`, or an
   external receipts tool from the `receipts` add-on). Kinds that stay in a
   Vault folder anyway (account statements kept as a series, fee receipts
   that prove legal status) are listed in `money_flow.exceptions` (or, when that is unset, the
   vocabulary's `routing.money_flow_exceptions`).
   **When step 3 matched a home, the original goes there first**, whatever
   its form (mail, scan, photo, PDF): in the folder its `CLAUDE.md` names, or
   in the Vault, linked from each, when two or more homes need it. The
   destination then reads that file and books it; its own file is a cache
   (`addons/receipts/README.md`, "Who holds the original"). With no home, the
   destination holds the original.
2. **A fact about identity, ownership, qualification, a record, a filed
   return?** → `00_Vault`, VNS name, domain folder per `domains:` in the
   vocabulary (see `vault.md`).
3. **Material for an active project or area?** → that home
   (`10_Projects/<name>/` or `20_Areas/<name>/`), in the folder its
   `CLAUDE.md` names.
4. **External material being collected?** → `30_Resources/<kind>/`.
5. **Unsure?** → skip-and-ask (below).

Test: "proof I paid" → money-flow (the home first, when there is one); "a record of who I am / what I own" →
Vault. Seams: a medical bill is money-flow, a medical report is Vault; a
registration fee is money-flow, the registration card is Vault.

Compiled outputs (a signed PDF, a submitted form) go to the Vault and are
linked from the home; drafts and sources stay in the home.

### 5 · dedup

```bash
uv run scripts/filing.py index            # refresh the Vault SHA-256 index (incremental; skips iCloud placeholders)
uv run scripts/filing.py lookup FILE...   # "new" or "duplicate", with where the copy is
uv run scripts/filing.py lookup --origin ID   # same item, other bytes (e.g. a mail Message-ID)
```

- **Exact duplicate:** do not file again. Report where it is; the original
  leaves the inbox.
- **`filed-before-now-missing`:** the log has it, but no copy is at the logged
  path, in the Vault or in the money-flow store. Not a duplicate: look at where
  the log says it went (an archived unit, a withdrawn filing) before deciding.
- **A hit only in the money-flow store** for a payment that belongs to a home:
  that copy is not the original. File the original in the home, then record it
  with the existing `mf_id`; do not upload again.
- **Near duplicate** (same identifiers, different bytes: a rescan, a newer
  version): a question for the user, not a guess. Also grep the Vault by
  date + entity and by identifiers, which the hash cannot see. Exception:
  a true-size scan of a card, passport, visa or register replaces the
  older picture of it (`references/standards/scans.md`).

### 6 · place

- **Vault:** `YYYY-MM-DD_Category_Entity_description.ext` (rules in
  `vault.md`). `ls` the target folder first and follow its precedent.
  Check the name before moving:

  ```bash
  uv run scripts/filing.py check 2026-03-14_Registration_Doe_Jane_vehicle_2026.pdf
  ```

- **Home or resource:** a descriptive name that fits the folder's existing
  files; no VNS needed.
- **Money-flow:** a folder destination takes the file as is (or the name
  its README asks for); an external tool takes an upload and returns an id.
- **Moving:** `cp` to the destination, compare SHA-256, then
  `mv <original> ~/.Trash/`. Name collision → stop and ask; never overwrite.

### 7 · verify

`shasum -a 256 <dest>` equals the item's hash. For an external money-flow
tool, the upload has reached a terminal "done" or "already there" state;
if the tool is unreachable, leave the file in the inbox and say so. Never
put it in the Vault instead.

### 8 · record

One line per kept or trashed item, written after the move (the script
refuses a `dest` that does not exist yet):

```bash
uv run scripts/filing.py record --json '{"source":"downloads","original":"scan_0042.pdf",
  "sha256":"<64 hex>","kind":"vault",
  "dest":"~/Documents/00_Vault/02_Assets/Vehicles/2026-03-14_Registration_Doe_Jane_vehicle_2026.pdf",
  "project":"2026_Admin_ExampleCar","ledger_id":"<calendar record id>","note":"≤200 chars"}'
uv run scripts/filing.py log --days 7
```

`"recorded": true` means the line was read back from the log. Anything else
is not recorded: fix what `errors` says and run it again.

Run it on any machine. With a remote `sync_host` the line is checked here and
written there over `filing_command`, because two machines appending to one
cloud-synced file lose lines without an error. When the sync host does not
answer, nothing is written: leave the filing open and record it later; never
append to the log by hand. `lookup` and `log` read this machine's copy, so a
line just recorded shows up there only after the cloud has synced; do not
record a second time because it is not visible yet.

| Field | Rule |
|---|---|
| `source` | One of the registered sources (below) |
| `original` | Name or id of the item where it came from |
| `kind` | `vault` / `money-flow` / `project` / `area` / `resource` / `trash` / `skip` |
| `dest` | Absolute or `~` path; for an external money-flow tool, its name |
| `sha256` | Required for anything kept |
| `origin_id` | Stable id from the source (mail Message-ID, a recording's UUID). Required in practice for a source that keeps its copy: it is what stops a second filing |
| `mf_id` / `mf_status` | External money-flow tool only: its record id, or `dedup` / `near_dup`. A payment whose original is in a home or the Vault is one line: `kind` and `dest` say where the original is, `mf_id` which transaction booked it |
| `project`, `ledger_id` | The matched home and its calendar record |
| `note` | ≤ 200 chars; the story goes in the home's calendar record |

When a home matched, also add a date-only record to its
`admin/calendar.html` naming the file and its path, and symlink Vault files
into the home (relative link from `admin/`). The ledger format and sync are
in `references/ek.md`; linkage rules are in `vault.md`. **A filing is
complete only when both the log line and the ledger record exist.** A
deadline found in a document becomes a reminder in that home's
`admin/reminder.html`.

## Skip-and-ask

An item you are unsure about stays exactly where it is. There is no holding
folder. Questions are collected and asked at the end of the run, one line
each, with what you saw and the choices. Never leave a file half-moved.

## Safety

1. Never `rm`. Discard with `mv <file> ~/.Trash/`; across volumes, copy,
   verify, then trash the original.
2. Secrets (passwords, recovery codes, API keys, private keys) are never
   filed. Tell the user to put them in their password manager; trash the
   file only with their OK.
3. Never modify an original in place: work on a copy.
4. Keep batches small (a few large PDFs per turn).
5. No side effects outside filing: no mail labels, filters or messages to
   anyone unless the user asks.

## Report

1. Per item: source → destination and new name (or external id), matched home.
2. Duplicates and where the existing copy is.
3. Skipped items, each with its question.
4. What left each source.

## Sources and add-ons

Core sources (valid `source` values out of the box):

| source | What | After filing, the original |
|---|---|---|
| `downloads` | Files in `inbox_dir` | `mv` to `~/.Trash/` |
| `desktop` | A file on the Desktop the user points at | `mv` to `~/.Trash/` |
| `mail-eml` | An email the user names, exported as raw `.eml` (one file per message; export every message of the thread) | Left to the user unless an add-on handles it |
| `portal-download` | A file fetched from a website into a `mktemp -d` folder | — |
| `chat-text` | Text pasted into the chat, saved as a file | — |
| `url` | A saved web page | — |
| `in-place` | A file already in the system that is renamed, split or moved | `original` = its old path |

Other sources (chat apps, messaging attachments, a mail API, phone
screenshots, scanner folders, a second household member's hand-off) are
add-ons under `addons/`. An add-on that brings a source:

1. documents where it fetches from, how it verifies the bytes (download
   twice and compare SHA-256 where the source allows), and what happens to
   the original afterwards (shared sources are never touched without the
   owner's say-so). One of three (`structure.md`, "Apps are intake, not
   homes"): **cleared** after the filed copy is verified, **stays** because
   the app is that kind's home, or **cache** when it cannot be cleared;
2. registers its source name in `orbit.yaml`:

   ```yaml
   extra_sources: [chat-archive, phone-screenshots]
   ```

   `filing.py record` rejects any source not in the core list or here.

## Hints

| Hint | Meaning |
|---|---|
| `to 10_Projects/<name>` | Route everything to that home |
| `*.pdf only` | Only PDFs |
| `receipt` | Force money-flow routing |
| `for <Person> medical` | Files belong to that person, medical domain |
| a source name | Only that source |
