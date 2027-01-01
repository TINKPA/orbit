# Log: write a session's work back into its unit

Use when the user says "log this", "/log", "log today's work", or hands you a
note, screenshot or transcript to record. Input can be the current session
itself, pasted text, an image, or a file path.

The record of what happened lives in one place: the event bodies of the unit's
`admin/calendar.html`. Dated things still to be done become `ek-reminder`s in
`admin/reminder.html`. Div format, attributes and sync rules are in
`references/ek.md`; this file only orders the steps.

`EK` below means the ledger writer `scripts/ek_put.py` (or `ek_put_command`
from `orbit.yaml`), described in `references/ek.md`
(`EK get|put|append|set|init|sync`). Never edit a ledger with a plain file write;
the writer validates the div, places it, syncs it and reports the result.

## 1. Find the unit

The unit is the project or area the work belongs to: what you were doing when
it happened. A lecture reflection goes to that course, a car repair to the car
area. Things that happened along the way in one narrative stay together; do not
split them across units. Only the unit root has ledgers; a subfolder never gets
its own `admin/`.

Search projects, areas and archives (roots from `~/.config/orbit/orbit.yaml`):

```bash
grep -rli "<keyword>" "$ROOT/10_Projects" "$ROOT/20_Areas" "$ROOT/99_Archives" \
  --include=CLAUDE.md --include=README.md --include="*.html"
```

One match: use it. Several: ask the user to pick. None: ask; never guess.
Purely personal events that belong nowhere go to the journal area
(`20_Areas/Journal` by default).

## 2. Check sources, clarify, draft

Before asking anything, check the sources that bear on the content: the unit's
files and ledgers, the calendar, mail, and any add-on stores you have (contacts,
receipts). Replace vague wording with the exact facts you found ("bought it a
month ago" becomes the date, model and amount).

Whatever is still ambiguous (names, numbers, mis-transcribed terms), ask with
2-3 candidates plus "let me say it". While dates, names or places are still
being discussed, the text stays in chat as a draft. Write to a ledger only
after the user confirms or explicitly says to write it.

## 3. Write into an event body

Decide where it goes:

1. **The thing already has an event** (planned earlier, or created by sync):
   append `<p>` paragraphs to that event with `EK append <id>`. Do not create
   a second event.
2. **No event, but exact start and end are known**: create a past `ek-event`
   with `data-start`/`data-end` and put the body under the title. A session of
   work with a clear start and end (first to last action) is a timed event, not
   an all-day one. Work handed between machines or sessions on the same thing
   is one event spanning earliest to latest action.
3. **No exact times**: a date-only record. `data-start="2026-09-12"` becomes an
   all-day event; add a bare-date `data-end` (inclusive) for a multi-day span;
   `data-start="2026-08"` (month only) never reaches the calendar app. Routine
   back-and-forth (a query sent, a reply received) gets `data-sync="no"` so it
   stays in the ledger only.

If one narrative spans several things, put it in the main one; if none is
clearly main, write a date-only record for the day.

```html
<div class="ek-event" id="ex101-lecture3-20260915" data-calendar="Academic"
     data-start="2026-09-15T12:00:00-07:00" data-end="2026-09-15T13:50:00-07:00">
  EX101 Lecture 3: Example Topic

  <p>Coherent narrative of what happened and what was concluded.</p>
</div>
```

Body rules:

- Title = text before the first child element: short English, always, in
  the pattern the earlier entries of the same series use (`ek.md`, "Before
  writing an event"). Body is always in `<p>`; bare text becomes part of the
  title.
- Continuous prose: no bullets, headings or numbering. One topic per paragraph
  for long inputs.
- Objective and short (a session is usually 3-4 sentences). State what
  happened and what was decided; the user's own "I think / I decided" stays as
  said. Keep every point the user made; add nothing, do not summarise away
  content.
- When the details live in a file in the unit (a guide, a CSV), write the
  conclusion and numbers and name the file; do not copy the list.
- No emotions unless asked; if added, mark them as a guess.
- Only real facts that matter: no housekeeping, no edit history.
- Future events: the title, the place (`data-place`), and the practical facts
  the source gives (what was booked, phone, cancellation policy, "time may
  change"); no "planned for 3pm" prose. Time changes are made by dragging in
  the calendar app.
- New progress is a new paragraph at the end. A wrong title or paragraph is
  fixed in place (`EK put` the whole corrected div), with no "correction" note.
- No false precision: timed only when the exact times are known; otherwise a
  date or month.

### Recorded meetings

A recorded meeting (advisor, group, interview) keeps two files in the unit's
`meetings/` folder: the recording and its reading text. The rules are in
`references/standards/meetings.md`. Its `ek-event` is the exception to the
body rules above: the body is one `<p>` holding the reading text's path
relative to the root, and nothing from the meeting's content. Write it after
the user has confirmed the reading text. To-dos marked in the reading text
become reminders (section 4).

A meeting without a recording (only the user's account) is logged as normal
narrative.

## 4. To-dos become ek items

When the content contains something to be done, with a date or without.
This holds for
every source: a session, a dictated diary or weekly note, a to-do list, a
chat. A to-do written only into a diary file is a to-do nobody is reminded
of. Before writing an event follow `ek.md`, "Before writing an event"
(existing entry, series, place).

- A to-do becomes an `ek-reminder` in `admin/reminder.html` with its
  `data-state` (`references/reminder-states.md`, "Choosing the state"): a
  last day set from outside is `deadline`, a day it can only be done on or
  that the user picked is `scheduled`, something the user waits on is
  `waiting`, an idea not yet committed to is `someday`, anything else is
  `next`.
- An appointment or activity with a known start and end becomes an `ek-event`
  in `admin/calendar.html`, with no extra reminder.
- Id: `<unit-short>-<slug>-YYYYMMDD`, lowercase, globally unique, never
  changed. Search all ledgers for it first; the same thing mentioned again
  updates the existing div.
- Date but no time on a deadline: due 23:59 that day. "Remind me" with no
  date: `next`, with no `data-due` and no alarm; a date is never made up.
  An event with no time: ask. A start with no end: write the
  start; the writer gives `default_event_minutes` and says so in the body.
  A deadline written as an event ends when it starts (a moment, not a block).
- A diary or note that mentions an event already in a ledger ("went to the
  vet, all fine") gets one line appended to that event (`EK append`), not a
  new record.
- An implied, conditional follow-up ("if the time does not work I'll call to
  change it"): ask whether to add a reminder; write it only after a yes.

Write with `EK put <unit>/admin/<ledger>.html` (stdin = one div). The writer
creates `admin/` and the ledger from the skeleton if missing. Several at once:
write each with `--no-sync`, then `EK sync <id> <id> …`.

An item is done only when all four hold:

1. every `data-*` value is valid JSON / ISO 8601 with the offset of that day
   (mind DST);
2. written through `EK`;
3. `EK` reports `ok: true` for the id with an action (`create`, `update`,
   `update-notes`, `forward-completed`) and the uid written back;
4. read back to the user in plain words ("Synced: due 9/15 23:59, alarm at
   due time").

Never call a written-but-unsynced div "a reminder created". Month-only and
`data-sync="no"` records never reach Apple (the writer reports `no-op`), so
step 3 does not apply; date-only records need all four. A body appended to a synced event syncs too: check that the event's
notes now carry the record section.

When the to-do is finished, `EK set <id> data-completed=YYYY-MM-DD`; sync ticks
it off in Reminders. To retire one, `EK set <id> data-deleted=YYYY-MM-DD`;
never delete a div.

## Report

Say which event got the body (id and ledger), or which date-only record was
created; for each ek item, its id and the sync result. Anything still a draft:
"not written, waiting for confirmation".
