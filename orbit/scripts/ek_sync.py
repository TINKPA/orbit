#!/usr/bin/env python3
"""ek_sync: the Orbit ek loop. Ledger divs <-> Apple Reminders and Calendar.

Scans the ledgers (`<home>/admin/reminder.html`, `<home>/admin/calendar.html`)
for <div class="ek-reminder"> / <div class="ek-event"> (inner text up to the
first child element = title, data-* = literal EventKit / RFC 5545 values) and
syncs them:

  ek-reminder -> the div's data-list (one of `reminder_lists`), else the
                 list of its data-state (`reminder_states`), else the
                 Reminders list `reminder_list` (orbit.yaml)
  ek-event    -> the div's data-calendar, else the calendar its home's
                 category maps to in `calendars` (orbit.yaml)

Upsert key: the token "ek:<id>" stored in the reminder's notes / the event's
notes, plus Apple's external identifier stored back in the div (data-uid).
Re-running is idempotent.

Run (needs PyObjC):
  uv run --with pyobjc-framework-EventKit python ek_sync.py [MODE] [file...]

With no file arguments it scans every ledger under the configured homes.

Modes:

  (default)       both halves, Apple -> ledger first: a manual or periodic run.
  --reverse-only  Apple -> ledger only: ticks made on a phone, due dates
                  changed in Reminders and events dragged in Calendar have no
                  agent behind them, so this half runs on a timer.
  --push          ledger -> Apple. The ledger wins on the event fields the
                  reverse half normally owns (start / end / calendar /
                  location / alarms / video call) and on a reminder's due
                  date only for the ids ek_put wrote since the last push
                  (push-pending.json); every other event's drag and
                  reminder's new due date is read back first. ek_put.py runs
                  this right after every write.
  --lock/--unlock hold/release the lock by hand: take it before hand-editing
                  a ledger so a reverse run cannot read Apple's old values
                  back over the edit before `ek_put.py sync <id>` sends it.

Runs never overlap: each takes an exclusive run lock in `state_dir`.

Output: JSON lines, one per action, on stdout and in <state_dir>/ek-sync.log.
"""

import contextlib
import datetime
import fcntl
import glob
import json
import os
import re
import socket
import sys
import threading
import time
import traceback
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ek_states  # noqa: E402
import orbit_config  # noqa: E402

CFG = orbit_config.load()

LIST_NAME = CFG.reminder_list
# Every Reminders list the loop may write, and the whole search space of the
# reminder passes: LIST_NAME (the default, created if missing), the lists a
# div may name with data-list, and the state lists. The data-list ones are
# never created: a shared list made by a script would be a private
# look-alike, not the one the household sees. A state list is the owner's
# own and is made when a reminder first needs it.
ALLOWED_LISTS = CFG.allowed_reminder_lists
# Events go into calendars the user already has; a div picks one with
# data-calendar (exact name, emoji included), else its home's category picks
# one. Calendars are NEVER auto-created: a missing name is a visible error.
DEFAULT_CAL = CFG.default_calendar
# Every calendar the loop may write, and the whole search space of the event
# reverse pass: a dragged event must stay findable after the user drops it in
# a different calendar than the div names.
ALLOWED_CALENDARS = CFG.allowed_calendars


def event_calendar(it):
    """The calendar an ek-event belongs in: data-calendar, else by its home."""
    return it["attrs"].get("data-calendar",
                           CFG.calendar_for(it.get("source")))


# Every line goes to stdout AND (when the state dir exists) to a local log:
# the log is the debugging surface of the background jobs, keep it rich.
LOG_PATH = os.environ.get("EK_SYNC_LOG") or os.path.join(
    CFG.state_dir, "ek-sync.log")
_log_fh = None


def emit(obj):
    global _log_fh
    obj = {"ts": datetime.datetime.now().astimezone().isoformat(
        timespec="seconds"), **obj}
    line = json.dumps(obj, ensure_ascii=False)
    print(line, flush=True)
    if _log_fh is None and os.path.isdir(os.path.dirname(LOG_PATH)):
        _log_fh = open(LOG_PATH, "a", encoding="utf-8")
    if _log_fh:
        _log_fh.write(line + "\n")
        _log_fh.flush()


# --------------------------------------------------------------------------
# the push lock
# --------------------------------------------------------------------------
# Writes through ek_put are protected by the push-pending state below. A hand
# edit of a ledger is not: the scheduled reverse run would read Apple's *old*
# values back over it before `ek_put.py sync <id>` sends it. So a hand editor
# takes this lock first and every run that writes Apple's truth into a ledger
# refuses to start while it is held. Pushes never take or drop it. The lock
# expires on its own: an edit that dies halfway must not freeze the reverse
# half forever.

LOCK_PATH = os.environ.get("EK_SYNC_LOCK") or os.path.join(
    CFG.state_dir, "push.lock")
LOCK_TTL = 3600
# held for the length of every run, so a push and a periodic run never overlap
RUN_LOCK_PATH = os.environ.get("EK_SYNC_RUNLOCK") or os.path.join(
    CFG.state_dir, "run.lock")


def lock_age():
    """Seconds since the push lock was taken, None when it is not held."""
    try:
        return max(0.0, time.time() - os.stat(LOCK_PATH).st_mtime)
    except OSError:
        return None


def take_lock():
    d = os.path.dirname(LOCK_PATH)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(LOCK_PATH, "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(), "host": socket.gethostname(),
                   "ts": datetime.datetime.now().astimezone()
                   .isoformat(timespec="seconds")}, f)


def drop_lock():
    try:
        os.unlink(LOCK_PATH)
        return True
    except OSError:
        return False


_ledger_lock_depth = 0


@contextlib.contextmanager
def ledger_lock():
    """Held for one read-change-write of a ledger file. Several processes on
    the sync host write them (ek_put, the drain, the loop stamping uids);
    without it the slower one puts back what it read and loses the other's
    change. Reentrant within a process; never held across a push."""
    global _ledger_lock_depth
    if _ledger_lock_depth:
        _ledger_lock_depth += 1
        try:
            yield
        finally:
            _ledger_lock_depth -= 1
        return
    path = os.path.join(CFG.state_dir, "ledger-write.lock")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        _ledger_lock_depth = 1
        try:
            yield
        finally:
            _ledger_lock_depth = 0


# --------------------------------------------------------------------------
# which entries the ledger wins on: the push-pending state
# --------------------------------------------------------------------------
# Calendar owns an existing event's start / end / calendar, and Reminders an
# existing reminder's due date; a push must not undo a drag or a new due date
# nobody has read back yet. So the ledger wins a push only for the entries
# written through ek_put since the last push that sent them. ek_put
# records each such id here, under the ledger lock and before the write; a
# push sends those with the ledger winning, reads every other entry back from
# Apple, and clears an id only after it was really sent. Reverse runs hold
# the listed ids, so a write is never read over before its push.
#
# {"complete": bool, "ids": {id: token}}. A token per write, so an id written
# again while a push runs is not cleared by that push. "complete" is set by
# the first push that finishes: until then (and when the file is missing or
# unreadable) earlier unpushed edits cannot be ruled out, and a push falls
# back to the old rule, the ledger winning for every event and reminder.

PENDING_PATH = os.environ.get("EK_SYNC_PENDING") or os.path.join(
    CFG.state_dir, "push-pending.json")
# the fields a push makes the ledger win on (names as html.parser gives them)
PUSH_FIELDS = ("data-start", "data-end", "data-calendar",
               "data-structuredlocation", "data-alarms", "data-video-call")
# the same for a reminder: its due date and the alarm that goes with it
REMINDER_PUSH_FIELDS = ("data-due", "data-alarms")


def load_pending():
    """(state, None) when the file reads, else (None, why)."""
    try:
        with open(PENDING_PATH, encoding="utf-8") as f:
            raw = f.read()
    except FileNotFoundError:
        return None, "no state file %s" % PENDING_PATH
    except OSError as e:
        return None, "state file unreadable (%s)" % e
    try:
        st = json.loads(raw)
        if not (isinstance(st, dict) and isinstance(st.get("ids"), dict)):
            raise ValueError("no ids")
    except ValueError as e:
        return None, "state file unreadable (%s)" % e
    return st, None


def _save_pending(st):
    os.makedirs(os.path.dirname(PENDING_PATH) or ".", exist_ok=True)
    tmp = PENDING_PATH + ".%d.tmp" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, PENDING_PATH)


def mark_pending(ids):
    """Record ids whose ledger version must win the next push. Call before the
    ledger write; raises OSError when it cannot record (refuse the write)."""
    ids = [i for i in ids if i]
    if not ids:
        return
    with ledger_lock():
        st, _ = load_pending()
        if st is None:
            # missing or unreadable: start over, unconfirmed, so the next
            # push still lets the ledger win everywhere
            st = {"complete": False, "ids": {}}
        tok = "%d-%d" % (time.time_ns(), os.getpid())
        for i in ids:
            st["ids"][i] = tok
        _save_pending(st)


def is_pending(eid):
    """True when the state file reads and lists this id (complete or not)."""
    st, _ = load_pending()
    return bool(st) and eid in st["ids"]


def settle_pending(snapshot, sent, kept):
    """After a good run: drop the ids it sent, unless written again since;
    keep `kept` (pushed with the ledger winning but not confirmed); mark the
    state confirmed. `snapshot` is the {id: token} the run started from."""
    with ledger_lock():
        st, why = load_pending()
        if st is None:
            if not why.startswith("no state file"):
                # corrupt now: rebuilding it could drop a write made during
                # the run, so leave it and let the next push fall back again
                emit({"push-state": "not-settled", "ok": False, "why": why})
                return
            st = {"ids": {}}
        cleared = 0
        for i, tok in (snapshot or {}).items():
            if i in sent and st["ids"].get(i) == tok:
                del st["ids"][i]
                cleared += 1
        tok = "%d-%d" % (time.time_ns(), os.getpid())
        for i in kept:
            st["ids"].setdefault(i, tok)
        st["complete"] = True
        _save_pending(st)
    emit({"push-state": "settled", "cleared": cleared,
          "pending": sorted(st["ids"])})


def run_lock():
    """Block until no other run holds the run lock; returns the open handle
    (closing it releases the lock)."""
    import fcntl
    d = os.path.dirname(RUN_LOCK_PATH)
    if d:
        os.makedirs(d, exist_ok=True)
    fh = open(RUN_LOCK_PATH, "a")
    fcntl.flock(fh, fcntl.LOCK_EX)
    return fh


# --------------------------------------------------------------------------
# div extraction
# --------------------------------------------------------------------------

_BLOCK_TAGS = {"p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
               "blockquote", "pre", "table", "tr"}
_PARA, _LINE = "\x00P", "\x00B"


def body_text(raw):
    """Body HTML text -> plain paragraphs separated by a blank line.

    Whitespace inside a paragraph collapses like a browser would; <br> keeps
    a line break. This is what goes into the Calendar notes.
    """
    paras = []
    for chunk in raw.split(_PARA):
        text = re.sub(r"\s+", " ", chunk).replace(_LINE, "\n")
        text = "\n".join(line.strip() for line in text.split("\n")).strip()
        if text:
            paras.append(text)
    return "\n\n".join(paras)


DAY_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")
MONTH_ONLY = re.compile(r"\d{4}-\d{2}")


def all_day_date(attrs):
    """The YYYY-MM-DD an ek-event is dated to, or None if it carries a time."""
    v = (attrs.get("data-start") or "").strip()
    return v if DAY_ONLY.fullmatch(v) else None


def all_day_end(attrs):
    """The YYYY-MM-DD an all-day ek-event runs through, or None for one day.

    Both ends are inclusive, matching EventKit: a band written 09-19..09-23
    covers five days. Only a bare date counts -- an instant here would mean the
    div was meant to be a timed event and is malformed, not a five-day band.
    """
    v = (attrs.get("data-end") or "").strip()
    start = (attrs.get("data-start") or "").strip()
    if DAY_ONLY.fullmatch(start) and v <= start:
        return None          # a band shrunk back to its first day: one day
    return v if DAY_ONLY.fullmatch(v) else None


def is_all_day(it):
    """An ek-event dated to one day: synced as an all-day event.

    This is the ordinary shape of a day's log entry; keeping it out of
    Calendar would show only the things that happened to have a clock time.
    """
    return it["kind"] == "ek-event" and bool(all_day_date(it["attrs"]))


def is_record_only(it):
    """An ek-event dated only by month: a record, never synced.

    A month has no honest all-day form -- a 30-day band would sit across the
    calendar claiming something happened on every one of those days. It stays
    in calendar.html for the timeline only. Also any ek-event marked
    data-sync="no".
    """
    if it["kind"] != "ek-event":
        return False
    # data-sync="no": a day-level log line kept out of Calendar (routine
    # entries that would crowd a day). Already synced? Mark data-deleted first.
    if it["attrs"].get("data-sync", "").strip().lower() == "no":
        return True
    return bool(
        MONTH_ONLY.fullmatch(it["attrs"].get("data-start", "").strip()))


class EkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items = []
        self._cur = None
        self._depth = 0
        self._text = []
        # The title is the div's own text up to its first child element; from
        # there on it is the body. Titles are pushed to Apple, so
        # a paragraph written under the title must never leak into it.
        self._in_body = False
        self._body = []

    def handle_starttag(self, tag, attrs):
        if self._cur is not None:
            self._in_body = True
            if tag in _BLOCK_TAGS:
                self._body.append(_PARA)
            elif tag == "br":
                self._body.append(_LINE)
            if tag == "div":
                self._depth += 1
            return
        a = dict(attrs)
        cls = a.get("class", "")
        if tag == "div" and cls in ("ek-reminder", "ek-event"):
            self._cur = {"kind": cls, "attrs": a}
            self._depth = 0
            self._text = []
            self._in_body = False
            self._body = []

    def handle_data(self, data):
        if self._cur is None:
            return
        (self._body if self._in_body else self._text).append(data)

    def handle_endtag(self, tag):
        if self._cur is None or tag != "div":
            return
        if self._depth:
            self._depth -= 1
            return
        self._cur["title"] = re.sub(r"\s+", " ", "".join(self._text)).strip()
        self._cur["body"] = body_text("".join(self._body))
        self.items.append(self._cur)
        self._cur = None


def extract(path):
    p = EkParser()
    p.feed(open(path, encoding="utf-8").read())
    for it in p.items:
        it["source"] = path
        if not it["attrs"].get("id"):
            sys.exit(f"VALIDATION: div without id in {path} ({it['title']!r})")
    return p.items


# Scanned when no files are given on the command line. Discovery is dynamic:
# there is no allowlist, so a home added under the configured `homes` globs
# is picked up on the next run. One file per type, at the home root only --
# the filename carries the type, so a documentation example elsewhere can
# never be mistaken for a live item.
SCAN_GLOBS = CFG.scan_globs()

# The ledger filename is authoritative for the kind it may hold. A div's
# class is kept for rendering, but when the two disagree the item is rejected
# rather than dispatched on the class.
KIND_BY_LEDGER = {"reminder.html": "ek-reminder", "calendar.html": "ek-event"}

# Apple's cross-machine identifier, stored by the loop, never hand-written.
# For events eventIdentifier is "<store-uuid>:<external>" and the store half
# differs per machine, while calendarItemExternalIdentifier is the same on
# every Mac. So both kinds store the EXTERNAL identifier, under one name.
UID_ATTR = "data-uid"
LEGACY_UID_ATTR = "data-event-uid"


def item_uid(attrs):
    """The stored Apple identifier (also read from the older data-event-uid)."""
    uid = attrs.get(UID_ATTR, "")
    if uid:
        return uid
    # legacy value was "<store-uuid>:<external>"; only the tail travels
    legacy = attrs.get(LEGACY_UID_ATTR, "")
    return legacy.split(":")[-1] if legacy else ""


def external_uid(obj):
    """Apple's cross-machine id for an EKEvent or EKReminder ('' if unavailable)."""
    try:
        return str(obj.calendarItemExternalIdentifier() or "")
    except Exception:
        return ""


def discover():
    """Every ledger under the configured homes, sorted, deduped."""
    seen, out = set(), []
    for g in SCAN_GLOBS:
        for f in sorted(glob.glob(os.path.expanduser(g))):
            f = os.path.abspath(f)
            # a home linked from the household mount belongs to the owner's
            # loop; two loops pushing one ledger would double every item
            if CFG.shared_mount and os.path.realpath(f).startswith(
                    os.path.realpath(CFG.shared_mount) + os.sep):
                continue
            if f not in seen:
                seen.add(f)
                out.append(f)
    return out


def project_prefix(path):
    """Short project tag from .../10_Projects/<folder>/... -> last _ token."""
    m = re.search(re.escape(orbit_config.PROJECTS_DIR) + r"/([^/]+)/", path)
    if not m:
        return None
    return m.group(1).split("_")[-1]


def with_prefix(title, prefix):
    if prefix and prefix.lower() not in title.lower():
        return f"[{prefix}] {title}"
    return title


# --------------------------------------------------------------------------
# EventKit access (auth plumbing forked from reminders-automation)
# --------------------------------------------------------------------------

def _ek(entity="reminders"):
    """Authorised EKEventStore for "reminders" or "events" (separate TCC grants)."""
    from Foundation import NSDate, NSRunLoop
    import EventKit

    def spin(ev, timeout):
        end = time.time() + timeout
        while not ev.is_set() and time.time() < end:
            NSRunLoop.currentRunLoop().runMode_beforeDate_(
                "kCFRunLoopDefaultMode", NSDate.dateWithTimeIntervalSinceNow_(0.1))
        return ev.is_set()

    store = EventKit.EKEventStore.alloc().init()
    done, state = threading.Event(), {}

    def on_access(granted, err):        # must return None
        state["granted"] = bool(granted)
        state["err"] = err
        done.set()

    # macOS 14+ splits the old single grant into per-entity "full access"
    # selectors; keep the pre-14 fallback so the script stays portable.
    if entity == "events":
        if store.respondsToSelector_(b"requestFullAccessToEventsWithCompletion:"):
            store.requestFullAccessToEventsWithCompletion_(on_access)
        else:
            store.requestAccessToEntityType_completion_(
                EventKit.EKEntityTypeEvent, on_access)
    elif store.respondsToSelector_(b"requestFullAccessToRemindersWithCompletion:"):
        store.requestFullAccessToRemindersWithCompletion_(on_access)
    else:
        store.requestAccessToEntityType_completion_(
            EventKit.EKEntityTypeReminder, on_access)
    if not spin(done, 45):
        sys.exit(f"Timed out waiting for the {entity} permission dialog.")
    if not state.get("granted"):
        sys.exit(f"{entity} access denied: {state.get('err')}")
    return store, EventKit, spin


FETCH_TRIES = (120, 180)   # seconds per attempt


def _fetch_all(store, spin, calendars):
    """All reminders in `calendars`. A cold remindd (the first run after a
    long gap) can take longer than 120 s to answer, while an immediate second
    fetch comes back in well under a minute. So a timed-out fetch is re-issued
    once before giving up, and each fetch logs its duration."""
    pred = store.predicateForRemindersInCalendars_(calendars)
    for attempt, limit in enumerate(FETCH_TRIES, 1):
        got, res = threading.Event(), {}

        def on_fetch(reminders, got=got, res=res):   # must return None
            res["r"] = list(reminders or [])
            got.set()

        t0 = time.time()
        store.fetchRemindersMatchingPredicate_completion_(pred, on_fetch)
        ok = spin(got, limit)
        emit({"fetch": "reminders", "attempt": attempt, "ok": ok,
              "seconds": round(time.time() - t0, 1),
              "count": len(res.get("r", []))})
        if ok:
            return res["r"]
    sys.exit("Timed out fetching reminders.")


def reminder_lists(store):
    """{name: list} for every allowed Reminders list that exists. Two lists
    with one name: the first wins, as it always did for LIST_NAME."""
    out = {}
    for c in store.calendarsForEntityType_(1):
        name = str(c.title())
        if name in ALLOWED_LISTS and name not in out:
            out[name] = c
    return out


def ensure_list(store, EventKit, name=None):
    name = name or LIST_NAME
    for c in store.calendarsForEntityType_(1):
        if c.title() == name:
            return c
    cal = EventKit.EKCalendar.calendarForEntityType_eventStore_(1, store)
    cal.setTitle_(name)
    cal.setSource_(store.defaultCalendarForNewReminders().source())
    ok, err = store.saveCalendar_commit_error_(cal, True, None)
    if not ok:
        sys.exit(f"Could not create Reminders list {name}: {err}")
    return cal


def _nsdate(iso):
    from Foundation import NSDate
    dt = datetime.datetime.fromisoformat(iso)
    return NSDate.dateWithTimeIntervalSince1970_(dt.timestamp())


def _wanted_alarm_keys(attrs):
    keys = []
    for al in json.loads(attrs.get("data-alarms", "[]")):
        if "absoluteDate" in al:
            ts = datetime.datetime.fromisoformat(al["absoluteDate"]).timestamp()
            keys.append(("abs", round(ts)))
        elif "relativeOffset" in al:
            keys.append(("rel", float(al["relativeOffset"])))
    return sorted(keys)


def _ek_alarm_keys(alarms):
    keys = []
    for al in alarms or []:
        d = al.absoluteDate()
        keys.append(("abs", round(d.timeIntervalSince1970())) if d
                    else ("rel", float(al.relativeOffset())))
    return sorted(keys)


# --------------------------------------------------------------------------
# a reminder's due date: Reminders is authoritative once the reminder exists
# --------------------------------------------------------------------------
# Changing a due date in the Reminders app has no agent behind it, exactly
# like dragging an event in Calendar. The reverse half reads the new date
# into the div (data-due, and the one alarm that goes with it), and a push
# does the same for every reminder ek_put has not written since the last
# push, instead of setting the ledger's older date again. Scope is
# deliberately narrow: the due date only. A title, an untick or a deletion
# made in the app is not read back.


def _component(v):
    """One NSDateComponents field as an int, None when it is not set
    (EventKit answers NSDateComponentUndefined, the largest integer)."""
    try:
        v = int(v)
    except (TypeError, ValueError):
        return None
    return v if 0 <= v < 100000 else None


def _zone(name):
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(name)
    except Exception:                    # e.g. "GMT+8": not an IANA zone
        return None


def reminder_actual(rem):
    """The due date Apple has for this reminder, in data-due form; None when
    it has none.

    data-due names no zone: it is wall-clock time on the sync host. A due
    date Reminders keeps in another zone (set while travelling) is converted,
    so the div and its absolute alarm name the same moment.
    """
    c = rem.dueDateComponents()
    if c is None:
        return None
    y, m, d = _component(c.year()), _component(c.month()), _component(c.day())
    if None in (y, m, d):
        return None
    hour = _component(c.hour())
    if hour is None:
        return {"year": y, "month": m, "day": d}
    minute = _component(c.minute()) or 0
    tz = c.timeZone()
    zone = _zone(str(tz.name())) if tz is not None else None
    local = _zone(local_tz_name())
    if zone is not None and local is not None:
        dt = datetime.datetime(y, m, d, hour, minute,
                               tzinfo=zone).astimezone(local)
        y, m, d, hour, minute = dt.year, dt.month, dt.day, dt.hour, dt.minute
    return {"year": y, "month": m, "day": d, "hour": hour, "minute": minute}


def _due_key(due):
    """A data-due value in comparable form: (y, m, d) for a day, with
    (h, min) added for a time, None for no due date. A missing minute is 0,
    so the same moment spelled two ways is not a change."""
    if not due:
        return None
    key = (int(due["year"]), int(due["month"]), int(due["day"]))
    if "hour" in due:
        key += (int(due["hour"]), int(due.get("minute", 0)))
    return key


def _due_moment(due):
    """A timed data-due as an instant on this Mac, in the form an
    absoluteDate alarm takes (the offset is the one of that date)."""
    naive = datetime.datetime(*_due_key(due))
    zone = _zone(local_tz_name())
    dt = naive.replace(tzinfo=zone) if zone is not None else naive.astimezone()
    return dt.isoformat(timespec="seconds")


def reminder_reverse_changes(attrs, actual):
    """{field: {"old","new"}} the div adopts from Apple; {} when the due
    date agrees.

    Only a different due date counts; an alarm changed by itself is not a
    change. The alarm follows the date: exactly one, at the due moment, when
    the new due date has a time (the ek-reminder rule), and none left pinned
    to the old moment when it has not. Relative alarms move by themselves and
    stay as written, and so does a timed reminder that was kept without one.
    """
    old_raw = attrs.get("data-due")
    if old_raw is None:
        # a div that leaves data-due out says nothing about the date: the
        # push leaves the one in Reminders alone, and none is read into it
        return {}
    old = json.loads(old_raw)
    if _due_key(old) == _due_key(actual):
        return {}
    compact = lambda v: json.dumps(v, separators=(",", ":"))  # noqa: E731
    changed = {"data-due": {"old": old_raw, "new": compact(actual)}}
    alarms_raw = attrs.get("data-alarms")
    alarms = json.loads(alarms_raw) if alarms_raw is not None else []
    absolute = any("absoluteDate" in al for al in alarms)
    timed = lambda due: bool(due) and "hour" in due  # noqa: E731
    want = None
    if timed(actual):
        if absolute or (not alarms and not timed(old)):
            want = [{"absoluteDate": _due_moment(actual)}]
    elif absolute:
        want = []
    # a reminder that says its state keeps state and date together: a date
    # given in the app to one that had none makes it scheduled, a date taken
    # off one that needs it makes it next, and a state without an alarm
    # (waiting, next) gets none with its new date
    state = ek_states.state_of(attrs)
    then = ek_states.state_for_date(state, bool(actual))
    if then != state:
        changed[ek_states.ATTR] = {"old": state, "new": then}
    if then in ek_states.RULES and not ek_states.RULES[then][1]:
        want = [] if alarms else None
    if want is not None and _wanted_alarm_keys(
            {"data-alarms": compact(want)}) != _wanted_alarm_keys(attrs):
        changed["data-alarms"] = {"old": alarms_raw, "new": compact(want)}
    return changed


def reminder_read_back(it, rem, hold=False):
    """Write the due date Reminders has into the div. Returns what happened:
    None (the div agrees), "updated", "held" (`hold`: the ledger's version is
    on its way, nothing written), "raced" (written through ek_put since this
    run read the ledger) or "failed" (the div could not be written). After
    the last two the caller must not push this reminder: that would set the
    ledger's older date over the one in Reminders."""
    a, eid = it["attrs"], it["attrs"]["id"]
    changed = reminder_reverse_changes(a, reminder_actual(rem))
    if not changed:
        return None
    uid = external_uid(rem)
    if hold:
        # "would_adopt", as on an event's hold line: old = the div, new =
        # Apple, the opposite of the push that is about to happen
        emit({"kind": "reminder", "id": eid, "action": "reverse-hold",
              "source_updated": False, "would_adopt": changed, "uid": uid})
        return "held"
    updates = {k: v["new"] for k, v in changed.items()}
    wrote = patch_source_div(it["source"], eid, updates, unless_pending=True)
    if wrote is None:
        emit({"kind": "reminder", "id": eid, "action": "reverse-hold",
              "source_updated": False, "would_adopt": changed, "uid": uid,
              "note": "written since this run began; its push decides"})
        return "raced"
    if not wrote:
        emit({"kind": "reminder", "id": eid, "action": "reverse-update",
              "ok": False, "source_updated": False, "changed": changed,
              "uid": uid, "err": "the div could not be written; the due "
                                 "date in Reminders is left as it is"})
        return "failed"
    a.update(updates)                   # the forward pass sees Apple's truth
    emit({"kind": "reminder", "id": eid, "action": "reverse-update",
          "source_updated": True, "changed": changed, "uid": uid})
    return "updated"


def sync_reminders(items, push=True):
    """Forward pass for reminders. `push` says where the ledger wins on the
    due date of an existing reminder: True = on every one (the old rule, and
    the default); a set = only on those ids; False = on none. Everywhere else
    a due date changed in Reminders is read into the div first."""
    if not items:
        return

    def wins(eid):
        return push is True or (not isinstance(push, bool) and eid in push)
    store, EventKit, spin = _ek()
    cal = ensure_list(store, EventKit)
    lists = reminder_lists(store)
    lists.setdefault(LIST_NAME, cal)
    existing = _fetch_all(store, spin, list(lists.values()))
    # Dedupe by token. Two writers (the sync host + a manual run on another
    # Mac) can both "create" the same token inside the CloudKit propagation
    # window. Keep one -- a completed copy if
    # any (so the reverse pass never loses a tick), else the earliest
    # created -- remove the rest, so the race heals itself on the next run.
    groups = {}
    for r in existing:
        m = re.search(r"ek:(\S+)", str(r.notes() or ""))
        if m:
            groups.setdefault(m.group(1), []).append(r)
    by_token = {}
    for tok, rs in groups.items():
        if len(rs) == 1:
            by_token[tok] = rs[0]
            continue

        def _keep_order(r):
            cd = r.creationDate()
            return (0 if r.isCompleted() else 1,
                    cd.timeIntervalSince1970() if cd else float("inf"))

        rs.sort(key=_keep_order)
        keep, removed = rs[0], 0
        for r in rs[1:]:
            ok, err = store.removeReminder_commit_error_(r, True, None)
            if ok:
                removed += 1
            else:
                emit({"kind": "reminder", "id": tok, "action": "dedupe-fail",
                      "err": str(err)})
        emit({"kind": "reminder", "id": tok, "action": "dedupe",
              "found": len(rs), "removed": removed,
              "kept": str(keep.calendarItemIdentifier())})
        by_token[tok] = keep

    from Foundation import NSDateComponents

    def one(it):
        a, eid = it["attrs"], it["attrs"]["id"]
        rem = by_token.get(eid)
        if rem is None and item_uid(a):
            # the div says Apple had it once. Its notes may have lost the
            # token: ask by identifier. Gone by both routes means it was
            # removed in Reminders (or moved to a list ek does not watch):
            # report it, as the event pass does, instead of making a copy.
            rem = _by_external_uid(store, item_uid(a), want_event=False)
            if rem is None:
                emit({"kind": "reminder", "id": eid, "action": "reminder-missing",
                      "ok": False, "uid": item_uid(a),
                      "err": "gone from Reminders (deleted on a device, or in "
                             "a list ek does not watch); not recreated. Retire "
                             "it with data-deleted, or put it again under a "
                             "new id"})
                return
        action = "update" if rem else "create"
        if rem is not None and not wins(eid) and not rem.isCompleted():
            # nobody wrote this id since the last push: a due date that
            # differs was changed in Reminders, and it is the one that stands
            if reminder_read_back(it, rem) in ("raced", "failed"):
                return
        bad = ek_states.errors(a)
        if bad:
            # a hand edit: the writer refuses such a div. Pushing half of it
            # would ring an alarm the state says does not exist.
            emit({"kind": "reminder", "id": eid, "action": "error-invalid",
                  "ok": False, "uid": item_uid(a), "err": "; ".join(bad)})
            return
        # The ledger names the list with data-list, else with data-state,
        # and then decides: a reminder found in another list is moved. A
        # reminder that names neither goes to the default list when new and
        # stays wherever the user put it afterwards.
        state = ek_states.state_of(a)
        want = ek_states.list_for(CFG, a)
        if want and want not in lists and want in CFG.reminder_states.values() \
                and want not in CFG.named_reminder_lists:
            try:
                lists[want] = ensure_list(store, EventKit, want)
            except SystemExit as e:     # this reminder waits; the run goes on
                emit({"kind": "reminder", "id": eid, "action": action,
                      "ok": False, "list": want, "state": state,
                      "err": "%s; nothing written" % e})
                return
            emit({"kind": "reminder", "id": eid, "action": "list-created",
                  "list": want, "state": state})
        if want and want not in lists:
            emit({"kind": "reminder", "id": eid, "action": action, "ok": False,
                  "err": "Reminders list %r %s; nothing written" % (
                      want, "does not exist (lists are never created; make it "
                      "in the Reminders app)" if want in ALLOWED_LISTS
                      else "is not in reminder_list / reminder_lists")})
            return
        moved = None
        if rem is None:
            rem = EventKit.EKReminder.reminderWithEventStore_(store)
            rem.setCalendar_(lists[want] if want else cal)
        elif want and str(rem.calendar().title()) != want and rem.isCompleted():
            # ticked in the old list and not read back yet: the move would
            # make an open copy and lose the tick. Take the tick instead.
            cd = rem.completionDate()
            date = (datetime.datetime.fromtimestamp(cd.timeIntervalSince1970())
                    if cd else datetime.datetime.now()).strftime("%Y-%m-%d")
            updated = patch_source_div(it["source"], eid, {"data-completed": date})
            emit({"kind": "reminder", "id": eid, "action": "completed",
                  "date": date, "source_updated": updated,
                  "note": "ticked before its move to %s; not moved" % want})
            return
        elif want and str(rem.calendar().title()) != want:
            # EventKit refuses to change a saved reminder's list in an iCloud
            # account ("Moving between lists is unsupported in this account"),
            # so a move is remove + create. Remove first: if the create then
            # fails, the next run sees no reminder and creates it, whereas a
            # leftover old copy would win the dedupe and undo the move.
            moved = {"old": str(rem.calendar().title()), "new": want}
            # forget the old uid first: if the create below fails, an empty
            # uid ("Apple never had it") lets the next run make it, instead
            # of reporting it missing for ever
            if item_uid(a):
                if not patch_source_div(it["source"], eid,
                                        {UID_ATTR: "", LEGACY_UID_ATTR: ""}
                                        if a.get(LEGACY_UID_ATTR) else
                                        {UID_ATTR: ""}):
                    emit({"kind": "reminder", "id": eid, "action": action,
                          "ok": False, "list": want, "moved": moved,
                          "err": "could not clear the old uid in the ledger; "
                                 "not moved"})
                    return
                a[UID_ATTR] = ""
                a.pop(LEGACY_UID_ATTR, None)
            ok, err = store.removeReminder_commit_error_(rem, True, None)
            if not ok:
                emit({"kind": "reminder", "id": eid, "action": action,
                      "ok": False, "list": want, "moved": moved,
                      "err": "could not remove the old copy: %s" % err})
                return
            rem = EventKit.EKReminder.reminderWithEventStore_(store)
            rem.setCalendar_(lists[want])
        rem.setTitle_(with_prefix(it["title"], project_prefix(it["source"])))
        rem.setNotes_(f"ek:{eid}\n{it['source']}#{eid}")
        due = json.loads(a.get("data-due", "null"))
        have = reminder_actual(rem)
        if due and _due_key(due) != _due_key(have):
            # only a different date is set: writing the same one again would
            # strip the time zone Reminders keeps with a date set in the app
            c = NSDateComponents.alloc().init()
            c.setYear_(due["year"]); c.setMonth_(due["month"]); c.setDay_(due["day"])
            if "hour" in due:
                c.setHour_(due["hour"]); c.setMinute_(due.get("minute", 0))
            rem.setDueDateComponents_(c)
        elif "data-due" in a and due is None:
            # Explicit JSON null clears a due date; omission leaves it alone.
            # (Where the ledger does not win, a date Reminders has was read
            # into the div above, so this only clears what ek_put wrote.)
            rem.setDueDateComponents_(None)
        if a.get("data-priority"):
            rem.setPriority_(int(a["data-priority"]))
        # Rewriting identical alarms every run leaves a deleted Alarm record
        # behind each time and floods the CloudKit upload queue.
        if _ek_alarm_keys(rem.alarms()) != _wanted_alarm_keys(a):
            for old in list(rem.alarms() or []):
                rem.removeAlarm_(old)
            for al in json.loads(a.get("data-alarms", "[]")):
                if "absoluteDate" in al:
                    rem.addAlarm_(EventKit.EKAlarm.alarmWithAbsoluteDate_(
                        _nsdate(al["absoluteDate"])))
                elif "relativeOffset" in al:
                    rem.addAlarm_(EventKit.EKAlarm.alarmWithRelativeOffset_(
                        float(al["relativeOffset"])))
        ok, err = store.saveReminder_commit_error_(rem, True, None)
        uid = _stamp_uid(it, rem) if ok else ""
        out = {"kind": "reminder", "id": eid, "action": action,
               "ok": bool(ok), "uid": uid, "err": str(err) if err else None}
        if want:
            out["list"] = want
        if state:
            out["state"] = state
        if moved:
            out["moved"] = moved
        emit(out)

    for it in items:
        try:
            one(it)
        except Exception as exc:     # one unreadable div: report, go on
            emit({"kind": "reminder", "id": it["attrs"].get("id"),
                  "action": "error-invalid", "ok": False, "uid": "",
                  "err": f"{type(exc).__name__}: {exc}"})


# --------------------------------------------------------------------------
# Calendar events via EventKit
# --------------------------------------------------------------------------
# EventKit, not AppleScript: under launchd Calendar.app is not running and
# cannot be launched, while EventKit talks to the calendar store directly.

_RRULE_FREQ = {"DAILY": 0, "WEEKLY": 1, "MONTHLY": 2, "YEARLY": 3}
_RRULE_DAY = {"SU": 1, "MO": 2, "TU": 3, "WE": 4, "TH": 5, "FR": 6, "SA": 7}
_EK_SPAN_THIS, _EK_SPAN_FUTURE = 0, 1


def event_description(it):
    """Build the Calendar description, including native video-call metadata."""
    a, eid = it["attrs"], it["attrs"]["id"]
    desc = f"ek:{eid}\n{it['source']}#{eid}"
    video_call = a.get("data-video-call", "").strip()
    if video_call:
        desc += ("\n\n----( Video Call )----\n"
                 f"{video_call}\n"
                 "---===---")
    return desc


NOTES_BLOCK_START = "----( %s )----" % CFG.notes_marker
NOTES_BLOCK_END = "----( /%s )----" % CFG.notes_marker
_NOTES_BLOCK_RE = re.compile(
    r"\n*" + re.escape(NOTES_BLOCK_START) + r"\n.*?\n" + re.escape(NOTES_BLOCK_END) + r"\n?",
    re.S)


def notes_block(it):
    """The div's body as the loop's own delimited block in the Calendar notes."""
    body = it.get("body", "")
    return "%s\n%s\n%s" % (NOTES_BLOCK_START, body, NOTES_BLOCK_END) if body else ""


def strip_notes_block(notes):
    return _NOTES_BLOCK_RE.sub("", str(notes or "").replace("\r\n", "\n"))


def event_notes(it):
    """Notes for a new event: the token header, then the notes block if any."""
    block = notes_block(it)
    return event_description(it) + ("\n\n" + block if block else "")


def notes_to_push(it, apple_notes, apple_recurring):
    """New notes when the notes block in Apple differs from the div's body, else None.

    Only the loop's delimited block is ever replaced: whatever else the notes
    hold (the token header, a video-call block, text the user wrote on an
    adopted event) is kept byte for byte. The ledger wins inside the block.
    """
    if apple_recurring or it["attrs"].get("data-recurrence", "").strip():
        return None
    block = notes_block(it)
    want = strip_notes_block(apple_notes).rstrip() + ("\n\n" + block if block else "")
    norm = lambda text: str(text or "").replace("\r\n", "\n").strip()
    return want if norm(want) != norm(apple_notes) else None


_LOOP_NOTES_RE = re.compile(
    r"ek:\S+\n\S+#\S+"
    r"(\n+----\( Video Call \)----\n.*?\n---===---)?\s*$", re.S)


def notes_are_loop_owned(apple_notes):
    """True when the notes hold nothing but what the loop itself wrote.

    An adopted hand-made event keeps the user's own text under the token, and
    the adopt rule promises the loop never writes over it. --push
    rebuilds the whole notes body -- that is where data-video-call lives -- so
    it has to ask this first.
    """
    rest = strip_notes_block(apple_notes).replace("\r\n", "\n").strip()
    return bool(_LOOP_NOTES_RE.match(rest))


def notes_to_push_full(it, apple_notes, apple_recurring):
    """--push: the whole notes body rebuilt from the div, or None.

    The ordinary notes_to_push only ever replaces the notes block, so a changed
    data-video-call could never reach Apple. Under --push the div owns the
    header too, but still only on an event the loop owns outright.
    """
    if apple_recurring or it["attrs"].get("data-recurrence", "").strip():
        return None
    if not notes_are_loop_owned(apple_notes) or \
            it["attrs"].get("data-adopted", "").strip():
        return None
    want = event_notes(it)
    norm = lambda text: str(text or "").replace("\r\n", "\n").strip()
    return want if norm(want) != norm(apple_notes) else None


def event_title(it):
    """The Calendar title the loop gives an event it creates."""
    return with_prefix(it["title"], project_prefix(it["source"]))


def title_to_push(it, apple_title, apple_notes, apple_recurring):
    """The div's title when an existing event's title drifted from it, else None.

    Only an event whose notes are exactly what the loop wrote is touched. An
    adopted hand-made event keeps the user's notes under the token, and the
    adopt rule promises its title stays as the user wrote it.
    Recurring events are left alone: the token scan returns one occurrence,
    and saving that would detach it from its series.
    """
    if apple_recurring or it["attrs"].get("data-recurrence", "").strip():
        return None
    if it["attrs"].get("data-adopted", "").strip():
        return None                     # adopted: the title is the user's
    norm = lambda text: str(text or "").replace("\r\n", "\n").strip()
    if norm(strip_notes_block(apple_notes)) != norm(event_description(it)):
        return None
    want = event_title(it)
    return want if str(apple_title or "") != want else None


def event_location(attrs):
    """The location line Apple should carry, or None when the div names none.

    html.parser lowercases attribute names, hence data-structuredlocation.
    """
    loc = json.loads(attrs.get("data-structuredlocation", "null"))
    if not loc:
        return None
    return "\n".join(str(v) for v in (loc.get("title"), loc.get("address")) if v)


def event_geo(attrs):
    """(lat, lon) of the div's place, or None when it names none."""
    try:
        loc = json.loads(attrs.get("data-structuredlocation", "null"))
        lat, lon = float(loc["lat"]), float(loc["lon"])
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    return lat, lon


def _geo_location(lat, lon):
    """A CLLocation, or None when this Python has no CoreLocation (the
    place then goes to Apple as text only)."""
    try:
        import CoreLocation
    except ImportError:
        return None
    return CoreLocation.CLLocation.alloc().initWithLatitude_longitude_(lat, lon)


def _event_geo(ev):
    try:
        sl = ev.structuredLocation()
        g = sl.geoLocation() if sl is not None else None
        c = g.coordinate() if g is not None else None
    except AttributeError:
        return None
    if c is None:
        return None
    # without CoreLocation imported, PyObjC hands CLLocationCoordinate2D
    # back as a plain (latitude, longitude) tuple
    if isinstance(c, tuple):
        return (float(c[0]), float(c[1])) if len(c) >= 2 else None
    return (c.latitude, c.longitude)


def _set_location(ev, attrs, EventKit):
    """The div's place onto the Apple event: an EKStructuredLocation with
    coordinates when the div has them and CoreLocation imports (Maps,
    travel time and the map preview work), else the text lines."""
    text, geo = event_location(attrs), event_geo(attrs)
    loc = _geo_location(*geo) if text and geo else None
    if loc is not None:
        sl = EventKit.EKStructuredLocation.locationWithTitle_(text)
        sl.setGeoLocation_(loc)
        ev.setStructuredLocation_(sl)
    else:
        ev.setLocation_(text)


def event_alarm_offsets(attrs, all_day=False):
    """Return relative alarm offsets in seconds; absent means at start.

    Except on an all-day record, where "at start" is midnight and the entry is
    a log of something that already happened, not something to show up for:
    absent means no alarm. Writing data-alarms explicitly still wins.
    """
    raw = attrs.get("data-alarms")
    if raw is None and all_day:
        return []
    alarms = json.loads(raw) if raw is not None else [{"relativeOffset": 0}]
    return [int(al["relativeOffset"]) for al in alarms
            if "relativeOffset" in al]


def _parse_until(v):
    """RFC 5545 UNTIL -> aware datetime (Z = UTC, bare = local wall clock)."""
    v = v.strip().upper()
    for fmt, utc in (("%Y%m%dT%H%M%SZ", True), ("%Y%m%dT%H%M%S", False),
                     ("%Y%m%d", False)):
        try:
            dt = datetime.datetime.strptime(v, fmt)
        except ValueError:
            continue
        return dt.replace(tzinfo=datetime.timezone.utc) if utc else dt.astimezone()
    raise ValueError(f"bad UNTIL {v!r}")


def parse_rrule(text):
    """RFC 5545 RRULE string -> the pieces EKRecurrenceRule is built from.

    EventKit has no RFC 5545 parser, so the spec's literal `data-recurrence`
    value is translated here. `freq` comes out as the EKRecurrenceFrequency
    constant and `byday` as (weekNumber, EKWeekday) pairs. Anything EventKit
    cannot express raises: per spec a bad div is a visible error, never a
    silent skip.
    """
    parts = {}
    for chunk in text.replace("RRULE:", "", 1).split(";"):
        if not chunk.strip():
            continue
        k, _, v = chunk.partition("=")
        parts[k.strip().upper()] = v.strip()
    freq = parts.pop("FREQ", "").upper()
    if freq not in _RRULE_FREQ:
        raise ValueError(f"unsupported FREQ {freq!r} in recurrence {text!r}")
    out = {"freq": _RRULE_FREQ[freq], "interval": int(parts.pop("INTERVAL", 1)),
           "byday": [], "bymonthday": [], "bymonth": [], "byweekno": [],
           "byyearday": [], "bysetpos": [], "until": None, "count": None}
    if out["interval"] < 1:
        raise ValueError(f"INTERVAL must be >= 1 in recurrence {text!r}")
    for day in filter(None, parts.pop("BYDAY", "").split(",")):
        m = re.fullmatch(r"([+-]?\d+)?([A-Z]{2})", day.strip().upper())
        if not m or m.group(2) not in _RRULE_DAY:
            raise ValueError(f"bad BYDAY {day!r} in recurrence {text!r}")
        out["byday"].append((int(m.group(1) or 0), _RRULE_DAY[m.group(2)]))
    for key, field in (("BYMONTHDAY", "bymonthday"), ("BYMONTH", "bymonth"),
                       ("BYWEEKNO", "byweekno"), ("BYYEARDAY", "byyearday"),
                       ("BYSETPOS", "bysetpos")):
        out[field] = [int(v) for v in filter(None, parts.pop(key, "").split(","))]
    until, count = parts.pop("UNTIL", ""), parts.pop("COUNT", "")
    if until and count:
        raise ValueError(f"UNTIL and COUNT are mutually exclusive: {text!r}")
    if until:
        out["until"] = _parse_until(until)
    if count:
        out["count"] = int(count)
    parts.pop("WKST", None)          # EventKit takes the week start from locale
    if parts:
        raise ValueError("unsupported recurrence part(s) %s in %r"
                         % (",".join(sorted(parts)), text))
    return out


def _recurrence_rule(p, EventKit):
    from Foundation import NSDate
    days = [EventKit.EKRecurrenceDayOfWeek.dayOfWeek_weekNumber_(d, n)
            for n, d in p["byday"]]
    end = None
    if p["until"]:
        end = EventKit.EKRecurrenceEnd.recurrenceEndWithEndDate_(
            NSDate.dateWithTimeIntervalSince1970_(p["until"].timestamp()))
    elif p["count"]:
        end = EventKit.EKRecurrenceEnd.recurrenceEndWithOccurrenceCount_(p["count"])
    return EventKit.EKRecurrenceRule.alloc().\
        initRecurrenceWithFrequency_interval_daysOfTheWeek_daysOfTheMonth_monthsOfTheYear_weeksOfTheYear_daysOfTheYear_setPositions_end_(
            p["freq"], p["interval"], days or None, p["bymonthday"] or None,
            p["bymonth"] or None, p["byweekno"] or None, p["byyearday"] or None,
            p["bysetpos"] or None, end)


def _ts(iso):
    return datetime.datetime.fromisoformat(iso).timestamp()


def local_tz_name():
    """The Mac's IANA zone name, e.g. "America/Los_Angeles".

    EventKit reports no timeZone for a floating event, so the reverse pass has
    to name a zone itself. It must be the *zone*, never the offset that happens
    to be in force today: a winter event and a summer event in one zone carry
    different offsets, and writing today's offset would move one by an hour.
    """
    try:
        from Foundation import NSTimeZone
        name = str(NSTimeZone.localTimeZone().name())
        if name:
            return name
    except Exception:                    # no PyObjC (plain-python test run)
        pass
    if os.path.islink("/etc/localtime"):
        return os.path.realpath("/etc/localtime").split("/zoneinfo/")[-1]
    return "UTC"


def iso_in_tz(epoch, tzname):
    """POSIX timestamp -> ISO8601 with seconds and the offset of *that date*."""
    from zoneinfo import ZoneInfo
    try:
        tz = ZoneInfo(tzname)
    except Exception:                    # e.g. "GMT+8": not an IANA zone
        tz = None
    dt = (datetime.datetime.fromtimestamp(epoch, tz) if tz
          else datetime.datetime.fromtimestamp(epoch).astimezone())
    return dt.isoformat(timespec="seconds")


def event_actual(ev, fallback_tz=None):
    """What Apple currently says about this event, in div-attribute form.

    An all-day event reports back in the day-only notation the div uses, never
    an instant: a timestamp would let the reverse pass quietly turn the record
    into a timed event. data-end is the last day of a multi-day band, and None
    when the band is one day, which is the shape a lone record's div has.
    """
    tz = ev.timeZone()
    name = str(tz.name()) if tz is not None else (fallback_tz or local_tz_name())
    if ev.isAllDay():
        zone = fallback_tz or local_tz_name()
        start = iso_in_tz(ev.startDate().timeIntervalSince1970(), zone)[:10]
        end = iso_in_tz(ev.endDate().timeIntervalSince1970(), zone)[:10]
        return {"data-start": start, "data-end": end if end != start else None,
                "data-calendar": str(ev.calendar().title())}
    return {"data-start": iso_in_tz(ev.startDate().timeIntervalSince1970(), name),
            "data-end": iso_in_tz(ev.endDate().timeIntervalSince1970(), name),
            "data-calendar": str(ev.calendar().title())}


def _instant(v):
    try:
        return datetime.datetime.fromisoformat(v).timestamp()
    except (TypeError, ValueError):
        return None


def event_reverse_changes(attrs, actual, default_cal=None):
    """{field: {"old","new"}} the div needs to adopt from Apple; {} if in sync.

    Times compare as *instants*, not strings: the same moment written in
    another offset is not a change, so a div the user wrote by hand in a
    different notation is never churned (and the pass cannot loop).
    """
    changed = {}
    if DAY_ONLY.fullmatch(actual["data-start"] or ""):
        # Apple still has it as all-day: compare bare dates on both ends, and
        # never write an instant -- that is what makes a div a timed event.
        old, new = (attrs.get("data-start") or "").strip(), actual["data-start"]
        if old != new:
            changed["data-start"] = {"old": old, "new": new}
        old = (attrs.get("data-end") or "").strip()
        if actual["data-end"]:
            if old != actual["data-end"]:
                changed["data-end"] = {"old": old, "new": actual["data-end"]}
        elif old and old != new:
            # a band shrunk to one day. set_tag_attrs cannot delete an
            # attribute (None would land as the text "None"), so the div ends
            # on its start day, which all_day_end reads as one day
            changed["data-end"] = {"old": old, "new": new}
    else:
        for field in ("data-start", "data-end"):
            old, new = attrs.get(field), actual[field]
            o, n = _instant(old), _instant(new)
            if o is None or n is None or abs(o - n) >= 1:
                changed[field] = {"old": old, "new": new}
    old_cal = attrs.get("data-calendar", default_cal or DEFAULT_CAL)
    if actual.get("data-calendar") and actual["data-calendar"] != old_cal:
        changed["data-calendar"] = {"old": old_cal,
                                    "new": actual["data-calendar"]}
    return changed


def event_push_changes(it, ev):
    """{field: {"old","new"}} Apple must adopt from the div under --push; {} if in sync.

    The mirror of event_reverse_changes, and deliberately the same field set
    plus the two the reverse half never owned (location, alarms). Only --push
    ever calls it: on an ordinary run pushing these would undo the drag the
    user just made in the Calendar UI.
    """
    a = it["attrs"]
    actual = event_actual(ev)
    day = all_day_date(a)
    changed = {}
    apple_day = bool(DAY_ONLY.fullmatch(actual["data-start"] or ""))
    if day:
        # The div is all-day. Push both bare dates, plus the all-day flag when
        # Apple has drifted off it. _apply_push rebuilds the whole band from
        # data-start, so that key alone is what makes the write happen.
        day_end = all_day_end(a)
        if (actual["data-start"] != day or actual["data-end"] != day_end
                or not apple_day):
            changed["data-start"] = {"old": actual["data-start"], "new": day}
            if day_end:
                changed["data-end"] = {"old": actual["data-end"], "new": day_end}
    else:
        # The div is timed. If Apple still has it all-day, both ends must be
        # pushed: _apply_push only sets the end when data-end is in changed.
        for field in ("data-start", "data-end"):
            want = a.get(field)
            o, n = _instant(actual[field]), _instant(want)
            if apple_day or o is None or n is None or abs(o - n) >= 1:
                changed[field] = {"old": actual[field], "new": want}
    want_cal = event_calendar(it)
    if actual["data-calendar"] != want_cal:
        changed["data-calendar"] = {"old": actual["data-calendar"],
                                    "new": want_cal}
    # no data-structuredLocation means no location (a hand-written
    # address is never legal, so "absent" cannot mean "keep whatever is there")
    want_loc, old_loc = event_location(a), str(ev.location() or "")
    if (want_loc or "") != old_loc:
        changed["data-structuredlocation"] = {"old": old_loc, "new": want_loc}
    elif want_loc and event_geo(a) and _geo_location(*event_geo(a)) is not None:
        # same text, but Apple lacks the coordinates (or has others)
        have, want = _event_geo(ev), event_geo(a)
        if have is None or max(abs(have[0] - want[0]),
                               abs(have[1] - want[1])) > 1e-5:
            changed["data-structuredlocation"] = {
                "old": old_loc, "new": want_loc, "geo": list(want)}
    want_alarms = sorted(event_alarm_offsets(a, all_day=bool(day)))
    old_alarms = sorted(int(al.relativeOffset()) for al in (ev.alarms() or [])
                        if al.absoluteDate() is None)
    if want_alarms != old_alarms:
        changed["data-alarms"] = {"old": old_alarms, "new": want_alarms}
    return changed


def _apply_push(ev, it, changed, cal, EventKit):
    """Write the fields event_push_changes found onto the Apple event."""
    from Foundation import NSDate
    a = it["attrs"]
    day = all_day_date(a)
    if "data-start" in changed:
        if day:
            ev.setAllDay_(True)
            ev.setStartDate_(NSDate.dateWithTimeIntervalSince1970_(_ts(day)))
            ev.setEndDate_(NSDate.dateWithTimeIntervalSince1970_(
                _ts(all_day_end(a) or day)))
        else:
            ev.setAllDay_(False)
            ev.setStartDate_(NSDate.dateWithTimeIntervalSince1970_(
                _ts(a["data-start"])))
    if "data-end" in changed and not day:
        # the all-day branch above already set both ends from the bare dates;
        # running this too would put an instant on an all-day event.
        ev.setEndDate_(NSDate.dateWithTimeIntervalSince1970_(_ts(a["data-end"])))
    if "data-calendar" in changed:
        ev.setCalendar_(cal)
    if "data-structuredlocation" in changed:
        _set_location(ev, a, EventKit)
    if "data-alarms" in changed:
        for old in list(ev.alarms() or []):
            ev.removeAlarm_(old)
        for offset in event_alarm_offsets(a, all_day=bool(day)):
            ev.addAlarm_(EventKit.EKAlarm.alarmWithRelativeOffset_(float(offset)))


def _writable_calendars(store, EventKit):
    """title -> writable EKCalendar. Calendars are never auto-created."""
    idx = {}
    for c in store.calendarsForEntityType_(EventKit.EKEntityTypeEvent):
        if c.allowsContentModifications():
            idx.setdefault(str(c.title()), c)
    return idx


def scan_span(items, pad=365 * 86400):
    """(lo, hi) epoch bounds covering these divs, padded a year each way.

    An all-day record carries no data-end, so its own day is both ends of its
    span; data-end must not be read unconditionally.
    """
    def end_of(a):
        return a.get("data-end") or a["data-start"]
    lo = min(_ts(i["attrs"]["data-start"]) for i in items) - pad
    hi = max(_ts(end_of(i["attrs"])) for i in items) + pad
    return lo, hi


# EventKit silently shortens predicateForEventsWithStartDate:endDate:calendars:
# to its first four years ("if the span is greater than four years, it is
# shortened to the first four years", EKEventStore docs). scan_span pads a
# year each way, so one old div could push the newest event past the cut and
# the push would build it again on every run. Every date query goes through
# _events_between, in slices comfortably under the limit.
_EK_QUERY_SLICE = 3 * 365 * 86400


def _events_between(store, calendars, lo, hi):
    """Every event in these calendars between two epochs, however far apart.

    Slices the window so no single predicate asks for more than three years,
    then unions the answers. One event can straddle a slice boundary and come
    back twice, so hits are deduped by Apple's identifier plus start instant
    (occurrences of one series share the identifier and differ by start).
    """
    from Foundation import NSDate
    out, seen = [], set()
    a = lo
    while a < hi:
        b = min(a + _EK_QUERY_SLICE, hi)
        pred = store.predicateForEventsWithStartDate_endDate_calendars_(
            NSDate.dateWithTimeIntervalSince1970_(a),
            NSDate.dateWithTimeIntervalSince1970_(b), list(calendars))
        for ev in store.eventsMatchingPredicate_(pred) or []:
            key = (str(ev.eventIdentifier() or id(ev)),
                   float(ev.startDate().timeIntervalSince1970()))
            if key not in seen:
                seen.add(key)
                out.append(ev)
        a = b
    return out


def _scan_calendar(store, cal, items):
    """({ek token: EKEvent}, [events carrying no token]) for one calendar.

    EventKit can only search a bounded date range (unlike the AppleScript
    "every event whose description contains ..."), so the window is the span
    of these divs padded a year each way — enough that rescheduling a div
    still finds the event it already created instead of making a second one.
    The token-less half is what _adoptable() picks hand-made events out of.
    """
    lo, hi = scan_span(items)
    tokened, plain = {}, []
    for ev in _events_between(store, [cal], lo, hi):
        m = re.search(r"ek:(\S+)", str(ev.notes() or ""))
        if m:
            tokened.setdefault(m.group(1), ev)
        else:
            plain.append(ev)
    return tokened, plain


def _scan_tokens(store, calendars, items):
    """{ek token: [EKEvent]} across *several* calendars (reverse pass).

    _scan_calendar answers "does this div's calendar already hold it"; this one
    answers "where did the user put it", so it looks in every allowed calendar
    and keeps *all* hits — two hits is the conflict case, not a coin flip.
    """
    if not calendars:
        return {}
    pad = 365 * 86400
    starts = [t for t in (_instant(i["attrs"].get("data-start")) for i in items)
              if t is not None]
    # a one-day all-day record has no data-end: its start bounds the window
    ends = [t for t in (_instant(i["attrs"].get("data-end") or
                                 i["attrs"].get("data-start")) for i in items)
            if t is not None]
    if not starts or not ends:
        return {}
    idx = {}
    for ev in _events_between(store, list(calendars),
                              min(starts) - pad, max(ends) + pad):
        m = re.search(r"ek:(\S+)", str(ev.notes() or ""))
        if m:
            idx.setdefault(m.group(1), []).append(ev)
    return idx


def _event_by_uid(store, uid):
    """The event Apple filed under this identifier, or None (reverse pass).

    This is the primary lookup, because it is the only one with no blind spot:
    _scan_tokens is bounded by a date window and reads the ek: token out of the
    notes, so it loses an event the user dragged years away, and it loses one
    whose notes they edited. eventWithIdentifier_ is neither bounded nor
    content-based -- once a div has stored its uid, the event stays findable.

    A stale identifier just answers None and the token scan takes over; an
    EventKit failure does the same, because "the store errored" must never be
    reported as "the user deleted it" (that answer blocks the forward pass).
    """
    return _by_external_uid(store, uid, want_event=True)


def _by_external_uid(store, uid, want_event):
    """The single EKEvent / EKReminder Apple files under this external id.

    calendarItemsWithExternalIdentifier_ answers a LIST because one external id
    can name several calendar items (detached occurrences of a series). One hit
    is the answer; several is ambiguity, which this returns None for so the
    token scan turns it into a reported conflict rather than a coin flip.
    A recurring master answers with a single item, so the ordinary case is
    unaffected.
    """
    if not uid:
        return None
    try:
        found = store.calendarItemsWithExternalIdentifier_(uid) or []
    except Exception:
        return None
    hits = [i for i in found
            if bool(getattr(i, "eventIdentifier", None)) is want_event]
    return hits[0] if len(hits) == 1 else None


ADOPTED_ATTR = "data-adopted"


def _invite(ev):
    """True when someone else organised it (ek_untracked.is_invite)."""
    try:
        org = ev.organizer()
    except AttributeError:
        return False
    return bool(org is not None and not org.isCurrentUser())


def _token_in(notes):
    m = re.search(r"ek:(\S+)", str(notes or ""))
    return m.group(1) if m else None


def is_adopted(it, apple_notes):
    """True for a hand-made event the loop took over: the div says so
    (data-adopted, stamped when it was adopted), or the notes hold text the
    loop did not write. The div is the reliable half: an adopted event whose
    user left the notes empty looks loop-made from the notes alone."""
    return bool(it["attrs"].get(ADOPTED_ATTR, "").strip()) or \
        not notes_are_loop_owned(apple_notes)


def _mark_adopted(it):
    """Write data-adopted=<today> into the div (a system field, like
    data-uid), so title, time, alarms and place stay the user's for good."""
    a = it["attrs"]
    if a.get(ADOPTED_ATTR):
        return
    today = datetime.date.today().isoformat()
    a[ADOPTED_ATTR] = today
    if it.get("source"):
        patch_source_div(it["source"], a["id"], {ADOPTED_ATTR: today})


def _plain_title(t):
    """Title without the loop's "[Project] " prefix, case and spacing folded."""
    return " ".join(re.sub(r"^\[[^\]]*\]\s*", "", t).split()).casefold()


def _adoptable(plain, it):
    """The hand-made event this div plainly means, or None.

    A user who created an event by hand for a div the loop had not pushed yet
    would otherwise get a second copy. A candidate is a non-recurring, token-less
    event in the same calendar at exactly this div's start and end. Two
    matches is ambiguous — adopt neither, so nothing is silently rewritten.
    """
    a = it["attrs"]
    day = all_day_date(a)
    if day:
        # An all-day record matches a hand-made all-day event on the same day;
        # comparing end instants would never line up across the two shapes.
        # The title must agree as well: a day holds unrelated all-day events
        # (a deadline, a trip), and the day alone would adopt the wrong one.
        start = _ts(day)
        want = _plain_title(it.get("title", ""))
        hits = [ev for ev in plain
                if not ev.hasRecurrenceRules() and ev.isAllDay()
                and abs(ev.startDate().timeIntervalSince1970() - start) < 1
                and _plain_title(str(ev.title() or "")) == want]
        return hits[0] if len(hits) == 1 else None
    start, end = _ts(a["data-start"]), _ts(a["data-end"])
    hits = [ev for ev in plain
            if not ev.hasRecurrenceRules()
            and abs(ev.startDate().timeIntervalSince1970() - start) < 1
            and abs(ev.endDate().timeIntervalSince1970() - end) < 1]
    return hits[0] if len(hits) == 1 else None


def _build_event(store, EventKit, cal, it):
    from Foundation import NSDate
    a = it["attrs"]
    ev = EventKit.EKEvent.eventWithEventStore_(store)
    ev.setCalendar_(cal)
    ev.setTitle_(event_title(it))
    day = all_day_date(a)
    if day:
        # EventKit derives the band from allDay; both ends are inclusive days,
        # so a lone record ends on its own day and a multi-day one on data-end.
        ev.setAllDay_(True)
        ev.setStartDate_(NSDate.dateWithTimeIntervalSince1970_(_ts(day)))
        ev.setEndDate_(NSDate.dateWithTimeIntervalSince1970_(
            _ts(all_day_end(a) or day)))
    else:
        ev.setStartDate_(NSDate.dateWithTimeIntervalSince1970_(_ts(a["data-start"])))
        ev.setEndDate_(NSDate.dateWithTimeIntervalSince1970_(_ts(a["data-end"])))
    ev.setNotes_(event_notes(it))
    # timeZone is deliberately left unset: a floating event keeps its wall-clock
    # time across the DST change, which is what a weekly 12:00 lecture means.
    _set_location(ev, a, EventKit)
    # setCalendar_ pre-attaches the account's default alert (-30 min here), so
    # the div's alarms would land on top of it and fire twice; the div is the
    # only truth source, same as sync_reminders. Clearing also makes an
    # explicit data-alarms='[]' really mean "no alarm".
    for old in list(ev.alarms() or []):
        ev.removeAlarm_(old)
    for offset in event_alarm_offsets(a, all_day=bool(day)):
        ev.addAlarm_(EventKit.EKAlarm.alarmWithRelativeOffset_(float(offset)))
    recur = a.get("data-recurrence", "").strip()
    if recur:
        ev.addRecurrenceRule_(_recurrence_rule(parse_rrule(recur), EventKit))
    return ev


def sync_events(items, push=False):
    """Forward pass for events. `push`: True = the ledger wins on every
    existing event; a set = only on those ids; False = on none."""
    if not items:
        return

    def wins(eid):
        return push is True or (not isinstance(push, bool) and eid in push)
    try:
        store, EventKit, _spin = _ek("events")
    except SystemExit as e:
        # a Calendar TCC problem must not take the whole run down: the
        # reminders half has already been written by the time we get here.
        for it in items:
            emit({"kind": "event", "id": it["attrs"]["id"], "action": "error-access",
                  "calendar": event_calendar(it),
                  "ok": False, "uid": "", "err": str(e.code)})
        return
    cals = _writable_calendars(store, EventKit)
    # an unreadable date would stop the scan of its whole calendar: report
    # that div once and leave it out
    readable = []
    for it in items:
        try:
            scan_span([it])
        except (KeyError, TypeError, ValueError) as exc:
            emit({"kind": "event", "id": it["attrs"]["id"],
                  "action": "error-invalid", "calendar": event_calendar(it),
                  "ok": False, "uid": "", "err": f"{type(exc).__name__}: {exc}"})
            continue
        readable.append(it)
    items = readable
    by_cal = {}
    for it in items:
        by_cal.setdefault(event_calendar(it), []).append(it)
    scanned = {}
    cross = {}
    if any(wins(it["attrs"]["id"]) for it in items):
        # --push skips the reverse write-back, so nothing has moved a dragged
        # event's calendar into the div yet. Looking only in the calendar the
        # div names would miss it and build a second copy; push searches every
        # allowed calendar instead and moves the event back to where the
        # ledger says it belongs.
        cross = _scan_tokens(
            store, [cals[n] for n in ALLOWED_CALENDARS if n in cals], items)

    def one(it):
        a, eid = it["attrs"], it["attrs"]["id"]
        cal_name = event_calendar(it)
        cal = cals.get(cal_name)
        if cal is None:
            emit({"kind": "event", "id": eid, "action": "error-no-calendar",
                  "calendar": cal_name, "ok": False, "uid": "",
                  "err": "calendar %s not found or read-only (iCloud not synced "
                         "yet / typo in data-calendar) — will retry next run"
                         % cal_name})
            return
        if cal_name not in scanned:
            scanned[cal_name] = _scan_calendar(store, cal, by_cal[cal_name])
        tokened, plain = scanned[cal_name]
        # uid first, exactly as the reverse pass does: the identifier the div
        # stored when the event was built is unbounded and content-free, so it
        # survives whatever the token scan misses (an edited note, a drag far
        # away, a query window EventKit quietly shortened). Only a div with no
        # uid yet has to rely on the scan.
        hit = _event_by_uid(store, item_uid(a))
        via_uid = hit is not None
        if hit is None:
            hit = tokened.get(eid)
        if hit is None and wins(eid):
            elsewhere = cross.get(eid) or []
            hit = elsewhere[0] if len(elsewhere) == 1 else None
        if hit is not None:
            recurring = bool(hit.hasRecurrenceRules())
            token = _token_in(hit.notes())
            intake = None
            if token is not None and token != eid:
                # the uid names an event another entry owns: binding both
                # would make one Apple event answer to two divs
                emit({"kind": "event", "id": eid, "action": "intake-conflict",
                      "calendar": cal_name, "ok": False,
                      "uid": external_uid(hit), "token": token,
                      "err": "data-uid names an event that carries ek:%s; "
                             "nothing written" % token})
                return
            if token is None and via_uid:
                # found by data-uid alone, no token: a hand-made event taken
                # in by its uid (ek_put intake), or one whose token the user
                # cut out of the notes. Either way it is adopted: the token
                # goes on top of the user's text, and title, time, alarms
                # and place stay theirs.
                if recurring:
                    emit({"kind": "event", "id": eid,
                          "action": "intake-refused-recurring",
                          "calendar": cal_name, "ok": False,
                          "uid": external_uid(hit),
                          "err": "a recurring series cannot be taken in: "
                                 "saving one occurrence would detach it "
                                 "from its series; nothing written"})
                    return
                if a.get(ADOPTED_ATTR, "").strip():
                    # adopted before, and its token is gone again: the server
                    # did not keep it (an invitation's notes are the
                    # organiser's) or someone cut it. Stamped again, and
                    # named, so audit can show it (references/ek.md, 9)
                    emit({"kind": "event", "id": eid, "action": "token-missing",
                          "calendar": cal_name, "ok": True,
                          "uid": external_uid(hit), "invite": bool(
                              _invite(hit))})
                kept = str(hit.notes() or "").strip()
                hit.setNotes_(event_description(it)
                              + ("\n\n" + kept if kept else ""))
                _mark_adopted(it)
                intake = {"kind": "event", "id": eid, "action": "adopt",
                          "via": "uid", "calendar": cal_name}
            pushed = {}
            if wins(eid) and not recurring:
                pushed = event_push_changes(it, hit)
                if pushed and is_adopted(it, hit.notes()) \
                        and not a.get("data-takeover", "").strip():
                    # an adopted hand-made event: the adopt rule promised its
                    # own time, alarms and location stay the user's, unless
                    # the owner took it over (data-takeover="<date>")
                    emit({"kind": "event", "id": eid,
                          "action": "push-skip-adopted", "calendar": cal_name,
                          "ok": True, "changed": pushed,
                          "uid": _stamp_uid(it, hit), "err": None})
                    pushed = {}
            new_title = title_to_push(it, hit.title(), hit.notes(), recurring)
            new_notes = notes_to_push(it, hit.notes(), recurring)
            if wins(eid):
                new_notes = notes_to_push_full(
                    it, hit.notes(), recurring) or new_notes
            if intake is not None and new_notes is None:
                new_notes = str(hit.notes())    # the stamped token itself
            if new_title is None and new_notes is None and not pushed:
                emit({"kind": "event", "id": eid, "action": "skip-exists",
                      "calendar": cal_name, "ok": True,
                      "uid": _stamp_uid(it, hit), "err": None})
                return
            old_title = str(hit.title() or "")
            if new_title is not None:
                hit.setTitle_(new_title)
            if new_notes is not None:
                hit.setNotes_(new_notes)
            if pushed:
                _apply_push(hit, it, pushed, cal, EventKit)
            ok, err = store.saveEvent_span_commit_error_(
                hit, _EK_SPAN_THIS, True, None)
            uid = _stamp_uid(it, hit)
            if intake is not None:
                emit(dict(intake, ok=bool(ok), uid=uid,
                          err=str(err) if err else None))
                if new_notes == str(hit.notes()) and not it.get("body"):
                    new_notes = None            # nothing but the token
            if new_title is not None:
                emit({"kind": "event", "id": eid, "action": "update-title",
                      "calendar": cal_name, "ok": bool(ok), "old": old_title,
                      "new": new_title, "uid": uid,
                      "err": str(err) if err else None})
            if new_notes is not None:
                emit({"kind": "event", "id": eid, "action": "update-notes",
                      "calendar": cal_name, "ok": bool(ok),
                      "body_chars": len(it.get("body", "")), "uid": uid,
                      "err": str(err) if err else None})
            if pushed:
                emit({"kind": "event", "id": eid, "action": "push-update",
                      "calendar": cal_name, "ok": bool(ok), "changed": pushed,
                      "uid": uid, "err": str(err) if err else None})
            return
        adopt = _adoptable(plain, it)
        if adopt is not None:
            # stamp the token in front of whatever the user wrote, never over it
            kept = str(adopt.notes() or "").strip()
            adopt.setNotes_(event_description(it)
                            + ("\n\n" + kept if kept else ""))
            ok, err = store.saveEvent_span_commit_error_(
                adopt, _EK_SPAN_THIS, True, None)
            uid = ""
            if ok:
                tokened[eid] = adopt
                plain[:] = [e for e in plain if e is not adopt]
                uid = _stamp_uid(it, adopt)
                _mark_adopted(it)
            emit({"kind": "event", "id": eid, "action": "adopt",
                  "calendar": cal_name, "ok": bool(ok), "uid": uid,
                  "err": str(err) if err else None})
            return
        try:
            ev = _build_event(store, EventKit, cal, it)
        except Exception as exc:        # malformed div: report, keep going
            emit({"kind": "event", "id": eid, "action": "error-invalid",
                  "calendar": cal_name, "ok": False, "uid": "",
                  "err": f"{type(exc).__name__}: {exc}"})
            return
        ok, err = store.saveEvent_span_commit_error_(
            ev, _EK_SPAN_FUTURE, True, None)
        uid = ""
        if ok:
            tokened[eid] = ev
            # the div now carries Apple's identifier, so a later run can tell
            # "deleted in Calendar" (reverse-missing + uid -> leave it alone)
            # from "brand new div" (no uid -> create it).
            uid = _stamp_uid(it, ev)
        emit({"kind": "event", "id": eid, "action": "create",
              "calendar": cal_name, "ok": bool(ok), "uid": uid,
              "err": str(err) if err else None})

    for it in items:
        try:
            one(it)
        except Exception as exc:     # one unreadable div: report, go on
            emit({"kind": "event", "id": it["attrs"].get("id"),
                  "action": "error-invalid", "ok": False, "uid": "",
                  "calendar": event_calendar(it),
                  "err": f"{type(exc).__name__}: {exc}"})


# --------------------------------------------------------------------------
# reverse pass: completed in Apple -> data-completed in the source div
# --------------------------------------------------------------------------

def _write_inplace(path, content):
    # iCloud discipline: replace via temp file + rename, never rewrite in place
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".eksync")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(tmp, path)


_ATTR_QUOTED = r'(\b%s=)(["\'])(.*?)\2'


def find_div_tag(content, div_id):
    """The single <div ... id="X" ...> opening tag, or None if 0 or 2+ of them.

    Attributes may span lines (the real divs do), which is fine: [^>] matches
    newlines. Ambiguity is deliberately not resolved — patching a guess would
    rewrite the wrong entry.
    """
    hits = list(re.finditer(r'<div\b[^>]*\bid="%s"[^>]*>' % re.escape(div_id),
                            content))
    return hits[0] if len(hits) == 1 else None


def set_tag_attrs(tag, updates):
    """Rewrite/insert attributes in one opening tag, leaving everything else."""
    for name, value in updates.items():
        esc = str(value).replace("&", "&amp;").replace('"', "&quot;")
        pat = re.compile(_ATTR_QUOTED % re.escape(name), re.S)
        if pat.search(tag):
            tag = pat.sub(lambda m: m.group(1) + m.group(2) + esc + m.group(2),
                          tag, count=1)
            continue
        body, lines = tag[:-1].rstrip(), tag[:-1].split("\n")
        if len(lines) > 1:              # multi-line div: keep its indentation
            indent = re.match(r"\s*", lines[-1]).group(0)
            tag = '%s\n%s%s="%s">' % (body, indent, name, esc)
        else:
            tag = '%s %s="%s">' % (body, name, esc)
    return tag


def patch_source_div(path, div_id, updates, unless_pending=False):
    """Atomically set attributes on exactly one div. True if the file changed.

    Only the bytes of that opening tag move; other attributes, the inner title,
    sibling divs and the raw life-log lines around them are untouched.
    unless_pending: write nothing and return None when ek_put has marked the
    id since (checked under the same lock ek_put writes under), so Apple's
    value never lands over a ledger edit that is still on its way.
    """
    if not updates:
        return False
    with ledger_lock():
        if unless_pending and is_pending(div_id):
            return None
        content = open(path, encoding="utf-8").read()
        m = find_div_tag(content, div_id)
        if m is None:
            return False
        tag = set_tag_attrs(m.group(0), updates)
        if tag == m.group(0):
            return False
        _write_inplace(path, content[:m.start()] + tag + content[m.end():])
        return True


def _stamp_uid(it, obj):
    """Persist Apple's external identifier in the div, for events and reminders.

    This is what makes "which of my divs actually exist over there?" answerable
    by reading the ledger alone: no uid means it was never created, a uid whose
    lookup comes back empty means it was created and is now gone. Reminders had
    without a uid, an item that silently stopped syncing could only be
    spotted by digging through the log.
    """
    uid = external_uid(obj)
    # compare through item_uid, not the raw attribute: a div may carry the
    # same identifier under the older name, and stamping the new name on top
    # of it would leave the tag with two uid attributes.
    if not uid or item_uid(it["attrs"]) == uid:
        return uid
    if patch_source_div(it["source"], it["attrs"]["id"], {UID_ATTR: uid}):
        it["attrs"][UID_ATTR] = uid
    return uid


# --------------------------------------------------------------------------
# reverse pass: Apple Calendar -> data-start/-end/-calendar in the source div
# --------------------------------------------------------------------------
# The Calendar UI is the highest-authority source for an event that already
# exists: dragging it there must win, not be undone by the next forward run.
# Scope is deliberately narrow --
# start / end / calendar of NON-RECURRING events. A recurring div is skipped
# (reverse-skip-recurring): EventKit expands a series into occurrences and a
# single div cannot express a per-occurrence exception, so writing one
# occurrence back would corrupt the series. Deletion is non-destructive too:
# a vanished Apple event is reported, never re-created and never removed from
# the source.


def reverse_events(items, write_back=True, hold=()):
    """Pull Apple truth into existing event divs. Returns ids forward must skip.

    `hold`: ids whose ledger version wins (written since the last push):
    nothing is pulled into those divs. write_back=False holds every div, the
    old --push rule, still used when the push state is unavailable. The scan
    still has to run for held divs -- it is what answers "was this event
    deleted or duplicated in Calendar", and the forward half must keep
    skipping those ids instead of resurrecting them.
    """
    evs = [i for i in items if i["kind"] == "ek-event"]
    if not evs:
        return set()
    blocked, todo = set(), []
    for it in evs:
        a = it["attrs"]
        if a.get("data-recurrence", "").strip():
            emit({"kind": "event", "id": a["id"], "action": "reverse-skip-recurring",
                  "source_updated": False, "changed": {},
                  "calendar": event_calendar(it),
                  "uid": item_uid(a)})
        else:
            todo.append(it)
    if not todo:
        return blocked
    try:
        store, EventKit, _spin = _ek("events")
    except SystemExit as e:
        # same rule as the forward pass: a TCC problem is reported, not fatal,
        # and above all it must not look like "the event is gone".
        for it in todo:
            emit({"kind": "event", "id": it["attrs"]["id"],
                  "action": "reverse-error-access", "source_updated": False,
                  "changed": {}, "err": str(e.code),
                  "calendar": event_calendar(it),
                  "uid": item_uid(it["attrs"])})
            blocked.add(it["attrs"]["id"])
        return blocked
    cals = _writable_calendars(store, EventKit)
    index = _scan_tokens(store, [cals[n] for n in ALLOWED_CALENDARS if n in cals],
                         todo)
    for it in todo:
        a, eid = it["attrs"], it["attrs"]["id"]
        # uid first, token scan second: the scan stays on as the fallback for
        # divs with no uid yet, and as the second opinion that turns "someone
        # duplicated this event" into a conflict instead of a coin flip. Both
        # routes normally return the same event, so hits are deduped by Apple's
        # identifier -- object identity would count that one event twice.
        hits, seen = [], set()
        for ev in [_event_by_uid(store, item_uid(a))] + \
                list(index.get(eid, [])):
            if ev is None:
                continue
            key = str(ev.eventIdentifier() or id(ev))
            if key not in seen:
                seen.add(key)
                hits.append(ev)
        if len(hits) > 1:
            emit({"kind": "event", "id": eid, "action": "reverse-conflict",
                  "source_updated": False, "changed": {},
                  "calendar": event_calendar(it),
                  "uid": item_uid(a),
                  "calendars": [str(e.calendar().title()) for e in hits],
                  "uids": [external_uid(e) for e in hits]})
            blocked.add(eid)
            continue
        if not hits:
            stored = item_uid(a)
            emit({"kind": "event", "id": eid, "action": "reverse-missing",
                  "source_updated": False, "changed": {},
                  "calendar": event_calendar(it), "uid": stored})
            if stored:
                # it existed once and Apple no longer has it: deleted, or the
                # store is mid-sync. Either way re-creating it would resurrect
                # something the user threw away -- report and wait.
                blocked.add(eid)
            continue
        ev = hits[0]
        if ev.hasRecurrenceRules():
            emit({"kind": "event", "id": eid, "action": "reverse-skip-recurring",
                  "source_updated": False, "changed": {},
                  "calendar": str(ev.calendar().title()),
                  "uid": external_uid(ev)})
            continue
        actual = event_actual(ev)
        changed = event_reverse_changes(
            a, actual, CFG.calendar_for(it.get("source")))
        if not write_back or eid in hold:
            # "would_adopt", not "changed": the orientation is the reverse
            # pass's (old = the div, new = Apple), and on a hold line that is
            # the opposite of the push that is about to happen.
            emit({"kind": "event", "id": eid, "action": "reverse-hold",
                  "source_updated": False, "would_adopt": changed,
                  "calendar": actual["data-calendar"], "uid": external_uid(ev)})
            continue
        updates = {k: v["new"] for k, v in changed.items()}
        uid = external_uid(ev)
        if uid and a.get(UID_ATTR) != uid:
            updates[UID_ATTR] = uid             # backfill a div with no uid
        wrote = patch_source_div(it["source"], eid, updates,
                                 unless_pending=bool(changed))
        if wrote is None:
            # written through ek_put after this run read the ledger
            emit({"kind": "event", "id": eid, "action": "reverse-hold",
                  "source_updated": False, "would_adopt": changed,
                  "note": "written since this run began; its push decides",
                  "calendar": actual["data-calendar"], "uid": uid})
            blocked.add(eid)
            continue
        if wrote:
            a.update(updates)                   # forward pass sees Apple truth
        emit({"kind": "event", "id": eid,
              "action": "reverse-update" if changed else "reverse-nochange",
              "source_updated": wrote, "changed": changed,
              "calendar": actual["data-calendar"], "uid": uid})
    return blocked


def reverse_pass(items, hold=()):
    """Fill data-completed for one-shot reminder divs completed on the Apple
    side, and read a due date changed in Reminders into the divs still open.
    `hold`: ids written since the last push; their ledger version wins, so no
    due date is pulled into those divs.
    Returns the set of div ids marked completed (so the forward pass skips them)."""
    rems = [it for it in items if it["kind"] == "ek-reminder"]
    open_ids = {it["attrs"]["id"]: it for it in rems
                if not it["attrs"].get("data-completed")
                and not it["attrs"].get("data-recurrence")}
    if not rems:
        return set()
    store, EventKit, spin = _ek()
    lists = reminder_lists(store)
    if not lists:
        return set()
    by_token = {}
    for r in _fetch_all(store, spin, list(lists.values())):
        m = re.search(r"ek:(\S+)", str(r.notes() or ""))
        if m:
            by_token.setdefault(m.group(1), r)
    # Stamp the uid on every reminder div that lacks one, completed or not. The
    # forward pass only ever sees open items, so without this a ticked-off row
    # keeps an empty uid -- and an empty uid is supposed to mean "Apple never
    # got this", which is the one reading that must not be ambiguous.
    for it in rems:
        if not item_uid(it["attrs"]):
            hit = by_token.get(it["attrs"]["id"])
            if hit is not None:
                _stamp_uid(it, hit)
    done_ids = set()
    for eid, it in open_ids.items():
        r = by_token.get(eid)
        if r is None:
            continue
        if not r.isCompleted():
            try:
                reminder_read_back(it, r, hold=eid in hold)
            except (KeyError, TypeError, ValueError):
                pass    # an unreadable data-due: the push reports the div
            continue
        cd = r.completionDate()
        date = (datetime.datetime.fromtimestamp(cd.timeIntervalSince1970())
                if cd else datetime.datetime.now()).strftime("%Y-%m-%d")
        # patch_source_div sets the attribute whether the div carries an
        # empty data-completed="" or none at all.
        updated = patch_source_div(it["source"], eid, {"data-completed": date})
        if updated:
            it["attrs"]["data-completed"] = date
            done_ids.add(eid)
        emit({"kind": "reminder", "id": eid, "action": "completed",
              "date": date, "source_updated": updated})
    return done_ids


def complete_pass(items):
    """Forward half of completion: a div stamped data-completed="YYYY-MM-DD"
    ticks the Apple reminder off. reverse_pass is the other half (Apple tick
    -> div). Whichever side changed first wins: completion converges both
    ways, so an agent that finished the task can close the reminder without
    anyone tapping a phone."""
    done = [it for it in items if it["kind"] == "ek-reminder"
            and it["attrs"].get("data-completed")
            and not it["attrs"].get("data-recurrence")]
    if not done:
        return
    store, EventKit, spin = _ek()
    lists = reminder_lists(store)
    if not lists:
        return
    by_token = {}
    for r in _fetch_all(store, spin, list(lists.values())):
        m = re.search(r"ek:(\S+)", str(r.notes() or ""))
        if m:
            by_token.setdefault(m.group(1), r)
    for it in done:
        eid, date = it["attrs"]["id"], it["attrs"]["data-completed"]
        r = by_token.get(eid)
        if r is None or r.isCompleted():
            continue
        r.setCompleted_(True)
        r.setCompletionDate_(_nsdate(date + "T12:00:00"))
        ok, err = store.saveReminder_commit_error_(r, True, None)
        emit({"kind": "reminder", "id": eid, "action": "forward-completed",
              "date": date, "ok": bool(ok), "err": str(err) if err else None})



# --------------------------------------------------------------------------
# validation, deletion and orphan reporting
# --------------------------------------------------------------------------
# Three faults this section closes:
#   * a div in the wrong ledger is rejected, never dispatched on its class;
#   * two ledgers claiming one id: an upsert keyed on that id would push
#     whichever copy happened to be scanned last, so neither is synced;
#   * an Apple item whose div has gone away is reported as an orphan every
#     run instead of being forgotten.
def validate(items):
    """(items to sync, rejected count). Every rejection is reported, never silent."""
    kept, by_id = [], {}
    for it in items:
        want = KIND_BY_LEDGER.get(os.path.basename(it["source"]))
        if want and it["kind"] != want:
            wrong, right = os.path.basename(it["source"]), \
                next(f for f, k in KIND_BY_LEDGER.items() if k == it["kind"])
            emit({"kind": "source", "action": "wrong-ledger", "ok": False,
                  "id": it["attrs"]["id"], "file": it["source"],
                  "err": "%s belongs in %s, not %s — moved nothing, synced nothing"
                         % (it["kind"], right, wrong)})
            continue
        by_id.setdefault(it["attrs"]["id"], []).append(it)
    rejected = len(items) - sum(len(v) for v in by_id.values())
    for eid, dupes in by_id.items():
        if len(dupes) > 1:
            # ambiguity is never resolved by guessing: an upsert keyed on this id
            # would silently push whichever copy sorted last.
            emit({"kind": "source", "action": "duplicate-id", "ok": False,
                  "id": eid, "files": sorted(d["source"] for d in dupes),
                  "err": "id claimed by %d ledgers — none synced" % len(dupes)})
            rejected += len(dupes)
            continue
        kept.append(dupes[0])
    return kept, rejected


def _settle(it):
    """Clear the uid of a removed row: Apple no longer has it, and that is
    exactly what an empty uid means. It also stops the row from reporting
    delete-gone on every subsequent run."""
    if item_uid(it["attrs"]) and patch_source_div(
            it["source"], it["attrs"]["id"], {UID_ATTR: ""}):
        it["attrs"][UID_ATTR] = ""


def delete_pass(items):
    """data-deleted="YYYY-MM-DD" -> remove the Apple item, keep the ledger row.

    Deleting the div itself cannot work as an instruction: the loop would simply
    stop seeing it and Apple would keep the item forever. Marking keeps the
    ledger a complete account of what was ever scheduled and leaves the loop
    the uid it needs to delete precisely instead of by guesswork.
    Returns the ids the later passes must skip.
    """
    marked = [it for it in items if it["attrs"].get("data-deleted", "").strip()]
    if not marked:
        return set()
    done = {it["attrs"]["id"] for it in marked}
    # A marked row with no uid is settled: an empty uid means Apple does not
    # have it (never created, or already removed and the uid cleared below).
    # Without this the row would report delete-gone on every run, for ever.
    todo = [it for it in marked if item_uid(it["attrs"])]
    rems = [i for i in todo if i["kind"] == "ek-reminder"]
    evs = [i for i in todo if i["kind"] == "ek-event"]

    if rems:
        try:
            store, EventKit, spin = _ek()
            lists = reminder_lists(store)
            by_token = {}
            for r in (_fetch_all(store, spin, list(lists.values()))
                      if lists else []):
                m = re.search(r"ek:(\S+)", str(r.notes() or ""))
                if m:
                    by_token[m.group(1)] = r
            for it in rems:
                eid = it["attrs"]["id"]
                r = by_token.get(eid) or _by_external_uid(
                    store, item_uid(it["attrs"]), want_event=False)
                if r is None:
                    _settle(it)
                    emit({"kind": "reminder", "id": eid, "action": "delete-gone",
                          "ok": True, "err": None})
                    continue
                ok, err = store.removeReminder_commit_error_(r, True, None)
                if ok:
                    _settle(it)
                emit({"kind": "reminder", "id": eid,
                      "action": "delete" if ok else "delete-fail",
                      "ok": bool(ok), "err": str(err) if err else None})
        except SystemExit as e:
            for it in rems:
                emit({"kind": "reminder", "id": it["attrs"]["id"],
                      "action": "delete-error-access", "ok": False,
                      "err": str(e.code)})

    if evs:
        try:
            store, EventKit, _spin = _ek("events")
            cals = _writable_calendars(store, EventKit)
            index = _scan_tokens(
                store, [cals[n] for n in ALLOWED_CALENDARS if n in cals], evs)
            for it in evs:
                eid = it["attrs"]["id"]
                # the id is being deleted, so there is nothing to choose: every
                # item its uid names (detached occurrences make that several)
                # and every copy the token scan finds goes, another user's
                # loop excepted
                uid = item_uid(it["attrs"])
                try:
                    by_uid = [i for i in (store.calendarItemsWithExternalIdentifier_(
                        uid) or []) if bool(getattr(i, "eventIdentifier", None))] \
                        if uid else []
                except Exception as exc:
                    # a store error is not "already gone": keep the uid
                    emit({"kind": "event", "id": eid, "action": "delete-fail",
                          "ok": False, "err": "uid lookup failed: %s" % exc})
                    continue
                targets, seen = [], set()
                for hit in by_uid + list(index.get(eid, [])):
                    key = str(hit.eventIdentifier() or id(hit))
                    if key not in seen and not _foreign_source(hit.notes()):
                        seen.add(key)
                        targets.append(hit)
                if not targets:
                    _settle(it)
                    emit({"kind": "event", "id": eid, "action": "delete-gone",
                          "ok": True, "err": None})
                    continue
                errs = []
                for t in targets:
                    ok, err = store.removeEvent_span_commit_error_(
                        t, _EK_SPAN_FUTURE, True, None)
                    if not ok:
                        errs.append(str(err))
                if not errs:
                    _settle(it)
                emit({"kind": "event", "id": eid,
                      "action": "delete-fail" if errs else "delete",
                      "ok": not errs, "copies": len(targets),
                      "err": "; ".join(errs) or None})
        except SystemExit as e:
            for it in evs:
                emit({"kind": "event", "id": it["attrs"]["id"],
                      "action": "delete-error-access", "ok": False,
                      "err": str(e.code)})
    return done


_HOME_PREFIX = os.path.realpath(os.path.expanduser("~")) + os.sep


def _foreign_source(notes):
    """True when an ek: item's source line points into another user's home.

    A calendar shared with another person who runs their own loop shows
    their ek: items too; without this both loops would call them orphans.
    """
    lines = str(notes or "").splitlines()
    src = lines[1].split("#", 1)[0].strip() if len(lines) > 1 else ""
    return src.startswith("/Users/") and not (
        src.startswith(_HOME_PREFIX)
        or os.path.realpath(src).startswith(_HOME_PREFIX))


def orphan_report(known):
    """Apple items carrying an ek: token that no ledger mentions any more.

    A ledger dropping out of the scan set and a div being deleted look
    identical from Apple's side; this is the alarm for both. Reporting only -- nothing is removed, because the
    honest cause is usually "a file is not being scanned", and deleting the
    user's reminders on that guess would be the worst possible answer.

    `known` is every id seen in any ledger this run, including ones validate()
    rejected and ones marked data-deleted: those already have their own log
    line, and calling them orphans too would just be a second alarm for one
    fault.
    """
    found = []
    try:
        store, EventKit, spin = _ek()
        lists = reminder_lists(store)
        if lists:
            for r in _fetch_all(store, spin, list(lists.values())):
                m = re.search(r"ek:(\S+)", str(r.notes() or ""))
                if m and _foreign_source(r.notes()):
                    continue   # another user's loop (shared calendar)
                if m and m.group(1) not in known:
                    found.append(("reminder", m.group(1), str(r.title()),
                                  external_uid(r), bool(r.isCompleted())))
    except SystemExit:
        pass
    try:
        from Foundation import NSDate
        store, EventKit, _spin = _ek("events")
        cals = _writable_calendars(store, EventKit)
        watch = [cals[n] for n in ALLOWED_CALENDARS if n in cals]
        if watch:
            now = time.time()
            # bounded on purpose (EventKit cannot scan unbounded): one year back
            # for things just missed, two forward for anything scheduled ahead.
            pred = store.predicateForEventsWithStartDate_endDate_calendars_(
                NSDate.dateWithTimeIntervalSince1970_(now - 365 * 86400),
                NSDate.dateWithTimeIntervalSince1970_(now + 730 * 86400), watch)
            for ev in store.eventsMatchingPredicate_(pred) or []:
                m = re.search(r"ek:(\S+)", str(ev.notes() or ""))
                if m and _foreign_source(ev.notes()):
                    continue   # another user's loop (shared calendar)
                if m and m.group(1) not in known:
                    found.append(("event", m.group(1), str(ev.title()),
                                  external_uid(ev), False))
    except SystemExit:
        pass
    seen = set()
    for kind, tok, title, uid, completed in found:
        if (kind, tok) in seen:
            continue
        seen.add((kind, tok))
        emit({"kind": kind, "id": tok, "action": "orphan", "ok": False,
              "title": title, "uid": uid, "completed": completed,
              "err": "lives in Apple but no ledger claims it — a ledger dropped "
                     "out of the scan set, or the div was deleted instead of "
                     "being marked data-deleted"})
    return len(seen)


MODES = {"--reverse-only": "reverse", "--push": "push",
         "--lock": "lock", "--unlock": "unlock"}


def parse_args(argv):
    """(mode, files). Exactly one mode flag; everything else is a source path."""
    modes = [MODES[a] for a in argv if a in MODES]
    unknown = [a for a in argv if a.startswith("-") and a not in MODES]
    if unknown:
        sys.exit("unknown option(s): %s" % " ".join(unknown))
    if len(modes) > 1:
        sys.exit("pick one mode, got: %s" % " ".join(sorted(set(modes))))
    return (modes[0] if modes else "full"), [a for a in argv if a not in MODES]


def main():
    mode, files = parse_args(sys.argv[1:])
    if mode in ("lock", "unlock"):
        held = lock_age()
        if mode == "lock":
            take_lock()
        else:
            drop_lock()
        emit({"run": mode, "lock": LOCK_PATH, "host": socket.gethostname(),
              "was_held": held is not None})
        return
    if not (CFG.is_sync_host() or os.environ.get("EK_SYNC_FORCE")):
        # a cloud folder carries code, config and jobs to every machine; a
        # second loop on the same ledgers would double every item
        emit({"run": "skip-not-sync-host", "mode": mode,
              "host": socket.gethostname(), "sync_host": CFG.sync_host})
        return
    if mode == "push":
        # the push job is the one process with the Calendar grant where an
        # ssh shell has none, so read-only questions about Apple come in
        # through it (ek_untracked.py). A run that finds one answers every
        # waiting question and pushes nothing: the writer whose kick it
        # swallowed sees `mode: list` end and kicks again.
        import ek_untracked
        if ek_untracked.waiting():
            served = ek_untracked.serve(emit)
            emit({"run": "ok", "mode": "list", "served": served})
            return
    files = files or discover()
    if not files:
        sys.exit("no ek sources found under %s" % ", ".join(SCAN_GLOBS))
    lock = run_lock()
    try:
        _run(mode, files)
        if mode == "reverse":
            series_daily()
    finally:
        lock.close()


# --------------------------------------------------------------------------
# the daily series catch-up (references/ek.md, "Series")
# --------------------------------------------------------------------------
# The scheduled reverse job is the one thing that runs on every sync host
# every day and already holds the Calendar grant, so it also writes the
# occurrences of the ledgers' series entries that happened up to yesterday:
# once a day, the first reverse run after midnight. A day counts as done only
# when the catch-up got Apple's answer and wrote what it had to; a crash or no
# answer is tried again by the next run. `ek_put.py catchup` does the same by
# hand, asking Apple through the push job.

SERIES_STATE = os.path.join(CFG.state_dir, "series-catchup.json")


def _series_today():
    return datetime.date.today()


def series_daily():
    """Run the catch-up once a day; never let it fail the reverse run."""
    today = _series_today().isoformat()
    try:
        with open(SERIES_STATE, encoding="utf-8") as f:
            if json.load(f).get("date") == today:
                return
    except (OSError, ValueError, AttributeError):
        pass
    age = lock_age()
    if age is not None and age < LOCK_TTL:
        return                  # a hand edit is in flight: the next run
    counts, problems = {}, []

    def out(obj):
        if obj.get("catchup") == "end":
            counts.update(obj)
        elif obj.get("roll") == "end":
            counts["made"] = obj.get("made")
        elif obj.get("ok") is False:
            problems.append({k: obj.get(k) for k in ("catchup", "roll",
                                                      "series", "uid", "div",
                                                      "err") if obj.get(k)})
        emit(obj)
    try:
        import ek_put
        import ek_untracked
        ask = lambda req: ek_untracked.answer(req)  # noqa: E731
        rc = ek_put.catchup(answer=ask, out=out, today=_series_today())
        # split series without an end: one year of singles ahead
        rc = ek_put.roll(answer=ask, out=out, today=_series_today()) or rc
    except BaseException as e:                  # noqa: BLE001
        emit({"catchup": "crash", "ok": False,
              "err": "%s: %s" % (type(e).__name__, e)})
        return
    os.makedirs(os.path.dirname(SERIES_STATE) or ".", exist_ok=True)
    tmp = SERIES_STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"date": today, "ok": rc == 0,
                   "ts": datetime.datetime.now().astimezone().isoformat(
                       timespec="seconds"),
                   "written": counts.get("written"),
                   "rolled": counts.get("made"),
                   "needs_a_look": counts.get("needs_a_look"),
                   "problems": problems}, f)
    os.replace(tmp, SERIES_STATE)


@contextlib.contextmanager
def _watch_failures():
    """Collect the ids of every line reported ok: false while it is open."""
    global emit
    inner, failed = emit, set()

    def watching(obj):
        if obj.get("ok") is False and obj.get("id"):
            failed.add(obj["id"])
        inner(obj)
    emit = watching
    try:
        yield failed
    finally:
        emit = inner


def _push_winners(mode):
    """(ids the ledger wins on, or True for all; the {id: token} snapshot;
    whether the state may be settled after the run)."""
    st, why = load_pending()
    snapshot = dict(st["ids"]) if st else {}
    if mode == "push":
        if st is None or not st.get("complete"):
            emit({"push-state": "fallback", "ok": True,
                  "why": why or "state not yet confirmed by a finished push",
                  "note": "the ledger wins on every event this run (old rule)"})
            return True, snapshot, True
        return set(snapshot), snapshot, True
    # a manual full run: without usable state it keeps its old rule (Apple
    # read back everywhere, nothing pushed over it) and settles nothing
    if st is None or not st.get("complete"):
        emit({"push-state": "unavailable", "ok": True,
              "why": why or "state not yet confirmed by a finished push",
              "note": "pending writes are held, nothing is pushed over Apple"})
        return set(snapshot), snapshot, False
    return set(snapshot), snapshot, True


def _run(mode, files):
    if mode != "push":
        # every mode but --push writes Apple's truth into the ledgers, which is
        # exactly what a hand edit held by --lock must not have happen to it
        age = lock_age()
        if age is not None and age < LOCK_TTL:
            emit({"run": "skip-locked", "mode": mode, "lock": LOCK_PATH,
                  "age_s": int(age)})
            return
    emit({"run": "start", "mode": mode, "host": socket.gethostname(),
          "trigger": os.environ.get("EK_SYNC_TRIGGER", "manual"),
          "files": files, "pid": os.getpid()})
    items, unreadable = [], False
    for f in files:
        p = os.path.abspath(f)
        try:
            items.extend(extract(p))
        except OSError as e:
            # An iCloud placeholder that has not downloaded on this machine yet
            # answers EDEADLK (errno 11, "Resource deadlock avoided") instead of
            # blocking on the fetch. One cold file must not stop the others:
            # report it loudly and let the next run pick it up.
            unreadable = True
            emit({"kind": "source", "action": "unreadable", "file": p,
                  "ok": False, "err": "%s: %s" % (type(e).__name__, e)})
    emit({"scanned": files, "found": len(items)})
    claimed = {it["attrs"]["id"] for it in items}   # before validation drops any
    items, rejected = validate(items)
    valid = {it["attrs"]["id"] for it in items}
    records = [i for i in items if is_record_only(i)]
    items = [i for i in items if not is_record_only(i)]
    if mode == "reverse":
        # Apple -> ledger only. A div on its way out (data-deleted) is left to
        # the push half, which is the side that removes the Apple item. Ids
        # written since the last push are held (events and reminders alike):
        # their push decides.
        live = [i for i in items if not i["attrs"].get("data-deleted")]
        st, why = load_pending()
        if st is None and not why.startswith("no state file"):
            emit({"push-state": "unavailable", "ok": True, "why": why,
                  "note": "no write is held this run (old rule)"})
        held = set(st["ids"]) if st else set()
        reverse_pass(live, hold=held)
        reverse_events(live, hold=held)
        emit({"run": "ok", "mode": mode, "rejected": rejected,
              "records": len(records)})
        return
    winners, snapshot, settle = _push_winners(mode)
    with _watch_failures() as failed:
        deleted = delete_pass(items)
        items = [i for i in items if i["attrs"]["id"] not in deleted]
        if mode == "full":
            reverse_pass(items, hold=winners)
        complete_pass(items)
        if winners is True:
            blocked = reverse_events(items, write_back=False)
        else:
            blocked = reverse_events(items, hold=winners)
        sync_reminders([i for i in items if i["kind"] == "ek-reminder"
                        and not i["attrs"].get("data-completed")],
                       push=winners)
        evs = [i for i in items if i["kind"] == "ek-event"
               and i["attrs"]["id"] not in blocked]
        sync_events(evs, push=winners)
        orphans = orphan_report(claimed)
    if settle:
        # sent: every id this run handled without a failure. An id no ledger
        # holds any more is done too, unless a ledger could not be read.
        sent = valid - failed - set(blocked or ())
        if not unreadable:
            sent |= set(snapshot) - claimed
        # under the old rule every event was pushed as if written: one that
        # did not go through keeps the ledger's claim for the next push
        kept = set()
        if winners is True:
            kept = {i["attrs"]["id"] for i in items if i["kind"] == "ek-event"
                    and (i["attrs"]["id"] in failed
                         or i["attrs"]["id"] in (blocked or ()))}
        settle_pending(snapshot, sent, kept)
    emit({"run": "ok", "mode": mode, "rejected": rejected,
          "deleted": len(deleted), "orphans": orphans, "records": len(records)})


def entry():
    """main() with every ending logged; fail and crash lines name the mode,
    so a health check can judge pushes apart from reverse runs."""
    mode = MODES.get(next((a for a in sys.argv[1:] if a in MODES), ""), "full")
    try:
        main()
    except SystemExit as e:
        if e.code not in (0, None):
            emit({"run": "fail", "mode": mode, "err": str(e.code)})
        raise
    except Exception:
        emit({"run": "crash", "mode": mode,
              "traceback": traceback.format_exc()})
        sys.exit(1)


if __name__ == "__main__":
    os.makedirs(os.path.dirname(LOG_PATH) or ".", exist_ok=True)
    entry()
