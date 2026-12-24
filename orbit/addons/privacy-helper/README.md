# privacy-helper: one app identity for every macOS privacy grant

## What it adds

macOS asks for privacy consent per *client identity* per service. A
machine running automation has many identities (terminal apps, several
Python and Node interpreters, each agent version), each asking separately,
and an ad-hoc signed binary loses its grants on every upgrade.

`privacy-helper` is a tiny signed helper app (it spawns one child, forwards
signals, returns the exit code). Every automation job is started **as its
child**, so the job inherits all of the app's grants. Job scripts contain
no permission code. Grants bind to the app's bundle id and signing
certificate, so rebuilding, moving, or upgrading interpreters keeps them.

## What it needs

- Xcode command-line tools (`clang`, `codesign`).
- A self-signed code-signing certificate in the login keychain; keep its
  private key in the password store ([password-vault](../password-vault/README.md)).
- An `Info.plist` with every usage-description string; a missing one
  makes macOS deny silently instead of prompting.
- One grant ceremony, done while someone watches the screen.

## Grants it holds

| Service | Scope | Used for |
|---|---|---|
| Full Disk Access | whole machine | Documents, Downloads, iCloud, Mail/Messages local stores |
| Accessibility | whole machine | GUI automation, synthetic keys |
| Screen Recording | whole machine | screenshots |
| Calendar, Reminders | per macOS user | ek bridge (EventKit) |
| Contacts | per macOS user | address-book reads |
| Automation | per user, per target app | System Events, Finder, Mail, Messages, Calendar, Reminders, Notes, browsers |

Whole-machine grants are toggled once in System Settings. Per-user grants
are triggered by the ceremony job, one click each, per user.

## Config

```yaml
addons:
  privacy_helper:
    enabled: true
    app_path: /Applications/<YourHelper>.app
    bundle_id: com.example.privacy-helper    # your own reverse-DNS id
    jobs_dir: ~/.privacy-helper/jobs         # one executable per job
    automation_targets: [System Events, Finder, Calendar, Reminders, Mail, Messages, Notes]
```

## Where it hooks into core

- **`references/ek.md`, "How sync runs".** The launchd plists for push and
  pull use the helper binary as the program and the sync job as its
  argument. Without this add-on they call the interpreter directly.
- **Every add-on that reads protected data** (apple-sources, chat-sources,
  receipts mail ingest) runs through a helper job.
- **Health check.** A read-only probe job verifies each grant daily.

Three launch paths, all keep the helper as the root of the process chain:

```bash
# launchd: ProgramArguments = [<app>/Contents/MacOS/helper, <job>]
open -W -a privacy helper --args run <job>        # one-off; NOT concurrent
# interactive: run a tmux server as a helper child, attach from any terminal
```

## Pitfalls

- Never let a background job hit a consent prompt for the first time:
  an unanswered prompt can hang that process's file access permanently.
  Trigger prompts deliberately during the ceremony.
- `open -a` while another helper instance runs is swallowed with no
  error. Serialize, or use launchd/tmux.
- Probe Full Disk Access by **reading an existing file** in `~/Documents`;
  creating a new file can succeed without the grant.
- A `tell application X to get name` sends no Apple Event and will not
  trigger a prompt; count windows or lists instead. The target app must be
  running.
- Consent prompts do not appear in a Screen Sharing virtual session; do
  the ceremony on the console session.
- GUI automation needs an unlocked screen.
