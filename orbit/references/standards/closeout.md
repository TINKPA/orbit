# Closeout (3R)

A finished project is not archived by moving the folder. It is first mined
for what outlives it. The same steps apply when an area is retired.
Goal: the future reader (usually you) reloads the context in minutes.

## 1. Refine

- **Strip reusable assets.** Scripts, templates, Makefiles, checklists that
  the next project could use: copy out, remove project-specific data,
  generalise, put in `30_Resources/` (e.g. `Code_Snippets/`, `Templates/`).
- **Crystallise facts.** Separate process (drafts, v1, v2, final_rev3) from
  outcome (the signed contract, the published PDF, the court order).
  Outcomes go to `00_Vault/` under the Vault naming rules; the project keeps
  a symlink. Process stays with the project into `99_Archives/`.

## 2. Reduce

- **Remove noise.** Build logs, temp files, intermediate outputs.
- **Drop what can be regenerated.** `node_modules`, virtualenvs, public
  datasets. Keep the recipe instead: `requirements.txt`, lockfiles,
  download scripts.
- **Convert to long-lived formats.** Keep editable sources, and add an open
  copy for reading and reuse:

| Source | Add |
|--------|-----|
| `.docx`, `.pages`, slides | PDF (PDF/A where possible) |
| `.xlsx`, app databases | CSV or JSON |
| Notes in an app | Markdown |

Everything removed goes to `~/.Trash/`, never `rm`.

## 3. Record

Write a context capsule, a note to whoever opens it in five years:

1. **Final state** — done, abandoned, won, lost; and why.
2. **Entry points** — where the key files are (`data/final.csv`,
   `src/plot.py`).
3. **Open threads** — ideas not pursued, future work.
4. **Environment** — what it takes to run again (tools, versions, services).

Then close every open reminder in `admin/reminder.html` through the ledger
command (`references/ek.md`): `data-completed=YYYY-MM-DD` if it was done,
`data-deleted=YYYY-MM-DD` if it no longer applies; never delete a div.
Where the capsule goes, the move and the workspace repos:
`references/units.md`, `archive`.
