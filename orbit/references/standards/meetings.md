# Meeting records

Every meeting produces up to three layers. Each is generated from the one
before it and adds nothing the previous layer lacks.

| | Transcript | Minutes | Calendar entry |
|---|---|---|---|
| Layer | Evidence | Structure | State |
| Answers | What exactly was said? | What was discussed, and why was it decided? | What changed because of the meeting? |
| Ordered by | Time | Topic | Slot (decision / commitment / open) |
| Length | Full | 2–3 minute read | 1 sentence, or 3–4 (+ optional context) + a path |
| File | `notes/YYYY-MM-DD_meeting_<topic>-transcript.md` | `notes/YYYY-MM-DD_meeting_<topic>-minutes.md` | The meeting's event body in `admin/calendar.html` |

Order of work: transcript → user review → minutes → user review → calendar
entry. Stop after each step. Batch uncertain names, terms and numbers into
one question to the user; never guess.

## 1. Transcript (evidence)

Contains: date, start and end time, attendees; speaker for every turn;
a timestamp at least at every speaker change; the text. Header: source file
name, a term-normalisation table, and a list of passages kept verbatim.

- Before correcting, read the unit's `CLAUDE.md`, the last two meetings'
  transcripts or minutes, and any material presented; normalise terms to the
  unit's existing spelling.
- Free to fix without marking: mis-heard words, names and terms,
  punctuation and paragraphs, speaker attribution, filler words, spoken into
  written style, false starts and repeats.
- Anything inaudible or uncertain: mark `[?raw: …]` holding the original ASR
  text. Do not guess.
- After correction, the raw text (ASR output, the meeting tool's export) goes
  to the Trash; the transcript is the only text kept as evidence. A
  recording of the meeting is not raw text: its original stays in the
  unit's `recordings/`, and the transcript's header names that file, never
  a path inside an app.
- Once reviewed, edit only to fix correction errors.

Pass: every sentence in the minutes can be traced here (except post-meeting
fact checks).

## 2. Minutes (structure)

```markdown
## Why this meeting
One or two sentences.

## Topic 1: <named as a question>
- Problem:
- Discussion: positions and arguments, with names
- Rejected options: what, and why
- Outcome: decided / not decided and what blocks it

## Decisions
1. X set to Y. [00:14:32]

## Commitments
- Who / what / by when. [00:27:10]

## Open
- What is undecided / what blocks it / who drives it. [00:41:05]
```

- Group by topic, not time; merge a topic raised three times.
- Name topics as questions ("How many benchmark environments?"), not
  subjects ("Benchmark discussion").
- Attribute views to people; "someone said" fails.
- Every item in the three lists carries a timestamp into the transcript.
- Write names and numbers in full; no "that option", "the earlier number".
- No inferences or "sensible next steps" that nobody said.
- Exception, post-meeting fact check: a checkable fact stated wrongly in the
  meeting is written corrected, with a note giving what was said and the
  source checked.
- Leave out greetings, digressions, repetition, sentence-by-sentence replay.

Pass: someone who missed the meeting knows what was decided and why.

## 3. Calendar entry (state)

Written into the meeting's event in `admin/calendar.html` (`references/ek.md`); the ek bridge
copies it to the calendar event's notes. Only the delta: what exists after
the meeting that did not before.

Slots, one sentence each (decisions may take two):

0. **Context** (optional): the state the decision was made in. Only when the
   decision is unreadable without it.
1. **Decision**: what was settled.
2. **Commitment**: who owes what, by when.
3. **Open**: what is still undecided.

One-sentence version: the single most important decision. After the slots,
a new paragraph with the minutes path.

- Results, not topics. Banned: "discussed X", "aligned on X". Write
  "X set to Y".
- Self-contained three months later: full names and numbers.
- No judgements ("productive meeting").
- Do not repeat time, attendees or title; the event already has them.
- Every sentence comes from the minutes' lists (context from "Why" or a
  topic outcome).
- Declarative, past tense.
- Commitments do not become separate reminders, even with a date.

Special cases: no decision → "No decision; blocked on X". Information-only
meeting → the new fact learned. A reversal → state both ("environments cut
from 5 to 3").

| Fails | Passes |
|---|---|
| Discussed benchmark scope and next steps. | Benchmark scope set to 3 environments; multi-agent part dropped. |
| Split up the work. | I deliver baseline results by Friday; A contacts the data provider. |
| Evaluation needs more thought. | Success rate vs. step efficiency as the metric is undecided; revisit Wednesday. |

Pass: three months later these sentences alone say what was decided and what
you still owe.

## Between layers

- Traceable: calendar sentence → minutes list item → transcript timestamp.
- Fix at the source: find the layer where the error entered, fix it there,
  regenerate downstream.
- Calendar from minutes is extraction from the three lists, not a shorter
  summary.
