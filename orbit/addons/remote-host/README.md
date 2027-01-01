# remote-host: run ledger sync on an always-on Mac

## What it adds

By default the ek bridge runs on the machine you work on: a ledger write
triggers a push to Calendar/Reminders right there, and a timer pulls
Apple-side changes back. That breaks when the laptop sleeps.

With `remote-host`, one always-on Mac (the **writer**) is the only machine
that talks to Apple Calendar and Reminders. Every other machine sends its
ledger writes to the writer over ssh and never touches EventKit itself.

Why a single writer: two machines pushing the same ledger both create the
item before iCloud has propagated the first copy, and you get duplicates.

## What it needs

- A second Mac that stays on and logged in, with the same Apple ID
  (iCloud Drive, Calendar, Reminders).
- The Orbit tree on iCloud Drive, visible on both machines.
- Key-based ssh from each working machine to the writer
  (an alias in `~/.ssh/config`; no password prompts).
- The ek bridge installed on the writer, with its Calendar and Reminders
  grants (use [privacy-helper](../privacy-helper/README.md) there).

## Config

Core keys (`references/config.md`) on every machine:

```yaml
sync_host: writer                       # Host entry in ~/.ssh/config
ek_put_command: "ssh writer 'python3 <skill on writer>/scripts/ek_put.py'"
                                        # empty = derived from sync_host
filing_command: "ssh writer 'python3 <skill on writer>/scripts/filing.py'"
                                        # empty = derived from sync_host
subscriptions_command: "ssh writer 'python3 <skill on writer>/scripts/subscriptions.py'"
                                        # empty = derived from sync_host
```

On the writer itself, `sync_host` names the writer (or `local`), and
`push_job` names a launchd job that runs `ek_sync.py --push`: ek_put runs
over ssh there and has no Calendar or Reminders grant, so the push must
run as a job. Install the periodic job there with `scripts/setup.py
--install-job`.

```yaml
addons:
  remote_host: { enabled: true }
```

Off (the default): `sync_host: local`, everything runs on this machine.

A machine that cannot reach the writer over ssh (a VM, a laptop off the
network) sets `outbox:` as well: its writes are queued in that cloud folder
and the writer applies them with `ek_put.py drain` (`references/ek.md`,
section 7, "the outbox"). Both machines must name the same folder.

## Where it hooks into core

- **`references/ek.md`, "The one-writer rule".** Core writes the div
  into the ledger file, then triggers a local push. With this add-on the
  div goes to the writer on stdin instead, and the writer both saves and
  pushes:

  ```bash
  $EK_PUT put <ledger path>   < entry.html    # $EK_PUT = ek_put_command
  $EK_PUT append <id>         < more-body.html
  $EK_PUT set <id> data-completed=YYYY-MM-DD
  $EK_PUT init <home path>                     # new home's ledgers
  ```

  ssh hands the arguments to the writer's shell, which parses them again:
  a JSON value such as `data-due='{"year":…}'` arrives without its quotes,
  split into pieces (`set` refuses that). Change a JSON attribute with `get`,
  edit, `put` on stdin, which needs no quoting.

  Do not edit the ledger file locally and wait for iCloud: two writers to
  one file race. `ek_put.py` waits for the sync round to finish and
  prints one `sync:` verdict per id; anything other than `ok: true` means
  the step is not done.
- **`references/inbox.md`, step 8.** The filing log has the same one writer.
  `filing.py record` on any other machine sends the finished line to the
  writer through `filing_command`, on stdin, and reports `recorded: true`
  only when the writer has read it back from the log. There is no outbox for
  it: with the writer away, the filing stays open.
- **`references/mail.md`, step 4.** The list-mail decisions go the same way:
  `subscriptions.py record` through `subscriptions_command`, done only at
  `"ok": true`.
- **`references/ek.md`, "Verdicts".** On the writer over ssh, EventKit
  may read an empty store (no GUI session). The authority is the sync
  log line for the id (`create`/`update` with `ok: true`), not a query.
- **`references/units.md`, `init`.** A new home's `admin/` is created on the writer
  (`init`); wait for iCloud to bring it down before moving or renaming it
  locally. Never recreate a "missing" ledger by hand.
- **Bulk overwrite.** A ledger-overwrites-Apple run takes a lock file on
  the writer's local disk (never on iCloud; one-hour expiry).

## Pitfalls

- Long jobs on the writer: start them in a session or a launchd job on
  the writer, not `nohup` over ssh.
- Background jobs on the writer need their own privacy grants; run them
  as children of [privacy-helper](../privacy-helper/README.md) or they stall silently.
