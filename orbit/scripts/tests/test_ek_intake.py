"""Taking hand-made Apple events into the ledgers by their uid.

Everything runs against an in-memory Apple (FakeApple): the listing
(ek_untracked), the put (ek_put.intake) and the push (ek_sync._run) all
read and write that one fake store, end to end. Nothing reaches EventKit.
"""

import datetime
import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ek_put  # noqa: E402
import ek_sync  # noqa: E402
import ek_untracked  # noqa: E402


def ts(iso):
    return datetime.datetime.fromisoformat(iso).timestamp()


class D:
    def __init__(self, t):
        self.t = t

    def timeIntervalSince1970(self):
        return self.t


class Cal:
    def __init__(self, title, kind=1):
        self._t, self._k = title, kind

    def title(self):
        return self._t

    def type(self):
        return self._k

    def allowsContentModifications(self):
        return self._k not in (3, 4)


class Alarm:
    def __init__(self, offset):
        self.o = offset

    def relativeOffset(self):
        return self.o

    def absoluteDate(self):
        return None


class Day:
    def __init__(self, day, week=0):
        self.d, self.w = day, week

    def dayOfTheWeek(self):
        return self.d

    def weekNumber(self):
        return self.w


class End:
    def __init__(self, until=None, count=0):
        self.u, self.c = until, count

    def endDate(self):
        return D(self.u) if self.u is not None else None

    def occurrenceCount(self):
        return self.c


class Rule:
    def __init__(self, freq, interval=1, days=(), until=None, count=0):
        self.f, self.i, self.days = freq, interval, list(days)
        self.end = End(until, count) if (until is not None or count) else None

    def frequency(self):
        return self.f

    def interval(self):
        return self.i

    def daysOfTheWeek(self):
        return self.days

    def daysOfTheMonth(self):
        return None

    def monthsOfTheYear(self):
        return None

    def weeksOfTheYear(self):
        return None

    def daysOfTheYear(self):
        return None

    def setPositions(self):
        return None

    def recurrenceEnd(self):
        return self.end


class Ev:
    """The EKEvent accessors the listing, the put and the push touch."""

    def __init__(self, uid, title, start, end, cal, notes=None, alarms=(),
                 location=None, all_day=False, rules=(), tz="America/Los_Angeles"):
        self.uid, self._title = uid, title
        self._start, self._end = D(ts(start)), D(ts(end))
        self._cal, self._notes = cal, notes
        self._alarms, self._loc = list(alarms), location
        self._all_day, self._rules, self._tz = all_day, list(rules), tz

    def calendarItemExternalIdentifier(self):
        return self.uid

    def eventIdentifier(self):
        return "store:" + self.uid

    def title(self):
        return self._title

    def setTitle_(self, t):
        self._title = t

    def notes(self):
        return self._notes

    def setNotes_(self, n):
        self._notes = n

    def startDate(self):
        return self._start

    def endDate(self):
        return self._end

    def setStartDate_(self, d):
        self._start = d

    def setEndDate_(self, d):
        self._end = d

    def isAllDay(self):
        return self._all_day

    def setAllDay_(self, v):
        self._all_day = v

    def calendar(self):
        return self._cal

    def setCalendar_(self, c):
        self._cal = c

    def timeZone(self):
        return types.SimpleNamespace(name=lambda: self._tz) if self._tz else None

    def alarms(self):
        return self._alarms

    def addAlarm_(self, a):
        self._alarms.append(a)

    def removeAlarm_(self, a):
        self._alarms.remove(a)

    def location(self):
        return self._loc

    def setLocation_(self, v):
        self._loc = v

    def structuredLocation(self):
        return None

    def URL(self):
        return None

    def organizer(self):
        return None

    def hasRecurrenceRules(self):
        return bool(self._rules)

    def recurrenceRules(self):
        return self._rules


class FakeApple:
    """One in-memory event store: calendars, events, saves."""
    EKEntityTypeEvent = 0

    class EKAlarm:
        @staticmethod
        def alarmWithRelativeOffset_(o):
            return Alarm(o)

    def __init__(self):
        self.cals = {n: Cal(n) for n in ("Personal", "Research", "Academic")}
        self.cals["Holidays"] = Cal("Holidays", 3)
        self.cals["Birthdays"] = Cal("Birthdays", 4)
        self.events, self.saved = [], []

    def add(self, *a, cal="Personal", **k):
        ev = Ev(*a, cal=self.cals[cal], **k)
        self.events.append(ev)
        return ev

    # EKEventStore
    def calendarsForEntityType_(self, kind):
        return list(self.cals.values())

    def predicateForEventsWithStartDate_endDate_calendars_(self, a, b, cals):
        return (a.timeIntervalSince1970(), b.timeIntervalSince1970(),
                {c.title() for c in cals})

    def eventsMatchingPredicate_(self, p):
        lo, hi, names = p
        return [e for e in self.events
                if e.calendar().title() in names
                and lo <= e.startDate().timeIntervalSince1970() < hi]

    def calendarItemsWithExternalIdentifier_(self, uid):
        return [e for e in self.events if e.uid == uid]

    def saveEvent_span_commit_error_(self, ev, span, commit, err):
        self.saved.append((ev.uid, span))
        if ev not in self.events:
            self.events.append(ev)
        return True, None


@pytest.fixture
def apple(monkeypatch):
    a = FakeApple()
    monkeypatch.setattr(ek_sync, "_ek", lambda entity=None: (a, FakeApple, None))

    def no_build(*x, **k):
        raise AssertionError("the push tried to create a new Apple event")
    monkeypatch.setattr(ek_sync, "_build_event", no_build)
    # the question goes to the fake Apple in-process, as the job would answer
    monkeypatch.setattr(ek_untracked, "ask",
                        lambda req, timeout=None: ek_untracked.answer(req, a, FakeApple))
    return a


@pytest.fixture
def docs(tmp_path, monkeypatch):
    for h in ("20_Areas/Example_Area", "20_Areas/Other_Area"):
        (tmp_path / h).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ek_put, "ROOT", str(tmp_path))
    monkeypatch.setattr(ek_put, "PUT_LOG", str(tmp_path / "nolog/ek-put.log"))
    monkeypatch.setattr(ek_sync, "SCAN_GLOBS", tuple(
        str(tmp_path / root / "*/admin" / name)
        for root in ("10_Projects", "20_Areas", "99_Archives")
        for name in ("reminder.html", "calendar.html")))
    monkeypatch.setattr(ek_sync, "LOCK_PATH", str(tmp_path / "lock/push.lock"))
    monkeypatch.setattr(ek_sync, "RUN_LOCK_PATH", str(tmp_path / "lock/run.lock"))
    monkeypatch.setenv("EK_PUT_FORCE", "1")
    monkeypatch.setenv("EK_SYNC_FORCE", "1")
    # the push: the real loop, minus the reminder halves and the orphan scan
    lines = []
    monkeypatch.setattr(ek_sync, "emit", lines.append)
    for name, ret in (("sync_reminders", None), ("orphan_report", 0),
                      ("complete_pass", None), ("reverse_pass", set())):
        monkeypatch.setattr(ek_sync, name, lambda items, _r=ret, **k: _r)

    def push(ids, timeout=None):
        start = len(lines)
        ek_sync._run("push", ek_sync.discover())
        return ek_put._collect(lines[start:], ids)
    monkeypatch.setattr(ek_put, "sync_and_wait", push)
    monkeypatch.setattr(ek_put, "_push_lines", lines, raising=False)
    return tmp_path


LEDGER = "20_Areas/Example_Area/admin/calendar.html"


def div(i, uid, title="Dentist", start=None, end=None, body="", extra=""):
    times = ""
    if start:
        times += ' data-start="%s"' % start
    if end:
        times += ' data-end="%s"' % end
    return ('<div class="ek-event" id="%s" data-uid="%s"%s%s>\n  %s\n%s</div>'
            % (i, uid, times, extra, title, ("  <p>%s</p>\n" % body) if body else ""))


def put(text, ledger=LEDGER):
    return ek_put.main(["put", ledger], stdin=text)


def attrs_of(docs, i, ledger=LEDGER):
    items = ek_sync.extract(str(docs / ledger))
    return next(it["attrs"] for it in items if it["attrs"]["id"] == i)


def verdicts(capsys):
    out = [json.loads(l) for l in capsys.readouterr().out.splitlines()
           if l.startswith("{")]
    return [l for l in out if l.get("sync") == "verdict"], out


def dentist(apple, **k):
    return apple.add("H-DENT", "牙医 Dr. Gray", "2025-03-04T10:00:00-08:00",
                     "2025-03-04T11:00:00-08:00",
                     notes=k.pop("notes", "bring the insurance card"),
                     alarms=[Alarm(-3600)], location="Clinic\n1 Main St", **k)


# --------------------------------------------------------------------------
# the listing
# --------------------------------------------------------------------------

def test_the_listing_gives_hand_made_events_once_each(apple):
    dentist(apple)
    apple.add("T1", "Made by the loop", "2025-04-01T09:00:00-07:00",
              "2025-04-01T10:00:00-07:00", notes="ek:x-1\nsome/path#x-1")
    apple.add("S1", "Holiday", "2025-05-01T00:00:00-07:00",
              "2025-05-01T23:59:59-07:00", cal="Holidays", all_day=True)
    apple.add("B1", "Birthday", "2025-06-01T00:00:00-07:00",
              "2025-06-01T23:59:59-07:00", cal="Birthdays", all_day=True)
    weekly = Rule(1, days=[Day(2)], until=ts("2025-12-31T00:00:00+00:00"))
    for d in ("2025-09-01", "2025-09-08", "2025-09-15"):
        apple.add("R1", "Weekly lab meeting", d + "T12:00:00-07:00",
                  d + "T13:00:00-07:00", cal="Research", rules=[weekly])
    apple.add("D1", "Trip", "2025-07-04T00:00:00-07:00",
              "2025-07-06T23:59:59-07:00", all_day=True)

    reply = ek_untracked.answer({"kind": "list", "lo": ts("2024-12-01T00:00:00+00:00"),
                                 "hi": ts("2026-12-01T00:00:00+00:00")},
                                apple, FakeApple)
    recs = {r["uid"]: r for r in reply["events"]}

    assert set(recs) == {"H-DENT", "R1", "D1"}
    assert reply["skipped_calendars"] == {"Holidays": "subscription",
                                          "Birthdays": "birthday"}
    h = recs["H-DENT"]
    assert (h["start"], h["end"]) == ("2025-03-04T10:00:00-08:00",
                                      "2025-03-04T11:00:00-08:00")
    assert h["title"] == "牙医 Dr. Gray" and h["notes"] == "bring the insurance card"
    assert h["location"] == {"text": "Clinic\n1 Main St", "title": "Clinic",
                             "address": "1 Main St"}
    assert h["alarms"] == [{"relativeOffset": -3600}] and h["recurrence"] is None
    r = recs["R1"]
    assert r["occurrences"] == 3 and r["start"].startswith("2025-09-01")
    assert r["recurrence"] == ["FREQ=WEEKLY;BYDAY=MO;UNTIL=20251231T000000Z"]
    assert ek_sync.parse_rrule(r["recurrence"][0])["freq"] == 1
    d = recs["D1"]
    assert d["all_day"] and (d["start"], d["end"]) == ("2025-07-04", "2025-07-06")


def test_rrule_text_round_trips_through_parse_rrule():
    rule = Rule(2, interval=2, days=[Day(6, -1)], count=5)
    text = ek_untracked.rrule_text(rule)
    assert text == "FREQ=MONTHLY;INTERVAL=2;BYDAY=-1FR;COUNT=5"
    p = ek_sync.parse_rrule(text)
    assert (p["freq"], p["interval"], p["byday"], p["count"]) == (2, 2, [(-1, 6)], 5)


def test_the_listing_leaves_out_events_a_ledger_already_holds(docs, apple):
    dentist(apple)
    apple.add("H-2", "Haircut", "2025-05-02T10:00:00-07:00",
              "2025-05-02T10:30:00-07:00")
    assert put(div("ex-dentist-20250304", "H-DENT")) == 0

    recs, _ = ek_untracked.untracked(datetime.date(2024, 12, 1),
                                     datetime.date(2026, 12, 1))

    assert [r["uid"] for r in recs] == ["H-2"]


# --------------------------------------------------------------------------
# intake end to end: put by uid, then the real push against the fake store
# --------------------------------------------------------------------------

def test_intake_binds_the_event_and_creates_nothing(docs, apple, capsys):
    ev = dentist(apple)
    before = len(apple.events)

    rc = put(div("ex-dentist-20250304", "H-DENT", title="Dentist check-up",
                 body="Cleaning; next visit in six months."))

    assert rc == 0
    assert len(apple.events) == before                  # nothing new in Apple
    assert apple.saved == [("H-DENT", ek_sync._EK_SPAN_THIS)]   # one save
    # the token on top, the user's own text kept, the ledger's block below
    notes = ev.notes()
    assert notes.startswith("ek:ex-dentist-20250304\n")
    assert "bring the insurance card" in notes
    assert "Cleaning; next visit in six months." in notes
    # the user's title, time, alarms and place are untouched
    assert ev.title() == "牙医 Dr. Gray"
    assert ev.startDate().timeIntervalSince1970() == ts("2025-03-04T10:00:00-08:00")
    assert [a.relativeOffset() for a in ev.alarms()] == [-3600]
    assert ev.location() == "Clinic\n1 Main St"
    a = attrs_of(docs, "ex-dentist-20250304")
    assert a["data-uid"] == "H-DENT" and a["data-adopted"]
    # time and calendar came from Apple
    assert a["data-start"] == "2025-03-04T10:00:00-08:00"
    assert a["data-calendar"] == "Personal"
    v, _ = verdicts(capsys)
    assert len(v) == 1 and v[0]["ok"] is True
    acts = {x["action"]: x for x in v[0]["actions"]}
    assert acts["adopt"]["ok"] is True and acts["adopt"]["uid"] == "H-DENT"
    # alarms and place were copied from Apple: the entry mirrors the event,
    # so push has nothing to leave alone
    assert json.loads(a["data-alarms"]) == [{"relativeOffset": -3600}]
    assert json.loads(a["data-structuredlocation"]) == {
        "title": "Clinic", "address": "1 Main St"}
    assert "push-skip-adopted" not in acts
    assert "create" not in acts


def test_a_later_push_keeps_the_users_title_even_with_empty_notes(docs, apple):
    """An adopted event whose user wrote no notes holds nothing but the loop's
    header afterwards: without data-adopted, the next push would take it
    for a loop-made event and put the ledger's title over the user's."""
    ev = dentist(apple, notes=None)
    assert put(div("ex-dentist-20250304", "H-DENT", title="Dentist")) == 0
    assert ev.notes().startswith("ek:ex-dentist-20250304")

    apple.saved.clear()
    ek_sync._run("push", ek_sync.discover())          # nothing pending
    os.remove(ek_sync.PENDING_PATH)                   # and the old all-win rule
    ek_sync._run("push", ek_sync.discover())

    assert ev.title() == "牙医 Dr. Gray"
    assert [a.relativeOffset() for a in ev.alarms()] == [-3600]
    assert apple.saved == []


def test_intake_of_an_all_day_event_takes_its_days(docs, apple):
    trip = apple.add("D1", "Trip", "2025-07-04T00:00:00-07:00",
                     "2025-07-06T23:59:59-07:00", all_day=True)
    assert put(div("ex-trip-20250704", "D1", title="Trip to the coast",
                   start="2025-07-04")) == 0
    a = attrs_of(docs, "ex-trip-20250704")
    assert (a["data-start"], a["data-end"]) == ("2025-07-04", "2025-07-06")
    assert trip.notes().startswith("ek:ex-trip-20250704") and trip.alarms() == []


# --------------------------------------------------------------------------
# refusals: nothing is written, nothing in Apple changes
# --------------------------------------------------------------------------

def _refused(docs, apple, text, capsys, ledger=LEDGER):
    path = docs / ledger
    before = path.read_text(encoding="utf-8") if path.exists() else None
    notes = [(e.uid, e.notes()) for e in apple.events]
    rc = put(text, ledger)
    after = path.read_text(encoding="utf-8") if path.exists() else None
    assert rc == 1 and after == before
    assert [(e.uid, e.notes()) for e in apple.events] == notes
    out = [json.loads(l) for l in capsys.readouterr().out.splitlines()
           if l.startswith("{")]
    return next(l["err"] for l in out if l.get("ok") is False)


def test_a_uid_held_by_another_div_is_refused(docs, apple, capsys):
    dentist(apple)
    assert put(div("ex-dentist-20250304", "H-DENT")) == 0
    capsys.readouterr()
    err = _refused(docs, apple, div("other-dentist-20250304", "H-DENT"),
                   capsys, "20_Areas/Other_Area/admin/calendar.html")
    assert "already held by ex-dentist-20250304" in err


def test_a_uid_apple_does_not_have_is_refused(docs, apple, capsys):
    err = _refused(docs, apple, div("ex-ghost-20250101", "NOPE"), capsys)
    assert "no Apple event has uid NOPE" in err


def test_a_recurring_series_is_refused(docs, apple, capsys):
    apple.add("R1", "Weekly lab meeting", "2025-09-01T12:00:00-07:00",
              "2025-09-01T13:00:00-07:00", cal="Research", rules=[Rule(1)])
    err = _refused(docs, apple, div("ex-lab-20250901", "R1"), capsys)
    assert "recurring series" in err


def test_an_event_the_loop_already_owns_is_refused(docs, apple, capsys):
    apple.add("T1", "Made by the loop", "2025-04-01T09:00:00-07:00",
              "2025-04-01T10:00:00-07:00", notes="ek:x-1\nsome/path#x-1")
    err = _refused(docs, apple, div("ex-again-20250401", "T1"), capsys)
    assert "already carries ek:x-1" in err


def test_a_uid_naming_several_items_is_refused(docs, apple, capsys):
    dentist(apple)
    dentist(apple, cal="Research")
    err = _refused(docs, apple, div("ex-dentist-20250304", "H-DENT"), capsys)
    assert "names 2 Apple items" in err


def test_one_uid_on_two_divs_is_refused(docs, apple, capsys):
    dentist(apple)
    err = _refused(docs, apple, div("ex-a-20250304", "H-DENT") + "\n"
                   + div("ex-b-20250304", "H-DENT"), capsys)
    assert "given to two divs" in err


def test_an_existing_entry_is_never_rebound(docs, apple, capsys):
    dentist(apple)
    apple.add("H-2", "Haircut", "2025-05-02T10:00:00-07:00",
              "2025-05-02T10:30:00-07:00")
    assert put(div("ex-dentist-20250304", "H-DENT")) == 0
    capsys.readouterr()
    err = _refused(docs, apple, div("ex-dentist-20250304", "H-2"), capsys)
    assert "never bound to another event" in err


def test_a_reminder_cannot_be_taken_in_by_uid(docs, apple, capsys):
    text = ('<div class="ek-reminder" id="ex-r-20250101" data-uid="X"\n'
            '     data-due=\'{"year":2026,"month":1,"day":1}\'>\n  Do it\n</div>')
    err = _refused(docs, apple, text, capsys,
                   "20_Areas/Example_Area/admin/reminder.html")
    assert "calendar events only" in err


def test_when_apple_cannot_be_asked_nothing_is_written(docs, apple, capsys,
                                                       monkeypatch):
    dentist(apple)

    def down(req, timeout=None):
        raise ek_untracked.Unanswered("no answer from the job within 300s")
    monkeypatch.setattr(ek_untracked, "ask", down)
    err = _refused(docs, apple, div("ex-dentist-20250304", "H-DENT"), capsys)
    assert "cannot check the uid" in err


# --------------------------------------------------------------------------
# the loop's own guards (a div that reached the ledger some other way)
# --------------------------------------------------------------------------

def _ledger_with(docs, text):
    p = docs / LEDGER
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("<body>\n%s\n</body>\n" % text, encoding="utf-8")
    return p


def test_the_loop_never_adopts_one_occurrence_of_a_series(docs, apple):
    ev = apple.add("R1", "Weekly", "2025-09-01T12:00:00-07:00",
                   "2025-09-01T13:00:00-07:00", rules=[Rule(1)])
    _ledger_with(docs, div("ex-lab-20250901", "R1",
                           start="2025-09-01T12:00:00-07:00",
                           end="2025-09-01T13:00:00-07:00"))
    ek_sync._run("push", ek_sync.discover())
    lines = ek_put._push_lines
    assert any(l.get("action") == "intake-refused-recurring" for l in lines)
    assert ev.notes() is None and apple.saved == []


def test_the_loop_never_binds_an_event_another_entry_owns(docs, apple):
    ev = apple.add("T1", "Owned", "2025-04-01T09:00:00-07:00",
                   "2025-04-01T10:00:00-07:00", notes="ek:x-1\nsome/path#x-1")
    _ledger_with(docs, div("ex-thief-20250401", "T1",
                           start="2025-04-01T09:00:00-07:00",
                           end="2025-04-01T10:00:00-07:00"))
    ek_sync._run("push", ek_sync.discover())
    assert any(l.get("action") == "intake-conflict" for l in ek_put._push_lines)
    assert ev.notes() == "ek:x-1\nsome/path#x-1" and apple.saved == []


def test_a_bound_uid_gone_from_apple_is_never_recreated(docs, apple):
    _ledger_with(docs, div("ex-gone-20250401", "GONE",
                           start="2025-04-01T09:00:00-07:00",
                           end="2025-04-01T10:00:00-07:00"))
    ek_sync._run("push", ek_sync.discover())          # _build_event would raise
    assert any(l.get("action") == "reverse-missing" for l in ek_put._push_lines)
    assert apple.events == []


# --------------------------------------------------------------------------
# the route: a push job that finds a question answers it and pushes nothing
# --------------------------------------------------------------------------

def test_a_push_run_with_a_waiting_question_only_answers_it(tmp_path, monkeypatch,
                                                            apple):
    monkeypatch.setattr(ek_untracked, "REQ_DIR", str(tmp_path / "req"))
    os.makedirs(tmp_path / "req")
    ek_untracked._write_json(str(tmp_path / "req/r1.req.json"), {
        "kind": "lookup", "uids": ["H-DENT"], "asked": __import__("time").time()})
    dentist(apple)
    lines = []
    monkeypatch.setattr(ek_sync, "emit", lines.append)
    monkeypatch.setenv("EK_SYNC_FORCE", "1")
    monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--push"])
    monkeypatch.setattr(ek_sync, "_run", lambda *a: pytest.fail("pushed"))

    ek_sync.main()

    reply = json.load(open(tmp_path / "req/r1.out.json"))
    assert reply["lookup"]["H-DENT"]["found"] == 1
    assert lines[-1] == {"run": "ok", "mode": "list", "served": 1}
    assert ek_untracked.waiting() == []


def test_a_writer_whose_kick_a_listing_swallowed_kicks_again(tmp_path, monkeypatch):
    log = tmp_path / "ek-sync.log"
    log.write_text("")
    monkeypatch.setattr(ek_sync, "LOG_PATH", str(log))
    monkeypatch.setattr(ek_put, "PUSH_JOB", "gui/0/test.push")
    kicks = []

    def kick():
        kicks.append(1)
        now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        with open(log, "a") as f:
            if len(kicks) == 1:          # the job was busy answering a listing
                f.write(json.dumps({"ts": now, "run": "ok", "mode": "list"}) + "\n")
            else:
                f.write(json.dumps({"ts": now, "run": "start", "mode": "push"}) + "\n")
                f.write(json.dumps({"ts": now, "id": "a", "action": "skip-exists",
                                    "ok": True}) + "\n")
                f.write(json.dumps({"ts": now, "run": "ok", "mode": "push"}) + "\n")
    monkeypatch.setattr(ek_put, "kickstart", kick)
    monkeypatch.setattr(ek_put, "emit", lambda obj: None)

    summary, per_id = ek_put.job_sync_and_wait({"a"}, timeout=10)

    assert len(kicks) == 2 and summary["mode"] == "push"
    assert per_id["a"][0]["action"] == "skip-exists"


def test_event_geo_reads_a_coordinate_pyobjc_hands_back_as_a_tuple():
    """Seen for real 2026-12-16: without CoreLocation imported, coordinate()
    is a plain tuple and .latitude raised, failing the whole listing."""
    loc = types.SimpleNamespace(coordinate=lambda: (34.05, -118.25))
    ev = types.SimpleNamespace(structuredLocation=lambda: types.SimpleNamespace(
        geoLocation=lambda: loc))
    assert ek_sync._event_geo(ev) == (34.05, -118.25)


def _invited(ev):
    ev.organizer = lambda: type("O", (), {"isCurrentUser": lambda s: False})()
    return ev


def test_an_invitation_is_refused_the_organiser_takes_it_in(docs, apple,
                                                            capsys):
    """An attendee's change to an invitation's notes does not stick on the
    server: the token would vanish, and the organiser's side would take the
    same event in again."""
    _invited(dentist(apple))
    err = _refused(docs, apple, div("ex-dentist-20250304", "H-DENT"), capsys)
    assert "invitation" in err and "organiser" in err


def test_an_adopted_event_whose_token_did_not_stick_is_named(docs, apple,
                                                             capsys):
    ev = dentist(apple)
    assert put(div("ex-dentist-20250304", "H-DENT")) == 0
    ev.setNotes_("bring the insurance card")      # the server dropped it
    capsys.readouterr()

    assert ek_put.main(["sync", "ex-dentist-20250304"]) == 0

    out = [json.loads(l) for l in capsys.readouterr().out.splitlines()
           if l.startswith("{")]
    v = [l for l in out if l.get("sync") == "verdict"][0]
    acts = [a["action"] for a in v["actions"]]
    assert "token-missing" in acts and "adopt" in acts
    lines = ek_put._push_lines
    assert any(l.get("action") == "token-missing" for l in lines)


def test_a_kick_lost_while_the_job_was_still_running_is_repeated(tmp_path,
                                                                 monkeypatch):
    """Seen 2026-12-17: a listing run logged its end, our
    kick arrived before its process exited, launchd ignored it, and nothing
    kicked again: the writer timed out. Until a push run starts after the
    write, the writer kicks again every few seconds."""
    log = tmp_path / "ek-sync.log"
    log.write_text("")
    monkeypatch.setattr(ek_sync, "LOG_PATH", str(log))
    monkeypatch.setattr(ek_put, "PUSH_JOB", "gui/0/test.push")
    monkeypatch.setattr(ek_put, "REKICK_SECONDS", 1)
    kicks = []

    def kick():
        kicks.append(1)
        now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        with open(log, "a") as f:
            if len(kicks) == 1:          # busy answering a listing
                f.write(json.dumps({"ts": now, "run": "ok", "mode": "list"}) + "\n")
            elif len(kicks) == 2:
                pass                     # still running: launchd ignored it
            else:
                f.write(json.dumps({"ts": now, "run": "start", "mode": "push"}) + "\n")
                f.write(json.dumps({"ts": now, "id": "a", "action": "skip-exists",
                                    "ok": True}) + "\n")
                f.write(json.dumps({"ts": now, "run": "ok", "mode": "push"}) + "\n")
    monkeypatch.setattr(ek_put, "kickstart", kick)
    monkeypatch.setattr(ek_put, "emit", lambda obj: None)

    summary, per_id = ek_put.job_sync_and_wait({"a"}, timeout=15)

    assert summary is not None and summary["mode"] == "push"
    assert len(kicks) >= 3
    assert per_id["a"][0]["action"] == "skip-exists"
