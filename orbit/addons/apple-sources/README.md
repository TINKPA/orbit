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
| `notes` | Notes via AppleScript (complete) and its SQLite store read-only (metadata). A note's text stays in the app; a finished file attached to it (recording, scan, PDF) is filed | stays |
| `photos` | Export originals (not previews) via Photos automation; iCloud-only originals download on demand. Only photos of a document, ticket, receipt or evidence are filed; the rest live in the library | stays |
| `imessage` | Attachments copied out of the Messages attachments folder; history read from the local SQLite store (bodies may sit in the attributed-body blob, decode it) | a cache, left alone |
| `voice-memos` | Recording files and their SQLite metadata. Every recording gets an outcome: filed as its original bytes, deleted, or asked about | cleared, if `clear_after_filing` names it (below) |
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
    clear_after_filing: []      # e.g. [voice-memos]; empty = nothing is cleared
```

`clear_after_filing` is each person's own choice. In a synced app a deletion
reaches all their devices.

### Clearing a recording from Voice Memos

1. File the untouched file (`.m4a`, `.qta`): copy it, compare SHA-256 with
   the app's file read again, record it with `origin_id` = the recording's
   `ZUNIQUEID`. A `.qta` can hold several tracks, so a converted `.m4a` or a
   joined file is a derivative and does not count as filed.
2. Take date and time from `ZDATE`, not from the file name: they differ when
   the recording was made in another time zone.
3. Nothing may still point into the app's folder: search for the file name.
4. Show the list (recording, home, checksum result) and wait for a yes.
5. Delete in the app's own window, one at a time, checking after each that
   exactly that recording is gone. Never write to its database: iCloud
   overwrites it.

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
  effect of filing. Two opt-in exceptions: the `mail-eml` trash, and a
  source named in `clear_after_filing`, after the steps above.
- Never write to Contacts from the inbox.
