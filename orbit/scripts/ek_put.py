#!/usr/bin/env python3
"""ek_put: the one door through which a ledger changes.

Ledgers (<home>/admin/reminder.html, <home>/admin/calendar.html) are written
on one machine only, the sync host, where the sync loop reads them. With the
default `sync_host: local` that is this machine. With a remote sync host,
run this script there (`ek_put_command` in orbit.yaml, e.g. over ssh):
two machines writing one cloud-synced file race each other.

  ek_put.py put 20_Areas/Example_Area/admin/reminder.html <<'EOF'
  <div class="ek-reminder" id="example-foo-20260101" ...>Title</div>
  EOF

Subcommands:

  get <id>                     print the current div (never trust a local copy)
  put <ledger> [--place <slug>]
                               stdin = one or more divs; upsert by id. Missing ledger
                               (and admin/) is created from the skeleton.
                               --place (or data-place="<slug>" on an event) fills
                               data-structuredLocation from the place book
  append <id>                  stdin = <p>…</p> (bare text is wrapped); goes
                               before the div's closing tag, i.e. body only
  set <id> data-x=v [...]      patch attributes on one div (data-uid refused)
  move <home> <id> [<id> ...]  put these entries into that home's ledger as they
                               are (same id, same Apple item); not for series
  init <home>                  create both ledgers of a project/area if missing;
                               after a home was renamed or moved, set the title
                               and stylesheet link of its ledgers right
  sync <id> [...]              run the push and wait for these ids
  drain                        sync host only: apply the outbox (see below)
  status [<request id>]        outbox health, or the receipt of one request
  homes                        every active home: what it is for, what it claims
  audit                        live entries sitting in a home that is not theirs
  untracked [--since D] [--until D] [--all-calendars]
                               read-only: hand-made Apple events no ledger holds
                               (no ek: token, uid in no div), one JSON line each,
                               a series once; default 2 years back to 1 ahead
  catchup [<series id> ...]    write the occurrences of every series entry (or
                               these) that happened up to yesterday, each once;
                               the scheduled reverse job runs it once a day
  split --check <series id>    read-only: the singles carrying its token and
                               the series occurrences Apple still has
  split --repair-place <series id>
                               give singles without a place the one the split
                               backup names (place only), then --check
  split --restore <spec.json>  re-make lost single events from a restore
                               spec and bind each to its (existing) div
  split --mirror <series id>   its bound divs get data-alarms / place as
                               Apple has them (ledger only)
  split <series id> [...]      the Apple series becomes one single event per
                               occurrence, each bound to its div; then the
                               series is removed (backup first). ek_split.py
  roll [<series id> ...]       keep one year of single events ahead for every
                               split series without an end; daily by itself

Taking a hand-made event in: put a NEW ek-event div with data-uid="<uid from
untracked>". Allowed only when that uid names exactly one non-recurring Apple
event in an allowed calendar, with no ek: token, and no div holds it; its
start, end and calendar are set from Apple. The loop stamps the token over
the user's notes and keeps their title, time, alarms and place
(data-adopted). Any other data-uid is refused.

Taking a recurring series in: put a NEW ek-event div with
data-series-uid="<uid from untracked>" (an id with no date, a title, a body).
Put fills data-sync="no", data-recurrence, data-start/-end (the first
occurrence) and data-calendar from Apple, and the catch-up then writes one
record-only div per past occurrence (id <series id>-YYYYMMDD, data-series,
data-occurrence). Nothing is written to Apple until `split <series id>`
replaces the Apple series with one single event per occurrence, each bound
to its div (data-uid, data-adopted); the entry gets data-split.
references/ek.md, "Series".

Filled in on put: an event's place from the book (`places_vocab`); a timed
event with no end gets `default_event_minutes` and a body line saying so;
one ending when it starts (a deadline) is kept, with `"warn": "zero-length"`.
Refused: a place not in the book. Warned, never refused: a location with no
address (a video visit has none); a new event on the same day as another
live event, in any home this machine sees, at the same place or with a name
in common (`"warn": "same-day"`).

Every write except init/get then runs the push (`ek_sync.py --push`) and
waits for it, printing one verdict per id. The push runs as a child process,
or, when `push_job` is set in orbit.yaml, as that launchd job, followed
through <state_dir>/ek-sync.log. --no-sync skips it (batch several puts, then
`sync`).

Ledger paths are absolute, ~-prefixed, or relative to `root`.

Outbox (`outbox` in orbit.yaml): on a machine that is not the sync host,
put/append/set/init/sync are checked here, then queued as one request file in
the outbox instead of being refused; the sync host applies them with `drain`
(run by a launchd job watching the folder) and files a receipt in done/ or
failed/. A queued write prints `"queued": <request id>` and exits 5: it is not
done until `status <request id>` shows `"ok": true`. See ek_outbox.py.

Wrong home, shared home: before anything else ek_shared.py checks that the
title is not claimed by another home (`homes_vocab`), and sends writes for a
home on the household mount to its owner. See references/ek.md, section 7.

Output: JSON lines on stdout, also appended to <state_dir>/ek-put.log.
Exit: 0 ok · 1 rejected / not found · 2 not the sync host · 3 sync failed or
timed out · 4 written but the push could not be started (run `sync <id>`)
· 5 queued in the outbox, not yet applied.
"""

import datetime
import errno
import functools
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ek_outbox  # noqa: E402
import ek_shared  # noqa: E402
import ek_split  # noqa: E402
import ek_states  # noqa: E402
import ek_sync  # noqa: E402
import ek_untracked  # noqa: E402
import place  # noqa: E402
from ek_sync import (ALLOWED_CALENDARS, KIND_BY_LEDGER, UID_ATTR,  # noqa: E402
                     EkParser, _write_inplace, find_div_tag, set_tag_attrs)

CFG = ek_sync.CFG
ROOT = CFG.root
PUSH_JOB = ("gui/%d/%s" % (os.getuid(), CFG.push_job)) if CFG.push_job else ""
PUT_LOG = os.environ.get("EK_PUT_LOG") or os.path.join(
    CFG.state_dir, "ek-put.log")
LEDGER_RE = re.compile(r"^(.+)/admin/(reminder|calendar)\.html$")
SYNC_TIMEOUT = int(os.environ.get("EK_PUT_SYNC_TIMEOUT", "180"))
# until a push run starts after our write, kick again this often: launchd
# ignores a kick while the job is still running (even after it logged its
# end), so one lost kick must not cost the whole timeout
REKICK_SECONDS = 10
# written by the loop only (data-uid also by an intake put, see intake())
SYSTEM_ATTRS = (UID_ATTR, ek_sync.LEGACY_UID_ATTR, ek_sync.ADOPTED_ATTR)
# a series entry (data-series-uid) and its occurrences (data-series: the
# series entry's id; data-occurrence: the slot Apple made it for). Written by
# put (the uid) and the catch-up; `set` never changes them
SERIES_UID, SERIES, OCCURRENCE = "data-series-uid", "data-series", "data-occurrence"
SERIES_FIELDS = (SERIES_UID, SERIES, OCCURRENCE)
# on a series entry: the day its Apple series became single events, one per
# occurrence (ek_put.py split); written by split only
SPLIT = "data-split"
SPLIT_ON_INTAKE = True      # a series taken in is split at once (tests: off)
DATE_TAIL = re.compile(r"-\d{8}$")
SERIES_YEARS = 2            # how far back a catch-up looks (untracked's window)
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
OUTBOX = (ek_outbox.Outbox(CFG.outbox, CFG.outbox_stale_minutes)
          if CFG.outbox else None)
INSTANT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?([+-]\d{2}:\d{2}|Z)$")

_log_fh = None


def emit(obj):
    global _log_fh
    obj = {"ts": datetime.datetime.now().astimezone().isoformat(
        timespec="seconds"), **obj}
    line = json.dumps(obj, ensure_ascii=False)
    print(line, flush=True)
    if _log_fh is None and os.path.isdir(os.path.dirname(PUT_LOG)):
        _log_fh = open(PUT_LOG, "a", encoding="utf-8")
    if _log_fh:
        _log_fh.write(line + "\n")
        _log_fh.flush()


def locked(fn):
    """Run a ledger change under the write lock (see ek_sync.ledger_lock)."""
    @functools.wraps(fn)
    def inner(*a, **k):
        with ek_sync.ledger_lock():
            return fn(*a, **k)
    return inner


class Reject(Exception):
    """A refused write. Always reported, never silent (same rule as ek_sync)."""


def host_guard():
    """'direct' on the sync host; 'queue' off it when an outbox is set;
    otherwise refuse (exit 2)."""
    if CFG.is_sync_host() or os.environ.get("EK_PUT_FORCE"):
        return "direct"
    if OUTBOX is not None:
        return "queue"
    host = socket.gethostname().split(".")[0]
    emit({"put": "refused", "ok": False, "host": host,
          "err": "ledgers are written on the sync host (%s) only; run this "
                 "through `%s …` (EK_PUT_FORCE=1 overrides when the sync host "
                 "is offline)" % (CFG.sync_host, CFG.ek_put_command)})
    sys.exit(2)


# --------------------------------------------------------------------------
# ledgers
# --------------------------------------------------------------------------

def _root_rel(arg):
    """Accept a path written relative to $HOME (`Documents/10_Projects/...`
    when root is ~/Documents) instead of rejecting a correct path."""
    a = arg.strip()
    home = os.path.realpath(os.path.expanduser("~"))
    rel = os.path.relpath(os.path.realpath(ROOT), home)
    if not rel.startswith(".."):
        prefix = rel.rstrip("/") + "/"
        if a.startswith(prefix):
            return a[len(prefix):]
    return a


def _abs(arg):
    p = os.path.expanduser(_root_rel(arg))
    if not os.path.isabs(p):
        p = os.path.join(ROOT, p)
    return os.path.normpath(p)


def resolve_ledger(arg):
    """(abs path, home folder name, 'reminder'|'calendar') for a ledger path
    given absolute, ~-prefixed, or relative to root (or $HOME)."""
    p = _abs(arg)
    rel = os.path.relpath(p, ROOT)
    m = LEDGER_RE.match(rel)
    if not m or not CFG.match_home(m.group(1)):
        why = m and CFG.new_area_error(m.group(1))
        if why:
            raise Reject(why)
        raise Reject("not a ledger path: %s (want <home>/admin/reminder.html|"
                     "calendar.html under %s, homes %s)" % (arg, ROOT, CFG.homes))
    _check_home(m.group(1), must_exist=True)
    return p, os.path.basename(m.group(1)), m.group(2)


def _check_home(rel, must_exist):
    """Refuse a home named with the wrong case, one that was archived, and,
    when must_exist, one that does not exist. `init` may run before a new
    home's folder has synced to this machine, so it only gets the first two."""
    parent, name = os.path.split(os.path.join(ROOT, rel))
    try:
        names = os.listdir(parent)
    except OSError:
        names = []
    if name in names:
        return
    same = [n for n in names if n.lower() == name.lower()]
    if same:
        raise Reject("no home %s: did you mean %s? (names are case-sensitive)"
                     % (rel, os.path.join(os.path.dirname(rel), same[0])))
    # an area out of a group is archived as <Group>_<Area>
    arch = os.path.join("99_Archives", "_".join(rel.split("/")[1:]))
    if not rel.startswith(arch) and os.path.isdir(os.path.join(ROOT, arch)):
        raise Reject("%s was archived: it is %s now. Write there only if the "
                     "entry belongs to the archive; NOT written" % (rel, arch))
    if must_exist:
        raise Reject("no home %s (create the folder first, then `init` it)"
                     % rel)


def resolve_home(arg):
    """abs path of a project/area root given absolute or relative to root."""
    p = _abs(arg)
    _check_new_area(p)
    if not CFG.match_home(os.path.relpath(p, ROOT)):
        raise Reject("not a project/area root: %s (homes %s under %s)"
                     % (arg, CFG.homes, ROOT))
    _check_home(os.path.relpath(p, ROOT), must_exist=False)
    return p


def _check_new_area(root):
    """Refuse the first ledger of an area that is not inside a listed group.
    An area that already keeps a ledger is left as it is."""
    if any(os.path.exists(os.path.join(root, "admin", w + ".html"))
           for w in ("reminder", "calendar")):
        return
    why = CFG.new_area_error(os.path.relpath(root, ROOT))
    if why:
        raise Reject(why)


def home_label(home):
    """'2026_Course_EX101' -> 'EX101'; an area keeps its folder name."""
    return home.split("_")[-1] if re.match(r"^\d{4}_", home) else home


_SKELETON = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{css}<title>{which} · {label}</title>
</head>
<body>
<h1>{label} · {which} ledger</h1>
{intro}

<!-- template (commented-out divs are never parsed; copy one and edit)
{template}
-->

</body>
</html>
"""

_INTRO = {
    "reminder": (
        "<p>One ek-reminder div per entry. <code>data-uid</code> is written by "
        "the sync loop; never edit it. Done: set <code>data-completed</code> to "
        "YYYY-MM-DD and the loop ticks the Apple reminder off; a tick on the "
        "phone is written back here. Whichever side changes first wins.\n"
        "To stop an entry: add <code>data-deleted=\"YYYY-MM-DD\"</code>. "
        "<b>Never delete the div</b>: the loop would stop seeing it and the "
        "Apple item would stay forever.</p>"),
    "calendar": (
        "<p>One ek-event div per entry. <code>data-uid</code> is written by "
        "the sync loop; never edit it. For a non-recurring event Apple Calendar "
        "owns the time: a drag there is written back into <code>data-start</code> "
        "/ <code>data-end</code> / <code>data-calendar</code>.\n"
        "To stop an entry: add <code>data-deleted=\"YYYY-MM-DD\"</code>. "
        "<b>Never delete the div</b>: the loop would stop seeing it and the "
        "Apple item would stay forever.</p>"),
}

_TEMPLATE = {
    "reminder": (
        '<div class="ek-reminder" id="{slug}-example-20260101" data-state="deadline"\n'
        '     data-due=\'{{"year":2026,"month":1,"day":1,"hour":23,"minute":59}}\'\n'
        '     data-completed="">\n'
        '  Imperative title\n'
        '</div>'),
    "calendar": (
        '<div class="ek-event" id="{slug}-example-20260101"\n'
        '     data-start="2026-01-01T19:00:00-08:00" data-end="2026-01-01T20:00:00-08:00"\n'
        '     data-calendar="{calendar}">\n'
        '  Descriptive title\n'
        '\n'
        '  <p>The body goes under the title, always inside p.</p>\n'
        '</div>'),
}


def _css_link(path):
    """<link> to the configured ledger stylesheet, relative to the ledger."""
    if not CFG.ledger_stylesheet:
        return ""
    href = os.path.relpath(CFG.ledger_stylesheet, os.path.dirname(path))
    return '<link rel="stylesheet" href="%s">\n' % href


def skeleton(home, which, path=""):
    label = home_label(home)
    slug = re.sub(r"[^a-z0-9]+", "", label.lower()) or "home"
    cal = CFG.calendar_for(path) if path else ek_sync.DEFAULT_CAL
    return _SKELETON.format(which=which, label=label, intro=_INTRO[which],
                            css=_css_link(path) if path else "",
                            template=_TEMPLATE[which].format(slug=slug,
                                                             calendar=cal))


def ensure_ledger(path, home, which):
    """Create the ledger from the skeleton if missing. True if created."""
    if os.path.exists(path):
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _write_inplace(path, skeleton(home, which, path))
    return True


def read_ledger(path, _wait=10):
    try:
        return open(path, encoding="utf-8").read()
    except OSError as e:
        if e.errno == errno.EDEADLK and _wait:
            # a cold iCloud placeholder: ask for the bytes, wait, retry once
            subprocess.run(["brctl", "download", path], capture_output=True)
            for _ in range(_wait):
                time.sleep(1)
                try:
                    return open(path, encoding="utf-8").read()
                except OSError:
                    pass
        # A cold placeholder answers EDEADLK. Say so instead of overwriting
        # it with a skeleton.
        raise Reject("ledger unreadable (%s: %s) — a cold iCloud copy? "
                     "`brctl download` it first" % (type(e).__name__, e))


# --------------------------------------------------------------------------
# divs
# --------------------------------------------------------------------------

_DIV_TOKEN = re.compile(r"<div\b|</div\s*>", re.I)


def div_span(content, div_id):
    """(start, end) of the whole <div id=X>…</div>, or None when the id is
    absent or ambiguous (find_div_tag refuses 2+ hits on purpose)."""
    m = find_div_tag(content, div_id)
    if m is None:
        return None
    depth = 1
    for t in _DIV_TOKEN.finditer(content, m.end()):
        depth += 1 if t.group(0).lower().startswith("<div") else -1
        if depth == 0:
            return m.start(), t.end()
    return None


def id_count(content, div_id):
    return len(re.findall(r'<div\b[^>]*\bid="%s"' % re.escape(div_id), content))


def parse_divs(text):
    p = EkParser()
    p.feed(text)
    return p.items


def _json_attr(attrs, name, errs):
    v = attrs.get(name)
    if v is None or v == "":
        return None
    try:
        return json.loads(v)
    except ValueError as e:
        errs.append("%s is not valid JSON (%s)" % (name, e))


def _bad_moment(v, allow_month=False):
    """Why this data-start / data-end value cannot be read, or None. The
    shapes are checked by validate_item; this is the calendar check (no
    February 30th, no hour 25), the same parse the loop does."""
    try:
        if DATE_RE.match(v):
            datetime.date.fromisoformat(v)
        elif MONTH_RE.match(v):
            if not (allow_month and 1 <= int(v[5:]) <= 12):
                return "no such month"
        elif INSTANT_RE.match(v):
            datetime.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError as e:
        return str(e)
    return None


def _check_alarms(alarms, errs):
    if alarms is None:
        return
    if not isinstance(alarms, list) or not all(isinstance(a, dict) for a in alarms):
        errs.append("data-alarms must be a JSON list of objects")
        return
    for al in alarms:
        if "absoluteDate" in al:
            v = al["absoluteDate"]
            if not (isinstance(v, str) and INSTANT_RE.match(v)) or _bad_moment(v):
                errs.append("data-alarms absoluteDate %r: ISO8601 with offset" % (v,))
        elif "relativeOffset" in al:
            v = al["relativeOffset"]
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                errs.append("data-alarms relativeOffset %r: seconds, a number"
                            % (v,))
        else:
            errs.append("data-alarms entry needs absoluteDate or relativeOffset")


def _check_due(due, errs):
    if due is None:
        return
    if not (isinstance(due, dict) and {"year", "month", "day"} <= set(due)):
        errs.append("data-due needs year/month/day")
        return
    try:
        if not all(isinstance(due[k], int) and not isinstance(due[k], bool)
                   for k in due if k in ("year", "month", "day", "hour", "minute")):
            raise ValueError("numbers only")
        datetime.datetime(due["year"], due["month"], due["day"],
                          due.get("hour", 0), due.get("minute", 0))
    except (ValueError, TypeError) as e:
        errs.append("data-due %s: %s" % (json.dumps(due), e))


def list_errors(name):
    """Why data-list may not name this list; [] when it may (or names none).
    A state list is reached through data-state only: one field decides."""
    named = CFG.named_reminder_lists
    if not name or name in named:
        return []
    if name in CFG.reminder_states.values():
        return ["data-list %r is a state's list: say the state with %s "
                "(data-list is for %s)" % (name, ek_states.ATTR, list(named))]
    return ["data-list %r not in %s" % (name, list(named))]


def validate_item(it, which):
    """Reasons to refuse the div, [] when it may be written. Mirrors the
    checks the loop would fail it on, so a bad div never reaches the ledger."""
    a, errs = it["attrs"], []
    want = KIND_BY_LEDGER[which + ".html"]
    if it["kind"] != want:
        errs.append("%s belongs in %s.html, not %s.html (wrong-ledger)" % (
            it["kind"], "calendar" if it["kind"] == "ek-event" else "reminder",
            which))
    did = a.get("id", "")
    if not did:
        errs.append("div without id")
    elif not re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]*$", did):
        errs.append("id %r: letters, digits, - and _ only" % did)
    if not it["title"]:
        errs.append("empty title (text before the first <p> is the title)")
    for name in ("data-completed", "data-deleted"):
        v = a.get(name, "")
        if v and (not DATE_RE.match(v) or _bad_moment(v)):
            errs.append("%s must be YYYY-MM-DD or empty, got %r" % (name, v))
    for name in SYSTEM_ATTRS:
        if name in a and not a[name]:
            pass                                  # empty is harmless
    _check_alarms(_json_attr(a, "data-alarms", errs), errs)
    pri = a.get("data-priority")
    if pri and not (pri.isdigit() and 0 <= int(pri) <= 9):
        errs.append("data-priority %r: a number 0-9" % pri)
    loc = _json_attr(a, "data-structuredlocation", errs)
    if loc is not None and not (isinstance(loc, dict) and loc.get("title")):
        errs.append("data-structuredLocation needs at least a title")
    if a.get("data-place") and it["kind"] == "ek-reminder":
        errs.append("data-place is for events; a reminder has no place")
    elif a.get("data-place") and loc is None:
        errs.append("data-place %r was not filled in (place.py show %s)"
                    % (a["data-place"], a["data-place"]))
    if it["kind"] == "ek-reminder":
        if "data-due" in a and not a["data-due"].strip():
            errs.append("data-due is empty; null clears the date, "
                        "leaving it out changes nothing")
        _check_due(_json_attr(a, "data-due", errs), errs)
        if "data-start" in a:
            errs.append("a reminder has data-due, not data-start")
        errs += list_errors(a.get("data-list"))
        errs += ek_states.errors(a)
    else:
        start, end = a.get("data-start", "").strip(), a.get("data-end", "").strip()
        if not start:
            errs.append("an event needs data-start")
        elif not (DATE_RE.match(start) or MONTH_RE.match(start)
                  or INSTANT_RE.match(start)):
            errs.append("data-start %r: bare date, YYYY-MM, or ISO8601 with "
                        "offset" % start)
        if end and not (DATE_RE.match(end) or INSTANT_RE.match(end)):
            errs.append("data-end %r: bare date or ISO8601 with offset" % end)
        for name, v in (("data-start", start), ("data-end", end)):
            why = v and _bad_moment(v, allow_month=name == "data-start")
            if why:
                errs.append("%s %r: %s" % (name, v, why))
        if INSTANT_RE.match(start) and not end:
            errs.append("a timed event needs data-end")
        if DATE_RE.match(start) and INSTANT_RE.match(end):
            errs.append("all-day data-start with a timed data-end")
        cal = a.get("data-calendar")
        if cal and cal not in ALLOWED_CALENDARS:
            errs.append("data-calendar %r not in %s" % (cal, list(ALLOWED_CALENDARS)))
        if "data-location" in a:
            errs.append("events take data-structuredLocation, not data-location")
        if "data-list" in a:
            errs.append("data-list is for reminders; events take data-calendar")
        if ek_states.ATTR in a:
            errs.append("%s is for reminders" % ek_states.ATTR)
    errs += series_errors(it)
    return errs


def is_series_div(a):
    return bool(a.get(SERIES_UID, "").strip() or a.get(SERIES, "").strip())


def is_bound_occurrence(a):
    """An occurrence div of a split series: its own single Apple event."""
    return bool(a.get(SERIES, "").strip() and ek_sync.item_uid(a))


def series_errors(it):
    """A series entry and its occurrence divs are record-only and bind no
    Apple event (saving one occurrence would detach it from its series),
    until the series is split: then each occurrence div is bound to its own
    single event (data-uid) and syncs like any other."""
    a, errs = it["attrs"], []
    if not (is_series_div(a) or a.get(OCCURRENCE)):
        return errs
    if it["kind"] != "ek-event":
        return ["series fields are for calendar entries, not reminders"]
    if a.get(SPLIT) and not a.get(SERIES_UID, "").strip():
        errs.append("%s marks a series entry only" % SPLIT)
    if is_bound_occurrence(a):
        if (a.get("data-sync") or "").strip().lower() == "no":
            errs.append("an occurrence bound to its own event (data-uid) "
                        "syncs; retire it with data-deleted instead of "
                        'data-sync="no"')
        return errs
    sync = a.get("data-sync")
    # a series entry's data-sync is filled by put (series_intake); an
    # occurrence div must say it
    if (sync is not None or not a.get(SERIES_UID, "").strip()) and \
            (sync or "").strip().lower() != "no":
        errs.append('a series entry and its occurrences are record-only: '
                    'data-sync="no"')
    if ek_sync.item_uid(a):
        errs.append("data-uid and a series field never both: a series entry "
                    "stands for the whole series and binds no Apple event")
    if a.get(SERIES_UID, "").strip() and a.get(SERIES, "").strip():
        errs.append("data-series-uid (the series entry) and data-series (an "
                    "occurrence) never both")
    if a.get(SERIES_UID, "").strip() and DATE_TAIL.search(a.get("id", "")):
        errs.append("a series id carries no date (its occurrences get "
                    "<id>-YYYYMMDD)")
    return errs


# --------------------------------------------------------------------------
# what the writer fills in: the place, the end; same-day events elsewhere
# --------------------------------------------------------------------------

def _spelled(tag, updates):
    """updates keyed by the spelling the tag already uses for each name
    (data-structuredLocation is matched case-insensitively by the parser,
    but rewritten in place only under its own spelling)."""
    out = {}
    for k, v in updates.items():
        m = re.search(r"\b(%s)=" % re.escape(k), tag, re.I)
        out[m.group(1) if m else k] = v
    return out


def _places():
    if not CFG.places_vocab:
        raise Reject("data-place needs the place book (places_vocab in "
                     "orbit.yaml): NOT written")
    try:
        return place.load(CFG)
    except (OSError, ValueError) as e:
        raise Reject("place book %s unreadable (%s): NOT written"
                     % (CFG.places_vocab, e))


def place_location(slug, places=None):
    """data-structuredLocation JSON of a place in the book."""
    p = place.by_slug(places if places is not None else _places(), slug)
    if p is None:
        raise Reject("no place %r in %s: look it up with place.py find, or "
                     "resolve and add it (place.py resolve / add)"
                     % (slug, CFG.places_vocab))
    if not p["address"]:
        raise Reject("place %r has no address in the book" % slug)
    return place.location_json(p)


def default_end(start):
    t = datetime.datetime.fromisoformat(start.replace("Z", "+00:00"))
    return (t + datetime.timedelta(minutes=CFG.default_event_minutes)
            ).isoformat(timespec="seconds")


def length_note():
    """The body line of an event whose end the writer filled in."""
    m = CFG.default_event_minutes
    n = ("%d hour%s" % (m // 60, "" if m == 60 else "s")) if m % 60 == 0 \
        else "%d minutes" % m
    return "<p>End time not in the source; default %s.</p>" % n


def _same_instant(a, b):
    try:
        return (datetime.datetime.fromisoformat(a.replace("Z", "+00:00")) ==
                datetime.datetime.fromisoformat(b.replace("Z", "+00:00")))
    except ValueError:
        return False


def _add_note(text, div_id, note):
    span = div_span(text, div_id)
    if not span:
        return text
    div = text[span[0]:span[1]]
    close = div.rfind("</div")
    new = div[:close].rstrip() + "\n\n" + body_indent(div) + note + "\n" \
        + div[close:]
    return text[:span[0]] + new + text[span[1]:]


def fill_in(text, place_opt=None):
    """The stdin of a put with what the writer fills in itself. An event
    naming a place (data-place, or --place for every event on stdin) gets
    its data-structuredLocation from the book. A timed event with no end,
    gets default_event_minutes and a line saying so. One whose end the
    writer set equal to its start is a moment (a deadline): kept, warned. Running it twice changes nothing more."""
    items = parse_divs(text or "")
    if place_opt and not any(it["kind"] == "ek-event" for it in items):
        raise Reject("--place: no event on stdin (reminders have no place)")
    places = None
    for it in items:
        a, did = it["attrs"], it["attrs"].get("id")
        if not did or it["kind"] != "ek-event":
            continue
        upd, note = {}, None
        if place_opt and not a.get("data-place"):
            upd["data-place"] = place_opt
        slug = a.get("data-place") or place_opt
        if slug:
            places = places if places is not None else _places()
            upd["data-structuredLocation"] = place_location(slug, places)
        start = a.get("data-start", "").strip()
        end = a.get("data-end", "").strip()
        if a.get(UID_ATTR):
            pass                # taken in by uid: Apple gives the end (intake)
        elif INSTANT_RE.match(start) and not _bad_moment(start):
            if not end:
                upd["data-end"] = default_end(start)
                note = length_note()
            elif _same_instant(start, end) and not a.get("data-deleted"):
                emit({"warn": "zero-length", "id": did,
                      "note": "ends when it starts: right for a deadline; "
                              "anything else needs an end (or leave data-end "
                              "out for the default length)"})
        m = find_div_tag(text, did) if upd else None
        if m is None:
            continue                       # _isolate reports a bad div
        text = text[:m.start()] + set_tag_attrs(
            m.group(0), _spelled(m.group(0), upd)) + text[m.end():]
        if note:
            text = _add_note(text, did, note)
    return text


def same_day(text):
    """Warn (never refuse) when a new event shares its day with another
    live event, in any home this machine sees, at the same place or with a
    name in common: probably one event written twice."""
    items = [it for it in parse_divs(text or "") if it["kind"] == "ek-event"]
    if not items:
        return
    try:
        events = place.ledger_events(CFG, ROOT)
    except Exception as e:                       # a warning, never a stop
        emit({"warn": "same-day-unchecked", "err": "%s: %s" % (
            type(e).__name__, e)})
        return
    known = {b.get("id") for _, b, _ in events}
    for it in items:
        a, did = it["attrs"], it["attrs"].get("id")
        loc = place._loc(a)
        if loc and loc.get("title") and not loc.get("address") \
                and not a.get("data-deleted"):
            # warned, not refused: a video visit has a name and no address
            emit({"warn": "no-address", "id": did, "title": loc.get("title"),
                  "note": "a real place? name it from the book with "
                          "data-place=\"<slug>\" (place.py find / resolve / add)"})
        day = (a.get("data-start") or "")[:10]
        if did in known or a.get("data-deleted") or not DATE_RE.match(day) \
                or a.get(SERIES_UID):
            continue
        mine = a.get(SERIES) or None
        words = ek_shared.names_in(it["title"])
        addr = place.norm_address((place._loc(a) or {}).get("address"))
        for rel, b, title in events:
            if b.get("data-deleted") or (b.get("data-start") or "")[:10] != day:
                continue
            if b.get(SERIES_UID) or (mine and mine == b.get(SERIES)):
                continue                # a series rule, or the same series
            why = []
            if (a.get("data-place") and a.get("data-place") == b.get("data-place")) \
                    or (addr and addr == place.norm_address(
                        (place._loc(b) or {}).get("address"))):
                why.append("same place")
            common = words & ek_shared.names_in(title)
            if common:
                why.append("shared words: %s" % ", ".join(sorted(common)))
            if why:
                emit({"warn": "same-day", "id": did, "other": b.get("id"),
                      "home": rel, "title": title, "start": b.get("data-start"),
                      "why": "; ".join(why),
                      "note": "one event written twice? keep one and append "
                              "to it (references/ek.md, Before writing)"})


def ledgers():
    """Every ledger the loop scans (so id lookups see what it sees)."""
    return ek_sync.discover()


def find_div(div_id, exclude=None):
    """(path, content, span) of the one ledger holding div_id. Unreadable
    ledgers are reported, not fatal: the loop's duplicate-id check is the
    last line anyway."""
    hits = []
    for f in ledgers():
        if exclude and os.path.abspath(f) == os.path.abspath(exclude):
            continue
        try:
            c = open(f, encoding="utf-8").read()
        except OSError as e:
            emit({"kind": "source", "action": "unreadable", "file": f,
                  "ok": False, "err": "%s: %s" % (type(e).__name__, e)})
            continue
        if id_count(c, div_id):
            hits.append((f, c))
    return hits


def body_indent(div_text):
    """Indentation of the div's inner lines ('  ' in every real ledger).
    Measured after the opening tag ends: its attribute continuation lines
    are indented deeper and must not set the body's indent."""
    inner = div_text[div_text.find(">") + 1:]
    for line in inner.split("\n")[1:]:
        s = line.strip()
        if s and not s.startswith("</div"):
            return re.match(r"\s*", line).group(0)
    return "  "


def mark_for_push(ids):
    """Let the ledger win the next push for these ids (ek_sync.mark_pending).
    Called before the write: an edit the push would not know about could be
    read over by Apple's older value, so failing to record refuses the write."""
    try:
        ek_sync.mark_pending(ids)
    except OSError as e:
        raise Reject("cannot record the write for the push (%s): NOT written"
                     % e)


def push_fields(kind):
    """The fields Apple owns on an existing entry of this kind, where only a
    write through ek_put makes the ledger win the next push."""
    return ek_sync.PUSH_FIELDS if kind == "ek-event" \
        else ek_sync.REMINDER_PUSH_FIELDS


def push_fields_differ(old, new, kind="ek-event"):
    """True when a push would send something new for an existing entry."""
    norm = lambda v: (v or "").strip()  # noqa: E731
    return any(norm(old.get(f)) != norm(new.get(f)) for f in push_fields(kind))


# --------------------------------------------------------------------------
# the push job
# --------------------------------------------------------------------------

class NotSynced(Exception):
    """The ledger was written but the push could not be started."""


def kickstart():
    for attempt in (1, 2):
        r = subprocess.run(["launchctl", "kickstart", PUSH_JOB],
                           capture_output=True, text=True)
        if not r.returncode:
            return
        if attempt == 1:
            time.sleep(3)   # 125 = job mid-transition; one retry clears it
    raise NotSynced("launchctl kickstart failed: %s" % (r.stderr.strip() or
                                                       r.returncode))


def _new_lines(path, offset):
    try:
        if os.path.getsize(path) < offset:
            # the log was rotated (truncated in place) under us: start over;
            # sync_and_wait ignores lines older than its kickstart
            offset = 0
        with open(path, encoding="utf-8") as f:
            f.seek(offset)
            data = f.read()
    except OSError:
        return offset, []
    out = []
    for line in data.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return offset + len(data.encode("utf-8")), out


def _older_than(ln, when):
    try:
        return datetime.datetime.fromisoformat(ln["ts"]) < when
    except (KeyError, ValueError, TypeError):
        return False


def sync_and_wait(ids, timeout=None):
    """Run the push and wait for it; return (run_summary, {id: [lines]}).
    Without a push job the push is a child process; with one, see
    job_sync_and_wait."""
    if PUSH_JOB:
        return job_sync_and_wait(ids, timeout)
    return local_sync_and_wait(ids, timeout)


# how a push run can end; skip-not-sync-host is logged without a start line
ENDINGS = ("ok", "crash", "fail", "skip-locked", "skip-not-sync-host")


def _collect(lines, ids):
    """(summary, per_id) from the JSON lines of one push run."""
    per_id, unreadable, summary = {i: [] for i in ids}, [], None
    for ln in lines:
        if ln.get("action") == "unreadable":
            unreadable.append(ln.get("file"))
        if ln.get("id") in per_id:
            per_id[ln["id"]].append(ln)
        if ln.get("run") in ENDINGS:
            summary = dict(ln, unreadable=unreadable) if unreadable else ln
    return summary, per_id


def local_sync_and_wait(ids, timeout=None):
    """Single-machine mode: run `ek_sync.py --push` here and read its output."""
    timeout = timeout or SYNC_TIMEOUT
    cmd = CFG.sync_python() + [os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "ek_sync.py"), "--push"]
    env = dict(os.environ, EK_SYNC_TRIGGER="ek-put")
    emit({"sync": "start", "cmd": cmd[0], "ids": sorted(ids)})
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout, env=env)
    except OSError as e:
        raise NotSynced("cannot run the push (%s)" % e)
    except subprocess.TimeoutExpired:
        return None, {i: [] for i in ids}
    lines = []
    for line in r.stdout.splitlines():
        try:
            lines.append(json.loads(line))
        except ValueError:
            pass
    summary, per_id = _collect(lines, ids)
    if summary is None:
        summary = {"run": "fail", "mode": "push", "exit": r.returncode,
                   "err": (r.stderr.strip() or "no run summary")[-2000:]}
    return summary, per_id


def job_sync_and_wait(ids, timeout=None):
    """Kickstart the push job; follow the sync log until the run that started
    after our kickstart ends; return (run_summary, {id: [lines]}).

    launchd ignores a kickstart while the job is already running, and that
    running instance read the ledgers before our write. So we insist on a
    `run: start` newer than the kickstart and kick once more if the first
    run to end was an older one."""
    timeout = timeout or SYNC_TIMEOUT
    log = ek_sync.LOG_PATH
    offset = os.path.getsize(log) if os.path.exists(log) else 0
    t0 = time.time()
    kicked_at = datetime.datetime.now().astimezone()
    t0_wall = kicked_at - datetime.timedelta(seconds=5)
    kickstart()
    emit({"sync": "kickstart", "job": PUSH_JOB, "ids": sorted(ids)})
    seen_start, rekicked, per_id = False, False, {i: [] for i in ids}
    unreadable = []
    last_kick = time.time()
    while time.time() - t0 < timeout:
        time.sleep(1)
        if not seen_start and time.time() - last_kick >= REKICK_SECONDS:
            # kicked_at stays: any push that starts after our write reads it
            kickstart()
            last_kick = time.time()
            emit({"sync": "kickstart-again", "job": PUSH_JOB,
                  "why": "no push run has started since our write"})
        offset, lines = _new_lines(log, offset)
        for ln in lines:
            if _older_than(ln, t0_wall):
                continue    # replayed after a rotation, from before our kick
            if ln.get("run") == "skip-not-sync-host" and not _older_than(
                    ln, kicked_at - datetime.timedelta(seconds=2)):
                return ln, per_id       # the job refused to run here at all
            if ln.get("run") == "start" and ln.get("mode") == "push":
                try:
                    ts = datetime.datetime.fromisoformat(ln["ts"])
                    fresh = ts >= kicked_at - datetime.timedelta(seconds=2)
                except (KeyError, ValueError):
                    fresh = True
                if fresh:
                    seen_start = True
                    per_id = {i: [] for i in ids}
                    unreadable = []
                continue
            if seen_start and ln.get("action") == "unreadable":
                unreadable.append(ln.get("file"))
            if ln.get("id") in per_id and seen_start:
                per_id[ln["id"]].append(ln)
            if ln.get("run") in ENDINGS:
                if seen_start:
                    if unreadable:
                        ln = dict(ln, unreadable=unreadable)
                    return ln, per_id
                if ln.get("mode") == "list":
                    # a run that only answered a read-only question
                    # (ek_untracked.py) swallowed our kick: kick again, as
                    # often as that happens
                    kicked_at = datetime.datetime.now().astimezone()
                    kickstart()
                    last_kick = time.time()
                    emit({"sync": "kickstart-again", "job": PUSH_JOB,
                          "why": "the job answered a listing instead of pushing"})
                    continue
                if not rekicked:
                    # an older run just ended; ours has not started yet
                    rekicked = True
                    kicked_at = datetime.datetime.now().astimezone()
                    kickstart()
                    last_kick = time.time()
                    emit({"sync": "kickstart-again", "job": PUSH_JOB,
                          "why": "a push started before our write just ended"})
    return None, per_id


def report_sync(ids, summary, per_id):
    """Print the verdict per id. Exit 3 on a bad run; 0 otherwise."""
    ok, lines = judge(ids, summary, per_id)
    for ln in lines:
        emit(ln)
    if not ok:
        sys.exit(3)


def judge(ids, summary, per_id):
    """(ok, verdict lines) for these ids after one push run. Nothing is
    printed: report_sync prints, drain files the lines in receipts."""
    out = []
    if summary is None:
        out.append({"sync": "timeout", "ok": False, "ids": sorted(ids),
                    "err": "no push run ended within %ss — check `tail %s`%s"
                           % (SYNC_TIMEOUT, ek_sync.LOG_PATH,
                              " and `launchctl print %s`" % PUSH_JOB if PUSH_JOB
                              else "")})
        return False, out
    ok = summary.get("run") == "ok"
    for i in sorted(ids):
        lines = per_id.get(i, [])
        if not lines:
            # nothing to do for this id this round: a completed reminder is
            # not re-upserted, an already-ticked item gets no forward-completed,
            # a month-only record never syncs. Not a failure, but say it --
            # unless the run could not read some ledgers, in which case
            # silence proves nothing.
            if summary.get("unreadable"):
                out.append({"sync": "unverified", "id": i, "ok": False,
                            "err": "the push run could not read %s; this id "
                                   "was not checked" % summary["unreadable"]})
                ok = False
                continue
            out.append({"sync": "no-op", "id": i, "ok": True,
                        "note": "the push run did not mention this id"})
            continue
        bad = [l for l in lines if l.get("ok") is False]
        # an adopted hand-made event keeps its own time: a reschedule written
        # to the ledger did not reach Calendar, and the next reverse run would
        # put the old time back into the ledger
        stuck = [l for l in lines if l.get("action") == "push-skip-adopted"
                 and set(l.get("changed") or {}) & {"data-start", "data-end",
                                                    "data-calendar"}]
        v = {"sync": "verdict", "id": i, "ok": not (bad or stuck),
             "actions": [{k: l.get(k) for k in ("action", "ok", "err", "uid",
                                                "calendar", "changed", "list",
                                                "state", "moved")
                          if l.get(k) is not None} for l in lines]}
        if stuck:
            v["err"] = ("Calendar kept its time: this event was made by hand "
                        "and adopted, so the loop never moves it. If the owner "
                        "agrees the ledger may set its time and place, "
                        "`set <id> data-takeover=<today>` (its own text stays).")
        out.append(v)
        ok = ok and not (bad or stuck)
    out.append({"sync": summary.get("run"), "ok": ok,
                "mode": summary.get("mode"),
                "rejected": summary.get("rejected"),
                "deleted": summary.get("deleted"),
                "orphans": summary.get("orphans"),
                **({"err": summary["err"]} if summary.get("err") else {})})
    return ok, out


# --------------------------------------------------------------------------
# subcommands
# --------------------------------------------------------------------------

def cmd_get(div_id):
    hits = find_div(div_id)
    if not hits:
        raise Reject("no div with id %r in any ledger" % div_id)
    if len(hits) > 1:
        raise Reject("id %r is claimed by %d ledgers: %s" % (
            div_id, len(hits), sorted(f for f, _ in hits)))
    f, c = hits[0]
    span = div_span(c, div_id)
    if span is None:
        raise Reject("id %r appears more than once in %s" % (div_id, f))
    print(c[span[0]:span[1]])
    print("<!-- %s -->" % os.path.relpath(f, ROOT), file=sys.stderr)


def _isolate(text, it):
    """The exact text of this div in stdin. The writer finds divs again with a
    regex (find_div_tag), so it must read this one the way the parser did:
    id in double quotes, no raw '>' inside an attribute value."""
    did = it["attrs"].get("id", "")
    m, span = find_div_tag(text, did), div_span(text, did)
    seen = parse_divs(m.group(0) + "x</div>") if m else []
    if span is None or not seen or seen[0]["attrs"] != it["attrs"]:
        raise Reject("%s: cannot isolate the div: write id=\"…\" in double "
                     "quotes, each id once, and a '>' inside a value as &gt;"
                     % did)
    return text[span[0]:span[1]]


def _ids(content):
    return [i["attrs"].get("id") for i in parse_divs(content)]


# an update that leaves these out keeps the old value: where the entry lives
# is not changed by forgetting to repeat it
KEEP_WHERE = ("data-calendar", "data-list", ek_states.ATTR, ek_shared.HERE)


def _drop_attr(tag, name):
    return re.sub(r'\s+%s=(["\']).*?\1' % re.escape(name), "", tag, count=1,
                  flags=re.S | re.I)


def ask_apple(uids):
    """{uid: lookup} from Apple, the way the push reaches it (ek_untracked)."""
    try:
        return ek_untracked.ask({"kind": "lookup", "uids": sorted(uids)})["lookup"]
    except ek_untracked.Unanswered as e:
        raise Reject("cannot check the uid(s) in Apple Calendar (%s): NOT "
                     "written" % e)


def intake(ledger_arg, text):
    """Hand-made events taken in by their Apple uid (references/ek.md,
    "Taking in hand-made events"). A NEW ek-event div may carry data-uid
    when that uid names exactly one non-recurring Apple event, in an allowed
    calendar, with no ek: token, and no div anywhere holds it. Its
    data-start, data-end and data-calendar are then set from Apple, so the
    entry matches the event to the second. Anything else with a data-uid is
    refused: the loop writes that field. Returns the stdin to write."""
    items = parse_divs(text or "")
    want = {}
    held = None
    for it in items:
        a, did = it["attrs"], it["attrs"].get("id", "")
        uid = ek_sync.item_uid(a)
        if a.get(ek_sync.ADOPTED_ATTR) and not find_div(did):
            raise Reject("%s: data-adopted is written by the sync loop" % did)
        if not uid:
            continue
        if is_series_div(a):
            raise Reject("%s: data-uid and a series field never both: a "
                         "series entry stands for the whole series and binds "
                         "no Apple event" % did)
        old = find_div(did)
        if old:
            span = div_span(old[0][1], did)
            prev = parse_divs(old[0][1][span[0]:span[1]])[0]["attrs"] if span else {}
            if ek_sync.item_uid(prev) != uid:
                raise Reject("%s: data-uid is the loop's; an entry already in "
                             "a ledger is never bound to another event (now "
                             "%r). Retire it and take the event in under a "
                             "new id" % (did, ek_sync.item_uid(prev) or None))
            continue                            # the same uid carried over
        if it["kind"] != "ek-event":
            raise Reject("%s: data-uid on a new reminder; taking in by uid is "
                         "for calendar events only" % did)
        if a.get("data-recurrence", "").strip():
            raise Reject("%s: a recurring series cannot be taken in (the "
                         "ledger keeps one div per occurrence)" % did)
        if a.get("data-sync", "").strip().lower() == "no":
            raise Reject("%s: a record-only entry has no Apple event; leave "
                         "data-uid out" % did)
        if uid in want:
            raise Reject("uid %s given to two divs on stdin (%s, %s)"
                         % (uid, want[uid]["attrs"]["id"], did))
        if held is None:
            held = ek_untracked.ledger_uids()
        if uid in held:
            hid, hpath = held[uid]
            raise Reject("%s: uid %s is already held by %s in %s; one Apple "
                         "event, one entry" % (did, uid, hid,
                                               os.path.relpath(hpath, ROOT)))
        want[uid] = it
    if not want:
        return text
    found = ask_apple(want)
    for uid, it in want.items():
        did = it["attrs"]["id"]
        r = found.get(uid) or {}
        n = r.get("found")
        if r.get("err") or n is None:
            raise Reject("%s: Apple could not be asked about uid %s (%s)"
                         % (did, uid, r.get("err")))
        if n == 0:
            raise Reject("%s: no Apple event has uid %s (deleted, or its uid "
                         "changed: list again with `untracked`)" % (did, uid))
        if n > 1:
            raise Reject("%s: uid %s names %d Apple items (a series with "
                         "changed occurrences, or one invitation in two "
                         "calendars); not taken in by guess" % (did, uid, n))
        if r.get("token"):
            raise Reject("%s: the event with uid %s already carries ek:%s; "
                         "write to that entry instead" % (did, uid, r["token"]))
        if r.get("recurring"):
            raise Reject("%s: uid %s is a recurring series; series are not "
                         "taken in (references/ek.md, Taking in hand-made "
                         "events)" % (did, uid))
        ev = r.get("event") or {}
        if ev.get("invite"):
            # an attendee's change to the notes does not stick on the
            # server: the token would vanish and the organiser's side would
            # take the same event in again
            raise Reject("%s: uid %s is an invitation (someone else organised "
                         "it): the organiser's side takes it in, not this one"
                         % (did, uid))
        if ev.get("calendar") not in ALLOWED_CALENDARS:
            raise Reject("%s: the event sits in calendar %r, which the loop "
                         "does not write (%s)" % (did, ev.get("calendar"),
                                                  list(ALLOWED_CALENDARS)))
        m = find_div_tag(text, did)
        if m is None:
            raise Reject("%s: cannot isolate the div: write id=\"…\" in double "
                         "quotes" % did)
        a, filled = it["attrs"], {}
        apple = {"data-start": ev.get("start"), "data-end": ev.get("end"),
                 "data-calendar": ev.get("calendar"),
                 # alarms and place as Apple has them, so the entry mirrors
                 # the event and push has nothing to report on every run
                 "data-alarms": json.dumps(ev.get("alarms") or [],
                                           separators=(",", ":"))}
        loc = ev.get("location") or None
        if loc and (loc.get("title") or loc.get("text")):
            sl = {"title": loc.get("title") or loc.get("text")}
            if loc.get("address"):
                sl["address"] = loc["address"]
            if loc.get("lat") is not None and loc.get("lon") is not None:
                sl["lat"], sl["lon"] = loc["lat"], loc["lon"]
            apple["data-structuredLocation"] = json.dumps(sl, ensure_ascii=False)
        tag = m.group(0)
        for k, v in apple.items():
            if (a.get(k) or None) != v:
                filled[k] = {"div": a.get(k), "apple": v}
            if v:
                tag = set_tag_attrs(tag, _spelled(tag, {k: v}))
            else:
                tag = _drop_attr(tag, k)
        text = text[:m.start()] + tag + text[m.end():]
        emit({"put": did, "intake": uid, "calendar": ev.get("calendar"),
              "start": ev.get("start"), "apple_title": ev.get("title"),
              "filled": filled or None})
    return text


# --------------------------------------------------------------------------
# recurring series: one record-only entry per series, one per occurrence
# --------------------------------------------------------------------------

def _div_attrs(div_id):
    """The attrs of the one div with this id in any ledger, or None."""
    hits = find_div(div_id)
    if not hits:
        return None
    span = div_span(hits[0][1], div_id)
    found = parse_divs(hits[0][1][span[0]:span[1]]) if span else []
    return found[0]["attrs"] if found else {}


def _both_see():
    """Calendars both household members see: the defaults of the shared
    homes (homes.yaml calendar:), Family when none is named."""
    try:
        cals = {h["calendar"] for h in ek_shared.load_homes(CFG)
                if h.get("calendar")}
    except (OSError, ValueError, KeyError):
        cals = set()
    return cals or {"Family"}


def series_intake(text):
    """Series entries taken in by their Apple series uid (references/ek.md,
    "Series"). A div with data-series-uid is record-only and binds nothing
    in Apple: put checks that the uid names a recurring series in an
    allowed calendar that no other entry holds, then fills data-sync="no",
    data-recurrence, data-start / data-end (the first occurrence) and
    data-calendar from Apple. An entry already holding a series uid may be
    pointed at another one only when Apple no longer has the old uid.
    Returns (the stdin to write, ids of series entries to catch up)."""
    items = parse_divs(text or "")
    want, held = {}, None
    for it in items:
        a, did = it["attrs"], it["attrs"].get("id", "")
        uid = a.get(SERIES_UID, "").strip()
        if not uid:
            continue
        if it["kind"] != "ek-event":
            raise Reject("%s: data-series-uid on a reminder; a series is taken "
                         "in as a calendar entry" % did)
        if ek_sync.item_uid(a) or a.get(SERIES, "").strip():
            raise Reject("%s: data-series-uid and data-uid / data-series never "
                         "both: a series entry stands for the whole series and "
                         "binds no Apple event" % did)
        sync = a.get("data-sync")
        if sync is not None and sync.strip().lower() != "no":
            raise Reject('%s: a series entry is record-only (data-sync="no"): '
                         'saving one occurrence would detach it from its '
                         'series' % did)
        if DATE_TAIL.search(did):
            raise Reject("%s: a series id carries no date (its occurrences get "
                         "<id>-YYYYMMDD)" % did)
        old_uid = None
        prev = _div_attrs(did)
        if prev is not None:
            old_uid = prev.get(SERIES_UID, "").strip() or None
            if not old_uid:
                raise Reject("%s: already an entry that is not a series; take "
                             "the series in under a new id" % did)
            if old_uid == uid:
                continue                        # the same series, re-put
        if uid in want:
            raise Reject("series uid %s given to two divs on stdin (%s, %s)"
                         % (uid, want[uid][0]["attrs"]["id"], did))
        if held is None:
            held = ek_untracked.ledger_uids()
        if uid in held and held[uid][0] != did:
            hid, hpath = held[uid]
            raise Reject("%s: uid %s is already held by %s in %s; one series, "
                         "one entry" % (did, uid, hid,
                                        os.path.relpath(hpath, ROOT)))
        want[uid] = (it, old_uid)
    if not want:
        return text, []
    asked = set(want) | {o for _, o in want.values() if o}
    found = ask_apple(asked)
    new = []
    for uid, (it, old_uid) in want.items():
        did = it["attrs"]["id"]
        r = found.get(uid) or {}
        if r.get("err") or r.get("found") is None:
            raise Reject("%s: Apple could not be asked about uid %s (%s)"
                         % (did, uid, r.get("err")))
        if r["found"] == 0:
            raise Reject("%s: no Apple item has uid %s (deleted, or its uid "
                         "changed: list again with `untracked`)" % (did, uid))
        ser = r.get("series")
        if not ser or not ser.get("recurrence"):
            raise Reject("%s: uid %s is not a recurring series; a single event "
                         "is taken in with data-uid (references/ek.md, Taking "
                         "in hand-made events)" % (did, uid))
        if ser.get("calendar") not in ALLOWED_CALENDARS:
            raise Reject("%s: the series sits in calendar %r, which is not one "
                         "of %s" % (did, ser.get("calendar"),
                                    list(ALLOWED_CALENDARS)))
        if _vocab_on_mount() and ser.get("calendar") in _both_see():
            # a series entry binds nothing in Apple, so nothing there says it
            # was taken in; this side cannot read the owner's own ledgers.
            # A calendar both people see is the owner's side to take in.
            raise Reject("%s: the series sits in %r, which both people see: "
                         "the owner's side takes those in (one series, one "
                         "entry): NOT written" % (did, ser.get("calendar")))
        if old_uid:
            ro = found.get(old_uid) or {}
            if ro.get("found") != 0:
                raise Reject("%s: its series uid %s still names %s Apple "
                             "item(s); an entry is pointed at another series "
                             "only when Apple no longer has the old one"
                             % (did, old_uid, ro.get("found")))
        m = find_div_tag(text, did)
        if m is None:
            raise Reject("%s: cannot isolate the div: write id=\"…\" in double "
                         "quotes" % did)
        a, filled = it["attrs"], {}
        apple = series_fields(ser)
        tag = m.group(0)
        for k, v in apple.items():
            if (a.get(k) or None) != v:
                filled[k] = {"div": a.get(k), "apple": v}
            tag = set_tag_attrs(tag, _spelled(tag, {k: v})) if v \
                else _drop_attr(tag, k)
        text = text[:m.start()] + tag + text[m.end():]
        emit({"put": did, "series": uid, "calendar": ser.get("calendar"),
              "start": ser.get("start"), "recurrence": apple["data-recurrence"],
              "apple_title": ser.get("title"), "filled": filled or None,
              "repointed_from": old_uid})
        new.append(did)
    return text, new


def series_fields(ser):
    """A series entry's attributes as Apple has the series (its master)."""
    rules = ser.get("recurrence") or []
    return {"data-sync": "no",
            # one rule in practice; EventKit allows several
            "data-recurrence": " ".join(rules),
            "data-start": ser.get("start"), "data-end": ser.get("end"),
            "data-calendar": ser.get("calendar")}


def _today():
    return datetime.date.today()


def _years_back(day, n):
    try:
        return day.replace(year=day.year - n)
    except ValueError:                          # 29 February
        return day - datetime.timedelta(days=365 * n + 1)


def _midnight(day):
    return datetime.datetime.combine(day, datetime.time()).astimezone().timestamp()


def _epoch(v):
    """Epoch of a data-start / data-end value (a bare date: local midnight)."""
    v = (v or "").strip()
    if DATE_RE.match(v):
        return _midnight(datetime.date.fromisoformat(v))
    return ek_sync._instant(v)


def _occ_key(v):
    """data-occurrence as a comparable key: the date of an all-day slot,
    else the instant (so an offset written differently is the same slot)."""
    v = (v or "").strip()
    if DATE_RE.match(v):
        return v
    t = ek_sync._instant(v)
    return int(round(t)) if t is not None else v


def _occurrence_div(div_id, sid, o, title, here=None):
    import html
    attrs = [("data-sync", "no"), ("data-series", sid),
             ("data-occurrence", o["occurrence"]), ("data-start", o["start"])]
    if o.get("end"):
        attrs.append(("data-end", o["end"]))
    if o.get("calendar") in ALLOWED_CALENDARS:
        attrs.append(("data-calendar", o["calendar"]))
    if here:
        # the series sits in this home on purpose (ek_shared.HERE): so do
        # its occurrences, or audit calls each one misfiled
        attrs.append((ek_shared.HERE, here))
    esc = lambda v: html.escape(str(v), quote=True)  # noqa: E731
    first = " ".join('%s="%s"' % (k, esc(v)) for k, v in attrs[:3])
    rest = " ".join('%s="%s"' % (k, esc(v)) for k, v in attrs[3:])
    return ('<div class="ek-event" id="%s" %s\n     %s>\n  %s\n</div>'
            % (div_id, first, rest, html.escape(title, quote=False)))


def _occurrence_id(sid, o, taken):
    """<series id>-YYYYMMDD by the occurrence's real start; a second one
    that day adds its time (-HHMM), and a number if even that is taken."""
    base = "%s-%s" % (sid, o["start"][:10].replace("-", ""))
    if base not in taken:
        return base
    hhmm = "" if o.get("all_day") or len(o["start"]) < 16 else \
        o["start"][11:13] + o["start"][14:16]
    cand = "%s-%s" % (base, hhmm) if hhmm else "%s-2" % base
    n = 2
    while cand in taken:
        n += 1
        cand = "%s-%s-%d" % (base, hhmm, n) if hhmm else "%s-%d" % (base, n)
    return cand


def _ask_series(req):
    try:
        return ek_untracked.ask(req)
    except ek_untracked.Unanswered as e:
        raise Reject("no answer from Apple Calendar (%s): nothing written" % e)


def catchup(only=None, answer=None, out=None, today=None):
    """Write the occurrences of every live series entry (or the ids in
    `only`) that happened before today and are not in its ledger yet, each
    as a record-only div at its real start and end; follow Apple where it
    changed since (the series' rule, time or calendar; a written
    occurrence moved). Never writes one twice: an occurrence is known by
    its series and the slot Apple made it for (data-occurrence), checked
    again under the ledger lock. Reports, never guesses: a series whose uid
    Apple no longer has, an occurrence gone after it was written.

    `answer`: how Apple is asked (default the push-job route of `untracked`;
    the scheduled reverse job, which holds the Calendar grant itself, passes
    the store in-process). Returns 0, or 1 when something needs a look."""
    out = out or emit
    today = today or _today()
    entries, occs, taken = [], {}, set()
    for p in ledgers():
        if not p.endswith("calendar.html"):
            continue
        if ek_shared.shared_rel(CFG, p) is not None:
            continue    # a shared home: the owner's side writes it, not us
        try:
            found = ek_sync.extract(p)
        except (OSError, SystemExit) as e:
            out({"catchup": "unreadable", "ok": False, "file": p,
                 "err": str(e)})
            continue
        for it in found:
            a = it["attrs"]
            taken.add(a.get("id"))
            if a.get(SERIES_UID, "").strip() and not a.get("data-deleted") \
                    and not a.get(SPLIT):
                # a split series has no Apple series left: its occurrences
                # are single events of their own
                entries.append((p, a, it["title"]))
            if a.get(SERIES, "").strip():
                occs.setdefault(a[SERIES].strip(), {})[
                    _occ_key(a.get(OCCURRENCE))] = (p, a)
    if only:
        missing = set(only) - {a["id"] for _, a, _ in entries}
        if missing:
            raise Reject("no live series entry with id %s" % sorted(missing))
        entries = [e for e in entries if e[1]["id"] in set(only)]
    if not entries:
        out({"catchup": "end", "ok": True, "series": 0, "written": 0})
        return 0
    hi = _midnight(today)
    floor = _midnight(_years_back(today, SERIES_YEARS))
    lows = {a["id"]: max(floor, _epoch(a.get("data-start")) or floor)
            for _, a, _ in entries}
    reply = (answer or _ask_series)({
        "kind": "series", "uids": sorted({a[SERIES_UID].strip()
                                          for _, a, _ in entries}),
        "lo": min(lows.values()), "hi": hi})["series"]
    plans = {}               # ledger -> {"patch": [(id, attrs)], "new": [...]}
    bad = written = 0
    for p, a, title in entries:
        sid, uid = a["id"], a[SERIES_UID].strip()
        plan = plans.setdefault(p, {"patch": [], "new": []})
        r = reply.get(uid) or {}
        if r.get("found") is None:
            bad += 1
            out({"catchup": "series-unread", "ok": False, "series": sid,
                 "uid": uid, "err": r.get("err")})
            continue
        ser = r.get("series")
        if not r["found"] or not ser or not ser.get("recurrence"):
            bad += 1
            out({"catchup": "series-gone", "ok": False, "series": sid,
                 "uid": uid, "found": r["found"],
                 "note": "Apple has no series under this uid (deleted, or its "
                         "uid changed: `untracked` lists the new one; put the "
                         "entry again with that data-series-uid). Nothing "
                         "written for it"})
            continue
        want = series_fields(ser)
        changed = {k: v for k, v in want.items() if v and k != "data-sync"
                   and (a.get(k) or None) != v
                   and not (k == "data-calendar" and v not in ALLOWED_CALENDARS)}
        if changed:
            plan["patch"].append((sid, changed))
            out({"catchup": "series-updated", "ok": True, "series": sid,
                 "changed": {k: {"was": a.get(k), "now": v}
                             for k, v in changed.items()}})
        lo, have, seen, moved, new = lows[sid], occs.get(sid, {}), set(), 0, []
        for o in r.get("occurrences") or []:
            st = _epoch(o["start"])
            if st is None or st < lo or st >= hi:
                continue
            k = _occ_key(o["occurrence"])
            seen.add(k)
            if k in have:
                hp, ha = have[k]
                if ha.get("data-deleted"):
                    continue
                diff = {f: o[n] for f, n in (("data-start", "start"),
                                             ("data-end", "end"))
                        if o.get(n) and (ha.get(f) or None) != o[n]}
                if o.get("calendar") in ALLOWED_CALENDARS and \
                        ha.get("data-calendar") != o["calendar"]:
                    diff["data-calendar"] = o["calendar"]
                if diff:
                    plans.setdefault(hp, {"patch": [], "new": []})[
                        "patch"].append((ha["id"], diff))
                    moved += 1
                    out({"catchup": "occurrence-moved", "ok": True,
                         "series": sid, "div": ha["id"],
                         "changed": {f: {"was": ha.get(f), "now": v}
                                     for f, v in diff.items()}})
                continue
            div_id = _occurrence_id(sid, o, taken)
            taken.add(div_id)
            new.append((k, div_id, _occurrence_div(div_id, sid, o, title,
                                                     a.get(ek_shared.HERE))))
        for k, (hp, ha) in sorted(have.items(), key=lambda kv: str(kv[0])):
            st = _epoch(ha.get("data-start"))
            if not ha.get("data-deleted") and st is not None and lo <= st < hi \
                    and k not in seen:
                out({"catchup": "occurrence-gone", "ok": True, "series": sid,
                     "div": ha["id"], "note": "Apple no longer has this "
                     "occurrence (deleted after it was written); the div "
                     "stays. Not held? set data-deleted"})
        n_new = 0
        for k, div_id, text in new:
            errs = validate_item(parse_divs(text)[0], "calendar")
            if errs:
                bad += 1
                out({"catchup": "invalid", "ok": False, "series": sid,
                     "div": div_id, "err": "; ".join(errs)})
                continue
            plan["new"].append((sid, k, div_id, text))
            n_new += 1
        until = count = None
        try:
            rule = ek_sync.parse_rrule(want["data-recurrence"].split()[0])
            until, count = rule["until"], rule["count"]
        except (ValueError, IndexError):
            pass
        # COUNT=n: over once n occurrences have happened (a cancelled one
        # leaves it reading "not ended", which only costs a look)
        ended = (until is not None and until.timestamp() < hi) or (
            bool(count) and len(set(have) | seen) >= int(count))
        out({"catchup": "series", "ok": True, "series": sid, "uid": uid,
             "written": n_new,
             "moved": moved,
             "ended": bool(ended)})
    for p, plan in plans.items():
        written += _write_series_plan(p, plan, out)
    out({"catchup": "end", "ok": bad == 0, "series": len(entries),
         "written": written, "needs_a_look": bad})
    return 0 if bad == 0 else 1


@locked
def _write_series_plan(path, plan, out):
    """One read-change-write of one ledger: attribute patches, then the new
    occurrence divs, skipping any whose slot the ledger already holds
    (another run got there first)."""
    if not plan["patch"] and not plan["new"]:
        return 0
    content = read_ledger(path)
    present = set()
    for it in parse_divs(content):
        a = it["attrs"]
        if a.get(SERIES):
            present.add((a[SERIES].strip(), _occ_key(a.get(OCCURRENCE))))
    ids = set(_ids(content))
    expect = list(_ids(content))
    for div_id, upd in plan["patch"]:
        m = find_div_tag(content, div_id)
        if m is None:
            out({"catchup": "patch-skipped", "ok": False, "div": div_id,
                 "err": "div not found once in %s" % path})
            continue
        content = content[:m.start()] + set_tag_attrs(
            m.group(0), _spelled(m.group(0), upd)) + content[m.end():]
    chunks = []
    for sid, k, div_id, text in plan["new"]:
        if (sid, k) in present or div_id in ids:
            continue
        chunks.append(text)
        expect.append(div_id)
    if chunks:
        block = "\n\n".join(chunks)
        i = content.rfind("</body>")
        if i < 0:
            content = content.rstrip("\n") + "\n\n" + block + "\n"
        else:
            content = content[:i].rstrip("\n") + "\n\n" + block + "\n\n" \
                + content[i:]
    if sorted(_ids(content)) != sorted(expect):
        raise Reject("%s would not read back as the same entries plus the "
                     "new occurrences: NOT written" % path)
    _write_inplace(path, content)
    return len(chunks)


# --------------------------------------------------------------------------
# split: the Apple series becomes one single event per occurrence
# --------------------------------------------------------------------------

def _ask_split(req):
    try:
        return ek_untracked.ask(req)
    except ek_untracked.Unanswered as e:
        raise Reject(str(e))


def _split_window(a, today):
    """(lo, hi) epochs: from the first occurrence (however old: removing the
    series removes all of it, so every occurrence gets its single) to the
    series' end, or one year ahead for a series without one."""
    floor = _midnight(_years_back(today, SERIES_YEARS))
    lo = _epoch(a.get("data-start")) or floor
    rule = {}
    try:
        rule = ek_sync.parse_rrule(a.get("data-recurrence", "").split()[0])
    except (ValueError, IndexError):
        pass
    if rule.get("until") is not None:
        return lo, rule["until"].timestamp() + 1
    if rule.get("count"):
        return lo, _midnight(today + datetime.timedelta(days=3653))
    return lo, _midnight(today + datetime.timedelta(
        days=ek_split.AHEAD_DAYS + 1))


def _alarm_order(alarms):
    return sorted(alarms or [], key=lambda al: (
        "absoluteDate" in al, str(al.get("absoluteDate", "")),
        float(al.get("relativeOffset", 0) or 0)))


def _same_field(k, have, want):
    """A div's field against the mirrored value; alarms in any order."""
    if have == want:
        return True
    if have is None:
        # absent is not "none": a timed event without data-alarms gets
        # one alarm at its start
        return False
    if k == "data-alarms":
        try:
            return _alarm_order(json.loads(have or "[]")) == \
                _alarm_order(json.loads(want))
        except (ValueError, TypeError, AttributeError):
            return False
    return False


def _mirror_fields(alarms, loc):
    """data-alarms and data-structuredLocation as Apple has them (the form
    intake writes), so an adopted entry mirrors its event and push has
    nothing to report on it."""
    out = {}
    if alarms is not None:
        # EventKit hands an event's alarms back in no fixed order: one
        # canonical order, or every comparison would differ by chance
        out["data-alarms"] = json.dumps(_alarm_order(alarms),
                                        separators=(",", ":"))
    if loc and (loc.get("title") or loc.get("text")):
        sl = {"title": loc.get("title") or loc.get("text")}
        if loc.get("address"):
            sl["address"] = loc["address"]
        if loc.get("lat") is not None and loc.get("lon") is not None:
            sl["lat"], sl["lon"] = loc["lat"], loc["lon"]
        out["data-structuredLocation"] = json.dumps(sl, ensure_ascii=False)
    return out


def _bound_attrs(m, today):
    up = {UID_ATTR: m["uid"], ek_sync.ADOPTED_ATTR: today.isoformat(),
          "data-start": m["start"]}
    if m.get("end"):
        up["data-end"] = m["end"]
    if m.get("calendar") in ALLOWED_CALENDARS:
        up["data-calendar"] = m["calendar"]
    up.update(_mirror_fields(m.get("alarms"), m.get("location")))
    return up


def _bound_div(div_id, sid, occurrence, m, title, today, here=None):
    import html
    attrs = [("data-series", sid), ("data-occurrence", occurrence)]
    attrs += list(_bound_attrs(m, today).items())
    if here:
        attrs.append((ek_shared.HERE, here))
    esc = lambda v: html.escape(str(v), quote=True)  # noqa: E731
    first = " ".join('%s="%s"' % (k, esc(v)) for k, v in attrs[:2])
    rest = " ".join('%s="%s"' % (k, esc(v)) for k, v in attrs[2:])
    return ('<div class="ek-event" id="%s" %s\n     %s>\n  %s\n</div>'
            % (div_id, first, rest, html.escape(title, quote=False)))


@locked
def _write_split(path, sid, plan, made, title, here, today, mark=True):
    """One read-change-write: the existing occurrence divs bound (data-uid,
    data-adopted, no longer record-only), the new ones appended, the series
    entry marked SPLIT (`mark`; rolling adds divs only). A new slot the
    ledger already holds (another run got there first) is left out."""
    content = read_ledger(path)
    expect = list(_ids(content))
    present = {_occ_key(it["attrs"].get(OCCURRENCE)) for it in
               parse_divs(content) if it["attrs"].get(SERIES, "").strip() == sid}
    plan = [x for x in plan if not (x[2] and _occ_key(x[1]) in present)]
    by_id = {m["div_id"]: m for m in made}
    for div_id, occurrence, new in plan:
        m = by_id[div_id]
        if new:
            continue
        tag = find_div_tag(content, div_id)
        if tag is None:
            raise Reject("%s: div not found once in %s: NOT written"
                         % (div_id, path))
        t = _drop_attr(tag.group(0), "data-sync")
        t = set_tag_attrs(t, _spelled(t, _bound_attrs(m, today)))
        content = content[:tag.start()] + t + content[tag.end():]
    tag = find_div_tag(content, sid)
    if tag is None:
        raise Reject("%s: series entry not found once in %s: NOT written"
                     % (sid, path))
    if mark:
        content = content[:tag.start()] + set_tag_attrs(
            tag.group(0), {SPLIT: today.isoformat()}) + content[tag.end():]
    chunks = []
    for div_id, occurrence, new in plan:
        if new:
            if div_id in expect:
                raise Reject("%s already in %s: NOT written" % (div_id, path))
            chunks.append(_bound_div(div_id, sid, occurrence, by_id[div_id],
                                     title, today, here))
            expect.append(div_id)
    if chunks:
        block = "\n\n".join(chunks)
        i = content.rfind("</body>")
        if i < 0:
            content = content.rstrip("\n") + "\n\n" + block + "\n"
        else:
            content = content[:i].rstrip("\n") + "\n\n" + block + "\n\n" \
                + content[i:]
    for it in parse_divs(content):
        if it["attrs"].get("id") in by_id or it["attrs"].get("id") == sid:
            errs = validate_item(it, "calendar")
            if errs:
                raise Reject("%s: %s: NOT written" % (it["attrs"]["id"],
                                                     "; ".join(errs)))
    if sorted(_ids(content)) != sorted(expect):
        raise Reject("%s would not read back as the same entries plus the "
                     "new occurrences: NOT written" % path)
    _write_inplace(path, content)
    return [x[0] for x in plan]


def split_check(sid, answer=None, out=None, today=None):
    """Read-only: the events in Calendar carrying an ek:<sid>-* token, and
    the occurrences Apple still has of the series, over the split window.
    Writes nothing anywhere."""
    out = out or emit
    today = today or _today()
    a = _div_attrs(sid)
    if not a or not a.get(SERIES_UID, "").strip():
        raise Reject("no series entry with id %s" % sid)
    lo, hi = _split_window(a, today)
    r = (answer or _ask_split)({"kind": "split-check", "prefix": sid + "-",
                                "uid": a[SERIES_UID].strip(), "lo": lo,
                                "hi": hi})
    for t in r["tokens"]:
        out(dict({"check": "single", "series": sid}, **t))
    toks = [t["token"] for t in r["tokens"]]
    out({"check": "end", "ok": True, "series": sid,
         "singles": len(toks), "twice": sorted({t for t in toks
                                                 if toks.count(t) > 1}),
         "series_occurrences": r["series_occurrences"],
         "split": a.get(SPLIT)})
    return 0


def split_repair_place(sid, answer=None, out=None):
    """Give the singles of a split series their place back from the split's
    backup (<state_dir>/archive/<day>-series-split/<sid>.series.json), only
    where a single has none; time, title, notes and alarms are never
    written. Then the --check read-back."""
    out = out or emit
    ask = answer or _ask_split
    a = _div_attrs(sid)
    if not a or not a.get(SPLIT):
        raise Reject("%s is not a split series entry" % sid)
    path = os.path.join(ek_split.archive_dir(
        datetime.date.fromisoformat(a[SPLIT])), "%s.series.json" % sid)
    try:
        with open(path, encoding="utf-8") as f:
            backup = json.load(f)
    except (OSError, ValueError) as e:
        raise Reject("no split backup for %s (%s)" % (sid, e))
    where = {}
    for o in backup.get("occurrences") or []:
        loc = o.get("location") or {}
        if loc.get("text"):
            geo = (loc["lat"], loc["lon"]) if "lat" in loc and "lon" in loc \
                else None
            where[_occ_key(o.get("occurrence"))] = (loc["text"], geo)
    items = []
    for p in ledgers():
        if not p.endswith("calendar.html"):
            continue
        for it in ek_sync.extract(p):
            o = it["attrs"]
            if o.get(SERIES, "").strip() == sid and ek_sync.item_uid(o) \
                    and not o.get("data-deleted"):
                text, geo = where.get(_occ_key(o.get(OCCURRENCE)), (None, None))
                if text:
                    items.append({"div_id": o["id"], "uid": ek_sync.item_uid(o),
                                  "text": text, "geo": geo})
    if not items:
        raise Reject("%s: the backup names no place for its singles" % sid)
    try:
        r = ask({"kind": "split-place", "items": items})
    except Reject as e:
        r = {"ok": False, "places": [], "err": str(e)}
    counts = {}
    for x in r.get("places") or []:
        counts[x["place"]] = counts.get(x["place"], 0) + 1
        if x["place"] in ("error", "missing"):
            out(dict({"repair": "place", "ok": False, "series": sid}, **x))
    out({"repair": "end", "ok": bool(r.get("ok")), "series": sid,
         "backup": path, **counts, **({"err": r["err"]} if r.get("err")
                                       else {})})
    return split_check(sid, answer=answer, out=out) if r.get("ok") else 1


def _split_plan(sid, ask, out, today):
    """Everything split decides before it writes: the entry, its window,
    and one (div id, slot, new?) per occurrence that gets a single."""
    entry, occs, taken = None, {}, set()
    for p in ledgers():
        if not p.endswith("calendar.html"):
            continue
        try:
            found = ek_sync.extract(p)
        except (OSError, SystemExit) as e:
            raise Reject("%s unreadable (%s): nothing done" % (p, e))
        for it in found:
            a = it["attrs"]
            taken.add(a.get("id"))
            if a.get("id") == sid and a.get(SERIES_UID, "").strip():
                entry = (p, a, it["title"])
            if a.get(SERIES, "").strip() == sid:
                occs[_occ_key(a.get(OCCURRENCE))] = (p, a)
    if entry is None:
        raise Reject("no series entry with id %s" % sid)
    path, a, title = entry
    if ek_shared.shared_rel(CFG, path) is not None:
        raise Reject("%s sits in a shared home: the owner's side splits it"
                     % sid)
    if a.get("data-deleted"):
        raise Reject("%s is retired (data-deleted): nothing to split" % sid)
    if _vocab_on_mount() and a.get("data-calendar") in _both_see():
        raise Reject("%s sits in %r, which both people see: the owner's side "
                     "splits it" % (sid, a.get("data-calendar")))
    foreign = sorted({hp for hp, _ in occs.values() if hp != path})
    if foreign:
        raise Reject("%s has occurrence divs in another ledger (%s): move "
                     "them beside the series entry first" % (sid, foreign))
    uid = a[SERIES_UID].strip()
    if not re.search(r"\b(UNTIL|COUNT)=", a.get("data-recurrence", "")):
        why = ek_split.unrollable(a.get("data-recurrence", ""))
        if why:
            # a series without an end needs rolling; this rule cannot be
            # rolled, so it would run dry a year from now
            raise Reject("%s has no end and its rule cannot be rolled (%s): "
                         "not split" % (sid, why))
    lo, hi = _split_window(a, today)
    r = ask({"kind": "series", "uids": [uid], "lo": lo,
             "hi": hi})["series"].get(uid) or {}
    ser = r.get("series")
    if r.get("found") is None or not r["found"] or not ser \
            or not ser.get("recurrence"):
        if a.get(SPLIT) and r.get("found") == 0:
            raise Reject("%s was split on %s already" % (sid, a[SPLIT]))
        raise Reject("%s: Apple has no series under uid %s (%s): nothing done"
                     % (sid, uid, r.get("err") or "found %s" % r.get("found")))
    if ser.get("invite"):
        raise Reject("%s: someone else organised this series (an "
                     "invitation): never split" % sid)
    plan, skipped, seen, resume = [], [], set(), {}
    for o in r.get("occurrences") or []:
        k = _occ_key(o["occurrence"])
        seen.add(k)
        if k in occs:
            ha = occs[k][1]
            if ha.get("data-deleted"):
                skipped.append({"div": ha["id"], "slot": o["occurrence"],
                                "why": "data-deleted: it did not happen"})
                continue
            if ek_sync.item_uid(ha):
                # bound by an earlier run that stopped before the removal:
                # its single is checked and confirmed with the rest
                resume[ha["id"]] = ek_sync.item_uid(ha)
                continue
            plan.append((ha["id"], o["occurrence"], False))
        else:
            div_id = _occurrence_id(sid, o, taken)
            taken.add(div_id)
            plan.append((div_id, o["occurrence"], True))
    for k, (hp, ha) in sorted(occs.items(), key=lambda kv: str(kv[0])):
        if k not in seen and not ha.get("data-deleted"):
            out({"split": "no-occurrence", "ok": True, "series": sid,
                 "div": ha["id"], "note": "Apple has no occurrence in this "
                 "slot (cancelled or deleted): no event made, the div stays "
                 "record-only; set data-deleted if it did not happen"})
    if not plan and not resume:
        raise Reject("%s: no occurrence to make an event for" % sid)
    arch = ek_split.archive_dir(today)
    os.makedirs(arch, exist_ok=True)
    kept = os.path.join(arch, "%s.calendar.html" % sid)
    if not os.path.exists(kept):
        shutil.copy2(path, kept)
    return {"sid": sid, "path": path, "a": a, "title": title, "uid": uid,
            "lo": lo, "hi": hi, "plan": plan, "skipped": skipped,
            "resume": resume,
            "ledger_backup": kept, "arch": arch}


def _links_guard(preps, links=None):
    """What removing these series would take besides their own occurrences
    (ek_split.calendar_links): every other series of their recurrence sets
    must be split with them, and a detached occurrence adopted as an entry
    of its own is kept (recreated with its token after the removal).
    Returns the items to keep; raises Reject, naming what is linked."""
    uids = {p["uid"] for p in preps}
    try:
        lk = (links or ek_split.calendar_links)(sorted(uids))
    except ek_split.LinksUnknown as e:
        raise Reject("cannot tell what removing the series would also remove "
                     "(%s): nothing done" % e)
    held = ek_untracked.ledger_uids()
    keep = []
    for p in preps:
        info = lk.get(p["uid"]) or {}
        p["empty"] = [u for u in info.get("empty") or [] if u not in uids]
        other = [u for u in info.get("set") or [] if u not in uids]
        if other:
            named = []
            for u in other:
                h = held.get(u)
                named.append("%s (%s)" % (u, "entry %s" % h[0] if h else
                                          "no ledger entry: take it in first"))
            group = [p2["sid"] for p2 in preps] + [held[u][0] for u in other
                                                    if u in held]
            raise Reject("%s shares its iCloud recurrence set with %s: removing "
                         "one removes all of them. Split them together: "
                         "`split %s`. Nothing done"
                         % (p["sid"], "; ".join(named), " ".join(group)))
        for d in info.get("detached") or []:
            if not d.get("token"):
                continue        # an occurrence of the series: it gets a single
            hits = find_div(d["token"])
            if len(hits) != 1:
                raise Reject("%s: its detached occurrence %s carries ek:%s, "
                             "which no single ledger holds: nothing done"
                             % (p["sid"], d["uid"], d["token"]))
            keep.append({"uid": d["uid"], "token": d["token"],
                         "source": hits[0][0], "series": p["sid"]})
    return keep


@locked
def _rebind(path, div_id, new_uid):
    content = read_ledger(path)
    expect = sorted(_ids(content))
    tag = find_div_tag(content, div_id)
    if tag is None:
        raise Reject("%s: div not found once in %s" % (div_id, path))
    content = content[:tag.start()] + set_tag_attrs(
        tag.group(0), _spelled(tag.group(0), {UID_ATTR: new_uid})) \
        + content[tag.end():]
    if sorted(_ids(content)) != expect:
        raise Reject("%s would not read back the same: NOT written" % path)
    _write_inplace(path, content)


@locked
def _bind_restored(path, binds, entries, today):
    """Bind restored singles to their divs: data-uid (and for an occurrence
    div of a series: no longer record-only, data-adopted, Apple's times);
    series entries whose occurrences are all bound get data-split."""
    content = read_ledger(path)
    expect = sorted(_ids(content))
    for div_id, m, occurrence in binds:
        tag = find_div_tag(content, div_id)
        if tag is None:
            raise Reject("%s: div not found once in %s: NOT written"
                         % (div_id, path))
        t = tag.group(0)
        if occurrence:
            t = _drop_attr(t, "data-sync")
            up = _bound_attrs(m, today)
        else:
            up = {UID_ATTR: m["uid"]}
        t = set_tag_attrs(t, _spelled(t, up))
        content = content[:tag.start()] + t + content[tag.end():]
    for sid in entries:
        tag = find_div_tag(content, sid)
        if tag is not None and SPLIT not in tag.group(0):
            content = content[:tag.start()] + set_tag_attrs(
                tag.group(0), {SPLIT: today.isoformat()}) + content[tag.end():]
    for it in parse_divs(content):
        if it["attrs"].get("id") in {b[0] for b in binds} | set(entries):
            errs = validate_item(it, "calendar")
            if errs:
                raise Reject("%s: %s: NOT written" % (it["attrs"]["id"],
                                                     "; ".join(errs)))
    if sorted(_ids(content)) != expect:
        raise Reject("%s would not read back the same: NOT written" % path)
    _write_inplace(path, content)


@locked
def _write_mirror(path, ups):
    content = read_ledger(path)
    expect = sorted(_ids(content))
    for div_id, up in ups:
        tag = find_div_tag(content, div_id)
        if tag is None:
            raise Reject("%s: div not found once in %s" % (div_id, path))
        content = content[:tag.start()] + set_tag_attrs(
            tag.group(0), _spelled(tag.group(0), up)) + content[tag.end():]
    if sorted(_ids(content)) != expect:
        raise Reject("%s would not read back the same: NOT written" % path)
    _write_inplace(path, content)


def split_mirror(sid, answer=None, out=None):
    """The bound occurrence divs of a split series get data-alarms and
    data-structuredLocation as Apple has them (div fields only; nothing is
    written to Apple). Returns 0 or 1."""
    out = out or emit
    ask = answer or _ask_split
    divs = []
    for p in ledgers():
        if not p.endswith("calendar.html"):
            continue
        for it in ek_sync.extract(p):
            a = it["attrs"]
            if a.get(SERIES, "").strip() == sid and ek_sync.item_uid(a) \
                    and not a.get("data-deleted"):
                divs.append((p, a))
    if not divs:
        raise Reject("%s has no bound occurrence divs" % sid)
    look = ask({"kind": "lookup", "uids": sorted(
        {ek_sync.item_uid(a) for _, a in divs})})["lookup"]
    ups, gone, same = {}, [], 0
    for p, a in divs:
        r = look.get(ek_sync.item_uid(a)) or {}
        ev = r.get("event")
        if r.get("found") != 1 or not ev or r.get("token") != a["id"]:
            gone.append(a["id"])
            continue
        want = _mirror_fields(ev.get("alarms"), ev.get("location"))
        diff = {k: v for k, v in want.items()
                if not _same_field(k, a.get(k.lower()) or None, v)}
        if diff:
            ups.setdefault(p, []).append((a["id"], diff))
        else:
            same += 1
    for p, u in ups.items():
        _write_mirror(p, u)
    n = sum(len(u) for u in ups.values())
    if gone:
        out({"mirror": "not-found", "ok": False, "series": sid, "divs": gone,
             "note": "no single event with this div's token under its uid"})
    out({"mirror": "end", "ok": not gone, "series": sid, "written": n,
         "already": same})
    return 0 if not gone else 1


def split_restore(spec_path, answer=None, out=None, today=None):
    """Re-make lost single events from a restore spec (JSON: "adopted"
    items and "series" with "occurrences", each naming its div_id) and bind
    each to its div. Divs are never created: each must exist once and be
    live. A token already in Calendar is reused. Returns 0 or 1."""
    out = out or emit
    today = today or _today()
    ask = answer or _ask_split
    with open(spec_path, encoding="utf-8") as f:
        spec = json.load(f)
    todo = []                       # (item, is an occurrence div, entry)
    for a in spec.get("adopted") or []:
        todo.append((a, False, None))
    for se in spec.get("series") or []:
        for o in se.get("occurrences") or []:
            if o.get("div_id") and not o.get("detached"):
                todo.append((o, True, se.get("series_entry")))
    if not todo:
        raise Reject("the spec names nothing to restore")
    items, where = [], {}
    for it, occ, entry in todo:
        hits = find_div(it["div_id"])
        if len(hits) != 1:
            raise Reject("%s: div found %d times: nothing done"
                         % (it["div_id"], len(hits)))
        a = _div_attrs(it["div_id"])
        if a.get("data-deleted"):
            raise Reject("%s is retired: nothing done" % it["div_id"])
        if occ and a.get(SERIES, "").strip() != entry:
            raise Reject("%s is not an occurrence of %s: nothing done"
                         % (it["div_id"], entry))
        where[it["div_id"]] = (hits[0][0], occ, entry)
        items.append(dict(it, source=hits[0][0]))
    reply = ask({"kind": "split-restore", "items": items})
    by_path, entries = {}, {}
    for m in reply["made"]:
        path, occ, entry = where[m["div_id"]]
        by_path.setdefault(path, []).append((m["div_id"], m, occ))
        if entry:
            entries.setdefault(path, set()).add(entry)
        out({"restore": "made", "ok": True, "div": m["div_id"],
             "uid": m["uid"], "how": m["how"], "start": m["start"]})
    for path, binds in by_path.items():
        _bind_restored(path, binds, sorted(entries.get(path, ())), today)
    out({"restore": "end", "ok": True, "made": len(reply["made"]),
         "replaced": reply.get("replaced", 0)})
    return 0


@locked
def _mark_split(path, sid, today):
    """data-split on the entry: written once its series is gone from Apple."""
    content = read_ledger(path)
    tag = find_div_tag(content, sid)
    if tag is None:
        raise Reject("%s: series entry not found once in %s" % (sid, path))
    _write_inplace(path, content[:tag.start()] + set_tag_attrs(
        tag.group(0), {SPLIT: today.isoformat()}) + content[tag.end():])


def split(sids, answer=None, out=None, today=None, push=True, links=None):
    """Replace the Apple series of these series entries with one single
    event per occurrence, each bound to its own div (ek_split.py explains
    the steps). Series in one iCloud recurrence set go together: removing
    one removes all. All or nothing: no series is removed before every
    single of every one exists and is bound. Returns 0, or 1 when something
    needs a look (what, is printed)."""
    if isinstance(sids, str):
        sids = [sids]
    out = out or emit
    today = today or _today()
    ask = answer or _ask_split
    preps = [_split_plan(sid, ask, out, today) for sid in sids]
    keep = _links_guard(preps, links)
    made_all = {}

    def undo_all(why):
        try:
            u = ask({"kind": "split-undo", "expect": made_all})
            undone = u.get("removed")
        except Reject as ue:
            undone = "failed: %s" % ue
        return "%s; the single events made were removed (%s); no series " \
            "was touched" % (why, undone)
    replies = []
    for p in preps:
        try:
            if p.get("empty"):
                out({"split": "empty", "ok": True, "series": p["sid"],
                     "uids": p["empty"], "note": "series in the same "
                     "recurrence set with no occurrence at all: removed "
                     "along, nothing lost (named in the backup)"})
            if not p["plan"]:
                replies.append({"made": [], "backup": None})
                continue
            reply = ask({"kind": "split-make", "uid": p["uid"], "lo": p["lo"],
                         "hi": p["hi"], "empty": p.get("empty") or [],
                         "backup": os.path.join(p["arch"],
                                                "%s.series.json" % p["sid"]),
                         "items": [{"div_id": d, "occurrence": o,
                                    "source": p["path"]}
                                   for d, o, _ in p["plan"]]})
        except Reject as e:
            if made_all:
                raise Reject(undo_all("%s: %s" % (p["sid"], e)))
            raise
        replies.append(reply)
        made_all.update({m["div_id"]: m["uid"] for m in reply["made"]
                         if m["how"] == "created"})
    for n, (p, reply) in enumerate(zip(preps, replies)):
        try:
            if p["plan"]:
                # data-split waits for a clean removal (below)
                _write_split(p["path"], p["sid"], p["plan"], reply["made"],
                             p["title"], p["a"].get(ek_shared.HERE), today,
                             mark=False)
        except Exception as e:
            done = [q["sid"] for q in preps[:n]]
            raise Reject(undo_all("%s: the ledger could not be written (%s)%s"
                                  % (p["sid"], e, "; already written, restore "
                                     "from the ledger backups: %s" % done
                                     if done else "")))
        created = sum(1 for m in reply["made"] if m["how"] == "created")
        out({"split": "made", "ok": True, "series": p["sid"], "uid": p["uid"],
             "created": created, "reused": len(reply["made"]) - created,
             "resumed": len(p["resume"]),
             "skipped": p["skipped"], "backup": reply.get("backup"),
             "ledger_backup": p["ledger_backup"]})
    expect = {m["div_id"]: m["uid"] for r in replies for m in r["made"]}
    for p in preps:
        expect.update(p["resume"])
    ids = sorted(expect)
    if push:
        summary, per_id = sync_and_wait(set(ids))
        ok, lines = judge(set(ids), summary, per_id)
        for ln in lines:
            if not ln.get("ok") or ln.get("sync") != "verdict":
                out(ln)
        if not ok:
            out({"split": "stopped", "ok": False, "series": sids,
                 "err": "the push did not confirm every single event: the "
                        "Apple series is NOT removed (Calendar shows both "
                        "until this is looked at)"})
            return 1
    try:
        rm = ask({"kind": "split-remove", "uids": [p["uid"] for p in preps],
                  "lo": min(p["lo"] for p in preps),
                  "hi": max(p["hi"] for p in preps), "expect": expect,
                  "keep": keep,
                  "keep_backup": os.path.join(preps[0]["arch"], "%s.kept.json"
                                              % preps[0]["sid"])})
    except Reject as e:
        out({"split": "stopped", "ok": False, "series": sids,
             "err": "the series was not removed: %s" % e})
        return 1
    bad = 0
    for k in keep:
        new_uid = (rm.get("kept") or {}).get(k["token"])
        if not new_uid:
            bad += 1
            out({"split": "kept", "ok": False, "div": k["token"],
                 "err": "the adopted occurrence was not kept; restore it from "
                        "the kept backup with `split --restore`"})
            continue
        if new_uid != k["uid"]:
            _rebind(k["source"], k["token"], new_uid)
        out({"split": "kept", "ok": True, "div": k["token"], "was": k["uid"],
             "uid": new_uid})
    for p in preps:
        if not p["a"].get(SPLIT):
            _mark_split(p["path"], p["sid"], today)
    for p in preps:
        out({"split": "done", "ok": bad == 0, "series": p["sid"],
             "uid": p["uid"], "singles": rm.get("singles"),
             "series_left": rm.get("series_left"), "twice": rm.get("twice"),
             "absent": rm.get("absent")})
    return 0 if bad == 0 else 1


def roll(only=None, answer=None, out=None, today=None):
    """Keep one year of single events ahead for every split series without
    an end (or the ids in `only`): the rule's slots after the series' last
    occurrence div, each a copy of its latest single (ek_split.roll_make),
    bound to a new div. Idempotent. Returns 0, or 1 when something needs
    a look."""
    out = out or emit
    today = today or _today()
    ask = answer or _ask_split
    entries, occs, taken = [], {}, set()
    for p in ledgers():
        if not p.endswith("calendar.html"):
            continue
        if ek_shared.shared_rel(CFG, p) is not None:
            continue    # a shared home: the owner's side writes it, not us
        try:
            found = ek_sync.extract(p)
        except (OSError, SystemExit) as e:
            out({"roll": "unreadable", "ok": False, "file": p, "err": str(e)})
            continue
        for it in found:
            a = it["attrs"]
            taken.add(a.get("id"))
            if a.get(SPLIT) and a.get(SERIES_UID, "").strip() \
                    and not a.get("data-deleted") and not re.search(
                        r"\b(UNTIL|COUNT)=", a.get("data-recurrence", "")):
                entries.append((p, a, it["title"]))
            if a.get(SERIES, "").strip():
                occs.setdefault(a[SERIES].strip(), []).append(a)
    if only:
        entries = [e for e in entries if e[1]["id"] in set(only)]
    hi = _midnight(today + datetime.timedelta(days=ek_split.AHEAD_DAYS + 1))
    bad = made_n = 0
    for p, a, title in entries:
        sid = a["id"]
        mine = occs.get(sid, [])
        keys = {_occ_key(o.get(OCCURRENCE)) for o in mine}
        bound = sorted((o for o in mine if ek_sync.item_uid(o)
                        and not o.get("data-deleted")),
                       key=lambda o: str(_occ_key(o.get(OCCURRENCE))))
        try:
            slots = ek_split.expand(a.get("data-recurrence", ""),
                                    a.get("data-start", ""), hi)
        except ValueError as e:
            bad += 1
            out({"roll": "series", "ok": False, "series": sid, "err": str(e)})
            continue
        last = max((k for k in keys if k is not None), default=None,
                   key=lambda k: str(k) if isinstance(k, str) else k)
        new = [(v, t) for v, t in slots
               if _occ_key(v) not in keys and (last is None or (
                   type(_occ_key(v)) is type(last) and _occ_key(v) > last))]
        if not new:
            out({"roll": "series", "ok": True, "series": sid, "made": 0})
            continue
        if not bound:
            bad += 1
            out({"roll": "series", "ok": False, "series": sid,
                 "err": "no single event of this series to copy from"})
            continue
        all_day = bool(DATE_RE.match(a.get("data-start", "").strip()))
        plan = []
        for v, t in new:
            did = _occurrence_id(sid, {"start": v, "all_day": all_day}, taken)
            taken.add(did)
            plan.append((did, v, True))
        try:
            reply = ask({"kind": "split-roll", "items": [
                {"div_id": d, "source": p, "start": t,
                 "template": ek_sync.item_uid(bound[-1])}
                for (d, _, _), (_, t) in zip(plan, new)]})
        except Reject as e:
            reply = {"ok": False, "err": str(e)}
        if not reply.get("ok"):
            bad += 1
            out({"roll": "series", "ok": False, "series": sid,
                 "err": reply.get("err")})
            continue
        try:
            wrote = _write_split(p, sid, plan, reply["made"], title,
                                 a.get(ek_shared.HERE), today, mark=False)
        except Exception as e:
            u = ask({"kind": "split-undo", "expect": {
                m["div_id"]: m["uid"] for m in reply["made"]
                if m["how"] == "created"}})
            bad += 1
            out({"roll": "series", "ok": False, "series": sid,
                 "err": "the ledger could not be written (%s); the events "
                        "made were removed (%s)" % (e, u.get("removed"))})
            continue
        made_n += len(wrote)
        out({"roll": "series", "ok": True, "series": sid, "made": len(wrote),
             "through": new[-1][0]})
    out({"roll": "end", "ok": bad == 0, "series": len(entries),
         "made": made_n, "needs_a_look": bad})
    return 0 if bad == 0 else 1


def cmd_put(ledger_arg, text):
    """put: an intake by uid is checked against Apple first, outside the
    ledger lock (the answering job may be a push that needs that lock). A
    series taken in is then caught up: its past occurrences are written."""
    text, series_ids = series_intake(intake(ledger_arg, text))
    ids = _cmd_put(ledger_arg, text)
    if series_ids:
        try:
            catchup(series_ids)
        except Reject as e:
            emit({"catchup": "not-run", "ok": False, "series": series_ids,
                  "err": "%s; the series entry IS written, its occurrences "
                         "follow with the daily catch-up (or run `catchup`)" % e})
        # one entry, one event: a series taken in is split at once
        for sid in series_ids if SPLIT_ON_INTAKE else ():
            try:
                split([sid])
            except Reject as e:
                emit({"split": "not-run", "ok": False, "series": sid,
                      "err": str(e),
                      "note": "the series entry IS written and stays "
                              "record-only; split it when this is settled "
                              "(`split %s ...`)" % sid})
    return ids


@locked
def _cmd_put(ledger_arg, text):
    """Upsert every div on stdin. All checks run for all divs first, the new
    ledger is built once and written once: one bad div writes nothing."""
    path, home, which = resolve_ledger(ledger_arg)
    text = text.strip()
    if not text:
        raise Reject("nothing on stdin — pipe exactly one div")
    items = parse_divs(text)
    if not items:
        raise Reject("stdin holds no ek div")
    ids = [it["attrs"].get("id", "") for it in items]
    if len(set(ids)) != len(ids):
        raise Reject("an id appears twice on stdin: %s" % ids)
    chunks = []
    for it in items:
        vit = it
        if it["attrs"].get(SERIES) and not ek_sync.item_uid(it["attrs"]):
            # an occurrence bound to its own event, put again without its
            # system fields: it is checked as what the ledger will hold
            old = _div_attrs(it["attrs"].get("id", ""))
            if old and is_bound_occurrence(old):
                vit = dict(it, attrs=dict(it["attrs"], **{
                    UID_ATTR: ek_sync.item_uid(old)}))
        errs = validate_item(vit, which)
        if errs:
            raise Reject("%s: %s" % (it["attrs"].get("id"), "; ".join(errs)))
        chunks.append(_isolate(text, it))
        # the id must not live in another ledger: the loop keys upserts on it
        others = find_div(it["attrs"]["id"], exclude=path)
        if others:
            raise Reject("id %r already lives in %s — pick another id or write "
                         "there" % (it["attrs"]["id"],
                                    [os.path.relpath(f, ROOT) for f, _ in others]))
    home_rel = os.path.relpath(os.path.dirname(os.path.dirname(path)), ROOT)
    created = not os.path.exists(path)
    if created:
        _check_new_area(os.path.dirname(os.path.dirname(path)))
    content = skeleton(home, which, path) if created else read_ledger(path)
    expect = _ids(content)
    marks, lines = [], []
    for it, chunk in zip(items, chunks):
        div_id = it["attrs"]["id"]
        span = div_span(content, div_id)
        if span is None and id_count(content, div_id):
            raise Reject("id %r appears more than once in the ledger; fix by hand"
                         % div_id)
        kept = {}
        if span:
            old_attrs = parse_divs(content[span[0]:span[1]])[0]["attrs"]
            new_attrs = it["attrs"]
            # system fields travel with the row; completion/retirement only
            # moves forward through this door (an empty incoming value is
            # "unsaid"); and an update that leaves out the calendar, list or
            # data-here does not move the entry
            for k in SYSTEM_ATTRS + SERIES_FIELDS + (SPLIT, "data-completed",
                                                     "data-deleted") + KEEP_WHERE:
                if old_attrs.get(k) and not new_attrs.get(k):
                    kept[k] = old_attrs[k]
            # a series entry or occurrence stays record-only when re-put
            # (an occurrence bound to its own event stays bound)
            if is_series_div(old_attrs) and old_attrs.get("data-sync") \
                    and not new_attrs.get("data-sync"):
                kept["data-sync"] = old_attrs["data-sync"]
            merged = dict(new_attrs, **kept)
            if kept.get(ek_states.ATTR) and ek_states.errors(merged):
                raise Reject("%s keeps %s=%s from the ledger: %s" % (
                    div_id, ek_states.ATTR, kept[ek_states.ATTR],
                    "; ".join(ek_states.errors(merged))))
            if is_series_div(merged) and not is_bound_occurrence(merged) and \
                    merged.get("data-sync", "").strip().lower() != "no":
                raise Reject('%s: a series entry and its occurrences stay '
                             'record-only (data-sync="no")' % div_id)
            if kept:
                m = find_div_tag(chunk, div_id)
                chunk = chunk[:m.start()] + set_tag_attrs(m.group(0), kept) \
                    + chunk[m.end():]
            content = content[:span[0]] + chunk + content[span[1]:]
            action = "replace"
            # only a changed time / calendar / alarm / location / video call
            # (for a reminder: due date / alarm) makes the ledger win: a
            # get-edit-put of the title must not undo a drag made in Calendar,
            # or a due date changed in Reminders, since the get
            if push_fields_differ(old_attrs, dict(new_attrs, **kept),
                                  it["kind"]):
                marks.append(div_id)
        else:
            try:
                default = ek_shared.home_default(CFG, home_rel, it["kind"])
            except (OSError, ValueError, KeyError) as e:
                if not _vocab_on_mount():
                    raise Reject("homes_vocab unreadable (%s): the home's "
                                 "default calendar/list cannot be checked; "
                                 "NOT written" % e)
                emit({"homes": "unavailable", "warn": "home default skipped, "
                      "the mount is down (%s)" % e})
                default = {}
            default = {k: v for k, v in default.items() if not it["attrs"].get(k)}
            if it["kind"] == "ek-reminder" and CFG.reminder_states and \
                    not ek_states.state_of(it["attrs"]):
                raise Reject("%s: a new reminder says its state: %s=%s "
                             "(references/reminder-states.md)" % (
                                 div_id, ek_states.ATTR,
                                 " | ".join(ek_states.STATES)))
            if ek_states.state_of(it["attrs"]) and "data-due" not in it["attrs"]:
                # a reminder that says its state says its date too: none.
                # The div then carries data-due, so a date given later in
                # the Reminders app is read back like any other
                default["data-due"] = "null"
            if default:
                errs = validate_item(dict(it, attrs=dict(it["attrs"], **default)),
                                     which)
                if errs:
                    raise Reject("homes_vocab: " + "; ".join(errs))
                m = find_div_tag(chunk, div_id)
                chunk = chunk[:m.start()] + set_tag_attrs(m.group(0), default) \
                    + chunk[m.end():]
            content = _insert(content, chunk)
            expect.append(div_id)
            action = "insert"
            marks.append(div_id)
        lines.append({"put": div_id, "kind": it["kind"], "action": action,
                      "ledger": os.path.relpath(path, ROOT),
                      "ledger_created": created, "kept": kept or None,
                      "title": it["title"]})
    if sorted(_ids(content)) != sorted(expect):
        raise Reject("the ledger would not read back as the same entries plus "
                     "these (an unclosed tag?): NOT written")
    if marks:
        mark_for_push(marks)
    if created:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    _write_inplace(path, content)
    for ln in lines:
        emit(ln)
    return ids


def _insert(content, chunk):
    """The ledger with one more div at its end."""
    i = content.rfind("</body>")
    if i < 0:
        return content.rstrip("\n") + "\n\n" + chunk + "\n"
    return content[:i].rstrip("\n") + "\n\n" + chunk + "\n\n" + content[i:]


@locked
def cmd_move(home_arg, ids):
    """Move entries, byte for byte, into the same ledger of another home. The
    loop finds the Apple item by id and uid, so nothing changes there. The new
    place is written before the old one is cleared: a stop in between leaves
    an id twice, which the loop refuses loudly, never an entry nowhere."""
    if len(set(ids)) != len(ids):
        raise Reject("an id appears twice: %s" % ids)
    texts, sources = {}, {}
    plan = []
    for div_id in ids:
        hits = find_div(div_id)
        if len(hits) != 1:
            raise Reject("id %r is in %d ledgers, want exactly one"
                         % (div_id, len(hits)))
        src, c = hits[0]
        span = div_span(c, div_id)
        if span is None:
            raise Reject("id %r appears more than once in %s" % (div_id, src))
        chunk = c[span[0]:span[1]]
        items = parse_divs(chunk)
        if len(items) != 1:
            raise Reject("%s: the entry does not read as one div" % div_id)
        if is_series_div(items[0]["attrs"]):
            raise Reject("%s: a series entry and its occurrences stay in one "
                         "home; not moved" % div_id)
        dest, home, which = resolve_ledger(os.path.join(
            home_arg, "admin", os.path.basename(src)))
        if os.path.abspath(dest) == os.path.abspath(src):
            raise Reject("%s is already in %s" % (div_id, home_arg))
        if dest not in texts:
            if os.path.exists(dest):
                texts[dest] = read_ledger(dest)
            else:
                _check_new_area(os.path.dirname(os.path.dirname(dest)))
                texts[dest] = skeleton(home, which, dest)
        sources.setdefault(src, c)
        plan.append((div_id, src, dest, chunk))
    want = {d: _ids(t) for d, t in texts.items()}
    left = {s: _ids(t) for s, t in sources.items()}
    for div_id, src, dest, chunk in plan:
        texts[dest] = _insert(texts[dest], chunk)
        want[dest].append(div_id)
        a, b = div_span(sources[src], div_id)
        sources[src] = sources[src][:a].rstrip("\n") + "\n\n" \
            + sources[src][b:].lstrip("\n")
        left[src].remove(div_id)
    for t, ids_ in [(texts[d], want[d]) for d in texts] + \
            [(sources[s], left[s]) for s in sources]:
        if sorted(_ids(t)) != sorted(ids_):
            raise Reject("a ledger would not read back as the same entries (an "
                         "unclosed tag?): NOT written")
    for dest, t in texts.items():
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        _write_inplace(dest, t)
    for src, t in sources.items():
        _write_inplace(src, t)
    for div_id, src, dest, _ in plan:
        emit({"move": div_id, "from": os.path.relpath(src, ROOT),
              "to": os.path.relpath(dest, ROOT)})
    return list(ids)


def _vocab_on_mount():
    """True when homes_vocab sits on the household mount (a member's side):
    a mount outage must not stop writes to the member's own homes."""
    return bool(CFG.shared_mount and CFG.homes_vocab and ek_shared._under(
        CFG.homes_vocab, CFG.shared_mount))


@locked
def cmd_append(div_id, text):
    text = text.strip()
    if not text:
        raise Reject("nothing on stdin — pipe the paragraph(s) to append")
    if not text.startswith("<"):
        text = "<p>%s</p>" % text        # bare text would become the title
    hits = find_div(div_id)
    if not hits:
        raise Reject("no div with id %r in any ledger" % div_id)
    if len(hits) > 1:
        raise Reject("id %r is claimed by %d ledgers" % (div_id, len(hits)))
    f, c = hits[0]
    span = div_span(c, div_id)
    if span is None:
        raise Reject("id %r appears more than once in %s" % (div_id, f))
    div = c[span[0]:span[1]]
    close = div.rfind("</div")
    indent = body_indent(div)
    body = "\n".join(indent + ln.strip() if ln.strip() else ""
                     for ln in text.split("\n"))
    new_div = div[:close].rstrip() + "\n\n" + body + "\n" + div[close:]
    new = c[:span[0]] + new_div + c[span[1]:]
    if _ids(new) != _ids(c):
        raise Reject("the note would hide or add entries (an unclosed tag?): "
                     "NOT written")
    _write_inplace(f, new)
    emit({"append": div_id, "ledger": os.path.relpath(f, ROOT),
          "chars": len(text)})
    return [div_id]


def parse_pairs(pairs):
    """data-x=v arguments of `set`, checked; {name: value}."""
    updates = {}
    for p in pairs:
        if "=" not in p:
            raise Reject("expected data-x=value, got %r" % p)
        k, v = p.split("=", 1)
        if k in SYSTEM_ATTRS:
            raise Reject("%s is written by the sync loop only" % k)
        if k in SERIES_FIELDS:
            raise Reject("%s is written by put and the catch-up only (a series "
                         "entry is re-pointed by putting it again)" % k)
        if k == SPLIT:
            raise Reject("%s is written by `split` only" % k)
        if not k.startswith("data-") or k == "data-":
            raise Reject("only data-* attributes can be set, got %r" % k)
        if k in ("data-completed", "data-deleted") and v and not DATE_RE.match(v):
            raise Reject("%s must be YYYY-MM-DD or empty" % k)
        if k == "data-calendar" and v not in ALLOWED_CALENDARS:
            raise Reject("data-calendar %r not in %s" % (v, list(ALLOWED_CALENDARS)))
        if k == "data-list" and list_errors(v):
            raise Reject(list_errors(v)[0])
        if k in updates:
            raise Reject("%s given twice; quote the whole value as one "
                         "argument (over ssh, quote the whole remote command)"
                         % k)
        updates[k] = v
    if not updates:
        raise Reject("nothing to set")
    return updates


@locked
def cmd_set(div_id, pairs):
    updates = parse_pairs(pairs)
    if updates.get("data-place"):
        updates["data-structuredLocation"] = place_location(updates["data-place"])
    hits = find_div(div_id)
    if not hits:
        raise Reject("no div with id %r in any ledger" % div_id)
    if len(hits) > 1:
        raise Reject("id %r is claimed by %d ledgers" % (div_id, len(hits)))
    f, c = hits[0]
    m = find_div_tag(c, div_id)
    if m is None:
        raise Reject("id %r appears more than once in %s" % (div_id, f))
    old = parse_divs(m.group(0) + "x</div>")
    if old and is_series_div(old[0]["attrs"]) and "data-sync" in updates:
        raise Reject('%s: a series entry and its occurrences stay record-only '
                     '(data-sync="no")' % div_id)
    tag = set_tag_attrs(m.group(0), _spelled(m.group(0), updates))
    changed = tag != m.group(0)
    if changed:
        # the whole div as it would be written must pass the same checks a
        # put does: one unreadable value would stop every later push
        span = div_span(c, div_id)
        new_div = tag + c[m.end():span[1]] if span else tag + "x</div>"
        parsed = parse_divs(new_div)
        which = os.path.basename(f)[:-5]
        errs = validate_item(parsed[0], which) if parsed else ["div unreadable"]
        if errs:
            raise Reject("%s: %s" % (div_id, "; ".join(errs)))
        tag_items = parse_divs(m.group(0) + "x</div>")
        if tag_items and any(k.lower() in push_fields(tag_items[0]["kind"])
                             for k in updates):
            mark_for_push([div_id])
        _write_inplace(f, c[:m.start()] + tag + c[m.end():])
    emit({"set": div_id, "ledger": os.path.relpath(f, ROOT),
          "updates": updates, "changed": changed})
    return [div_id]


def _refresh_head(path, home, which):
    """Title, heading and stylesheet link of a ledger whose home was renamed
    or moved. Only the lines the skeleton wrote; True when changed."""
    old = new = read_ledger(path)
    end = new.find("<!-- template")
    head, rest = (new, "") if end < 0 else (new[:end], new[end:])
    label = home_label(home)
    head = re.sub(r"<title>%s · [^<]*</title>" % which,
                  lambda m: "<title>%s · %s</title>" % (which, label), head, count=1)
    # what follows the kind may be in the owner's language: it is kept
    head = re.sub(r"<h1>[^<]* · (%s\b[^<]*)</h1>" % which,
                  lambda m: "<h1>%s · %s</h1>" % (label, m.group(1)), head, count=1)
    m = re.search(r'<link rel="stylesheet" href="([^"]*)">\n?', head)
    if m and CFG.ledger_stylesheet and "://" not in m.group(1) and not \
            os.path.exists(os.path.join(os.path.dirname(path), m.group(1))):
        head = head[:m.start()] + _css_link(path) + head[m.end():]
    new = head + rest
    if new == old or _ids(new) != _ids(old):
        return False
    _write_inplace(path, new)
    return True


@locked
def cmd_init(home_arg):
    root = resolve_home(home_arg)
    home = os.path.basename(root)
    made, fixed = [], []
    for which in ("reminder", "calendar"):
        p = os.path.join(root, "admin", which + ".html")
        if ensure_ledger(p, home, which):
            made.append(os.path.relpath(p, ROOT))
        elif _refresh_head(p, home, which):
            fixed.append(os.path.relpath(p, ROOT))
    emit({"init": os.path.relpath(root, ROOT), "created": made,
          "refreshed": fixed,
          "note": None if made else "both ledgers already exist"})
    return []


# --------------------------------------------------------------------------
# the outbox (writers off the sync host; the sync host drains)
# --------------------------------------------------------------------------

QUEUED = 5


def precheck(cmd, args, text):
    """What a direct write would refuse without reading any ledger: the
    writer's ledgers may be stale, so id clashes are left to the drain."""
    if cmd == "put":
        _, _, which = resolve_ledger(args[0])
        text = (text or "").strip()
        if not text:
            raise Reject("nothing on stdin — pipe exactly one div")
        items = parse_divs(text)
        if not items:
            raise Reject("stdin holds no ek div")
        for it in items:
            errs = validate_item(it, which)
            if errs:
                raise Reject("%s: %s" % (it["attrs"].get("id"), "; ".join(errs)))
        return [it["attrs"]["id"] for it in items]
    if cmd == "append":
        if not (text or "").strip():
            raise Reject("nothing on stdin — pipe the paragraph(s) to append")
        return [args[0]]
    if cmd == "set":
        parse_pairs(args[1:])
        return [args[0]]
    if cmd == "init":
        resolve_home(args[0])
        return []
    return list(args)                                   # sync


def cmd_queue(cmd, args, text):
    ids = precheck(cmd, args, text)
    rid, path = OUTBOX.enqueue(cmd, args, text if cmd in ("put", "append")
                               else None)
    emit({"queued": rid, "ok": None, "op": cmd, "ids": ids,
          "outbox": os.path.relpath(path, ROOT),
          "note": "not done yet: the sync host (%s) applies it on its next "
                  "drain; check `ek_put.py status %s`" % (CFG.sync_host, rid)})
    for w in OUTBOX.health(by=ek_outbox.host()):
        emit({"outbox": "warning", "ok": False, "warn": w})
    return QUEUED


def apply_request(req):
    """Run one queued request through the direct-write code; its ids."""
    op, args, text = req["op"], req["args"], req.get("stdin")
    if op == "put" and len(args) == 1:
        return cmd_put(args[0], fill_in(text or ""))
    if op == "append" and len(args) == 1:
        hits = find_div(args[0])
        if len(hits) == 1 and (text or "").strip():
            span = div_span(hits[0][1], args[0])
            squash = lambda t: re.sub(r"\s+", "", t)  # noqa: E731
            # compare what cmd_append would write, whole: a short note whose
            # words already sit in the title is not a replay
            note = text.strip()
            if not note.startswith("<"):
                note = "<p>%s</p>" % note
            if span and squash(note) in squash(hits[0][1][span[0]:span[1]]):
                return [args[0]]          # a replayed request: already there
        return cmd_append(args[0], text or "")
    if op == "set" and len(args) >= 2:
        return cmd_set(args[0], args[1:])
    if op == "init" and len(args) == 1:
        return cmd_init(args[0])
    if op == "sync" and args:
        mark_for_push(args)
        return list(args)
    raise Reject("cannot apply %s %s" % (op, args))


def apply_member_request(req, granted):
    """The same for a household member, who may only write the homes shared
    with them and is held to the same home claims."""
    ek = sys.modules[__name__]
    try:
        ek_shared.check_scope(CFG, ek, granted, req)
        if req["op"] == "put":
            path, _, _ = resolve_ledger(req["args"][0])
            ek_shared.check_put(
                CFG, ek, ek_shared.load_homes(CFG),
                os.path.relpath(os.path.dirname(os.path.dirname(path)), ROOT),
                path, req.get("stdin"), lambda i: bool(find_div(i)))
    except ek_shared.Refused as e:
        raise Reject(str(e))
    return apply_request(req)


def cmd_drain():
    """Sync host only: apply every pending request oldest first, push once,
    file one receipt per request, write the heartbeat. Serves this user's own
    outbox and every household member's."""
    if OUTBOX is None and not CFG.member_outboxes:
        raise Reject("no outbox configured (orbit.yaml `outbox` or "
                     "`member_outboxes`)")
    import fcntl
    os.makedirs(CFG.state_dir, exist_ok=True)
    lock = open(os.path.join(CFG.state_dir, "outbox-drain.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        emit({"drain": "skip-locked", "ok": True,
              "note": "another drain is running"})
        return 0
    boxes = [(OUTBOX, None)] if OUTBOX is not None else []
    for m in CFG.member_outboxes:
        boxes.append((ek_outbox.Outbox(m["path"], CFG.outbox_stale_minutes), m))
    applied, counts = [], {}
    for n, (box, member) in enumerate(boxes):
        counts[n] = [0, 0]
        box.ensure()
        granted = None
        for path, req in box.pending():
            try:
                if member is None:
                    ids = apply_request(req)
                else:
                    if granted is None:
                        granted = ek_shared.granted_homes(CFG, member["grants"])
                    ids = apply_member_request(req, granted)
            except Exception as e:     # one bad request must not block the rest
                err = str(e) if isinstance(e, Reject) else "%s: %s" % (
                    type(e).__name__, e)
                box.finish(path, req, False, error=err)
                emit({"drain": "rejected", "request": req.get("id"),
                      "ok": False, "err": err})
                counts[n][1] += 1
                continue
            applied.append((n, box, path, req, ids))
    all_ids = set(i for a in applied for i in a[4])
    summary, per_id = {"run": "ok", "mode": "push"}, {}
    if all_ids:
        try:
            summary, per_id = sync_and_wait(all_ids)
        except NotSynced as e:
            # written; a retry would append twice, so say it and file it
            summary = {"run": "fail", "mode": "push",
                       "err": "%s: the ledger IS written, the push is not" % e}
    for n, box, path, req, ids in applied:
        ok, lines = judge(set(ids), summary, {i: per_id.get(i, []) for i in ids})
        dest = box.finish(path, req, ok, verdicts=lines,
                          error=None if ok else "push verdict not ok")
        emit({"drain": "done" if ok else "failed", "request": req["id"],
              "by": req.get("by"), "ids": ids, "ok": ok,
              "receipt": os.path.relpath(dest, ROOT)})
        counts[n][0 if ok else 1] += 1
    for n, (box, _) in enumerate(boxes):
        box.beat(applied=counts[n][0], failed=counts[n][1])
    failed = sum(c[1] for c in counts.values())
    emit({"drain": "end", "ok": failed == 0, "applied": len(applied),
          "failed": failed})
    return 0 if failed == 0 else 3


def member_status():
    """Owner side: health of every household member's outbox."""
    bad = 0
    for m in CFG.member_outboxes:
        box = ek_outbox.Outbox(m["path"], CFG.outbox_stale_minutes)
        n, oldest = box.backlog()
        warns = box.health()
        bad += bool(warns)
        emit({"status": "member-outbox", "member": m["member"],
              "ok": not warns, "pending": n, "heartbeat": box.heartbeat(),
              "warnings": warns})
    return 1 if bad else 0


def cmd_status(rid=None):
    if OUTBOX is None:
        if CFG.member_outboxes and not rid:
            return member_status()
        raise Reject("no outbox configured (orbit.yaml `outbox`)")
    if rid:
        state, rec = OUTBOX.result(rid)
        if state is None:
            raise Reject("no request %r in %s (not yet arrived through the "
                         "cloud, or a wrong id)" % (rid, OUTBOX.path))
        emit({"status": state, "request": rid,
              "ok": rec.get("ok") if rec and state != "pending" else None,
              "error": (rec or {}).get("error"),
              "verdicts": (rec or {}).get("verdicts")})
        return 0 if state == "done" else (QUEUED if state == "pending" else 1)
    n, oldest = OUTBOX.backlog()
    warns = OUTBOX.health()
    emit({"status": "outbox", "ok": not warns, "outbox": OUTBOX.path,
          "pending": n, "oldest": oldest.isoformat(timespec="seconds")
          if oldest else None, "heartbeat": OUTBOX.heartbeat(),
          "warnings": warns})
    return 0


def _date_arg(v, flag):
    try:
        return datetime.date.fromisoformat(v)
    except (TypeError, ValueError):
        raise Reject("%s takes YYYY-MM-DD, got %r" % (flag, v))


def cmd_untracked(args):
    """Read-only: hand-made Apple events no ledger holds, one JSON line each,
    then a summary per calendar. Default window: two years back to one
    year ahead."""
    if not (CFG.is_sync_host() or os.environ.get("EK_PUT_FORCE")):
        emit({"untracked": "refused", "ok": False,
              "err": "Calendar is read on the sync host (%s) only; run "
                     "`%s untracked`" % (CFG.sync_host, CFG.ek_put_command)})
        return 2
    today = datetime.date.today()
    since = today.replace(year=today.year - 2) if not (today.month == 2 and
                                                       today.day == 29) \
        else today - datetime.timedelta(days=730)
    until = today + datetime.timedelta(days=365)
    all_cals, args = "--all-calendars" in args, [x for x in args
                                                 if x != "--all-calendars"]
    while args:
        flag = args.pop(0)
        if flag not in ("--since", "--until") or not args:
            raise Reject("untracked [--since YYYY-MM-DD] [--until YYYY-MM-DD] "
                         "[--all-calendars]")
        val = _date_arg(args.pop(0), flag)
        since, until = (val, until) if flag == "--since" else (since, val)
    if until <= since:
        raise Reject("--until must come after --since")
    try:
        recs, reply = ek_untracked.untracked(since, until, all_cals)
    except ek_untracked.Unanswered as e:
        raise Reject("no answer from Apple Calendar: %s" % e)
    now = datetime.datetime.now().astimezone()
    by_cal = {}
    for r in recs:
        try:
            st = datetime.datetime.fromisoformat(r["start"])
            st = st if st.tzinfo else st.astimezone()
            when = "past" if st < now else "future"
        except (TypeError, ValueError):
            when = "past"
        kind = "recurring" if r.get("recurrence") else when
        c = by_cal.setdefault(r["calendar"], {"past": 0, "future": 0,
                                              "recurring": 0})
        c[kind] += 1
        # records go to stdout only: notes are the user's text, the put log
        # keeps the summary
        print(json.dumps(dict(r, kind=kind), ensure_ascii=False), flush=True)
    emit({"untracked": "summary", "ok": True, "since": since.isoformat(),
          "until": until.isoformat(), "count": len(recs),
          "by_calendar": by_cal,
          "skipped_calendars": reply.get("skipped_calendars")})
    return 0


# --------------------------------------------------------------------------

USAGE = __doc__.split("Subcommands:")[1].split("Every write")[0]


def main(argv=None, stdin=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    no_sync = "--no-sync" in argv
    argv = [a for a in argv if a != "--no-sync"]
    place_opt = None
    if "--place" in argv:
        i = argv.index("--place")
        place_opt = argv[i + 1] if i + 1 < len(argv) else ""
        del argv[i:i + 2]
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    read = (lambda: stdin) if stdin is not None else sys.stdin.read
    if place_opt is not None and not (cmd == "put" and place_opt):
        emit({"put": cmd, "ok": False, "err": "--place <slug> goes with put"})
        return 1
    if cmd == "put" and len(args) == 1:
        # filled in before anything else sees the divs, so a member's
        # request already carries the place and the end
        try:
            filled = fill_in(read(), place_opt)
            same_day(filled)
        except Reject as e:
            emit({"put": cmd, "ok": False, "err": str(e)})
            return 1
        read = lambda: filled  # noqa: E731
    rc, used = ek_shared.route(sys.modules[__name__], argv, read, CFG)
    if rc is not None:
        return rc
    if used is not None:
        read = lambda: used  # noqa: E731
    if cmd == "status" and len(args) <= 1:
        try:
            return cmd_status(args[0] if args else None)
        except Reject as e:
            emit({"status": "error", "ok": False, "err": str(e)})
            return 1
    if cmd == "untracked":
        try:
            return cmd_untracked(args)
        except Reject as e:
            emit({"untracked": "error", "ok": False, "err": str(e)})
            return 1
    mode = host_guard()
    try:
        if mode == "queue":
            shapes = {"put": 1, "append": 1, "init": 1}
            if cmd == "get" and len(args) == 1:
                emit({"get": "local-copy", "note": "this machine is not the "
                      "sync host; its copy of the ledger may be behind"})
                cmd_get(args[0])
                return 0
            if (shapes.get(cmd) == len(args) or (cmd == "set" and len(args) >= 2)
                    or (cmd == "sync" and args)):
                text = read() if cmd in ("put", "append") else None
                return cmd_queue(cmd, args, text)
            if cmd in ("drain", "catchup", "split", "roll", "move"):
                raise Reject("%s runs on the sync host (%s) only"
                             % (cmd, CFG.sync_host))
            print(USAGE, file=sys.stderr)
            return 1
        if cmd == "drain" and not args:
            return cmd_drain()
        if cmd == "catchup":
            return catchup(args or None)
        if cmd == "split" and len(args) == 2 and args[0] == "--check":
            return split_check(args[1])
        if cmd == "split" and len(args) == 2 and args[0] == "--repair-place":
            return split_repair_place(args[1])
        if cmd == "split" and len(args) == 2 and args[0] == "--restore":
            return split_restore(args[1])
        if cmd == "split" and len(args) == 2 and args[0] == "--mirror":
            return split_mirror(args[1])
        if cmd == "split" and args and not args[0].startswith("--"):
            return split(args)
        if cmd == "roll":
            return roll(args or None)
        if cmd == "get" and len(args) == 1:
            cmd_get(args[0])
            return 0
        if cmd == "put" and len(args) == 1:
            ids = cmd_put(args[0], read())
        elif cmd == "append" and len(args) == 1:
            ids = cmd_append(args[0], read())
        elif cmd == "set" and len(args) >= 2:
            ids = cmd_set(args[0], args[1:])
        elif cmd == "move" and len(args) >= 2:
            ids = cmd_move(args[0], args[1:])
        elif cmd == "init" and len(args) == 1:
            ids = cmd_init(args[0])
        elif cmd == "sync" and args:
            # `sync <id>` is how a correction already in the ledger is sent:
            # the ledger wins for these ids
            mark_for_push(args)
            ids = args
        else:
            print(USAGE, file=sys.stderr)
            return 1
        if ids and not no_sync:
            summary, per_id = sync_and_wait(set(ids))
            report_sync(set(ids), summary, per_id)
        return 0
    except Reject as e:
        emit({"put": cmd, "ok": False, "err": str(e)})
        return 1
    except NotSynced as e:
        emit({"sync": "not-started", "ok": False, "written": True,
              "err": "%s — the ledger IS written; run `ek_put.py sync <id>` "
                     "to push it" % e})
        return 4


if __name__ == "__main__":
    os.makedirs(os.path.dirname(PUT_LOG) or ".", exist_ok=True)
    sys.exit(main())
