# Orbit

**A file system for people and agents, working from the same folders.**

https://github.com/user-attachments/assets/a0f8334e-f7f0-4897-a003-303e0b247dcc

For forty years, our folders had one reader: us. We remembered what was
where. Now there is a second reader. An AI agent can file, search and write
for you, but every time it starts, it knows only what is written down. Orbit
is a way of keeping files that both of you can read.

## Five folders, one question each

![Vault: is it a fact? Projects: does it end? Areas: does it go on? Resources: did someone else make it? Archives: is it over?](docs/img/five-folders.png)

New files arrive in `~/Downloads`. A person or an agent asks the questions
in order, and the file goes where the first yes points.

## Every project looks the same inside

```
2026_Research_SeaIce/
├── README.md          for people: what this is, and when it is done
├── CLAUDE.md          for agents: how to work here
├── notes/             dated records, never edited later
└── admin/
    ├── calendar.html  what happened, and what was decided
    ├── reminder.html  what is due
    └── people.html    who is involved
```

`admin/` is the project's memory. An agent that has never seen the project
opens it and carries on where the last one stopped. It is also connected to
your phone: a deadline in `reminder.html` shows up in Apple Reminders, and
when you tick it off there, the page is marked done.

![The three admin pages: calendar, reminder and people](docs/img/admin.png)

## Working with other people: link, don't copy

![Your project links to a shared paper and a shared code repository; notes, admin and the contract stay with you](docs/img/links.png)

The paper and the code live in their own shared repositories, and your
project holds symbolic links to them. Your colleagues get the paper and the
code. Your notes, deadlines and contracts stay with you.

The Vault works the same way: when three projects need one document, there
is one file and three links.

## Five rules

1. **One source of truth.** Every fact lives in one place. Everything else links to it.
2. **Facts don't change.** A correction is a new file, with its own date.
3. **Sort by what happens to a file next**, not by what it is about.
4. **Never delete.** Move it to the Trash, or the archive.
5. **When unsure, ask.** The agent leaves the file where it is, and asks you.

## Use it

The files are plain files and folders, so any agent can read them. The
automation (filing, logging, the phone sync) runs today as a skill for
Claude Code; the phone sync needs macOS.

```bash
git clone https://github.com/TINKPA/orbit.git ~/src/orbit
python3 ~/src/orbit/orbit/scripts/setup.py --dry-run    # preview, changes nothing
```

Then follow [Install](orbit/README.md#install). After that you just ask:

- "Process my inbox."
- "Start a project for the move."
- "What's due today?"
- "This one is finished. Archive it."

A small made-up example to look around in: [`orbit/examples/tree/`](orbit/examples/tree/).

## This repository

| Path | What |
|---|---|
| [`orbit/`](orbit/) | The skill: `SKILL.md`, `references/`, `scripts/` (with tests), `addons/`, `examples/` |
| [`orbit/references/structure.md`](orbit/references/structure.md) | The full rules for the five folders |
| [`orbit/addons/`](orbit/addons/) | Optional extras, all off by default |
| `docs/img/` | Pictures on this page, stills from the film |

## License

MIT. See [`LICENSE`](LICENSE). All names, places and dates in the examples
and tests are invented.
