# apple-sources: Apple apps as inbox sources

## What it adds

Core inbox reads `~/Downloads` (and optionally the Desktop). This add-on
lets it collect from Apple apps as well. Each source hands the inbox one
item per file: local bytes, source name, origin id, sender, received
date, SHA-256.

| Source | How it is read | After filing, the original |
|---|---|---|
| `mail-eml` | A message the user names: find in Mail, export the raw `.eml` of every message in the thread, verify with a second read | moved to Mail's Trash (ask once before enabling) |
| (To Read) | Not a filing source: list mail the user reads (`read` in `subscriptions.py`) is moved to the "To Read" mailbox (`mail_eml.py to-read`), listed (`toread`) and trashed once read or 14 days old (`trash --to-read`) | trashed |
| `mail-attachment` | Only the attachment is wanted: save it via Mail automation | left alone |
| `notes` | Notes via AppleScript (complete) and its SQLite store read-only (metadata) | left alone |
| `photos` | Export originals (not previews) via Photos automation; iCloud-only originals download on demand | left alone |
| `imessage` | Attachments copied out of the Messages attachments folder; history read from the local SQLite store (bodies may sit in the attributed-body blob, decode it) | left alone |
| `voice-memos` | Recording files and their SQLite metadata; only when the audio itself is to be kept (transcripts go to a transcription step) | left alone |
| `contacts` | Not a file source: resolves senders and names during the inbox "context" step; read-only | never written |

## What it needs

- Full Disk Access (Mail, Messages, Voice Memos stores) and Automation
  grants for Mail, Messages, Notes, Photos, System Events. Use
  [privacy-helper](../privacy-helper/README.md) so they are granted once.
- Optional helpers: an `osxphotos`-style library reader for Photos.

## Config

```yaml
addons:
  apple_sources:
    enabled: true
    sources: [mail-eml, notes, photos, imessage, voice-memos, contacts]
    mail_trash_after_filing: false
```

## Where it hooks into core

- **`references/inbox.md`, "collect" and "normalize" steps.** Adds the sources above to
  the closed source list; each filing log line names its source.
- **`references/inbox.md`, hints.** `mail`, `notes`, `photos`, `imessage`,
  `voice-memos` narrow a run to that source. A described email ("the …
  email from …") is a `mail-eml` item.
- **`references/mail.md`, "collect" and "act" steps.**
  `scripts/mail_eml.py` (in this add-on): `inbox` lists every inbox thread
  of the enabled accounts with all its messages; `find` searches; `export
  ID…` writes each raw `.eml` and proves it with a second read; `trash ID
  --copy FILE.eml` moves a message to its account's Trash only when the
  copy on disk carries the same Message-ID (same opt-in as `mail-eml`).
  Message ids change when a message moves: list again before acting.
- **Email archive rule.** A kept email is stored as the raw `.eml` of each
  message in the thread, not a rendered PDF/Markdown pair.

## Never

- Never send, reply, delete, or move anything in these apps as a side
  effect of filing (the one exception is the opt-in `mail-eml` trash).
- Never write to Contacts from the inbox.
