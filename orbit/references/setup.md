# Setup: getting a Mac ready for Orbit

`setup` is the first step, and the one to come back to whenever something
is missing. It runs in six parts, in this order. Every part is safe to
repeat: nothing that exists is overwritten.

| # | Part | Done by | Changes |
|---|---|---|---|
| 1 | Check prerequisites | `setup.py --check` | nothing |
| 2 | Link the skill | `setup.py` | `~/.claude/skills/orbit` → this folder |
| 3 | Folders and config | `setup.py` | the five domain folders + `CLAUDE.md` stubs, `~/.config/orbit/orbit.yaml`, `~/.config/orbit/vocab.yaml` |
| 4 | Sync job | `setup.py --install-job` | a launchd job that pulls Apple-side changes back |
| 5 | Apple access, calendars, list | `setup.py --apple --create-calendars` | Calendar/Reminders permission; missing calendars and the Reminders list |
| 6 | Verify, then a first unit | `setup.py --check --apple`, then `init` | nothing / one new unit |

## How to run it with the person

1. **Ask before running.** Read `references/config.md` and ask only what
   setup asks: the root folder (default `~/Documents`), the inbox
   (`~/Downloads`), the workspace folder for repos (`~/Developer`), the
   default calendar (`Personal`), category calendars if they want more than
   one, the Reminders list (`Orbit`), and whether this Mac is the sync host
   (`local`, the default) or another always-on Mac is (that is the
   `remote-host` add-on: read `addons/remote-host/README.md` first).
2. **Preview.** `python3 <skill>/scripts/setup.py --dry-run` with the
   answers as flags. Show the folders it would create and the config it
   would write. If the root already holds folders with other names, say so:
   setup adds the five domains next to them and moves nothing. Moving old
   material in is `reorg`, a separate, later step (`references/units.md`).
3. **Run.** The same command without `--dry-run`, plus `--install-job` on
   the sync host.
4. **Apple step.** `python3 <skill>/scripts/setup.py --apple
   --create-calendars`. macOS shows two permission dialogs (Calendar, then
   Reminders). The person clicks Allow; never click it for them and never
   script around it. If a dialog never appears, the terminal app that runs
   the agent needs the grant in System Settings → Privacy & Security →
   Calendars / Reminders; the `privacy-helper` add-on is the durable fix.
   `--create-calendars` makes only what is missing, in the default account.
   Without it, missing calendars are reported, not created.
5. **Verify.** `python3 <skill>/scripts/setup.py --check --apple`. Every
   line must read `ok`; each `MISSING` line carries its fix. Setup is done
   only when this exits 0.
6. **First unit.** Offer to create one real project or area with `init`
   (`references/units.md`) and to write its first ledger record through
   `scripts/ek_put.py`, so the person sees the event appear in Calendar.
   That round trip is the end-to-end test.

## Add-ons

Add-ons are off by default. Enable one with `--addon <name>` (repeatable)
or later in `orbit.yaml` under `addons:`; then read its README, which may
add its own setup step. List: `addons/README.md`.

## Re-running

- After moving to a new Mac: run all six parts; the config and vocabulary
  can be copied over first and are then kept.
- After changing calendar names in `orbit.yaml`: run part 5 again.
- When something stops syncing: part 6 (`--check --apple`) says what is
  missing.

## Without macOS

Parts 1–3 and 6 work anywhere; parts 4–5 are macOS only. The ledgers are
still kept and written by `ek_put.py`; they just do not reach Apple apps.
