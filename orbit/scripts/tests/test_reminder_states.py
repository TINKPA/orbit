"""A reminder says its state; the state decides its list, date and alarm.

data-state is one of deadline / scheduled / next / waiting / someday.
orbit.yaml names the Reminders list of each state (reminder_states). The
writer refuses a state whose date or alarm does not fit, the loop puts the
reminder in its state's list (data-list still wins: a list other people see
holds every state), and a reminder without a real day has no date and no
alarm in Reminders. ek_states.py gives states to reminders written before.

Apple is an in-memory fake; nothing here reaches EventKit.
"""

import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ek_list  # noqa: E402
import ek_put  # noqa: E402
import ek_states  # noqa: E402
import ek_sync  # noqa: E402
import orbit_config  # noqa: E402
from test_ek_put import docs, run  # noqa: E402,F401
from test_reminder_due import Components, la  # noqa: E402,F401
from test_ek_sync import (DIV, FakeCal, ListReminder, ListStore,  # noqa: E402,F401
                          emits, led, one)

LISTS = {"deadline": "Deadlines", "scheduled": "Scheduled",
         "next": "Next Actions", "waiting": "Waiting", "someday": "Someday"}
DUE = '{"year":2027,"month":1,"day":15,"hour":23,"minute":59}'
ALARM = '[{"absoluteDate":"2027-01-15T23:59:00-08:00"}]'
LEDGER = "20_Areas/Example_Area/admin/reminder.html"


@pytest.fixture
def states(monkeypatch):
    """orbit.yaml names the five lists."""
    monkeypatch.setattr(ek_sync.CFG, "reminder_states", dict(LISTS))
    monkeypatch.setattr(ek_sync, "ALLOWED_LISTS",
                        ek_sync.CFG.allowed_reminder_lists)


def rem(rid, state="", due="", alarms="", extra="", title="Do the thing"):
    attrs = "".join(" %s='%s'" % (k, v) for k, v in (
        ("data-state", state), ("data-due", due), ("data-alarms", alarms)) if v)
    return '<div class="ek-reminder" id="%s"%s%s>\n  %s\n</div>' % (
        rid, attrs, extra, title)


# --------------------------------------------------------------------------
# orbit.yaml
# --------------------------------------------------------------------------

def test_the_state_lists_come_from_the_config():
    c = orbit_config.Config({"reminder_list": "Orbit", "reminder_lists": ["Family"],
                             "reminder_states": {"next": "Next Actions",
                                                 "waiting": " Waiting ",
                                                 "someday": ""}})
    assert c.reminder_states == {"next": "Next Actions", "waiting": "Waiting"}
    assert c.named_reminder_lists == ("Orbit", "Family")
    assert c.allowed_reminder_lists == ("Orbit", "Family", "Next Actions", "Waiting")
    assert c.as_dict()["reminder_states"] == c.reminder_states


def test_without_reminder_states_nothing_changes():
    c = orbit_config.Config({"reminder_list": "Orbit", "reminder_lists": ["Family"]})
    assert c.reminder_states == {}
    assert c.allowed_reminder_lists == c.named_reminder_lists == ("Orbit", "Family")


def test_two_states_may_share_one_list():
    c = orbit_config.Config({"reminder_list": "Orbit", "reminder_states": {
        "deadline": "Dated", "scheduled": "Dated", "next": "Orbit"}})
    assert c.allowed_reminder_lists == ("Orbit", "Dated")


@pytest.mark.parametrize("raw", [{"later": "Later"}, ["Next Actions"], "Next"])
def test_a_state_the_standard_does_not_have_is_a_config_error(raw):
    with pytest.raises(ValueError, match="reminder_states"):
        orbit_config.Config({"reminder_states": raw})


# --------------------------------------------------------------------------
# which state goes with which date and alarm
# --------------------------------------------------------------------------

@pytest.mark.parametrize("state,due,alarms", [
    ("deadline", DUE, ALARM), ("scheduled", DUE, ALARM), ("scheduled", DUE, ""),
    ("next", "", ""), ("next", "null", "[]"), ("someday", "", ""),
    ("waiting", "", ""), ("waiting", DUE, ""), ("waiting", DUE, "[]"),
    ("", "", ""), ("", DUE, ALARM), ("NEXT", "", "")])
def test_states_that_fit_their_date_and_alarm(state, due, alarms):
    attrs = {k: v for k, v in (("data-state", state), ("data-due", due),
                               ("data-alarms", alarms)) if v}
    assert ek_states.errors(attrs) == []


@pytest.mark.parametrize("state,due,alarms,why", [
    ("deadline", "", "", "needs data-due"),
    ("scheduled", "null", "", "needs data-due"),
    ("next", DUE, "", "carries no date"),
    ("someday", DUE, ALARM, "carries no date"),
    ("next", "", ALARM, "rings no alarm"),
    ("waiting", DUE, ALARM, "rings no alarm"),
    ("later", "", "", "one of deadline")])
def test_states_that_do_not_fit_are_named(state, due, alarms, why):
    attrs = {k: v for k, v in (("data-state", state), ("data-due", due),
                               ("data-alarms", alarms)) if v}
    assert why in "; ".join(ek_states.errors(attrs))


def test_data_list_comes_before_the_state_list(states):
    cfg = ek_sync.CFG
    assert ek_states.list_for(cfg, {"data-state": "waiting"}) == "Waiting"
    assert ek_states.list_for(cfg, {"data-state": "waiting",
                                    "data-list": "Shared"}) == "Shared"
    assert ek_states.list_for(cfg, {}) == ""


# --------------------------------------------------------------------------
# the writer
# --------------------------------------------------------------------------

def test_put_takes_every_state_and_writes_no_date_where_there_is_none(docs, states):
    for rid, div in (("a-tax-20270115", rem("a-tax-20270115", "deadline", DUE, ALARM)),
                     ("a-visit-20270115", rem("a-visit-20270115", "scheduled", DUE, ALARM)),
                     ("a-call-20270101", rem("a-call-20270101", "next")),
                     ("a-reply-20270101", rem("a-reply-20270101", "waiting")),
                     ("a-trip-20270101", rem("a-trip-20270101", "someday"))):
        assert run(["put", LEDGER], div) == 0, rid
    text = (docs / LEDGER).read_text(encoding="utf-8")
    call = text[text.index('id="a-call-20270101"'):text.index("a-reply")]
    assert 'data-state="next"' in call or "data-state='next'" in call
    # no date is said as null, so one given later on the phone is read back
    assert 'data-due="null"' in call and "data-alarms" not in call


@pytest.mark.parametrize("div,why", [
    (rem("a-x-20270101", "deadline"), "needs data-due"),
    (rem("a-x-20270101", "next", DUE), "carries no date"),
    (rem("a-x-20270101", "waiting", DUE, ALARM), "rings no alarm"),
    (rem("a-x-20270101", "later"), "one of deadline"),
    (rem("a-x-20270101", "next", extra=' data-list="Waiting"'), "is a state's list"),
])
def test_put_refuses_a_state_that_does_not_fit(docs, states, capsys, div, why):
    assert run(["put", LEDGER], div) == 1
    assert why in capsys.readouterr().out
    assert not (docs / LEDGER).exists()


def test_an_event_has_no_state(docs, capsys):
    div = ('<div class="ek-event" id="a-e-20270101" data-state="next"\n'
           '     data-start="2027-01-01" data-calendar="Personal">\n  Day\n</div>')
    assert run(["put", "20_Areas/Example_Area/admin/calendar.html"], div) == 1
    assert "data-state is for reminders" in capsys.readouterr().out


def test_a_reminder_with_no_date_gets_none(docs):
    """No state lists configured: an ask with no day is still written with
    no date and no alarm, not with a made-up one."""
    assert run(["put", LEDGER], rem("a-call-20270101")) == 0
    text = (docs / LEDGER).read_text(encoding="utf-8")
    div = text[text.rindex('id="a-call-20270101"'):]
    assert "data-due" not in div and "data-alarms" not in div


def test_with_state_lists_a_new_reminder_says_its_state(docs, states, capsys):
    assert run(["put", LEDGER], rem("a-new-20270101")) == 1
    assert "says its state" in capsys.readouterr().out
    assert not (docs / LEDGER).exists()


def test_a_reminder_written_before_states_can_still_be_updated(docs, monkeypatch):
    assert run(["put", LEDGER], rem("a-old-20270115", "", DUE, ALARM)) == 0
    monkeypatch.setattr(ek_sync.CFG, "reminder_states", dict(LISTS))
    assert run(["put", LEDGER], rem("a-old-20270115", "", DUE, ALARM,
                                    title="Do the other thing")) == 0
    assert run(["set", "a-old-20270115", "data-priority=1"]) == 0
    assert run(["append", "a-old-20270115"], "<p>Still open.</p>") == 0


def test_set_changes_the_state_only_together_with_what_the_state_needs(
        docs, states, capsys):
    assert run(["put", LEDGER], rem("a-tax-20270115", "scheduled", DUE, ALARM)) == 0
    assert run(["set", "a-tax-20270115", "data-state=next"]) == 1
    assert "carries no date" in capsys.readouterr().out
    assert run(["set", "a-tax-20270115", "data-state=next", "data-due=null",
                "data-alarms=[]"]) == 0
    assert run(["set", "a-tax-20270115", "data-state=deadline"]) == 1
    assert run(["set", "a-tax-20270115", "data-state=deadline",
                "data-due=" + DUE, "data-alarms=" + ALARM]) == 0
    assert run(["set", "a-tax-20270115", "data-state=waiting"]) == 1   # alarm
    assert run(["set", "a-tax-20270115", "data-state=waiting",
                "data-alarms=[]"]) == 0


def test_a_put_that_leaves_the_state_out_keeps_it(docs, states, capsys):
    assert run(["put", LEDGER], rem("a-call-20270101", "next")) == 0
    assert run(["put", LEDGER], rem("a-call-20270101", title="Call the office")) == 0
    text = (docs / LEDGER).read_text(encoding="utf-8")
    assert "Call the office" in text and 'data-state="next"' in text
    # and the kept state still has to fit what the new div says
    assert run(["put", LEDGER], rem("a-call-20270101", "", DUE, ALARM)) == 1
    assert "keeps data-state=next" in capsys.readouterr().out


def test_data_list_takes_a_shared_list_and_never_a_state_list(docs, states):
    assert run(["put", LEDGER], rem("a-milk-20270101", "next",
                                    extra=' data-list="Shared"')) == 0
    assert run(["set", "a-milk-20270101", "data-list=Next Actions"]) == 1
    assert run(["set", "a-milk-20270101", "data-list=Orbit Test"]) == 0


def test_a_new_ledger_shows_the_state_in_its_template(docs):
    assert 'data-state="deadline"' in ek_put.skeleton("Example_Area", "reminder")


# --------------------------------------------------------------------------
# the loop
# --------------------------------------------------------------------------

class _Alarm:
    def __init__(self, date=None):
        self._d = date or types.SimpleNamespace(timeIntervalSince1970=lambda: 1.0)

    def absoluteDate(self):
        return self._d


class Rem(ListReminder):
    """An EKReminder with a list, a due date and alarms."""

    def __init__(self, token=None, cal=None, due=None, alarms=()):
        super().__init__(token, cal)
        self.due, self.due_writes = due, []
        self._alarms = list(alarms)

    def dueDateComponents(self):
        return self.due

    def setDueDateComponents_(self, due):
        self.due = due
        self.due_writes.append(due)

    def alarms(self):
        return list(self._alarms)

    def removeAlarm_(self, alarm):
        self._alarms.remove(alarm)

    def addAlarm_(self, alarm):
        self._alarms.append(alarm)


@pytest.fixture
def apple(monkeypatch, states):
    """wire(names, existing) -> (store, made, created lists)."""
    def wire(names, existing=()):
        store = ListStore(names)
        for r in existing:
            r._cal = next(c for c in store.cals if c.title() == r._cal)
        made, created = [], []

        def new(_store):
            made.append(Rem())
            return made[-1]

        def ensure(s, kit, name=None):
            name = name or ek_sync.LIST_NAME
            hit = [c for c in s.cals if c.title() == name]
            if not hit:
                created.append(name)
                s.cals.append(FakeCal(name))
            return hit[0] if hit else s.cals[-1]

        date = lambda t: types.SimpleNamespace(  # noqa: E731
            timeIntervalSince1970=lambda: t)
        kit = types.SimpleNamespace(
            EKReminder=types.SimpleNamespace(reminderWithEventStore_=new),
            EKAlarm=types.SimpleNamespace(alarmWithAbsoluteDate_=_Alarm))
        monkeypatch.setattr(ek_sync, "_ek", lambda entity="reminders": (store, kit, None))
        monkeypatch.setattr(ek_sync, "ensure_list", ensure)
        monkeypatch.setattr(ek_sync, "_fetch_all", lambda s, spin, cals: list(existing))
        monkeypatch.setattr(ek_sync, "_stamp_uid", lambda it, obj: "EXT-S")
        monkeypatch.setitem(sys.modules, "Foundation", types.SimpleNamespace(
            NSDateComponents=Components,
            NSDate=types.SimpleNamespace(dateWithTimeIntervalSince1970_=date)))
        return store, made, created
    return wire


def item(tmp_path, extra=""):
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="buy", title="Buy", extra=extra))
    return ek_sync.extract(str(f))


ALL = ["Orbit Test", "Shared"] + list(LISTS.values())


@pytest.mark.parametrize("state", list(LISTS))
def test_a_new_reminder_goes_to_the_list_of_its_state(tmp_path, apple, emits, state):
    store, made, created = apple(ALL)
    dated = " data-due='%s' data-alarms='%s'" % (DUE, ALARM) \
        if state in ("deadline", "scheduled") else ""

    ek_sync.sync_reminders(item(tmp_path, ' data-state="%s"' % state + dated))

    out = one(emits, "create")
    assert made[0].calendar().title() == LISTS[state] and created == []
    assert out["ok"] is True and out["list"] == LISTS[state] and out["state"] == state
    if dated:
        assert made[0].due.digits() == (2027, 1, 15, 23, 59)
        assert len(made[0].alarms()) == 1
    else:
        assert made[0].due is None and made[0].alarms() == []


def test_a_state_list_that_is_missing_is_made_once(tmp_path, apple, emits):
    store, made, created = apple(["Orbit Test", "Shared"])

    ek_sync.sync_reminders(item(tmp_path, ' data-state="next"'))

    assert created == ["Next Actions"]
    assert made[0].calendar().title() == "Next Actions"
    assert one(emits, "list-created")["list"] == "Next Actions"


def test_a_state_list_that_cannot_be_made_stops_only_its_reminder(
        tmp_path, apple, emits, monkeypatch):
    store, made, created = apple(["Orbit Test", "Shared"])

    def refuse(s, kit, name=None):
        raise SystemExit("Could not create Reminders list %s: no account" % name)
    monkeypatch.setattr(ek_sync, "ensure_list", lambda s, kit, name=None: (
        refuse(s, kit, name) if name else store.cals[0]))

    ek_sync.sync_reminders(item(tmp_path, ' data-state="next"'))

    out = one(emits, "create")
    assert out["ok"] is False and "Next Actions" in out["err"]
    assert made == [] and store.saved == []


def test_a_list_other_people_see_holds_every_state(tmp_path, apple, emits):
    """data-list (a home's shared list) wins: the state still rules the alarm."""
    old = Rem("buy", "Shared", alarms=[_Alarm()])
    store, made, created = apple(ALL, existing=[old])

    ek_sync.sync_reminders(item(tmp_path, ' data-state="waiting" data-list="Shared"'))

    out = one(emits, "update")
    assert made == [] and store.removed == [] and "moved" not in out
    assert old.calendar().title() == "Shared" and out["list"] == "Shared"
    assert out["state"] == "waiting" and old.alarms() == []


def test_a_shared_list_is_never_made_for_a_state(tmp_path, apple, emits, monkeypatch):
    monkeypatch.setitem(ek_sync.CFG.reminder_states, "waiting", "Shared")
    store, made, created = apple(["Orbit Test"])

    ek_sync.sync_reminders(item(tmp_path, ' data-state="waiting"'))

    assert created == [] and made == [] and store.saved == []
    assert "does not exist" in one(emits, "create")["err"]


def test_a_new_state_moves_the_reminder_to_that_list(tmp_path, apple, emits):
    old = Rem("buy", "Next Actions")
    store, made, created = apple(ALL, existing=[old])

    ek_sync.sync_reminders(item(tmp_path, ' data-state="waiting"'))

    assert store.removed == [old] and made[0].calendar().title() == "Waiting"
    assert one(emits, "update")["moved"] == {"old": "Next Actions", "new": "Waiting"}


def test_a_reminder_dragged_to_another_state_list_is_moved_back(tmp_path, apple, emits):
    """The ledger names the state; the list follows it, as with data-list."""
    old = Rem("buy", "Someday")
    store, made, created = apple(ALL, existing=[old])

    ek_sync.sync_reminders(item(tmp_path, ' data-state="next"'))

    assert store.removed == [old] and made[0].calendar().title() == "Next Actions"


def test_a_reminder_from_the_default_list_moves_when_it_gets_a_state(
        tmp_path, apple, emits):
    old = Rem("buy", "Orbit Test", due=Components(2027, 1, 15, 23, 59), alarms=[_Alarm()])
    store, made, created = apple(ALL, existing=[old])

    ek_sync.sync_reminders(item(
        tmp_path, ' data-state="next" data-due="null" data-alarms="[]"'))

    assert store.removed == [old] and made[0].calendar().title() == "Next Actions"
    assert made[0].due is None and made[0].alarms() == []


@pytest.mark.parametrize("state", ["next", "someday", "waiting"])
def test_null_takes_the_date_off_and_the_state_rings_no_alarm(
        tmp_path, apple, emits, state):
    old = Rem("buy", LISTS[state], due=Components(2027, 1, 15, 23, 59), alarms=[_Alarm()])
    store, made, created = apple(ALL, existing=[old])

    ek_sync.sync_reminders(item(tmp_path, ' data-state="%s" data-due="null"' % state))

    assert old.due is None and old.alarms() == []
    assert store.saved == [old] and made == []


def test_a_date_the_div_does_not_mention_is_left_alone(tmp_path, apple, emits):
    """The rule for every reminder: null clears, leaving data-due out changes
    nothing. A state does not change that."""
    kept = Components(2027, 1, 15, 23, 59)
    old = Rem("buy", "Next Actions", due=kept)
    store, made, created = apple(ALL, existing=[old])

    ek_sync.sync_reminders(item(tmp_path, ' data-state="next"'))

    assert old.due is kept and old.due_writes == []


def test_a_waiting_reminder_keeps_its_day_to_ask_again_without_an_alarm(
        tmp_path, apple, emits):
    old = Rem("buy", "Waiting", alarms=[_Alarm()])
    store, made, created = apple(ALL, existing=[old])

    ek_sync.sync_reminders(item(tmp_path, " data-state=\"waiting\" data-due='%s'" % DUE))

    assert old.due.digits() == (2027, 1, 15, 23, 59) and old.alarms() == []


def test_a_state_with_no_list_of_its_own_uses_the_default_list(
        tmp_path, apple, emits, monkeypatch):
    monkeypatch.setattr(ek_sync.CFG, "reminder_states", {"next": "Next Actions"})
    store, made, created = apple(["Orbit Test", "Next Actions"])

    ek_sync.sync_reminders(item(tmp_path, ' data-state="someday"'))

    out = one(emits, "create")
    assert made[0].calendar().title() == "Orbit Test" and created == []
    assert "list" not in out and out["state"] == "someday"


def test_a_reminder_without_a_state_behaves_as_before(tmp_path, apple, emits):
    kept = Components(2027, 1, 15, 23, 59)
    old = Rem("buy", "Shared", due=kept)
    store, made, created = apple(ALL, existing=[old])

    ek_sync.sync_reminders(item(tmp_path))

    out = one(emits, "update")
    assert made == [] and store.removed == [] and created == []
    assert old.calendar().title() == "Shared" and old.due is kept
    assert "state" not in out and "list" not in out


def test_the_loop_does_not_push_a_hand_edit_that_breaks_the_state(
        tmp_path, apple, emits):
    old = Rem("buy", "Next Actions")
    store, made, created = apple(ALL, existing=[old])

    ek_sync.sync_reminders(item(tmp_path, " data-state=\"next\" data-due='%s'" % DUE))

    out = one(emits, "error-invalid")
    assert out["ok"] is False and "carries no date" in out["err"]
    assert store.saved == [] and old.due is None


# --------------------------------------------------------------------------
# a date given or taken off in the Reminders app moves the state with it
# --------------------------------------------------------------------------

GIVEN = {"year": 2027, "month": 2, "day": 3, "hour": 9, "minute": 30}


def _changes(state, due, alarms, actual):
    attrs = {k: v for k, v in (("data-state", state), ("data-due", due),
                               ("data-alarms", alarms)) if v}
    return {k: v["new"] for k, v in
            ek_sync.reminder_reverse_changes(attrs, actual).items()}


@pytest.mark.parametrize("state", ["next", "someday"])
def test_a_date_given_on_the_phone_makes_an_undated_reminder_scheduled(la, state):
    got = _changes(state, "null", "", GIVEN)
    assert json.loads(got["data-due"]) == GIVEN
    assert got["data-state"] == "scheduled"
    assert json.loads(got["data-alarms"]) == [
        {"absoluteDate": "2027-02-03T09:30:00-08:00"}]
    assert ek_states.errors({"data-state": got["data-state"],
                             "data-due": got["data-due"],
                             "data-alarms": got["data-alarms"]}) == []


@pytest.mark.parametrize("state", ["deadline", "scheduled"])
def test_a_date_taken_off_on_the_phone_makes_the_reminder_next(la, state):
    got = _changes(state, DUE, ALARM, None)
    assert got == {"data-due": "null", "data-alarms": "[]", "data-state": "next"}
    got = _changes(state, DUE, '[{"relativeOffset":-900}]', None)
    assert got["data-alarms"] == "[]" and got["data-state"] == "next"


def test_a_new_date_on_a_dated_reminder_keeps_its_state(la):
    got = _changes("deadline", DUE, ALARM, GIVEN)
    assert "data-state" not in got and json.loads(got["data-due"]) == GIVEN
    assert len(json.loads(got["data-alarms"])) == 1


def test_a_waiting_reminder_takes_or_loses_its_date_without_an_alarm(la):
    assert list(_changes("waiting", "null", "", GIVEN)) == ["data-due"]
    assert _changes("waiting", DUE, "", None) == {"data-due": "null"}


def test_a_reminder_without_a_state_reads_back_as_before(la):
    got = _changes("", "null", "", GIVEN)
    assert sorted(got) == ["data-alarms", "data-due"]
    assert _changes("next", "", "", GIVEN) == {}       # data-due left out


def test_a_push_reads_the_phone_date_takes_the_new_state_and_moves_the_reminder(
        tmp_path, apple, emits, la):
    old = Rem("buy", "Next Actions", due=Components(2027, 2, 3, 9, 30))
    store, made, created = apple(ALL, existing=[old])
    its = item(tmp_path, ' data-state="next" data-due="null"')

    ek_sync.sync_reminders(its, push=set())        # nobody wrote it since

    back = one(emits, "reverse-update")
    assert back["changed"]["data-state"] == {"old": "next", "new": "scheduled"}
    div = ek_sync.extract(its[0]["source"])[0]["attrs"]
    assert div["data-state"] == "scheduled" and json.loads(div["data-due"]) == GIVEN
    assert ek_put.validate_item(ek_sync.extract(its[0]["source"])[0], "reminder") == []
    out = one(emits, "update")
    assert out["moved"] == {"old": "Next Actions", "new": "Scheduled"}
    assert store.removed == [old] and made[0].calendar().title() == "Scheduled"
    assert made[0].due.digits() == (2027, 2, 3, 9, 30) and len(made[0].alarms()) == 1


def test_a_state_written_through_ek_put_is_not_read_over(tmp_path, apple, emits, la):
    """The ledger wins for an id written since the last push: null takes the
    phone's date off, as for any reminder."""
    old = Rem("buy", "Next Actions", due=Components(2027, 2, 3, 9, 30))
    store, made, created = apple(ALL, existing=[old])
    its = item(tmp_path, ' data-state="next" data-due="null"')

    ek_sync.sync_reminders(its, push={"buy"})

    assert old.due is None and made == []
    assert [e for e in emits if e.get("action") == "reverse-update"] == []


def test_the_verdict_names_the_list_and_the_state():
    ok, lines = ek_put.judge({"buy"}, {"run": "ok"}, {"buy": [
        {"kind": "reminder", "id": "buy", "action": "create", "ok": True,
         "uid": "U", "list": "Waiting", "state": "waiting"}]})
    assert ok and lines[0]["actions"][0]["list"] == "Waiting"
    assert lines[0]["actions"][0]["state"] == "waiting"


# --------------------------------------------------------------------------
# reminders written before states: plan, then apply
# --------------------------------------------------------------------------

@pytest.mark.parametrize("title,due,state,sure", [
    ("Call the office", None, "next", True),
    ("Check whether the refund arrived", {"year": 2027, "month": 1, "day": 4,
                                          "hour": 9, "minute": 0}, "waiting", False),
    ("Follow up with the landlord", None, "waiting", False),
    ("Submit the form", {"year": 2027, "month": 1, "day": 15, "hour": 23,
                         "minute": 59}, "deadline", False),
    ("Submit the form", {"year": 2027, "month": 1, "day": 15}, "deadline", False),
    ("Sort the shelf", {"year": 2027, "month": 1, "day": 4, "hour": 9,
                        "minute": 0}, "next", False),
    ("Water the plants", {"year": 2027, "month": 1, "day": 4, "hour": 18,
                          "minute": 30}, "scheduled", False)])
def test_the_first_guess(title, due, state, sure):
    got = ek_states.guess(title, due)
    assert (got[0], got[2]) == (state, sure) and got[1]


def _rows(*divs):
    items = []
    for d in divs:
        it = ek_sync.parse_divs(d)[0] if hasattr(ek_sync, "parse_divs") \
            else ek_put.parse_divs(d)[0]
        items.append({"id": it["attrs"]["id"], "title": it["title"],
                      "body": it["body"], "attrs": it["attrs"],
                      "home": "20_Areas/Example_Area"})
    return items


def test_plan_lists_the_reminders_without_a_state_and_where_they_would_go(states):
    rows = _rows(rem("a-tax-20270115", "", DUE, ALARM),
                 rem("a-call-20270101") .replace("</div>", "<p>Why: the bill.</p></div>"),
                 rem("a-done-20270101", "next"),
                 rem("a-milk-20270101", extra=' data-list="Shared"'))
    plan = ek_states.plan(ek_sync.CFG, rows)
    assert [r["id"] for r in plan] == ["a-tax-20270115", "a-call-20270101",
                                       "a-milk-20270101"]
    tax, call, milk = plan
    assert (tax["state"], tax["due"], tax["alarm"]) == ("deadline", "2027-01-15 23:59", True)
    assert (tax["list_now"], tax["list_then"]) == ("Orbit Test", "Deadlines")
    assert (call["state"], call["due"], call["list_then"]) == ("next", None, "Next Actions")
    assert call["body"] == "Why: the bill."
    assert (milk["list_now"], milk["list_then"]) == ("Shared", "Shared")
    assert len(ek_states.plan(ek_sync.CFG, rows, everything=True)) == 4


@pytest.mark.parametrize("row,div,args", [
    ({"state": "next"}, rem("x", "", DUE, ALARM),
     ["data-state=next", "data-due=null", "data-alarms=[]"]),
    ({"state": "someday"}, rem("x"), ["data-state=someday", "data-due=null"]),
    ({"state": "next"}, rem("x", "", "null"), ["data-state=next"]),
    ({"state": "deadline"}, rem("x", "", DUE, ALARM), ["data-state=deadline"]),
    ({"state": "waiting", "due": "2027-01-15 23:59"}, rem("x", "", DUE, ALARM),
     ["data-state=waiting", "data-alarms=[]"]),
    ({"state": "waiting", "due": None}, rem("x", "", DUE, ALARM),
     ["data-state=waiting", "data-due=null", "data-alarms=[]"]),
    ({"state": "Waiting"}, rem("x"), ["data-state=waiting"])])
def test_what_apply_sets_for_a_row(row, div, args):
    assert ek_states.set_args(row, ek_put.parse_divs(div)[0]["attrs"]) == args


@pytest.mark.parametrize("row,div,why", [
    ({"state": "deadline"}, rem("x"), "needs a date"),
    ({"state": "?"}, rem("x"), "one of"),
    ({}, rem("x"), "one of")])
def test_rows_apply_cannot_carry_out(row, div, why):
    with pytest.raises(ValueError, match=why):
        ek_states.set_args(row, ek_put.parse_divs(div)[0]["attrs"])


def _apply(rows, reminders, dry_run, capsys):
    calls = []
    rc = ek_states.apply(ek_sync.CFG, rows, {r["id"]: r for r in reminders},
                         dry_run, lambda argv: calls.append(argv) or 0)
    out = [json.loads(l) for l in capsys.readouterr().out.splitlines()]
    return rc, calls, out


def test_a_dry_run_names_every_set_and_writes_nothing(states, capsys):
    reminders = _rows(rem("a-tax-20270115", "", DUE, ALARM), rem("a-call-20270101"))
    rows = [{"id": "a-tax-20270115", "state": "next"},
            {"id": "a-call-20270101", "state": "someday"}]
    rc, calls, out = _apply(rows, reminders, True, capsys)
    assert rc == 0 and calls == []
    assert out[0] == {"apply": "would-set", "id": "a-tax-20270115",
                      "title": "Do the thing", "list": "Next Actions",
                      "set": ["data-state=next", "data-due=null", "data-alarms=[]"],
                      "date": "dropped", "alarm": "dropped"}
    assert out[1]["list"] == "Someday" and out[1]["date"] is None
    assert out[1]["set"] == ["data-state=someday", "data-due=null"]
    assert out[-1] == {"apply": "dry-run", "would_set": 2, "refused": 0, "written": 0}


def test_apply_sets_each_row_without_a_push_and_then_pushes_once(states, capsys):
    reminders = _rows(rem("a-tax-20270115", "", DUE, ALARM), rem("a-call-20270101"),
                      rem("a-old-20270101", "next"))
    rows = [{"id": "a-tax-20270115", "state": "deadline"},
            {"id": "a-call-20270101", "state": "next"},
            {"id": "a-old-20270101", "state": "next"},       # already there
            {"id": "a-gone-20270101", "state": "next"},      # ticked since the plan
            {"id": "a-call-20270101", "state": ""}]          # left undecided
    rc, calls, out = _apply(rows, reminders, False, capsys)
    assert calls == [["set", "a-tax-20270115", "data-state=deadline", "--no-sync"],
                     ["set", "a-call-20270101", "data-state=next",
                      "data-due=null", "--no-sync"],
                     ["sync", "a-tax-20270115", "a-call-20270101"]]
    assert rc == 1                                           # two rows refused
    assert [o["apply"] for o in out] == ["set", "set", "already", "refused",
                                         "refused", "end"]
    assert out[-1] == {"apply": "end", "set": 2, "refused_or_failed": 2, "push": "ok"}


def test_apply_waits_for_the_lists_to_be_named(capsys):
    rc, calls, out = _apply([{"id": "a", "state": "next"}], _rows(rem("a")), False, capsys)
    assert rc == 1 and calls == [] and "reminder_states is empty" in out[0]["err"]


def test_the_plan_file_is_json_lines_and_the_summary_line_is_skipped(tmp_path):
    f = tmp_path / "plan.jsonl"
    f.write_text('{"id": "a", "state": "next"}\n\n# a note\n'
                 '{"plan": "end", "rows": 1}\n', encoding="utf-8")
    assert ek_states._read_plan(str(f)) == [{"id": "a", "state": "next"}]
    f.write_text('{"nothing": 1}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="line 1"):
        ek_states._read_plan(str(f))


def test_plan_and_apply_against_real_ledgers(docs, monkeypatch, capsys):
    """plan reads the ledgers; apply goes through the writer's own door."""
    assert run(["put", LEDGER], rem("a-tax-20270115", "", DUE, ALARM)) == 0
    assert run(["put", LEDGER], rem("a-call-20270101", "", DUE, ALARM)) == 0
    monkeypatch.setattr(ek_sync.CFG, "reminder_states", dict(LISTS))
    monkeypatch.setattr(ek_sync.CFG, "root", str(docs))
    monkeypatch.setattr(ek_sync.CFG, "shared_mount", "")
    found = {r["id"]: r for r in ek_states.open_reminders()}
    assert sorted(found) == ["a-call-20270101", "a-tax-20270115"]
    rows = ek_states.plan(ek_sync.CFG, list(found.values()))
    rows[0]["state"] = "next"                                # the reviewer's call
    capsys.readouterr()

    rc = ek_states.apply(ek_sync.CFG, rows, found, False, run)

    assert rc == 0
    text = (docs / LEDGER).read_text(encoding="utf-8")
    call = text[text.index('id="a-call-20270101"'):]
    assert 'data-state="next"' in call and "data-due='null'" in call
    assert 'data-state="deadline"' in text[:text.index('id="a-call-20270101"')]
    assert ek_put._kicked[-1] == {"a-call-20270101", "a-tax-20270115"}
    assert [r["state"] for r in ek_list.open_reminders()] == ["deadline", "next"]


def test_the_listing_shows_the_state(docs, states, monkeypatch, capsys):
    monkeypatch.setattr(ek_sync.CFG, "root", str(docs))
    monkeypatch.setattr(ek_sync.CFG, "shared_mount", "")
    assert run(["put", LEDGER], rem("a-call-20270101", "waiting")) == 0
    assert run(["put", LEDGER], rem("a-tax-20270115", "deadline", DUE, ALARM)) == 0
    capsys.readouterr()
    assert ek_list.main(["state", "waiting", "--json"]) == 0
    row = json.loads(capsys.readouterr().out)
    assert (row["id"], row["state"], row["list"], row["due"]) == (
        "a-call-20270101", "waiting", "Waiting", None)
    assert ek_list.main(["all"]) == 0
    assert capsys.readouterr().out.splitlines()[0].startswith("2027-01-15 23:59  deadline")
    assert ek_list.main(["state", "later"]) == 2


# --------------------------------------------------------------------------
# what the repo ships
# --------------------------------------------------------------------------

def test_the_example_config_names_a_list_per_state_without_pyyaml():
    ex = os.path.join(orbit_config.SKILL_DIR, "examples", "orbit.yaml")
    raw = orbit_config.parse_yaml(open(ex, encoding="utf-8").read())
    c = orbit_config.Config(raw)
    assert list(c.reminder_states) == list(ek_states.STATES)
    assert c.reminder_states["next"] == "Next Actions"
    assert c.reminder_states["someday"] == "Someday"


def test_the_example_ledgers_pass_the_writer():
    tree = os.path.join(orbit_config.SKILL_DIR, "examples", "tree")
    seen = 0
    for top, _dirs, files in os.walk(tree):
        if "reminder.html" in files:
            for it in ek_sync.extract(os.path.join(top, "reminder.html")):
                assert ek_put.validate_item(it, "reminder") == [], it["attrs"]["id"]
                seen += 1
    assert seen >= 6
