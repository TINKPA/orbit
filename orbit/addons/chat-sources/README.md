# chat-sources: WeChat and Telegram as inbox sources

## What it adds

Files and history from chat apps, collected into the inbox like any other
source, plus history lookups ("who said what, when") for the context step.

| Source | How it is read | After filing, the original |
|---|---|---|
| `wechat-archive` | A local chat-archive service exposes decrypted history over a localhost HTTP API (by time, talker, keyword); file attachments are read from the WeChat file folder | never touched (the archive is append-only); a cache |
| `telegram` | Files a bot received, read from the bot gateway's cache folder | left alone; a cache |

Only attachments worth keeping are filed. The filed copy is then the
original, and the chat app's own copy a cache (`references/structure.md`,
"Apps are intake, not homes").

GUI control of the chat apps (sending, scrolling) is out of scope here;
reading is enough for the inbox.

## What it needs

- WeChat: a third-party archiver that decrypts the local database and
  serves it on `127.0.0.1` (run it on the machine with the WeChat client,
  or sync the archive to an always-on Mac). Freshness depends on that
  machine being awake.
- Telegram: a bot gateway whose download cache is on disk.
- Full Disk Access for the reader (see [privacy-helper](../privacy-helper/README.md)).

## Config

```yaml
addons:
  chat_sources:
    enabled: true
    sources: [wechat-archive, telegram]
    wechat-archive:
      api_url: http://127.0.0.1:<port>
      files_dir: ""          # WeChat attachment folder on the archive machine
      host: local            # or the remote-host ssh alias
    telegram:
      cache_dir: ""          # bot gateway cache (documents/, images/, audio/, videos/)
      host: local
```

## Where it hooks into core

- **`references/inbox.md`, "collect" and "normalize".** Adds `wechat-archive` and `telegram` to
  the source list (both must also be listed in `extra_sources` in
  `orbit.yaml`, or `filing.py record` refuses the source name); when `host` is remote, files are copied over with
  `scp`. For WeChat, match the app's own md5 for the message before
  taking SHA-256.
- **`references/inbox.md`, "context".** Look up the chat history for the sender and date
  before asking the user what a file is.
- **`references/inbox.md`, hints.** `wechat-archive` / `telegram` narrow a run to that source.

## Never

- Never file or trash something from a group chat or another person's
  share without the owner's say-so.
- Never send messages as part of filing.
