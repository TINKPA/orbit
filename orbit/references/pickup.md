# Pickup: do a reminder in a fresh session

Use when the user says "what's due today", "what can I do now", "work on
today's reminders",
"/ek", pastes an `ek:<id>` or a reminder title, or names a reminder to work on.

A reminder is an issue: its title says what to do, its body gives background,
and its unit (project or area) holds the rest of the context. Pickup turns
"copy the reminder, paste it, explain which thing it is" into one number.

Its sibling is `mail` (`references/mail.md`), which starts from what
arrived instead of what is due and ends by showing this same list.

`EK` means the ledger writer `scripts/ek_put.py` (or `ek_put_command` from
`orbit.yaml`; see `references/ek.md`). Listing is `scripts/ek_list.py`,
read-only, over every unit's `admin/reminder.html` under the homes in
`~/.config/orbit/orbit.yaml`.

## 1. Choose one

```bash
ek_list.py list          # open reminders due today or overdue (default)
ek_list.py state next    # what can be done now and has no day; also waiting, someday, …
ek_list.py find <words>  # match id, title or unit; also takes a pasted title or ek:<id>
ek_list.py all           # every open reminder, soonest first, undated last
ek_list.py show <id>     # one reminder: unit, ledger, due, body
```

- No argument: show the numbered list as is and wait for a number. Ask even
  if there is only one.
- An `ek:<id>` or full id: `show` it. Anything else: `find`; one hit, start;
  several, list them and let the user pick.
- Several picked at once: see *Several at once* below.
- A plain Apple reminder with no ek id and no unit: do it from the root,
  skip step 2, and tell the user to tick it off in Reminders themselves (no
  ledger to write).

Before acting, read the live div with `EK get <id>` (a synced copy may lag the
sync host). If it already has `data-completed` or `data-deleted`, tell the
user it is closed and stop.

## 2. Move into the unit

If the session is not already at the unit root, move there (the `unit` path
from `ek_list.py show`): in the desktop app use its change-directory tool; otherwise
keep using absolute paths. Being at the root makes the unit's `CLAUDE.md` and
`.claude/` settings load as real instructions instead of text read once.
Move at most once per session; for a reminder in a different unit, suggest a
new session.

## 3. Load context

1. Read the unit's `CLAUDE.md` and `README.md`.
2. Read the recent end of `admin/calendar.html` and any entries related to this
   reminder, plus other `admin/reminder.html` items on the same matter. When
   the work books or moves an appointment, follow `references/ek.md`, "Before
   writing an event" (existing entry, series, place) before the write.
3. Open files, mail and contacts the reminder body points to.
4. Tell the user in two or three sentences what the reminder asks, where it
   stands, and what you will do. Then start; wait only if the next step itself
   needs approval.

## 4. Do it

Work under the global and unit rules. Sending messages or mail, submitting
forms and paying are outward actions: show a draft and wait for a clear yes.
Things only the user can do (a call, a signature, a biometric prompt): say so
and stop.

## 5. Write back

Record progress so a later session can continue:

- **Any progress**: log it into the unit's calendar per `references/log.md`.
- **Done**: `EK set <id> data-completed=YYYY-MM-DD`. Not done until `EK`
  reports `ok: true` for the id; sync then ticks it off in Reminders.
- **Partly done, now someone else's move** (waiting on a reply, a
  delivery, an approval): do not tick it. `EK set <id> data-state=waiting
  data-alarms='[]'`, and `EK append <id>` a paragraph on what was sent and
  to whom. Its date, if it keeps one, is the day to ask again; with no
  such day add `data-due=null`. When the reply comes it goes back to
  `next` (or gets its real day) the same way
  (`references/reminder-states.md`, "Changing state"). Or complete it and
  `EK put` a new follow-up reminder (`<prefix>-<action>-<date>`) when the
  next action differs.
- **Partly done, a new day**: `EK get <id>`, change `data-due` and the
  alarm with it (`data-alarms`, one `absoluteDate` at the new due moment),
  and `EK put <ledger>` the whole div on stdin; then `EK append <id>` a
  paragraph on where it stands. A put on stdin needs no quoting; a JSON
  value given to `EK set` over ssh loses its quotes unless the whole
  remote command is one quoted string, and `set` refuses what arrives
  broken.
- **Blocked**: `EK append <id>` a paragraph saying where it is stuck; leave the
  status alone.

End with one line: the reminder's status now and when to look at it next.

## Several at once

If the user picks several and the client can start sessions, this session only
dispatches: one new session per reminder, started in that reminder's unit root
(no worktree), prompted to "use the orbit pickup flow on `ek:<id>`: <title>",
with background that it was dispatched, is already in the unit, and should
follow steps 1-5 with drafts shown before any outward action. Two reminders in
the same unit that are consecutive steps of one matter go to one session.
Report a small table: reminder, session, folder. Do not do their work or
answer for them; their questions go to the user in that session.

Without session spawning, take them one at a time in this order.
