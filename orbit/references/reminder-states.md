# Reminder states: where a to-do stands

A reminder says where it stands with `data-state`. The state decides which
Reminders list shows it and whether it carries a date and an alarm. The
topic of a reminder is its unit's business, never a list's: lists sort by
state only, so the set below stays the same however many units come and go.

Ledger format, commands and sync are in `references/ek.md`. This file holds
the list of states, how to choose one, and how to give states to reminders
written before there were any.

## 1. The states (closed list)

| State | Holds | Does not hold (goes to) | Date | Alarm | Comes up |
|---|---|---|---|---|---|
| `deadline` | Something with a last day set from outside, with a cost when missed, that can be worked on now | A day the owner picked (`scheduled`); something with a start and an end (an event) | Required: the real last moment. Changed only when the fact changes | One, at the due moment | Rings |
| `scheduled` | Something that cannot be done before a day, or that the owner decided to look at on that day | Doable any time with no cost for being late (`next`) | Required: that day. The owner may move it freely | One, at the due moment | Rings |
| `next` | Decided, doable now, no real day | Someone else's move (`waiting`); not decided yet (`someday`) | None | None | Read when choosing what to do |
| `waiting` | The next move is someone else's: a reply, a delivery, an approval | Anything the owner can act on now | Optional: the day to ask again | None | Read in a review |
| `someday` | An idea with no commitment yet | Anything committed; collections such as reading lists (`30_Resources`) | None | None | Read in a review |

The five words are fixed. `reminder_states` in `orbit.yaml` names the
Reminders list of each (`references/config.md`); the names are the owner's.

## 2. Principles

They outrank any particular list: when something does not fit, correct the
principle or the list first, never add a special case.

1. **Something with a start and an end is an event, not a reminder.**
   Something with nothing to do is a record, not a reminder.
2. **First who must see it, then whose move it is.** A reminder of a home
   other people share goes to that home's shared list (`data-list`), in
   every state. Everything else is sorted by state.
3. **A list means a state.** No list per project, topic, tool or place; no
   level below a list; no list that takes whatever fits nowhere.
4. **A name must still be right in thirty years.** Name the state itself,
   never a person, a tool or a span of time.
5. **One reminder, one list, decided by one field in the ledger.** The
   Reminders app is where it is read and ticked, not a second place where
   its state is kept.
6. **Split only when the rhythm or the rules differ:** how often it is
   read, who sets the date, whether it rings. Many entries are not a reason.
7. **A date is a real day; an alarm is for a moment that costs something
   when missed.** Never make a date up because something was said without
   one.

## 3. Choosing the state

Ask in order and stop at the first yes:

1. Does it have a start and an end? → an `ek-event`, not a reminder.
2. Has nobody decided to do it yet? → `someday`.
3. Is the next move someone else's? → `waiting`. A date, if any, is the
   day to ask again.
4. Can it only be done on or after a certain day, or did the owner pick a
   day for it? → `scheduled`.
5. Did someone else set a last day, with a cost for missing it? →
   `deadline`.
6. None of these → `next`, with no date.
7. Nothing fits → **ask the owner.** Two or three things that do not fit
   are the sign that the list needs a change; one is not.

Whether other people must see it is not a state. It is answered by the
home: a home with `list:` in `homes_vocab` puts its reminders on that
shared list, whatever their state.

## 4. Changing state

The state changes when the facts do, through the ledger writer (`EK` is
`ek_put.py` or `ek_put_command`):

```sh
# asked, now their move
EK set <id> data-state=waiting data-alarms='[]'
# and no longer tied to a day
EK set <id> data-state=waiting data-due=null data-alarms='[]'
# the reply came: mine again, no day
EK set <id> data-state=next data-due=null
# it now has a real last day
EK set <id> data-state=deadline \
   data-due='{"year":2027,"month":3,"day":1,"hour":23,"minute":59}' \
   data-alarms='[{"absoluteDate":"2027-03-01T23:59:00-08:00"}]'
```

`EK append <id>` a line on why. The writer refuses a state whose date or
alarm does not fit the table in section 1, and says what is missing; the
next push moves the reminder to its new list.

From the Reminders app two things come back (`references/ek.md`, section
5): the tick and the date. The date brings the state with it. A date given
there to a `next` or `someday` reminder makes it `scheduled`; a date taken
off a `deadline` or `scheduled` one makes it `next`; a `waiting` reminder
takes or loses its date and stays `waiting`. A reminder dragged to another
state's list in the app is not read back: the next push puts it back where
its state says.

## 5. Who may change what

| Content | Lives in | Changed by |
|---|---|---|
| The states, the principles, the questions | this file | the owner's decision |
| The list name of each state | `reminder_states` in `orbit.yaml` | the owner |
| One reminder's state and date | its unit's `admin/reminder.html`, through `ek_put.py` | an agent, reporting it; the owner ticks on the phone |
| Groups of lists, smart lists, sections, flags, order | the Reminders app only | the owner by hand; Orbit neither reads nor writes them |

## 6. Giving states to reminders written before

For a tree whose reminders were written without `data-state`. Run it on the
sync host. Nothing in Reminders changes before step 6; steps 1 to 5 can be
repeated freely.

1. **Update the skill** to the version that has this file, on every machine
   that writes ledgers (the sync host first). Run the tests once:
   `python3 -m pytest <skill>/scripts/tests -q`.
2. **Look at the lists that exist.** In the Reminders app, note every list
   and how many open reminders it has. Three kinds need the owner before
   anything else happens; stop and ask, do not decide:
   - A list that already has the name a state will get: the loop will use
     it (the first of that name). Anything the owner put there by hand
     stays, and the loop never touches a reminder it did not make.
   - A list with a similar name in another wording or language (an older
     waiting or someday list): rename it to the configured name so the
     loop uses it, keep it beside the new one, or delete it if it is
     empty. The loop never renames or deletes a list.
   - The old default list (`reminder_list`): after step 6 it holds no
     reminder that has a state. It can stay as the list of reminders
     without one, or go. To let it go, first point `reminder_list` at one
     of the state lists in `orbit.yaml`: `reminder_list` is made again by
     the next push when it is missing.
3. **Name the lists.** Add `reminder_states` to `orbit.yaml` on the sync
   host with the names the owner confirmed (`references/config.md`). From
   this moment a new reminder must say its state; reminders already in a
   ledger keep working as they are. Check with
   `python3 <skill>/scripts/orbit_config.py` that `reminder_states` and
   `allowed_reminder_lists` read as meant. A state list that does not
   exist yet is made by the loop when the first reminder needs it.
4. **Plan (read-only).**
   `python3 <skill>/scripts/ek_states.py plan > plan.jsonl`. One line per
   open reminder without a state: `id`, `home`, `title`, `due`, `alarm`,
   `list_now`, a first guess `state` with `why` and `sure`, `list_then`,
   and the start of the body. The guess is mechanical; the state is a
   judgement. Go through every line with section 3, reading the ledger
   (`ek_list.py show <id>`) where the title is not enough, and correct
   `state` in the file:
   - A reminder that got a date only because one had to be written (under
     the old rule an ask with no day was given the next day at 09:00) is
     `next`, not `scheduled`.
   - A "check whether…" on someone else's action is `waiting`. Its date
     stays as the day to ask again; put `"due": null` in the line to drop
     it.
   - A line you cannot decide: set `"state": ""`. It is skipped and stays
     as it is.
5. **Dry run, then show the owner.**
   `python3 <skill>/scripts/ek_states.py apply plan.jsonl --dry-run`
   prints, per reminder, the exact `set` it would run, the list it would
   land on, and whether its date or alarm would be dropped; it writes
   nothing. Show the owner the whole table (title, state, list, date kept
   or dropped), grouped by state, with the undecided ones listed apart.
   Wait for a yes. A changed mind is a changed line in the file and a new
   dry run.
6. **Apply a few, look, then the rest.** Put three or four lines of
   different states into a file of their own and run
   `python3 <skill>/scripts/ek_states.py apply first.jsonl`. It writes each
   state through `ek_put.py set … --no-sync` and then pushes once. For each
   id the verdict must be `ok: true` with `list`, `state` and `moved`;
   `list-created` names a list the loop made. Have the owner look at the
   phone: each reminder in its list, dated ones with their date and alarm,
   the others with neither. Then apply the full file; lines already done
   answer `already`.
7. **What the first push does.** A reminder that changes list is removed
   and made again in the new one (EventKit cannot move a saved reminder
   between lists), so its `data-uid` changes; the ledger is updated by the
   loop. A reminder with `data-list` (a shared list) stays where it is and
   only loses what its state does not carry. If a push stops halfway, run
   `ek_put.py sync <id>…` for the ids without a verdict: a reminder
   removed but not yet made again is made by the next push.
8. **Afterwards.** `ek_states.py plan` should list only the undecided
   ones. `ek_list.py state waiting` (or any state) reads one state across
   all homes. Report to the owner: how many went to each list, which were
   left without a state and why, and which of the lists from step 2 still
   wait for a decision.
