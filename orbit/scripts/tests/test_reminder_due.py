"""A due date changed in the Reminders app is read into the ledger.

Reminders owns an existing reminder's due date the way Calendar owns an
event's time: the reverse half writes a changed date into the div (data-due
and the one alarm that goes with it), and a push does the same for every
reminder not written through ek_put since the last push, instead of setting
the ledger's older date again. An id ek_put wrote keeps the ledger's date
until its push. Titles, unticks and deletions are not read back.

Apple is an in-memory fake; nothing here reaches EventKit.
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
from test_ek_sync import FakeAlarm, FakeCal, FakeTZ  # noqa: E402

UNSET = 2 ** 63 - 1                     # NSDateComponentUndefined
ZONE = "America/Los_Angeles"

LEDGER_DUE = '{"year":2026,"month":12,"day":29,"hour":17,"minute":0}'
LEDGER_ALARM = '[{"absoluteDate":"2026-12-29T17:00:00-08:00"}]'
REM = ('<div class="ek-reminder" id="{id}" data-uid="UID-{id}"\n'
       "     data-due='{due}'\n"
       "     data-alarms='{alarms}'\n"
       '     data-completed="">\n'
       '  {title}\n'
       '</div>')


def ts(iso):
    return datetime.datetime.fromisoformat(iso).timestamp()


class Components:
    """NSDateComponents: unset fields answer the largest integer."""

    def __init__(self, year=UNSET, month=UNSET, day=UNSET, hour=UNSET,
                 minute=UNSET, tz=None):
        self.v = {"year": year, "month": month, "day": day, "hour": hour,
                  "minute": minute}
        self.tz = FakeTZ(tz) if tz else None

    @classmethod
    def alloc(cls):
        return cls()

    def init(self):
        return self

    def year(self): return self.v["year"]            # noqa: E704
    def month(self): return self.v["month"]          # noqa: E704
    def day(self): return self.v["day"]              # noqa: E704
    def hour(self): return self.v["hour"]            # noqa: E704
    def minute(self): return self.v["minute"]        # noqa: E704
    def timeZone(self): return self.tz               # noqa: E704
    def setYear_(self, v): self.v["year"] = v        # noqa: E704
    def setMonth_(self, v): self.v["month"] = v      # noqa: E704
    def setDay_(self, v): self.v["day"] = v          # noqa: E704
    def setHour_(self, v): self.v["hour"] = v        # noqa: E704
    def setMinute_(self, v): self.v["minute"] = v    # noqa: E704

    def digits(self):
        return tuple(v for v in self.v.values() if v != UNSET)


def abs_alarm(iso):
    return FakeAlarm(absolute=types.SimpleNamespace(
        timeIntervalSince1970=lambda: ts(iso)))


class Reminder:
    def __init__(self, token, due=None, alarms=(), completed=False,
                 list_name="Orbit Test"):
        self._n = "ek:%s\nsrc#%s" % (token, token)
        self._ext = "UID-" + token
        self.due, self._alarms, self._done = due, list(alarms), completed
        self._cal = FakeCal(list_name)
        self.due_writes = 0

    def notes(self): return self._n                  # noqa: E704
    def setNotes_(self, n): self._n = n              # noqa: E704
    def setTitle_(self, t): pass                     # noqa: E704
    def setPriority_(self, p): pass                  # noqa: E704
    def calendar(self): return self._cal             # noqa: E704
    def setCalendar_(self, c): self._cal = c         # noqa: E704
    def alarms(self): return list(self._alarms)      # noqa: E704
    def addAlarm_(self, al): self._alarms.append(al)     # noqa: E704
    def removeAlarm_(self, al): self._alarms.remove(al)  # noqa: E704
    def isCompleted(self): return self._done         # noqa: E704
    def completionDate(self): return None            # noqa: E704
    def creationDate(self): return None              # noqa: E704
    def dueDateComponents(self): return self.due     # noqa: E704

    def setDueDateComponents_(self, c):
        self.due = c
        self.due_writes += 1

    def calendarItemExternalIdentifier(self):
        return self._ext

    def alarm_moments(self):
        return [round(al.absoluteDate().timeIntervalSince1970())
                for al in self._alarms]


class Store:
    def __init__(self, reminders):
        self.reminders = list(reminders)
        self.saved = []

    def calendarsForEntityType_(self, kind):
        return [FakeCal("Orbit Test")]

    def saveReminder_commit_error_(self, r, commit, err):
        self.saved.append(r)
        return True, None

    def calendarItemsWithExternalIdentifier_(self, uid):
        return [r for r in self.reminders
                if r.calendarItemExternalIdentifier() == uid]


KIT = types.SimpleNamespace(EKAlarm=types.SimpleNamespace(
    alarmWithAbsoluteDate_=lambda d: FakeAlarm(absolute=d),
    alarmWithRelativeOffset_=lambda o: FakeAlarm(offset=o)))


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A ledger with reminders a and b. In Apple, a is as the ledger says and
    b was moved in the Reminders app to the next day, 9:30."""
    led = tmp_path / "20_Areas/Example_Area/admin/reminder.html"
    led.parent.mkdir(parents=True)
    led.write_text("<body>\n" + "\n\n".join(
        REM.format(id=i, due=LEDGER_DUE, alarms=LEDGER_ALARM, title=t)
        for i, t in (("a", "Call the plumber"), ("b", "Send the form")))
        + "\n</body>\n", encoding="utf-8")
    a = Reminder("a", Components(2026, 12, 29, 17, 0, tz=ZONE),
                 [abs_alarm("2026-12-29T17:00:00-08:00")])
    b = Reminder("b", Components(2026, 12, 30, 9, 30, tz=ZONE),
                 [abs_alarm("2026-12-30T09:30:00-08:00")])
    store = Store([a, b])
    monkeypatch.setattr(ek_sync, "_ek", lambda entity="reminders": (store, KIT, None))
    monkeypatch.setattr(ek_sync, "ensure_list", lambda s, k: FakeCal("Orbit Test"))
    monkeypatch.setattr(ek_sync, "_fetch_all",
                        lambda s, spin, cals: list(store.reminders))
    monkeypatch.setattr(ek_sync, "local_tz_name", lambda: ZONE)
    monkeypatch.setitem(sys.modules, "Foundation", types.SimpleNamespace(
        NSDateComponents=Components,
        NSDate=types.SimpleNamespace(dateWithTimeIntervalSince1970_=lambda t:
                                     types.SimpleNamespace(
                                         timeIntervalSince1970=lambda: t))))
    # the run, minus the event halves and the orphan scan
    monkeypatch.setattr(ek_sync, "delete_pass", lambda items: set())
    monkeypatch.setattr(ek_sync, "reverse_events", lambda items, **kw: set())
    monkeypatch.setattr(ek_sync, "sync_events", lambda items, **kw: None)
    monkeypatch.setattr(ek_sync, "orphan_report", lambda claimed: 0)
    out = []
    monkeypatch.setattr(ek_sync, "emit", out.append)
    return {"led": led, "store": store, "a": a, "b": b, "emits": out}


def items(world):
    return ek_sync.extract(str(world["led"]))


def div(world, eid):
    return next(i for i in items(world) if i["attrs"]["id"] == eid)["attrs"]


def due(world, eid):
    return json.loads(div(world, eid)["data-due"])


def actions(world, eid):
    return [e["action"] for e in world["emits"] if e.get("id") == eid]


def confirmed(world):
    """A state file a previous good push has confirmed."""
    ek_sync.settle_pending({}, set(), set())
    world["emits"].clear()


def write_b(world, new_due, new_alarm):
    """What ek_put does: record the id, then write the ledger."""
    ek_sync.mark_pending(["b"])
    ek_sync.patch_source_div(str(world["led"]), "b",
                             {"data-due": new_due, "data-alarms": new_alarm})


B_MOVED = {"year": 2026, "month": 12, "day": 30, "hour": 9, "minute": 30}
B_MOVED_ALARM = [{"absoluteDate": "2026-12-30T09:30:00-08:00"}]


# --------------------------------------------------------------------------
# what Apple says, in data-due form
# --------------------------------------------------------------------------

@pytest.fixture
def la(monkeypatch):
    monkeypatch.setattr(ek_sync, "local_tz_name", lambda: ZONE)


def test_a_timed_due_date_reads_as_its_five_components(la):
    r = Reminder("x", Components(2026, 12, 30, 9, 30))
    assert ek_sync.reminder_actual(r) == B_MOVED


def test_a_day_only_due_date_has_no_hour(la):
    r = Reminder("x", Components(2026, 12, 30))
    assert ek_sync.reminder_actual(r) == {"year": 2026, "month": 12, "day": 30}


def test_no_due_date_reads_as_none(la):
    assert ek_sync.reminder_actual(Reminder("x")) is None
    assert ek_sync.reminder_actual(Reminder("x", Components())) is None


def test_a_due_date_kept_in_another_zone_is_converted_to_the_sync_host(la):
    """5 PM set in New York is 2 PM on a sync host in Los Angeles: data-due
    names no zone, so it has to be the host's wall clock."""
    r = Reminder("x", Components(2026, 12, 30, 17, 0, tz="America/New_York"))
    assert ek_sync.reminder_actual(r) == {
        "year": 2026, "month": 12, "day": 30, "hour": 14, "minute": 0}


# --------------------------------------------------------------------------
# what the div adopts
# --------------------------------------------------------------------------

def attrs(due=LEDGER_DUE, alarms=LEDGER_ALARM):
    a = {"id": "x"}
    if due is not None:
        a["data-due"] = due
    if alarms is not None:
        a["data-alarms"] = alarms
    return a


def new(changed, field):
    return json.loads(changed[field]["new"])


def test_the_same_moment_is_not_a_change(la):
    same = {"year": 2026, "month": 12, "day": 29, "hour": 17, "minute": 0}
    assert ek_sync.reminder_reverse_changes(attrs(), same) == {}
    # a div written without the minute means minute 0
    assert ek_sync.reminder_reverse_changes(
        attrs(due='{"year":2026,"month":12,"day":29,"hour":17}'), same) == {}


def test_a_new_time_moves_the_due_date_and_its_one_alarm(la):
    changed = ek_sync.reminder_reverse_changes(attrs(), B_MOVED)
    assert new(changed, "data-due") == B_MOVED
    assert new(changed, "data-alarms") == B_MOVED_ALARM
    assert changed["data-due"]["old"] == LEDGER_DUE


def test_the_alarm_carries_the_offset_of_its_own_date(la):
    summer = {"year": 2027, "month": 7, "day": 1, "hour": 8, "minute": 0}
    changed = ek_sync.reminder_reverse_changes(attrs(), summer)
    assert new(changed, "data-alarms") == [
        {"absoluteDate": "2027-07-01T08:00:00-07:00"}]


def test_a_due_date_made_day_only_leaves_no_alarm_at_the_old_moment(la):
    day = {"year": 2026, "month": 12, "day": 31}
    changed = ek_sync.reminder_reverse_changes(attrs(), day)
    assert new(changed, "data-due") == day
    assert new(changed, "data-alarms") == []


def test_a_due_date_removed_in_reminders_is_read_back_as_none(la):
    changed = ek_sync.reminder_reverse_changes(attrs(), None)
    assert changed["data-due"]["new"] == "null"
    assert new(changed, "data-alarms") == []


def test_a_due_date_given_to_a_null_reminder_comes_with_its_alarm(la):
    changed = ek_sync.reminder_reverse_changes(
        attrs(due="null", alarms="[]"), B_MOVED)
    assert new(changed, "data-due") == B_MOVED
    assert new(changed, "data-alarms") == B_MOVED_ALARM


def test_a_div_that_leaves_data_due_out_is_never_read_into(la):
    """Omission says nothing about the date: the push leaves the one in
    Reminders alone, and the reverse half writes none into the div."""
    assert ek_sync.reminder_reverse_changes(
        attrs(due=None, alarms=None), B_MOVED) == {}


def test_relative_alarms_move_by_themselves_and_stay_as_written(la):
    changed = ek_sync.reminder_reverse_changes(
        attrs(alarms='[{"relativeOffset":-900}]'), B_MOVED)
    assert set(changed) == {"data-due"}


def test_a_timed_reminder_kept_without_an_alarm_gets_none(la):
    changed = ek_sync.reminder_reverse_changes(attrs(alarms=None), B_MOVED)
    assert set(changed) == {"data-due"}


def test_two_alarms_become_the_one_at_the_due_moment(la):
    two = ('[{"absoluteDate":"2026-12-29T09:00:00-08:00"},'
           '{"absoluteDate":"2026-12-29T17:00:00-08:00"}]')
    changed = ek_sync.reminder_reverse_changes(attrs(alarms=two), B_MOVED)
    assert new(changed, "data-alarms") == B_MOVED_ALARM


# --------------------------------------------------------------------------
# the reverse half
# --------------------------------------------------------------------------

def test_a_due_date_changed_in_reminders_is_written_into_the_div(world):
    before_a = world["led"].read_text(encoding="utf-8").split("\n\n")[0]

    ek_sync._run("reverse", [str(world["led"])])

    assert due(world, "b") == B_MOVED
    assert json.loads(div(world, "b")["data-alarms"]) == B_MOVED_ALARM
    line = next(e for e in world["emits"] if e.get("action") == "reverse-update")
    assert line["kind"] == "reminder" and line["id"] == "b"
    assert line["source_updated"] is True and set(line["changed"]) == {
        "data-due", "data-alarms"}
    # the neighbour is untouched, byte for byte, and gets no line
    assert world["led"].read_text(encoding="utf-8").split("\n\n")[0] == before_a
    assert actions(world, "a") == []
    # the reverse half never writes Apple
    assert world["store"].saved == [] and world["b"].due_writes == 0


def test_the_div_read_back_still_passes_the_write_door(world):
    """A later `set` on this div validates the whole div: a value the
    reverse pass wrote must never make that refuse."""
    ek_sync._run("reverse", [str(world["led"])])
    b = next(i for i in ek_put.parse_divs(
        world["led"].read_text(encoding="utf-8")) if i["attrs"]["id"] == "b")
    assert ek_put.validate_item(b, "reminder") == []


def test_a_second_run_after_the_read_back_changes_nothing(world):
    ek_sync._run("reverse", [str(world["led"])])
    text = world["led"].read_text(encoding="utf-8")
    world["emits"].clear()

    ek_sync._run("reverse", [str(world["led"])])

    assert world["led"].read_text(encoding="utf-8") == text
    assert not [e for e in world["emits"] if e.get("kind") == "reminder"]


def test_an_id_written_through_ek_put_is_held_until_its_push(world):
    confirmed(world)
    write_b(world, '{"year":2027,"month":1,"day":5,"hour":10,"minute":0}',
            '[{"absoluteDate":"2027-01-05T10:00:00-08:00"}]')

    ek_sync._run("reverse", [str(world["led"])])

    assert due(world, "b")["month"] == 1                     # the write stands
    hold = next(e for e in world["emits"] if e.get("action") == "reverse-hold")
    assert hold["kind"] == "reminder" and hold["id"] == "b"
    assert hold["source_updated"] is False
    assert json.loads(hold["would_adopt"]["data-due"]["new"]) == B_MOVED


def test_a_tick_is_taken_and_the_due_date_of_a_ticked_reminder_is_not(world):
    world["b"]._done = True

    ek_sync._run("reverse", [str(world["led"])])

    assert div(world, "b")["data-completed"]
    assert due(world, "b")["day"] == 29
    assert actions(world, "b") == ["completed"]


def test_an_alarm_changed_by_itself_is_not_read_back(world):
    """Scope: the due date. The next push sets the ledger's alarm again."""
    world["b"].due = Components(2026, 12, 29, 17, 0, tz=ZONE)
    world["b"]._alarms = [abs_alarm("2026-12-29T16:00:00-08:00")]
    text = world["led"].read_text(encoding="utf-8")

    ek_sync._run("reverse", [str(world["led"])])

    assert world["led"].read_text(encoding="utf-8") == text


def test_an_unreadable_data_due_does_not_stop_the_reverse_run(world):
    s = world["led"].read_text(encoding="utf-8").replace(
        LEDGER_DUE, "2026-12-29", 1)                         # a's due, broken
    world["led"].write_text(s, encoding="utf-8")

    ek_sync._run("reverse", [str(world["led"])])

    assert due(world, "b") == B_MOVED
    assert world["emits"][-1]["run"] == "ok"


# --------------------------------------------------------------------------
# the push
# --------------------------------------------------------------------------

def test_a_push_reads_the_changed_due_date_back_instead_of_undoing_it(world):
    """The fault this closes: the push after any ek_put write used to set
    the ledger's older date on every reminder again."""
    confirmed(world)

    ek_sync._run("push", [str(world["led"])])

    assert due(world, "b") == B_MOVED                         # Apple won
    assert world["b"].due.digits() == (2026, 12, 30, 9, 30)
    assert world["b"].due_writes == 0                         # never set again
    assert world["b"].alarm_moments() == [round(ts("2026-12-30T09:30:00-08:00"))]
    assert "reverse-update" in actions(world, "b")
    assert world["emits"][-1]["run"] == "ok"


def test_a_push_sends_the_due_date_written_through_ek_put(world):
    confirmed(world)
    write_b(world, '{"year":2027,"month":1,"day":5,"hour":10,"minute":0}',
            '[{"absoluteDate":"2027-01-05T10:00:00-08:00"}]')

    ek_sync._run("push", [str(world["led"])])

    assert world["b"].due.digits() == (2027, 1, 5, 10, 0)     # the ledger won
    assert world["b"].alarm_moments() == [round(ts("2027-01-05T10:00:00-08:00"))]
    assert due(world, "b")["month"] == 1
    assert "reverse-update" not in actions(world, "b")
    assert ek_sync.load_pending()[0]["ids"] == {}             # b was sent


def test_an_unchanged_due_date_is_not_written_again(world):
    """Setting the same date would strip the zone Reminders keeps with it."""
    confirmed(world)

    ek_sync._run("push", [str(world["led"])])

    assert world["a"].due_writes == 0 and world["a"].due.tz is not None
    assert world["a"] in world["store"].saved                 # title, notes


def test_without_state_the_old_rule_holds_for_reminders_too(world):
    ek_sync._run("push", [str(world["led"])])

    assert world["b"].due.digits() == (2026, 12, 29, 17, 0)   # the ledger won
    assert due(world, "b")["day"] == 29
    assert [e for e in world["emits"] if e.get("push-state") == "fallback"]


def test_a_write_made_while_the_push_runs_is_not_read_over(world):
    """ek_put marked b after this run read the ledger: Apple's date must not
    land over that write, and this run must not push its stale copy."""
    confirmed(world)
    stale = [i for i in items(world)]
    write_b(world, '{"year":2027,"month":1,"day":5,"hour":10,"minute":0}',
            '[{"absoluteDate":"2027-01-05T10:00:00-08:00"}]')

    ek_sync.sync_reminders(stale, push=set())

    assert due(world, "b")["month"] == 1
    assert world["b"] not in world["store"].saved and world["b"].due_writes == 0
    hold = next(e for e in world["emits"] if e.get("action") == "reverse-hold")
    assert hold["id"] == "b" and "written since" in hold["note"]


def test_a_div_that_cannot_be_written_keeps_the_date_in_reminders(
        world, monkeypatch):
    confirmed(world)
    monkeypatch.setattr(ek_sync, "patch_source_div", lambda *a, **k: False)

    ek_sync.sync_reminders(items(world), push=set())

    assert world["b"] not in world["store"].saved and world["b"].due_writes == 0
    line = next(e for e in world["emits"] if e.get("id") == "b")
    assert line["action"] == "reverse-update" and line["ok"] is False


def test_a_null_due_date_written_through_ek_put_clears_it_in_reminders(world):
    """`set <id> data-due=null data-alarms='[]'`: the id is pending, so the
    ledger wins and the date comes off, instead of being read back in."""
    confirmed(world)
    write_b(world, "null", "[]")

    ek_sync._run("push", [str(world["led"])])

    assert world["b"].due is None and world["b"].alarms() == []
    assert div(world, "b")["data-due"] == "null"
    assert "reverse-update" not in actions(world, "b")
    assert ek_sync.load_pending()[0]["ids"] == {}


def test_a_due_date_given_in_reminders_to_a_null_div_is_read_back(world):
    """Nobody wrote the id since the last push: the null is older than the
    date set on the phone, so the date stands and is not cleared."""
    confirmed(world)
    ek_sync.patch_source_div(str(world["led"]), "b",
                             {"data-due": "null", "data-alarms": "[]"})

    ek_sync._run("push", [str(world["led"])])

    assert due(world, "b") == B_MOVED
    assert json.loads(div(world, "b")["data-alarms"]) == B_MOVED_ALARM
    assert world["b"].due.digits() == (2026, 12, 30, 9, 30)
    assert world["b"].due_writes == 0


def without_due(world):
    s = world["led"].read_text(encoding="utf-8")
    cut = s.rindex("     data-due=")
    s = s[:cut] + s[s.index("     data-completed", cut):]      # no due, no alarm
    world["led"].write_text(s, encoding="utf-8")


@pytest.mark.parametrize("mode", ["reverse", "push"])
def test_a_div_that_leaves_data_due_out_keeps_out_and_apple_keeps_its_date(
        world, mode):
    confirmed(world)
    without_due(world)

    ek_sync._run(mode, [str(world["led"])])

    assert "data-due" not in div(world, "b")
    assert world["b"].due.digits() == (2026, 12, 30, 9, 30)
    assert world["b"].due_writes == 0
    assert "reverse-update" not in actions(world, "b")


def test_a_full_run_reads_back_first_and_then_has_nothing_to_push(world):
    confirmed(world)

    ek_sync._run("full", [str(world["led"])])

    assert due(world, "b") == B_MOVED and world["b"].due_writes == 0
    assert actions(world, "b").count("reverse-update") == 1


# --------------------------------------------------------------------------
# what ek_put records
# --------------------------------------------------------------------------

PUT = ('<div class="ek-reminder" id="{id}"\n'
       "     data-due='{due}'\n"
       "     data-alarms='{alarms}'>\n"
       '  {title}\n'
       '</div>')
LED = "20_Areas/Example_Area/admin/reminder.html"
NEW_DUE = '{"year":2027,"month":1,"day":5,"hour":10,"minute":0}'
NEW_ALARM = '[{"absoluteDate":"2027-01-05T10:00:00-08:00"}]'


@pytest.fixture
def docs(tmp_path, monkeypatch):
    (tmp_path / "20_Areas/Example_Area").mkdir(parents=True)
    monkeypatch.setattr(ek_put, "ROOT", str(tmp_path))
    monkeypatch.setattr(ek_put, "PUT_LOG", str(tmp_path / "nolog/ek-put.log"))
    monkeypatch.setattr(ek_sync, "SCAN_GLOBS", tuple(
        str(tmp_path / "20_Areas/*/admin" / name)
        for name in ("reminder.html", "calendar.html")))
    monkeypatch.setenv("EK_PUT_FORCE", "1")
    monkeypatch.setattr(ek_put, "sync_and_wait",
                        lambda ids, timeout=None:
                        ({"run": "ok", "mode": "push"}, {i: [] for i in ids}))
    monkeypatch.setattr(ek_put, "report_sync", lambda *a: None)
    ek_put.main(["put", LED, "--no-sync"], PUT.format(
        id="r1", due=LEDGER_DUE, alarms=LEDGER_ALARM, title="Send the form"))
    os.makedirs(os.path.dirname(ek_sync.PENDING_PATH), exist_ok=True)
    with open(ek_sync.PENDING_PATH, "w") as f:
        json.dump({"complete": True, "ids": {}}, f)
    return tmp_path


def pending():
    st, _ = ek_sync.load_pending()
    return set((st or {}).get("ids", {}))


def test_put_of_a_new_reminder_marks_it(docs):
    assert ek_put.main(["put", LED], PUT.format(
        id="r2", due=LEDGER_DUE, alarms=LEDGER_ALARM, title="Another")) == 0
    assert pending() == {"r2"}


def test_put_that_changes_the_due_date_marks_the_reminder(docs):
    assert ek_put.main(["put", LED], PUT.format(
        id="r1", due=NEW_DUE, alarms=NEW_ALARM, title="Send the form")) == 0
    assert pending() == {"r1"}


def test_put_that_changes_only_the_title_does_not_mark_the_reminder(docs):
    """A get-edit-put of the title must not undo a due date changed in
    Reminders since the get."""
    assert ek_put.main(["put", LED], PUT.format(
        id="r1", due=LEDGER_DUE, alarms=LEDGER_ALARM, title="Send form B")) == 0
    assert pending() == set()


def test_set_of_the_due_date_marks_the_reminder_and_other_fields_do_not(docs):
    ek_put.main(["set", "r1", "data-priority=1"])
    ek_put.main(["append", "r1"], "<p>note</p>")
    assert pending() == set()
    assert ek_put.main(["set", "r1", "data-due=" + NEW_DUE,
                        "data-alarms=" + NEW_ALARM]) == 0
    assert pending() == {"r1"}


def test_sync_of_a_reminder_id_marks_it(docs):
    """How a due date already corrected in the ledger is sent."""
    assert ek_put.main(["sync", "r1"]) == 0
    assert pending() == {"r1"}


def test_set_of_a_null_due_date_marks_the_reminder(docs):
    """The documented way to make a reminder undated: it has to win its
    push, or the date in Reminders would be read back in."""
    assert ek_put.main(["set", "r1", "data-due=null", "data-alarms=[]"]) == 0
    assert pending() == {"r1"}
