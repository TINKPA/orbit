# ek: ledgers synced to Apple Calendar and Reminders

ek is Orbit's bridge between plain-HTML ledgers and Apple's Calendar and
Reminders. Every home (a project or an area) keeps two hand-readable ledgers;
a sync loop pushes their entries to Apple and pulls back what the user changes
on the phone (reminder ticks and due dates, event drags). The ledger is the record; Apple is the alarm clock.

Scripts: `scripts/ek_put.py` (the only writer of ledgers) and
`scripts/ek_sync.py` (the sync loop). Settings come from
`~/.config/orbit/orbit.yaml`; the defaults below apply when a key is absent.

| Setting | Default | Meaning |
|---|---|---|
| `root` | `~/Documents` | Root that holds `10_Projects/`, `20_Areas/`, `99_Archives/` |
| `homes` | `10_Projects/*`, `20_Areas/*`, `99_Archives/*` | Globs (relative to `root`) whose matches are homes |
| `sync_host` | `local` | Machine that owns the ledgers and runs the loop |
| `calendars` | `default: Personal` plus a category map | Calendars ek may write: the map's values. `default` is used when nothing else applies |
| `reminder_list` | `Orbit` | The Reminders list of a reminder that names no other |
| `reminder_lists` | `[]` | Other existing lists a reminder may name with `data-list` |
| `reminder_states` | `{}` | The Reminders list of each state (`data-state`); section 6 |
| `state_dir` | `~/.orbit/ek` | Log, locks, push state on the sync host |
| `push_job` | empty | launchd job that runs the push; empty = `ek_put.py` runs it as a child process |
| `notes_marker` | `Notes` | Word in the delimiter of the block the loop owns inside an event's notes |
| `places_vocab` | empty | The place book (section 2, "Places") |
| `default_event_minutes` | `60` | Length of a timed event written with no end |

All keys are documented in `references/config.md`.

## 1. Ledgers

- Each home has exactly two ledgers at its root:
  `<home>/admin/reminder.html` holds `ek-reminder` divs,
  `<home>/admin/calendar.html` holds `ek-event` divs.
- **The filename is the type and is authoritative.** A div in the wrong
  ledger is rejected whole (`wrong-ledger`), never dispatched by its class.
- Ledgers live at the home root only. A sub-topic of a home writes into the
  home's ledgers; no ledger is ever opened in a subfolder.
- The loop scans exactly six globs under `root`:
  `{10_Projects,20_Areas,99_Archives}/*/admin/{reminder,calendar}.html`,
  plus `20_Areas/<Group>/*/admin/…` for each group in `areas_vocab`.
- An entry changes home with `move <home> <id> …`: same text, same id, same
  Apple item. Never delete a div here and put it there. A series stays.
  Archived homes keep syncing (completion and deletion still flow).
- What happened is written into the event's body in `calendar.html`. There is
  no separate log file: each home has these two ledgers and nothing else for ek.
  A recorded meeting is the one exception: its event's body holds only the
  path of its reading text (`references/standards/meetings.md`).
- A new ledger is created from the skeleton by `ek_put.py` (on `put` to a
  missing ledger, or `init <home>`). Never invent another layout.

### Skeleton

```html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="…"> <!-- only when ledger_stylesheet is set -->
<title>reminder · Example_Home</title>
</head>
<body>
<h1>Example_Home · reminder ledger</h1>
<p>One ek-reminder div per entry. data-uid is written by the sync loop.
Done: set data-completed="YYYY-MM-DD". Retire: set data-deleted="YYYY-MM-DD";
never delete the div.</p>
<!-- template (commented divs are never parsed)
<div class="ek-reminder" id="home-slug-YYYYMMDD" data-state="deadline"
     data-due='{"year":2026,"month":1,"day":1,"hour":23,"minute":59}'
     data-completed="">
  Imperative title in English
</div>
-->
</body>
</html>
```

Divs are appended before `</body>`. Examples in a ledger stay inside
`<!-- -->`: commented divs are invisible to the parser, which is what lets a
ledger double as its own documentation.

## 2. Components

### Title and body

The text inside the div **before its first child element** is the title; it
goes to Apple. Everything from the first child element on is the body. The
body is always wrapped in `<p>`: bare text after the title would be read as
part of the title and pushed as the calendar title.

```html
<div class="ek-event" id="ex101-lecture-20260915" data-calendar="Academic"
     data-start="2026-09-15T12:00:00-07:00" data-end="2026-09-15T13:50:00-07:00">
  EX101 Lecture 3: Example Topic
  <p>What happened, as connected prose.</p>
  <p>A new topic gets a new paragraph.</p>
</div>
```

- Reminder titles: English, imperative, verb first ("Submit HW 1 report").
- Event titles: short English description, no forced verb, no URLs.
  Always English, also when the conversation is not; the provider's or
  place's own name may stay as written ("Milo grooming (Happypaw! Club)").
  A series keeps one title pattern: copy the earlier entries' wording.
- Both must make sense out of context. Do not write the home prefix; the loop
  adds it (section 6).
- An event's body is pushed into the event's notes as a delimited record
  block; the ledger wins inside that block, everything else in the notes is
  left alone. Reminder bodies stay in the ledger only.

### ek-reminder

| Attribute | Value | Notes |
|---|---|---|
| `id` | `home-slug-yyyymmdd` | Required. See section 3 |
| `data-state` | `deadline` / `scheduled` / `next` / `waiting` / `someday` | Where the reminder stands. Decides its list (section 6) and whether it has a date and an alarm (below) |
| `data-due` | `{"year":…,"month":…,"day":…,"hour":…,"minute":…}` or `null` | JSON date components; hour/minute optional. Only for a real day. Explicit `null` clears an existing due date; omission leaves it unchanged. A date changed in the Reminders app is read back (section 5) |
| `data-alarms` | `[{"absoluteDate":"2026-09-15T23:59:00-07:00"}]` or `[]` | For a `deadline` or `scheduled` reminder, exactly one alarm at the due moment. Explicit `[]` clears alarms; more alarms hijack the displayed time |
| `data-priority` | `1` / `5` / `9` | High / medium / low |
| `data-list` | `Family` | Optional. A list other people see, one of `reminder_lists`; it comes before the state's list (section 6) |
| `data-completed` | `""` or `YYYY-MM-DD` | Empty on creation. Section 5 |
| `data-deleted` | `YYYY-MM-DD` | Retires the entry. Section 5 |
| `data-uid` | Apple external identifier | **System field.** Written by the loop only |

To deliberately make an existing reminder undated and silent, use
`EK set <id> data-due=null data-alarms='[]'`. Use JSON `null`, not an empty
string, `{}`, or removal of the attribute: omitting `data-due` preserves
an existing Apple due date. Alarm sync is independent and unchanged:
`data-alarms='[]'` explicitly clears alarms, a nonempty array remains the
requested alarm set, and an omitted `data-alarms` still means an empty set.

The state says what the date means, and the writer refuses a div where the
two do not go together. Choosing the state is a judgement:
`references/reminder-states.md` has what each one holds and the questions
to ask.

| `data-state` | `data-due` | `data-alarms` |
|---|---|---|
| `deadline` | Required: the last moment, set from outside | One, at the due moment |
| `scheduled` | Required: the day it can be done, or the day the owner chose | One, at the due moment |
| `next` | None: `null` | None (absent or `[]`) |
| `waiting` | Optional: the day to ask again | None |
| `someday` | None | None |

When the user gives less:
- A last day without a time: due that day at 23:59.
- Neither date nor time ("remind me to…"): no date and no alarm. With a
  state it is `next`. A date is never made up.
- A new reminder that says its state and leaves `data-due` out is written
  with `data-due="null"`: it has no date, and one given to it later in the
  Reminders app is read back (section 5).

With `reminder_states` set, a new reminder must say its state; `put`
refuses one that does not. A reminder already in a ledger without
`data-state` keeps working as before: it has whatever date its div
gives it and lives in `reminder_list` or its `data-list`.

### ek-event

| Attribute | Value | Notes |
|---|---|---|
| `id` | `home-slug-yyyymmdd` | Required |
| `data-start` | ISO 8601 with offset, `YYYY-MM-DD`, or `YYYY-MM` | Shape decides the kind of entry (section 4) |
| `data-end` | Same shape as `data-start` (not `YYYY-MM`) | A timed event with none, or one equal to the start, gets `default_event_minutes` and a body line saying so. Inclusive last day for multi-day all-day |
| `data-calendar` | One calendar name from `calendars` | The one place for the order. Absent = the home's `calendar` in `homes_vocab` (written into the div when it is first put), else the calendar mapped to the home's category (`2026_<Category>_…`) only if `calendar_by_category` is true, else `default`. Unknown names are rejected; calendars are never auto-created |
| `data-place` | slug from the place book | The usual way to give a place: the writer fills `data-structuredLocation` from the book. `ek_put.py put … --place <slug>` does the same for every event on stdin; `set <id> data-place=<slug>` changes the place of an existing event in place (same id) |
| `data-structuredLocation` | `{"title":"…","address":"…","lat":…,"lon":…}` | Filled from `data-place`; written by hand only for a place just resolved through MapKit and not (yet) in the book. Title and address are both required; lat/lon make Apple get a map pin. Never a hand-typed address. Absent = no location |
| `data-video-call` | URL | Becomes the event's video-call link. Not in the title, not as a location |
| `data-alarms` | `[{"relativeOffset":-900}]` | Seconds relative to start. Absent on a timed event = one alarm at start; `[]` = none. Absent on an all-day event = none |
| `data-sync` | `no` | Record-only (section 4) |
| `data-deleted` | `YYYY-MM-DD` | Section 5 |
| `data-uid` | Apple external identifier | **System field.** Written by the loop; also by a `put` that takes a hand-made event in (section 7, "Taking in hand-made events") |
| `data-adopted` | `YYYY-MM-DD` | **System field.** The loop's mark on a hand-made event it adopted: title, time, alarms and place stay the user's |
| `data-series-uid` | Apple uid of a recurring series | Marks a **series entry** (section 7, "Series"). Written by the `put` that takes the series in; `set` refuses it |
| `data-recurrence` | RFC 5545 rule, e.g. `FREQ=WEEKLY;BYDAY=MO` | Series entries only, filled from Apple by put and the catch-up |
| `data-series` | id of a series entry | **System field.** An occurrence div of that series, written by the catch-up or `split` |
| `data-split` | `YYYY-MM-DD` | **System field.** On a series entry: the day `split` replaced its Apple series with single events (section 7, "Series") |
| `data-occurrence` | `data-start` form | **System field.** The slot Apple made the occurrence for (its original time, also when it was moved) |

Rules:
- Offsets are for the event's own date: across a DST change the offset
  differs from a template copied in another season.
- An event without a known time is not guessed: ask, or write a date-only
  record.
- One ledger entry is one Apple event, also for a repeated session: no
  recurring events that sync. Each occurrence is its own div (same id
  prefix per series), so each can carry its own body; skipped dates simply
  have no div. A series made in Calendar is taken in as a series entry
  carrying `data-recurrence`, and then split: its Apple series becomes one
  single event per occurrence, each bound to its own div (section 7,
  "Series"). `data-recurrence` is written nowhere else.
- `data-location` is not a field; events take `data-structuredLocation`.

Attribute names are matched case-insensitively (the parser lowercases them).
All JSON-valued attributes must parse; `ek_put.py` refuses invalid JSON.

### Places

Locations come from one place book, `places_vocab` (in a household, one file
both people read). Each entry has `slug`, `title`, `address`, `lat`, `lon`,
`aliases` and the `confirmed` date; only Apple-verified places go in.
`scripts/place.py` reads and grows it:

```sh
place.py find "Happy Paw" --id pet-happypaw-20261218   # book + series + used
place.py resolve "Happypaw Club Westside"              # MapKit candidates, read-only
place.py add happypaw-club-westside "Happypaw Club Westside" --title "Happypaw! Club Westside" \
    --alias "Happy Paw" --expect "1200 Sample Ave, Springfield, CA 90000"
place.py show happypaw-club-westside                   # the data-structuredLocation it gives
```

- `find` matches slug, title and aliases (case, spaces and punctuation
  ignored), then reports the latest entries of the same series (`--id`:
  same id with the date cut off) with their place and calendar, and the
  locations the ledgers already used for that name.
- `add` takes a `resolve` candidate (`--pick N`). `--expect` is the address
  the provider gives (confirmation mail, its own site): a candidate at
  another street is refused. A new place goes in only after the user has
  confirmed it; read the resolved address back to them.
- The book belongs to its owner. Where it is read-only (a household member
  reads it through the mount), `add` writes nothing, prints the entry and
  exits 5: write the event with that resolved `data-structuredLocation`
  inline and hand the printed entry to the owner, whose session adds it.
- A place changes in place: `EK set <id> data-place=<slug>` (or put the
  corrected div). The id never changes for a new place.

### Before writing an event

1. **Is it already there?** `EK get` the id you would use, and look for the
   same day and provider in every home. `EK put` names a same-day event at
   the same place or with a name in common (`"warn": "same-day"`, any home
   this machine sees): if it is the same event, retire the new one or do not
   write it; append to the existing one instead.
2. **The series.** `place.py find <provider> --id <the id you would use>`:
   the earlier entries of the same provider in this home give the title
   pattern, the place and the calendar. Copy them unless the source says
   otherwise.
3. **The place.** A book hit: `data-place="<slug>"`. None: `place.py
   resolve`, confirm with the user, `place.py add` (or the member route
   above). A place known only by name is not written as a location; say so.
   A location with a title and no address (a video visit) is written with
   `"warn": "no-address"`; for a real place that warning means look it up.
4. **Enrich, do not skip.** A confirmation, booking or reminder mail that
   matches an existing entry fills what the entry lacks (place, end, phone,
   cancellation policy, what was booked): `EK set` for attributes, `EK
   append` for a body line. "Already in the calendar" is never a reason to
   drop the details.
5. **Implied follow-ups.** "If the time does not work I'll call to change
   it", "they'll send the results next week": ask the user whether to add a
   reminder for it; write one only after a yes.

## 3. Ids

- Format `<home-short>-<slug>-<yyyymmdd>`, lower case, letters, digits, `-`,
  `_` only. Example: `ex101-hw1-20260915`. The date is the due day; for a
  reminder without one, the day it was written. It never follows a later
  change of date or state.
- **Globally unique across every ledger, and never changed.** Upserts,
  completion in both directions, and deletion all locate the entry by id.
  The same id in two ledgers makes the loop refuse both (`duplicate-id`).
- Before writing, search for the id (`ek_put.py get <id>`). The same matter
  mentioned again updates the existing div; it never gets a second id.
- Apple side: the loop writes `ek:<id>` plus a back-link
  `<ledger path>#<id>` at the top of the item's notes. That token, then
  `data-uid`, is how the loop finds its items.

## 4. Kinds of calendar entries

`data-start`'s shape decides everything:

| `data-start` | Kind | Synced? |
|---|---|---|
| `2026-09-15T12:00:00-07:00` (+ timed `data-end`) | Timed event | Yes |
| `2026-09-16` | All-day record for that day | Yes, as an all-day event, no alarm by default |
| `2026-09-19` + `data-end="2026-09-23"` | Multi-day all-day record, both ends inclusive (5 days) | Yes, one spanning event |
| `2026-08` | Month-level record | Never. A month has no honest all-day form |
| any, with `data-sync="no"` | Record-only | Never |

Use for each:
- **Timed event**: anything with known start and end, including work done
  after the fact (a work session is logged with its real start and end, not
  as all-day).
- **All-day record**: only the day is known, or a summary of a day.
- **Record-only** (`data-sync="no"`): routine entries (sent an inquiry, got a
  reply) that would crowd the calendar. They stay in the ledger and any
  dashboard. An entry already synced must first be retired with
  `data-deleted`; only then may it become record-only under a new id.
- Never mix shapes: an all-day `data-start` with a timed `data-end` is
  rejected.

## 5. Lifecycle

### Completion (reminders; both directions)

- Done by the agent: `ek_put.py set <id> data-completed=YYYY-MM-DD`. The next
  push ticks the Apple reminder off with that date (`forward-completed`).
- Ticked on the phone: the next reverse run writes the completion date into
  the div (`completed`).
- Whichever side changes first wins. Completion only moves forward:
  re-putting a div with an empty `data-completed` does not reopen it.
- **The tick and the due date come back from a reminder, nothing else.**
  A new title, an untick or a move to another state's list made in the
  Reminders app is not read back, and the next push sets the ledger's
  title and list again. Rename, change the state, reopen or retire a
  reminder through `ek_put.py`.
- A reminder deleted in the Reminders app (or moved to a list ek does not
  watch) is reported as `reminder-missing` and not recreated. Retire it with
  `data-deleted`, or put it again under a new id.

### Reminder due dates (Apple is authoritative)

For an existing reminder whose div carries `data-due` (a date or `null`),
the Reminders app owns the due date. Change it there; the next reverse run
or push writes it into the div (`reverse-update`, `kind: reminder`):
`data-due`, and with it `data-alarms`, again exactly one alarm at the new
due moment. A due date made day-only or removed in the app loses the alarm
(`data-alarms="[]"`); a removed one is written as `data-due="null"`, and a
date given in the app to a `null` reminder is written with its alarm.
Relative alarms, and a timed reminder kept without an alarm, stay as
written. `data-due` names no zone: a due date set in another time zone is
written as the sync host's wall-clock time for the same moment.

A div that leaves `data-due` out is outside this: the push leaves the date
in Reminders alone (section 2), and none is read into the div.

A reminder that says its state keeps state and date together when the date
comes from the app, and `data-state` is written with it (`reverse-update`):
a date given to a `next` or `someday` reminder makes it `scheduled`; a date
taken off a `deadline` or `scheduled` one makes it `next`, with no alarm; a
`waiting` reminder takes or loses its date, stays `waiting` and gets no
alarm. The next push moves the reminder to the list of its new state.

Only the due date is watched. An alarm changed by itself in the app is not
read back, and the next push sets the ledger's alarm again. A reminder
ticked in the app gives its tick, not its due date.

A write through `ek_put.py` decides instead, for that one id, as for an
event: a `put` of a new reminder, a `put` or `set` that changes `data-due`
or `data-alarms`, or `ek_put.py sync <id>`. The next push sends the ledger's
due date for that id (`data-due=null` takes the due date off in Reminders);
until then reverse runs leave the id alone (`reverse-hold`). A `put` that
changes only the title or body, a `set` of another field, and `append` leave
the due date in Reminders standing. The ids share the events'
`push-pending.json`, and its fallback: without a usable file the ledger wins
on every reminder too.

Reschedule a reminder through `ek_put.py` (`data-due` together with its
alarm) or in the Reminders app, never by editing the file: the next run
reads Apple's date over a hand edit. The lock and the bulk route below
apply to `data-due` as they do to event times.

### Event times (Apple is authoritative)

For an existing event, the Calendar app owns `data-start`, `data-end`,
`data-calendar`. Drag, stretch, or move it to another calendar in Apple; the
next reverse run or push writes those three fields back into the div.

A write through `ek_put.py` decides instead, for that one id: a `put` that
changes the time, calendar, alarms, location or video call, a `set` of one of
those, or `ek_put.py sync <id>`. The next push sends the ledger's values for
that id (`push-update`); every other event keeps what Calendar says, and the
push reads its drags back into the ledger. Until that push, reverse runs
leave the written id alone (`reverse-hold`). A `put` that changes only the
title or body, and `append`, leave Calendar's time standing. If an event was
both dragged and written, the write wins. The ids waiting for their push are
kept in `<state_dir>/push-pending.json`; an id leaves it only after a push
sent it without error. When that file is missing or unreadable, a push falls
back to the old rule, the ledger winning on every event, and logs
`push-state: fallback`.

Bulk correction (dozens of entries, too many to drag): edit the divs through
`ek_put.py ... --no-sync`, then run `ek_put.py sync <id>...` once. No lock is
needed: every edited id is already marked.

Do not hand-edit those fields in the file: the next reverse run reads Apple's
value over a hand edit. If you must, hold the reverse half first:
`ek_sync.py --lock`, edit, `ek_put.py sync <id>...`, then `ek_sync.py
--unlock`. While the lock is held, reverse runs skip (`skip-locked`); it
expires after one hour, and other pushes leave it alone.

Push mode never touches adopted events (`push-skip-adopted`, see section 6)
and never resurrects an event deleted in Apple.

### Deletion

- To stop an entry: `ek_put.py set <id> data-deleted=YYYY-MM-DD`. The next
  push deletes the Apple item (`delete`, or `delete-gone` if it was already
  gone). **The div stays in the ledger** as the account of what happened.
- **Never delete a div.** Once gone from the ledger, the loop cannot see it
  and the Apple item becomes an orphan. Orphans (Apple items with an `ek:`
  token no ledger claims) are reported (`orphan`), never deleted.
- Deleting an event in the Calendar app is not an instruction. The loop
  reports `reverse-missing`, does not recreate it, and does not touch the div.

## 6. Where entries go in Apple

- Reminders: the ledger names the list, in this order.
  1. `data-list`, one of `reminder_lists`: a list other people see (a
     home's `list:` in `homes_vocab` writes it into new reminders). It
     holds every state; the state still decides date and alarm. These
     lists must already exist: a missing one is an error and nothing is
     written.
  2. The list of its `data-state` in `reminder_states`. A state list that
     does not exist yet is made when the first reminder needs it
     (`list-created`), in the account new reminders go to. `data-list`
     never names a state's list: the state does.
  3. Neither (no `data-state`, or a state `reminder_states` gives no list):
     a new reminder goes to `reminder_list` (created if missing), and an
     existing one stays in whichever allowed list the user put it.

  Where 1 or 2 names the list, the ledger decides: `ek_put.py set <id>
  data-state=<state>` (or `data-list=<name>`) moves the Apple reminder
  (remove and re-create: EventKit cannot re-home a saved reminder, so
  `data-uid` changes), and one dragged elsewhere on the phone is moved
  back. The loop searches every allowed list, so a reminder is never
  duplicated by a move between them.
- Events: the calendar the `data-calendar` row of the attribute table
  above gives (the order is kept there only). Calendars must already exist in the user's iCloud account; calendars created
  by scripts are local-only and never reach the phone, so ek never creates one.
- **Title prefix:** an entry from a project home gets `[<Tag>] ` prepended,
  where `<Tag>` is the last `_`-separated token of the project folder name
  (`2026_Course_EX101` gives `[EX101]`). Skipped when the title already
  contains the tag. Area homes get no prefix.
- **Adoption:** if a hand-made event already sits in the same calendar with
  exactly the same start and end, is not recurring and has no `ek:` token, the
  loop adopts it instead of creating a duplicate: it puts the token at the top
  of its notes and leaves the user's title, text, alarms and location alone
  (`adopt`), and marks the div `data-adopted="<date>"`. That mark, not the
  notes, is what keeps the title the user's later: an adopted event whose
  notes were empty holds only the loop's header and would otherwise read
  as loop-made. When the owner agrees the ledger should set the time, alarms and
  place of one such event (a missing end, a place), add
  `data-takeover="<YYYY-MM-DD>"` to its div: push then moves it like any
  other; the user's own title and text still stay. All-day candidates must also match the title (prefix, case and
  whitespace ignored). Two candidates means no adoption.
- **Dedupe:** if two Apple items carry the same token, the loop keeps one (a
  completed one first, else the oldest) and removes the rest (`dedupe`).

## 7. The one-writer rule

All ledger writes happen on one machine, the sync host, through
`scripts/ek_put.py`. In the default single-machine mode the sync host is this
Mac. With the `remote-host` add-on, other Macs run the same commands over ssh
on the sync host and never edit a ledger file locally; a synced copy is for
reading only.

Why: two machines writing one cloud-synced file, with the reader waiting for
the copy to arrive, produces unreadable placeholders and double-created Apple
items. Putting the only writer where the loop runs removes both.

```sh
# upsert one or more divs by id (stdin); a missing ledger is created
ek_put.py put 10_Projects/2026_Course_EX101/admin/reminder.html <<'EOF'
<div class="ek-reminder" id="ex101-hw1-20260915" data-state="deadline"
     data-due='{"year":2026,"month":9,"day":15,"hour":23,"minute":59}'
     data-alarms='[{"absoluteDate":"2026-09-15T23:59:00-07:00"}]'
     data-priority="1" data-completed="">
  Submit HW 1 report to the course site
</div>
<div class="ek-reminder" id="ex101-ask-ta-20260901" data-state="next"
     data-completed="">
  Ask the TA which dataset the project may use
</div>
EOF
ek_put.py get <id>                         # current div as the sync host has it
ek_put.py append <id> <<< '<p>More.</p>'   # add to the body (bare text gets <p>)
ek_put.py set <id> data-completed=2026-09-14
ek_put.py set <id> data-state=waiting      # asked; now their move
ek_put.py init 20_Areas/Finance_Planning   # both empty ledgers for a home
ek_put.py put <ledger> --no-sync < divs.html; ek_put.py sync <id> <id>
```

Ledger paths are relative to `root`. What `ek_put.py` guarantees:
- **Validation before write**, the same checks the loop applies: valid JSON,
  calendar in `calendars`, start/end shapes, type matches ledger, id
  syntax and global uniqueness, non-empty title, a reminder's state with
  its date and alarm. A bad div never reaches a
  ledger. Several divs in one `put` are all validated first; one bad div
  rejects the batch.
- **Upsert keeps system state.** Re-putting a div carries over `data-uid`,
  and any `data-completed` / `data-deleted` already set, from the old row.
  `data-calendar`, `data-list`, `data-state` and `data-here` are kept too
  when the new div leaves them out; to change one, name the new value.
- **One put is written whole or not at all.** Every div is checked first
  (including the id living in another ledger and the home's default), then
  the ledger is written once. Write `id="…"` in double quotes and a `>`
  inside a value as `&gt;`; text around the divs is not stored.
- **The home must exist** under that exact name. A put to a home that was
  archived, misspelt or wrongly cased is refused (the message names the
  `99_Archives/` path when there is one); `init` creates the ledgers of a
  new home even before its folder has synced to the sync host.
- `set` refuses `data-uid`, `data-adopted` and non-`data-*` attributes, and checks the div
  as it would be written with the same rules as `put` (real dates, readable
  `data-due` and alarms). One attribute given twice is refused: over ssh,
  quote the whole remote command so a JSON value arrives as one argument.
- The loop reports a div it still cannot read, or a reminder whose state
  does not fit its date or alarm (a hand edit), as `error-invalid` and goes
  on with the others.
- After every write except `get` and `init`, it triggers a push and waits for
  that run (section 8). Its output is the read-back; no manual kickstart or
  log reading is needed.

### Taking in hand-made events

Events the user made in Calendar by hand get a ledger entry by their Apple
uid, never by guessing from a time or a title. One event, one home, one
entry.

1. **List.** On the sync host of the side whose Calendar it is:
   `ek_put.py untracked [--since YYYY-MM-DD] [--until YYYY-MM-DD]
   [--all-calendars]` (default two years back to one year ahead). Read-only.
   One JSON line per event in the allowed calendars (`--all-calendars`: every
   calendar, flagged `"allowed": false`; subscription and birthday calendars
   never) that has no `ek:` token and whose uid no ledger holds: `uid`,
   `calendar`, `title`, `start`, `end` (in `data-start` / `data-end` form),
   `all_day`, `location` (`text`, `title`, `address`, `lat`/`lon` when Apple
   has a map pin), `notes`, `url`, `recurrence` (RFC 5545, the
   `data-recurrence` form), `alarms` (`data-alarms` form), `invite` (someone
   else organised it), `kind` (`past` / `future` / `recurring`). A series is
   one line, with `occurrences` and `last` in the window. A summary line
   counts them per calendar. Over ssh: `<ek_put_command> untracked`; the
   shell has no Calendar grant, so the question travels like a push: a
   request file in `<state_dir>/list-requests/`, a kickstart of `push_job`,
   and the job answers every waiting question instead of pushing
   (`run: ok, mode: list`). A writer whose kick that run swallowed kicks
   again. Without `push_job` the answer comes from a child process with the
   sync Python.
2. **Decide the home.** `ek_put.py homes`, the event's title, place, notes and
   calendar. An event in a calendar both people see appears in both
   people's lists: take it in once, on one side; once its token is stamped
   it drops out of the other list too.
3. **Write by uid.** `put` a new ek-event div with a new id, `data-uid="<uid>"`,
   a title and a body. The ledger title follows the titles rule (short
   English); Apple's title is never touched. `data-start`, `data-end` and
   `data-calendar` are set from Apple by the put (`"filled"` shows what it
   changed), so they may be left out. Leave `data-alarms` and the place out:
   put copies Apple's into the div. The put refuses, writing nothing, when the uid names no
   Apple event (gone, or its uid changed: list again), several items (a
   series with changed occurrences, one invitation in two calendars), an
   event with an `ek:` token, a recurring series, an invitation (someone
   else organised it: an attendee's change to its notes does not stick on
   the server, so the token would vanish and the organiser's side would take
   it in again; the organiser's side takes it in), or an event outside the
   allowed calendars; when another div anywhere holds the uid, or two divs on
   stdin carry it; on a reminder; and when Apple cannot be asked. An entry
   already in a ledger is never re-bound to another uid.
   A household member cannot take an event from their own calendar into a
   shared home: a shared home syncs on the owner's side, which does not see
   the member's calendars (refused, saying so). Take it into one of the
   member's own homes with `data-here="<the shared home it is about>"`, or
   move the event to a calendar both people see (Family) first.
4. **Verify.** The verdict must be `ok: true` with `adopt` (`via: uid`): the
   loop put the token on top of the user's notes, kept their title, text,
   time, alarms and place, added the ledger's notes block, created nothing,
   and marked the div `data-adopted`. `push-skip-adopted` beside it (alarms
   or place differ from the div) is not expected any more: put copies
   Apple's alarms and place into the div.

Afterwards the entry behaves like any adopted event: Calendar's drags are
read back, push never moves it unless `data-takeover`, its title stays the
user's. Past events are not special: no alarm is changed and nothing is
deleted. If Apple later gives the event a new uid, the token finds it and the
reverse pass rewrites `data-uid`.

**A recurring series is not taken in by `data-uid`** (refused,
`intake-refused-recurring`): every occurrence shares the series' uid, and
writing the token into one occurrence would detach it from its series. It
is taken in as a series, next.

### Series

**One ledger entry is one Apple event, also for a repeated session.** A
recurring series made in Calendar is taken in as one **series entry** (the
rule) and then **split**: the Apple series is replaced by one single event
per occurrence, each bound to its own occurrence div, and the series itself
leaves Calendar. Until it is split, a series entry and its occurrence divs
are record-only (`data-sync="no"`): the loop never pushes them and the
Apple series stays as the user made it.

A series on a calendar both household members see (Family) is taken in and
split on the owner's side only: nothing in Apple marks a series as taken in, and the
member cannot read the owner's own ledgers, so the member's put refuses it.
Occurrences carry the series entry's `data-here`. A member's daily catch-up
leaves shared homes to the owner's side.

```html
<div class="ek-event" id="fit-yoga" data-series-uid="<Apple uid>" data-sync="no"
     data-recurrence="FREQ=WEEKLY;BYDAY=MO;UNTIL=20270301T075959Z"
     data-start="2026-11-02T18:00:00-08:00" data-end="2026-11-02T19:00:00-08:00"
     data-calendar="Life/Admin" data-split="2026-12-17">
  Yoga class
  <p>Weekly class at the studio; what the series is for.</p>
</div>

<div class="ek-event" id="fit-yoga-20261110" data-series="fit-yoga"
     data-occurrence="2026-11-09T18:00:00-08:00" data-uid="<single's uid>"
     data-adopted="2026-12-17"
     data-start="2026-11-10T19:00:00-08:00" data-end="2026-11-10T20:00:00-08:00"
     data-calendar="Life/Admin">
  Yoga class
</div>
```

- **The series entry** holds the series uid (`data-series-uid`), the rule
  (`data-recurrence`, RFC 5545 as `untracked` prints it, `UNTIL` / `COUNT`
  included), the first occurrence's start and end, and the calendar. Its
  id carries **no date** (`fit-yoga`): the occurrences' ids are built on it.
  It is a rule, not an event: it stays record-only, and same-day warnings
  and `audit` skip it. `data-split` says its Apple series was split.
- **An occurrence div** (`data-series` = the series entry's id) has the
  occurrence's real start and end as Apple has them: a moved occurrence
  sits at its moved time, and `data-occurrence` keeps the slot it was made
  for. A cancelled or deleted occurrence has no div. Id: `<series
  id>-YYYYMMDD` by the real start; a second occurrence on one day adds its
  time, `<series id>-YYYYMMDD-HHMM`. Title: the series entry's. What
  happened at it goes into its body with `append`. Before the split it is
  record-only; after it, it carries `data-uid` and `data-adopted` and syncs
  like any adopted event (Calendar's drags come back, its Apple title,
  alarms and place stay the user's, `data-deleted` removes its event).

**Taking a series in.** `untracked` lists it with `kind: recurring`. Choose
the home as for a single event, then `put` a new div with
`data-series-uid="<uid>"`, an id without a date, a short English title and
a body. Put asks Apple (the same route as the uid intake) and fills
`data-sync="no"`, `data-recurrence`, `data-start`, `data-end` and
`data-calendar` (`"filled"` shows them), then runs the catch-up for it: the
occurrences from the series' first date, or from two years back (the
`untracked` window) when it is older, up to yesterday. Then it **splits**
the series (below) at once: one entry, one event. A split refused (an
invitation, a rule `roll` cannot follow, a linked series not taken in yet)
prints `split: not-run` with the reason; the entry is written and stays
record-only until `split` is run by hand. Put refuses, writing
nothing: a uid that names a single event (take that in with `data-uid`) or
nothing; a series in a calendar not in `calendars`; a uid another entry
already holds (one series, one entry); an id ending in a date; a series
entry with `data-uid`, `data-series` or `data-sync` other than `no`; a
reminder; a series on a member's own calendar into a shared home (as for a
single event); and when Apple cannot be asked. Once an entry holds the uid,
`untracked` treats the series as tracked, on both sides of a household.

**The catch-up** writes, for every live series entry not yet split, the
occurrences before today that its ledger does not hold yet. It runs:

- **daily, by itself**, inside the scheduled reverse job (`sync_job`, every
  30 minutes) on each sync host: the first reverse run of the day runs it
  in-process (that job already holds the Calendar grant) and records the day
  in `<state_dir>/series-catchup.json`. A run that crashed or got no answer
  leaves the day open and the next reverse run tries again; nothing runs
  while a hand edit holds the lock. No job of its own;
- **by hand**: `ek_put.py catchup [<series id>...]`, on the sync host or over
  `ek_put_command`; it asks Apple through the push job like `untracked`;
- after the `put` that takes a series in.

It is idempotent: an occurrence is known by its series and its
`data-occurrence`, checked again under the ledger lock before each write,
so a second run, two runs at once, or a run after one that died halfway
write each occurrence once. Each ledger is written whole or not at all. It
also follows Apple where things changed: a series edited for all events
(new time, rule, calendar) updates the series entry (`series-updated`); a
written occurrence moved since moves its div (`occurrence-moved`). It
reports and never guesses:

| Line | Meaning |
|---|---|
| `catchup: series` | One series: `written`, `moved`, `ended` (its `UNTIL` has passed: nothing more will come) |
| `series-gone` | Apple has no series under the uid (deleted, or its uid changed). Nothing written. If `untracked` lists the same series under a new uid, `put` the entry again (same id) with that `data-series-uid`: allowed only while Apple has nothing under the old uid, and nothing is written twice. Otherwise retire it with `data-deleted` |
| `occurrence-gone` | A written occurrence Apple no longer has; the div stays. Set `data-deleted` if it did not happen |
| `catchup: end` | `written`, `needs_a_look`; exit 1 when anything above needs a look |

"This and future events" edited in Calendar splits the series: the old one
gets an `UNTIL` (its entry is updated and reads `ended`) and the rest becomes
a new series with a new uid, which `untracked` then lists; take it in as its
own series entry. To stop a series' catch-up, retire its entry with
`data-deleted`; the written occurrences stay. `set` refuses
`data-series-uid`, `data-series`, `data-occurrence`, `data-split`, and
`data-sync` on a series div; a re-`put` of one keeps them (an occurrence
bound by the split stays bound).

**Splitting a series.** `ek_put.py split <series id>`, on the side whose
Calendar holds the series (over `ek_put_command`; it reaches Apple through
the push job like `untracked`). One series per run, all or nothing:

1. It asks Apple for the occurrences from the series' first one (however
   old: removing the series removes all of it) to its end. Each gets a div: the occurrence div the
   catch-up wrote (same id) or a new one. An occurrence div marked
   `data-deleted` (it did not happen) gets no event (`skipped`); an
   occurrence div whose slot Apple no longer has is named
   (`no-occurrence`) and stays record-only.
2. Apple side: the series is backed up first (rule, title, notes, alarms,
   place, every occurrence) to
   `<state_dir>/archive/<YYYYMMDD>-series-split/<series id>.series.json`,
   the ledger beside it (`<series id>.calendar.html`). Then one single
   event per occurrence: a copy as the user made it (Apple title, notes,
   time and time zone, calendar, alarms, place, URL), the `ek:` token on
   top of the notes. A token already in Calendar (an earlier run died
   halfway) is reused, never made twice. A failed save removes what the
   run made.
3. The ledger: each div gets `data-uid` and `data-adopted` and stops being
   record-only. A ledger that cannot be written removes the single events
   again; the series stays.
4. The push confirms every div (`ok: true`). If it does not (or times
   out), the run stops (`split: stopped`): the series is kept, Calendar
   shows both. **Run the same `split` again**: divs already bound are
   checked and confirmed with the rest (`resumed`), nothing is made
   twice, and the series is removed. The entry gets `data-split` only
   once its series is gone; an entry that carries it while Apple still
   has the series (an older run) is finished the same way.
5. Apple side: only when every single is found once under its uid with its
   token, the whole series goes (from its first occurrence on, detached
   ones too), and the window is listed again.

**What a removal also takes.** Removing a series in iCloud removes more
than EventKit shows: every other series in its **recurrence set** (the
halves a "this and future" edit made: one removal took four series once)
and its **detached occurrences** (`/RID=` uids), also one adopted as an
entry of its own. Before anything is made, split reads both from a private
copy of Calendar's database (`CalendarItem.recurrence_set`,
`orig_item_id`; never opened in place) and:

- refuses a series whose set holds a series not named on the command line,
  naming each (its entry, or "no ledger entry: take it in first") and the
  command that splits them together: `ek_put.py split <id> <id> ...`. A
  set is split in one run: every single of every series is made and bound
  first, and one removal takes them all;
- keeps a detached occurrence adopted as an entry of its own (it carries
  that entry's token): it is backed up (`<series id>.kept.json`), made
  again after the removal with its title, notes, time, alarms and place,
  and its div's `data-uid` is pointed at the new event (`split: kept`);
- lets through a member of the set with no occurrence at all (its end lies
  before its own start: the leftover half of a "this and future" edit). It
  goes with the removal and loses nothing; `split: empty` names it and the
  backup records it (`also_removed_empty`);
- refuses everything when the database cannot be read (`cannot tell`).

A bound div mirrors its single's alarms and place (`data-alarms`,
`data-structuredLocation`, as intake writes them), so the push has nothing
to report on it. `ek_put.py split --mirror <series id>` writes those two
fields into the bound divs of a series split before they were mirrored
(ledger only; `mirror: end` counts `written`, `already`).

`ek_put.py split --check <series id>` is read-only: one `check: single`
line per event carrying an `ek:<series id>-` token (title, start, alarms,
place), then `check: end` with `singles`, `twice` and
`series_occurrences` (what Apple still has of the series).

The singles are built from plain values read before anything is saved (a
new place from the occurrence's title and coordinates, the calendar
fetched from the store) and committed in one transaction: a refused save
leaves nothing in Calendar. Copying the occurrence's own place object
failed on real EventKit (the occurrences of a series share one). A place
set before that batch commit did not survive it, so after the commit each
single gets its place (text, and coordinates when known) in a save of its
own, read back; a single still without its place undoes the run
(`made without their place`).

`ek_put.py split --restore <spec.json>` makes single events again from a
restore spec (plain values read from a Calendar backup: per item its
`div_id`, title, notes, start and end, time zone, calendar, place, alarms;
`adopted` items, and `series` with their `occurrences`) and binds each to
its div, which must exist once and be live (divs are never created). An
occurrence div stops being record-only and its series entry gets
`data-split`. A token already in Calendar is reused; an item with
`replace_uid` is made anew and the old item removed after. Output:
`restore: made` per item, `restore: end`.

`ek_put.py split --repair-place <series id>` gives the singles of a split
series that have no place the one the split's backup names for their
slot, place only (time, title, notes and alarms are not written; a single
with a place keeps it), then prints the `--check` read-back.
`repair: end` counts `set`, `had`, `missing`, `error`.

Output: `split: made` (`created`, `reused`, `skipped`, both backup paths),
then `split: done` with `series_left` (must be 0), `twice` and `absent`
(both must be empty). Refused, changing nothing: a series someone else
organised (an invitation, or one with attendees: a change would reach
other people), one in a shared home or on a calendar both people see on a
member's side, an entry retired or already split, occurrence divs in
another ledger, and a series without an end whose rule `roll` cannot
follow (below). To rebuild a series from its backup, make it again in
Calendar from the `.series.json`.

**A series without an end** (no `UNTIL` / `COUNT`: weekly plant watering, a
monthly medication, a yearly birthday) is split one year ahead, and then
**rolled**: `ek_put.py roll [<series id>...]`, run daily by itself in the
reverse job right after the catch-up, makes the rule's next slots after
the series' last occurrence div up to one year from today. Each is a copy
of the series' latest single (its Apple title, notes, alarms, place,
length) at the new time, bound to a new occurrence div, so editing the
latest single in Calendar changes the ones made after it. Past slots are
never filled in, and a slot the ledger holds is never made twice. The
series entry keeps the rule: change the rule by putting the entry again.
`roll` follows plain rules only: every N days; every N weeks, on some
weekdays; every N months on the start's day or on some days of the month
(a month without that day is skipped, as Calendar does); every N years.
Others (`BYSETPOS`, `2MO`, `BYMONTH`, ...) are named, and such a series is
not split. Output: `roll: series` (`made`, `through`), `roll: end`; the
daily run records `rolled` in `series-catchup.json`.

**Twice-written checks.** Occurrences of one series are never paired with
each other. An occurrence that was also written as a single event is named
as usual: `put` warns `same-day`, and `audit` lists `maybe-twice` for it,
also within one home. `audit` lists the last daily catch-up's problems as
`series-catchup`.

### Writers that cannot reach the sync host: the outbox

A machine that cannot run commands on the sync host (no ssh, asleep, a VM
whose Calendar account is broken) can still write, through the **outbox**:
a folder inside the cloud-synced root, named by `outbox` in `orbit.yaml`.
Every machine writes; only the sync host (the pusher) applies and pushes.

| Who | Does | Touches a ledger |
|---|---|---|
| Any other machine | `ek_put.py put/append/set/init/sync` checks the write (div syntax, ledger path, `set` attributes), then drops one request file in `<outbox>/pending/` and prints `"queued": <request id>` (exit 5) | Never |
| The sync host | `ek_put.py drain` applies every pending request oldest first through the same code a direct write uses, runs one push, files a receipt in `done/` (ok) or `failed/` (with the reason), and writes `status.json` | The only writer |

One request is one file, created by its writer and moved by the pusher only,
so the cloud never has two machines editing one file. Requests are named
`<time>_<host>_<random>.json`, which orders them across machines. A request
that arrives as an iCloud placeholder is downloaded and applied next round.
Receipts are moves of the request file, never deletions.

**A queued write is not done.** It is done when its receipt says so:

```sh
ek_put.py status <request id>   # pending (exit 5) · done, ok (0) · failed (1)
ek_put.py status                # pending count, oldest, pusher heartbeat, warnings
```

Every queued write also checks health and prints an `"outbox": "warning"`
line when the pusher has not drained for `outbox_stale_minutes`, or when
requests from this machine have sat in `pending/` that long: either the
pusher is down or this machine's own cloud sync is stuck (its requests never
leave it). Both mean "not delivered"; say so, do not report the write as done.

Checks that need the current ledgers (an id already used in another ledger,
an `append`/`set` target that does not exist) run at drain time, because the
writer's copies may be behind; such a request lands in `failed/` with the
reason. `get` on a writer reads its local copy and says it may be behind.

On the sync host, run `drain` from a launchd agent on a short interval.
Do not use `WatchPaths` or `QueueDirectories` for it: when the root is
`~/Documents` (or `~/Desktop`), macOS privacy protection keeps launchd from
watching folders there, so the agent never fires (seen 2026-12-06: a
`QueueDirectories` job ran only at load). A drain with nothing pending
returns at once, so a short interval costs little:

```xml
<key>ProgramArguments</key>
<array><string>/bin/zsh</string><string>-lc</string>
       <string>python3 <skill>/scripts/ek_put.py drain</string></array>
<key>StartInterval</key><integer>120</integer>
<key>RunAtLoad</key><true/>
```

The agent needs no Calendar or Reminders grant of its own when `push_job` is
set: the push runs in that job. Machines that can reach the sync host keep
using `ek_put_command` (ssh) and get their verdict at once; the outbox is for
the ones that cannot.

### The right home

`homes_vocab` names a YAML file both people of a household can share:

```yaml
homes:
  - path: 20_Areas/Pet_Dog            # relative to the owner's root
    about: the dog, vet, grooming, training
    claims: [Rex, 小狗]               # words that claim a title for this home
    calendar: Family                  # optional: for new events that name none
    list: Family                      # optional: the same for new reminders
```

`put` refuses to INSERT an entry whose title holds a claimed word into any
other home, and the message names the right ledger. Titles only (a dentist
entry may mention the dog in its body); Latin words match whole and ignore
case. An entry that does belong where it is carries `data-here="<reason>"`.
Updating an existing entry is never refused. Claims are for names that can
only mean one home, not for topics: choosing a home is still a judgement.

`ek_put.py homes` prints every active home and what it is for: read it
before choosing, instead of a list copied into a prompt. `ek_put.py audit`
lists live entries that sit in a home another one claims, and numbered
conflict copies of a ledger (`calendar 2.html`, which the loop never reads)
with the ids only the copy has; either makes it exit 1. As notes it lists
events in two homes that start within an hour and share a name, and homes
whose claims match none of their own titles: claim words people write in
titles, not folder names.

**An event both people attend is written once**, by whichever side meets it
first, on the calendar both can see. Before writing one, look at that
calendar for the day: if the event is there, update that entry or write
nothing. In one tree the same holds between homes: one visit, one home.

### A home shared with another person

With the household add-on a home can belong to one person's tree and be
linked into the other's. Its ledgers have one writer like any other, the
owner's sync host. The member changes nothing in how they write:

1. The member's `ek_put.py put/append/set/init/sync` sees that the path, or
   the entry with that id, is on `shared_mount`. It drops the request into
   `shared_outbox` and waits for the receipt (up to 240 s).
2. The owner's `ek_put.py drain` checks the request against `member_outboxes`
   (homes granted `rw` and nothing else; links are never followed out of a
   home), applies it, pushes, files the receipt.
3. The member's command prints the same verdict lines and exits 0, 1 (refused)
   or 3 (written, push failed). Exit 5 means no receipt yet: not done, and do
   not send it again; ask `status <request id>`.

The owner's loop must poll the folder every few seconds for this to feel
direct; `status` on the sync host reports a stalled member outbox.

## 8. How sync runs

`ek_sync.py` modes:

| Mode | Direction | Trigger |
|---|---|---|
| `--reverse-only` | Apple to ledger: completions, changed reminder due dates, dragged event times | Periodic job, every 30 min and at login |
| `--push` | Ledger to Apple: create, update, complete, delete; the ledger wins on the event fields and on a reminder's due date only for ids written since the last push, other events' drags and reminders' new due dates are read back | On demand only: started by `ek_put.py` after each write |
| (none) | Reverse, then push | Manual full run |
| `--lock` / `--unlock` | Hold reverse runs during a hand edit | By hand |

A `--push` run that finds a waiting `untracked` (or `catchup`, `split`)
question answers it and pushes nothing (`run: ok, mode: list`). The first
`--reverse-only` run of each day also runs the series catch-up and `roll`
(section 7, "Series").

The reverse half must be periodic: a tick or a new due date on the phone, or
a drag in Calendar, has no agent behind it. The push half is kicked by whoever wrote, so it never
waits for a timer. The periodic half is a launchd job (`scripts/setup.py`
prints or installs it). By default `ek_put.py` runs the push as a child
process; if `push_job` is set (needed when the writer has no Calendar /
Reminders grant, e.g. over ssh), it starts that launchd job with
`launchctl kickstart` instead. A run lock in `state_dir` keeps a push and a
periodic run from overlapping. Orphan reporting and dedupe run
with the push.

Every run writes JSON lines to `<state_dir>/ek-sync.log` (`ts`, `host`,
`trigger`, `mode`; one run is the span from `run: start` to `run: ok` or
`run: crash`). One unreadable ledger is reported (`unreadable`) and skipped;
it does not stop the run.

The first run on a machine shows Calendar and Reminders permission prompts.
Never make the first run unattended: an unanswered prompt hangs the job.

## 9. Verdicts

`ek_put.py` prints JSON lines: the write (`put` / `append` / `set`), then
`sync: start` (or `sync: kickstart` with `push_job`), then one line per id, then the run summary.

| Line | Meaning |
|---|---|
| `sync: verdict, ok: true` | The push run handled this id; `actions` lists what it did (`create`, `update`, `update-title`, `update-notes`, `forward-completed`, `delete`, ...) and `uid`; for a reminder also its `state`, the `list` the ledger named and a move between lists (`moved`) |
| `sync: verdict, ok: false` | The run touched this id and an action failed; `err` says why |
| `sync: no-op, ok: true` | The run had nothing to do for the id (completed reminder, already-ticked item, month-level or record-only entry) |
| `sync: unverified, ok: false` | The run could not read some ledgers, so silence about this id proves nothing |
| `sync: timeout` | No push run finished in time (default 180 s) |
| final `sync: ok` | Run summary with `rejected`, `deleted`, `orphans`; all three should be 0 |

Exit codes: `0` ok; `1` rejected or not found (bad div, wrong ledger, id
collision); `2` not running on the sync host; `3` sync failed or timed out;
`4` written but the push job could not be started (run `ek_put.py sync <id>`).

**An entry is done only when its verdict is `ok: true`.** Written to disk is
not synced; never report "reminder created" on a write alone. After a good
verdict, tell the user in plain words what Apple now shows ("due Sep 15
23:59, alarm at due time, list Deadlines"; "no date, list Next Actions"). On a remote sync host, an EventKit
read over ssh sees an empty store even when access is granted; the log
verdict is the authoritative read-back there.

Loop actions worth knowing when a verdict is not clean:

| Action | Meaning |
|---|---|
| `wrong-ledger` | Div in the wrong ledger; not synced |
| `duplicate-id` | Same id in two ledgers; neither synced |
| `reverse-update` | Apple's start/end/calendar written back into the div; with `kind: reminder`, the due date and its alarm. `ok: false` on a reminder: the div could not be written, and the due date in Reminders was left as it is |
| `reverse-hold` | Not written back: the id was written through `ek_put` and its push decides |
| `push-state` | `fallback`: no usable push state, the ledger won on every event and reminder; `settled`: ids sent and cleared |
| `reverse-missing` | Event gone from Apple; not recreated, div untouched. `audit` lists the ids of the last finished reverse run as a `gone-from-calendar` note |
| `reminder-missing` | Reminder with a stored uid gone from Apple; not recreated |
| `list-created` | A state's Reminders list did not exist and was made for this reminder |
| `reverse-conflict` | Id matches several Apple events; nothing written, a human must choose |
| `push-update` | Push mode: ledger values overrode Apple (`changed` lists them) |
| `push-skip-adopted` | Push mode: adopted event left as the user made it |
| `adopt` with `via: uid` | A hand-made event taken in by its uid: token stamped over the user's notes, `data-adopted` written |
| `intake-refused-recurring` | A div's uid names a recurring series; nothing written |
| `intake-conflict` | A div's uid names an event that carries another entry's token; nothing written. `audit` names the ids of the last push. One event taken in twice (e.g. by both sides of a household): keep one entry, retire the other with `data-deleted` (the event stays: an item whose token points at another machine's ledger is never deleted) |
| `token-missing` | An adopted event's token was gone again (the server did not keep it, e.g. an invitation, or it was cut); stamped again. `audit` names the ids of the last push |
| `orphan` | Apple item with a token no ledger claims; reported only |
| `unreadable` | A ledger could not be read this run |
