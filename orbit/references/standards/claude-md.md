# CLAUDE.md files

A `CLAUDE.md` is working instructions for the agent, not project documentation.

## What goes in

| Write | Do not write |
|-------|--------------|
| Build / test / run commands, copy-pasteable | Status, progress, schedules |
| Directory layout (a unit: `## Layout`, one line per folder) | Meeting notes, logs, diaries |
| Naming rules and conventions | Personal data of any kind |
| Non-obvious traps | Anything readable from the code or git history |
| Pointers to other documents | General best practice, long background |

Test: does the line help the agent *work on the files*, or is it the
project's *business data*? The first goes in `CLAUDE.md`; the second goes in
`README.md`, `notes/` or the `admin/` ledgers.

## Layers

| Level | File | Holds |
|-------|------|-------|
| Root | `<root>/CLAUDE.md` | Architecture, cross-domain rules, document index |
| Domain | `00_Vault/CLAUDE.md`, `10_Projects/CLAUDE.md`, ... | Structure and naming for that domain |
| Sub-domain | e.g. `00_Vault/04_Legal/CLAUDE.md` | Rules specific to that branch |
| Unit | `10_Projects/<name>/CLAUDE.md`, `20_Areas/<name>/CLAUDE.md` | Commands, layout, conventions of one project or area |

A child inherits its parents. Write only the delta.

## Pointer, not copy

Every rule has one home. Elsewhere, link to it with a path and one line
saying when to read it. A copied rule drifts; a pointer cannot.
Vocabularies (category lists, exception lists) live in one data file and are
referenced, never pasted.

## No personal data

Never put in a `CLAUDE.md`: names, phone numbers, emails, addresses, ID or
passport numbers, membership numbers, card or account numbers (not even the
last four digits), confirmation or order numbers, or anything else that
identifies a person.

When the agent needs such a value, the `CLAUDE.md` points to where it lives:

| Kind | Home |
|------|------|
| Long-lived, reused (frequent-flyer number, ID numbers) | A private identity registry file, or the password-manager add-on |
| One-off, tied to one event (booking confirmation) | That event's entry in the unit's `admin/calendar.html`, or its README |
| Credentials, tokens, keys | The password manager only (see `security.md`) |

Test: will I need this number next time I do something similar? Yes:
registry. No: the event.

The agent reads the value when needed and does not copy it back into any
`CLAUDE.md`.

## Format

- Lines of at most 98 characters.
- Tables instead of long paragraphs; one concept per line.
- Paths and commands in code spans or blocks.
- No one-off debugging recipes.

## Checklist

- [ ] No personal data.
- [ ] Commands run as written.
- [ ] Nothing the code or a parent `CLAUDE.md` already says.
- [ ] Matches the current state of the files.
- [ ] Instructions for the agent, not project records.
