# Orbit

Orbit is a personal file system that Claude Code runs for you. It is one
Claude Code skill: a set of rules, references and small scripts that let
Claude file your downloads, start and close projects, keep a dated record
of what happened, and keep your deadlines in Apple Calendar and Reminders
in step with your files.

Everything is plain files in one folder (by default `~/Documents`):

```
~/Downloads        the inbox: new files arrive here
~/Documents
├── 00_Vault       facts that never change: IDs, contracts, filed returns
├── 10_Projects    work that ends
├── 20_Areas       responsibilities that keep going
├── 30_Resources   material you collected from elsewhere
└── 99_Archives    finished projects and retired areas
```

## Projects and areas

A project is an orbit that lands; an area keeps circling.

Both are the same kind of folder, called a unit:

```
2026_Research_ExamplePaper/
├── CLAUDE.md          rules for Claude
├── README.md          what and why, for you
├── notes/             dated records, frozen once written
└── admin/
    ├── calendar.html  what happened and what is scheduled
    ├── reminder.html  deadlines and to-dos
    └── people.html    who is involved (once anyone is)
```

A project has a Definition of Done. When it is met, Claude closes it out
and moves it to `99_Archives/`. An area (`Finance_Planning`, `Health`)
has no end; it gets a periodic review and is retired when it stops
mattering. Code and papers live as git repos in `~/Developer` and are
symlinked into the unit.

The two ledger files are readable HTML. Each event or reminder in them is
one `<div>`. A sync loop (the "ek bridge") copies them to Apple Calendar
and Reminders and brings back what changes there: tick a reminder on your
phone and the ledger records it.

## Requirements

- Claude Code.
- macOS with Calendar and Reminders for the ek bridge, plus Python 3.10+
  and [uv](https://docs.astral.sh/uv/) (it installs PyObjC for the sync
  loop on demand).
- Everything else (the tree, filing, logging, the standards) is plain
  files and works anywhere Claude Code runs. Without macOS, the ledgers are
  still kept; they just do not sync.

## Install

```bash
git clone https://github.com/TINKPA/orbit.git ~/src/orbit
python3 ~/src/orbit/orbit/scripts/setup.py --dry-run          # preview
python3 ~/src/orbit/orbit/scripts/setup.py --install-job      # folders, config, skill link, sync job
python3 ~/src/orbit/orbit/scripts/setup.py --apple --create-calendars   # Calendar/Reminders access
python3 ~/src/orbit/orbit/scripts/setup.py --check --apple    # everything ok?
```

Setup links the skill into `~/.claude/skills/orbit`, creates the five
folders (it never overwrites existing ones), writes
`~/.config/orbit/orbit.yaml` and a starter vocabulary, installs the sync
job, then asks macOS for Calendar and Reminders access (click Allow in the
two dialogs) and creates any missing calendars and the Reminders list.
`--check` changes nothing and lists what is still missing, each with its
fix. Or just ask Claude to "set up Orbit": it follows
`references/setup.md`.

Every setting is in `orbit.yaml`: root folder, inbox, calendar names,
reminder list, sync host. See `references/config.md`. The calendars named
there must already exist in Apple Calendar: the sync loop never creates
them; setup does on request (see Install).

## Quick start

Look at `examples/tree/` first. It is a small made-up root with one
project, one area, one archived project and one Vault file.

Then, in Claude Code:

- "new project for my EX101 course" → creates `10_Projects/2026_Course_EX101/`
  with its ledgers and a start record.
- "new area for home maintenance" → the same shell under `20_Areas/`.
- "process my inbox" → files everything in `~/Downloads` and asks about
  anything it is unsure of.
- "clear my mailbox" → reads every thread, files the `.eml` with its unit,
  ticks or adds reminders, trashes the mail copy, then shows what is due.
- "log this" → writes what this session did into the unit's calendar.
- "what's due today" → lists due reminders and works on the one you pick.
- "archive the EX101 project" → closeout, then a move to `99_Archives/`.

## Add-ons

Extras that fit one household but not every user (a second Mac as the
always-on sync host, a password vault, a receipts service, sharing with a
family member, Mail/Notes/Photos/Messages and chat apps as inbox sources)
live in `addons/`. All are off by default. See `addons/README.md`.

## Layout of this skill

```
SKILL.md        entry point Claude reads
references/     how each part works (structure, units, vault, inbox, ek, log, ...)
scripts/        setup, config reader, ledger writer and sync loop, filing log, people pointers
addons/         optional extras, off by default
examples/       a sample orbit.yaml and a sample tree
```

Tests: `uv run --with pytest python -m pytest scripts/tests`. They use
synthetic data and never touch Calendar, Reminders or the network.

## License

MIT. See `LICENSE`.
