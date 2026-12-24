# Orbit add-ons

Core Orbit is the file tree, the home shell (project or area), the house
standards, and the ek bridge that syncs `admin/calendar.html` and
`admin/reminder.html` to Apple Calendar and Reminders on this Mac.
Everything else is an add-on: optional, **off by default**, and switched on
in `~/.config/orbit/orbit.yaml` under `addons:`.

| Add-on | Adds | Needs | Turn on |
|---|---|---|---|
| [remote-host](remote-host/README.md) | Ledger sync runs on another always-on Mac; this machine sends ledger writes over ssh | A second Mac on 24/7, ssh key login, iCloud Drive on both | `addons.remote_host.enabled` |
| [privacy-helper](privacy-helper/README.md) | One signed helper app holds every macOS privacy grant; all automation runs as its child | Xcode command-line tools, a self-signed code-signing certificate, one grant ceremony | `addons.privacy_helper.enabled` |
| [password-vault](password-vault/README.md) | Encrypted store for accounts, secrets and contacts; browser autofill that never shows a secret to the agent | A vault tool with an MCP server and an autofill command, Chrome with remote debugging, Touch ID | `addons.password_vault.enabled` |
| [receipts](receipts/README.md) | Money-flow documents go to a receipt/expense service instead of the Vault | A receipt service with an upload API | `addons.receipts.enabled` |
| [household](household/README.md) | Share parts of the tree read-only with a family member; per-person profiles | A second macOS user or Mac, a shared mount | `addons.household.enabled` |
| [apple-sources](apple-sources/README.md) | Notes, Contacts, Mail, Photos, Messages, Voice Memos as inbox sources | Full Disk Access and Automation grants (privacy-helper recommended) | `addons.apple_sources.enabled` + per-source list |
| [chat-sources](chat-sources/README.md) | WeChat and Telegram files and history as inbox sources | A local chat-archive service or bot cache | `addons.chat_sources.enabled` + per-source list |

## Rules every add-on keeps

- **Config, never code.** Host names, URLs, paths, account names and
  calendar names come from `orbit.yaml`. An add-on with `enabled: false`
  (or no block at all) must leave core behaviour exactly as it is.
- **Hook, don't fork.** An add-on plugs into a named place in core
  (a reference section or a command step). It never copies a core rule;
  it says which step it changes and how.
- **Fail closed and visible.** If an add-on's service is unreachable, the
  item stays where it is and the run's report says so. No silent fallback
  to a different destination.
- **No secrets in config.** Tokens and passwords live in the password
  store (or the macOS keychain); `orbit.yaml` names them, never holds them.

## Config shape

```yaml
addons:
  remote_host:    { enabled: false }
  privacy_helper:        { enabled: false }
  password_vault: { enabled: false }
  receipts:       { enabled: false }
  household:      { enabled: false }
  apple_sources:  { enabled: false, sources: [] }
  chat_sources:   { enabled: false, sources: [] }
```

Each add-on's README lists its full keys and defaults.

## Install order

`privacy-helper` first if you use it (the other add-ons' background jobs should
run under it), then `password-vault`, then `remote-host`, then the rest in
any order.
