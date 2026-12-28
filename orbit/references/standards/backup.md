# Backup and restore

Data that exists in fewer than two places does not exist.

## Topology

| Layer | What | Covers |
|-------|------|--------|
| Cloud sync (e.g. iCloud Drive) | The Orbit root | Unit shells, Vault, Areas, Resources, Archives; continuous |
| Git remote | Each workspace repo in the code directory | Code, papers, experiments; per push |
| Machine backup (e.g. Time Machine) | Whole machine | Point-in-time versions, deleted files |

- The Orbit root is not a git repository (too many binaries); git is for the
  workspace repos the shells symlink to.
- Anything outside both the root and a pushed repo (password-manager data,
  `~/.config`, local databases) needs its own backup. List it and say how.
- An encrypted store's master key is backed up separately from its
  ciphertext, including one offline copy that depends on no computer.
  Losing the key loses everything the ciphertext protects.
- The `admin/` ledgers are the durable record of calendar and reminders;
  Apple Calendar and Reminders are a synced view and are not backed up on
  their own.

- **A backup is not a home.** It exists to restore from: nothing links to
  it, and a file that is only there is not filed.
- Live collections whose home is an app (a photo library, notes) are outside
  the root. Each needs a named backup: an app's cloud sync alone repeats a
  deletion everywhere.

## Priority

| P | Domain | Why |
|---|--------|-----|
| 0 | `00_Vault` | Irreplaceable facts |
| 1 | `10_Projects` | Active work with deadlines |
| 2 | `20_Areas` | Living systems and their ledgers |
| 3 | `30_Resources` | External, mostly re-obtainable |
| 4 | `99_Archives` | Frozen |

## Recovery

| Situation | Steps |
|-----------|-------|
| Deleted by mistake | `~/.Trash/` → machine backup at an earlier date → cloud provider's recently-deleted |
| Corrupted | Restore an earlier version from the machine backup; compare with the cloud copy |
| Machine lost | Restore from machine backup or re-sync the cloud root; re-clone repos; check `00_Vault` first, then `10_Projects` |

## Prevention

- Never `rm` user files; `mv <file> ~/.Trash/`. `rm` also bypasses the
  backup's view of deleted files.
- Never `rm -rf` a folder that holds user files.
- Reorganising: copy, verify, then trash the original.
