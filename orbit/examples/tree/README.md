# Example tree

A synthetic Orbit root (all names and data are made up) showing one of
each kind of home plus a Vault file:

| Path | What it shows |
|---|---|
| `00_Vault/02_Assets/Vehicle/` | one Vault file with a VNS name |
| `10_Projects/2026_Research_ExamplePaper/` | an active project: all three ledgers, a note, a symlink into the Vault |
| `20_Areas/Finance_Planning/` | an area: same shell, no end date, a recurring review reminder, no `people.html` (solo) |
| `99_Archives/2025_Course_EX101/` | an archived project with its closeout record |

Ledger divs carry no `data-uid`: the sync loop writes that on first push.
