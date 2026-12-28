# receipts: money-flow documents to an expense service

## What it adds

Core Orbit files every document into the tree. With `receipts`, documents
whose main job is to **prove that money moved** go to a receipt/expense
service instead of `00_Vault`. The service books each one, keeps the original
of those that belong to no unit ("Who holds the original"), and
adds extraction (merchant, amount, date), dedup, and reconciliation.

Test: *"proof I paid / money moved" goes to receipts. "A record of who I
am, what I own, my qualifications, a filed return" goes to the Vault.*

| Goes to receipts | Stays in the Vault |
|---|---|
| receipts, paid bills, invoices, payment confirmations | identity, ownership, contracts, filed tax returns |
| medical bill | medical report |
| registration fee payment | registration card |

Periodic account statements (bank, card, brokerage, utility) may be kept
in the Vault instead; list such exceptions once in `orbit.yaml`
(`money_flow.exceptions`), not in prose.

## Who holds the original

One document has one original. Which side holds it depends on whether it
belongs to a unit, never on its form: a mail, a scan, a photo and a
downloaded PDF follow the same rule (`references/mail.md`, step 2;
`references/inbox.md`, step 4):

| The document | Original | The service keeps |
|---|---|---|
| Belongs to one project or area | The unit: `correspondence/` for a mail, else the folder its `CLAUDE.md` names | Amount, transaction id, key (Message-ID for a mail, SHA-256 for a file), file location |
| Needed by two or more units | The Vault, linked from each (`references/vault.md` section 6) | The same |
| Belongs to no unit (a meal, a ride) | The service | The original |

- Where a unit or the Vault holds the original, a file the service still
  needs to work from is a **cache**: it may be deleted at any time and
  rebuilt from the original, and never counts as a copy of record.
- To show such a document the service reads the original, found by its key.
  The location is a hint: units are renamed and archived. A service that can
  find originals by Message-ID only keeps its file of every other kind.
- A cached file is deleted only after the original was read back and its
  key matches, and the service can show the document without the cache.
  Until then it stays.
- The calendar record names the transaction id; the transaction names the unit.

## What it needs

- A receipt service with an upload endpoint that accepts images, PDFs and
  raw `.eml`, returns a transaction id, and reports ingest status.
- Durable storage for its originals (same backup standard as the Vault).

## Config

```yaml
addons:
  receipts:
    enabled: true
    base_url: http://localhost:<port>   # your service
    upload_path: /v1/ingest/batch
    search_path: /v1/transactions
    token_secret: receipts-api          # name in the password store, if auth is on
```

Also set the core key that sends money-flow documents here:

```yaml
money_flow:
  destination: receipts        # this add-on
  uploads_dir: <service originals folder>   # optional, lets dedup see its files
  exceptions: []               # kinds that stay in the Vault
```

Off: money-flow documents are filed into the Vault like any other record.

## Where it hooks into core

- **`references/inbox.md`, "classify" step.** Rule 1 becomes: primary job is proof of
  payment → receipts (unless listed in `money_flow.exceptions`); the original
  is filed in its unit first when it has one.
- **`references/inbox.md`, "place" and "verify".** Upload the original's exact bytes, nothing rendered; the service
  is the only extractor, the client never parses fields. Wait for a
  terminal ingest status; record the transaction id (or "dedup") in the
  filing log entry (`kind: money-flow`, `mf_id`, `mf_status`).
- **`references/inbox.md`, "dedup".** Query the service as well as the Vault hash index.
- **Fact lookups** ("what did I pay for X, when"): query the service
  before asking the user.

## Uploading

```bash
WORK=$(mktemp -d); cp "$SRC" "$WORK/clean-ascii-name.eml"   # the form upload breaks on spaces and fullwidth characters
curl -sS -X POST "$BASE/v1/ingest/batch" --form "files=@$WORK/clean-ascii-name.eml;type=message/rfc822"
curl -sS "$BASE/v1/batches/<batchId>"                        # poll until terminal
```

| Ingest status | Meaning | Outcome |
|---|---|---|
| `done` | Extracted into a transaction | Filed: record `mf_id`; the original may leave its source |
| `dedup` | Byte-identical file already there | Filed: `mf_status: dedup` |
| `near_dup` | Looks like one already there | Ask which is canonical |
| `unsupported` | Kept the file, could not make a transaction | Not filed: leave it at its source and report it, unless the owner notes say otherwise |
| `error` | Extraction failed | Retry once (`POST /v1/ingests/<id>/retry`); then leave it and report |
| `queued` / `processing` | Still working | Keep polling |

Two documents for one payment (a processor's receipt and the merchant's)
each become a transaction; say so in the report so the service's owner
can merge them.

## Pitfalls

- Service unreachable: the file stays where it is, the report says so.
  Never fall back to the Vault silently.
- After a mail receipt is ingested, the mail copy can go to Trash; the
  service is the source of truth. Ask the user once before enabling that.
