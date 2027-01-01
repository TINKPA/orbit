# Configuration: `orbit.yaml`

Every per-user value lives in one file, `~/.config/orbit/orbit.yaml`
(override the path with `$ORBIT_CONFIG`). `scripts/setup.py` writes it on
first run; edit it by hand afterwards. Every key is optional: a missing key
takes the default below, and having no file yet means "all defaults" (root
`~/Documents`, local-only sync, no add-ons). A file that should exist but
cannot be reached (a link into a mount that is down, a path in
`$ORBIT_CONFIG` with nothing there) stops every script instead. Scripts read it through
`scripts/orbit_config.py`; none of them hard-code a path, host or calendar.

Paths starting with `~` expand to the user's home. Paths that are not
absolute are relative to `root`.

## Setup

```bash
python3 scripts/setup.py                      # asks a few questions
python3 scripts/setup.py --yes                # all defaults, no prompts
python3 scripts/setup.py --yes --dry-run      # show actions, write nothing
python3 scripts/setup.py --yes --target DIR   # use DIR as $HOME (testing)
```

Flags: `--root`, `--inbox`, `--workspace`, `--calendar` (default calendar),
`--category-calendar CATEGORY=CALENDAR` (repeatable), `--reminder-list`,
`--sync-host`, `--money-flow DEST`, `--addon NAME` (repeatable),
`--interval MIN`, `--install-job`, `--force`.

Setup creates the five domain folders with a `CLAUDE.md` stub in each,
writes `orbit.yaml`, and copies `references/vocab.example.yaml` to
`~/.config/orbit/vocab.yaml` (or the `vocab` of an existing config) if that
file is missing. It never overwrites an existing folder or `CLAUDE.md`;
it keeps an existing `orbit.yaml` and launchd plist unless `--force`. The
sync job (`ek_sync.py --reverse-only`, run by a Python that can import
EventKit) is printed, not installed, unless `--install-job` is given; then
the plist goes to `~/Library/LaunchAgents/` and is loaded with
`launchctl bootstrap`. A kept config decides the job's label, and a job
already loaded under that label is left alone. With a remote `sync_host` the job belongs on that
machine, so setup only prints it.

## Keys

### Layout

| Key | Default | Meaning |
|---|---|---|
| `version` | `1` | Schema version of this file. |
| `root` | `~/Documents` | Folder holding the five domains. |
| `vault` | `<root>/00_Vault` | Vault folder, if it lives elsewhere (e.g. an encrypted volume). |
| `inbox_dir` | `~/Downloads` | Where new files arrive. |
| `workspace_dir` | `~/Developer` | Where workspace repos (code, paper, data) live; home shells symlink into it. |
| `homes` | `[10_Projects/*, 20_Areas/*, 99_Archives/*]` | Globs, relative to `root`, whose matches are homes. A home is any folder with an `admin/` ledger; the sync loop scans `<home>/admin/{calendar,reminder}.html` and nothing deeper. With `areas_vocab`, `20_Areas/*` also covers the areas inside each group. |

### Ledger sync (ek)

| Key | Default | Meaning |
|---|---|---|
| `sync_host` | `local` | `local`: this Mac owns the ledgers and talks to Calendar / Reminders. Otherwise the host name of the one machine that does, as `hostname` prints it there (case and a `.local` / `.lan` suffix are ignored; not an ssh alias such as `mini`). The sync job and `ek_put.py` check it on every run and do nothing elsewhere (`skip-not-sync-host`), so give that machine a fixed name (`sudo scutil --set HostName <name>`) rather than one the network hands out. The default `ek_put_command` runs `ssh <sync_host>`, so an ssh `Host` of the same name is needed, or set `ek_put_command`. Only that machine writes ledgers and runs the sync job; others send writes to it. |
| `ek_put_command` | derived | The command that writes a ledger. Empty means: `python3 <skill>/scripts/ek_put.py` when `sync_host` is `local`, and `ssh <sync_host> '<same command on that host>'` otherwise. Set it explicitly when the remote copy lives at a different path. |
| `filing_command` | derived | The command that runs `filing.py` on the sync host; `filing.py record` uses it on every other machine, because the filing log has one writer too. Empty means the same derivation as `ek_put_command`, for `filing.py`. Set it when the remote copy lives at a different path or the ssh alias is not the host name. |
| `subscriptions_command` | derived | The same for `subscriptions.py record`: the command that runs `subscriptions.py` on the sync host. Set it wherever `filing_command` is set, for the same reasons. |
| `calendars` | see below | Map from project category to Apple calendar name. `default` is used for areas and for any category not listed. An `ek-event` with its own `data-calendar` keeps it. Names must match existing calendars exactly (emoji included); the loop never creates calendars. |
| `calendar_by_category` | `true` | `false`: an `ek-event` with no `data-calendar` always goes to `default`; the other names in `calendars` are then only the calendars the loop may write and search. |
| `reminder_list` | `Orbit` | Apple Reminders list an `ek-reminder` goes to by default. Created if missing. |
| `reminder_lists` | `[]` | Other Reminders lists a reminder may name with `data-list` (for example one shared with the household). They must already exist in the Reminders app; ek never creates them. |
| `reminder_states` | `{}` | Map from a reminder's state (`deadline`, `scheduled`, `next`, `waiting`, `someday`; `references/reminder-states.md`) to the Reminders list that shows it, for example `next: Next Actions`. A reminder with `data-state` goes to its state's list unless it names a `data-list`. The names are yours; two states may share a list, and a state left out uses `reminder_list`. A list named only here is created when a reminder first needs it. Once the map is set, a new reminder must say its state. Empty: every reminder goes to `reminder_list`. A key that is not one of the five states stops every script. |
| `state_dir` | `~/.orbit/ek` | Sync log, run lock, hand-edit lock and `push-pending.json`, the ids whose ledger version wins the next push (local disk, never a synced folder). |
| `push_job` | empty | launchd label of a job that runs `ek_sync.py --push`. Empty: `ek_put.py` runs the push itself as a child process. Set it when the process calling `ek_put.py` has no Calendar / Reminders grant (for example over ssh on a remote sync host). |
| `outbox` | empty | Folder (relative to `root`, or absolute) through which machines that are not the sync host queue ledger writes; the sync host applies them with `ek_put.py drain` (see `ek.md`, section 7). Empty: such machines are refused. Must be inside the cloud-synced tree. |
| `homes_vocab` | empty | YAML file saying what a home is for and which title words claim an entry for it (see `ek.md`, "The right home"). Empty: no check. |
| `areas_vocab` | empty | YAML list of the first-level area groups: `groups:` (name → `holds`, `not`) and `system:` (flat folders allowed beside them). Areas then live in `20_Areas/<Group>/<Area>`, and `ek_put.py` refuses the first ledger of an area anywhere else (`references/units.md`, "Areas on two levels"). Example: `references/areas.example.yaml`. If it is set but cannot be read, every script stops. Empty: areas sit directly in `20_Areas/`. |
| `places_vocab` | empty | The place book: YAML list of verified places (slug, title, address, lat, lon, aliases, confirmed). Read by `scripts/place.py` and by `ek_put.py` for `data-place` (see `ek.md`, "Places"). Empty: `data-place` is refused. |
| `default_event_minutes` | `60` | Length given to a timed event written with no end or with end equal to start; `ek_put.py` notes it in the body. |
| `member_outboxes` | empty | Household owner: list of `{member, path, grants}`. `path` is that member's request folder, `grants` a TSV of `<relpath><TAB><rw\|ro>`; `drain` applies a member's requests to homes granted `rw` only. |
| `shared_mount` | empty | Household member: where the owner's tree is mounted. Homes linked from it are the owner's: the member's loop skips them. |
| `shared_outbox` | empty | Household member: this member's request folder on that mount. |
| `outbox_stale_minutes` | `60` | A pusher heartbeat, or a pending request from this machine, older than this is reported as a warning on every queued write. |
| `sync_python` | empty | Interpreter command for `ek_sync.py`. Empty: this Python if it can import EventKit, else `uv run --with pyobjc-framework-EventKit --with pyobjc-framework-CoreLocation python`. Without CoreLocation a place goes to Apple as text, without coordinates. |
| `notes_marker` | `Notes` | Word in the delimiter of the block the loop owns inside an event's notes. Changing it on a calendar that already has synced events duplicates that block. |
| `ledger_stylesheet` | empty | Stylesheet linked from new ledgers (relative to `root`, or absolute). Empty: no link. |
| `sync_job.label` | `com.orbit.ek-sync` | launchd label of the periodic sync job. |
| `sync_job.interval_minutes` | `30` | How often the job pulls changes made in Apple (ticked reminders, moved events) back into the ledgers. Writes made through `ek_put_command` push at once and do not wait for it. |

Default `calendars`:

```yaml
calendars:
  default: Personal
  Research: Research
  Dev: Development
  Academic: Academic
  Course: Academic
  Admin: Personal
  Legal: Personal
  Asset: Personal
  Career: Personal
  Event: Personal
```

The category is the token after the year in a project folder name
(`2026_Research_ExamplePaper` → `Research`). A subtype (e.g. `Course`) is
its own key, so list it when it should not fall through to `default`. The
category list itself is `project_categories` in the vocabulary file.

### Units and documents

| Key | Default | Meaning |
|---|---|---|
| `owner_notes` | `[]` | Files (or one file) with this user's own procedures: where their intake comes from, extra steps after filing, how people are kept. Read in step 0, after the config; they win where they differ from the general steps. Keep personal data out of the skill folder by putting them here. |
| `area_review` | `quarterly` | How often areas are reviewed (`references/units.md`, `review`). |
| `sample_stylesheet` | unset | Stylesheet that marks sample / demo pages (`references/standards/samples.md`). Linked, never copied. |

### Filing

| Key | Default | Meaning |
|---|---|---|
| `vocab` | `~/.config/orbit/vocab.yaml` | The vocabulary file: Vault (VNS) categories and project categories. Start from `references/vocab.example.yaml`. Missing: `filing.py check` tests the name format only. |
| `filings` | `<root>/.orbit/filings.jsonl` | Append-only filing log, one JSON line per filed file. Written on the sync host only, through `filing.py record` (see `filing_command`). |
| `subscriptions` | `<root>/.orbit/subscriptions.jsonl` | Append-only log of the user's keep / read / unsubscribe decisions on list mail (`scripts/subscriptions.py`). One per person: each decides about their own mailboxes. Written on the sync host only, through `subscriptions.py record` (see `subscriptions_command`). |
| `index_cache` | `~/.cache/orbit/vault_index.tsv` | Rebuildable index of Vault files (hash, path). |
| `extra_sources` | `[]` | Extra intake source names an add-on registers (core: downloads, desktop, mail-eml, portal-download, chat-text, url, in-place). |
| `money_flow.destination` | unset | Where proof-of-payment documents (receipts, paid bills, invoices) that belong to no unit go instead of the Vault, and what books those that do belong to one: a folder, or `receipts` for the receipts add-on. Unset: they are filed in the Vault under `03_Financial/` like any other financial record. A plain string is read as the destination. |
| `money_flow.exceptions` | `[]` | Kinds that stay in a Vault folder anyway; each entry has `kind`, `to`, `category`, `why`. Unset: the vocabulary's `routing.money_flow_exceptions`, if it has one, so several people sharing one vocabulary keep one list. Keep the list in exactly one of the two places. |
| `money_flow.uploads_dir` | — | Folder of the receipts app's originals, named by SHA-256, so dedup can see them. |

### Add-ons

| Key | Default | Meaning |
|---|---|---|
| `addons.<name>.enabled` | `false` | Turns on the add-on in `<skill>/addons/<name>/` (name with `_` for `-`, e.g. `remote_host`). Each add-on documents its other keys under `addons.<name>`. Core works with every add-on off. |

## Example

`examples/orbit.yaml` is a complete file with every key set, for a user
whose ledgers live on a second Mac reached over ssh (the `remote-host`
add-on). The default is one machine: `sync_host: local`.
