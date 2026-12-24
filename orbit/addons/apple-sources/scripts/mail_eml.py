# /// script
# requires-python = ">=3.10"
# ///
"""mail_eml.py: Apple Mail as an inbox source (source name `mail-eml`).

    uv run scripts/mail_eml.py inbox [--account NAME]       # every inbox thread, enabled accounts
    uv run scripts/mail_eml.py find [--subject S] [--from S] [--text S] [--since YYYY-MM-DD]
                                    [--until YYYY-MM-DD] [--account NAME] [--thread ID]
                                    [--all] [--limit N]
    uv run scripts/mail_eml.py export ID... [--out DIR]     # raw .eml per message, verified
    uv run scripts/mail_eml.py trash ID --copy FILE.eml     # move the message to the account's Trash
    uv run scripts/mail_eml.py to-read ID                   # move it out of the inbox into "To Read"
    uv run scripts/mail_eml.py toread                       # every message in "To Read": date, read flag
    uv run scripts/mail_eml.py trash ID --to-read           # trash a "To Read" message (no copy is kept)

`inbox` and `find` read Mail's local index read-only (fast, all accounts at
once). `inbox` prints one JSON line per thread that has a message in an
inbox, with every message of the thread (sent replies and already-moved
ones included, `in_inbox` says which), for accounts that are enabled in Mail.
`export` writes the message exactly as Mail holds it and proves it with a
second, independent read. `trash` refuses unless FILE.eml exists and carries
the same Message-ID, so a message can only leave the mailbox after its copy
is on disk. Nothing here deletes anything permanently.

"To Read" is the mailbox (on a Gmail account: the label) for list mail the
user reads and does not keep (`read` in Orbit's subscriptions.py). `to-read`
creates it in the message's account when missing; `trash --to-read` takes
no copy, but only for a message that is in it.

Mail is driven through Carrier.app (the one identity holding the Automation
grant); plain osascript is the fallback where Carrier is not installed.

Exit codes: 0 ok, 1 a message could not be exported / verified / trashed,
2 usage error.

Facts this relies on (measured 2026-11-22, macOS 27, Mail V10):
- `<id>.emlx` = a byte count line, then exactly that many bytes of the
  message, then a plist. `<id>.partial.emlx` is the same without the
  attachment bodies (about a third of the store).
- AppleScript `source of message` returns the whole message, attachments
  included, also for a partial one, but as text decoded Latin-1: written
  out as UTF-8 and re-encoded Latin-1 it is byte-identical to the .emlx.
- A Gmail-hosted inbox message is stored in `[Gmail]/All Mail` and carries
  the INBOX mailbox as a label; other accounts store it in INBOX itself.
- A disabled account keeps its old rows in the index; AppleScript's
  `enabled of account` is the only place that says so.
- Mail stores LF line endings; a Gmail API original of the same message has
  CRLF, so the two differ in SHA-256 (dedup mail by Message-ID, not hash).
"""
import argparse
import datetime
import email
import email.utils
import glob
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse

MAIL = os.path.expanduser("~/Library/Mail/V10")
INDEX = os.path.join(MAIL, "MailData", "Envelope Index")
CARRIER = "/Applications/Carrier.app"
TRASHY = ("trash", "deleted messages", "spam", "junk", "drafts")
TO_READ = "To Read"


def die(msg, code=1):
    print(f"mail_eml: {msg}", file=sys.stderr)
    sys.exit(code)


# ------------------------------------------------------------- AppleScript
def osa(script, timeout=300):
    """Run AppleScript through Carrier; return its stdout (stripped)."""
    work = tempfile.mkdtemp(prefix="mail_eml_osa_")
    try:
        src, out = os.path.join(work, "s.applescript"), os.path.join(work, "out.txt")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(script)
        if os.path.isdir(CARRIER):
            cmd = ["open", "-W", "-a", "Carrier", "--args", "exec", "/bin/zsh", "-c",
                   f"osascript '{src}' > '{out}' 2>&1"]
            subprocess.run(cmd, check=False, timeout=timeout)
            return open(out, encoding="utf-8", errors="replace").read().strip() if os.path.exists(out) else ""
        r = subprocess.run(["osascript", src], capture_output=True, text=True, timeout=timeout)
        return (r.stdout + r.stderr).strip()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def account_names():
    out = osa('tell application "Mail"\nset o to ""\nrepeat with a in every account\n'
              'set o to o & (id of a) & tab & (name of a) & linefeed\nend repeat\nreturn o\nend tell', 60)
    names = dict(line.split("\t", 1) for line in out.splitlines() if "\t" in line)
    if not names:
        die(f"could not list Mail accounts: {out[:200]}")
    return names


FIND_MSG = '''
  set a to first account whose id is "{acct}"
  set m to missing value
  set boxName to ""
  set ordered to {{}}
  repeat with b in every mailbox of a
    if (name of b) is "{first}" then set beginning of ordered to (contents of b)
    if (name of b) is not "{first}" then set end of ordered to (contents of b)
  end repeat
  repeat with b in ordered
    set skipIt to false
    {skip}
    if not skipIt then
      try
        set ms to (every message of b whose id is {mid})
        if (count of ms) > 0 then
          set m to item 1 of ms
          set boxName to name of b
          exit repeat
        end if
      end try
    end if
  end repeat
  if m is missing value then return "NOTFOUND"
'''
SKIP_TRASH = ('set n to name of b\n    if n contains "Trash" or n contains "Deleted" '
              'or n contains "Spam" or n contains "Junk" then set skipIt to true')


def as_export(acct, mid, paths):
    writes = "".join(f'''
  set src to source of m
  set f to open for access POSIX file "{p}" with write permission
  set eof f to 0
  write src to f as «class utf8»
  close access f''' for p in paths)
    return ('with timeout of 280 seconds\ntell application "Mail"'
            + FIND_MSG.format(acct=acct, mid=mid, skip="", first="INBOX") + writes
            + '\n  return "OK" & tab & boxName\nend tell\nend timeout')


def as_trash(acct, mid, first="INBOX"):
    return ('with timeout of 120 seconds\ntell application "Mail"'
            + FIND_MSG.format(acct=acct, mid=mid, skip=SKIP_TRASH, first=first)
            + '\n  delete m\n  return "OK" & tab & boxName\nend tell\nend timeout')


def as_to_read(acct, mid):
    return ('with timeout of 120 seconds\ntell application "Mail"'
            + FIND_MSG.format(acct=acct, mid=mid, skip=SKIP_TRASH, first="INBOX")
            + f'''
  if not (exists mailbox "{TO_READ}" of a) then make new mailbox with properties {{name:"{TO_READ}"}} at a
  move m to mailbox "{TO_READ}" of a
  return "OK" & tab & boxName
end tell
end timeout''')


# ------------------------------------------------------------------- index
def db():
    if not os.path.exists(INDEX):
        die(f"no Mail index at {INDEX}", 2)
    con = sqlite3.connect(f"file:{urllib.parse.quote(INDEX)}?mode=ro", uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


BASE = """
select m.ROWID id, mb.url url, m.date_received ts, a.address addr, a.comment name,
       coalesce(m.subject_prefix,'') || s.subject subject, m.conversation_id conv,
       g.message_id_header mid,
       (select group_concat(name, ' | ') from attachments where message = m.ROWID) atts,
       (select group_concat(lb.url, ' ') from labels l join mailboxes lb on lb.ROWID = l.mailbox_id
         where l.message_id = m.ROWID) labels
from messages m
join subjects s on s.ROWID = m.subject
join mailboxes mb on mb.ROWID = m.mailbox
left join addresses a on a.ROWID = m.sender
left join summaries su on su.ROWID = m.summary
left join message_global_data g on g.ROWID = m.global_message_id
"""


def split_url(url):
    p = urllib.parse.urlsplit(url)
    return p.netloc, urllib.parse.unquote(p.path).lstrip("/")


def is_trashy(box):
    return box.split("/")[-1].lower() in TRASHY


def stored(acct, mid):
    for suffix in (".emlx", ".partial.emlx"):
        hits = glob.glob(os.path.join(MAIL, glob.escape(acct), "**", "Messages", f"{mid}{suffix}"), recursive=True)
        if hits:
            return hits[0], suffix == ".emlx"
    return None, False


def row_out(r, names):
    acct, box = split_url(r["url"])
    labels = sorted({split_url(u)[1] for u in (r["labels"] or "").split()})
    return {"id": r["id"], "account": names.get(acct, acct), "account_id": acct, "mailbox": box,
            "labels": labels,
            "date": datetime.datetime.fromtimestamp(r["ts"]).isoformat(timespec="minutes") if r["ts"] else None,
            "from": f'{r["name"]} <{r["addr"]}>' if r["name"] else r["addr"],
            "subject": r["subject"], "message_id": r["mid"], "thread": r["conv"],
            "attachments": r["atts"].split(" | ") if r["atts"] else []}


def get_row(con, mid):
    r = con.execute(BASE + " where m.ROWID = ?", (mid,)).fetchone()
    if not r:
        die(f"no message with id {mid} in Mail's index (run `find` again; ids change when a message moves)")
    return r


def enabled_accounts():
    out = osa('tell application "Mail"\nset o to ""\nrepeat with a in every account\n'
              'set o to o & (id of a) & tab & (enabled of a) & tab & (name of a) & linefeed\nend repeat\nreturn o\nend tell', 60)
    rows = [line.split("\t", 2) for line in out.splitlines() if line.count("\t") >= 2]
    if not rows:
        die(f"could not list Mail accounts: {out[:200]}")
    return {i: n for i, on, n in rows if on == "true"}, [n for i, on, n in rows if on != "true"]


def in_to_read(o):
    return o["mailbox"] == TO_READ or TO_READ in o["labels"]


def in_inbox(o):
    return o["mailbox"].upper() == "INBOX" or any(l.upper() == "INBOX" for l in o["labels"])


def cmd_inbox(a):
    con = db()
    names, off = enabled_accounts()
    rows = con.execute(BASE + """ where m.deleted = 0 and (mb.url like '%/INBOX' or exists (
        select 1 from labels l join mailboxes lb on lb.ROWID = l.mailbox_id
        where l.message_id = m.ROWID and lb.url like '%/INBOX'))""").fetchall()
    convs, counts = {}, {}
    for r in rows:
        o = row_out(r, names)
        if o["account_id"] not in names or not in_inbox(o):
            continue
        if a.account and a.account.lower() not in o["account"].lower():
            continue
        convs.setdefault(r["conv"], o["account"])
    for conv, acct in convs.items():
        msgs = []
        for r in con.execute(BASE + " where m.conversation_id = ? and m.deleted = 0 order by m.date_received", (conv,)):
            o = row_out(r, names)
            if o["account_id"] not in names or is_trashy(o["mailbox"]):
                continue
            o["in_inbox"] = in_inbox(o)
            msgs.append(o)
        counts[acct] = counts.get(acct, 0) + 1
        print(json.dumps({"thread": conv, "account": acct, "subject": msgs[-1]["subject"],
                          "latest": msgs[-1]["date"], "messages": msgs}, ensure_ascii=False))
    summary = ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "all inboxes empty"
    print(f"# {len(convs)} inbox thread(s): {summary}"
          + (f"; disabled accounts not read: {', '.join(off)}" if off else ""), file=sys.stderr)
    return 0


def cmd_find(a):
    con, names = db(), account_names()
    where, args = [], []
    if a.thread:
        where.append("m.conversation_id = (select conversation_id from messages where ROWID = ?)")
        args.append(a.thread)
    for col, val in (("s.subject", a.subject), ("(a.address || ' ' || a.comment)", a.sender)):
        if val:
            where.append(f"{col} like ?")
            args.append(f"%{val}%")
    if a.text:
        where.append("(s.subject like ? or a.address like ? or a.comment like ? or su.summary like ?)")
        args += [f"%{a.text}%"] * 4
    for op, val in ((">=", a.since), ("<", a.until)):
        if val:
            where.append(f"m.date_received {op} ?")
            args.append(int(datetime.datetime.fromisoformat(val).timestamp()))
    if not where:
        die("find needs at least one of --subject --from --text --since --until --thread", 2)
    rows = con.execute(BASE + " where " + " and ".join(where) + " order by m.date_received desc", args).fetchall()
    n = 0
    for r in rows:
        o = row_out(r, names)
        if a.account and a.account.lower() not in o["account"].lower():
            continue
        if is_trashy(o["mailbox"]) and not a.all:
            continue
        o["thread_size"] = con.execute("select count(*) from messages where conversation_id = ?", (r["conv"],)).fetchone()[0]
        print(json.dumps(o, ensure_ascii=False))
        n += 1
        if n >= a.limit:
            break
    print(f"# {n} message(s)" + ("" if a.all else "; Trash / Spam / Drafts hidden (--all shows them)"), file=sys.stderr)
    return 0


# ------------------------------------------------------------------ export
def emlx_body(path):
    raw = open(path, "rb").read()
    nl = raw.index(b"\n")
    n = int(raw[:nl].strip())
    return raw[nl + 1:nl + 1 + n]


def recover(path):
    """AppleScript wrote Latin-1-decoded text as UTF-8; undo that."""
    return open(path, "rb").read().decode("utf-8").encode("latin-1")


def leaves(msg):
    return [p for p in msg.walk() if not p.is_multipart()]


def check_against_partial(full, partial):
    """Every part Mail kept locally must match; every part it dropped must now have bytes."""
    lf, lp = leaves(email.message_from_bytes(full)), leaves(email.message_from_bytes(partial))
    if len(lf) != len(lp):
        return f"part count differs ({len(lf)} vs {len(lp)} in the local store)"
    for i, (f, p) in enumerate(zip(lf, lp)):
        pf, pp = f.get_payload(decode=True) or b"", p.get_payload(decode=True) or b""
        if pp and pf != pp:
            return f"part {i} ({f.get_content_type()}) differs from the local store"
        if not pp and not pf and (p.get("X-Apple-Content-Length") or f.get_filename()):
            return f"part {i} ({f.get_filename() or f.get_content_type()}) is still empty: Mail has not downloaded it"
    return None


def describe(data):
    msg = email.message_from_bytes(data)
    hdr = lambda k: str(email.header.make_header(email.header.decode_header(msg.get(k, ""))))
    try:
        date = email.utils.parsedate_to_datetime(msg.get("Date")).isoformat()
    except Exception:
        date = None
    return {"message_id": (msg.get("Message-ID") or "").strip(), "date": date,
            "from": hdr("From"), "to": hdr("To"), "subject": hdr("Subject"),
            "attachments": [{"name": str(email.header.make_header(email.header.decode_header(p.get_filename()))),
                             "bytes": len(p.get_payload(decode=True) or b"")}
                            for p in leaves(msg) if p.get_filename()]}


def export_one(con, mid, out_dir):
    r = get_row(con, mid)
    acct, box = split_url(r["url"])
    path, full = stored(acct, mid)
    work = tempfile.mkdtemp(prefix="mail_eml_")
    try:
        p1, p2 = os.path.join(work, "a.txt"), os.path.join(work, "b.txt")
        res = osa(as_export(acct, mid, [p1, p2]))
        if not res.startswith("OK"):
            return {"id": mid, "ok": False, "error": f"Mail could not hand over the message: {res[:200]}"}
        try:
            a, b = recover(p1), recover(p2)
        except (UnicodeError, OSError) as e:
            a = b = None
            as_err = f"AppleScript source not recoverable ({e})"
        if full:
            data = emlx_body(path)
            if a is None:
                how = f"local .emlx only ({as_err})"
            elif a == data:
                how = "local .emlx == AppleScript source"
            else:
                return {"id": mid, "ok": False, "error": "local .emlx and AppleScript source differ"}
        else:
            if a is None:
                return {"id": mid, "ok": False, "error": as_err}
            if a != b:
                return {"id": mid, "ok": False, "error": "two AppleScript reads differ"}
            if path:
                err = check_against_partial(a, emlx_body(path))
                if err:
                    return {"id": mid, "ok": False, "error": err + " — open the message in Mail once, then retry"}
                how = "AppleScript source x2, parts checked against the partial .emlx"
            else:
                how = "AppleScript source x2 (no local .emlx found)"
            data = a
        info = describe(data)
        if r["mid"] and info["message_id"] and r["mid"].strip("<>") != info["message_id"].strip("<>"):
            return {"id": mid, "ok": False, "error": "Message-ID in the file is not the one in Mail's index"}
        dest = os.path.join(out_dir, f"{mid}.eml")
        with open(dest, "wb") as fh:
            fh.write(data)
        return {"id": mid, "ok": True, "eml": dest, "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(), "verified": how,
                "account": acct, "mailbox": box, **info}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def cmd_export(a):
    con, names = db(), account_names()
    out_dir = os.path.abspath(os.path.expanduser(a.out)) if a.out else tempfile.mkdtemp(prefix="mail_eml_out_")
    os.makedirs(out_dir, exist_ok=True)
    rc = 0
    for mid in a.ids:
        o = export_one(con, mid, out_dir)
        if o.get("account"):
            o["account"] = names.get(o["account"], o["account"])
        rc |= 0 if o["ok"] else 1
        print(json.dumps(o, ensure_ascii=False))
    return rc


# ----------------------------------------------------------------- to read
def where_now(acct, message_id):
    """[(mailbox, [labels])] of this account's copies, per Mail's index."""
    q = BASE + " where g.message_id_header = ? and m.deleted = 0"
    out = []
    for r in db().execute(q, (message_id,)).fetchall():
        o = row_out(r, {})
        if o["account_id"] == acct:
            out.append(o)
    return out


def cmd_to_read(a):
    con = db()
    r = get_row(con, a.id)
    o = row_out(r, {})
    if in_to_read(o) and not in_inbox(o):
        print(json.dumps({"id": a.id, "to_read": True, "note": f"already in {TO_READ}"}))
        return 0
    if is_trashy(o["mailbox"]):
        die(f"message {a.id} is in {o['mailbox']}; not moved")
    res = osa(as_to_read(o["account_id"], a.id))
    if not res.startswith("OK"):
        print(json.dumps({"id": a.id, "to_read": False, "error": res[:200]}, ensure_ascii=False))
        return 1
    for _ in range(15):                      # Mail updates its index a moment after the move
        time.sleep(2)
        now = where_now(o["account_id"], r["mid"])
        if now and any(in_to_read(x) for x in now) and not any(in_inbox(x) for x in now):
            print(json.dumps({"id": a.id, "to_read": True, "message_id": r["mid"],
                              "note": "per Mail's local index; the server follows on Mail's next sync"},
                             ensure_ascii=False))
            return 0
    print(json.dumps({"id": a.id, "to_read": False, "message_id": r["mid"],
                      "error": "Mail accepted the move but its index does not show it in "
                               f"{TO_READ} and out of the inbox"}, ensure_ascii=False))
    return 1


def cmd_toread(a):
    con = db()
    names, off = enabled_accounts()
    rows = con.execute(BASE + """ where m.deleted = 0 and (mb.url like ? or exists (
        select 1 from labels l join mailboxes lb on lb.ROWID = l.mailbox_id
        where l.message_id = m.ROWID and lb.url like ?))""",
                       ("%/" + urllib.parse.quote(TO_READ), "%/" + urllib.parse.quote(TO_READ))).fetchall()
    seen, n = set(), 0
    for r in rows:
        o = row_out(r, names)
        if o["account_id"] not in names or not in_to_read(o) or is_trashy(o["mailbox"]):
            continue
        if (o["account_id"], o["message_id"]) in seen:
            continue
        seen.add((o["account_id"], o["message_id"]))
        read = con.execute("select read from messages where ROWID = ?", (r["id"],)).fetchone()[0]
        n += 1
        print(json.dumps({"id": o["id"], "account": o["account"], "date": o["date"], "read": bool(read),
                          "from": o["from"], "subject": o["subject"], "message_id": o["message_id"]},
                         ensure_ascii=False))
    print(f"# {n} message(s) in {TO_READ}" + (f"; disabled accounts not read: {', '.join(off)}" if off else ""),
          file=sys.stderr)
    return 0


# ------------------------------------------------------------------- trash
def cmd_trash(a):
    con = db()
    r = get_row(con, a.id)
    acct, box = split_url(r["url"])
    if is_trashy(box):
        print(json.dumps({"id": a.id, "trashed": True, "note": f"already in {box}"}))
        return 0
    if a.to_read:
        if not in_to_read(row_out(r, {})):
            die(f"--to-read: message {a.id} is not in {TO_READ}; nothing trashed")
    else:
        if not os.path.isfile(a.copy):
            die(f"--copy {a.copy} does not exist: file the message before trashing it")
        copy_mid = describe(open(a.copy, "rb").read())["message_id"].strip("<>")
        if not copy_mid or copy_mid != (r["mid"] or "").strip("<>"):
            die("--copy is not this message (Message-ID differs); nothing trashed")
    res = osa(as_trash(acct, a.id, first=TO_READ if a.to_read else "INBOX"))
    if not res.startswith("OK"):
        print(json.dumps({"id": a.id, "trashed": False, "error": res[:200]}, ensure_ascii=False))
        return 1
    q = ("select mb.url from messages m join mailboxes mb on mb.ROWID = m.mailbox "
         "join message_global_data g on g.ROWID = m.global_message_id where g.message_id_header = ?")
    where = []
    for _ in range(15):                      # Mail updates its index a moment after the move
        time.sleep(2)
        where = [split_url(u[0]) for u in db().execute(q, (r["mid"],)).fetchall()]
        mine = [b for ac, b in where if ac == acct]
        if mine and all(is_trashy(b) for b in mine):
            print(json.dumps({"id": a.id, "trashed": True, "from": res.split("\t")[-1], "now_in": mine,
                              "message_id": r["mid"],
                              "note": "per Mail's local index; the server follows on Mail's next sync"},
                             ensure_ascii=False))
            return 0
    print(json.dumps({"id": a.id, "trashed": False, "message_id": r["mid"],
                      "error": f"Mail accepted the delete but its index still shows {where}"}, ensure_ascii=False))
    return 1


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("inbox")
    i.add_argument("--account")
    f = sub.add_parser("find")
    f.add_argument("--subject"), f.add_argument("--from", dest="sender"), f.add_argument("--text")
    f.add_argument("--since"), f.add_argument("--until"), f.add_argument("--account")
    f.add_argument("--thread", type=int, help="every message in the same conversation as this id")
    f.add_argument("--all", action="store_true"), f.add_argument("--limit", type=int, default=20)
    e = sub.add_parser("export")
    e.add_argument("ids", nargs="+", type=int), e.add_argument("--out")
    t = sub.add_parser("trash")
    t.add_argument("id", type=int)
    g = t.add_mutually_exclusive_group(required=True)
    g.add_argument("--copy"), g.add_argument("--to-read", action="store_true")
    m = sub.add_parser("to-read")
    m.add_argument("id", type=int)
    sub.add_parser("toread")
    a = ap.parse_args()
    return {"inbox": cmd_inbox, "find": cmd_find, "export": cmd_export, "trash": cmd_trash,
            "to-read": cmd_to_read, "toread": cmd_toread}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
