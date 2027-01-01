#!/usr/bin/env python3
"""subscriptions.py: what the user decided about each list mailing.

The mail sweep never unsubscribes on its own: it shows the link and asks
(references/mail.md). Each answer is kept here so the same list is never
offered twice. Read before every sweep.

    python3 subscriptions.py check --from ADDR [--list-id ID] [--mailbox ADDR]
    python3 subscriptions.py record --json '{...}'
    python3 subscriptions.py list [--json]
    mail_eml.py toread | python3 subscriptions.py expire [--today YYYY-MM-DD]

One decision is one JSON line in the `subscriptions` file of orbit.yaml
(default <root>/.orbit/subscriptions.jsonl); lines are only appended, the
newest for a key wins. A record:

    decision   keep | read | unsubscribed
               keep: trash each issue as usual, never offer unsubscribing
               read: move each issue out of the inbox into the "To Read"
                     mailbox (a Gmail label); nothing filed, no ledger
    list_id    the List-Id header (angle brackets optional)    } at least
    sender     the From address                                } one of
    domain     every sender at this domain or its subdomains   } these
    mailbox    the user's address it arrives at; unset = any of theirs
    date       YYYY-MM-DD the user decided (default today)
    why        keep / read: what the user said, and where
    link       unsubscribed: the URL or mailto: used
    result     unsubscribed: what came back (confirmation page, mail sent, error)
    ts         written by `record`

The log has one writer, the sync host, like the filing log (host_log.py):
elsewhere `record` checks the decision here and sends the line there through
`subscriptions_command`. `ok: true` means the line was read back from the log
there. `check` and `list` read this machine's copy, which follows when the
cloud has synced.

`check` matches the most specific key first (list_id, then sender, then
domain). `ask_unsubscribe` is true only when there is no decision; `action`
is `to-read` for a `read` list, else `trash`. A list already unsubscribed
that still sends gets a note for the report.

`expire` reads To Read messages as JSON lines ({id, date, read}) and marks
each `due` once it has been read or is TO_READ_DAYS old, whichever comes
first. The rule is about age and the read flag only, never content.

Standard library only. Exit codes: 0 ok, 1 record rejected, 2 usage.
"""
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import host_log
import orbit_config

DECISIONS = {"keep", "read", "unsubscribed"}
TO_READ_MAILBOX = "To Read"
TO_READ_DAYS = 14
KEYS = ("list_id", "sender", "domain")          # most specific first
ADDR = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")
DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")


def load_log():
    try:
        c = orbit_config.load()
    except SystemExit as e:
        print(f"subscriptions: {e.code}", file=sys.stderr)
        sys.exit(2)
    return host_log.HostLog(c.subscriptions, os.path.join(c.state_dir, "subscriptions.lock"),
                            c.subscriptions_command, c.sync_host, c.is_sync_host())


def norm_list_id(s):
    s = (s or "").strip().lower()
    m = re.search(r"<([^>]*)>", s)
    return (m.group(1) if m else s).strip()


def norm_addr(s):
    s = (s or "").strip().lower()
    m = re.search(r"<([^>]*)>", s)
    return (m.group(1) if m else s).strip()


def read(path):
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                print(f"subscriptions: {path}:{n} is not JSON, skipped", file=sys.stderr)
    return out


def key_of(rec):
    for k in KEYS:
        if rec.get(k):
            return f"{k}:{rec[k]}"
    return None


def matches(rec, sender, list_id, mailbox):
    """The specificity rank (0 best) at which rec matches, or None."""
    if rec.get("mailbox") and norm_addr(rec["mailbox"]) != mailbox:
        return None
    if rec.get("list_id") and list_id and norm_list_id(rec["list_id"]) == list_id:
        return 0
    if rec.get("sender") and sender and norm_addr(rec["sender"]) == sender:
        return 1
    d = (rec.get("domain") or "").lower()
    if d and sender:
        host = sender.rpartition("@")[2]
        if host == d or host.endswith("." + d):
            return 2
    return None


def decide(recs, sender, list_id="", mailbox=""):
    sender, list_id, mailbox = norm_addr(sender), norm_list_id(list_id), norm_addr(mailbox)
    hits = []
    for i, r in enumerate(recs):
        rank = matches(r, sender, list_id, mailbox)
        if rank is not None:
            hits.append((rank, r.get("date", ""), i, r))
    if not hits:
        return {"decision": "none", "ask_unsubscribe": True, "action": "trash",
                "entry": None, "note": ""}
    best = min(h[0] for h in hits)
    _, _, _, r = max(h for h in hits if h[0] == best)
    note = ""
    if r["decision"] == "unsubscribed":
        note = (f"still arriving after unsubscribing on {r.get('date')} "
                f"({r.get('link')}): report it, do not unsubscribe again unasked")
    out = {"decision": r["decision"], "ask_unsubscribe": False,
           "action": "to-read" if r["decision"] == "read" else "trash", "entry": r, "note": note}
    if r["decision"] == "read":
        out["to_read"] = {"mailbox": TO_READ_MAILBOX, "days": TO_READ_DAYS}
    return out


def validate(rec):
    errs = []
    if rec.get("decision") not in DECISIONS:
        errs.append(f"decision must be one of {sorted(DECISIONS)}")
    if not any(rec.get(k) for k in KEYS):
        errs.append("needs list_id, sender or domain")
    if rec.get("sender") and not ADDR.match(norm_addr(rec["sender"])):
        errs.append("sender is not an address")
    if rec.get("mailbox") and not ADDR.match(norm_addr(rec["mailbox"])):
        errs.append("mailbox is not an address")
    if rec.get("domain") and not DOMAIN.match(rec["domain"].lower()):
        errs.append("domain is not a domain")
    try:
        datetime.date.fromisoformat(rec.get("date") or "")
        if len(rec["date"]) != 10:
            raise ValueError
    except (ValueError, KeyError):
        errs.append("date must be YYYY-MM-DD")
    if rec.get("decision") == "unsubscribed":
        for k in ("link", "result"):
            if not rec.get(k):
                errs.append(f"unsubscribed needs {k}")
    elif rec.get("decision") in ("keep", "read") and not rec.get("why"):
        errs.append(f"{rec['decision']} needs why (what the user said)")
    return errs


def cmd_check(log, args):
    import argparse
    p = argparse.ArgumentParser(prog="subscriptions.py check")
    p.add_argument("--from", dest="sender", required=True)
    p.add_argument("--list-id", default="")
    p.add_argument("--mailbox", default="")
    a = p.parse_args(args)
    print(json.dumps(decide(read(log.path), a.sender, a.list_id, a.mailbox), ensure_ascii=False))
    return 0


def cmd_record(log, args):
    if args == ["--forwarded"]:
        return log.receive(validate)
    if len(args) != 2 or args[0] != "--json":
        print("usage: subscriptions.py record --json '{...}'", file=sys.stderr)
        return 2
    try:
        rec = json.loads(args[1])
    except ValueError as e:
        print(f"subscriptions: not JSON: {e}", file=sys.stderr)
        return 2
    rec.setdefault("date", datetime.date.today().isoformat())
    for k in ("sender", "mailbox"):
        if rec.get(k):
            rec[k] = norm_addr(rec[k])
    if rec.get("list_id"):
        rec["list_id"] = norm_list_id(rec["list_id"])
    if rec.get("domain"):
        rec["domain"] = rec["domain"].lower()
    errs = validate(rec)
    if errs:
        print(json.dumps({"ok": False, "errors": errs}))
        return 1
    rec["ts"] = host_log.now()
    facts, errs = log.write(json.dumps(rec, ensure_ascii=False))
    if errs:
        print(json.dumps({"ok": False, "errors": errs}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, "key": key_of(rec), "decision": rec["decision"], **facts},
                     ensure_ascii=False))
    return 0


def cmd_list(log, args):
    cur = {}
    for i, r in enumerate(read(log.path)):
        k = key_of(r)
        if k is None:
            continue
        if r.get("mailbox"):
            k += f" @{r['mailbox']}"
        if k not in cur or (r.get("date", ""), i) >= cur[k][0]:
            cur[k] = ((r.get("date", ""), i), r)
    rows = [{"key": k, "decision": r["decision"], "date": r.get("date"),
             "detail": r.get("why") or f"{r.get('link')} → {r.get('result')}"}
            for k, (_, r) in sorted(cur.items())]
    if "--json" in args:
        print(json.dumps(rows, ensure_ascii=False))
    else:
        for x in rows:
            print(f"{x['date']}  {x['decision']:<12}  {x['key']}  {x['detail']}")
    return 0


def due(row, today):
    """(due, why) for one To Read message."""
    if row.get("read"):
        return True, "read"
    try:
        arrived = datetime.date.fromisoformat(str(row.get("date") or "")[:10])
    except ValueError:
        return False, "no date: left for the report"
    if (today - arrived).days >= TO_READ_DAYS:
        return True, f"{TO_READ_DAYS} days"
    return False, f"{(today - arrived).days} days, unread"


def cmd_expire(log, args):
    import argparse
    p = argparse.ArgumentParser(prog="subscriptions.py expire")
    p.add_argument("--today", default=datetime.date.today().isoformat())
    a = p.parse_args(args)
    today = datetime.date.fromisoformat(a.today)
    for line in sys.stdin:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        row = json.loads(line)
        d, why = due(row, today)
        print(json.dumps({**row, "due": d, "why": why}, ensure_ascii=False))
    return 0


def main(argv):
    cmds = {"check": cmd_check, "record": cmd_record, "list": cmd_list, "expire": cmd_expire}
    if not argv or argv[0] in ("-h", "--help") or argv[0] not in cmds:
        print(__doc__)
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    return cmds[argv[0]](load_log(), argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
