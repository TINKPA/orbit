# Meeting records

A recorded meeting keeps two files, side by side under one name.

| | Recording | Reading text |
|---|---|---|
| Is | The original: audio or video as recorded, original bytes, never edited | The proofread transcript, tidied by topic and made to be read |
| Answers | What exactly was said, and how? | What was said, what was decided, what is open? |
| File | `meetings/YYYY-MM-DD_HHMM_<topic>.<ext>` | `meetings/YYYY-MM-DD_HHMM_<topic>.md` |

There is no third file. Minutes, a summary or a separate notes file would
each be a subset of the reading text kept somewhere else, and that is a
second copy. The reading text opens with its own abstract, as a paper does:
one paragraph that is part of the text and changes with it. The
headings of the reading text, read top to bottom, are the minutes. To-dos
live in the ledger. The calendar event holds the title and a path.

## 1. Where the two files go

- The unit the meeting belongs to (`references/log.md`, step 1), in its
  `meetings/` folder. The first meeting adds `meetings/` to the unit's
  `## Layout`.
- A recurring series (a weekly sync, a 1:1) gets one folder for the series,
  `meetings/<series>/` in kebab-case, never one folder per meeting. A one-off
  meeting sits directly in `meetings/`.
- A meeting about the matters of two or more units goes to the Vault
  (`references/vault.md`, "Recorded meetings"), linked from each unit.
- Date and `HHMM` are the local start of the recording, taken from its
  metadata, not from the file name the app gave it.
- A meeting tool that gives only its text export and no recording: that
  export is the original and takes the recording's place.
- A meeting with no recording has no files. It is logged as narrative in its
  event (`references/log.md`).

## 2. Order of work

1. **File the recording** as its original bytes, checksum verified
   (`addons/apple-sources/README.md` for Voice Memos). A converted copy is a
   derivative beside it, never a replacement.
2. **Speech to text.** The raw draft is working material and sits beside the
   recording until step 5.
3. **Write the reading text** from the draft (section 3). First read the
   unit's `CLAUDE.md`, the last two reading texts of the same series, and
   any material presented, and normalise terms to the unit's existing
   spelling. Batch uncertain names, terms and numbers into one question to
   the user; never guess.
4. **Check for what was left out** (section 4).
5. **Stop.** Show the user the reading text and the result of the check.
   After the user confirms: the raw draft goes to the Trash, the to-dos go
   into the ledger and the path goes into the event (section 5).

Once confirmed, the agent edits the reading text only to fix a proofreading
error.

## 3. The reading text

```markdown
# <Meeting title>

- When: 2026-11-04 14:00–15:10
- Attendees: <names>
- Recording: 2026-11-04_1400_benchmark-scope.m4a
- Terms normalised: <heard> → <written>; …

## Abstract

One paragraph: why the meeting was held, what was presented or asked, what
was decided, where people disagreed, what is still open, who does what next.

## Benchmark scope cut from 5 environments to 3; multi-agent part dropped

[00:04:10] <Who> proposed …, because …. <Who> objected: …
[Decision] Scope is 3 environments. [00:14:32]
[To-do] <Who> delivers baseline results by Friday. [00:27:10]

## Metric still open: success rate or step efficiency; revisit Wednesday

…

## My notes
```

The abstract:

- One paragraph of prose under `## Abstract` (in the text's own language; a
  Chinese text uses `## 摘要`), right after the header lines. No list, no
  timestamps, about 150 to 250 words (a Chinese text: 400 to 700 characters).
- It is the way in, not a record: a reader who stops after it knows what the
  meeting was for and how it came out, and whether to read on.
- Written last, from the finished text. Every statement in it is in the body
  below, with the same names and numbers; it decides nothing and adds nothing.
- When the body is corrected, the abstract is corrected with it.

What is kept and what is dropped:

- Dropped: greetings, filler words, false starts, one person repeating the
  same point, speech-to-text noise. Nothing else.
- Kept: every fact, number, name, date, example, reason and objection, and
  each person's position, including what was said in passing. A remark that
  fits no topic goes in a last section before the notes; it is not cut.
- Free to fix without marking: mis-heard words, names and terms,
  punctuation and paragraphs, speaker attribution, spoken into written
  style.
- Anything inaudible or uncertain: mark `[?raw: …]` holding the raw draft's
  text. Do not guess.

How it is arranged:

- By topic, not by time. A topic raised three times is one section; each
  passage keeps the timestamp where it starts in the recording.
- **Each heading states the conclusion**, not the subject, with names and
  numbers in full. A topic left open says what is open and what blocks it.

  | Fails | Passes |
  |---|---|
  | Benchmark scope | Benchmark scope cut from 5 environments to 3; multi-agent part dropped |
  | Division of work | Baseline results due Friday; A contacts the data provider |
  | Evaluation metric | Metric still open: success rate or step efficiency; revisit Wednesday |

- Attribute every view to a person; "someone said" fails.
- Write names and numbers in full; no "that option", "the earlier number".
- Mark a decision and a to-do inline, at the sentence where it was made:
  `[Decision]`, `[To-do]` with who, what and by when as said. The markers
  are written in the text's own language (a Chinese text uses `【决定】` and
  `【待办】`) and spelled the same way in every meeting of the unit. There
  are no collected lists of decisions or to-dos anywhere in the file; the
  abstract names them in its prose and is not such a list.
- Add nothing: no inferences, no judgements, no "sensible next steps" that
  nobody said.
- Exception, post-meeting fact check: a checkable fact stated wrongly in the
  meeting is written corrected, with a note giving what was said and the
  source checked.

**`## My notes` belongs to the owner.** It is the last section, in the same
file, and holds the owner's own insights from reading. The agent creates the
empty heading and never writes, edits or tidies anything under it.

Pass: someone who missed the meeting reads only the abstract and knows what
it was about and how it ended; reads only the headings and knows what
was decided and what is open; someone who reads the whole text has missed
nothing that was said.

## 4. Checking for what was left out

A second pass, before the raw draft is trashed. Walk the draft from start to
end against the finished reading text, not from memory of writing it. For
every fact, number, name, date, example, reason, objection and position in
the draft, find it in the reading text.

- Missing: put it in, under its topic.
- Dropped on purpose: it must be one of the kinds section 3 lets go.

Report to the user what was put back and anything still uncertain. A detail
that exists only in the recording after the draft is gone is a failure of
this step.

## 5. Ledger

- **To-dos.** Each `[To-do]` the owner took becomes an `ek-reminder`
  (`references/log.md`, section 4); its body names the reading text by its
  path relative to the root. A to-do someone else took, or one with no date
  said, is asked about at the stop in step 5: follow it or not, and due
  when. The
  ledger is the only home of a to-do: the reading text carries no checkbox,
  no status and no to-do list, and a to-do is ticked off in the ledger.
- **The calendar event.** The meeting's `ek-event` gets one `<p>`: the
  reading text's path relative to the root (`EK append <id>`; with no event
  yet, a timed event from the recording's start and end). Nothing from the
  meeting's content is written there: no summary, no decisions, no to-dos.

  ```html
  <p>10_Projects/2026_Research_ExamplePaper/meetings/2026-11-04_1400_benchmark-scope.md</p>
  ```
