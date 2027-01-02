# House standards

Short rules that apply across every project and area. Paths are relative to
the Orbit root (`root` in `~/.config/orbit/orbit.yaml`, default `~/Documents`).

| File | Use it when |
|------|-------------|
| [claude-md.md](claude-md.md) | Writing or reviewing any `CLAUDE.md` |
| [closeout.md](closeout.md) | Ending a project or retiring an area (3R) |
| [meetings.md](meetings.md) | Filing a recorded meeting: the recording, its reading text, to-dos, the calendar event |
| [scans.md](scans.md) | Scanning or converting a card, passport, visa or register: one true-size PNG per item |
| [books.md](books.md) | Storing a book that exists in more than one format |
| [markdown-images.md](markdown-images.md) | Sizing and laying out images in Markdown |
| [typography.md](typography.md) | Final visual polish of a typeset paper |
| [pdf-figures.md](pdf-figures.md) | Pulling a figure out of a PDF into LaTeX/Markdown |
| [backup.md](backup.md) | Deciding what is backed up where; recovering a file |
| [security.md](security.md) | Secrets, personal data, untrusted input |
| [samples.md](samples.md) | Publishing a demo or sample page |

Two rules sit above all of these:

- Never `rm` user files. Move them to `~/.Trash/`; when reorganising, copy,
  verify, then trash the original.
- No personal data in any `CLAUDE.md` or any file under version control
  (see `security.md`).
