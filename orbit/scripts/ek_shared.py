#!/usr/bin/env python3
"""ek_shared: which home an entry belongs to, and ledgers of shared homes.

Two problems, solved at the door (ek_put) so no caller has to remember them:

1. An entry written into the wrong home. `homes_vocab` is one YAML file that
   says what a home is for and which words claim an entry for it. Inserting an
   entry whose TITLE holds a claimed word into another home is refused, with
   the right ledger in the message. A deliberate exception carries
   data-here="<reason>" on the div.

2. A home shared by two people (household add-on). Its ledgers live in the
   owner's tree and are written by the owner's sync host only. A member's
   ek_put sees that the target sits on the shared mount, puts the request in
   the member's outbox (a folder inside the share), waits for the owner's
   drain, and prints the same verdict a local write would. The owner's drain
   applies a member's request only to homes shared read-write with them.

Member side needs `shared_mount` + `shared_outbox`; owner side
`member_outboxes`; both `homes_vocab`. Standard library only, so a member's
older ek_put can load it straight from the mount.
"""

import datetime
import glob
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ek_outbox  # noqa: E402
import orbit_config  # noqa: E402

WAIT = int(os.environ.get("EK_SHARED_WAIT", "240"))
LEDGERS = ("calendar.html", "reminder.html")
HERE = "data-here"
QUEUED = 5


class Refused(Exception):
    pass


# --------------------------------------------------------------------------
# homes and claims
# --------------------------------------------------------------------------

def load_homes(cfg):
    """[{path, about, claims}] from homes_vocab; [] when unset. A home that no
    longer exists (archived, renamed) claims nothing, and neither does one
    whose path was corrected to 99_Archives/: late entries elsewhere that
    name it stay where they are, while its calendar / list default still
    applies to the archive's own ledgers. A configured but unreadable file
    raises OSError/ValueError: the caller decides."""
    if not cfg.homes_vocab:
        return []
    tops = [t for t in (cfg.root, cfg.shared_mount) if t]
    rows = (orbit_config.read_file(cfg.homes_vocab) or {}).get("homes") or []
    return [{"path": str(r["path"]).strip("/"), "about": str(r.get("about") or ""),
             "claims": [] if str(r["path"]).strip("/").startswith("99_Archives/")
             else [str(c) for c in (r.get("claims") or [])],
             "calendar": str(r.get("calendar") or ""),
             "list": str(r.get("list") or "")}
            for r in rows if isinstance(r, dict) and r.get("path") and any(
                os.path.isdir(os.path.join(t, str(r["path"]))) for t in tops)]


def word_in(word, title):
    """Latin words match whole, case ignored; CJK has no word boundary."""
    if re.search(r"[^\x00-\x7f]", word):
        return word in title
    return re.search(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(word),
                     title, re.I) is not None


def home_default(cfg, home_rel, kind):
    """{attribute: value} a new entry of this home gets when its div names no
    calendar / list itself, so a shared home lands where both people look.
    A configured but unreadable homes_vocab raises (OSError / ValueError /
    KeyError): the caller decides whether that may pass."""
    try:
        home = next(h for h in load_homes(cfg) if h["path"] == home_rel)
    except StopIteration:
        return {}
    attr, val = (("data-calendar", home["calendar"]) if kind == "ek-event"
                 else ("data-list", home["list"]))
    return {attr: val} if val else {}


def claimed_by(homes, title):
    """[(home path, word)] of every home that claims this title."""
    out = []
    for h in homes:
        w = next((c for c in h["claims"] if word_in(c, title)), None)
        if w:
            out.append((h["path"], w))
    return out


def misfiled(homes, home_rel, item):
    """[(home, word)] when the entry belongs elsewhere, else []."""
    if (item["attrs"].get(HERE) or "").strip():
        return []
    hits = claimed_by(homes, item["title"])
    return [] if any(h == home_rel for h, _ in hits) else hits


def claim_error(item, home_rel, hits):
    led = LEDGERS[0] if item["kind"] == "ek-event" else LEDGERS[1]
    return ("%s: wrong home. %r belongs in %s, not %s. Put it there, with an "
            "id prefix of that home: `put %s/admin/%s`. If it really belongs "
            "here, add %s=\"<reason>\" to the div." % (
                item["attrs"].get("id"), hits[0][1],
                " or ".join(h for h, _ in hits), home_rel, hits[0][0], led, HERE))


# --------------------------------------------------------------------------
# member side: the shared mount
# --------------------------------------------------------------------------

def _under(path, top):
    p, t = os.path.realpath(path), os.path.realpath(top)
    return p.startswith(t + os.sep)


def shared_rel(cfg, path):
    """Path relative to the owner's root when `path` lies on the shared mount
    (directly or through a linked home), else None."""
    if not cfg.shared_mount or not _under(path, cfg.shared_mount):
        return None
    return os.path.relpath(os.path.realpath(path),
                           os.path.realpath(cfg.shared_mount))


def home_dirs(cfg):
    """Every home folder of this tree: (path relative to root, absolute)."""
    for pat in cfg.homes:
        for d in sorted(glob.glob(os.path.join(cfg.root, pat))):
            rel = os.path.relpath(d, cfg.root)
            if rel in getattr(cfg, "group_dirs", ()):
                continue                        # a group of areas, not a home
            if os.path.isdir(d) or os.path.islink(d):
                yield rel, d


def shared_ledgers(cfg):
    for rel, d in home_dirs(cfg):
        if shared_rel(cfg, d):
            for name in LEDGERS:
                p = os.path.join(d, "admin", name)
                if os.path.exists(p):
                    yield p


def find_shared(cfg, ek, div_id):
    """[(ledger, div text)] holding this id in the homes shared with us."""
    out = []
    for p in shared_ledgers(cfg):
        content = open(p, encoding="utf-8").read()
        span = ek.div_span(content, div_id)
        if span:
            out.append((p, content[span[0]:span[1]]))
    return out


def _abs(cfg, arg):
    p = os.path.expanduser(arg.strip())
    pre = os.path.relpath(cfg.root, os.path.expanduser("~")) + "/"
    if not pre.startswith("..") and p.startswith(pre):     # "Documents/20_…"
        p = p[len(pre):]
    return os.path.normpath(p if os.path.isabs(p) else os.path.join(cfg.root, p))


def _linked_but_gone(cfg, path):
    """True when the home is a link to the mount and the mount is down."""
    home = os.path.dirname(os.path.dirname(path)) \
        if path.endswith(".html") else path
    return os.path.islink(home) and not os.path.exists(home)


def _links_gone(cfg):
    """Homes linked to the mount whose target is unreachable right now."""
    return [rel for rel, d in home_dirs(cfg)
            if os.path.islink(d) and not os.path.exists(d)]


def send(cfg, ek, cmd, args, text, ids):
    """Queue one request in the member's outbox and wait for its receipt."""
    box = ek_outbox.Outbox(cfg.shared_outbox, cfg.outbox_stale_minutes)
    # the owner's drain writes status.json into the outbox; without it this
    # is not the share but the empty mount point under it, and a request
    # written there is hidden once the share mounts again
    if not os.path.isfile(os.path.join(cfg.shared_outbox, "status.json")):
        raise Refused("the shared outbox %s is not reachable (mount down?): "
                      "NOT written, try again in a few minutes"
                      % cfg.shared_outbox)
    try:
        rid, _ = box.enqueue(cmd, args, text)
    except OSError as e:
        raise Refused("cannot reach the shared outbox %s (%s): NOT written"
                      % (cfg.shared_outbox, e))
    ek.emit({"shared": "sent", "op": cmd, "ids": ids, "request": rid,
             "note": "a shared home: the owner's sync host writes it"})
    t0 = time.time()
    while time.time() - t0 < WAIT:
        state, rec = box.result(rid)
        if state in ("done", "failed") and rec and "ok" in rec:
            return report(ek, rid, state, rec)
        time.sleep(1)
    ek.emit({"shared": "waiting", "ok": None, "request": rid,
             "note": "NOT confirmed yet. Do not send it again; check "
                     "`status %s`" % rid, "warnings": box.health()})
    return QUEUED


def report(ek, rid, state, rec):
    for ln in rec.get("verdicts") or []:
        ek.emit({k: v for k, v in ln.items() if k != "ts"})
    if state == "done":
        ek.emit({"shared": "done", "ok": True, "request": rid})
        return 0
    ek.emit({"shared": "failed", "ok": False, "request": rid,
             "err": rec.get("error"), "written": bool(rec.get("verdicts"))})
    return 3 if rec.get("verdicts") else 1


_NAME_ERR = re.compile(r"^data-(list|calendar) .* not in ")


def check_put(cfg, ek, homes, home_rel, ledger_rel, text, exists, names=True):
    """Parse and check the divs of a put; their ids. names=False (the
    member's side) leaves the list / calendar names to the owner's drain,
    which checks them against the owner's own lists and calendars."""
    which = os.path.basename(ledger_rel)[:-5]
    items = ek.parse_divs(text or "")
    if not items:
        raise Refused("stdin holds no ek div")
    for it in items:
        errs = [e for e in ek.validate_item(it, which)
                if names or not _NAME_ERR.match(e)]
        if errs:
            raise Refused("%s: %s" % (it["attrs"].get("id"), "; ".join(errs)))
        hits = misfiled(homes, home_rel, it)
        if hits and not exists(it["attrs"]["id"]):
            raise Refused(claim_error(it, home_rel, hits))
    return [it["attrs"]["id"] for it in items]


def route(ek, argv, read, cfg=None):
    """Called by ek_put.main before it does anything itself.

    Returns (exit code, stdin text). Exit code None: not ours, go on locally
    (the text, when not None, is the stdin already consumed)."""
    cfg = cfg or orbit_config.load()
    args = [a for a in argv if a != "--no-sync"]
    cmd, args = (args[0], args[1:]) if args else ("", [])
    text = None
    try:
        if cmd == "homes" and not args:
            return print_homes(cfg, ek), None
        if cmd == "audit" and not args:
            return audit(cfg, ek), None
        if cmd == "status" and len(args) == 1 and cfg.shared_outbox:
            box = ek_outbox.Outbox(cfg.shared_outbox)
            state, rec = box.result(args[0])
            if state in ("done", "failed") and rec:
                return report(ek, args[0], state, rec), None
            if state == "pending":
                ek.emit({"status": "pending", "ok": None, "request": args[0]})
                return QUEUED, None
            return None, None
        if cmd == "put" and len(args) == 1:
            text = read()
            path = _abs(cfg, args[0])
            if _linked_but_gone(cfg, path):
                raise Refused("%s is a shared home and the mount is down: "
                              "NOT written" % args[0])
            home = os.path.dirname(os.path.dirname(path))
            rel = shared_rel(cfg, home)
            try:
                homes = load_homes(cfg)
            except (OSError, ValueError, KeyError) as e:
                homes = []
                ek.emit({"homes": "unavailable", "warn": "home check skipped "
                         "(%s)" % e})
            if rel is None:
                if homes:
                    home_rel = os.path.relpath(home, cfg.root)
                    items = ek.parse_divs(text or "")
                    for it in items:
                        hits = misfiled(homes, home_rel, it)
                        if hits and not ek.find_div(it["attrs"].get("id", "")):
                            raise Refused(claim_error(it, home_rel, hits))
                return None, text
            led = "%s/admin/%s" % (rel, os.path.basename(path))
            if os.path.basename(path) not in LEDGERS:
                raise Refused("not a ledger path: %s" % args[0])
            for it in ek.parse_divs(text or ""):
                a = it["attrs"]
                if it["kind"] == "ek-event" and (
                        (a.get("data-uid") and not a.get("data-start"))
                        or a.get("data-series-uid")) and not find_shared(
                            cfg, ek, a.get("id", "")):
                    # taking in by uid asks Apple on the machine that syncs
                    # the ledger: a shared home syncs on the owner's side,
                    # which cannot see this member's own calendars
                    raise Refused(
                        "%s: a hand-made event on your own calendar cannot be "
                        "taken into the shared home %s (it syncs on the "
                        "owner's side, which does not see your calendars). "
                        "Take it into one of your own homes with "
                        "data-here=\"<which shared home it is about>\", or move "
                        "the event to a calendar both people see (Family) "
                        "first: NOT written" % (a.get("id"), rel))
            ids = check_put(cfg, ek, homes, rel, led, text,
                            lambda i: bool(find_shared(cfg, ek, i)), names=False)
            mine = [i for i in ids if ek.find_div(i)]
            if mine:
                raise Refused("id %s already lives in one of your own ledgers"
                              % mine)
            return send(cfg, ek, cmd, [led], text, ids), text
        if cmd == "init" and len(args) == 1:
            rel = shared_rel(cfg, _abs(cfg, args[0]))
            return (None if rel is None else
                    send(cfg, ek, cmd, [rel], None, [])), None
        if cfg.shared_mount and args and cmd in ("get", "set", "append", "sync"):
            ids = args if cmd == "sync" else args[:1]
            if any(ek.find_div(i) for i in ids):
                return None, None
            hits = {i: find_shared(cfg, ek, i) for i in ids}
            if not all(hits.values()):
                gone = _links_gone(cfg)
                if gone:
                    raise Refused("shared homes are unreachable (%s), the entry "
                                  "may be there: NOT written, try again in a "
                                  "few minutes" % ", ".join(gone))
                return None, None               # unknown: the local error
            if cmd == "get":
                for p, div in hits[ids[0]]:
                    print(div)
                    print("<!-- %s -->" % os.path.relpath(p, cfg.root),
                          file=sys.stderr)
                return 0, None
            if cmd == "append":
                text = read()
                if not (text or "").strip():
                    raise Refused("nothing on stdin")
            return send(cfg, ek, cmd, args, text, ids), text
    except Refused as e:
        ek.emit({"put": cmd, "ok": False, "err": str(e)})
        return 1, text
    return None, text


# --------------------------------------------------------------------------
# owner side: what a member may touch
# --------------------------------------------------------------------------

def granted_homes(cfg, grants):
    """Homes shared read-write, from a TSV of `<relpath>\\t<rw|ro>[\\t…]`."""
    out = set()
    with open(grants, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) >= 2 and p[1] == "rw" and cfg.match_home(p[0]):
                out.add(p[0].strip("/"))
    return out


def check_scope(cfg, ek, granted, req):
    """Refuse a member's request outside the homes shared with them."""
    op, args = req["op"], req["args"]
    if not args or not all(isinstance(a, str) for a in args):
        raise Refused("malformed request")
    if op in ("put", "init"):
        p = _abs(cfg, args[0])
        ledgers = [p] if op == "put" else [os.path.join(p, "admin", "x")]
    else:
        ids = args if op == "sync" else args[:1]
        ledgers = []
        for i in ids:
            hits = [f for f, _ in ek.find_div(i)]
            if not hits:
                raise Refused("no div with id %r in a shared home" % i)
            ledgers += hits
    for led in ledgers:
        home = os.path.dirname(os.path.dirname(led))
        rel = os.path.relpath(home, cfg.root)
        real = os.path.realpath(led)
        if rel not in granted or not real.startswith(
                os.path.realpath(home) + os.sep) or os.path.relpath(
                os.path.realpath(home), os.path.realpath(cfg.root)) != rel:
            raise Refused("not in a home shared read-write with this member")


# --------------------------------------------------------------------------
# homes / audit
# --------------------------------------------------------------------------

def _about(d):
    """First line of prose in the home's CLAUDE.md or README.md."""
    for name in ("CLAUDE.md", "README.md"):
        try:
            lines = open(os.path.join(d, name), encoding="utf-8").read().splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for ln in lines:
            ln = ln.strip()
            if ln and ln[0] not in "#>|-*`<![" and not ln.startswith("---"):
                return ln[:140]
    return ""


def _homes_or_none(cfg, ek):
    """load_homes, or [] plus one line saying why when it cannot be read."""
    try:
        return load_homes(cfg), True
    except (OSError, ValueError, KeyError) as e:
        ek.emit({"homes": "unavailable", "ok": False,
                 "warn": "homes_vocab unreadable (%s): no claims checked" % e})
        return [], False


def print_homes(cfg, ek=None):
    """One line per active home: path, shared or not, what it is for."""
    homes, _ = _homes_or_none(cfg, ek) if ek else (load_homes(cfg), True)
    vocab = {h["path"]: h for h in homes}
    for rel, d in home_dirs(cfg):
        if rel.startswith("99_Archives/"):
            continue
        srel = shared_rel(cfg, d)
        v = vocab.get(srel or rel, {})
        print("%s%s | %s%s" % (
            rel, " [shared]" if srel else "", v.get("about") or _about(d),
            " | claims: " + ", ".join(v["claims"]) if v.get("claims") else ""))
    return 0


COPY = re.compile(r"(calendar|reminder) \d+\.html")
TWIN_SECONDS = 3600
GENERIC = set("the and for with from visit appointment meeting call lunch "
              "dinner follow".split())


def names_in(title):
    """What a title could share with another about the same event: its
    capitalised words of three letters or more (names, not "pts" or "with"),
    and the character pairs of its CJK runs."""
    out = set(w.lower() for w in re.findall(r"\b[A-Z][A-Za-z]{2,}", title)) - GENERIC
    for run in re.findall(r"[\u4e00-\u9fff]+", title):
        out.update(run[i:i + 2] for i in range(len(run) - 1))
    return out


def twins(events):
    """Pairs that start within an hour and share a name: probably one event
    written twice. `events`: [(start, home, id, title[, series])], series
    being the series entry an occurrence div belongs to (data-series).
    Two occurrences of one series are never a pair; a pair in one home
    counts only when one side is a series occurrence and the other a
    single event (the occurrence also written by hand); otherwise, as
    always, the two sit in different homes."""
    events = sorted(tuple(e) + (None,) * (5 - len(e)) for e in events)
    for i, a in enumerate(events):
        for b in events[i + 1:]:
            if b[0] - a[0] > TWIN_SECONDS:
                break
            if a[4] and a[4] == b[4]:
                continue
            if a[1] == b[1] and (a[4] is None) == (b[4] is None):
                continue
            if names_in(a[3]) & names_in(b[3]):
                yield a[:4], b[:4]


def conflict_copies(cfg, ek):
    """Numbered ledger copies the cloud made ("calendar 2.html"): [(path, ids
    the real ledger lacks)]. The loop never reads them."""
    for _, d in home_dirs(cfg):
        adm = os.path.join(d, "admin")
        for name in sorted(os.listdir(adm)) if os.path.isdir(adm) else []:
            m = COPY.fullmatch(name)
            if m:
                ids = []
                for p in (os.path.join(adm, name),
                          os.path.join(adm, m.group(1) + ".html")):
                    ids.append([i["attrs"].get("id") for i in ek.parse_divs(
                        open(p, encoding="utf-8").read())]
                        if os.path.exists(p) else [])
                yield (os.path.relpath(os.path.join(adm, name), cfg.root),
                       [i for i in ids[0] if i not in ids[1]])


def gone_from_calendar(log_path, tail=4 << 20):
    """Ids the last finished reverse or full run reported reverse-missing
    with a stored uid (Apple had it once and no longer does). Push runs
    interleave in the log, so lines are counted only while such a run is
    open; a run still going, or one that failed, does not count."""
    try:
        with open(log_path, "rb") as fh:
            fh.seek(max(0, os.fstat(fh.fileno()).st_size - tail))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    last, cur = [], None
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        run, mode = r.get("run"), r.get("mode")
        if mode in ("reverse", "full") and run == "start":
            cur = []
        elif mode in ("reverse", "full") and run in ("ok", "fail", "crash"):
            if cur is not None and run == "ok":
                last = cur
            cur = None
        elif (cur is not None and r.get("action") == "reverse-missing"
              and r.get("uid") and r.get("id") not in cur):
            cur.append(r.get("id"))
    return last


def token_trouble(log_path, tail=4 << 20):
    """{"token-missing": [ids], "intake-conflict": [ids]} from the last
    finished push or full run: adopted events whose token did not stick
    (stamped again each push), and divs whose uid names an event carrying
    another entry's token (the same event taken in twice, e.g. by both
    sides of a household)."""
    want = ("token-missing", "intake-conflict")
    try:
        with open(log_path, "rb") as fh:
            fh.seek(max(0, os.fstat(fh.fileno()).st_size - tail))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return {}
    last, cur = {}, None
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        run, mode = r.get("run"), r.get("mode")
        if mode in ("push", "full") and run == "start":
            cur = {}
        elif mode in ("push", "full") and run in ("ok", "fail", "crash"):
            if cur is not None and run == "ok":
                last = cur
            cur = None
        elif cur is not None and r.get("action") in want and r.get("id"):
            ids = cur.setdefault(r["action"], [])
            if r["id"] not in ids:
                ids.append(r["id"])
    return last


def series_catchup_problems(cfg):
    """The last daily series catch-up's state when it left problems."""
    try:
        with open(os.path.join(cfg.state_dir, "series-catchup.json"),
                  encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    return st if isinstance(st, dict) and st.get("problems") else None


def audit(cfg, ek):
    """Live entries whose title another home claims, and conflict copies of a
    ledger: exit 1 when any. Also reported, as notes: events that look
    written twice, and a home whose claims match none of its own entries."""
    (homes, vocab_ok), n = _homes_or_none(cfg, ek), 0
    events, titles = [], {}
    paths = [os.path.join(d, "admin", name) for rel, d in home_dirs(cfg)
             if not rel.startswith("99_Archives/") for name in LEDGERS]
    for p in paths:
        if not os.path.exists(p):
            continue
        d = os.path.dirname(os.path.dirname(p))
        rel = shared_rel(cfg, d) or os.path.relpath(d, cfg.root)
        for it in ek.parse_divs(open(p, encoding="utf-8").read()):
            a = it["attrs"]
            titles.setdefault(rel, []).append(it["title"])
            if a.get("data-deleted") or a.get("data-completed"):
                continue
            start = a.get("data-start") or ""
            if "T" in start and not a.get("data-series-uid"):
                # a series entry is the rule, not an event: its first
                # occurrence has its own div
                try:
                    events.append((datetime.datetime.fromisoformat(
                        start.replace("Z", "+00:00")).timestamp(), rel,
                        a.get("id") or "", it["title"],
                        a.get("data-series") or None))
                except ValueError:
                    pass                        # the loop reports a bad date
            hits = misfiled(homes, rel, it)
            if hits:
                n += 1
                ek.emit({"audit": "misfiled", "ok": False, "id": a.get("id"),
                         "title": it["title"], "in": rel,
                         "belongs": [h for h, _ in hits]})
    copies = list(conflict_copies(cfg, ek))
    for p, lost in copies:
        ek.emit({"audit": "conflict-copy", "ok": False, "file": p,
                 "ids_only_in_copy": lost})
    pairs = list(twins(events))
    for a, b in pairs:
        ek.emit({"audit": "maybe-twice", "ids": [a[2], b[2]],
                 "titles": [a[3], b[3]], "in": [a[1], b[1]],
                 "note": "same event in two homes? keep one"})
    for h in homes:
        own = titles.get(h["path"])
        if own and h["claims"] and not any(
                word_in(c, t) for c in h["claims"] for t in own):
            ek.emit({"audit": "dead-claims", "home": h["path"],
                     "claims": h["claims"], "note": "no title in this home "
                     "holds any of them: the check cannot catch anything"})
    gone = gone_from_calendar(getattr(getattr(ek, "ek_sync", ek), "LOG_PATH", ""))
    if gone:
        ek.emit({"audit": "gone-from-calendar", "ids": gone,
                 "note": "the last finished reverse run found these events "
                 "gone from Calendar; the loop leaves them alone. Deleted on "
                 "purpose: set data-deleted. Lost: clear data-uid and sync"})
    trouble = token_trouble(getattr(getattr(ek, "ek_sync", ek), "LOG_PATH", ""))
    if trouble.get("token-missing"):
        ek.emit({"audit": "token-missing", "ids": trouble["token-missing"],
                 "note": "adopted events whose ek: token was gone again in "
                 "the last push (stamped again each run). An invitation: the "
                 "organiser's side should hold it; retire this entry"})
    if trouble.get("intake-conflict"):
        ek.emit({"audit": "intake-conflict", "ids": trouble["intake-conflict"],
                 "note": "the event these divs name carries another entry's "
                 "token: one event taken in twice. Keep one entry; retire the "
                 "other with data-deleted (the event stays: the loop never "
                 "deletes an item another machine's ledger owns)"})
    sc = series_catchup_problems(cfg)
    if sc:
        ek.emit({"audit": "series-catchup", "date": sc["date"],
                 "problems": sc["problems"],
                 "note": "the last daily series catch-up could not do these "
                 "(references/ek.md, Series): a series gone from Calendar is "
                 "re-pointed with its new uid or retired with data-deleted"})
    bad = n + len(copies) + (not vocab_ok)
    ek.emit({"audit": "end", "ok": bad == 0, "misfiled": n,
             "conflict_copies": len(copies), "maybe_twice": len(pairs),
             **({} if vocab_ok else {"claims_checked": False})})
    return 1 if bad else 0
