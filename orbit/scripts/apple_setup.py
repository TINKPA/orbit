#!/usr/bin/env python3
"""Orbit setup, Apple step: Calendar and Reminders access, calendars, list.

Asks macOS for Calendar and Reminders access (the first run shows the two
system permission dialogs; the person at the Mac answers them), then checks
that every calendar named in orbit.yaml, the Reminders list and the state
lists exist. With --create, missing ones are made in the default account.

Needs a Python that imports EventKit; setup.py runs it through the
interpreter orbit_config.sync_python() picks (uv adds pyobjc on the fly).

  python3 apple_setup.py            # check only
  python3 apple_setup.py --create   # also create what is missing

Output: one JSON object per line; exit 1 if something is still missing.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orbit_config  # noqa: E402

EVENT, REMINDER = 0, 1   # EKEntityTypeEvent, EKEntityTypeReminder


def emit(**kw):
    print(json.dumps(kw, ensure_ascii=False), flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--create", action="store_true",
                    help="create missing calendars and the Reminders list")
    a = ap.parse_args(argv)

    cfg = orbit_config.load()
    from ek_sync import _ek       # access plumbing shared with the sync loop

    missing = 0
    # made when missing: the calendars, the default list and the lists that
    # only reminder_states names (the owner's own, one per state)
    own_lists = [cfg.reminder_list] + [
        n for n in cfg.allowed_reminder_lists
        if n not in cfg.named_reminder_lists]
    wanted = [("events", EVENT, sorted(set(cfg.calendars.values()))),
              ("reminders", REMINDER, own_lists)]
    for entity, etype, names in wanted:
        store, EventKit, _spin = _ek(entity)
        emit(step="access", entity=entity, ok=True)
        have = {c.title() for c in store.calendarsForEntityType_(etype)}
        if etype == REMINDER:
            # data-list targets are the user's own (often shared) lists:
            # reported when missing, never created
            for name in cfg.named_reminder_lists[1:]:
                ok = name in have
                emit(step="exists" if ok else "missing", entity=entity,
                     name=name, ok=ok, **({} if ok else {
                         "fix": "create the list in the Reminders app"}))
                missing += 0 if ok else 1
        for name in names:
            if name in have:
                emit(step="exists", entity=entity, name=name, ok=True)
                continue
            if not a.create:
                emit(step="missing", entity=entity, name=name, ok=False,
                     fix="rerun with --create, or create it in the "
                         f"{'Calendar' if etype == EVENT else 'Reminders'} app")
                missing += 1
                continue
            cal = EventKit.EKCalendar.calendarForEntityType_eventStore_(etype, store)
            cal.setTitle_(name)
            default = (store.defaultCalendarForNewEvents() if etype == EVENT
                       else store.defaultCalendarForNewReminders())
            cal.setSource_(default.source())
            ok, err = store.saveCalendar_commit_error_(cal, True, None)
            emit(step="create", entity=entity, name=name, ok=bool(ok),
                 error=str(err) if not ok else None)
            missing += 0 if ok else 1
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
