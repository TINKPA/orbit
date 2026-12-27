#!/usr/bin/env python3
"""people.py: the Who of a unit, admin/people.html, as pointers into Apple Contacts.

A unit (project or area) answers When/What through its two ledgers. Who is
the third file, admin/people.html: one `ek-person` div per person or
organisation the unit involves. A div holds a POINTER (the card's iCloud
CardDAV UID), the name as it was when added, and the role in THIS unit.
Phone numbers, e-mails and addresses are never copied in: they stay on the
Contacts card. `list` resolves every pointer live.

The CardDAV UID (ZEXTERNALUUID) is the id iCloud uses and is the same on
every device of the account. The AppleScript `id` (ZUNIQUEID) is a
per-device row number that changes when a Mac is reinstalled: never store it.

Only stdlib. Reads a temporary COPY of the address book (with -wal/-shm,
else the read is stale; never opens the live file) and removes it on exit.
The root folder and which folders are units come from orbit.yaml.

  people.py find <text>                      cards matching a name/org/phone/email
  people.py add <home> <card-uid> --role R [--slug S] [--tag T] [--since D]
  people.py set <id> [--role R] [--since D] [--until YYYY-MM-DD] [--home H]
  people.py list <home> [--json]             resolve every pointer, live
  people.py check [<home> ...]               dangling pointers (default: all units)

<home> is a unit root, absolute or relative to the Orbit root
(10_Projects/<name>). Exit 0 ok, 1 not found / refused, 2 dangling found.
"""

import argparse
import contextlib
import datetime
import glob
import html
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orbit_config  # noqa: E402

CFG = orbit_config.load()
DOCS = CFG.root
AB_ROOT = os.path.expanduser(os.environ.get("ORBIT_ADDRESSBOOK")
                             or "~/Library/Application Support/AddressBook")
CJK = re.compile(r"[\u3400-\u9fff]")
TEMPLATE = os.path.join(orbit_config.SKILL_DIR, "references", "templates",
                        "admin", "people.html")


# ---- address book --------------------------------------------------------

@contextlib.contextmanager
def address_book():
    """Yield sqlite connections on temp copies of every address-book source."""
    dbs = sorted(glob.glob(os.path.join(AB_ROOT, "Sources", "*", "AddressBook-v22.abcddb")))
    with tempfile.TemporaryDirectory(prefix="people-ab-") as tmp:
        cons = []
        for i, db in enumerate(dbs):
            target = os.path.join(tmp, "ab%d.abcddb" % i)
            shutil.copy2(db, target)
            for sfx in ("-wal", "-shm"):
                if os.path.exists(db + sfx):
                    shutil.copy2(db + sfx, target + sfx)
            con = sqlite3.connect(target)
            con.row_factory = sqlite3.Row
            cons.append(con)
        try:
            yield cons
        finally:
            for c in cons:
                c.close()


def _display(r):
    first, middle, last = ((r[k] or "").strip() for k in ("ZFIRSTNAME", "ZMIDDLENAME", "ZLASTNAME"))
    org, nick = (r["ZORGANIZATION"] or "").strip(), (r["ZNICKNAME"] or "").strip()
    name = (last + middle + first) if CJK.search(first + last) else " ".join(p for p in (first, middle, last) if p)
    return name.strip() or org or nick


def load_cards():
    """{uid: card} for every card that has an iCloud UID, plus local-only cards under ''."""
    cards = {}
    with address_book() as cons:
        for con in cons:
            ent = con.execute("SELECT Z_ENT FROM Z_PRIMARYKEY WHERE Z_NAME='ABCDContact'").fetchone()
            if not ent:
                continue
            rows = con.execute(
                "SELECT Z_PK, ZEXTERNALUUID, ZFIRSTNAME, ZMIDDLENAME, ZLASTNAME, ZNICKNAME, "
                "ZORGANIZATION, ZJOBTITLE FROM ZABCDRECORD WHERE Z_ENT=?", (ent[0],)).fetchall()
            side = {"phones": {}, "emails": {}}
            for r in con.execute("SELECT ZOWNER, ZFULLNUMBER FROM ZABCDPHONENUMBER"):
                side["phones"].setdefault(r[0], []).append(r[1] or "")
            for r in con.execute("SELECT ZOWNER, ZADDRESS FROM ZABCDEMAILADDRESS"):
                side["emails"].setdefault(r[0], []).append(r[1] or "")
            for r in rows:
                name = _display(r)
                if not name:
                    continue
                uid = (r["ZEXTERNALUUID"] or "").strip()
                # Apple writes the CardDAV UID in either case; stored lower-case,
                # the same form personal-vault keeps in its icloud_uid handle.
                uid = uid.lower()
                first, last = (r["ZFIRSTNAME"] or "").strip(), (r["ZLASTNAME"] or "").strip()
                card = {"uid": uid, "name": name, "org": (r["ZORGANIZATION"] or "").strip(),
                        "nick": (r["ZNICKNAME"] or "").strip(),
                        # both name orders, so family-first and given-first spellings both match
                        "alt": " ".join([last + first, first + last, last + " " + first]),
                        "job": (r["ZJOBTITLE"] or "").strip(),
                        "phones": [p for p in side["phones"].get(r["Z_PK"], []) if p],
                        "emails": [e for e in side["emails"].get(r["Z_PK"], []) if e]}
                if uid:
                    cards.setdefault(uid, card)
                else:
                    cards.setdefault("", []).append(card)
    return cards


def _digits(s):
    return re.sub(r"\D", "", s)


# ---- people.html ---------------------------------------------------------

class _Parser(HTMLParser):
    """Collect ek-person divs: attrs, title (text before first child), body text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items, self._cur, self._depth, self._in_title = [], None, 0, False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self._cur is None:
            if tag == "div" and "ek-person" in (a.get("class") or "").split():
                self._cur = {"attrs": a, "title": "", "body": ""}
                self._depth, self._in_title = 1, True
            return
        if tag == "div":
            self._depth += 1
        self._in_title = False

    def handle_endtag(self, tag):
        if self._cur is not None and tag == "div":
            self._depth -= 1
            if self._depth == 0:
                c = self._cur
                c["title"] = " ".join(c["title"].split())
                c["body"] = " ".join(c["body"].split())
                self.items.append(c)
                self._cur = None

    def handle_data(self, data):
        if self._cur is not None:
            self._cur["title" if self._in_title else "body"] += data


def resolve_home(arg):
    p = os.path.abspath(os.path.expanduser(arg if arg.startswith(("/", "~")) else os.path.join(DOCS, arg)))
    rel = os.path.relpath(p, DOCS)
    if rel.startswith("..") or not CFG.match_home(rel) or not os.path.isdir(p):
        sys.exit("people: %s is not a unit root under %s" % (arg, DOCS))
    return p


def all_homes():
    return sorted(d for g in CFG.homes
                  for d in glob.glob(os.path.join(DOCS, g)) if os.path.isdir(d)
                  and os.path.relpath(d, DOCS) not in getattr(CFG, "group_dirs", ()))


def people_path(home):
    return os.path.join(home, "admin", "people.html")


def _read(p):
    """Text of p, or None when it is missing or this user may not read it
    (a unit shared from someone else's tree can hide its admin files)."""
    try:
        with open(p, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None
    except PermissionError:
        print(json.dumps({"skipped": os.path.relpath(p, DOCS), "why": "not readable"}),
              file=sys.stderr)
        return None


def read_people(home):
    txt = _read(people_path(home))
    if txt is None:
        return []
    parser = _Parser()
    parser.feed(txt)
    return parser.items


def home_tag(home):
    """The unit's tag: prefix of the init record's id (or of any id) in the ledgers."""
    for led in ("calendar.html", "reminder.html", "people.html"):
        txt = _read(os.path.join(home, "admin", led))
        if txt is not None:
            txt = re.sub(r"<!--.*?-->", "", txt, flags=re.S)
            m = re.search(r'\bid="([a-z0-9]+)-(?:project-|area-)?init-\d{8}"', txt) or \
                re.search(r'<div\b[^>]*\bid="([a-z0-9]+)-', txt)
            if m:
                return m.group(1)
    return None


def global_ids():
    ids = set()
    for home in all_homes():
        for led in ("calendar.html", "reminder.html", "people.html"):
            txt = _read(os.path.join(home, "admin", led))
            if txt is not None:
                txt = re.sub(r"<!--.*?-->", "", txt, flags=re.S)
                ids.update(re.findall(r'<div\b[^>]*\bid="([^"]+)"', txt))
    return ids


def skeleton(home, tag, path):
    """templates/admin/people.html with its placeholders filled."""
    css = ""
    if CFG.ledger_stylesheet:
        css = '<link rel="stylesheet" href="%s">' % os.path.relpath(
            CFG.ledger_stylesheet, os.path.dirname(path))
    txt = open(TEMPLATE, encoding="utf-8").read()
    for k, v in (("{{STYLESHEET_LINK}}", css),
                 ("{{NAME}}", html.escape(os.path.basename(home))),
                 ("{{TAG}}", tag)):
        txt = txt.replace(k, v)
    return txt


def slugify(name):
    s = re.sub(r"[^a-z0-9]+", "", name.lower())
    return s[:24]


# ---- commands ------------------------------------------------------------

def cmd_find(args):
    q = args.text.strip().lower()
    qd = _digits(q)
    cards = load_cards()
    hits = []
    for uid, c in cards.items():
        for card in (c if isinstance(c, list) else [c]):
            hay = " ".join([card["name"], card["org"], card["nick"], card["alt"]] + card["emails"]).lower()
            if q in hay or (len(qd) >= 4 and any(qd in _digits(p) for p in card["phones"])):
                hits.append(card)
    for c in hits:
        print(json.dumps({"uid": c["uid"] or None, "name": c["name"], "org": c["org"] or None,
                          "note": None if c["uid"] else "local-only card: no iCloud UID yet, cannot be pointed to"},
                         ensure_ascii=False))
    return 0 if hits else 1


def cmd_add(args):
    home = resolve_home(args.home)
    args.uid = args.uid.strip().lower()
    cards = load_cards()
    card = cards.get(args.uid)
    if not isinstance(card, dict):
        sys.exit("people: no card with iCloud UID %s (run `find`; a local-only card has none yet)" % args.uid)
    for it in read_people(home):
        if it["attrs"].get("data-card-uid") == args.uid:
            sys.exit("people: already here as %s — use `set` to change the role" % it["attrs"].get("id"))
    tag = args.tag or home_tag(home)
    if not tag:
        sys.exit("people: cannot infer the unit tag from the ledgers; pass --tag")
    did = "%s-%s" % (tag, args.slug or slugify(card["name"]) or "person")
    if did in global_ids():
        sys.exit("people: id %s already exists somewhere; pass --slug" % did)
    p = people_path(home)
    if not os.path.exists(p):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(skeleton(home, tag, p))
    today = datetime.date.today().isoformat()
    div = ('<div class="ek-person" id="%s" data-card-uid="%s"\n     data-since="%s" data-until="">\n'
           '  %s\n  <p>%s</p>\n</div>\n') % (did, args.uid, args.since or today,
                                            html.escape(card["name"]), html.escape(args.role))
    txt = open(p, encoding="utf-8").read()
    i = txt.rfind("</body>")
    if i < 0:
        sys.exit("people: %s has no </body>" % p)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(txt[:i] + div + txt[i:])
    os.replace(tmp, p)
    print(json.dumps({"ok": True, "id": did, "file": os.path.relpath(p, DOCS), "name": card["name"]},
                     ensure_ascii=False))
    return 0


def cmd_set(args):
    homes = [resolve_home(args.home)] if args.home else all_homes()
    for home in homes:
        p = people_path(home)
        if not os.path.exists(p):
            continue
        txt = open(p, encoding="utf-8").read()
        m = re.search(r'<div\b[^>]*\bid="%s"[^>]*>(.*?)</div>' % re.escape(args.id), txt, flags=re.S)
        if not m:
            continue
        block = m.group(0)
        new = block
        if args.since is not None:
            new = re.sub(r'data-since="[^"]*"', 'data-since="%s"' % args.since, new, count=1)
        if args.until is not None:
            new = re.sub(r'data-until="[^"]*"', 'data-until="%s"' % args.until, new, count=1)
        if args.role is not None:
            new = re.sub(r"<p>.*?</p>", "<p>%s</p>" % html.escape(args.role), new, count=1, flags=re.S)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(txt.replace(block, new, 1))
        os.replace(tmp, p)
        print(json.dumps({"ok": True, "id": args.id, "file": os.path.relpath(p, DOCS)}, ensure_ascii=False))
        return 0
    sys.exit("people: no ek-person with id %s" % args.id)


def resolved(home, cards):
    out = []
    for it in read_people(home):
        a = it["attrs"]
        card = cards.get(a.get("data-card-uid", "").lower())
        card = card if isinstance(card, dict) else None
        out.append({"id": a.get("id"), "name": card["name"] if card else it["title"],
                    "role": it["body"], "since": a.get("data-since") or None,
                    "until": a.get("data-until") or None,
                    "org": card["org"] if card else None, "job": card["job"] if card else None,
                    "phones": card["phones"] if card else [], "emails": card["emails"] if card else [],
                    "card": "ok" if card else "DANGLING (card deleted or UID changed)"})
    return out


def cmd_list(args):
    home = resolve_home(args.home)
    rows = resolved(home, load_cards())
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    else:
        for r in rows:
            gone = " (until %s)" % r["until"] if r["until"] else ""
            print("@%s  %s%s — %s" % (r["id"], r["name"], gone, r["role"]))
            extra = [x for x in [r["org"], r["job"]] + r["phones"] + r["emails"] if x]
            print("    " + (" · ".join(extra) if r["card"] == "ok" else r["card"]))
    return 0


def cmd_check(args):
    homes = [resolve_home(h) for h in args.homes] if args.homes else all_homes()
    cards, bad = load_cards(), 0
    for home in homes:
        for r in resolved(home, cards):
            if r["card"] != "ok":
                bad += 1
                print(json.dumps({"home": os.path.relpath(home, DOCS), "id": r["id"], "name": r["name"],
                                  "problem": r["card"]}, ensure_ascii=False))
    print(json.dumps({"ok": bad == 0, "dangling": bad}))
    return 2 if bad else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("find"); s.add_argument("text"); s.set_defaults(fn=cmd_find)
    s = sub.add_parser("add"); s.add_argument("home"); s.add_argument("uid")
    s.add_argument("--role", required=True); s.add_argument("--slug"); s.add_argument("--tag")
    s.add_argument("--since", help="YYYY-MM-DD, or YYYY-MM when only the month is known")
    s.set_defaults(fn=cmd_add)
    s = sub.add_parser("set"); s.add_argument("id"); s.add_argument("--role"); s.add_argument("--until")
    s.add_argument("--since"); s.add_argument("--home"); s.set_defaults(fn=cmd_set)
    s = sub.add_parser("list"); s.add_argument("home"); s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_list)
    s = sub.add_parser("check"); s.add_argument("homes", nargs="*"); s.set_defaults(fn=cmd_check)
    a = ap.parse_args()
    sys.exit(a.fn(a))


if __name__ == "__main__":
    main()
