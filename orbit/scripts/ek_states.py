#!/usr/bin/env python3
"""ek_states: the state of a reminder, and giving states to old reminders.

A reminder says with data-state where it stands (references/reminder-states.md).
The state decides its Reminders list and whether it may carry a date and an
alarm. This module holds those rules for the writer and the loop, and two
commands for reminders written before states:

  ek_states.py plan [--all]      read-only. One JSON line per open reminder
                                 without a state: where it is now and a first
                                 guess at its state. Writes nothing.
  ek_states.py apply <plan file> [--dry-run]
                                 give each row its `state` through ek_put
                                 (`set ... --no-sync`, then one push).
                                 --dry-run prints every `set` and writes
                                 nothing.

The guess is mechanical (a date, a time, the first words of the title). The
state is a judgement: read each row against the ledger and the placing
questions, fix `state`, and only then apply.

Exit: 0 ok · 1 a row was refused or a write failed · 2 usage.
"""

import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orbit_config  # noqa: E402

STATES = orbit_config.REMINDER_STATES
ATTR = "data-state"

# state: (date, alarm). date: "needs" one, "may" have one, or has "no" date.
RULES = {
    "deadline": ("needs", True),     # the world set the last day
    "scheduled": ("needs", True),    # cannot start before, or the owner chose the day
    "next": ("no", False),           # decided, doable now, no real day
    "waiting": ("may", False),       # someone else's move; a date is when to ask again
    "someday": ("no", False),        # not committed yet
}


def state_of(attrs):
    return (attrs.get(ATTR) or "").strip().lower()


def _json(attrs, name):
    """The attribute's JSON value; None when absent, null or unreadable (the
    writer reports unreadable JSON by itself)."""
    try:
        return json.loads(attrs.get(name) or "null")
    except ValueError:
        return None


def errors(attrs):
    """Reasons a reminder's state, date and alarm do not go together; [] when
    they do, and for a reminder that says no state."""
    st = state_of(attrs)
    if not st:
        return []
    if st not in STATES:
        return ["%s %r: one of %s" % (ATTR, st, ", ".join(STATES))]
    date, alarm = RULES[st]
    due, alarms = _json(attrs, "data-due"), _json(attrs, "data-alarms")
    errs = []
    if date == "needs" and not due:
        errs.append("%s=%s needs data-due: the day that binds it (no real "
                    "day: next)" % (ATTR, st))
    if date == "no" and due:
        errs.append("%s=%s carries no date: data-due=null (a day set from "
                    "outside: deadline; a day of your own: scheduled)"
                    % (ATTR, st))
    if not alarm and alarms:
        errs.append("%s=%s rings no alarm: data-alarms='[]'" % (ATTR, st))
    return errs


def state_for_date(state, dated):
    """The state a reminder has once the Reminders app gave it a date
    (`dated`) or took its date off: a day of the owner's own makes a
    reminder without one scheduled, and one that needs a day and lost it is
    next. Any other state stays."""
    if state not in RULES:
        return state
    date = RULES[state][0]
    if dated and date == "no":
        return "scheduled"
    if not dated and date == "needs":
        return "next"
    return state


def list_for(cfg, attrs):
    """The Reminders list the ledger names for this reminder: data-list
    first (a list other people see holds every state), then its state's
    list. '' when the ledger names none."""
    named = (attrs.get("data-list") or "").strip()
    return named or cfg.reminder_states.get(state_of(attrs), "")


# --------------------------------------------------------------------------
# reminders written before states
# --------------------------------------------------------------------------

WAITING_RE = re.compile(
    r"^(check (whether|if|that|on)\b|follow up\b|wait for\b|chase\b|"
    r"confirm (whether|that)\b|see (whether|if)\b)", re.I)


def guess(title, due):
    """(state, why, sure) from what can be read off the entry. `due` is
    data-due as a dict, or None."""
    if WAITING_RE.match(title.strip()):
        return ("waiting", "the title reads as someone else's move", False)
    if not due:
        return ("next", "no date", True)
    clock = (due.get("hour"), due.get("minute", 0) if "hour" in due else None)
    if clock in ((23, 59), (None, None)):
        return ("deadline", "due at the end of a day", False)
    if clock == (9, 0):
        return ("next", "09:00 is what an ask with no date used to get; "
                        "a day someone really chose is scheduled", False)
    return ("scheduled", "a time of day", False)


def _due_text(due):
    if not due:
        return None
    text = "%04d-%02d-%02d" % (due["year"], due["month"], due["day"])
    if "hour" in due:
        text += " %02d:%02d" % (due["hour"], due.get("minute", 0))
    return text


def open_reminders():
    """Every open reminder of every home this machine sees: id, home, title,
    body and attributes. Parsing only, as ek_list does."""
    import ek_shared
    import ek_sync
    root = ek_sync.CFG.root
    paths = list(ek_sync.discover())
    try:
        paths += [p for p in ek_shared.shared_ledgers(ek_sync.CFG)
                  if os.path.abspath(p) not in paths]
    except OSError as e:
        print(json.dumps({"unreadable": "shared homes", "err": str(e)}),
              file=sys.stderr)
    out = []
    for path in paths:
        if not path.endswith("reminder.html"):
            continue
        try:
            items = ek_sync.extract(path)
        except (OSError, SystemExit) as e:
            print(json.dumps({"unreadable": path, "err": str(e)}),
                  file=sys.stderr)
            continue
        for it in items:
            a = it["attrs"]
            if it["kind"] != "ek-reminder" or a.get("data-completed") \
                    or a.get("data-deleted"):
                continue
            out.append({
                "id": a["id"], "title": it["title"], "body": it["body"],
                "attrs": a, "home": os.path.relpath(
                    os.path.dirname(os.path.dirname(path)), root)})
    return sorted(out, key=lambda r: (r["home"], r["id"]))


def plan(cfg, rows, everything=False):
    """The plan rows for `rows` (open_reminders): one per reminder without a
    state, or per reminder with --all."""
    out = []
    for r in rows:
        a = r["attrs"]
        have = state_of(a)
        if have and not everything:
            continue
        due = _json(a, "data-due")
        due = due if isinstance(due, dict) and {"year", "month", "day"} <= set(due) \
            else None
        state, why, sure = (have, "already set", True) if have \
            else guess(r["title"], due)
        target = dict(a, **{ATTR: state})
        out.append({
            "id": r["id"], "home": r["home"], "title": r["title"],
            "due": _due_text(due), "alarm": bool(_json(a, "data-alarms")),
            "list_now": (a.get("data-list") or "").strip() or cfg.reminder_list,
            "state": state, "why": why, "sure": sure,
            "list_then": list_for(cfg, target) or cfg.reminder_list,
            "body": re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", r["body"])).strip()[:240],
        })
    return out


def set_args(row, attrs):
    """The `set` arguments that give the reminder `attrs` the row's state, so
    that state, date and alarm go together. Raises ValueError with the
    reason when the row cannot be applied as it stands."""
    st = (row.get("state") or "").strip().lower()
    if st not in STATES:
        raise ValueError("state %r: one of %s" % (row.get("state"), ", ".join(STATES)))
    date, alarm = RULES[st]
    due, alarms = _json(attrs, "data-due"), _json(attrs, "data-alarms")
    args = ["%s=%s" % (ATTR, st)]
    if date == "needs" and not due:
        raise ValueError("%s needs a date and the reminder has none: set "
                         "data-due and its alarm first" % st)
    # a waiting reminder keeps its date as the day to ask again, unless the
    # row says "due": null
    drop = date == "no" or (date == "may" and "due" in row and row["due"] is None)
    # a state without a date says so: null, which also lets a date given
    # later in the Reminders app be read back
    if (drop and due) or (date == "no" and "data-due" not in attrs):
        args.append("data-due=null")
    if not alarm and alarms:
        args.append("data-alarms=[]")
    return args


def _read_plan(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            row = json.loads(line)
            if isinstance(row, dict) and row.get("id"):
                rows.append(row)
            elif not (isinstance(row, dict) and "plan" in row):
                raise ValueError("line %d: not a plan row" % n)
    return rows


def apply(cfg, rows, reminders, dry_run, run=None):
    """Apply plan rows. `reminders` is {id: open reminder}; `run(argv)`
    runs one ek_put command and returns its exit code. Returns the exit
    code."""
    if not cfg.reminder_states:
        print(json.dumps({"apply": "refused", "ok": False, "err":
                          "reminder_states is empty in orbit.yaml: name the "
                          "list of each state first"}))
        return 1
    todo, bad = [], 0
    for row in rows:
        rid, rem = row["id"], reminders.get(row["id"])
        try:
            if rem is None:
                raise ValueError("no open reminder with this id")
            args = set_args(row, rem["attrs"])
            have = state_of(rem["attrs"])
            if have == row["state"].strip().lower():
                print(json.dumps({"apply": "already", "id": rid, "state": have}))
                continue
        except ValueError as e:
            bad += 1
            print(json.dumps({"apply": "refused", "id": rid, "ok": False,
                              "err": str(e)}, ensure_ascii=False))
            continue
        target = dict(rem["attrs"], **{ATTR: row["state"].strip().lower()})
        had = _json(rem["attrs"], "data-due")
        print(json.dumps({
            "apply": "would-set" if dry_run else "set", "id": rid,
            "title": rem["title"], "set": args,
            "list": list_for(cfg, target) or cfg.reminder_list,
            "date": "dropped" if had and "data-due=null" in args else
                    _due_text(had),
            "alarm": "dropped" if "data-alarms=[]" in args else
                     bool(_json(rem["attrs"], "data-alarms"))},
            ensure_ascii=False))
        todo.append((rid, args))
    if dry_run:
        print(json.dumps({"apply": "dry-run", "would_set": len(todo),
                          "refused": bad, "written": 0}))
        return 1 if bad else 0
    done = []
    for rid, args in todo:
        if run(["set", rid] + args + ["--no-sync"]) == 0:
            done.append(rid)
        else:
            bad += 1
            print(json.dumps({"apply": "failed", "id": rid, "ok": False}))
    rc = run(["sync"] + done) if done else 0
    print(json.dumps({"apply": "end", "set": len(done), "refused_or_failed": bad,
                      "push": "ok" if rc == 0 else "exit %d" % rc}))
    return 1 if bad or rc else 0


def _ek_put():
    """Runs this checkout's ek_put.py: it knows by itself whether this
    machine writes ledgers or queues the write for the sync host."""
    base = [sys.executable, os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "ek_put.py")]

    def run(argv):
        return subprocess.call(base + argv)
    return run


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    flags = {a for a in argv if a.startswith("--")}
    if flags - {"--all", "--dry-run"} or not args:
        print(__doc__, file=sys.stderr)
        return 2
    import ek_sync
    cfg = ek_sync.CFG
    if args[0] == "plan" and len(args) == 1:
        rows = plan(cfg, open_reminders(), "--all" in flags)
        for row in rows:
            print(json.dumps(row, ensure_ascii=False))
        count = {}
        for row in rows:
            count[row["state"]] = count.get(row["state"], 0) + 1
        print(json.dumps({"plan": "end", "rows": len(rows), "by_state": count,
                          "unsure": sum(1 for r in rows if not r["sure"]),
                          "lists": cfg.reminder_states or None}))
        return 0
    if args[0] == "apply" and len(args) == 2:
        try:
            rows = _read_plan(args[1])
        except (OSError, ValueError) as e:
            print(json.dumps({"apply": "refused", "ok": False, "err": str(e)}))
            return 1
        reminders = {r["id"]: r for r in open_reminders()}
        return apply(cfg, rows, reminders, "--dry-run" in flags, _ek_put())
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
