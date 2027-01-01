#!/usr/bin/env python3
"""ek_list: read-only listing of open ek-reminders across every home.

Reads the ledgers under the configured homes on this machine (a synced copy
is fine for listing; read the live div with `ek_put.py get <id>` before
acting on it). Never writes anything.

  ek_list.py list            open reminders due today or overdue (default)
  ek_list.py all             every open reminder, soonest first; those
                             without a date last
  ek_list.py state <state>   open reminders in one state (deadline,
                             scheduled, next, waiting, someday)
  ek_list.py find <words>    match id, title or home; accepts a pasted
                             title or `ek:<id>`
  ek_list.py show <id>       one reminder: home, ledger, due, body
  --json                     JSON lines instead of a table

Exit: 0 ok (also when nothing matches) · 1 `show` id not found · 2 usage.
"""

import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ek_shared  # noqa: E402
import ek_states  # noqa: E402
import ek_sync  # noqa: E402  (parsing only; EventKit is never imported here)


def due_of(attrs):
    try:
        d = json.loads(attrs.get("data-due") or "{}")
        return datetime.datetime(int(d["year"]), int(d["month"]), int(d["day"]),
                                 int(d.get("hour", 23)), int(d.get("minute", 59)))
    except (ValueError, KeyError, TypeError):
        return None


def open_reminders():
    root = ek_sync.CFG.root
    out = []
    # discover() leaves out homes linked from the household mount, because
    # the owner's loop syncs them; for listing they count like any other
    paths = list(ek_sync.discover())
    try:
        paths += [p for p in ek_shared.shared_ledgers(ek_sync.CFG)
                  if os.path.abspath(p) not in paths]
    except OSError as e:
        print(json.dumps({"unreadable": "shared homes", "err": str(e)}),
              file=sys.stderr)
    for path in paths:
        if not path.endswith("reminder.html"):
            continue
        try:
            items = ek_sync.extract(path)
        except (OSError, SystemExit) as e:
            print(json.dumps({"unreadable": path, "err": str(e)}), file=sys.stderr)
            continue
        for it in items:
            a = it["attrs"]
            if it["kind"] != "ek-reminder" or a.get("data-completed") or a.get("data-deleted"):
                continue
            home = os.path.relpath(os.path.dirname(os.path.dirname(path)), root)
            out.append({"id": a["id"], "title": it["title"], "home": home,
                        "ledger": os.path.relpath(path, root), "due": due_of(a),
                        "state": ek_states.state_of(a),
                        "list": ek_states.list_for(ek_sync.CFG, a)
                        or ek_sync.CFG.reminder_list,
                        "body": it["body"]})
    far = datetime.datetime.max
    out.sort(key=lambda r: (r["due"] or far, r["id"]))
    return out


def show(rows, as_json):
    for r in rows:
        due = r["due"].strftime("%Y-%m-%d %H:%M") if r["due"] else "-"
        if as_json:
            print(json.dumps(dict(r, due=None if not r["due"] else due), ensure_ascii=False))
        else:
            print(f"{due:16}  {r['state'] or '-':9}  {r['id']:40}  {r['home']}  {r['title']}")


def main(argv):
    as_json = "--json" in argv
    args = [a for a in argv if a != "--json"]
    cmd = args[0] if args else "list"
    rows = open_reminders()
    if cmd == "list":
        end = datetime.datetime.combine(datetime.date.today(), datetime.time.max)
        show([r for r in rows if r["due"] and r["due"] <= end], as_json)
    elif cmd == "all":
        show(rows, as_json)
    elif cmd == "state" and len(args) == 2 and args[1] in ek_states.STATES:
        show([r for r in rows if r["state"] == args[1]], as_json)
    elif cmd == "find" and len(args) > 1:
        q = " ".join(args[1:]).strip()
        q = q[3:] if q.startswith("ek:") else q
        ql = q.lower()
        show([r for r in rows if ql == r["id"].lower() or ql in r["title"].lower()
              or ql in r["home"].lower() or ql in r["id"].lower()], as_json)
    elif cmd == "show" and len(args) == 2:
        hit = [r for r in rows if r["id"] == args[1]]
        if not hit:
            print(json.dumps({"id": args[1], "found": False}))
            return 1
        r = hit[0]
        if as_json:
            show(hit, True)
        else:
            show(hit, False)
            print(f"ledger: {r['ledger']}")
            if r["body"]:
                print(r["body"])
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
