"""Tests for ek_sync discovery + item routing.

Everything here runs against tmp_path fixtures with SCAN_GLOBS redirected, and
every Apple-touching entry point (_ek, sync_reminders, sync_events,
reverse_pass) is monkeypatched out — so no reminder, event or permission
dialog is ever produced by the suite.

  uv run --with pytest python -m pytest test_ek_sync.py -v
"""

import datetime
import json
import os
import re
import sys
import time
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ek_sync  # noqa: E402


DIV = ('<div class="{kind}" id="{id}"{extra}>{title}</div>')


def write(path, *divs):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# heading\n\n" + "\n".join(divs) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """A fake root with active/archived homes laid out like a real one."""
    monkeypatch.setattr(ek_sync, "SCAN_GLOBS", tuple(
        str(tmp_path / root / "*/admin" / name)
        for root in ("10_Projects", "20_Areas", "99_Archives")
        for name in ("reminder.html", "calendar.html")))
    return tmp_path


@pytest.fixture(autouse=True)
def sandbox_lock(tmp_path, monkeypatch):
    """No test may touch a real push lock or run lock."""
    monkeypatch.setattr(ek_sync, "LOCK_PATH", str(tmp_path / "lock/push.lock"))
    monkeypatch.setattr(ek_sync, "RUN_LOCK_PATH", str(tmp_path / "lock/run.lock"))


@pytest.fixture(autouse=True)
def no_apple(monkeypatch):
    """Hard stop: any accidental EventKit/AppleScript call fails the test."""
    def boom(*a, **k):
        raise AssertionError("test tried to reach Apple")
    monkeypatch.setattr(ek_sync, "_ek", boom)


# --------------------------------------------------------------------------
# discovery
# --------------------------------------------------------------------------

def test_default_discovery_includes_archived_projects():
    root = ek_sync.CFG.root
    assert os.path.join(root, "99_Archives/*/admin/reminder.html") in ek_sync.SCAN_GLOBS
    assert os.path.join(root, "99_Archives/*/admin/calendar.html") in ek_sync.SCAN_GLOBS


def test_only_admin_ledgers_are_scanned():
    """README / notes files double as human documentation: scanning them would
    push a worked example to Apple as if it were real."""
    assert all(g.endswith(("/admin/reminder.html", "/admin/calendar.html"))
               for g in ek_sync.SCAN_GLOBS)
    assert len(ek_sync.SCAN_GLOBS) == 2 * len(ek_sync.CFG.homes)


def test_discovers_every_active_and_archived_ledger(tree):
    write(tree / "10_Projects/2026_Course_EX101/admin/reminder.html")
    write(tree / "10_Projects/2026_Dev_Thing/admin/calendar.html")
    write(tree / "20_Areas/Home_Upkeep/admin/reminder.html")
    write(tree / "20_Areas/Example_Social/admin/calendar.html")
    write(tree / "99_Archives/2025_Legal_ExampleCase/admin/reminder.html")

    assert sorted(ek_sync.discover()) == sorted([
        str(tree / "10_Projects/2026_Course_EX101/admin/reminder.html"),
        str(tree / "10_Projects/2026_Dev_Thing/admin/calendar.html"),
        str(tree / "20_Areas/Home_Upkeep/admin/reminder.html"),
        str(tree / "20_Areas/Example_Social/admin/calendar.html"),
        str(tree / "99_Archives/2025_Legal_ExampleCase/admin/reminder.html"),
    ])


def test_no_allowlist_new_project_appears_without_config_change(tree):
    write(tree / "10_Projects/2026_Old/admin/reminder.html")
    before = ek_sync.discover()
    write(tree / "10_Projects/2026_BrandNew/admin/reminder.html")
    after = ek_sync.discover()

    assert str(tree / "10_Projects/2026_BrandNew/admin/reminder.html") not in before
    assert str(tree / "10_Projects/2026_BrandNew/admin/reminder.html") in after


def test_discovery_is_root_level_only_and_name_specific(tree):
    keep = write(tree / "10_Projects/2026_Real/admin/reminder.html")
    write(tree / "10_Projects/2026_Real/sub/admin/reminder.html")   # nested: no
    write(tree / "10_Projects/2026_Real/admin/notes.html")          # wrong name: no
    write(tree / "10_Projects/2026_Real/PLAN.md")                   # retired: no
    write(tree / "20_Areas/Other_Area/Sub_Topic/admin/reminder.html")  # sub-area: no
    write(tree / "20_Areas/Other_Area/README.md")                       # retired: no

    assert ek_sync.discover() == [str(keep)]


def test_discovery_empty_when_roots_missing(tree):
    assert ek_sync.discover() == []


def test_discovery_returns_absolute_paths(tree, monkeypatch):
    write(tree / "10_Projects/2026_Real/admin/reminder.html")
    monkeypatch.setattr(ek_sync, "SCAN_GLOBS",
                        (str(tree / "10_Projects/./*/admin/reminder.html"),))
    for f in ek_sync.discover():
        assert os.path.isabs(f) and "/./" not in f


# --------------------------------------------------------------------------
# extraction / id semantics (unchanged behaviour, guarded)
# --------------------------------------------------------------------------

def test_extract_reads_both_kinds_with_attrs(tmp_path):
    f = write(tmp_path / "PLAN.md",
              DIV.format(kind="ek-reminder", id="r1", title="Do  the\n thing",
                         extra=' data-due=\'{"year":2026,"month":9,"day":1}\''),
              DIV.format(kind="ek-event", id="e1", title="Lecture",
                         extra=' data-start="2026-09-01T10:00"'))
    items = ek_sync.extract(str(f))

    assert [i["kind"] for i in items] == ["ek-reminder", "ek-event"]
    assert items[0]["title"] == "Do the thing"          # whitespace collapsed
    assert json.loads(items[0]["attrs"]["data-due"])["month"] == 9
    assert items[1]["attrs"]["data-start"] == "2026-09-01T10:00"
    assert all(i["source"] == str(f) for i in items)


def test_div_without_id_is_a_hard_validation_error(tmp_path):
    f = write(tmp_path / "PLAN.md", '<div class="ek-reminder">no id</div>')
    with pytest.raises(SystemExit, match="VALIDATION"):
        ek_sync.extract(str(f))


def test_unrelated_divs_are_ignored(tmp_path):
    f = write(tmp_path / "PLAN.md", '<div class="callout">nope</div>')
    assert ek_sync.extract(str(f)) == []


def test_project_prefix_and_title_prefixing(tmp_path):
    p = "/x/10_Projects/2026_Course_EX101/PLAN.md"
    assert ek_sync.project_prefix(p) == "EX101"
    assert ek_sync.project_prefix("/x/20_Areas/Upkeep/README.md") is None
    assert ek_sync.with_prefix("HW1", "EX101") == "[EX101] HW1"
    assert ek_sync.with_prefix("EX101 HW1", "EX101") == "EX101 HW1"   # no dup
    assert ek_sync.with_prefix("HW1", None) == "HW1"


def test_event_description_formats_video_call_metadata():
    item = {
        "attrs": {
            "id": "match-1",
            "data-video-call": "https://example.com/watch",
        },
        "source": "/tmp/README.md",
    }

    assert ek_sync.event_description(item) == (
        "ek:match-1\n/tmp/README.md#match-1\n\n"
        "----( Video Call )----\n"
        "https://example.com/watch\n"
        "---===---"
    )


class _FakeDate:
    def __init__(self, ts):
        self.ts = ts

    def timeIntervalSince1970(self):
        return self.ts


class _FakeAlarm:
    def __init__(self, ts=None, offset=0.0):
        self.ts, self.offset = ts, offset

    def absoluteDate(self):
        return _FakeDate(self.ts) if self.ts is not None else None

    def relativeOffset(self):
        return self.offset


def test_reminder_alarms_unchanged_are_not_rewritten():
    attrs = {"data-alarms": '[{"absoluteDate":"2026-09-19T23:59:00-07:00"}]'}
    ts = datetime.datetime.fromisoformat("2026-09-19T23:59:00-07:00").timestamp()
    assert ek_sync._ek_alarm_keys([_FakeAlarm(ts)]) == ek_sync._wanted_alarm_keys(attrs)


def test_reminder_alarms_rewritten_when_div_moves_the_time():
    attrs = {"data-alarms": '[{"absoluteDate":"2026-09-20T09:00:00-07:00"}]'}
    ts = datetime.datetime.fromisoformat("2026-09-19T23:59:00-07:00").timestamp()
    assert ek_sync._ek_alarm_keys([_FakeAlarm(ts)]) != ek_sync._wanted_alarm_keys(attrs)


def test_reminder_alarms_rewritten_when_an_extra_alarm_exists():
    attrs = {"data-alarms": '[{"relativeOffset":0}]'}
    current = [_FakeAlarm(offset=0.0), _FakeAlarm(offset=-1800.0)]
    assert ek_sync._ek_alarm_keys(current) != ek_sync._wanted_alarm_keys(attrs)


def test_reminder_without_alarms_matches_empty_div():
    assert ek_sync._ek_alarm_keys(None) == ek_sync._wanted_alarm_keys({})


def test_event_alarm_offsets_default_to_event_start():
    assert ek_sync.event_alarm_offsets({}) == [0]


def test_event_alarm_offsets_preserve_explicit_choice():
    attrs = {"data-alarms": '[{"relativeOffset":-1800}]'}
    assert ek_sync.event_alarm_offsets(attrs) == [-1800]


def test_event_alarm_offsets_allow_explicit_none():
    assert ek_sync.event_alarm_offsets({"data-alarms": "[]"}) == []


# --------------------------------------------------------------------------
# adopting hand-made events (the duplicate guard)
# --------------------------------------------------------------------------

class FakeDate:
    def __init__(self, iso):
        self._t = datetime.datetime.fromisoformat(iso).timestamp()

    def timeIntervalSince1970(self):
        return self._t


class FakeEvent:
    """Just the accessors _adoptable() reads off an EKEvent."""

    def __init__(self, start, end, recurring=False, title="", all_day=False):
        self._start, self._end = FakeDate(start), FakeDate(end)
        self._recurring = recurring
        self._title, self._all_day = title, all_day

    def title(self):
        return self._title

    def isAllDay(self):
        return self._all_day

    def startDate(self):
        return self._start

    def endDate(self):
        return self._end

    def hasRecurrenceRules(self):
        return self._recurring


EVENT_DIV = {"attrs": {"id": "area-advisor-call-20260914",
                       "data-start": "2026-09-14T16:30:00-07:00",
                       "data-end": "2026-09-14T17:00:00-07:00"}}


SLOT = ("2026-09-14T16:30:00-07:00", "2026-09-14T17:00:00-07:00")


def test_adoptable_claims_the_hand_made_event_at_the_same_slot():
    hand_made = FakeEvent(*SLOT)

    assert ek_sync._adoptable([hand_made], EVENT_DIV) is hand_made


@pytest.mark.parametrize("candidate", [
    FakeEvent("2026-09-14T16:30:00-07:00", "2026-09-14T17:30:00-07:00"),  # end
    FakeEvent("2026-09-14T17:30:00-07:00", "2026-09-14T18:00:00-07:00"),  # start
    FakeEvent(*SLOT, recurring=True),                                     # series
])
def test_adoptable_ignores_events_that_are_not_plainly_this_div(candidate):
    assert ek_sync._adoptable([candidate], EVENT_DIV) is None


def test_adoptable_refuses_to_choose_between_two_matches():
    """Ambiguous means create a fresh event, not silently rewrite a guess."""
    assert ek_sync._adoptable([FakeEvent(*SLOT), FakeEvent(*SLOT)],
                              EVENT_DIV) is None


def test_adoptable_finds_nothing_in_an_empty_pool():
    assert ek_sync._adoptable([], EVENT_DIV) is None


RECORD_DIV = {"title": "Paper repo wired into the project",
              "attrs": {"id": "paper-repo-setup-20260722",
                        "data-start": "2026-07-22"}}
DAY = ("2026-07-22T00:00:00-07:00", "2026-07-22T23:59:59-07:00")


def test_adoptable_leaves_an_unrelated_all_day_event_on_the_same_day():
    """A date-only record must not adopt an unrelated all-day deadline that
    merely shares the day."""
    other = FakeEvent(*DAY, title="[ExampleConf] Reviews released",
                      all_day=True)

    assert ek_sync._adoptable([other], RECORD_DIV) is None


@pytest.mark.parametrize("title", [
    "Paper repo wired into the project",
    "[WorldModel] Paper repo wired into the project",
    "paper repo  wired into the project",
])
def test_adoptable_claims_a_hand_made_all_day_event_with_the_same_title(title):
    hand_made = FakeEvent(*DAY, title=title, all_day=True)

    assert ek_sync._adoptable([hand_made], RECORD_DIV) is hand_made


# --------------------------------------------------------------------------
# RFC 5545 -> EKRecurrenceRule pieces (EventKit has no parser of its own)
# --------------------------------------------------------------------------

def test_parse_rrule_handles_the_ex101_lecture_rule():
    """A course lecture div: weekly Mon+Wed until the last day of classes."""
    p = ek_sync.parse_rrule("FREQ=WEEKLY;BYDAY=MO,WE;UNTIL=20261205T075959Z")

    assert p["freq"] == 1                        # EKRecurrenceFrequencyWeekly
    assert p["interval"] == 1
    assert p["byday"] == [(0, 2), (0, 4)]        # EKMonday, EKWednesday
    assert p["until"] == datetime.datetime(
        2026, 12, 5, 7, 59, 59, tzinfo=datetime.timezone.utc)
    assert p["count"] is None


def test_parse_rrule_maps_every_frequency_and_strips_the_rrule_prefix():
    for name, ek in (("DAILY", 0), ("WEEKLY", 1), ("MONTHLY", 2), ("YEARLY", 3)):
        assert ek_sync.parse_rrule(f"RRULE:FREQ={name}")["freq"] == ek


def test_parse_rrule_keeps_interval_count_and_positional_byday():
    p = ek_sync.parse_rrule("FREQ=MONTHLY;INTERVAL=2;BYDAY=-1FR;COUNT=6")

    assert (p["interval"], p["count"]) == (2, 6)
    assert p["byday"] == [(-1, 6)]               # last Friday
    assert p["until"] is None


def test_parse_rrule_carries_the_numeric_by_parts():
    p = ek_sync.parse_rrule(
        "FREQ=YEARLY;BYMONTH=3,9;BYMONTHDAY=1,15;BYSETPOS=-1;WKST=MO")

    assert p["bymonth"] == [3, 9]
    assert p["bymonthday"] == [1, 15]
    assert p["bysetpos"] == [-1]                 # WKST is dropped, not an error


def test_parse_rrule_reads_bare_and_date_only_until():
    assert ek_sync.parse_rrule("FREQ=DAILY;UNTIL=20261205")["until"].date() == \
        datetime.date(2026, 12, 5)
    naive = ek_sync.parse_rrule("FREQ=DAILY;UNTIL=20261205T235959")["until"]
    assert (naive.hour, naive.tzinfo is not None) == (23, True)   # local wall clock


@pytest.mark.parametrize("bad", [
    "FREQ=HOURLY",                          # EventKit cannot express it
    "FREQ=WEEKLY;BYDAY=XX",                 # not a weekday
    "FREQ=WEEKLY;INTERVAL=0",               # RFC 5545 requires >= 1
    "FREQ=WEEKLY;UNTIL=20261205T075959Z;COUNT=3",   # mutually exclusive
    "FREQ=WEEKLY;UNTIL=next tuesday",       # unparseable
    "FREQ=WEEKLY;BYHOUR=9",                 # silently dropping this would lie
    "BYDAY=MO",                             # FREQ is mandatory
])
def test_parse_rrule_rejects_what_it_cannot_faithfully_represent(bad):
    """Spec: a bad div is a visible error, never a silent skip."""
    with pytest.raises(ValueError):
        ek_sync.parse_rrule(bad)


# --------------------------------------------------------------------------

@pytest.fixture
def spy(monkeypatch):
    calls = {"reverse": [], "complete": [], "reverse_events": [], "reminders": [],
             "events": [], "delete": [], "orphan": [], "emits": [], "order": []}

    def record(name, ret=None):
        def f(items, **kw):
            calls[name].append(items)
            calls["order"].append(name)
            calls.setdefault(name + ":kw", []).append(kw)
            return ret
        return f

    monkeypatch.setattr(ek_sync, "delete_pass", record("delete", set()))
    monkeypatch.setattr(ek_sync, "orphan_report", record("orphan", 0))
    monkeypatch.setattr(ek_sync, "reverse_pass", record("reverse", set()))
    monkeypatch.setattr(ek_sync, "complete_pass", record("complete"))
    monkeypatch.setattr(ek_sync, "reverse_events", record("reverse_events", set()))
    monkeypatch.setattr(ek_sync, "sync_reminders", record("reminders"))
    monkeypatch.setattr(ek_sync, "sync_events", record("events"))
    monkeypatch.setattr(ek_sync, "emit", calls["emits"].append)
    monkeypatch.setattr(sys, "argv", ["ek_sync.py"])
    return calls


def test_main_with_no_args_syncs_divs_from_every_discovered_file(tree, spy):
    write(tree / "10_Projects/2026_A/admin/reminder.html",
          DIV.format(kind="ek-reminder", id="a1", title="A", extra=""))
    write(tree / "10_Projects/2026_B/admin/calendar.html",
          DIV.format(kind="ek-event", id="b1", title="B", extra=""))
    write(tree / "20_Areas/Home_Upkeep/admin/reminder.html",
          DIV.format(kind="ek-reminder", id="c1", title="C", extra=""))
    write(tree / "20_Areas/Empty/admin/reminder.html")      # no divs, harmless

    ek_sync.main()

    assert [i["attrs"]["id"] for i in spy["reminders"][0]] == ["a1", "c1"]
    assert [i["attrs"]["id"] for i in spy["events"][0]] == ["b1"]
    assert [i["attrs"]["id"] for i in spy["reverse"][0]] == ["a1", "b1", "c1"]
    start = spy["emits"][0]
    assert start["run"] == "start" and len(start["files"]) == 4
    assert spy["emits"][1]["found"] == 3
    assert spy["emits"][-1]["run"] == "ok"


def test_main_still_honours_explicit_file_arguments(tree, spy, monkeypatch):
    write(tree / "10_Projects/2026_A/admin/reminder.html",
          DIV.format(kind="ek-reminder", id="a1", title="A", extra=""))
    only = write(tree / "10_Projects/2026_B/admin/reminder.html",
                 DIV.format(kind="ek-reminder", id="b1", title="B", extra=""))
    monkeypatch.setattr(sys, "argv", ["ek_sync.py", str(only)])

    ek_sync.main()

    assert [i["attrs"]["id"] for i in spy["reminders"][0]] == ["b1"]


def test_completed_reminders_are_not_re_pushed(tree, spy):
    write(tree / "20_Areas/Home_Upkeep/admin/reminder.html",
          DIV.format(kind="ek-reminder", id="done1", title="Done",
                     extra=' data-completed="2026-08-30"'),
          DIV.format(kind="ek-reminder", id="open1", title="Open",
                     extra=' data-completed=""'))

    ek_sync.main()

    assert [i["attrs"]["id"] for i in spy["reminders"][0]] == ["open1"]


def test_main_exits_when_nothing_is_discoverable(tree, spy):
    with pytest.raises(SystemExit, match="no ek sources found"):
        ek_sync.main()


# --------------------------------------------------------------------------
# completion writeback (the file-mutating half of reverse_pass)
# --------------------------------------------------------------------------

def test_writeback_fills_data_completed_via_temp_rename(tmp_path):
    f = write(tmp_path / "PLAN.md",
              DIV.format(kind="ek-reminder", id="r1", title="T",
                         extra=' data-completed=""'))
    before_inode = f.stat().st_ino
    content = f.read_text(encoding="utf-8")

    import re
    new, n = re.subn(r'(<div[^>]*id="r1"[^>]*?)data-completed=""',
                     r'\1data-completed="2026-08-31"', content, count=1)
    assert n == 1
    ek_sync._write_inplace(str(f), new)

    assert 'data-completed="2026-08-31"' in f.read_text(encoding="utf-8")
    assert f.stat().st_ino != before_inode          # replaced, not rewritten
    assert not list(tmp_path.glob("*.eksync"))      # temp file cleaned up


def test_writeback_survives_a_round_trip_through_extract(tmp_path):
    f = write(tmp_path / "PLAN.md",
              DIV.format(kind="ek-reminder", id="r1", title="T",
                         extra=' data-completed="2026-08-31"'))
    assert ek_sync.extract(str(f))[0]["attrs"]["data-completed"] == "2026-08-31"


# ==========================================================================
# reverse event sync — Apple Calendar is authoritative for existing events
# Every Apple object here is a fake: the suite never
# reads or writes the real Calendar store.
# ==========================================================================

class FakeTZ:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class FakeCal:
    def __init__(self, title):
        self._title = title

    def title(self):
        return self._title

    def allowsContentModifications(self):
        return True


class FakeAlarm:
    def __init__(self, offset=None, absolute=None):
        self._offset, self._absolute = offset, absolute

    def relativeOffset(self):
        return self._offset

    def absoluteDate(self):
        return self._absolute


class FakeEventKit:
    """The one EventKit symbol the push path needs."""
    class EKAlarm:
        @staticmethod
        def alarmWithRelativeOffset_(offset):
            return FakeAlarm(offset=offset)


class FakeEKEvent:
    """Just the accessors the reverse pass reads off a real EKEvent."""

    def __init__(self, start, end, calendar="Personal", tz="America/Los_Angeles",
                 uid="UID-EV1", recurring=False, title=None, notes=None,
                 location=None, alarms=None, all_day=False):
        self._start, self._end = FakeDate(start), FakeDate(end)
        self._cal = FakeCal(calendar)
        self._tz = FakeTZ(tz) if tz else None
        self._uid = uid
        self._recurring = recurring
        self._title, self._notes = title, notes
        self._location = location
        self._alarms = list(alarms or [])
        self._all_day = all_day

    def isAllDay(self):
        return self._all_day

    def setAllDay_(self, v):
        self._all_day = bool(v)

    def setNotes_(self, notes):
        self._notes = notes

    def setStartDate_(self, d):
        self._start = d

    def setEndDate_(self, d):
        self._end = d

    def setCalendar_(self, cal):
        self._cal = cal

    def location(self):
        return self._location

    def setLocation_(self, loc):
        self._location = loc

    def alarms(self):
        return self._alarms

    def addAlarm_(self, al):
        self._alarms.append(al)

    def removeAlarm_(self, al):
        self._alarms.remove(al)

    def title(self):
        return self._title

    def setTitle_(self, title):
        self._title = title

    def notes(self):
        return self._notes

    def startDate(self):
        return self._start

    def endDate(self):
        return self._end

    def calendar(self):
        return self._cal

    def timeZone(self):
        return self._tz

    def eventIdentifier(self):
        return self._uid

    def calendarItemExternalIdentifier(self):
        return self._uid

    def hasRecurrenceRules(self):
        return self._recurring


EVENT_SOURCE = '''# Example_Area

## Linked entries

<div class="ek-event" id="ev-1"
     data-start="2026-09-08T17:40:00-07:00"
     data-end="2026-09-08T20:40:00-07:00"
     data-calendar="Personal"
     data-video-call="https://example.com/live"
     data-alarms='[{"relativeOffset":0}]'>
  Tennis final
</div>

<div class="ek-event" id="ev-2"
     data-start="2026-09-10T09:00:00-07:00"
     data-end="2026-09-10T10:00:00-07:00">
  Untouched neighbour
</div>

- 17:40 raw log line, never rewritten by the sync loop
'''


@pytest.fixture
def emits(monkeypatch):
    out = []
    monkeypatch.setattr(ek_sync, "emit", out.append)
    return out


@pytest.fixture
def source(tmp_path):
    f = tmp_path / "20_Areas/Example_Area/README.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(EVENT_SOURCE, encoding="utf-8")
    return f


class FakeUidStore:
    """The one EKEventStore method the reverse pass's UID-first lookup needs."""

    def __init__(self, by_uid):
        self._by_uid = by_uid
        self.asked = []

    def calendarItemsWithExternalIdentifier_(self, uid):
        self.asked.append(uid)
        hit = self._by_uid.get(uid)
        return [hit] if hit is not None else []


def fake_apple(monkeypatch, index, calendars=ek_sync.ALLOWED_CALENDARS, by_uid=None):
    """Point the reverse pass at in-memory Apple state and return the fake store.

    Two independent routes, exactly as the real pass has them: `index` is what
    the bounded token scan turns up ({token: [EKEvent]}), `by_uid` is what
    eventWithIdentifier_ answers ({uid: EKEvent}) — unbounded, and blind to
    whatever the notes say.
    """
    store = FakeUidStore(by_uid or {})
    monkeypatch.setattr(ek_sync, "_ek", lambda entity=None: (store, object(), None))
    monkeypatch.setattr(ek_sync, "_writable_calendars",
                        lambda store, EventKit: {n: FakeCal(n) for n in calendars})
    monkeypatch.setattr(ek_sync, "_scan_tokens",
                        lambda store, cals, items: index)
    return store


def one(emits, action):
    hits = [e for e in emits if e.get("action") == action]
    assert len(hits) == 1, f"{action} not emitted exactly once: {emits}"
    return hits[0]


# --------------------------------------------------------------------------
# pure helpers
# --------------------------------------------------------------------------

def test_iso_in_tz_uses_the_offset_of_the_event_date_not_of_today():
    """A floating event in January must print -08:00 even when run in July."""
    winter = datetime.datetime(2026, 1, 15, 10, 0,
                               tzinfo=datetime.timezone(datetime.timedelta(hours=-8)))
    summer = datetime.datetime(2026, 7, 15, 10, 0,
                               tzinfo=datetime.timezone(datetime.timedelta(hours=-7)))

    assert ek_sync.iso_in_tz(winter.timestamp(), "America/Los_Angeles") == \
        "2026-01-15T10:00:00-08:00"
    assert ek_sync.iso_in_tz(summer.timestamp(), "America/Los_Angeles") == \
        "2026-07-15T10:00:00-07:00"


def test_iso_in_tz_always_carries_seconds():
    t = datetime.datetime(2026, 9, 8, 17, 40, 0,
                          tzinfo=datetime.timezone(datetime.timedelta(hours=-7)))
    assert ek_sync.iso_in_tz(t.timestamp(), "America/Los_Angeles").endswith(":00-07:00")


def test_local_tz_name_is_an_iana_zone_python_can_load():
    import zoneinfo
    zoneinfo.ZoneInfo(ek_sync.local_tz_name())      # raises if it is not IANA


def test_event_reverse_changes_reports_old_and_new_per_field():
    attrs = {"data-start": "2026-09-08T17:40:00-07:00",
             "data-end": "2026-09-08T20:40:00-07:00",
             "data-calendar": "Personal"}
    actual = {"data-start": "2026-09-08T18:10:00-07:00",
              "data-end": "2026-09-08T21:10:00-07:00",
              "data-calendar": "Academic"}

    changed = ek_sync.event_reverse_changes(attrs, actual)

    assert set(changed) == {"data-start", "data-end", "data-calendar"}
    assert changed["data-start"] == {"old": "2026-09-08T17:40:00-07:00",
                                     "new": "2026-09-08T18:10:00-07:00"}
    assert changed["data-calendar"]["new"] == "Academic"


def test_event_reverse_changes_is_empty_for_the_same_instant():
    """Same instant written in another offset is not a change — no write, no loop."""
    attrs = {"data-start": "2026-09-08T17:40:00-07:00",
             "data-end": "2026-09-08T20:40:00-07:00"}
    actual = {"data-start": "2026-09-08T20:40:00-04:00",
              "data-end": "2026-09-08T23:40:00-04:00",
              "data-calendar": "Personal"}

    assert ek_sync.event_reverse_changes(attrs, actual) == {}


# --------------------------------------------------------------------------
# targeted div patching
# --------------------------------------------------------------------------

def test_patch_div_touches_only_the_named_div(source):
    before = source.read_text(encoding="utf-8")

    assert ek_sync.patch_source_div(str(source), "ev-1", {
        "data-start": "2026-09-08T18:10:00-07:00"}) is True

    after = source.read_text(encoding="utf-8")
    assert 'data-start="2026-09-08T18:10:00-07:00"' in after
    # every other byte of the file survives verbatim
    assert after.replace('data-start="2026-09-08T18:10:00-07:00"',
                         'data-start="2026-09-08T17:40:00-07:00"') == before


def test_patch_div_preserves_other_attrs_title_and_raw_log(source):
    ek_sync.patch_source_div(str(source), "ev-1", {
        "data-start": "2026-09-08T18:10:00-07:00",
        "data-end": "2026-09-08T21:10:00-07:00",
        "data-calendar": "Academic",
        "data-uid": "UID-EV1"})
    after = source.read_text(encoding="utf-8")

    assert 'data-video-call="https://example.com/live"' in after
    assert """data-alarms='[{"relativeOffset":0}]'""" in after
    assert "Tennis final" in after
    assert "- 17:40 raw log line, never rewritten by the sync loop" in after
    assert 'data-start="2026-09-10T09:00:00-07:00"' in after      # neighbour div
    assert 'data-uid="UID-EV1"' in after
    assert ek_sync.extract(str(source))[0]["attrs"]["data-calendar"] == "Academic"


def test_patch_div_writes_atomically_via_temp_rename(source, tmp_path):
    before_inode = source.stat().st_ino

    ek_sync.patch_source_div(str(source), "ev-1", {"data-uid": "U1"})

    assert source.stat().st_ino != before_inode
    assert not list(source.parent.glob("*.eksync"))


def test_patch_div_is_a_noop_when_nothing_differs(source):
    before = source.read_text(encoding="utf-8")

    assert ek_sync.patch_source_div(str(source), "ev-1", {
        "data-calendar": "Personal"}) is False
    assert source.read_text(encoding="utf-8") == before


def test_patch_div_refuses_an_unknown_or_ambiguous_id(source, tmp_path):
    assert ek_sync.patch_source_div(str(source), "nope", {"data-x": "1"}) is False
    dupe = tmp_path / "dupe.md"
    dupe.write_text('<div class="ek-event" id="d">a</div>\n'
                    '<div class="ek-event" id="d">b</div>\n', encoding="utf-8")
    assert ek_sync.patch_source_div(str(dupe), "d", {"data-x": "1"}) is False


# --------------------------------------------------------------------------
# reverse_events — the drag cases
# --------------------------------------------------------------------------

def test_drag_in_the_same_calendar_moves_both_ends_and_keeps_the_duration(
        source, monkeypatch, emits):
    items = ek_sync.extract(str(source))
    fake_apple(monkeypatch, {"ev-1": [FakeEKEvent("2026-09-08T18:10:00-07:00",
                                                  "2026-09-08T21:10:00-07:00")]})

    blocked = ek_sync.reverse_events([items[0]])

    after = ek_sync.extract(str(source))[0]["attrs"]
    assert after["data-start"] == "2026-09-08T18:10:00-07:00"
    assert after["data-end"] == "2026-09-08T21:10:00-07:00"
    assert after["data-calendar"] == "Personal"
    assert blocked == set()
    log = one(emits, "reverse-update")
    assert log["kind"] == "event" and log["id"] == "ev-1"
    assert log["source_updated"] is True
    assert log["calendar"] == "Personal" and log["uid"] == "UID-EV1"
    assert set(log["changed"]) == {"data-start", "data-end"}
    assert log["changed"]["data-end"]["old"] == "2026-09-08T20:40:00-07:00"
    # in-memory attrs follow, so the forward pass sees the Apple truth
    assert items[0]["attrs"]["data-start"] == "2026-09-08T18:10:00-07:00"


def test_drag_and_resize_changes_start_and_end_independently(
        source, monkeypatch, emits):
    items = ek_sync.extract(str(source))
    fake_apple(monkeypatch, {"ev-1": [FakeEKEvent("2026-09-08T18:10:00-07:00",
                                                  "2026-09-08T22:00:00-07:00")]})

    ek_sync.reverse_events([items[0]])

    after = ek_sync.extract(str(source))[0]["attrs"]
    assert (after["data-start"], after["data-end"]) == (
        "2026-09-08T18:10:00-07:00", "2026-09-08T22:00:00-07:00")


def test_moving_the_event_to_another_calendar_rewrites_data_calendar(
        source, monkeypatch, emits):
    items = ek_sync.extract(str(source))
    fake_apple(monkeypatch, {"ev-1": [FakeEKEvent("2026-09-08T17:40:00-07:00",
                                                  "2026-09-08T20:40:00-07:00",
                                                  calendar="Academic")]})

    ek_sync.reverse_events([items[0]])

    after = ek_sync.extract(str(source))[0]["attrs"]
    assert after["data-calendar"] == "Academic"
    log = one(emits, "reverse-update")
    assert set(log["changed"]) == {"data-calendar"}
    assert log["changed"]["data-calendar"] == {"old": "Personal", "new": "Academic"}


def test_untouched_event_is_reverse_nochange_and_never_rewrites_the_file(
        source, monkeypatch, emits):
    ek_sync.patch_source_div(str(source), "ev-1", {"data-uid": "UID-EV1"})
    items = ek_sync.extract(str(source))
    before = source.read_text(encoding="utf-8")
    fake_apple(monkeypatch, {"ev-1": [FakeEKEvent("2026-09-08T17:40:00-07:00",
                                                  "2026-09-08T20:40:00-07:00")]})

    ek_sync.reverse_events([items[0]])

    assert source.read_text(encoding="utf-8") == before
    log = one(emits, "reverse-nochange")
    assert log["source_updated"] is False and log["changed"] == {}


def test_a_floating_event_is_written_in_the_mac_local_zone_with_its_own_dst(
        source, monkeypatch, emits):
    monkeypatch.setattr(ek_sync, "local_tz_name", lambda: "America/Los_Angeles")
    items = ek_sync.extract(str(source))
    # EventKit reports no timeZone for a floating event; the instant is in PST
    floating = FakeEKEvent("2026-01-15T10:00:00-08:00", "2026-01-15T11:00:00-08:00",
                           tz=None)
    fake_apple(monkeypatch, {"ev-1": [floating]})

    ek_sync.reverse_events([items[0]])

    after = ek_sync.extract(str(source))[0]["attrs"]
    assert after["data-start"] == "2026-01-15T10:00:00-08:00"    # not -07:00
    assert after["data-end"] == "2026-01-15T11:00:00-08:00"


def test_legacy_div_found_by_token_gets_its_uid_backfilled(
        source, monkeypatch, emits):
    items = ek_sync.extract(str(source))
    assert "data-uid" not in items[0]["attrs"]
    fake_apple(monkeypatch, {"ev-1": [FakeEKEvent("2026-09-08T17:40:00-07:00",
                                                  "2026-09-08T20:40:00-07:00")]})

    ek_sync.reverse_events([items[0]])

    assert ek_sync.extract(str(source))[0]["attrs"]["data-uid"] == "UID-EV1"
    assert one(emits, "reverse-nochange")["source_updated"] is True


# --------------------------------------------------------------------------
# reverse_events — UID-first lookup (the route the token scan cannot cover)
# --------------------------------------------------------------------------

def test_an_event_dragged_outside_the_token_scan_window_is_found_by_uid(
        source, monkeypatch, emits):
    """The scan only looks +/-1 year around the divs; the uid has no window."""
    ek_sync.patch_source_div(str(source), "ev-1", {"data-uid": "UID-EV1"})
    items = ek_sync.extract(str(source))
    far = FakeEKEvent("2030-03-01T09:00:00-08:00", "2030-03-01T10:00:00-08:00",
                      calendar="Academic", uid="UID-EV1")
    store = fake_apple(monkeypatch, {}, by_uid={"UID-EV1": far})

    blocked = ek_sync.reverse_events([items[0]])

    assert store.asked == ["UID-EV1"]
    assert blocked == set()
    after = ek_sync.extract(str(source))[0]["attrs"]
    assert after["data-start"] == "2030-03-01T09:00:00-08:00"
    assert after["data-end"] == "2030-03-01T10:00:00-08:00"
    assert after["data-calendar"] == "Academic"
    log = one(emits, "reverse-update")
    assert log["uid"] == "UID-EV1"
    assert not [e for e in emits if e.get("action") == "reverse-missing"]


def test_an_event_whose_token_notes_were_edited_away_is_still_found_by_uid(
        source, monkeypatch, emits):
    """Deleting the ek: line from the notes hides the event from the scan only."""
    ek_sync.patch_source_div(str(source), "ev-1", {"data-uid": "UID-EV1"})
    items = ek_sync.extract(str(source))
    tokenless = FakeEKEvent("2026-09-08T18:10:00-07:00", "2026-09-08T21:10:00-07:00",
                            uid="UID-EV1")
    fake_apple(monkeypatch, {}, by_uid={"UID-EV1": tokenless})

    blocked = ek_sync.reverse_events([items[0]])

    assert blocked == set()
    assert ek_sync.extract(str(source))[0]["attrs"]["data-start"] == \
        "2026-09-08T18:10:00-07:00"
    assert one(emits, "reverse-update")["source_updated"] is True


def test_the_same_event_found_by_both_routes_is_one_hit_not_a_conflict(
        source, monkeypatch, emits):
    """Dedup by Apple identifier: the normal case reaches both routes at once."""
    ek_sync.patch_source_div(str(source), "ev-1", {"data-uid": "UID-EV1"})
    items = ek_sync.extract(str(source))
    ev = FakeEKEvent("2026-09-08T18:10:00-07:00", "2026-09-08T21:10:00-07:00",
                     uid="UID-EV1")
    fake_apple(monkeypatch, {"ev-1": [ev]}, by_uid={"UID-EV1": ev})

    blocked = ek_sync.reverse_events([items[0]])

    assert blocked == set()
    assert not [e for e in emits if e.get("action") == "reverse-conflict"]
    log = one(emits, "reverse-update")
    assert set(log["changed"]) == {"data-start", "data-end"}


def test_two_copies_of_the_event_are_deduped_by_identifier_not_by_object(
        source, monkeypatch, emits):
    """Both routes may hand back distinct objects for the same stored event."""
    ek_sync.patch_source_div(str(source), "ev-1", {"data-uid": "UID-EV1"})
    items = ek_sync.extract(str(source))
    args = ("2026-09-08T18:10:00-07:00", "2026-09-08T21:10:00-07:00")
    fake_apple(monkeypatch, {"ev-1": [FakeEKEvent(*args, uid="UID-EV1")]},
               by_uid={"UID-EV1": FakeEKEvent(*args, uid="UID-EV1")})

    blocked = ek_sync.reverse_events([items[0]])

    assert blocked == set()
    assert not [e for e in emits if e.get("action") == "reverse-conflict"]
    assert one(emits, "reverse-update")["uid"] == "UID-EV1"


def test_uid_and_token_pointing_at_different_events_is_a_conflict(
        source, monkeypatch, emits):
    """A hand-copied event carries the token too; two real events, so: stop."""
    ek_sync.patch_source_div(str(source), "ev-1", {"data-uid": "UID-EV1"})
    items = ek_sync.extract(str(source))
    before = source.read_text(encoding="utf-8")
    fake_apple(monkeypatch,
               {"ev-1": [FakeEKEvent("2026-09-08T19:00:00-07:00",
                                     "2026-09-08T22:00:00-07:00",
                                     calendar="Academic", uid="UID-COPY")]},
               by_uid={"UID-EV1": FakeEKEvent("2026-09-08T18:10:00-07:00",
                                              "2026-09-08T21:10:00-07:00",
                                              calendar="Personal",
                                              uid="UID-EV1")})

    blocked = ek_sync.reverse_events([items[0]])

    assert blocked == {"ev-1"}
    assert source.read_text(encoding="utf-8") == before
    log = one(emits, "reverse-conflict")
    assert sorted(log["uids"]) == ["UID-COPY", "UID-EV1"]
    assert sorted(log["calendars"]) == ["Academic", "Personal"]


def test_a_stale_uid_falls_back_to_the_token_scan_and_is_rewritten(
        source, monkeypatch, emits):
    """UID-first, not UID-only: a dead identifier must not mask a live event."""
    ek_sync.patch_source_div(str(source), "ev-1", {"data-uid": "UID-DEAD"})
    items = ek_sync.extract(str(source))
    fake_apple(monkeypatch,
               {"ev-1": [FakeEKEvent("2026-09-08T18:10:00-07:00",
                                     "2026-09-08T21:10:00-07:00",
                                     uid="UID-LIVE")]},
               by_uid={})

    blocked = ek_sync.reverse_events([items[0]])

    assert blocked == set()
    after = ek_sync.extract(str(source))[0]["attrs"]
    assert after["data-uid"] == "UID-LIVE"
    assert after["data-start"] == "2026-09-08T18:10:00-07:00"
    assert one(emits, "reverse-update")["uid"] == "UID-LIVE"


def test_a_div_with_no_uid_never_asks_apple_for_an_identifier(
        source, monkeypatch, emits):
    items = ek_sync.extract(str(source))
    store = fake_apple(monkeypatch, {}, by_uid={})

    ek_sync.reverse_events([items[0]])

    assert store.asked == []
    assert one(emits, "reverse-missing")["uid"] == ""


def test_a_store_that_raises_on_uid_lookup_is_not_read_as_a_deletion(
        source, monkeypatch, emits):
    """An EventKit error must degrade to the scan, never to "user deleted it"."""
    ek_sync.patch_source_div(str(source), "ev-1", {"data-uid": "UID-EV1"})
    items = ek_sync.extract(str(source))
    fake_apple(monkeypatch, {"ev-1": [FakeEKEvent("2026-09-08T18:10:00-07:00",
                                                  "2026-09-08T21:10:00-07:00")]})
    store, _, _ = ek_sync._ek("events")

    def boom(uid):
        raise RuntimeError("EKEventStore is mid-migration")
    monkeypatch.setattr(store, "calendarItemsWithExternalIdentifier_", boom)

    blocked = ek_sync.reverse_events([items[0]])

    assert blocked == set()
    assert one(emits, "reverse-update")["source_updated"] is True


# --------------------------------------------------------------------------
# reverse_events — missing / conflict / recurring
# --------------------------------------------------------------------------

def test_missing_apple_event_with_a_stored_uid_is_never_recreated(
        source, monkeypatch, emits):
    ek_sync.patch_source_div(str(source), "ev-1", {"data-uid": "UID-EV1"})
    items = ek_sync.extract(str(source))
    before = source.read_text(encoding="utf-8")
    fake_apple(monkeypatch, {})

    blocked = ek_sync.reverse_events([items[0]])

    assert blocked == {"ev-1"}                       # forward must not recreate
    assert source.read_text(encoding="utf-8") == before
    log = one(emits, "reverse-missing")
    assert log["uid"] == "UID-EV1" and log["source_updated"] is False


def test_a_div_that_never_had_a_uid_is_new_and_stays_creatable(
        source, monkeypatch, emits):
    items = ek_sync.extract(str(source))
    fake_apple(monkeypatch, {})

    blocked = ek_sync.reverse_events([items[0]])

    assert blocked == set()
    assert one(emits, "reverse-missing")["uid"] == ""


def test_the_same_token_in_two_calendars_is_a_conflict_and_changes_nothing(
        source, monkeypatch, emits):
    items = ek_sync.extract(str(source))
    before = source.read_text(encoding="utf-8")
    fake_apple(monkeypatch, {"ev-1": [
        FakeEKEvent("2026-09-08T18:10:00-07:00", "2026-09-08T21:10:00-07:00",
                    calendar="Personal", uid="UID-A"),
        FakeEKEvent("2026-09-08T19:00:00-07:00", "2026-09-08T22:00:00-07:00",
                    calendar="Academic", uid="UID-B")]})

    blocked = ek_sync.reverse_events([items[0]])

    assert blocked == {"ev-1"}
    assert source.read_text(encoding="utf-8") == before
    log = one(emits, "reverse-conflict")
    assert sorted(log["calendars"]) == ["Academic", "Personal"]
    assert sorted(log["uids"]) == ["UID-A", "UID-B"]


def test_recurring_divs_are_out_of_scope_and_never_reach_apple(tmp_path, emits):
    f = write(tmp_path / "PLAN.md",
              DIV.format(kind="ek-event", id="lect", title="Lecture",
                         extra=' data-start="2026-09-08T12:00:00-07:00"'
                               ' data-end="2026-09-08T13:00:00-07:00"'
                               ' data-recurrence="FREQ=WEEKLY;BYDAY=MO"'))
    items = ek_sync.extract(str(f))
    before = f.read_text(encoding="utf-8")

    blocked = ek_sync.reverse_events(items)     # no_apple fixture: _ek would raise

    assert blocked == set()                     # forward behaviour unchanged
    assert f.read_text(encoding="utf-8") == before
    assert one(emits, "reverse-skip-recurring")["id"] == "lect"


def test_an_apple_side_series_is_skipped_rather_than_flattened(
        source, monkeypatch, emits):
    items = ek_sync.extract(str(source))
    before = source.read_text(encoding="utf-8")
    fake_apple(monkeypatch, {"ev-1": [FakeEKEvent("2026-09-08T18:10:00-07:00",
                                                  "2026-09-08T21:10:00-07:00",
                                                  recurring=True)]})

    ek_sync.reverse_events([items[0]])

    assert source.read_text(encoding="utf-8") == before
    assert one(emits, "reverse-skip-recurring")["id"] == "ev-1"


def test_a_second_run_after_a_drag_is_a_nochange_no_loop(
        source, monkeypatch, emits):
    apple = {"ev-1": [FakeEKEvent("2026-09-08T18:10:00-07:00",
                                  "2026-09-08T21:10:00-07:00")]}
    fake_apple(monkeypatch, apple)

    ek_sync.reverse_events(ek_sync.extract(str(source)))
    after_first = source.read_text(encoding="utf-8")
    emits.clear()
    ek_sync.reverse_events(ek_sync.extract(str(source)))

    assert source.read_text(encoding="utf-8") == after_first    # byte-stable
    assert one(emits, "reverse-nochange")["source_updated"] is False
    assert not [e for e in emits if e.get("action") == "reverse-update"]


# --------------------------------------------------------------------------
# forward pass: new divs still get created, and the uid is persisted
# --------------------------------------------------------------------------

class FakeStore:
    def __init__(self):
        self.saved = []

    def saveEvent_span_commit_error_(self, ev, span, commit, err):
        self.saved.append(ev)
        return True, None


def test_a_new_div_without_uid_is_created_and_the_uid_is_written_back(
        source, monkeypatch, emits):
    items = ek_sync.extract(str(source))
    store = FakeStore()
    built = FakeEKEvent("2026-09-08T17:40:00-07:00", "2026-09-08T20:40:00-07:00",
                        uid="UID-NEW")
    monkeypatch.setattr(ek_sync, "_ek", lambda entity=None: (store, object(), None))
    monkeypatch.setattr(ek_sync, "_writable_calendars",
                        lambda s, k: {"Personal": FakeCal("Personal")})
    monkeypatch.setattr(ek_sync, "_scan_calendar", lambda s, c, i: ({}, []))
    monkeypatch.setattr(ek_sync, "_build_event", lambda s, k, c, it: built)

    ek_sync.sync_events([items[0]])

    assert store.saved == [built]
    log = one(emits, "create")
    assert log["ok"] is True and log["uid"] == "UID-NEW"
    assert ek_sync.extract(str(source))[0]["attrs"]["data-uid"] == "UID-NEW"
    assert items[0]["attrs"]["data-uid"] == "UID-NEW"


def test_the_forward_pass_never_rewrites_an_event_apple_already_has(
        source, monkeypatch, emits):
    """Calendar authority, structurally: an existing event is skipped, not saved.

    The div here still holds the pre-drag times (reverse ran, found nothing to
    patch, or patched and moved on) -- either way the forward pass must not push
    them back over the user's drag.
    """
    items = ek_sync.extract(str(source))
    store = FakeStore()
    dragged = FakeEKEvent("2026-09-08T18:10:00-07:00", "2026-09-08T21:10:00-07:00",
                          uid="UID-EV1")
    monkeypatch.setattr(ek_sync, "_ek", lambda entity=None: (store, object(), None))
    monkeypatch.setattr(ek_sync, "_writable_calendars",
                        lambda s, k: {"Personal": FakeCal("Personal")})
    monkeypatch.setattr(ek_sync, "_scan_calendar",
                        lambda s, c, i: ({"ev-1": dragged}, []))
    monkeypatch.setattr(ek_sync, "_build_event", boom_build)

    ek_sync.sync_events([items[0]])

    assert store.saved == []                     # nothing written to Apple
    assert one(emits, "skip-exists")["uid"] == "UID-EV1"


def boom_build(*a, **k):
    raise AssertionError("forward pass tried to rebuild an existing event")


def _existing_event_run(source, monkeypatch, apple_event):
    items = ek_sync.extract(str(source))
    store = FakeStore()
    monkeypatch.setattr(ek_sync, "_ek", lambda entity=None: (store, object(), None))
    monkeypatch.setattr(ek_sync, "_writable_calendars",
                        lambda s, k: {"Personal": FakeCal("Personal")})
    monkeypatch.setattr(ek_sync, "_scan_calendar",
                        lambda s, c, i: ({"ev-1": apple_event}, []))
    monkeypatch.setattr(ek_sync, "_build_event", boom_build)
    ek_sync.sync_events([items[0]])
    return items[0], store


def test_a_renamed_div_renames_the_event_the_loop_created_and_only_its_title(
        source, monkeypatch, emits):
    items = ek_sync.extract(str(source))
    owned = FakeEKEvent("2026-09-08T18:10:00-07:00", "2026-09-08T21:10:00-07:00",
                        uid="UID-EV1", title="Old title",
                        notes=ek_sync.event_description(items[0]))

    _, store = _existing_event_run(source, monkeypatch, owned)

    assert store.saved == [owned]
    assert owned.title() == "Tennis final"
    # the user's drag survives: times are never pushed back by a title update
    assert owned.startDate().timeIntervalSince1970() == datetime.datetime.fromisoformat(
        "2026-09-08T18:10:00-07:00").timestamp()
    log = one(emits, "update-title")
    assert log["ok"] is True and log["old"] == "Old title" and log["uid"] == "UID-EV1"


def test_an_adopted_event_is_skipped_even_when_its_title_differs(
        source, monkeypatch, emits):
    items = ek_sync.extract(str(source))
    adopted = FakeEKEvent("2026-09-08T17:40:00-07:00", "2026-09-08T20:40:00-07:00",
                          uid="UID-EV1", title="What the user typed",
                          notes=ek_sync.event_description(items[0]) + "\n\nuser notes")

    _, store = _existing_event_run(source, monkeypatch, adopted)

    assert store.saved == []
    assert adopted.title() == "What the user typed"
    assert one(emits, "skip-exists")["uid"] == "UID-EV1"


def test_main_runs_the_event_reverse_pass_before_the_forward_pass(tree, spy):
    write(tree / "20_Areas/Example_Area/admin/calendar.html",
          DIV.format(kind="ek-event", id="b1", title="B", extra=""))

    ek_sync.main()

    assert [i["attrs"]["id"] for i in spy["reverse_events"][0]] == ["b1"]
    assert spy["order"].index("reverse_events") < spy["order"].index("events")


def test_main_runs_the_forward_completion_after_reverse_and_before_upsert(tree, spy):
    write(tree / "20_Areas/Example_Area/admin/reminder.html",
          DIV.format(kind="ek-reminder", id="done", title="Done",
                     extra=' data-completed="2026-09-10"'),
          DIV.format(kind="ek-reminder", id="open", title="Open", extra=""))

    ek_sync.main()

    o = spy["order"]
    assert o.index("reverse") < o.index("complete") < o.index("reminders")
    # complete_pass sees every reminder div and filters itself; the upsert
    # still only gets the open ones
    assert {i["attrs"]["id"] for i in spy["complete"][0]} == {"done", "open"}
    assert [i["attrs"]["id"] for i in spy["reminders"][0]] == ["open"]


def test_main_does_not_forward_an_event_the_reverse_pass_blocked(tree, spy, monkeypatch):
    write(tree / "20_Areas/Example_Area/admin/calendar.html",
          DIV.format(kind="ek-event", id="gone", title="Gone", extra=""),
          DIV.format(kind="ek-event", id="live", title="Live", extra=""))
    monkeypatch.setattr(ek_sync, "reverse_events", lambda items, **kw: {"gone"})

    ek_sync.main()

    assert [i["attrs"]["id"] for i in spy["events"][0]] == ["live"]


# --------------------------------------------------------------------------
# the ledger filename is authoritative, ids are unique
# --------------------------------------------------------------------------

def led(tmp_path, name, *divs):
    f = tmp_path / "20_Areas/Home/admin" / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("<body>\n" + "\n".join(divs) + "\n</body>\n", encoding="utf-8")
    return f


def test_an_event_in_reminder_html_is_rejected_not_dispatched_on_its_class(
        tmp_path, emits):
    """The filename decides, not the class: no silent sync into the calendar."""
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-event", id="wrong", title="W", extra=""),
            DIV.format(kind="ek-reminder", id="right", title="R", extra=""))

    kept, rejected = ek_sync.validate(ek_sync.extract(str(f)))

    assert [i["attrs"]["id"] for i in kept] == ["right"]
    assert rejected == 1
    bad = one(emits, "wrong-ledger")
    assert bad["id"] == "wrong" and bad["ok"] is False
    assert "calendar.html" in bad["err"]


def test_a_reminder_in_calendar_html_is_rejected_too(tmp_path, emits):
    f = led(tmp_path, "calendar.html",
            DIV.format(kind="ek-reminder", id="wrong", title="W", extra=""))

    kept, rejected = ek_sync.validate(ek_sync.extract(str(f)))

    assert kept == [] and rejected == 1
    assert one(emits, "wrong-ledger")["id"] == "wrong"


def test_one_id_claimed_by_two_ledgers_syncs_neither(tmp_path, emits):
    """Upserts key on the id, so guessing here would push whichever sorted last."""
    a = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="dupe", title="A", extra=""))
    b = tmp_path / "20_Areas/Other/admin/reminder.html"
    b.parent.mkdir(parents=True, exist_ok=True)
    b.write_text(DIV.format(kind="ek-reminder", id="dupe", title="B", extra=""),
                 encoding="utf-8")

    items = ek_sync.extract(str(a)) + ek_sync.extract(str(b))
    kept, rejected = ek_sync.validate(items)

    assert kept == [] and rejected == 2
    clash = one(emits, "duplicate-id")
    assert clash["id"] == "dupe" and len(clash["files"]) == 2


def test_a_file_that_is_not_a_ledger_keeps_both_kinds(tmp_path):
    """Explicit file arguments (a scratch file, a test fixture) are not policed."""
    f = tmp_path / "scratch.html"
    f.write_text(DIV.format(kind="ek-event", id="e", title="E", extra="") +
                 DIV.format(kind="ek-reminder", id="r", title="R", extra=""),
                 encoding="utf-8")

    kept, rejected = ek_sync.validate(ek_sync.extract(str(f)))

    assert sorted(i["attrs"]["id"] for i in kept) == ["e", "r"] and rejected == 0


# --------------------------------------------------------------------------
# data-uid is the cross-machine identifier
# --------------------------------------------------------------------------

def test_item_uid_reads_the_new_attribute():
    assert ek_sync.item_uid({"data-uid": "EXT-1"}) == "EXT-1"


def test_item_uid_takes_only_the_travelling_half_of_a_legacy_value():
    """eventIdentifier was "<store-uuid>:<external>" and the store half is
    per-machine: measured 0/5 across two Macs, while the tail matched 5/5."""
    assert ek_sync.item_uid({"data-event-uid": "STORE-UUID:EXT-1"}) == "EXT-1"


def test_item_uid_is_empty_when_the_div_was_never_created():
    assert ek_sync.item_uid({"id": "x"}) == ""


class FakeItem:
    def __init__(self, ext, event=True):
        self._ext, self._event = ext, event

    def calendarItemExternalIdentifier(self):
        return self._ext

    def eventIdentifier(self):
        if not self._event:
            raise AttributeError("reminders have no eventIdentifier")
        return "STORE:" + self._ext


def test_stamp_uid_writes_the_external_identifier_not_the_composite_one(
        tmp_path, monkeypatch):
    f = led(tmp_path, "calendar.html",
            DIV.format(kind="ek-event", id="e1", title="E", extra=""))
    it = ek_sync.extract(str(f))[0]

    assert ek_sync._stamp_uid(it, FakeItem("EXT-1")) == "EXT-1"

    assert 'data-uid="EXT-1"' in f.read_text(encoding="utf-8")
    assert "STORE:" not in f.read_text(encoding="utf-8")


def test_stamp_uid_leaves_a_legacy_div_alone_rather_than_adding_a_second_uid(
        tmp_path):
    """Stamping the new name beside the old one
    left two uid attributes in a single tag."""
    f = led(tmp_path, "calendar.html",
            DIV.format(kind="ek-event", id="e1", title="E",
                       extra=' data-event-uid="STORE:EXT-1"'))
    it = ek_sync.extract(str(f))[0]

    ek_sync._stamp_uid(it, FakeItem("EXT-1"))

    assert f.read_text(encoding="utf-8").count("uid=") == 1


# --------------------------------------------------------------------------
# deletion is a mark, not a disappearance
# --------------------------------------------------------------------------

class FakeReminder:
    def __init__(self, token, ext="EXT-R", completed=False, title="T"):
        self._n = "ek:%s\nsome/source#%s" % (token, token)
        self._ext, self._done, self._t = ext, completed, title

    def notes(self):
        return self._n

    def isCompleted(self):
        return self._done

    def title(self):
        return self._t

    def calendarItemExternalIdentifier(self):
        return self._ext


class FakeApple:
    """Enough EKEventStore for the delete and orphan passes."""

    def __init__(self, reminders=(), events=()):
        self._rems, self._evs = list(reminders), list(events)
        self.removed = []

    # delete pass
    def removeReminder_commit_error_(self, r, commit, err):
        self.removed.append(r)
        self._rems.remove(r)
        return True, None

    def removeEvent_span_commit_error_(self, ev, span, commit, err):
        self.removed.append(ev)
        self._evs.remove(ev)
        return True, None

    # orphan pass
    def calendarsForEntityType_(self, kind):
        return [FakeCal(ek_sync.LIST_NAME)]

    def predicateForEventsWithStartDate_endDate_calendars_(self, a, b, c):
        return object()

    def eventsMatchingPredicate_(self, pred):
        return list(self._evs)

    def calendarItemsWithExternalIdentifier_(self, uid):
        hits = [i for i in self._rems + self._evs
                if i.calendarItemExternalIdentifier() == uid]
        return hits


def wire_apple(monkeypatch, apple, reminders=()):
    monkeypatch.setattr(ek_sync, "_ek", lambda entity="reminders": (apple, object(), None))
    monkeypatch.setattr(ek_sync, "ensure_list", lambda s, k: FakeCal(ek_sync.LIST_NAME))
    monkeypatch.setattr(ek_sync, "_fetch_all", lambda s, spin, cals: list(reminders))
    monkeypatch.setattr(ek_sync, "_writable_calendars",
                        lambda s, k: {"Personal": FakeCal("Personal")})
    monkeypatch.setattr(ek_sync, "_scan_tokens", lambda s, cals, items: {})


def test_a_reminder_marked_deleted_is_removed_from_apple(tmp_path, monkeypatch, emits):
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="drop", title="D",
                       extra=' data-uid="EXT-R" data-deleted="2026-09-09"'))
    items = ek_sync.extract(str(f))
    victim = FakeReminder("drop")
    apple = FakeApple(reminders=[victim])
    wire_apple(monkeypatch, apple, reminders=[victim])

    skipped = ek_sync.delete_pass(items)

    assert apple.removed == [victim]
    assert skipped == {"drop"}
    assert one(emits, "delete")["ok"] is True


def test_deleting_something_apple_no_longer_has_is_reported_not_an_error(
        tmp_path, monkeypatch, emits):
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="drop", title="D",
                       extra=' data-uid="EXT-R" data-deleted="2026-09-09"'))
    apple = FakeApple()
    wire_apple(monkeypatch, apple)

    assert ek_sync.delete_pass(ek_sync.extract(str(f))) == {"drop"}
    assert apple.removed == []
    assert one(emits, "delete-gone")["ok"] is True


def test_the_ledger_row_survives_deletion_so_the_account_stays_complete(
        tmp_path, monkeypatch):
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="drop", title="D",
                       extra=' data-uid="EXT-R" data-deleted="2026-09-09"'))
    wire_apple(monkeypatch, FakeApple())

    ek_sync.delete_pass(ek_sync.extract(str(f)))

    after = f.read_text(encoding="utf-8")
    assert 'id="drop"' in after                 # the row stays: it is the account
    assert 'data-deleted="2026-09-09"' in after


def test_an_unmarked_div_is_never_deleted(tmp_path, monkeypatch, emits):
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="keep", title="K", extra=""),
            DIV.format(kind="ek-reminder", id="blank", title="B",
                       extra=' data-deleted=""'))
    apple = FakeApple(reminders=[FakeReminder("keep"), FakeReminder("blank")])
    wire_apple(monkeypatch, apple, reminders=list(apple._rems))

    assert ek_sync.delete_pass(ek_sync.extract(str(f))) == set()
    assert apple.removed == [] and emits == []


def test_main_skips_the_forward_pass_for_a_deleted_id(tree, spy):
    write(tree / "20_Areas/Home/admin/reminder.html",
          DIV.format(kind="ek-reminder", id="gone", title="G",
                     extra=' data-deleted="2026-09-09"'),
          DIV.format(kind="ek-reminder", id="live", title="L", extra=""))
    ek_sync.main()

    # spy stubs delete_pass to return an empty set, so both survive; what this
    # pins is that main consults it at all, before the forward passes run
    assert [i["attrs"]["id"] for i in spy["delete"][0]] == ["gone", "live"]
    assert spy["order"].index("delete") < spy["order"].index("reminders")


# --------------------------------------------------------------------------
# an Apple item nothing claims gets said out loud
# --------------------------------------------------------------------------

def test_an_apple_reminder_no_ledger_claims_is_reported(monkeypatch, emits):
    stray = FakeReminder("vanished", title="Call the office")
    wire_apple(monkeypatch, FakeApple(reminders=[stray]), reminders=[stray])

    assert ek_sync.orphan_report({"something-else"}) == 1

    o = one(emits, "orphan")
    assert o["id"] == "vanished" and o["ok"] is False
    assert o["title"] == "Call the office"


def test_a_claimed_reminder_is_not_an_orphan(monkeypatch, emits):
    known = FakeReminder("mine")
    wire_apple(monkeypatch, FakeApple(reminders=[known]), reminders=[known])

    assert ek_sync.orphan_report({"mine"}) == 0
    assert emits == []


def test_a_rejected_or_deleted_div_still_counts_as_claimed(monkeypatch, emits):
    """One fault should raise one alarm: wrong-ledger / delete already logged."""
    r = FakeReminder("rejected-elsewhere")
    wire_apple(monkeypatch, FakeApple(reminders=[r]), reminders=[r])

    assert ek_sync.orphan_report({"rejected-elsewhere"}) == 0
    assert emits == []


def test_orphans_are_reported_never_removed(monkeypatch, emits):
    """The usual cause is a ledger falling out of the scan set; deleting the
    user's reminders on that guess would be the worst possible answer."""
    stray = FakeReminder("vanished")
    apple = FakeApple(reminders=[stray])
    wire_apple(monkeypatch, apple, reminders=[stray])

    ek_sync.orphan_report(set())

    assert apple.removed == []


def test_a_completed_reminder_still_gets_its_uid_backfilled(tmp_path, monkeypatch):
    """The forward pass only sees open items, so without a backfill a ticked-off
    row keeps an empty uid -- and empty is supposed to mean "Apple never got it"."""
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="done", title="D",
                       extra=' data-completed="2026-09-01"'))
    items = ek_sync.extract(str(f))
    apple = FakeReminder("done", ext="EXT-DONE", completed=True)
    wire_apple(monkeypatch, FakeApple(reminders=[apple]), reminders=[apple])

    ek_sync.reverse_pass(items)

    assert 'data-uid="EXT-DONE"' in f.read_text(encoding="utf-8")


def test_completion_writes_back_when_the_div_has_no_data_completed(
        tmp_path, monkeypatch):
    """A reminder div written without data-completed="" was
    ticked off in Apple and never written back (source_updated:false forever)."""
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="bare", title="B", extra=""))
    apple = FakeReminder("bare", ext="EXT-B", completed=True)
    apple.completionDate = lambda: None
    wire_apple(monkeypatch, FakeApple(reminders=[apple]), reminders=[apple])

    done = ek_sync.reverse_pass(ek_sync.extract(str(f)))

    text = f.read_text(encoding="utf-8")
    assert "bare" in done
    assert re.search(r'data-completed="\d{4}-\d{2}-\d{2}"', text)


def test_completion_still_fills_an_empty_data_completed(tmp_path, monkeypatch):
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="empty", title="E",
                       extra=' data-completed=""'))
    apple = FakeReminder("empty", ext="EXT-E", completed=True)
    apple.completionDate = lambda: None
    wire_apple(monkeypatch, FakeApple(reminders=[apple]), reminders=[apple])

    ek_sync.reverse_pass(ek_sync.extract(str(f)))

    text = f.read_text(encoding="utf-8")
    assert 'data-completed=""' not in text
    assert text.count("data-completed=") == 1


def test_backfilling_a_uid_does_not_reopen_a_completed_row(tmp_path, monkeypatch):
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="done", title="D",
                       extra=' data-completed="2026-09-01"'))
    apple = FakeReminder("done", ext="EXT-DONE", completed=True)
    wire_apple(monkeypatch, FakeApple(reminders=[apple]), reminders=[apple])

    ek_sync.reverse_pass(ek_sync.extract(str(f)))

    assert 'data-completed="2026-09-01"' in f.read_text(encoding="utf-8")


def test_a_removed_row_is_settled_so_it_stops_reporting_every_run(
        tmp_path, monkeypatch, emits):
    """Without this a deleted row logs delete-gone for ever; clearing the uid
    records "Apple does not have this", which is what an empty uid means."""
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="drop", title="D",
                       extra=' data-uid="EXT-R" data-deleted="2026-09-09"'))
    victim = FakeReminder("drop", ext="EXT-R")
    wire_apple(monkeypatch, FakeApple(reminders=[victim]), reminders=[victim])

    ek_sync.delete_pass(ek_sync.extract(str(f)))

    assert 'data-uid=""' in f.read_text(encoding="utf-8")

    emits.clear()
    wire_apple(monkeypatch, FakeApple())
    assert ek_sync.delete_pass(ek_sync.extract(str(f))) == {"drop"}
    assert emits == []                          # silent the second time round


def test_an_all_day_event_with_a_stale_uid_is_deleted_by_its_token(
        tmp_path, monkeypatch, emits):
    """It has no data-end; the token scan used to give up and the row was
    settled as delete-gone with the event still in Calendar."""
    f = led(tmp_path, "calendar.html",
            DIV.format(kind="ek-event", id="drop", title="D",
                       extra=' data-start="2026-09-08" data-uid="STALE"'
                             ' data-deleted="2026-09-09"'))
    scan = ek_sync._scan_tokens
    victim = FakeReminder("drop", ext="EXT-NEW")
    victim.eventIdentifier = lambda: "E1"
    victim.startDate = lambda: types.SimpleNamespace(
        timeIntervalSince1970=lambda: 1788850800.0)
    apple = FakeApple(events=[victim])
    wire_apple(monkeypatch, apple)
    monkeypatch.setattr(ek_sync, "_scan_tokens", scan)

    ek_sync.delete_pass(ek_sync.extract(str(f)))

    assert apple.removed == [victim]
    assert one(emits, "delete")["ok"] is True


def test_a_settled_row_is_still_kept_out_of_the_forward_pass(tmp_path, monkeypatch):
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="drop", title="D",
                       extra=' data-uid="" data-deleted="2026-09-09"'))
    wire_apple(monkeypatch, FakeApple())

    assert ek_sync.delete_pass(ek_sync.extract(str(f))) == {"drop"}


# --------------------------------------------------------------------------
# event title updates: an existing event the loop created follows
# its div's title; adopted hand-made events and recurring series never do
# --------------------------------------------------------------------------

def _event_item(title="EX101 Lecture 2: Computer Networks", extra=None,
                source="/Users/someone/Documents/10_Projects/2026_Course_EX101/admin/calendar.html"):
    attrs = {"id": "ex101-lecture-20260826",
             "data-start": "2026-08-26T12:00:00-07:00",
             "data-end": "2026-08-26T13:50:00-07:00"}
    attrs.update(extra or {})
    return {"kind": "ek-event", "attrs": attrs, "title": title, "source": source}


def test_a_loop_owned_event_gets_the_new_div_title():
    it = _event_item()
    notes = ek_sync.event_description(it)
    assert ek_sync.title_to_push(it, "EX101 Lecture", notes, False) == \
        "EX101 Lecture 2: Computer Networks"


def test_an_unchanged_title_is_left_alone():
    it = _event_item()
    notes = ek_sync.event_description(it)
    assert ek_sync.title_to_push(it, "EX101 Lecture 2: Computer Networks", notes, False) is None


def test_an_adopted_event_keeps_the_title_the_user_wrote():
    it = _event_item()
    notes = ek_sync.event_description(it) + "\n\nZoom link the user pasted"
    assert ek_sync.title_to_push(it, "Call with the advisor", notes, False) is None


@pytest.mark.parametrize("apple_rules, div_extra", [
    (True, None),
    (False, {"data-recurrence": "FREQ=WEEKLY;BYDAY=MO,WE"}),
])
def test_a_recurring_event_title_is_never_pushed(apple_rules, div_extra):
    it = _event_item(extra=div_extra)
    notes = ek_sync.event_description(it)
    assert ek_sync.title_to_push(it, "EX101 Lecture", notes, apple_rules) is None


def test_notes_that_only_differ_in_line_endings_still_count_as_owned():
    it = _event_item()
    notes = ek_sync.event_description(it).replace("\n", "\r\n") + "\n"
    assert ek_sync.title_to_push(it, "EX101 Lecture", notes, False) is not None


def test_the_pushed_title_carries_the_project_prefix_like_a_new_event():
    it = _event_item(title="Lecture 2: Computer Networks")
    notes = ek_sync.event_description(it)
    assert ek_sync.title_to_push(it, "old", notes, False) == "[EX101] Lecture 2: Computer Networks"


# --------------------------------------------------------------------------
# title vs body: the title is the text before the div's first
# child element; paragraphs under it are the body and never reach Apple
# --------------------------------------------------------------------------

def _parse(html):
    p = ek_sync.EkParser()
    p.feed(html)
    return p.items


def test_paragraphs_under_the_title_are_body_not_title():
    items = _parse('''<div class="ek-event" id="a" data-start="x">
  EX101 Lecture 1: Course Introduction
  <p>First class today.</p>
  <p>Second paragraph.</p>
</div>''')
    assert [i["title"] for i in items] == ["EX101 Lecture 1: Course Introduction"]


def test_bare_text_after_the_body_starts_is_not_title_either():
    items = _parse('<div class="ek-event" id="a">Title<p>body</p> trailing words</div>')
    assert items[0]["title"] == "Title"


def test_an_unclosed_paragraph_does_not_swallow_the_next_div():
    items = _parse('<div class="ek-event" id="a">First<p>open paragraph</div>'
                   '<div class="ek-event" id="b">Second</div>')
    assert [(i["attrs"]["id"], i["title"]) for i in items] == [("a", "First"), ("b", "Second")]


def test_a_nested_div_in_the_body_still_closes_at_the_right_place():
    items = _parse('<div class="ek-reminder" id="a">Do it<div><p>x</p></div></div>'
                   '<div class="ek-reminder" id="b">Next</div>')
    assert [(i["attrs"]["id"], i["title"]) for i in items] == [("a", "Do it"), ("b", "Next")]


# --------------------------------------------------------------------------
# body -> Calendar notes, and day-only records
# --------------------------------------------------------------------------

def test_the_body_becomes_plain_paragraphs():
    items = _parse('<div class="ek-event" id="a">T<p>First paragraph.</p>\n  <p>Second\n  line.</p>'
                   '<p>x<br>y</p></div>')
    assert items[0]["body"] == "First paragraph.\n\nSecond line.\n\nx\ny"


def test_a_div_without_children_has_an_empty_body():
    assert _parse('<div class="ek-event" id="a">Just a title</div>')[0]["body"] == ""


def _with_body(body="First paragraph.\n\nSecond paragraph.", **kw):
    it = _event_item(**kw)
    it["body"] = body
    return it


def test_a_body_is_added_as_the_loops_block_under_the_header():
    it = _with_body()
    header = ek_sync.event_description(it)
    got = ek_sync.notes_to_push(it, header, False)
    assert got == header + "\n\n" + ek_sync.NOTES_BLOCK_START + "\nFirst paragraph.\n\nSecond paragraph.\n" + ek_sync.NOTES_BLOCK_END


def test_text_the_user_wrote_in_the_notes_is_kept_when_the_block_is_added():
    it = _with_body()
    apple = ek_sync.event_description(it) + "\n\nZoom link the user pasted"
    got = ek_sync.notes_to_push(it, apple, False)
    assert got.startswith(apple + "\n\n" + ek_sync.NOTES_BLOCK_START)


def test_an_older_block_is_replaced_not_duplicated():
    old = _with_body("First paragraph.")
    new = _with_body("First paragraph.\n\nAn added paragraph.")
    apple = ek_sync.event_notes(old)
    got = ek_sync.notes_to_push(new, apple, False)
    assert got == ek_sync.event_notes(new)
    assert got.count(ek_sync.NOTES_BLOCK_START) == 1


def test_notes_already_current_are_left_alone():
    it = _with_body()
    assert ek_sync.notes_to_push(it, ek_sync.event_notes(it), False) is None


def test_notes_of_a_recurring_event_are_never_pushed():
    it = _with_body()
    assert ek_sync.notes_to_push(it, ek_sync.event_description(it), True) is None


def test_the_title_still_follows_the_div_once_a_block_is_in_the_notes():
    it = _with_body()
    assert ek_sync.title_to_push(it, "EX101 Lecture", ek_sync.event_notes(it), False) == \
        "EX101 Lecture 2: Computer Networks"


@pytest.mark.parametrize("start, record", [
    ("2026-09", True),
    ("2026-09-12", False),                    # all-day
    ("2026-09-12T10:00:00-07:00", False), ("", False),
])
def test_only_a_bare_month_makes_a_record(start, record):
    it = {"kind": "ek-event", "attrs": {"id": "r", "data-start": start}}
    assert ek_sync.is_record_only(it) is record


@pytest.mark.parametrize("start, all_day", [
    ("2026-09-12", True), ("2026-09", False),
    ("2026-09-12T10:00:00-07:00", False), ("", False),
])
def test_only_a_bare_date_is_an_all_day_event(start, all_day):
    it = {"kind": "ek-event", "attrs": {"id": "r", "data-start": start}}
    assert ek_sync.is_all_day(it) is all_day


def test_a_reminder_is_never_a_record():
    assert ek_sync.is_record_only({"kind": "ek-reminder", "attrs": {"data-start": "2026-09"}}) is False


def test_main_sends_day_only_records_to_apple_and_keeps_month_only_back(tree, spy):
    write(tree / "20_Areas/Example_Area/admin/calendar.html",
          DIV.format(kind="ek-event", id="day1", title="Day summary",
                     extra=' data-start="2026-09-12"'),
          DIV.format(kind="ek-event", id="mon1", title="Month summary",
                     extra=' data-start="2026-09"'),
          DIV.format(kind="ek-event", id="ev1", title="Dinner",
                     extra=' data-start="2026-09-12T19:00:00-07:00" data-end="2026-09-12T20:00:00-07:00"'))

    ek_sync.main()

    assert [i["attrs"]["id"] for i in spy["events"][0]] == ["day1", "ev1"]
    assert [i["attrs"]["id"] for i in spy["reverse_events"][0]] == ["day1", "ev1"]
    assert [i["attrs"]["id"] for i in spy["delete"][0]] == ["day1", "ev1"]
    assert spy["emits"][-1]["records"] == 1


def test_an_all_day_event_reports_back_as_a_bare_date_with_no_end():
    ev = FakeEKEvent("2026-09-12T00:00:00-07:00", "2026-09-12T00:00:00-07:00",
                     all_day=True)
    actual = ek_sync.event_actual(ev)
    assert actual["data-start"] == "2026-09-12"
    assert actual["data-end"] is None


def test_the_reverse_pass_never_grows_a_data_end_on_an_all_day_record():
    ev = FakeEKEvent("2026-09-12T00:00:00-07:00", "2026-09-12T00:00:00-07:00",
                     all_day=True)
    attrs = {"id": "day1", "data-start": "2026-09-12"}
    assert ek_sync.event_reverse_changes(attrs, ek_sync.event_actual(ev)) == {}


def test_an_all_day_record_dragged_to_another_day_is_adopted_as_a_bare_date():
    ev = FakeEKEvent("2026-09-14T00:00:00-07:00", "2026-09-14T00:00:00-07:00",
                     all_day=True)
    attrs = {"id": "day1", "data-start": "2026-09-12"}
    changed = ek_sync.event_reverse_changes(attrs, ek_sync.event_actual(ev))
    assert changed == {"data-start": {"old": "2026-09-12", "new": "2026-09-14"}}


def test_an_all_day_record_gets_no_alarm_unless_the_div_asks_for_one():
    assert ek_sync.event_alarm_offsets({}, all_day=True) == []
    assert ek_sync.event_alarm_offsets({}) == [0]
    assert ek_sync.event_alarm_offsets(
        {"data-alarms": '[{"relativeOffset": -3600}]'}, all_day=True) == [-3600]


def test_a_new_body_on_an_existing_event_updates_its_notes_in_one_save(
        tmp_path, monkeypatch, emits):
    f = tmp_path / "20_Areas/Example_Area/admin/calendar.html"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text('<div class="ek-event" id="ev-1" data-start="2026-09-08T17:40:00-07:00" '
                 'data-end="2026-09-08T20:40:00-07:00" data-calendar="Personal">'
                 'Tennis final\n  <p>Great match.</p></div>', encoding="utf-8")
    item = ek_sync.extract(str(f))[0]
    apple = FakeEKEvent("2026-09-08T17:40:00-07:00", "2026-09-08T20:40:00-07:00", uid="UID-EV1",
                        title="Tennis final", notes=ek_sync.event_description(item))
    apple.setNotes_ = lambda n: setattr(apple, "_notes", n)
    store = FakeStore()
    monkeypatch.setattr(ek_sync, "_ek", lambda entity=None: (store, object(), None))
    monkeypatch.setattr(ek_sync, "_writable_calendars",
                        lambda s, k: {"Personal": FakeCal("Personal")})
    monkeypatch.setattr(ek_sync, "_scan_calendar", lambda s, c, i: ({"ev-1": apple}, []))
    monkeypatch.setattr(ek_sync, "_build_event", boom_build)

    ek_sync.sync_events([item])

    assert store.saved == [apple]
    assert apple.title() == "Tennis final"
    assert apple.notes().endswith(ek_sync.NOTES_BLOCK_START + "\nGreat match.\n" + ek_sync.NOTES_BLOCK_END)
    assert one(emits, "update-notes")["ok"] is True
    assert not [e for e in emits if e.get("action") == "update-title"]


# --------------------------------------------------------------------------
# run modes + the push lock
# --------------------------------------------------------------------------
# The two halves have separate triggers: Apple -> ledger runs on a timer (a
# phone tick has no agent behind it), ledger -> Apple is fired by the agent
# that just wrote the divs. --push additionally lets the ledger win on
# the event fields the reverse half owns, which is the only way a bulk
# correction of old records can reach Apple at all.

def test_parse_args_defaults_to_a_full_run_with_the_given_files():
    assert ek_sync.parse_args([]) == ("full", [])
    assert ek_sync.parse_args(["a.html"]) == ("full", ["a.html"])


@pytest.mark.parametrize("flag,mode", [
    ("--reverse-only", "reverse"), ("--push", "push"),
    ("--lock", "lock"), ("--unlock", "unlock"),
])
def test_parse_args_takes_the_mode_out_of_the_file_list(flag, mode):
    assert ek_sync.parse_args([flag, "a.html"]) == (mode, ["a.html"])


def test_parse_args_refuses_two_modes_rather_than_picking_one():
    with pytest.raises(SystemExit, match="pick one mode"):
        ek_sync.parse_args(["--push", "--reverse-only"])


def test_parse_args_refuses_an_option_it_does_not_know():
    """A typo'd flag must not be silently scanned as a file path."""
    with pytest.raises(SystemExit, match="unknown option"):
        ek_sync.parse_args(["--reverse"])


def test_lock_is_taken_and_released(tmp_path):
    assert ek_sync.lock_age() is None
    ek_sync.take_lock()
    assert ek_sync.lock_age() < 5
    assert ek_sync.drop_lock() is True
    assert ek_sync.lock_age() is None


def _one_reminder(tree):
    return write(tree / "20_Areas/Example_Area/admin/reminder.html",
                 DIV.format(kind="ek-reminder", id="r1", title="T", extra=""))


def test_a_held_lock_stops_the_reverse_run_before_it_reads_apple(tree, spy,
                                                                 monkeypatch):
    """The whole point: a bulk edit in flight is never read over."""
    _one_reminder(tree)
    ek_sync.take_lock()
    monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--reverse-only"])

    ek_sync.main()

    assert spy["order"] == []
    assert spy["emits"][-1]["run"] == "skip-locked"


def test_a_held_lock_stops_the_full_run_too(tree, spy, monkeypatch):
    _one_reminder(tree)
    ek_sync.take_lock()

    ek_sync.main()

    assert spy["order"] == []
    assert spy["emits"][-1]["run"] == "skip-locked"


def test_a_stale_lock_does_not_freeze_the_reverse_half_forever(tree, spy,
                                                               monkeypatch):
    _one_reminder(tree)
    ek_sync.take_lock()
    os.utime(ek_sync.LOCK_PATH,
             (0, time.time() - ek_sync.LOCK_TTL - 60))
    monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--reverse-only"])

    ek_sync.main()

    assert spy["order"] == ["reverse", "reverse_events"]


def test_reverse_only_runs_neither_half_of_the_forward_pass(tree, spy,
                                                            monkeypatch):
    _one_reminder(tree)
    monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--reverse-only"])

    ek_sync.main()

    assert spy["order"] == ["reverse", "reverse_events"]
    assert spy["emits"][-1]["mode"] == "reverse"


def test_reverse_only_leaves_a_retired_div_to_the_push_half(tree, spy,
                                                            monkeypatch):
    """data-deleted removes the Apple item, which is a ledger -> Apple move."""
    write(tree / "20_Areas/Example_Area/admin/reminder.html",
          DIV.format(kind="ek-reminder", id="gone", title="T",
                     extra=' data-deleted="2026-09-17"'),
          DIV.format(kind="ek-reminder", id="live", title="T", extra=""))
    monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--reverse-only"])

    ek_sync.main()

    assert [i["attrs"]["id"] for i in spy["reverse"][0]] == ["live"]


def test_push_does_not_read_apple_into_the_ledger(tree, spy, monkeypatch):
    _one_reminder(tree)
    monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--push"])

    ek_sync.main()

    assert "reverse" not in spy["order"]            # no completion backfill
    assert spy["order"] == ["delete", "complete", "reverse_events",
                            "reminders", "events", "orphan"]
    assert spy["reverse_events:kw"][0] == {"write_back": False}
    assert spy["events:kw"][0] == {"push": True}


def test_push_leaves_a_lock_taken_by_hand_alone(tree, spy, monkeypatch):
    """Someone holding --lock for a hand edit keeps it through other pushes;
    the run lock already keeps a push and a reverse run apart."""
    _one_reminder(tree)
    ek_sync.take_lock()
    monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--push"])

    ek_sync.main()

    assert ek_sync.lock_age() is not None


def test_push_with_confirmed_state_holds_only_the_written_ids(tree, spy,
                                                              monkeypatch):
    _one_reminder(tree)
    ek_sync.settle_pending({}, set(), set())
    ek_sync.mark_pending(["r9"])
    monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--push"])

    ek_sync.main()

    assert spy["reverse_events:kw"][0] == {"hold": {"r9"}}
    assert spy["events:kw"][0] == {"push": {"r9"}}


def test_lock_mode_only_touches_the_lock(tree, spy, monkeypatch):
    _one_reminder(tree)
    monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--lock"])

    ek_sync.main()

    assert spy["order"] == []
    assert ek_sync.lock_age() is not None
    assert spy["emits"][-1]["run"] == "lock"

    monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--unlock"])
    ek_sync.main()
    assert ek_sync.lock_age() is None
    assert spy["emits"][-1]["was_held"] is True


# --------------------------------------------------------------------------
# --push: the ledger wins on an event that already exists
# --------------------------------------------------------------------------
# The reverse pass gives the Calendar UI authority over start/end/calendar precisely so a
# drag is never undone. That makes a bulk correction of old records impossible
# by hand-editing the ledger, which is what --push exists for: the same fields,
# the other way, and only when a human deliberately asks for it.

def _div(source, idx=0):
    return ek_sync.extract(str(source))[idx]


def test_push_changes_is_empty_when_apple_already_says_what_the_div_says(source):
    it = _div(source)
    same = FakeEKEvent("2026-09-08T17:40:00-07:00", "2026-09-08T20:40:00-07:00",
                       alarms=[FakeAlarm(offset=0)])
    assert ek_sync.event_push_changes(it, same) == {}


def test_push_changes_reports_the_time_the_ledger_moved(source):
    it = _div(source)
    dragged = FakeEKEvent("2026-09-08T18:10:00-07:00", "2026-09-08T21:10:00-07:00",
                          alarms=[FakeAlarm(offset=0)])
    changed = ek_sync.event_push_changes(it, dragged)
    assert set(changed) == {"data-start", "data-end"}
    assert changed["data-start"]["new"] == "2026-09-08T17:40:00-07:00"
    assert changed["data-start"]["old"] == "2026-09-08T18:10:00-07:00"


def test_push_changes_reports_a_location_and_an_alarm(source):
    it = _div(source)
    it["attrs"]["data-structuredlocation"] = json.dumps(
        {"title": "Example Cafe", "address": "1 Example Street"})
    ev = FakeEKEvent("2026-09-08T17:40:00-07:00", "2026-09-08T20:40:00-07:00",
                     location="", alarms=[FakeAlarm(offset=-1800)])
    changed = ek_sync.event_push_changes(it, ev)
    assert changed["data-structuredlocation"]["new"] == \
        "Example Cafe\n1 Example Street"
    assert changed["data-alarms"] == {"old": [-1800], "new": [0]}


def test_push_clears_a_location_the_ledger_does_not_name(source):
    """A hand-written address is never legal, so "absent" cannot mean "keep"."""
    ev = FakeEKEvent("2026-09-08T17:40:00-07:00", "2026-09-08T20:40:00-07:00",
                     location="Somewhere someone typed", alarms=[FakeAlarm(offset=0)])
    changed = ek_sync.event_push_changes(_div(source), ev)
    assert changed["data-structuredlocation"]["new"] is None


def test_notes_are_loop_owned_reads_through_the_video_call_and_notes_blocks(source):
    it = _div(source)
    assert ek_sync.notes_are_loop_owned(ek_sync.event_description(it))
    assert ek_sync.notes_are_loop_owned(ek_sync.event_notes(it))
    assert not ek_sync.notes_are_loop_owned(
        ek_sync.event_description(it) + "\n\nwhat the user typed here")


def _push_run(source, monkeypatch, apple_event, tokened=None, cross=None,
              calendars=("Personal",)):
    items = ek_sync.extract(str(source))
    store = FakeStore()
    monkeypatch.setattr(ek_sync, "_ek",
                        lambda entity=None: (store, FakeEventKit, None))
    monkeypatch.setattr(ek_sync, "_writable_calendars",
                        lambda s, k: {n: FakeCal(n) for n in calendars})
    monkeypatch.setattr(ek_sync, "_scan_calendar",
                        lambda s, c, i: (
                            {"ev-1": apple_event} if tokened is None else tokened, []))
    monkeypatch.setattr(ek_sync, "_scan_tokens", lambda s, c, i: cross or {})
    monkeypatch.setattr(ek_sync, "_build_event", boom_build)
    ek_sync.sync_events([items[0]], push=True)
    return items[0], store


def test_push_writes_the_ledgers_times_onto_the_event(source, monkeypatch, emits):
    dragged = FakeEKEvent("2026-09-08T18:10:00-07:00", "2026-09-08T21:10:00-07:00",
                          uid="UID-EV1", alarms=[FakeAlarm(offset=0)],
                          title="Tennis final",
                          notes=ek_sync.event_description(_div(source)))

    _, store = _push_run(source, monkeypatch, dragged)

    assert store.saved == [dragged]
    assert dragged.startDate().timeIntervalSince1970() == \
        datetime.datetime.fromisoformat("2026-09-08T17:40:00-07:00").timestamp()
    log = one(emits, "push-update")
    assert log["ok"] is True and set(log["changed"]) == {"data-start", "data-end"}


def test_push_sets_both_ends_when_apple_still_has_the_event_all_day(
        source, monkeypatch, emits):
    ev = FakeEKEvent("2026-09-08T00:00:00-07:00", "2026-09-08T23:59:59-07:00",
                     uid="UID-EV1", alarms=[FakeAlarm(offset=0)], all_day=True,
                     title="Tennis final",
                     notes=ek_sync.event_description(_div(source)))

    _push_run(source, monkeypatch, ev)

    assert ev.isAllDay() is False
    assert ev.startDate().timeIntervalSince1970() == \
        datetime.datetime.fromisoformat("2026-09-08T17:40:00-07:00").timestamp()
    assert ev.endDate().timeIntervalSince1970() == \
        datetime.datetime.fromisoformat("2026-09-08T20:40:00-07:00").timestamp()
    assert set(one(emits, "push-update")["changed"]) >= {"data-start", "data-end"}


def test_push_rewrites_the_alarms_from_the_div(source, monkeypatch, emits):
    ev = FakeEKEvent("2026-09-08T17:40:00-07:00", "2026-09-08T20:40:00-07:00",
                     uid="UID-EV1", title="Tennis final",
                     notes=ek_sync.event_description(_div(source)),
                     alarms=[FakeAlarm(offset=-1800), FakeAlarm(offset=-3600)])

    _push_run(source, monkeypatch, ev)

    assert [a.relativeOffset() for a in ev.alarms()] == [0]
    assert one(emits, "push-update")["changed"]["data-alarms"]["new"] == [0]


def test_push_moves_the_event_back_to_the_calendar_the_ledger_names(
        source, monkeypatch, emits):
    """Without the cross-calendar scan this would build a second copy."""
    moved = FakeEKEvent("2026-09-08T17:40:00-07:00", "2026-09-08T20:40:00-07:00",
                        calendar="Academic", uid="UID-EV1",
                        title="Tennis final", alarms=[FakeAlarm(offset=0)],
                        notes=ek_sync.event_description(_div(source)))

    _, store = _push_run(source, monkeypatch, moved, tokened={},
                         cross={"ev-1": [moved]},
                         calendars=ek_sync.ALLOWED_CALENDARS)

    assert store.saved == [moved]                  # moved, not duplicated
    assert moved.calendar().title() == "Personal"
    assert one(emits, "push-update")["changed"]["data-calendar"]["new"] == "Personal"


def test_push_sends_a_changed_video_call_through_the_notes(source, monkeypatch,
                                                           emits):
    """notes_to_push only ever replaces the notes block, so only --push can."""
    items = ek_sync.extract(str(source))
    stale = dict(items[0], attrs=dict(items[0]["attrs"],
                                      **{"data-video-call": "https://example.com/old"}))
    ev = FakeEKEvent("2026-09-08T17:40:00-07:00", "2026-09-08T20:40:00-07:00",
                     uid="UID-EV1", title="Tennis final",
                     notes=ek_sync.event_description(stale),
                     alarms=[FakeAlarm(offset=0)])

    _push_run(source, monkeypatch, ev)

    assert "https://example.com/live" in ev.notes()
    assert "example.com/old" not in ev.notes()
    assert one(emits, "update-notes")["ok"] is True


def test_push_leaves_an_adopted_hand_made_event_alone_and_says_so(
        source, monkeypatch, emits):
    """The adopt rule promised the user's own time, alarms and location stay."""
    items = ek_sync.extract(str(source))
    mine = FakeEKEvent("2026-09-08T18:10:00-07:00", "2026-09-08T21:10:00-07:00",
                       uid="UID-EV1", title="my own title",
                       notes=ek_sync.event_description(items[0]) + "\n\nmy own note",
                       location="where I said", alarms=[FakeAlarm(offset=-900)])

    _, store = _push_run(source, monkeypatch, mine)

    assert store.saved == []
    assert mine.title() == "my own title" and mine.location() == "where I said"
    assert set(one(emits, "push-skip-adopted")["changed"]) == {
        "data-start", "data-end", "data-structuredlocation", "data-alarms"}


def test_push_moves_an_adopted_event_the_ledger_took_over(
        source, monkeypatch, emits):
    """data-takeover: the owner agreed the ledger may set time and place of
    this hand-made event; the user's own title and note still stay."""
    items = ek_sync.extract(str(source))
    src = source.read_text()
    source.write_text(src.replace('id="%s"' % items[0]["attrs"]["id"],
                                  'id="%s" data-takeover="2026-12-16"'
                                  % items[0]["attrs"]["id"], 1))
    items = ek_sync.extract(str(source))
    mine = FakeEKEvent("2026-09-08T18:10:00-07:00", "2026-09-08T21:10:00-07:00",
                       uid="UID-EV1", title="my own title",
                       notes=ek_sync.event_description(items[0]) + "\n\nmy own note",
                       location="where I said", alarms=[FakeAlarm(offset=-900)])

    _, store = _push_run(source, monkeypatch, mine)

    assert store.saved
    assert not [e for e in emits if e.get("action") == "push-skip-adopted"]
    assert mine.startDate().timeIntervalSince1970() == \
        datetime.datetime.fromisoformat(items[0]["attrs"]["data-start"]).timestamp()
    assert mine.title() == "my own title"
    assert "my own note" in mine.notes()


def test_an_ordinary_run_pushes_none_of_this(source, monkeypatch, emits):
    """The reverse-pass guarantee, restated as a test: only --push may overrule a drag."""
    dragged = FakeEKEvent("2026-09-08T18:10:00-07:00", "2026-09-08T21:10:00-07:00",
                          uid="UID-EV1", title="Tennis final",
                          notes=ek_sync.event_description(
                              ek_sync.extract(str(source))[0]),
                          alarms=[FakeAlarm(offset=-1800)])

    _existing_event_run(source, monkeypatch, dragged)

    assert dragged.startDate().timeIntervalSince1970() == \
        datetime.datetime.fromisoformat("2026-09-08T18:10:00-07:00").timestamp()
    assert [a.relativeOffset() for a in dragged.alarms()] == [-1800]
    assert not [e for e in emits if e.get("action") == "push-update"]


def test_push_holds_the_reverse_pass_instead_of_pulling_apple_into_the_div(
        source, monkeypatch, emits):
    """--push still scans Apple, but for blocking only — it writes nothing back."""
    items = ek_sync.extract(str(source))
    before = source.read_text(encoding="utf-8")
    fake_apple(monkeypatch, {"ev-1": [FakeEKEvent("2026-09-08T18:10:00-07:00",
                                                  "2026-09-08T21:10:00-07:00")]})

    blocked = ek_sync.reverse_events([items[0]], write_back=False)

    assert source.read_text(encoding="utf-8") == before
    assert items[0]["attrs"]["data-start"] == "2026-09-08T17:40:00-07:00"
    assert blocked == set()
    log = one(emits, "reverse-hold")
    assert log["source_updated"] is False
    assert set(log["would_adopt"]) == {"data-start", "data-end"}
    assert not [e for e in emits if e.get("action") == "reverse-update"]


def test_push_still_refuses_to_resurrect_an_event_deleted_in_calendar(
        source, monkeypatch, emits):
    """The one thing the scan must keep doing when nothing is written back."""
    ek_sync.patch_source_div(str(source), "ev-1", {"data-uid": "UID-EV1"})
    items = ek_sync.extract(str(source))
    fake_apple(monkeypatch, {})                     # Apple no longer has it

    blocked = ek_sync.reverse_events([items[0]], write_back=False)

    assert blocked == {"ev-1"}
    assert one(emits, "reverse-missing")["uid"] == "UID-EV1"


def test_the_scan_window_covers_an_all_day_record_that_has_no_end():
    """Regression: an all-day record has no data-end and must not KeyError."""
    items = [{"attrs": {"id": "day1", "data-start": "2026-09-12"}}]
    lo, hi = ek_sync.scan_span(items, pad=0)
    assert lo == hi == ek_sync._ts("2026-09-12")


def test_the_scan_window_spans_a_mixed_batch():
    items = [{"attrs": {"id": "day1", "data-start": "2026-09-12"}},
             {"attrs": {"id": "ev1", "data-start": "2026-09-14T19:00:00-07:00",
                        "data-end": "2026-09-14T20:00:00-07:00"}}]
    lo, hi = ek_sync.scan_span(items, pad=0)
    assert lo == ek_sync._ts("2026-09-12")
    assert hi == ek_sync._ts("2026-09-14T20:00:00-07:00")


# --------------------------------------------------------------------------
# A record can run across several days (the seat-cover job spanned 09-19..09-23).
# Before this, data-end was read on the timed branch only: an all-day div
# carrying one was built as a single day and no comparison ever noticed, so the
# band silently collapsed. Both ends are inclusive, as EventKit has them.

@pytest.mark.parametrize("end, parsed", [
    ("2026-09-23", "2026-09-23"), ("", None), (None, None),
    ("2026-09", None), ("2026-09-23T10:00:00-07:00", None),
])
def test_only_a_bare_date_is_an_all_day_band_end(end, parsed):
    assert ek_sync.all_day_end({"data-end": end} if end is not None else {}) == parsed


def test_a_multi_day_all_day_event_reports_both_bare_dates():
    ev = FakeEKEvent("2026-09-19T00:00:00-07:00", "2026-09-23T00:00:00-07:00",
                     all_day=True)
    actual = ek_sync.event_actual(ev)
    assert actual["data-start"] == "2026-09-19"
    assert actual["data-end"] == "2026-09-23"


def test_a_band_apple_already_agrees_with_is_not_churned():
    ev = FakeEKEvent("2026-09-19T00:00:00-07:00", "2026-09-23T00:00:00-07:00",
                     all_day=True)
    attrs = {"id": "b", "data-start": "2026-09-19", "data-end": "2026-09-23"}
    assert ek_sync.event_reverse_changes(attrs, ek_sync.event_actual(ev)) == {}


def test_a_band_stretched_in_the_calendar_is_adopted_as_a_bare_date():
    ev = FakeEKEvent("2026-09-19T00:00:00-07:00", "2026-09-25T00:00:00-07:00",
                     all_day=True)
    attrs = {"id": "b", "data-start": "2026-09-19", "data-end": "2026-09-23"}
    changed = ek_sync.event_reverse_changes(attrs, ek_sync.event_actual(ev))
    assert changed == {"data-end": {"old": "2026-09-23", "new": "2026-09-25"}}


def test_the_reverse_pass_never_writes_the_string_none_into_a_shrunk_band():
    """set_tag_attrs cannot delete an attribute, so None must never be emitted."""
    ev = FakeEKEvent("2026-09-19T00:00:00-07:00", "2026-09-19T00:00:00-07:00",
                     all_day=True)
    attrs = {"id": "b", "data-start": "2026-09-19", "data-end": "2026-09-23"}
    changed = ek_sync.event_reverse_changes(attrs, ek_sync.event_actual(ev))
    assert changed == {"data-end": {"old": "2026-09-23", "new": "2026-09-19"}}


@pytest.mark.parametrize("day", ["2026-09-19", "2026-09-25"])
def test_a_band_shrunk_to_one_day_round_trips_and_then_stays_quiet(day):
    """In place or moved, the div ends on its start day, and
    neither direction finds anything to do afterwards."""
    ev = FakeEKEvent(day + "T00:00:00-07:00", day + "T00:00:00-07:00",
                     all_day=True, alarms=[])
    attrs = {"id": "b", "data-start": "2026-09-19", "data-end": "2026-09-23"}
    changed = ek_sync.event_reverse_changes(attrs, ek_sync.event_actual(ev))
    attrs.update({k: v["new"] for k, v in changed.items()})
    assert attrs["data-start"] == day and attrs["data-end"] == day
    assert ek_sync.event_reverse_changes(attrs, ek_sync.event_actual(ev)) == {}
    it = {"kind": "ek-event", "source": "s", "attrs": attrs}
    assert ek_sync.event_push_changes(it, ev) == {}


def test_push_reports_a_band_apple_has_collapsed_to_one_day():
    it = {"kind": "ek-event", "source": "s",
          "attrs": {"id": "b", "data-start": "2026-09-19",
                    "data-end": "2026-09-23"}}
    ev = FakeEKEvent("2026-09-19T00:00:00-07:00", "2026-09-19T00:00:00-07:00",
                     all_day=True, alarms=[])
    changed = ek_sync.event_push_changes(it, ev)
    assert changed["data-start"]["new"] == "2026-09-19"
    assert changed["data-end"] == {"old": None, "new": "2026-09-23"}


def test_push_turns_an_all_day_record_into_the_timed_event_the_div_now_says():
    """A record re-timed in the ledger kept Apple's all-day end."""
    it = {"kind": "ek-event", "source": "s",
          "attrs": {"id": "t", "data-start": "2026-09-27T01:16:00-07:00",
                    "data-end": "2026-09-27T02:57:00-07:00", "data-alarms": "[]"}}
    ev = FakeEKEvent("2026-09-27T00:00:00-07:00", "2026-09-27T23:59:59-07:00",
                     all_day=True, alarms=[])
    changed = ek_sync.event_push_changes(it, ev)
    assert changed["data-start"] == {"old": "2026-09-27",
                                     "new": "2026-09-27T01:16:00-07:00"}
    assert changed["data-end"] == {"old": None,
                                   "new": "2026-09-27T02:57:00-07:00"}


def test_push_is_quiet_when_apple_already_has_the_whole_band():
    it = {"kind": "ek-event", "source": "s",
          "attrs": {"id": "b", "data-start": "2026-09-19",
                    "data-end": "2026-09-23"}}
    ev = FakeEKEvent("2026-09-19T00:00:00-07:00", "2026-09-23T00:00:00-07:00",
                     all_day=True, alarms=[])
    assert ek_sync.event_push_changes(it, ev) == {}


def test_the_scan_window_reaches_the_far_end_of_a_band():
    items = [{"kind": "ek-event", "attrs": {"id": "b", "data-start": "2026-09-19",
                                            "data-end": "2026-09-23"}}]
    lo, hi = ek_sync.scan_span(items, pad=0)
    assert hi == ek_sync._ts("2026-09-23")


# --------------------------------------------------------------------------
# EventKit's four-year predicate cap: every date query is sliced
# --------------------------------------------------------------------------

import types

YEAR = 365 * 86400


class SlicedEvent:
    def __init__(self, ident, start, notes=""):
        self._id, self._start, self._notes = ident, start, notes

    def eventIdentifier(self):
        return self._id

    def startDate(self):
        return types.SimpleNamespace(timeIntervalSince1970=lambda: self._start)

    def endDate(self):
        return types.SimpleNamespace(timeIntervalSince1970=lambda: self._start + 3600)

    def notes(self):
        return self._notes

    def hasRecurrenceRules(self):
        return False

    def isAllDay(self):
        return False


class CappedStore:
    """An EKEventStore that behaves like the real one: a window longer than
    four years silently answers only its first four years."""

    def __init__(self, events):
        self._evs = list(events)
        self.windows = []

    def predicateForEventsWithStartDate_endDate_calendars_(self, a, b, cals):
        lo, hi = a.timeIntervalSince1970(), b.timeIntervalSince1970()
        self.windows.append((lo, hi))
        return (lo, min(hi, lo + 4 * YEAR))

    def eventsMatchingPredicate_(self, pred):
        lo, hi = pred
        return [e for e in self._evs if lo <= e._start <= hi]


def _nsdate_free(monkeypatch):
    """_events_between imports NSDate; give it an epoch-carrying stand-in."""
    import types as _t
    fake = _t.SimpleNamespace(dateWithTimeIntervalSince1970_=lambda t: _t.SimpleNamespace(
        timeIntervalSince1970=lambda: t))
    monkeypatch.setitem(sys.modules, "Foundation", _t.SimpleNamespace(NSDate=fake))


def test_events_between_sees_past_the_four_year_cap(monkeypatch):
    _nsdate_free(monkeypatch)
    t0 = 1_600_000_000
    far = SlicedEvent("FAR", t0 + int(4.5 * YEAR), notes="ek:far")
    near = SlicedEvent("NEAR", t0 + 10, notes="ek:near")
    store = CappedStore([near, far])

    got = ek_sync._events_between(store, [object()], t0, t0 + 5 * YEAR)

    assert {e.eventIdentifier() for e in got} == {"NEAR", "FAR"}
    assert all(hi - lo <= ek_sync._EK_QUERY_SLICE for lo, hi in store.windows)
    assert store.windows[0][0] == t0 and store.windows[-1][1] == t0 + 5 * YEAR


def test_events_between_dedupes_an_event_returned_by_two_slices(monkeypatch):
    _nsdate_free(monkeypatch)
    t0 = 1_600_000_000
    edge = SlicedEvent("EDGE", t0 + ek_sync._EK_QUERY_SLICE, notes="ek:edge")
    store = CappedStore([edge])          # start == slice boundary: in both

    got = ek_sync._events_between(store, [object()], t0, t0 + 2 * ek_sync._EK_QUERY_SLICE)

    assert [e.eventIdentifier() for e in got] == ["EDGE"]


def test_scan_calendar_finds_a_div_four_years_after_the_oldest_one(monkeypatch):
    """The duplicate storm: a 2023 div in the same calendar put a
    2026-11 event past EventKit's cut, so the push rebuilt it every run."""
    _nsdate_free(monkeypatch)
    old = {"attrs": {"id": "old", "data-start": "2023-10-28T10:00:00-07:00",
                     "data-end": "2023-10-28T11:00:00-07:00"}}
    new = {"attrs": {"id": "new", "data-start": "2026-11-05T22:00:00-08:00",
                     "data-end": "2026-11-05T23:28:00-08:00"}}
    ev = SlicedEvent("X", ek_sync._ts(new["attrs"]["data-start"]), notes="ek:new")
    store = CappedStore([ev])

    tokened, plain = ek_sync._scan_calendar(store, object(), [old, new])

    assert "new" in tokened and plain == []


def test_the_forward_push_finds_its_event_by_uid_when_the_token_scan_is_blind(
        tmp_path, monkeypatch, emits):
    """Same storm, second guard: a div that already stores Apple's identifier
    is looked up by it before the scan -- blind scan or not, no second copy."""
    f = tmp_path / "20_Areas/Example_Area/admin/calendar.html"
    f.parent.mkdir(parents=True)
    f.write_text(EVENT_SOURCE.replace('id="ev-1"', 'id="ev-1" data-uid="UID-EV1"'),
                 encoding="utf-8")
    items = ek_sync.extract(str(f))
    apple = FakeEKEvent("2026-09-08T17:40:00-07:00", "2026-09-08T20:40:00-07:00",
                        uid="UID-EV1", title=ek_sync.event_title(items[0]),
                        notes=ek_sync.event_notes(items[0]))

    class Store(FakeStore):
        def calendarItemsWithExternalIdentifier_(self, uid):
            return [apple] if uid == "UID-EV1" else []
    store = Store()
    monkeypatch.setattr(ek_sync, "_ek", lambda entity=None: (store, object(), None))
    monkeypatch.setattr(ek_sync, "_writable_calendars",
                        lambda s, k: {"Personal": FakeCal("Personal")})
    monkeypatch.setattr(ek_sync, "_scan_calendar", lambda s, c, i: ({}, []))
    monkeypatch.setattr(ek_sync, "_scan_tokens", lambda s, c, i: {})
    monkeypatch.setattr(ek_sync, "_build_event", boom_build)

    ek_sync.sync_events([items[0]])

    assert store.saved == []
    assert one(emits, "skip-exists")["uid"] == "UID-EV1"


class _SlowFetchStore:
    """Answers the first fetch never and the second one at once."""
    def __init__(self, answer_on):
        self.calls, self.answer_on = 0, answer_on

    def predicateForRemindersInCalendars_(self, cals):
        return object()

    def fetchRemindersMatchingPredicate_completion_(self, pred, cb):
        self.calls += 1
        if self.calls >= self.answer_on:
            cb(["r1", "r2"])


def test_fetch_retries_once_after_a_cold_timeout(monkeypatch):
    monkeypatch.setattr(ek_sync, "emit", lambda o: None)
    store = _SlowFetchStore(answer_on=2)
    got = ek_sync._fetch_all(store, lambda ev, t: ev.is_set(), [])
    assert got == ["r1", "r2"] and store.calls == 2


def test_fetch_gives_up_after_the_retry(monkeypatch):
    monkeypatch.setattr(ek_sync, "emit", lambda o: None)
    store = _SlowFetchStore(answer_on=99)
    with pytest.raises(SystemExit, match="Timed out fetching reminders"):
        ek_sync._fetch_all(store, lambda ev, t: ev.is_set(), [])
    assert store.calls == len(ek_sync.FETCH_TRIES)


# --------------------------------------------------------------------------
# data-list: a reminder may name one of the allowed Reminders lists
# --------------------------------------------------------------------------

class ListReminder:
    """An EKReminder that remembers which list it is in."""

    def __init__(self, token=None, cal=None):
        self._n = "ek:%s\nsrc#%s" % (token, token) if token else ""
        self._cal, self._t = cal, ""

    def notes(self):
        return self._n

    def setNotes_(self, n):
        self._n = n

    def setTitle_(self, t):
        self._t = t

    def calendar(self):
        return self._cal

    def setCalendar_(self, c):
        self._cal = c

    def alarms(self):
        return []

    def dueDateComponents(self):
        return None

    def isCompleted(self):
        return False

    def creationDate(self):
        return None

    def calendarItemExternalIdentifier(self):
        return "EXT-L"


class ListStore:
    def __init__(self, names):
        self.cals = [FakeCal(n) for n in names]
        self.saved = []
        self.removed, self.remove_ok = [], True

    def calendarsForEntityType_(self, kind):
        return list(self.cals)

    def saveReminder_commit_error_(self, r, commit, err):
        self.saved.append(r)
        return True, None

    def removeReminder_commit_error_(self, r, commit, err):
        self.removed.append(r)
        return self.remove_ok, ("boom" if not self.remove_ok else None)


def wire_lists(monkeypatch, store, existing=()):
    made = []

    def new(_store):
        made.append(ListReminder())
        return made[-1]

    kit = types.SimpleNamespace(EKReminder=types.SimpleNamespace(
        reminderWithEventStore_=new))
    asked = []
    monkeypatch.setattr(ek_sync, "_ek", lambda entity="reminders": (store, kit, None))
    monkeypatch.setattr(ek_sync, "ensure_list", lambda s, k: next(
        c for c in s.cals if c.title() == ek_sync.LIST_NAME))
    monkeypatch.setattr(ek_sync, "_fetch_all", lambda s, spin, cals: (
        asked.append([c.title() for c in cals]), list(existing))[1])
    monkeypatch.setattr(ek_sync, "_stamp_uid", lambda it, obj: "EXT-L")
    monkeypatch.setitem(sys.modules, "Foundation",
                        types.SimpleNamespace(NSDateComponents=None))
    return made, asked


def rem_item(tmp_path, extra=""):
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="buy", title="Buy", extra=extra))
    return ek_sync.extract(str(f))


class DatedReminder(ListReminder):
    """Stateful EventKit boundary double; the real sync loop runs unchanged."""

    def __init__(self, token, cal):
        super().__init__(token, cal)
        self.due = {"year": 2026, "month": 12, "day": 28}
        self.due_writes = []
        self._alarms = [_FakeAlarm(offset=0)]
        self.removed_alarms = []

    def setDueDateComponents_(self, due):
        self.due = due
        self.due_writes.append(due)

    def alarms(self):
        return list(self._alarms)

    def removeAlarm_(self, alarm):
        self._alarms.remove(alarm)
        self.removed_alarms.append(alarm)


def test_explicit_null_due_clears_existing_due_with_explicit_empty_alarms(
        tmp_path, monkeypatch, emits):
    store = ListStore(["Orbit Test"])
    old = DatedReminder("buy", store.cals[0])
    alarm = old.alarms()[0]
    made, _ = wire_lists(monkeypatch, store, existing=[old])
    items = rem_item(tmp_path, ' data-due="null" data-alarms="[]"')

    ek_sync.sync_reminders(items)

    assert old.due is None
    assert old.due_writes == [None]
    assert old.alarms() == []
    assert old.removed_alarms == [alarm]
    assert store.saved == [old] and made == []
    assert one(emits, "update")["ok"] is True

    # Repeating the explicit request never rewrites already-empty alarms.
    ek_sync.sync_reminders(items)
    assert old.due is None and old.removed_alarms == [alarm]
    assert store.saved == [old, old] and made == []


@pytest.mark.parametrize("due_attr", ["", ' data-due="{}"',
                                    ' data-due="false"', ' data-due="0"',
                                    ' data-due="[]"'])
def test_non_null_or_omitted_due_preserves_existing_due(
        tmp_path, monkeypatch, emits, due_attr):
    store = ListStore(["Orbit Test"])
    old = DatedReminder("buy", store.cals[0])
    original_due, original_alarms = old.due, old.alarms()
    wire_lists(monkeypatch, store, existing=[old])

    ek_sync.sync_reminders(rem_item(
        tmp_path, due_attr + ' data-alarms=\'[{"relativeOffset":0}]\''))

    assert old.due is original_due and old.due_writes == []
    assert old.alarms() == original_alarms and old.removed_alarms == []
    assert store.saved == [old] and one(emits, "update")["ok"] is True


def test_explicit_null_due_does_not_override_explicit_alarms(
        tmp_path, monkeypatch, emits):
    store = ListStore(["Orbit Test"])
    old = DatedReminder("buy", store.cals[0])
    original_alarms = old.alarms()
    wire_lists(monkeypatch, store, existing=[old])

    ek_sync.sync_reminders(rem_item(
        tmp_path, ' data-due="null" data-alarms=\'[{"relativeOffset":0}]\''))

    assert old.due is None
    assert old.alarms() == original_alarms and old.removed_alarms == []
    assert store.saved == [old] and one(emits, "update")["ok"] is True


def test_omitted_due_preserves_legacy_omitted_alarm_behavior(
        tmp_path, monkeypatch, emits):
    store = ListStore(["Orbit Test"])
    old = DatedReminder("buy", store.cals[0])
    original_due = old.due
    wire_lists(monkeypatch, store, existing=[old])

    ek_sync.sync_reminders(rem_item(tmp_path))

    assert old.due is original_due and old.due_writes == []
    # The existing alarm sync treats omitted data-alarms as an empty list.
    assert old.alarms() == []
    assert store.saved == [old] and one(emits, "update")["ok"] is True


@pytest.mark.parametrize("clock", [{}, {"hour": 9}, {"hour": 9, "minute": 30}])
def test_due_components_still_set_a_date(tmp_path, monkeypatch, emits, clock):
    class Components:
        @classmethod
        def alloc(cls):
            return cls()

        def init(self):
            self.values = {}
            return self

        def setYear_(self, value):
            self.values["year"] = value

        def setMonth_(self, value):
            self.values["month"] = value

        def setDay_(self, value):
            self.values["day"] = value

        def setHour_(self, value):
            self.values["hour"] = value

        def setMinute_(self, value):
            self.values["minute"] = value

    store = ListStore(["Orbit Test"])
    old = DatedReminder("buy", store.cals[0])
    wire_lists(monkeypatch, store, existing=[old])
    monkeypatch.setitem(sys.modules, "Foundation",
                        types.SimpleNamespace(NSDateComponents=Components))
    due = {"year": 2027, "month": 1, "day": 4, **clock}

    ek_sync.sync_reminders(rem_item(
        tmp_path, " data-due='" + json.dumps(due) + "' data-alarms='[]'"))

    expected = dict(due)
    if "hour" in clock:
        expected.setdefault("minute", 0)
    assert old.due.values == expected
    assert store.saved == [old] and one(emits, "update")["ok"] is True


def test_reminder_lists_finds_only_allowed_lists_that_exist():
    store = ListStore(["Other", "Shared", "Shared", "Orbit Test"])
    got = ek_sync.reminder_lists(store)
    assert sorted(got) == ["Orbit Test", "Shared"]
    assert got["Shared"] is store.cals[1]          # the first of two namesakes


def test_a_new_reminder_goes_to_the_list_its_div_names(tmp_path, monkeypatch, emits):
    store = ListStore(["Orbit Test", "Shared"])
    made, asked = wire_lists(monkeypatch, store)

    ek_sync.sync_reminders(rem_item(tmp_path, ' data-list="Shared"'))

    assert made[0].calendar().title() == "Shared"
    assert asked == [["Orbit Test", "Shared"]]     # every allowed list is searched
    assert one(emits, "create")["list"] == "Shared"


def test_a_new_reminder_without_data_list_goes_to_the_default_list(
        tmp_path, monkeypatch, emits):
    store = ListStore(["Orbit Test", "Shared"])
    made, _ = wire_lists(monkeypatch, store)

    ek_sync.sync_reminders(rem_item(tmp_path))

    assert made[0].calendar().title() == "Orbit Test"
    assert "list" not in one(emits, "create")


def test_setting_data_list_moves_the_existing_reminder(tmp_path, monkeypatch, emits):
    store = ListStore(["Orbit Test", "Shared"])
    old = ListReminder("buy", store.cals[0])
    made, _ = wire_lists(monkeypatch, store, existing=[old])

    ek_sync.sync_reminders(rem_item(tmp_path, ' data-list="Shared"'))

    # EventKit cannot re-home a saved reminder: the old one is removed and a
    # new one is made in the named list
    assert store.removed == [old] and old.calendar().title() == "Orbit Test"
    assert len(made) == 1 and made[0].calendar().title() == "Shared"
    assert store.saved == made and made[0].notes().startswith("ek:buy")
    assert one(emits, "update")["moved"] == {"old": "Orbit Test", "new": "Shared"}


def test_a_move_that_cannot_remove_the_old_copy_creates_nothing(
        tmp_path, monkeypatch, emits):
    store = ListStore(["Orbit Test", "Shared"])
    store.remove_ok = False
    old = ListReminder("buy", store.cals[0])
    made, _ = wire_lists(monkeypatch, store, existing=[old])

    ek_sync.sync_reminders(rem_item(tmp_path, ' data-list="Shared"'))

    assert made == [] and store.saved == []
    assert one(emits, "update")["ok"] is False


def test_a_reminder_the_user_moved_is_left_alone_without_data_list(
        tmp_path, monkeypatch, emits):
    """Found in another allowed list: updated there, not duplicated, not moved back."""
    store = ListStore(["Orbit Test", "Shared"])
    old = ListReminder("buy", store.cals[1])
    made, _ = wire_lists(monkeypatch, store, existing=[old])

    ek_sync.sync_reminders(rem_item(tmp_path))

    assert made == [] and old.calendar().title() == "Shared"
    assert "moved" not in one(emits, "update")


@pytest.mark.parametrize("name,why", [("Shared", "does not exist"),
                                      ("Nope", "is not in reminder_list")])
def test_a_missing_or_unlisted_list_writes_nothing(
        tmp_path, monkeypatch, emits, name, why):
    store = ListStore(["Orbit Test"])              # "Shared" was never made
    made, _ = wire_lists(monkeypatch, store)

    ek_sync.sync_reminders(rem_item(tmp_path, ' data-list="%s"' % name))

    out = one(emits, "create")
    assert made == [] and store.saved == []
    assert out["ok"] is False and why in out["err"]


def test_other_machine_never_syncs(monkeypatch, capsys):
    """The code reaches every machine through the cloud folder; only the sync
    host may run the loop."""
    monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--push"])
    monkeypatch.setattr(ek_sync.CFG, "sync_host", "some-other-host")
    monkeypatch.delenv("EK_SYNC_FORCE", raising=False)
    monkeypatch.setattr(ek_sync, "_run", lambda *a: pytest.fail("ran"))
    ek_sync.main()
    assert "skip-not-sync-host" in capsys.readouterr().out


@pytest.mark.parametrize("exc,run", [(RuntimeError("boom"), "crash"),
                                     (SystemExit("bad"), "fail")])
def test_fail_and_crash_lines_name_the_mode(tree, spy, monkeypatch, exc, run):
    """The health check judges pushes by themselves; it needs the mode."""
    _one_reminder(tree)
    monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--push"])

    def die(*a, **k):
        raise exc
    monkeypatch.setattr(ek_sync, "_run", die)

    with pytest.raises(SystemExit):
        ek_sync.entry()
    last = spy["emits"][-1]
    assert last["run"] == run and last["mode"] == "push"


# --------------------------------------------------------------------------
# one unreadable div is one error line, never the end of the push
# --------------------------------------------------------------------------

def test_a_reminder_with_a_bad_due_is_reported_and_the_next_one_still_syncs(
        tmp_path, monkeypatch, emits):
    f = led(tmp_path, "reminder.html",
            DIV.format(kind="ek-reminder", id="bad", title="Bad",
                       extra=' data-due="2026-12-18"'),
            DIV.format(kind="ek-reminder", id="good", title="Good", extra=""))
    store = ListStore(["Orbit Test"])
    wire_lists(monkeypatch, store)

    ek_sync.sync_reminders(ek_sync.extract(str(f)))

    assert one(emits, "error-invalid")["id"] == "bad"
    assert one(emits, "create")["id"] == "good"


def test_an_event_with_a_bad_date_is_reported_and_the_others_still_sync(
        tmp_path, monkeypatch, emits):
    f = led(tmp_path, "calendar.html",
            DIV.format(kind="ek-event", id="bad", title="Bad",
                       extra=' data-start="2026-02-30T10:00:00-08:00"'
                             ' data-end="2026-02-30T11:00:00-08:00"'),
            DIV.format(kind="ek-event", id="good", title="Good",
                       extra=' data-start="2026-12-20T10:00:00-08:00"'
                             ' data-end="2026-12-20T11:00:00-08:00"'))
    store = FakeStore()
    built = FakeEKEvent("2026-12-20T10:00:00-08:00", "2026-12-20T11:00:00-08:00",
                        uid="UID-NEW")
    monkeypatch.setattr(ek_sync, "_ek", lambda entity=None: (store, object(), None))
    monkeypatch.setattr(ek_sync, "_writable_calendars",
                        lambda s, k: {"Personal": FakeCal("Personal")})
    monkeypatch.setattr(ek_sync, "_events_between", lambda *a: [])
    monkeypatch.setattr(ek_sync, "_build_event", lambda s, k, c, it: built)
    monkeypatch.setattr(ek_sync, "_stamp_uid", lambda it, obj: "UID-NEW")

    ek_sync.sync_events(ek_sync.extract(str(f)))

    assert one(emits, "error-invalid")["id"] == "bad"
    assert one(emits, "create")["id"] == "good"


def test_an_existing_event_with_bad_alarms_is_one_error_line(
        source, monkeypatch, emits):
    s = source.read_text(encoding="utf-8").replace(
        '[{"relativeOffset":0}]', '[{"relativeOffset":"x"}]')
    source.write_text(s, encoding="utf-8")
    ev = FakeEKEvent("2026-09-08T17:40:00-07:00", "2026-09-08T20:40:00-07:00",
                     uid="UID-EV1", title="Tennis final",
                     notes=ek_sync.event_description(_div(source)))

    _push_run(source, monkeypatch, ev)

    assert one(emits, "error-invalid")["id"] == "ev-1"


# --------------------------------------------------------------------------
# A deleted id with several copies in Calendar
# --------------------------------------------------------------------------

def _copy(eid, ext, notes=None):
    ev = FakeReminder(eid, ext=ext)
    ev.eventIdentifier = lambda: ext
    if notes is not None:
        ev.notes = lambda: notes
    return ev


def test_every_copy_of_a_deleted_event_is_removed(tmp_path, monkeypatch, emits):
    f = led(tmp_path, "calendar.html",
            DIV.format(kind="ek-event", id="drop", title="D",
                       extra=' data-start="2026-09-08" data-uid="STALE"'
                             ' data-deleted="2026-09-09"'))
    a, b = _copy("drop", "E1"), _copy("drop", "E2")
    apple = FakeApple(events=[a, b])
    wire_apple(monkeypatch, apple)
    monkeypatch.setattr(ek_sync, "_scan_tokens",
                        lambda s, cals, items: {"drop": [a, b]})

    ek_sync.delete_pass(ek_sync.extract(str(f)))

    assert sorted(e.eventIdentifier() for e in apple.removed) == ["E1", "E2"]
    assert one(emits, "delete")["ok"] is True
    assert 'data-uid=""' in f.read_text(encoding="utf-8")


def test_a_copy_that_cannot_be_removed_keeps_the_uid_and_fails(
        tmp_path, monkeypatch, emits):
    f = led(tmp_path, "calendar.html",
            DIV.format(kind="ek-event", id="drop", title="D",
                       extra=' data-start="2026-09-08" data-uid="STALE"'
                             ' data-deleted="2026-09-09"'))
    a, b = _copy("drop", "E1"), _copy("drop", "E2")
    apple = FakeApple(events=[a, b])
    real = apple.removeEvent_span_commit_error_
    apple.removeEvent_span_commit_error_ = lambda ev, *r: (
        (False, "locked") if ev is b else real(ev, *r))
    wire_apple(monkeypatch, apple)
    monkeypatch.setattr(ek_sync, "_scan_tokens",
                        lambda s, cals, items: {"drop": [a, b]})

    ek_sync.delete_pass(ek_sync.extract(str(f)))

    assert one(emits, "delete-fail")["ok"] is False
    assert 'data-uid="STALE"' in f.read_text(encoding="utf-8")


def test_another_users_copy_is_never_removed(tmp_path, monkeypatch, emits):
    f = led(tmp_path, "calendar.html",
            DIV.format(kind="ek-event", id="drop", title="D",
                       extra=' data-start="2026-09-08" data-uid="STALE"'
                             ' data-deleted="2026-09-09"'))
    theirs = _copy("drop", "E9", notes="ek:drop\n/Users/someoneelse/x.html#drop")
    apple = FakeApple(events=[theirs])
    wire_apple(monkeypatch, apple)
    monkeypatch.setattr(ek_sync, "_scan_tokens",
                        lambda s, cals, items: {"drop": [theirs]})

    ek_sync.delete_pass(ek_sync.extract(str(f)))

    assert apple.removed == []


def test_a_move_never_loses_a_tick_made_on_the_phone(tmp_path, monkeypatch, emits):
    """Ticked in the old list, not read back yet: keep the tick."""
    store = ListStore(["Orbit Test", "Shared"])
    old = ListReminder("buy", store.cals[0])
    old.isCompleted = lambda: True
    old.completionDate = lambda: FakeDate("2026-12-15T10:00:00-08:00")
    made, _ = wire_lists(monkeypatch, store, existing=[old])
    items = rem_item(tmp_path, ' data-list="Shared"')

    ek_sync.sync_reminders(items)

    assert store.removed == [] and made == []
    assert 'data-completed="2026-12-15"' in open(items[0]["source"]).read()
    assert one(emits, "completed")["id"] == "buy"


# --------------------------------------------------------------------------
# A reminder that vanished from Apple is reported, not remade
# --------------------------------------------------------------------------

def test_a_reminder_deleted_on_the_phone_is_reported_not_recreated(
        tmp_path, monkeypatch, emits):
    store = ListStore(["Orbit Test"])
    made, _ = wire_lists(monkeypatch, store)

    ek_sync.sync_reminders(rem_item(tmp_path, ' data-uid="EXT-GONE"'))

    assert made == [] and store.saved == []
    line = one(emits, "reminder-missing")
    assert line["ok"] is False and line["uid"] == "EXT-GONE"


def test_a_reminder_whose_token_was_edited_away_is_found_by_uid(
        tmp_path, monkeypatch, emits):
    store = ListStore(["Orbit Test"])
    mine = ListReminder(None, store.cals[0])
    mine.eventIdentifier = None
    store.calendarItemsWithExternalIdentifier_ = lambda uid: (
        [mine] if uid == "EXT-L" else [])
    made, _ = wire_lists(monkeypatch, store)

    ek_sync.sync_reminders(rem_item(tmp_path, ' data-uid="EXT-L"'))

    assert made == [] and store.saved == [mine]
    assert one(emits, "update")["ok"] is True


def test_a_move_cut_off_after_the_remove_is_finished_by_the_next_run(
        tmp_path, monkeypatch, emits):
    store = ListStore(["Orbit Test", "Shared"])
    old = ListReminder("buy", store.cals[0])
    made, _ = wire_lists(monkeypatch, store, existing=[old])
    items = rem_item(tmp_path, ' data-uid="EXT-OLD" data-list="Shared"')
    store.saveReminder_commit_error_ = lambda r, c, e: (False, "offline")

    ek_sync.sync_reminders(items)                 # removed, create failed

    assert store.removed == [old]
    src = items[0]["source"]
    again = ek_sync.extract(src)
    assert ek_sync.item_uid(again[0]["attrs"]) == ""   # "never created": remake
    emits.clear()
    store.saveReminder_commit_error_ = lambda r, c, e: (store.saved.append(r)
                                                        or (True, None))
    wire_lists(monkeypatch, store, existing=[])
    ek_sync.sync_reminders(again)
    assert one(emits, "create")["ok"] is True


def test_a_location_with_a_title_only_is_its_title():
    """ek_put accepts {"title": …} alone; the push must not fail on it."""
    title_only = {"data-structuredlocation": json.dumps({"title": "Clinic"})}
    full = {"data-structuredlocation": json.dumps({"title": "Clinic",
                                                   "address": "1 Main St"})}
    assert ek_sync.event_location(title_only) == "Clinic"
    assert ek_sync.event_location(full) == "Clinic\n1 Main St"
    assert ek_sync.event_location({}) is None


# --------------------------------------------------------------------------
# places with coordinates: an EKStructuredLocation with geo
# --------------------------------------------------------------------------

class FakeGeo:
    def __init__(self, lat, lon):
        self.lat, self.lon = lat, lon

    def coordinate(self):
        return types.SimpleNamespace(latitude=self.lat, longitude=self.lon)


class FakeStructured:
    def __init__(self, title):
        self._title, self._geo = title, None

    def title(self):
        return self._title

    def geoLocation(self):
        return self._geo

    def setGeoLocation_(self, g):
        self._geo = g


class GeoEventKit(FakeEventKit):
    class EKStructuredLocation:
        @staticmethod
        def locationWithTitle_(title):
            return FakeStructured(title)


class GeoEvent(FakeEKEvent):
    _structured = None

    def structuredLocation(self):
        return self._structured

    def setStructuredLocation_(self, sl):
        self._structured, self._location = sl, sl.title() if sl else None

    def setLocation_(self, loc):
        self._structured, self._location = None, loc


GEO_LOC = json.dumps({"title": "Happypaw! Club Westside",
                      "address": "1200 Sample Ave, Springfield, CA 90000",
                      "lat": 34.111111, "lon": -118.222222})


def _geo_div(loc=GEO_LOC):
    return {"kind": "ek-event", "source": "s",
            "attrs": {"id": "g", "data-start": "2026-12-18T15:30:00-08:00",
                      "data-end": "2026-12-18T16:30:00-08:00",
                      "data-structuredlocation": loc, "data-alarms": "[]"}}


def test_a_place_with_coordinates_is_pushed_with_geo(monkeypatch):
    monkeypatch.setattr(ek_sync, "_geo_location", lambda lat, lon: FakeGeo(lat, lon))
    ev = GeoEvent("2026-12-18T15:30:00-08:00", "2026-12-18T16:30:00-08:00")
    it = _geo_div()
    ek_sync._set_location(ev, it["attrs"], GeoEventKit)
    assert ev.location() == "Happypaw! Club Westside\n1200 Sample Ave, Springfield, CA 90000"
    c = ev.structuredLocation().geoLocation().coordinate()
    assert (c.latitude, c.longitude) == (34.111111, -118.222222)
    assert "data-structuredlocation" not in ek_sync.event_push_changes(it, ev)


def test_same_text_without_geo_is_pushed_again_when_geo_can_be_set(monkeypatch):
    monkeypatch.setattr(ek_sync, "_geo_location", lambda lat, lon: FakeGeo(lat, lon))
    it = _geo_div()
    ev = GeoEvent("2026-12-18T15:30:00-08:00", "2026-12-18T16:30:00-08:00",
                  location=ek_sync.event_location(it["attrs"]), alarms=[])
    changed = ek_sync.event_push_changes(it, ev)
    assert "data-structuredlocation" in changed
    ek_sync._apply_push(ev, it, changed, None, GeoEventKit)
    assert ev.structuredLocation().geoLocation() is not None


def test_without_corelocation_the_text_is_pushed_and_nothing_repeats(monkeypatch):
    monkeypatch.setattr(ek_sync, "_geo_location", lambda lat, lon: None)
    it = _geo_div()
    ev = GeoEvent("2026-12-18T15:30:00-08:00", "2026-12-18T16:30:00-08:00",
                  alarms=[])
    ek_sync._set_location(ev, it["attrs"], GeoEventKit)
    assert ev.structuredLocation() is None
    assert ev.location().startswith("Happypaw! Club Westside\n")
    assert ek_sync.event_push_changes(it, ev) == {}


def test_a_place_without_coordinates_stays_text():
    loc = json.dumps({"title": "Clinic", "address": "1 Main St"})
    ev = GeoEvent("2026-12-18T15:30:00-08:00", "2026-12-18T16:30:00-08:00")
    ek_sync._set_location(ev, _geo_div(loc)["attrs"], GeoEventKit)
    assert ev.location() == "Clinic\n1 Main St" and ev.structuredLocation() is None
    assert ek_sync.event_geo({}) is None
