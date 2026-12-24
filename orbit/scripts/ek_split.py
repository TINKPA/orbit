#!/usr/bin/env python3
"""ek_split: a recurring Calendar series becomes one Apple event per
occurrence, each bound to its own ledger div (references/ek.md, "Series").

One ledger entry is one Apple event, also for a repeated session. A series
made in Calendar is taken in as a series entry (ek_put.py put with
data-series-uid); `ek_put.py split <series id>` then replaces the Apple
series with single events:

  1. plan     ask Apple for the series' occurrences in the window (from the
              first occurrence, however old, to the series' end or one
              year ahead); each gets a div: the occurrence div the
              catch-up already wrote (same id), or a new one. An occurrence
              div marked data-deleted (it did not happen) gets no event; a
              cancelled occurrence has no Apple item and no event either.
  2. make     Apple side: back the series up (rule, notes, alarms, place,
              every occurrence) to <state_dir>/archive/<day>-series-split/,
              then create one single event per occurrence, a copy of it as
              the user made it (title, notes, time and zone, calendar, alarms,
              place, URL) with the ledger token on top of the notes. A token
              already in Calendar (an earlier run died halfway) is reused,
              never made twice. Any failure removes what this run made.
  3. bind     the ledger: each div gets data-uid and data-adopted (the title,
              time, alarms and place stay the user's, as for an adopted
              event) and is no longer record-only; the series entry gets
              data-split. A ledger that cannot be written undoes step 2.
  4. push     the push confirms every bound div (verdict ok).
  5. remove   Apple side: only when every single event exists under its uid
              with its token, the whole Apple series goes (all occurrences,
              span future from the first; a detached one too), then the
              window is listed again: no item under the series uid, each
              token exactly once.

Guards: a series someone else organised (an invitation, or one with
attendees) is never touched; on a member's side a series in a calendar both
people see is the owner's; shared homes are the owner's side's (as for the
catch-up). One series at a time.

"""

import datetime
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ek_sync  # noqa: E402
import ek_untracked  # noqa: E402

CFG = ek_sync.CFG
SPLIT = "data-split"            # on a series entry: its occurrences are events
AHEAD_DAYS = 365                # how far ahead an open series is split
_EK_SPAN_THIS, _EK_SPAN_FUTURE = 0, 1


def archive_dir(day):
    return os.path.join(CFG.state_dir, "archive",
                        "%s-series-split" % day.strftime("%Y%m%d"))


def occ_key(v):
    """data-occurrence as a comparable key (ek_put._occ_key's twin: the
    Apple side must not import the writer)."""
    v = (v or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", v):
        return v
    t = ek_sync._instant(v)
    return int(round(t)) if t is not None else v


# --------------------------------------------------------------------------
# Apple side: answered inside the job that holds the Calendar grant
# --------------------------------------------------------------------------

def _items(store, uid):
    try:
        found = store.calendarItemsWithExternalIdentifier_(uid) or []
    except Exception:                           # noqa: BLE001
        return []
    return [i for i in found if getattr(i, "eventIdentifier", None)]


def not_ours(ev):
    """Why this series is not the user's to split, or None."""
    if ek_untracked.is_invite(ev):
        return "someone else organised it (an invitation)"
    try:
        if ev.hasAttendees():
            return "it has attendees: a change would reach other people"
    except AttributeError:
        pass
    return None


def _occurrences(store, EventKit, uid, lo, hi):
    """Token-less items of this series between two epochs."""
    cals, _ = ek_untracked.event_calendars(store, EventKit, True)
    out = []
    for ev in ek_sync._events_between(store, cals, lo, hi):
        if ek_untracked.base_uid(ek_sync.external_uid(ev)) != uid:
            continue
        if ek_untracked.token_of(ev):
            continue
        out.append(ev)
    return out


def _tokened(store, EventKit, lo, hi, ids):
    """{token: [events]} for these div ids in the window."""
    cals, _ = ek_untracked.event_calendars(store, EventKit, True)
    want, out = set(ids), {}
    for ev in ek_sync._events_between(store, cals, lo, hi):
        t = ek_untracked.token_of(ev)
        if t in want:
            out.setdefault(t, []).append(ev)
    return out


def _record(ev):
    rec = ek_untracked.describe(ev)
    rec.update(ek_untracked.occurrence_of(ev))
    tz = ev.timeZone()
    rec["time_zone"] = str(tz.name()) if tz is not None else None
    rec["external_uid"] = ek_sync.external_uid(ev)
    return rec


def _write_backup(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):        # a re-run keeps the first, truest copy
        return path
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def header(div_id, source):
    """The token header the loop puts on top of an event's notes."""
    return "ek:%s\n%s#%s" % (div_id, source, div_id)


def snapshot(ev):
    """What a copy of `ev` needs, as plain values (dates, zone, URL and
    coordinates are value objects). Read before anything is saved: a commit
    refreshes the store, and an event (or the calendar object reached
    through it) fetched before that commit can no longer be saved against
    (real EventKit: EKCADErrorDomain 1010, "Object not found")."""
    alarms = []
    for al in list(ev.alarms() or []):
        when = al.absoluteDate() if hasattr(al, "absoluteDate") else None
        alarms.append(("abs", when) if when is not None
                      else ("rel", float(al.relativeOffset())))
    cal = ev.calendar()
    try:
        cal_id = str(cal.calendarIdentifier())
    except AttributeError:
        cal_id = None
    tz = ev.timeZone() if not ev.isAllDay() else None
    return {"title": str(ev.title() or ""), "notes": str(ev.notes() or ""),
            "start": ev.startDate(), "end": ev.endDate(),
            "all_day": bool(ev.isAllDay()), "tz": tz,
            "cal_id": cal_id, "cal_title": str(cal.title()),
            "location": str(ev.location() or "") or None,
            "geo": ek_sync._event_geo(ev), "url": ev.URL(),
            "alarms": alarms}


def _calendar(store, EventKit, snap):
    """The calendar, fetched from the store now (never through an event)."""
    cal = None
    if snap.get("cal_id") and hasattr(store, "calendarWithIdentifier_"):
        cal = store.calendarWithIdentifier_(snap["cal_id"])
    if cal is None:
        cal = ek_sync._writable_calendars(store, EventKit).get(snap["cal_title"])
    if cal is None:
        raise RuntimeError("calendar %r not found or read-only"
                           % snap["cal_title"])
    return cal


def copy_event(store, EventKit, snap, div_id, source, start=None, end=None):
    """A new single event that is the snapshot of an occurrence as the user
    made it, the token on top of its notes. `start` / `end`: NSDates for
    another slot (rolling). Not saved here."""
    ev = EventKit.EKEvent.eventWithEventStore_(store)
    ev.setCalendar_(_calendar(store, EventKit, snap))
    ev.setTitle_(snap["title"])
    ev.setAllDay_(snap["all_day"])
    ev.setStartDate_(start if start is not None else snap["start"])
    ev.setEndDate_(end if end is not None else snap["end"])
    if not snap["all_day"]:
        ev.setTimeZone_(snap["tz"])             # None keeps it floating
    kept = ek_sync.strip_notes_block(
        re.sub(r"^ek:\S+\n\S+#\S+\n*", "", snap["notes"])).strip()
    ev.setNotes_(header(div_id, source) + ("\n\n" + kept if kept else ""))
    set_place(ev, EventKit, snap["location"], snap["geo"])
    if snap["url"] is not None:
        ev.setURL_(snap["url"])
    # setCalendar_ pre-attaches the account's default alert: clear it, the
    # copy carries exactly the occurrence's own alarms
    for old in list(ev.alarms() or []):
        ev.removeAlarm_(old)
    for kind, v in snap["alarms"]:
        ev.addAlarm_(EventKit.EKAlarm.alarmWithAbsoluteDate_(v) if kind == "abs"
                     else EventKit.EKAlarm.alarmWithRelativeOffset_(v))
    return ev


def set_place(ev, EventKit, text, geo):
    """The place as the loop writes it (ek_sync._set_location): the text
    (title, newline, address), and a structured location with that title
    and the coordinates when they are known."""
    if not text:
        return
    loc = ek_sync._geo_location(*geo) if geo else None
    if loc is not None:
        sl = EventKit.EKStructuredLocation.locationWithTitle_(text)
        sl.setGeoLocation_(loc)
        ev.setStructuredLocation_(sl)
    else:
        ev.setLocation_(text)


def has_place(ev):
    return bool(str(ev.location() or "").strip()) or \
        ek_sync._event_geo(ev) is not None


def place_pass(store, EventKit, items):
    """Give each single the place it should have where it has none, one
    event and one commit at a time: a place set on an event saved with
    commit=False did not survive the batch commit on real EventKit (the
    pilot). items: [{div_id, uid, text, geo}]. Only the place is written;
    an event that already has one, or whose token is not div_id, is left
    alone. Returns [{div_id, place}] with place set / had / missing /
    error."""
    out = []
    for it in items:
        if not it.get("text"):
            continue
        evs = [e for e in _items(store, it["uid"])
               if ek_untracked.token_of(e) == it["div_id"]]
        if len(evs) != 1:
            out.append({"div_id": it["div_id"], "place": "missing",
                        "found": len(evs)})
            continue
        ev = evs[0]
        if has_place(ev):
            out.append({"div_id": it["div_id"], "place": "had"})
            continue
        set_place(ev, EventKit, it["text"], it.get("geo"))
        try:
            ok, err = store.saveEvent_span_commit_error_(ev, _EK_SPAN_THIS,
                                                        True, None)
        except Exception as e:                  # noqa: BLE001
            ok, err = False, e
        back = [e for e in _items(store, it["uid"])
                if ek_untracked.token_of(e) == it["div_id"]]
        if ok and back and has_place(back[0]):
            out.append({"div_id": it["div_id"], "place": "set",
                        "location": ek_untracked.location_of(back[0])})
        else:
            out.append({"div_id": it["div_id"], "place": "error",
                        "err": str(err) if err else "not there on read-back"})
    return out


def repair_place(store, EventKit, req):
    """split-place: place_pass for req items; nothing else is written."""
    res = place_pass(store, EventKit, req.get("items") or [])
    return {"ok": not [r for r in res if r["place"] in ("error", "missing")],
            "places": res}


def _commit(store):
    """Commit what was saved with commit=False; on failure throw it all
    away (nothing reaches Calendar). Raises RuntimeError."""
    try:
        res = store.commit_(None)
    except Exception as e:                      # noqa: BLE001
        res = (False, e)
    ok, err = res if isinstance(res, tuple) else (res, None)
    if not ok:
        store.reset()
        raise RuntimeError("commit refused: %s" % err)


def _save_all(store, evs):
    """Save every new event in one transaction: all or none."""
    for ev in evs:
        try:
            ok, err = store.saveEvent_span_commit_error_(ev, _EK_SPAN_THIS,
                                                        False, None)
        except Exception as e:                  # noqa: BLE001
            ok, err = False, e
        if not ok:
            store.reset()
            raise RuntimeError("save refused: %s" % err)
    _commit(store)


def _remove(store, evs):
    """Remove these events in one transaction. [errors]."""
    errs = []
    for ev in evs:
        try:
            ok, err = store.removeEvent_span_commit_error_(ev, _EK_SPAN_THIS,
                                                          False, None)
        except Exception as e:                  # noqa: BLE001
            ok, err = False, e
        if not ok:
            errs.append(str(err))
    if evs and not errs:
        try:
            _commit(store)
        except RuntimeError as e:
            errs.append(str(e))
    elif errs:
        store.reset()
    return errs


def make(store, EventKit, req):
    """split-make: back the series up, then one single per wanted slot.
    req: uid, lo, hi, backup (path), items [{div_id, occurrence, source}]."""
    uid, lo, hi = req["uid"], float(req["lo"]), float(req["hi"])
    master = ek_untracked.master_of(_items(store, uid))
    if master is None:
        return {"ok": False, "err": "Apple has no series under uid %s" % uid}
    why = not_ours(master)
    if why:
        return {"ok": False, "refused": True,
                "err": "not split: %s" % why}
    occs = _occurrences(store, EventKit, uid, lo, hi)
    rules = list(master.recurrenceRules() or [])
    backup = _write_backup(req["backup"], {
        "uid": uid, "saved": datetime.datetime.now().astimezone().isoformat(),
        "also_removed_empty": req.get("empty") or [],
        "series": _record(master),
        "rules": [ek_untracked.rrule_text(r) for r in rules],
        "occurrences": sorted((_record(e) for e in occs),
                              key=lambda r: r["start"] or "")})
    by_slot = {}
    for ev in occs:
        by_slot.setdefault(occ_key(ek_untracked.occurrence_of(ev)["occurrence"]),
                           []).append(ev)
    ids = [it["div_id"] for it in req["items"]]
    have = _tokened(store, EventKit, lo - 86400, hi + 86400, ids)
    places = {}
    try:
        # every copy is read and built before anything is saved, and all
        # are saved in one commit: a refused one leaves nothing in Calendar
        evs = []
        for it in req["items"]:
            did = it["div_id"]
            prior = have.get(did) or []
            if len(prior) > 1:
                raise RuntimeError("%s: ek:%s is already on %d events"
                                   % (did, did, len(prior)))
            hits = by_slot.get(occ_key(it["occurrence"])) or []
            if prior:                            # an earlier run made it
                if len(hits) == 1:
                    snap = snapshot(hits[0])
                    places[did] = (snap["location"], snap["geo"])
                evs.append((did, prior[0], "reused"))
                continue
            if len(hits) != 1:
                raise RuntimeError("%s: %d Apple occurrences in slot %s"
                                   % (did, len(hits), it["occurrence"]))
            snap = snapshot(hits[0])
            places[did] = (snap["location"], snap["geo"])
            evs.append((did, snap, "created"))
        evs = [(did, copy_event(store, EventKit, x, did, it["source"])
                if how == "created" else x, how)
               for (did, x, how), it in zip(evs, req["items"])]
        _save_all(store, [ev for _, ev, how in evs if how == "created"])
    except Exception as e:                      # noqa: BLE001
        return {"ok": False, "backup": backup,
                "err": "%s: %s; nothing was committed to Calendar"
                       % (type(e).__name__, e)}
    reply = _with_places(store, EventKit, _made(store, evs, backup=backup),
                         places)
    if not reply.get("ok") and reply.get("made"):
        # all or nothing: the singles this run made go again
        u = undo(store, EventKit, {"expect": {
            m["div_id"]: m["uid"] for m in reply["made"]
            if m["how"] == "created" and m["uid"]}})
        reply["err"] = "%s; undone: %s" % (reply.get("err"),
                                           u.get("removed") if u["ok"]
                                           else u["errors"])
    return reply


def _with_places(store, EventKit, reply, places):
    """After the batch commit: the place pass over the singles (`places`:
    {div_id: (text, geo)}); a single still without its place makes the
    reply not ok, so the series is not removed."""
    if not reply.get("ok"):
        return reply
    res = place_pass(store, EventKit, [
        {"div_id": m["div_id"], "uid": m["uid"],
         "text": places.get(m["div_id"], (None, None))[0],
         "geo": places.get(m["div_id"], (None, None))[1]}
        for m in reply["made"]])
    reply["places"] = {r["div_id"]: r["place"] for r in res}
    for m in reply["made"]:
        # what the div mirrors: alarms and place as Apple now has them
        evs = [e for e in _items(store, m["uid"])
               if ek_untracked.token_of(e) == m["div_id"]]
        if len(evs) == 1:
            m["alarms"] = ek_untracked.alarms_of(evs[0])
            m["location"] = ek_untracked.location_of(evs[0])
    bad = [r for r in res if r["place"] in ("error", "missing")]
    if bad:
        reply["ok"] = False
        reply["err"] = ("%d single(s) made without their place: %s"
                        % (len(bad), bad))
    return reply


def _made(store, evs, **extra):
    """The reply for events just committed: each one's uid and times. A
    missing uid is an error (the singles stay; the caller's undo needs
    their tokens, which `check` lists)."""
    made = []
    for did, ev, how in evs:
        actual = ek_sync.event_actual(ev)
        made.append({"div_id": did, "uid": ek_sync.external_uid(ev),
                     "how": how, "start": actual["data-start"],
                     "end": actual["data-end"],
                     "calendar": actual["data-calendar"]})
    nouid = [m["div_id"] for m in made if not m["uid"]]
    if nouid:
        return dict(extra, ok=False, made=made,
                    err="Apple gave no uid for %s" % nouid)
    return dict(extra, ok=True, made=made)


def undo(store, EventKit, req):
    """split-undo: remove singles this split made ({div_id: uid}), each only
    when it still carries its own token; one commit."""
    evs = []
    for did, uid in (req.get("expect") or {}).items():
        evs += [e for e in _items(store, uid) if ek_untracked.token_of(e) == did]
    errs = _remove(store, evs)
    return {"ok": not errs, "removed": 0 if errs else len(evs), "errors": errs}


def check(store, EventKit, req):
    """split-check (read-only): every event in the window whose token starts
    with `prefix`, and how many items Apple still files under the series
    uid (base uid, /RID= ones included)."""
    lo, hi, prefix = float(req["lo"]), float(req["hi"]), req["prefix"]
    cals, _ = ek_untracked.event_calendars(store, EventKit, True)
    toks, left = [], 0
    for ev in ek_sync._events_between(store, cals, lo - 86400, hi + 86400):
        t = ek_untracked.token_of(ev)
        if t and t.startswith(prefix):
            toks.append({"token": t, "uid": ek_sync.external_uid(ev),
                         "start": ek_sync.event_actual(ev)["data-start"],
                         "title": str(ev.title() or ""),
                         "alarms": ek_untracked.alarms_of(ev),
                         "location": ek_untracked.location_of(ev)})
        elif req.get("uid") and ek_untracked.base_uid(
                ek_sync.external_uid(ev)) == req["uid"]:
            left += 1
    toks.sort(key=lambda r: (r["start"] or "", r["token"]))
    return {"ok": True, "tokens": toks, "series_occurrences": left}


def _keep_snapshot(ev):
    """A detached occurrence adopted as an entry of its own, as plain values,
    for the backup file (JSON) and for re-making it."""
    snap = snapshot(ev)
    rec = _record(ev)
    return snap, rec


def remove(store, EventKit, req):
    """split-remove: check every single, keep the adopted detached
    occurrences, then take the Apple series out (a series removed takes its
    whole recurrence set and its detached occurrences with it, so all the
    group goes in one request), re-make the kept ones with their own token,
    and verify. req: uids (or uid), lo, hi, expect {div_id: uid}, keep
    [{uid, token, source}], keep_backup (path)."""
    uids = req.get("uids") or [req["uid"]]
    lo, hi = float(req["lo"]), float(req["hi"])
    expect = req.get("expect") or {}
    missing = []
    for did, su in expect.items():
        evs = [e for e in _items(store, su) if ek_untracked.token_of(e) == did]
        if len(evs) != 1:
            missing.append({"div_id": did, "uid": su, "found": len(evs)})
    if missing:
        return {"ok": False, "missing": missing,
                "err": "%d single event(s) not found once under their uid: "
                       "the series is NOT removed" % len(missing)}
    kept_snaps, records = [], []
    for k in req.get("keep") or []:
        evs = [e for e in _items(store, k["uid"])
               if ek_untracked.token_of(e) == k["token"]]
        if len(evs) != 1:
            return {"ok": False, "err": "kept occurrence %s (ek:%s) found %d "
                    "times: the series is NOT removed"
                    % (k["uid"], k["token"], len(evs))}
        snap, rec = _keep_snapshot(evs[0])
        kept_snaps.append((k, snap))
        records.append(dict(rec, token=k["token"], source=k["source"]))
    if records and req.get("keep_backup"):
        _write_backup(req["keep_backup"], {"saved": datetime.datetime.now(
        ).astimezone().isoformat(), "kept": records})
    errs = []
    for uid in uids:
        master = ek_untracked.master_of(_items(store, uid))
        if master is not None and not_ours(master):
            return {"ok": False, "err": "not removed: %s" % not_ours(master)}
    for uid in uids:
        master = ek_untracked.master_of(_items(store, uid))
        if master is None:
            continue                    # gone with another of the set
        try:
            ok, err = store.removeEvent_span_commit_error_(
                master, _EK_SPAN_FUTURE, True, None)
        except Exception as e:                  # noqa: BLE001
            ok, err = False, e
        if not ok:
            errs.append(str(err))
    # detached occurrences not kept, and any the removal left
    keep_tok = {k["token"] for k, _ in kept_snaps}
    rest = []
    for uid in uids:
        rest += [e for e in _items(store, uid)
                 if ek_untracked.token_of(e) not in keep_tok
                 and not (ek_untracked.token_of(e) or "") in expect]
        rest += [e for e in _occurrences(store, EventKit, uid, lo, hi)
                 if e not in rest]
    errs += _remove(store, rest)
    # the kept ones: still there (the removal spared them) or made again
    kept, todo = {}, []
    for k, snap in kept_snaps:
        still = [e for e in _items(store, k["uid"])
                 if ek_untracked.token_of(e) == k["token"]]
        if still:
            kept[k["token"]] = k["uid"]
        else:
            todo.append((k, snap))
    if todo:
        evs = [copy_event(store, EventKit, snap, k["token"], k["source"])
               for k, snap in todo]
        try:
            _save_all(store, evs)
        except RuntimeError as e:
            errs.append("kept occurrences not made again: %s" % e)
            evs = []
        for (k, snap), ev in zip(todo, evs):
            kept[k["token"]] = ek_sync.external_uid(ev)
        res = place_pass(store, EventKit, [
            {"div_id": k["token"], "uid": kept.get(k["token"]),
             "text": snap["location"], "geo": snap["geo"]}
            for k, snap in todo if kept.get(k["token"])])
        errs += ["%s: place %s" % (r["div_id"], r["place"]) for r in res
                 if r["place"] in ("error", "missing")]
    left = 0
    for uid in uids:
        left += len([e for e in _items(store, uid)
                     if not ek_untracked.token_of(e)])
        left += len(_occurrences(store, EventKit, uid, lo, hi))
    want = list(expect) + list(keep_tok)
    counts = {did: len(v) for did, v in
              _tokened(store, EventKit, lo - 86400, hi + 86400, want).items()}
    twice = sorted(d for d, n in counts.items() if n > 1)
    absent = sorted(d for d in want if not counts.get(d))
    ok = not errs and left == 0 and not twice and not absent
    return {"ok": ok, "series_left": left, "twice": twice, "absent": absent,
            "errors": errs, "singles": len(expect), "kept": kept,
            **({} if ok else {"err": "removal not clean: left %d, twice %s, "
                              "absent %s, errors %s"
                              % (left, twice, absent, errs)})}


def restore(store, EventKit, req):
    """split-restore: make single events from a restore spec (plain values,
    e.g. read from a Calendar backup), each with its div's token; a token
    already in Calendar is reused, never made twice. req items [{div_id,
    source, title, user_notes, start_epoch, end_epoch, time_zone, all_day,
    calendar, location {text, lat, lon}, alarms, url}]."""
    from Foundation import NSDate
    items = req.get("items") or []
    if not items:
        return {"ok": True, "made": []}
    lo = min(float(it["start_epoch"]) for it in items)
    hi = max(float(it["end_epoch"]) for it in items)
    have = _tokened(store, EventKit, lo - 86400, hi + 86400,
                    [it["div_id"] for it in items])
    places, evs = {}, []
    try:
        for it in items:
            did = it["div_id"]
            loc = it.get("location") or {}
            geo = (loc["lat"], loc["lon"]) if "lat" in loc and "lon" in loc \
                else None
            places[did] = (loc.get("text"), geo)
            prior = [e for e in have.get(did) or []
                     if ek_sync.external_uid(e) != it.get("replace_uid")]
            if len(prior) > 1:
                raise RuntimeError("%s: ek:%s is already on %d events"
                                   % (did, did, len(prior)))
            if prior:
                evs.append((did, prior[0], "reused"))
                continue
            tz = None
            if it.get("time_zone") and not it.get("all_day"):
                from Foundation import NSTimeZone
                tz = NSTimeZone.timeZoneWithName_(it["time_zone"])
            url = None
            if it.get("url"):
                from Foundation import NSURL
                url = NSURL.URLWithString_(it["url"])
            snap = {"title": it["title"], "notes": it.get("user_notes") or "",
                    "start": NSDate.dateWithTimeIntervalSince1970_(
                        float(it["start_epoch"])),
                    "end": NSDate.dateWithTimeIntervalSince1970_(
                        float(it["end_epoch"])),
                    "all_day": bool(it.get("all_day")), "tz": tz,
                    "cal_id": None, "cal_title": it["calendar"],
                    "location": loc.get("text"), "geo": geo, "url": url,
                    "alarms": [("abs", NSDate.dateWithTimeIntervalSince1970_(
                        float(a["absoluteDate"]))) if "absoluteDate" in a
                        else ("rel", float(a["relativeOffset"]))
                        for a in it.get("alarms") or []]}
            evs.append((did, copy_event(store, EventKit, snap, did,
                                        it["source"]), "created"))
        _save_all(store, [ev for _, ev, how in evs if how == "created"])
    except Exception as e:                      # noqa: BLE001
        return {"ok": False, "err": "%s: %s; nothing was committed to "
                                    "Calendar" % (type(e).__name__, e)}
    reply = _with_places(store, EventKit, _made(store, evs), places)
    if reply.get("ok"):
        # an item re-made in place of a fragile one (replace_uid): the old
        # one goes only now that its copy exists with the same token
        old = []
        for it in items:
            if it.get("replace_uid"):
                old += [e for e in _items(store, it["replace_uid"])
                        if ek_untracked.token_of(e) == it["div_id"]]
        errs = _remove(store, old)
        reply["replaced"] = len(old) - len(errs)
        if errs:
            reply.update(ok=False, err="the replaced item(s) stay: %s" % errs)
    return reply


def answer(req, store, EventKit):
    kind = req.get("kind")
    if kind == "split-make":
        return make(store, EventKit, req)
    if kind == "split-undo":
        return undo(store, EventKit, req)
    if kind == "split-remove":
        return remove(store, EventKit, req)
    if kind == "split-roll":
        return roll_make(store, EventKit, req)
    if kind == "split-check":
        return check(store, EventKit, req)
    if kind == "split-place":
        return repair_place(store, EventKit, req)
    if kind == "split-restore":
        return restore(store, EventKit, req)
    return {"ok": False, "err": "unknown split request %r" % kind}




# --------------------------------------------------------------------------
# rolling: the next singles of a split series without an end
# --------------------------------------------------------------------------

def _rule_parts(text):
    parts = {}
    for chunk in (text or "").replace("RRULE:", "", 1).split(";"):
        k, _, v = chunk.partition("=")
        if k.strip():
            parts[k.strip().upper()] = v.strip().upper()
    return parts


def unrollable(text):
    """Why this rule cannot be rolled by expand(), or None. The rules in
    use are plain: every N days, weeks (on some weekdays), months (on the
    start's day or some days of the month) or years."""
    try:
        ek_sync.parse_rrule(text)
    except ValueError as e:
        return str(e)
    p = _rule_parts(text)
    freq = p.get("FREQ")
    extra = set(p) - {"FREQ", "INTERVAL", "UNTIL", "COUNT", "WKST", "BYDAY",
                      "BYMONTHDAY"}
    if extra:
        return "rule part(s) %s" % ",".join(sorted(extra))
    if "BYDAY" in p and (freq != "WEEKLY" or re.search(r"\d", p["BYDAY"])):
        return "BYDAY with %s" % freq
    if "BYMONTHDAY" in p and freq != "MONTHLY":
        return "BYMONTHDAY with %s" % freq
    return None


def expand(text, dtstart, hi):
    """[(data-occurrence value, epoch)] of a rule from its first slot
    (`dtstart`, a data-start value) up to the epoch `hi`, in order. A timed
    slot keeps its local wall-clock time across a DST change, as Calendar
    does. Raises ValueError for a rule unrollable() names."""
    why = unrollable(text)
    if why:
        raise ValueError("cannot roll %r: %s" % (text, why))
    from zoneinfo import ZoneInfo
    p = _rule_parts(text)
    rule = ek_sync.parse_rrule(text)
    freq, step = p["FREQ"], rule["interval"]
    zone = ek_sync.local_tz_name()
    tz = ZoneInfo(zone)
    all_day = bool(re.match(r"^\d{4}-\d{2}-\d{2}$", dtstart.strip()))
    if all_day:
        first = datetime.datetime.fromisoformat(dtstart.strip())
    else:
        first = datetime.datetime.fromisoformat(dtstart.strip()).astimezone(
            tz).replace(tzinfo=None)
    until = rule["until"].timestamp() if rule["until"] is not None else None
    count = rule["count"]
    names = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
    days = sorted(names.index(d) for d in p.get("BYDAY", "").split(",") if d)
    mdays = [int(d) for d in p.get("BYMONTHDAY", "").split(",") if d]

    def at(y, m, d):
        try:
            return first.replace(year=y, month=m, day=d)
        except ValueError:          # 31st in a short month, 29 February
            return None

    def periods():
        k = 0
        while True:
            if freq == "DAILY":
                yield [first + datetime.timedelta(days=k * step)]
            elif freq == "WEEKLY":
                monday = first - datetime.timedelta(days=first.weekday())
                week = monday + datetime.timedelta(weeks=k * step)
                if days:
                    yield [week + datetime.timedelta(days=d) for d in days]
                else:
                    yield [first + datetime.timedelta(weeks=k * step)]
            elif freq == "MONTHLY":
                n = first.month - 1 + k * step
                y, m = first.year + n // 12, n % 12 + 1
                yield [at(y, m, d) for d in (sorted(mdays) or [first.day])]
            else:                                   # YEARLY
                yield [at(first.year + k * step, first.month, first.day)]
            k += 1

    out, n = [], 0
    for slots in periods():
        for s in slots:
            if s is None or s < first:
                continue
            if all_day:
                t = datetime.datetime.combine(s.date(), datetime.time(),
                                              tz).timestamp()
                value = s.date().isoformat()
            else:
                t = s.replace(tzinfo=tz).timestamp()
                value = ek_sync.iso_in_tz(t, zone)
            if t >= hi or (until is not None and t > until) or \
                    (count and n >= count):
                return out
            n += 1
            out.append((value, t))
        if len(out) > 5000:                 # a runaway rule: stop, loudly
            raise ValueError("rule %r gives more than 5000 slots" % text)


def roll_make(store, EventKit, req):
    """split-roll: req items [{div_id, source, template (uid of the
    series' latest single), start (epoch)}]. Each new single is a copy of
    the template, same length, at the new start; a token already in
    Calendar is reused."""
    from Foundation import NSDate
    items = req.get("items") or []
    if not items:
        return {"ok": True, "made": []}
    lo = min(float(it["start"]) for it in items)
    hi = max(float(it["start"]) for it in items)
    have = _tokened(store, EventKit, lo - 86400, hi + 2 * 86400,
                    [it["div_id"] for it in items])
    places = {}
    try:
        evs, snaps = [], {}
        for it in items:
            did = it["div_id"]
            prior = have.get(did) or []
            if len(prior) > 1:
                raise RuntimeError("%s: ek:%s is already on %d events"
                                   % (did, did, len(prior)))
            if prior:
                evs.append((did, prior[0], "reused"))
                continue
            if it["template"] not in snaps:
                tpl = [e for e in _items(store, it["template"])
                       if ek_untracked.token_of(e)]
                if len(tpl) != 1:
                    raise RuntimeError("%s: template %s found %d times"
                                       % (did, it["template"], len(tpl)))
                snaps[it["template"]] = snapshot(tpl[0])
            snap = snaps[it["template"]]
            places[did] = (snap["location"], snap["geo"])
            length = snap["end"].timeIntervalSince1970() - \
                snap["start"].timeIntervalSince1970()
            t = float(it["start"])
            evs.append((did, copy_event(
                store, EventKit, snap, did, it["source"],
                NSDate.dateWithTimeIntervalSince1970_(t),
                NSDate.dateWithTimeIntervalSince1970_(t + length)), "created"))
        _save_all(store, [ev for _, ev, how in evs if how == "created"])
    except Exception as e:                      # noqa: BLE001
        return {"ok": False, "err": "%s: %s; nothing was committed to "
                                    "Calendar" % (type(e).__name__, e)}
    reply = _with_places(store, EventKit, _made(store, evs), places)
    if reply.get("ok"):
        # an item re-made in place of a fragile one (replace_uid): the old
        # one goes only now that its copy exists with the same token
        old = []
        for it in items:
            if it.get("replace_uid"):
                old += [e for e in _items(store, it["replace_uid"])
                        if ek_untracked.token_of(e) == it["div_id"]]
        errs = _remove(store, old)
        reply["replaced"] = len(old) - len(errs)
        if errs:
            reply.update(ok=False, err="the replaced item(s) stay: %s" % errs)
    return reply


# --------------------------------------------------------------------------
# what else a removal would take: read from Calendar's own database
# --------------------------------------------------------------------------
# EventKit does not show it, but removing a series also removes (a) every
# other series in its iCloud recurrence set (the halves a "this and future"
# edit made: one removal took four series in the pilot) and (b) its
# detached occurrences (/RID= uids), also those adopted as entries of their
# own. Calendar's database names both: CalendarItem.recurrence_set and
# orig_item_id. It is read from a private copy, never opened in place.

CAL_DBS = ("~/Library/Group Containers/group.com.apple.calendar/Calendar.sqlitedb",
           "~/Library/Calendars/Calendar.sqlitedb")


class LinksUnknown(Exception):
    """Calendar's database could not be read: what a removal would take is
    unknown, so nothing is removed."""


def _db_copy():
    import shutil
    import tempfile
    for cand in CAL_DBS:
        src = os.path.expanduser(cand)
        if not os.path.exists(src):
            continue
        tmp = tempfile.mkdtemp(prefix="ek-split-db-")
        try:
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(src + suffix):
                    shutil.copy2(src + suffix, os.path.join(
                        tmp, "Calendar.sqlitedb" + suffix))
        except OSError as e:
            raise LinksUnknown("cannot copy %s: %s" % (src, e))
        return os.path.join(tmp, "Calendar.sqlitedb")
    raise LinksUnknown("no Calendar database at %s" % ", ".join(CAL_DBS))


def calendar_links(uids, db=None):
    """{series uid: {"set": [other series uids in its recurrence set],
    "empty": [members of the set with no occurrence at all],
    "detached": [{"uid", "token"}]}}: what removing each series would take
    besides its own occurrences. Raises LinksUnknown."""
    import sqlite3
    path = db or _db_copy()
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        rows = con.execute(
            "select ROWID, unique_identifier, orig_item_id, recurrence_set, "
            "description from CalendarItem").fetchall()
        # a series whose end lies before its own start has no occurrence
        # at all (the leftover half of a "this and future" edit)
        empty = {str(u or "") for (u,) in con.execute(
            "select i.unique_identifier from CalendarItem i join Recurrence r "
            "on r.owner_id = i.ROWID where i.orig_item_id = 0 and "
            "r.end_date is not null and r.end_date < i.start_date")}
        con.close()
    except sqlite3.Error as e:
        raise LinksUnknown("cannot read %s: %s" % (path, e))
    finally:
        if db is None:
            import shutil
            shutil.rmtree(os.path.dirname(path), ignore_errors=True)
    by_uid, sets, kids = {}, {}, {}
    for rowid, uid, orig, rset, desc in rows:
        uid = str(uid or "")
        if not orig:
            by_uid.setdefault(uid, rowid)
            if rset:
                sets.setdefault(rset, set()).add(uid)
        else:
            m = re.search(r"ek:(\S+)", str(desc or ""))
            kids.setdefault(orig, []).append(
                {"uid": uid, "token": m.group(1) if m else None})
    rset_of = {str(u or ""): rs for _, u, o, rs, _ in rows if not o and rs}
    out = {}
    for uid in uids:
        rs = rset_of.get(uid)
        rowid = by_uid.get(uid)
        others = sorted(sets.get(rs, set()) - {uid}) if rs else []
        out[uid] = {
            "set": [u for u in others if u not in empty],
            "empty": [u for u in others if u in empty],
            "detached": kids.get(rowid, []) if rowid is not None else []}
    return out
