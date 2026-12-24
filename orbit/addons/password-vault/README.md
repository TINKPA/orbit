# password-vault: credentials and contacts without exposing secrets

## What it adds

An encrypted local store that the agent can query but never reads
secrets from:

| Table | Holds | Agent reads |
|---|---|---|
| accounts | sites, usernames, passwords, TOTP seeds | metadata only (masked) |
| secrets | API keys, SSH keys, machine credentials | names and attributes; a value only goes, audited, into a process's environment or a file |
| contacts / handles / edges | people, institutions, phone/email/handles, relationships | everything (not secret) |

Plus **autofill**: a command that puts a password straight from the store
into a browser field. The value never passes through the conversation.

## What it needs

- A vault tool with an MCP server (search/add/update accounts, contacts,
  secrets) and an autofill command. Encryption at rest (e.g. age); master
  key only on your own machines.
- Chrome started with `--remote-debugging-port` in a dedicated automation
  profile.
- A way for the owner to approve a fill (Touch ID, for example). Whether and how
  often it asks is the owner's own configuration, which the agent never reads or sets.

## Config

```yaml
addons:
  password_vault:
    enabled: true
    mcp_server: vault               # MCP server name registered with Claude Code
    fill_command: "<vault-cli> ask-owner fill-login"
    cdp_url: http://localhost:9222
```

## Where it hooks into core

- **`references/standards/security.md`, "Secrets never live in documents".** Secrets found in the inbox are
  never filed: the user adds them to the vault, then the file is trashed.
  CLAUDE.md files name the vault as the only place for credentials.
- **People in a home's `admin/people.html`.** With this add-on the vault
  is the source of truth for contacts; `people.html` points to the Contacts
  card the vault pushes and is never hand-edited into a second copy. Before classifying a
  sender or naming a person in a ledger, resolve them through the vault
  (search by name, reverse lookup by number or email).
- **`references/inbox.md`, "context" step.** Resolve names and handles via the vault
  before guessing which home a file belongs to.
- **Web logins** (portal downloads, account changes): autofill only.

## Autofill gates

1. **Origin binding:** the page host must equal the account's URL host
   (or an explicit allow-list on the account); https only.
2. **Field typing:** a password only goes into `input[type=password]`.
3. **The owner's approval**, as the owner has configured it.

`--reason` is required on every fill and every secret reveal; both are
written to an audit log the index rebuild cannot erase.

## Never

- Never call a "get credential" or "reveal" tool to read a password into
  the conversation and type it.
- Never loosen a gate to make a fill work: an origin mismatch means the
  account's URL is wrong; fix the record.
