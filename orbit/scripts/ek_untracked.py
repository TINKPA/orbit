#!/usr/bin/env python3
"""ek_untracked: read Apple Calendar for hand-made events no ledger holds.

Two questions, both read-only on the Apple side:

  list    every event in the allowed calendars (subscription and birthday
          calendars never) between two dates that carries no `ek:` token,
          one record per event; a recurring series is one record
  lookup  what Apple files under some external identifiers (the uids the
          ledgers store in data-uid): how many items, token, recurring,
          the event in ledger form, and for a series its master. `ek_put.py
          put` asks it before it takes a hand-made event or a series in
  series  the occurrences of some recurring series between two dates, each
          at its real start and end, with the slot it was made for
          (occurrenceDate): what the catch-up writes as occurrence divs

Calendar access exists only where the sync loop runs. With `push_job` set
(the loop runs as a launchd job, because an ssh shell has no Calendar
grant) a question goes the same way a push does: the asker drops a request
file in <state_dir>/list-requests/, kickstarts the push job, and the job
(`ek_sync.py --push`) answers every waiting request INSTEAD of pushing
(`run: ok, mode: list`) and exits. Without `push_job` the asker runs this
file as a child with the sync Python (`--answer <request>`), as it does the
push.

Use it through `ek_put.py untracked`; nothing here writes a ledger or an
Apple item, except the `split-*` kinds it hands to ek_split.py (a series
becoming single events, `ek_put.py split`). See references/ek.md,
"Taking in hand-made events" and "Series".
"""

import datetime
import glob
import json
import os
import re
import subprocess
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ek_sync  # noqa: E402

CFG = ek_sync.CFG
REQ_DIR = os.environ.get("EK_LIST_DIR") or os.path.join(CFG.state_dir,
                                                        "list-requests")
TOKEN_RE = re.compile(r"ek:(\S+)")
# EKCalendarType: 0 local, 1 CalDAV, 2 Exchange, 3 subscription, 4 birthday
SKIP_TYPES = {3: "subscription", 4: "birthday"}
REQUEST_MAX_AGE = 15 * 60          # an older request is a dead asker's
ANSWER_TIMEOUT = int(os.environ.get("EK_LIST_TIMEOUT", "300"))

_FREQ = {v: k for k, v in ek_sync._RRULE_FREQ.items()}
_DAY = {v: k for k, v in ek_sync._RRULE_DAY.items()}


# --------------------------------------------------------------------------
# one Apple event, in ledger terms
# --------------------------------------------------------------------------

def _nums(seq):
    return [int(x) for x in (seq or [])]


def rrule_text(rule):
    """An EKRecurrenceRule as the RFC 5545 text ek_sync.parse_rrule reads
    (the ledger's data-recurrence format)."""
    parts = ["FREQ=%s" % _FREQ.get(int(rule.frequency()), "?")]
    if int(rule.interval() or 1) != 1:
        parts.append("INTERVAL=%d" % int(rule.interval()))
    days = []
    for d in rule.daysOfTheWeek() or []:
        n = int(d.weekNumber() or 0)
        days.append("%s%s" % (n if n else "", _DAY.get(int(d.dayOfTheWeek()), "?")))
    if days:
        parts.append("BYDAY=" + ",".join(days))
    for key, getter in (("BYMONTHDAY", "daysOfTheMonth"),
                        ("BYMONTH", "monthsOfTheYear"),
                        ("BYWEEKNO", "weeksOfTheYear"),
                        ("BYYEARDAY", "daysOfTheYear"),
                        ("BYSETPOS", "setPositions")):
        vals = _nums(getattr(rule, getter)())
        if vals:
            parts.append("%s=%s" % (key, ",".join(str(v) for v in vals)))
    end = rule.recurrenceEnd()
    if end is not None:
        if end.endDate() is not None:
            t = end.endDate().timeIntervalSince1970()
            parts.append("UNTIL=" + datetime.datetime.fromtimestamp(
                t, datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
        elif int(end.occurrenceCount() or 0):
            parts.append("COUNT=%d" % int(end.occurrenceCount()))
    return ";".join(parts)


def alarms_of(ev, tzname=None):
    """The event's alarms in data-alarms form."""
    out = []
    for al in ev.alarms() or []:
        if al.absoluteDate() is not None:
            out.append({"absoluteDate": ek_sync.iso_in_tz(
                al.absoluteDate().timeIntervalSince1970(),
                tzname or ek_sync.local_tz_name())})
        else:
            out.append({"relativeOffset": int(al.relativeOffset())})
    return out


def location_of(ev):
    """{"text", "title", "address", "lat", "lon"} or None. Apple keeps a
    place as "Title\\nAddress" text, plus coordinates when it was picked
    from Maps; title and address are split the way the ledger's
    data-structuredLocation holds them."""
    text = str(ev.location() or "").strip()
    geo = ek_sync._event_geo(ev)
    if not text and geo is None:
        return None
    title, _, address = text.partition("\n")
    out = {"text": text, "title": title.strip(), "address": address.strip()}
    try:
        sl = ev.structuredLocation()
        if sl is not None and sl.title():
            out["structured_title"] = str(sl.title())
    except AttributeError:
        pass
    if geo is not None:
        out["lat"], out["lon"] = round(geo[0], 6), round(geo[1], 6)
    return out


def url_of(ev):
    try:
        u = ev.URL()
    except AttributeError:
        return None
    return str(u.absoluteString()) if u is not None else None


def is_invite(ev):
    """True when someone else organised it (an invitation): its notes may
    be the organiser's, and a change to them may not stick."""
    try:
        org = ev.organizer()
    except AttributeError:
        return False
    return bool(org is not None and not org.isCurrentUser())


def token_of(ev):
    m = TOKEN_RE.search(str(ev.notes() or ""))
    return m.group(1) if m else None


def describe(ev):
    """One event as a JSON-able record in the ledger's own terms: start,
    end and calendar exactly as event_actual (the reverse pass) gives them,
    so a div written from it matches Apple to the second."""
    actual = ek_sync.event_actual(ev)
    rules = list(ev.recurrenceRules() or []) if ev.hasRecurrenceRules() else []
    cal = str(ev.calendar().title())
    return {
        "uid": ek_sync.external_uid(ev) or None,
        "calendar": cal,
        "allowed": cal in ek_sync.ALLOWED_CALENDARS,
        "title": str(ev.title() or ""),
        "start": actual["data-start"],
        "end": actual["data-end"],
        "all_day": bool(ev.isAllDay()),
        "location": location_of(ev),
        "notes": str(ev.notes() or "") or None,
        "url": url_of(ev),
        "recurrence": [rrule_text(r) for r in rules] or None,
        "alarms": alarms_of(ev),
        "invite": is_invite(ev),
    }


# --------------------------------------------------------------------------
# the two questions (Apple side)
# --------------------------------------------------------------------------

def event_calendars(store, EventKit, all_calendars=False):
    """Calendars to read: the allowed ones (or every one), never a
    subscription or birthday calendar. Also the skipped names, for the
    record."""
    keep, skipped = [], {}
    for c in store.calendarsForEntityType_(getattr(EventKit, "EKEntityTypeEvent", 0)):
        kind = SKIP_TYPES.get(int(c.type()))
        if kind:
            skipped[str(c.title())] = kind
            continue
        if all_calendars or str(c.title()) in ek_sync.ALLOWED_CALENDARS:
            keep.append(c)
    return keep, skipped


def base_uid(uid):
    """The series uid of an occurrence. Apple gives an occurrence moved or
    edited on its own (detached) the series uid plus "/RID=<n>"."""
    return uid.split("/RID=", 1)[0] if uid else uid


def scan(store, EventKit, lo, hi, all_calendars=False):
    """[record] for every token-less event between two epochs. A series
    shares one external identifier across its occurrences: it is one
    record (its first occurrence in the window), with `occurrences` and
    `last` added."""
    cals, _ = event_calendars(store, EventKit, all_calendars)
    if not cals:
        return []
    by_uid, out = {}, []
    for ev in ek_sync._events_between(store, cals, lo, hi):
        if token_of(ev):
            continue
        uid = base_uid(ek_sync.external_uid(ev))
        key = (uid, str(ev.calendar().title())) if uid else id(ev)
        rec = by_uid.get(key)
        if rec is not None:
            rec["occurrences"] += 1
            if not rec["recurrence"] and ev.hasRecurrenceRules():
                # the first one seen was a detached occurrence
                rec["recurrence"] = describe(ev)["recurrence"]
            start = ek_sync.event_actual(ev)["data-start"]
            if start < rec["start"]:            # slices come back unordered
                rec["start"], rec["end"] = start, ek_sync.event_actual(ev)["data-end"]
            rec["last"] = max(rec["last"], start)
            continue
        rec = describe(ev)
        if uid:
            rec["uid"] = uid
        rec["occurrences"] = 1
        rec["last"] = rec["start"]
        by_uid[key] = rec
        out.append(rec)
    for rec in out:
        if not rec["recurrence"]:
            rec.pop("occurrences")
            rec.pop("last")
    out.sort(key=lambda r: (r["start"] or "", r["calendar"], r["title"]))
    return out


def _detached(ev):
    try:
        return bool(ev.isDetached())
    except AttributeError:
        return False


def master_of(evs):
    """The series' own item among what Apple files under its uid (the
    master, not a detached occurrence), or None when there is none."""
    for ev in evs:
        if ev.hasRecurrenceRules() and not _detached(ev):
            return ev
    return None


def lookup(store, uids):
    """{uid: {"found": n, "event": record or None, "token", "recurring",
    "series": the master's record or None}}. Several items under one uid is
    a series with detached occurrences (or the same invitation in two
    calendars): never taken in as one event by guess."""
    out = {}
    for uid in uids:
        try:
            items = list(store.calendarItemsWithExternalIdentifier_(uid) or [])
        except Exception as e:                  # noqa: BLE001
            out[uid] = {"found": None, "err": "%s: %s" % (type(e).__name__, e)}
            continue
        evs = [i for i in items if getattr(i, "eventIdentifier", None)]
        one = evs[0] if len(evs) == 1 else None
        out[uid] = {
            "found": len(evs),
            "token": token_of(one) if one is not None else None,
            "recurring": bool(one.hasRecurrenceRules()) if one is not None else None,
            "event": describe(one) if one is not None else None,
        }
        master = master_of(evs)
        out[uid]["series"] = describe(master) if master is not None else None
    return out


def occurrence_of(ev):
    """One occurrence in ledger terms: its real start and end (a moved one
    where it was moved to), calendar, and `occurrence`, the slot the series
    made it for (Apple's occurrenceDate), which stays the same when the
    occurrence is moved: the catch-up's key for "already written"."""
    actual = ek_sync.event_actual(ev)
    tz = ev.timeZone()
    name = str(tz.name()) if tz is not None else ek_sync.local_tz_name()
    try:
        od = ev.occurrenceDate()
    except AttributeError:
        od = None
    t = (od if od is not None else ev.startDate()).timeIntervalSince1970()
    if ev.isAllDay():
        occ = ek_sync.iso_in_tz(t, ek_sync.local_tz_name())[:10]
    else:
        occ = ek_sync.iso_in_tz(t, name)
    return {"start": actual["data-start"], "end": actual["data-end"],
            "calendar": actual["data-calendar"], "all_day": bool(ev.isAllDay()),
            "occurrence": occ, "detached": _detached(ev),
            "title": str(ev.title() or "")}


def series(store, EventKit, uids, lo, hi):
    """{uid: lookup fields + "occurrences": [occurrence_of, by start]} for
    the occurrences between two epochs. A cancelled occurrence is not there
    (Apple keeps no item for it); a moved one is, at its new time."""
    out = lookup(store, uids)
    for v in out.values():
        v["occurrences"] = []
    cals, _ = event_calendars(store, EventKit, True)
    if cals:
        for ev in ek_sync._events_between(store, cals, lo, hi):
            uid = base_uid(ek_sync.external_uid(ev))
            if uid in out and out[uid].get("found") is not None:
                if token_of(ev):
                    continue    # a detached occurrence already an entry
                out[uid]["occurrences"].append(occurrence_of(ev))
    for v in out.values():
        v["occurrences"].sort(key=lambda o: (ek_sync._instant(o["start"])
                                             or 0, o["start"]))
    return out


def answer(req, store=None, EventKit=None):
    """The reply to one request dict."""
    if store is None:
        store, EventKit, _ = ek_sync._ek("events")
    if str(req.get("kind") or "").startswith("split-"):
        import ek_split                 # the one kind that writes Apple items
        return ek_split.answer(req, store, EventKit)
    if req.get("kind") == "lookup":
        return {"ok": True, "lookup": lookup(store, req.get("uids") or [])}
    if req.get("kind") == "series":
        return {"ok": True, "series": series(store, EventKit,
                                             req.get("uids") or [],
                                             float(req["lo"]), float(req["hi"]))}
    lo, hi = float(req["lo"]), float(req["hi"])
    _, skipped = event_calendars(store, EventKit, True)
    return {"ok": True, "skipped_calendars": skipped,
            "events": scan(store, EventKit, lo, hi,
                           bool(req.get("all_calendars")))}


# --------------------------------------------------------------------------
# the request files
# --------------------------------------------------------------------------

def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def waiting():
    """Request files nobody has answered yet."""
    return sorted(glob.glob(os.path.join(REQ_DIR, "*.req.json")))


def serve(emit=None, store=None, EventKit=None):
    """Answer every waiting request (run inside the job that holds the
    Calendar grant). Returns how many were answered."""
    emit = emit or (lambda obj: None)
    n = 0
    for req_path in waiting():
        rid = os.path.basename(req_path)[:-len(".req.json")]
        out_path = os.path.join(REQ_DIR, rid + ".out.json")
        taken = os.path.join(REQ_DIR, rid + ".taken.json")
        try:
            os.replace(req_path, taken)         # one answer per request
        except OSError:
            continue
        req = {}
        try:
            with open(taken, encoding="utf-8") as f:
                req = json.load(f)
            if time.time() - float(req.get("asked", 0)) > REQUEST_MAX_AGE:
                reply = {"ok": False, "err": "request too old; nobody waits"}
            else:
                if store is None:
                    store, EventKit, _ = ek_sync._ek("events")
                reply = answer(req, store, EventKit)
        except SystemExit as e:                 # no Calendar access
            reply = {"ok": False, "err": "calendar access: %s" % e.code}
        except Exception as e:                  # noqa: BLE001
            reply = {"ok": False, "err": "%s: %s" % (type(e).__name__, e)}
        _write_json(out_path, reply)
        emit({"list": "answered", "request": rid, "kind": req.get("kind"),
              "ok": reply.get("ok"),
              "count": len(reply.get("events") or reply.get("lookup")
                           or reply.get("series") or reply.get("made") or [])})
        n += 1
    return n


class Unanswered(Exception):
    """No answer came back (job not started, timed out, no access)."""


def _kick(job):
    subprocess.run(["launchctl", "kickstart", job], capture_output=True)


def ask(req, timeout=None):
    """Send one request the way the push goes and return the reply dict."""
    timeout = timeout or ANSWER_TIMEOUT
    os.makedirs(REQ_DIR, exist_ok=True)
    rid = "%s_%s" % (time.strftime("%Y%m%dT%H%M%S"), uuid.uuid4().hex[:8])
    req = dict(req, id=rid, asked=time.time())
    req_path = os.path.join(REQ_DIR, rid + ".req.json")
    out_path = os.path.join(REQ_DIR, rid + ".out.json")
    taken = os.path.join(REQ_DIR, rid + ".taken.json")
    _write_json(req_path, req)
    try:
        if not CFG.push_job:
            cmd = CFG.sync_python() + [os.path.abspath(__file__), "--answer"]
            try:
                subprocess.run(cmd, capture_output=True, text=True,
                               timeout=timeout)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise Unanswered("cannot run %s: %s" % (cmd[0], e))
        else:
            job = "gui/%d/%s" % (os.getuid(), CFG.push_job)
            t0, kicked = time.time(), 0.0
            while not os.path.exists(out_path):
                if time.time() - t0 > timeout:
                    raise Unanswered("no answer from %s within %ss" % (job, timeout))
                # a push already running ignores the kick and does not read
                # requests, so kick again until a run picks ours up
                if time.time() - kicked > 10 and os.path.exists(req_path):
                    _kick(job)
                    kicked = time.time()
                time.sleep(0.5)
        if not os.path.exists(out_path):
            raise Unanswered("the answering run wrote nothing")
        with open(out_path, encoding="utf-8") as f:
            reply = json.load(f)
    finally:
        for p in (req_path, out_path, taken):
            if os.path.exists(p):
                os.remove(p)                    # our own request files only
    if not reply.get("ok"):
        raise Unanswered(reply.get("err") or "the answer says not ok")
    return reply


# --------------------------------------------------------------------------
# the ledger side
# --------------------------------------------------------------------------

def ledger_uids():
    """{uid: (div id, ledger path)} for every div any ledger this machine
    can read holds, the homes shared with us included: data-uid, and the
    series uid of a series entry (data-series-uid), so a series taken in
    counts as tracked."""
    paths = list(ek_sync.discover())
    try:
        import ek_shared
        paths += [p for p in ek_shared.shared_ledgers(CFG) if p not in paths]
    except (OSError, ImportError):
        pass
    out = {}
    for p in paths:
        try:
            items = ek_sync.extract(p)
        except (OSError, SystemExit):
            continue
        for it in items:
            for uid in (ek_sync.item_uid(it["attrs"]),
                        it["attrs"].get("data-series-uid", "").strip()):
                if uid:
                    out.setdefault(uid, (it["attrs"].get("id"), p))
    return out


def untracked(since, until, all_calendars=False, held=None):
    """(records no ledger holds, reply). `held`: {uid: ...}, default the
    ledgers on this machine."""
    lo = datetime.datetime.combine(since, datetime.time()).astimezone().timestamp()
    hi = datetime.datetime.combine(until, datetime.time()).astimezone().timestamp()
    reply = ask({"kind": "list", "lo": lo, "hi": hi,
                 "all_calendars": bool(all_calendars)})
    held = ledger_uids() if held is None else held
    return [r for r in reply["events"] if not r["uid"] or (
        r["uid"] not in held and base_uid(r["uid"]) not in held)], reply


def _answer_file():
    """--answer: the child-process route (no push_job)."""
    n = serve(lambda obj: print(json.dumps(obj, ensure_ascii=False)))
    return 0 if n else 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--answer"]:
        sys.exit(_answer_file())
    print(__doc__)
    sys.exit(2)
