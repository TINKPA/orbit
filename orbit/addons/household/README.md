# household: share part of the tree with a family member

## What it adds

One Orbit tree, two (or more) people. The owner's tree stays the single
copy; a family member sees the parts shared with them through a mount,
and runs the same skill under their own **profile**.

- **Shared read-only** by default: the vocabulary files, the parts of
  `00_Vault` about that person.
- **Add-only folders:** the member can add new files to their own
  identity / records folders but not rename, move or delete existing ones.
- **Own homes:** the member's own projects and areas live in their own
  tree with their own ledgers.

## What it needs

- A second macOS user (same Mac) or a second Mac.
- A shared mount of the owner's tree (SMB file sharing or a shared
  folder) with per-folder permissions set by the owner.
- Each person's ledgers synced to their own Apple account (with
  [remote-host](../remote-host/README.md), a writer per account).

## Config

```yaml
addons:
  household:
    enabled: true
    profiles_dir: ~/.config/orbit/profiles   # one <user>.yaml per person (or leave
                                             # it out and use owner_notes, below)
```

Simpler, and what one real household uses: give each person their own
`orbit.yaml` (the member's can live on the owner's side and be shared
read-only through the mount) whose `owner_notes` file is that person's
profile. Then `profiles_dir` is not set and step 0 reads the notes instead.

A profile (`profiles/<macos-user>.yaml`):

```yaml
display_name: Member
vault: ~/Mounts/Household/00_Vault       # the owner's Vault, mounted
vocab: ~/Mounts/Household/.orbit/vocab   # read-only
entity: Doe_Jane                         # legal-name entity for VNS names
sources: [downloads, desktop]
confirm_batch_over: 3                    # list and wait above this count
ledger_writer: local                     # or an ssh command
protected: [01_Identity/Doe_Jane, 05_Academic/Doe_Jane]   # add-only
```

## Where it hooks into core

- **SKILL.md, step 0 of every command.** Load the profile for the current
  macOS user (`whoami`). Unknown user: stop and ask whose session this is.
- **`references/inbox.md`.** Sources, the confirmation rule and the Vault path come from
  the profile. A file handed over by the other person is a source of its
  own (`household-handoff`): confirm whose document it is.
- **Vault writes.** Into protected folders: add only. If a write fails
  (no permission, mount down), the file stays where it is and the report
  says what the owner needs to do. Never create a local second Vault;
  never copy the mount's contents locally.

- **Ledgers of a shared home.** `shared_mount` / `shared_outbox` on the
  member's side and `member_outboxes` on the owner's let the member write
  them through the share itself, with no login on the owner's Mac
  (`references/ek.md`, section 7).

## Pitfalls

- A file replaced by iCloud loses its ACL, so a shared file silently becomes
  unreadable for the member. Re-apply the grants on a schedule, from a job
  that holds Full Disk Access, and make it count its failures: without the
  grant every `chmod` is refused while the script still ends normally.

- iCloud "dataless" placeholders on the member's Mac: download before
  reading, `mv` (not copy) within iCloud.
- Privacy grants are per macOS user: the member's user needs its own
  grant ceremony (see [privacy-helper](../privacy-helper/README.md)), done on the
  console session.
