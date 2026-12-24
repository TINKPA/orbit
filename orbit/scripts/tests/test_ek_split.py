"""A recurring series becomes one Apple event per occurrence
(references/ek.md, "Series"; ek_split.py).

Runs against the in-memory Apple of test_ek_series, which learns to make
events, remove them (one, or a series from an occurrence on) and to carry
time zones, URLs and attendees. The push is the real loop (test_ek_intake's
`docs` fixture). Nothing reaches EventKit.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ek_put  # noqa: E402
import ek_split  # noqa: E402
import ek_sync  # noqa: E402
import ek_untracked  # noqa: E402
from test_ek_intake import Alarm, Ev, attrs_of, docs  # noqa: E402,F401
from test_ek_series import (LEDGER, MONDAYS, TODAY, Occ, SeriesApple,  # noqa: E402,F401
                            items, lines, occurrences, put, series_div, yoga)


class NewEv(Ev):
    """An event made by eventWithEventStore_: no uid until it is saved."""

    def __init__(self, store):
        super().__init__(None, None, "2000-01-01T00:00:00+00:00",
                         "2000-01-01T00:00:00+00:00", None, tz=None)
        self._url, self._sl = None, None

    def setTimeZone_(self, tz):
        self._tz_obj = tz

    def timeZone(self):
        return getattr(self, "_tz_obj", None)

    def setURL_(self, u):
        self._url = u

    def URL(self):
        return self._url

    def setStructuredLocation_(self, sl):
        self._sl = sl

    def structuredLocation(self):
        return self._sl

    def location(self):
        # EventKit: the structured location's title is the location text
        return self._sl.title() if self._sl is not None else self._loc


class SharedPlace:
    """A series' structured location: one store object all occurrences
    share. Real EventKit: a copy of it keeps that identity, the first event
    saved with it takes it over, and saving a second one with it fails with
    EKCADErrorDomain 1010 ("Object not found") -- the pilot's failure."""

    def __init__(self, title, lat, lon):
        self.t, self.c, self.owner = title, (lat, lon), None

    def title(self):
        return self.t

    def geoLocation(self):
        return type("G", (), {"coordinate": lambda s, c=self.c: c})()

    def copy(self):
        return self


class FreshPlace(SharedPlace):
    def setGeoLocation_(self, g):
        self.c = g


class Kit(SeriesApple):
    """EventKit (the class side) and the store (an instance) in one, with
    transactions: saves and removals made with commit=False wait for
    commit_ and are dropped by reset."""

    class EKEvent:
        @staticmethod
        def eventWithEventStore_(store):
            return NewEv(store)

    class EKAlarm:
        @staticmethod
        def alarmWithRelativeOffset_(o):
            return Alarm(o)

        @staticmethod
        def alarmWithAbsoluteDate_(d):
            return Alarm(None)

    class EKStructuredLocation:
        @staticmethod
        def locationWithTitle_(t):
            return FreshPlace(t, None, None)

    def __init__(self):
        super().__init__()
        self.made, self.removed, self.fail_save = 0, [], None
        self.pending, self.commits = [], 0
        self.batch_drops_place, self.place_broken = True, False
        self.cascade, self.sets = True, []

    def saveEvent_span_commit_error_(self, ev, span, commit, err):
        sl = getattr(ev, "_sl", None)
        if isinstance(sl, SharedPlace) and sl.owner not in (None, ev):
            return False, ('Error Domain=EKCADErrorDomain Code=1010 "Object '
                           'not found. It may have been deleted."')
        if isinstance(ev, NewEv) and ev in self.events and self.place_broken:
            ev._sl, ev._loc = None, None
        if isinstance(ev, NewEv) and ev not in self.events:
            if self.fail_save is not None and \
                    self.made + len(self.pending) == self.fail_save:
                return False, "refused"
            if isinstance(sl, SharedPlace):
                sl.owner = ev
            self.pending.append(("save", ev, span))
            if commit:
                self.commit_(None)
            return True, None
        return super().saveEvent_span_commit_error_(ev, span, commit, err)

    def removeEvent_span_commit_error_(self, ev, span, commit, err):
        self.pending.append(("remove", ev, span))
        if commit:
            self.commit_(None)
        return True, None

    def commit_(self, err):
        self.commits += 1
        for op, ev, span in self.pending:
            if op == "save" and self.batch_drops_place:
                # the pilot: a place set on an event saved with
                # commit=False was gone once the batch was committed
                ev._sl, ev._loc = None, None
            if op == "save":
                self.made += 1
                ev.uid = "NEW-%d" % self.made
                self.events.append(ev)
                SeriesApple.saveEvent_span_commit_error_(self, ev, span,
                                                         True, None)
            else:
                self._really_remove(ev, span)
        self.pending = []
        return True, None

    def reset(self):
        for op, ev, _ in self.pending:
            sl = getattr(ev, "_sl", None)
            if isinstance(sl, SharedPlace) and sl.owner is ev:
                sl.owner = None
        self.pending = []

    def calendarWithIdentifier_(self, cid):
        return self.cals.get(cid)

    def _really_remove(self, ev, span):
        if span == 1:       # this and future: the series from this one on
            t = ev.startDate().timeIntervalSince1970()
            gone = [e for e in self.events if e.uid == ev.uid
                    and isinstance(e, Occ)
                    and e.occurrenceDate().timeIntervalSince1970() >= t]
            if self.cascade:
                # real iCloud: the whole recurrence set goes, and every
                # detached occurrence (/RID=) with its master
                base = ek_untracked.base_uid(ev.uid)
                group = next((g for g in self.sets if base in g), {base})
                gone += [e for e in self.events if e not in gone and
                         ek_untracked.base_uid(e.uid or "") in group]
        else:
            gone = [ev] if ev in self.events else []
        for e in gone:
            self.events.remove(e)
            self.removed.append(e.uid)


@pytest.fixture
def apple(monkeypatch):
    import types
    fd = sys.modules["Foundation"]
    monkeypatch.setattr(fd, "NSTimeZone", types.SimpleNamespace(
        timeZoneWithName_=lambda n: types.SimpleNamespace(name=lambda: n)),
        raising=False)
    monkeypatch.setattr(fd, "NSURL", types.SimpleNamespace(
        URLWithString_=lambda u: u), raising=False)
    a = Kit()
    monkeypatch.setattr(ek_sync, "_ek", lambda entity=None: (a, Kit, None))

    def no_build(*x, **k):
        raise AssertionError("the push tried to create a new Apple event")
    monkeypatch.setattr(ek_sync, "_build_event", no_build)
    monkeypatch.setattr(ek_untracked, "ask",
                        lambda req, timeout=None: _ask(a, req))
    monkeypatch.setattr(ek_put, "_today", lambda: TODAY)
    return a


def _ask(a, req):
    reply = ek_untracked.answer(req, a, Kit)
    if not reply.get("ok"):
        raise ek_untracked.Unanswered(reply.get("err") or "not ok")
    return reply


LINKS = {}
REAL_LINKS = ek_split.calendar_links       # imported before any fixture runs


@pytest.fixture(autouse=True)
def links(monkeypatch):
    """Calendar's database is never read in a test: what a removal would
    also take comes from LINKS ({series uid: {"set": [...], "detached":
    [...]}}), empty by default."""
    LINKS.clear()

    def fake(uids, db=None):
        return {u: LINKS.get(u, {"set": [], "detached": []}) for u in uids}
    monkeypatch.setattr(ek_split, "calendar_links", fake)
    return LINKS


@pytest.fixture(autouse=True)
def split_by_hand(monkeypatch):
    """These tests take a series in, then split it themselves."""
    monkeypatch.setattr(ek_put, "SPLIT_ON_INTAKE", False)


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(ek_split.CFG, "state_dir", str(tmp_path / "state"),
                        raising=False)
    return tmp_path / "state"


def taken_in(apple, docs, **k):
    """Monday yoga, ended after the 28th (an open series is refused until
    rolling exists)."""
    from test_ek_intake import Day, Rule, ts
    k.setdefault("rule", Rule(1, days=[Day(2)],
                              until=ts("2026-12-29T00:00:00-08:00")))
    rule = k.pop("rule")
    apple.series("S-YOGA", "瑜伽课", MONDAYS, rule,
                 moved={MONDAYS[1]: "2026-11-10T19:00:00-08:00"},
                 cancelled=(MONDAYS[2],), **k)
    assert put(series_div()) == 0


def split(capsys=None):
    rc = ek_put.main(["split", "ex-yoga"])
    return rc


def series_items(apple, uid="S-YOGA"):
    return [e for e in apple.events if e.uid == uid]


def singles(apple):
    return [e for e in apple.events if isinstance(e, NewEv)]


# --------------------------------------------------------------------------

def test_a_series_becomes_one_event_per_occurrence(docs, apple, state, capsys):
    taken_in(apple, docs)
    before = sorted(occurrences(docs))
    capsys.readouterr()

    assert split() == 0

    out = lines(capsys)
    # the Apple series is gone; one single per occurrence that exists
    assert series_items(apple) == []
    evs = singles(apple)
    assert len(evs) == 8                       # 9 slots, one cancelled
    occ = occurrences(docs)
    # the occurrence divs already written keep their ids, the future ones
    # are new; every one bound, adopted and no longer record-only
    assert set(before) <= set(occ)
    assert sorted(set(occ) - set(before)) == ["ex-yoga-20261221",
                                              "ex-yoga-20261228"]
    for did, a in occ.items():
        assert a.get("data-uid", "").startswith("NEW-"), did
        assert a.get("data-adopted") == TODAY.isoformat()
        assert "data-sync" not in a
        ev = [e for e in evs if e.uid == a["data-uid"]]
        assert len(ev) == 1
        assert ev[0].notes().startswith("ek:%s\n" % did)
        assert ev[0].title() == "瑜伽课"        # the user's own Apple title
        assert ev[0].startDate().timeIntervalSince1970() == \
            ek_sync._instant(a["data-start"])
    # the moved occurrence at its moved time
    m = occ["ex-yoga-20261110"]
    assert m["data-start"] == "2026-11-10T19:00:00-08:00"
    assert m["data-occurrence"] == "2026-11-09T18:00:00-08:00"
    s = attrs_of(docs, "ex-yoga")
    assert s["data-split"] == TODAY.isoformat()
    assert s["data-sync"] == "no" and s["data-recurrence"]
    done = [l for l in out if l.get("split") == "done"]
    assert done and done[0]["ok"] and done[0]["series_left"] == 0
    assert done[0]["twice"] == [] and done[0]["absent"] == []
    made = [l for l in out if l.get("split") == "made"][0]
    assert made["created"] == 8 and made["reused"] == 0
    # the backups: the series as Apple had it, the ledger before
    b = json.load(open(made["backup"], encoding="utf-8"))
    assert b["uid"] == "S-YOGA" and b["rules"][0].startswith(
        "FREQ=WEEKLY;BYDAY=MO;UNTIL=")
    assert len(b["occurrences"]) == 8 and b["series"]["title"] == "瑜伽课"
    assert "data-split" not in open(made["ledger_backup"]).read()
    # every push verdict was good
    assert all(l.get("ok") for l in out if l.get("sync") == "verdict")


def test_a_deleted_occurrence_div_gets_no_event(docs, apple, state, capsys):
    taken_in(apple, docs)
    assert ek_put.main(["set", "ex-yoga-20261123",
                        "data-deleted=2026-12-01"]) == 0
    capsys.readouterr()

    assert split() == 0

    occ = occurrences(docs)
    assert "data-uid" not in occ["ex-yoga-20261123"]
    assert occ["ex-yoga-20261123"]["data-sync"] == "no"
    assert len(singles(apple)) == 7 and series_items(apple) == []
    made = [l for l in lines(capsys) if l.get("split") == "made"][0]
    assert [s["div"] for s in made["skipped"]] == ["ex-yoga-20261123"]


def test_an_invitation_is_never_split(docs, apple, state, capsys):
    taken_in(apple, docs)
    for e in series_items(apple):
        e.organizer = lambda: type("O", (), {"isCurrentUser": lambda s: False})()
    capsys.readouterr()

    assert split() == 1

    assert singles(apple) == [] and len(series_items(apple)) == 8
    assert "data-split" not in attrs_of(docs, "ex-yoga")
    err = [l for l in lines(capsys) if l.get("ok") is False][0]["err"]
    assert "invitation" in err


def test_a_series_with_attendees_is_never_split(docs, apple, state, capsys):
    taken_in(apple, docs)
    for e in series_items(apple):
        e.hasAttendees = lambda: True

    assert split() == 1

    assert singles(apple) == [] and len(series_items(apple)) == 8


def test_a_failed_save_undoes_what_was_made(docs, apple, state, capsys):
    taken_in(apple, docs)
    apple.fail_save = 3
    before = open(docs / LEDGER).read()

    assert split() == 1

    assert singles(apple) == [] and len(series_items(apple)) == 8
    assert open(docs / LEDGER).read() == before


def test_a_ledger_that_cannot_be_written_undoes_the_events(
        docs, apple, state, monkeypatch, capsys):
    taken_in(apple, docs)
    before = open(docs / LEDGER).read()

    def boom(*a, **k):
        raise ek_put.Reject("disk full")
    monkeypatch.setattr(ek_put, "_write_split", boom)

    assert split() == 1

    assert singles(apple) == [] and len(series_items(apple)) == 8
    assert open(docs / LEDGER).read() == before
    err = [l for l in lines(capsys) if l.get("ok") is False][-1]["err"]
    assert "removed" in err and "no series was touched" in err


def test_a_rerun_after_a_crash_reuses_the_events_made(docs, apple, state,
                                                       capsys):
    taken_in(apple, docs)
    # an earlier run made the first single, then died
    first = Occ("S-YOGA", "瑜伽课", MONDAYS[0], "2026-11-02T19:00:00-08:00",
                cal=apple.cals["Personal"])
    leftover = ek_split.copy_event(apple, Kit, ek_split.snapshot(first),
                                   "ex-yoga-20261102", str(docs / LEDGER))
    apple.saveEvent_span_commit_error_(leftover, 0, True, None)
    capsys.readouterr()

    assert split() == 0

    assert len(singles(apple)) == 8
    made = [l for l in lines(capsys) if l.get("split") == "made"][0]
    assert made["created"] == 7 and made["reused"] == 1
    toks = [ek_untracked.token_of(e) for e in singles(apple)]
    assert len(toks) == len(set(toks))


def test_a_push_that_fails_keeps_the_series(docs, apple, state, monkeypatch,
                                            capsys):
    taken_in(apple, docs)

    def bad_push(ids, timeout=None):
        return ({"run": "ok"}, {i: [{"id": i, "action": "x", "ok": False}]
                                for i in ids})
    monkeypatch.setattr(ek_put, "sync_and_wait", bad_push)

    assert split() == 1

    assert len(series_items(apple)) == 8 and len(singles(apple)) == 8
    stop = [l for l in lines(capsys) if l.get("split") == "stopped"]
    assert stop and "NOT removed" in stop[0]["err"]


def test_split_twice_is_refused(docs, apple, state, capsys):
    taken_in(apple, docs)
    assert split() == 0
    capsys.readouterr()

    assert split() == 1
    assert "already" in lines(capsys)[-1]["err"]
    assert len(singles(apple)) == 8


def test_the_catchup_leaves_a_split_series_alone(docs, apple, state, capsys):
    taken_in(apple, docs)
    assert split() == 0
    capsys.readouterr()

    assert ek_put.catchup() == 0

    out = lines(capsys)
    assert not [l for l in out if l.get("catchup") == "series-gone"]
    assert out[-1]["series"] == 0


def test_a_split_series_reads_as_tracked_and_its_singles_too(docs, apple,
                                                              state):
    taken_in(apple, docs)
    assert split() == 0

    left, _ = ek_untracked.untracked(TODAY.replace(year=2025),
                                     TODAY.replace(year=2027))
    assert left == []


def test_bound_occurrences_stay_bound_when_put_again(docs, apple, state):
    taken_in(apple, docs)
    assert split() == 0
    uid = attrs_of(docs, "ex-yoga-20261130")["data-uid"]

    assert put('<div class="ek-event" id="ex-yoga-20261130" '
               'data-series="ex-yoga" data-occurrence="2026-11-30T18:00:00-08:00" '
               'data-start="2026-11-30T18:00:00-08:00" '
               'data-end="2026-11-30T19:00:00-08:00">Yoga class'
               '<p>Good class.</p></div>') == 0

    a = attrs_of(docs, "ex-yoga-20261130")
    assert a["data-uid"] == uid and "data-sync" not in a
    assert attrs_of(docs, "ex-yoga")["data-split"] == TODAY.isoformat()


def test_set_cannot_write_data_split(docs, apple, state, capsys):
    taken_in(apple, docs)
    assert ek_put.main(["set", "ex-yoga", "data-split=2026-12-17"]) == 1
    assert "data-split" not in attrs_of(docs, "ex-yoga")


def test_an_ended_series_splits_to_its_end_only(docs, apple, state, capsys):
    from test_ek_intake import Day, Rule, ts
    rule = Rule(1, days=[Day(2)], until=ts("2026-11-24T00:00:00-08:00"))
    apple.series("S-YOGA", "瑜伽课", MONDAYS[:4], rule)
    assert put(series_div()) == 0
    assert "UNTIL" in attrs_of(docs, "ex-yoga")["data-recurrence"]

    assert split() == 0

    assert len(singles(apple)) == 4 and series_items(apple) == []
    assert sorted(occurrences(docs)) == ["ex-yoga-20261102", "ex-yoga-20261109",
                                         "ex-yoga-20261116", "ex-yoga-20261123"]


def test_an_open_series_is_split_a_year_ahead_and_rolled(docs, apple, state,
                                                        capsys):
    yoga(apple)                     # no end; Apple has slots to the 28th
    assert put(series_div()) == 0
    assert split() == 0
    assert len(singles(apple)) == 8 and series_items(apple) == []
    capsys.readouterr()

    assert ek_put.roll() == 0

    occ = occurrences(docs)
    rolled = sorted(d for d in occ if d >= "ex-yoga-2027")
    # every Monday after the 28th up to one year ahead
    assert rolled[0] == "ex-yoga-20270104" and rolled[-1] == "ex-yoga-20271213"
    assert len(rolled) == 50
    for d in rolled:
        a = occ[d]
        assert a["data-uid"].startswith("NEW-") and "data-sync" not in a
        assert a["data-adopted"] == TODAY.isoformat()
        assert a["data-occurrence"] == a["data-start"]
    # local wall-clock time kept across DST, an hour long like the template
    assert occ["ex-yoga-20270705"]["data-start"] == "2027-07-05T18:00:00-07:00"
    assert occ["ex-yoga-20270705"]["data-end"] == "2027-07-05T19:00:00-07:00"
    evs = [e for e in singles(apple)
           if ek_untracked.token_of(e) == "ex-yoga-20270705"]
    assert len(evs) == 1 and evs[0].title() == "瑜伽课"
    end = [l for l in lines(capsys) if l.get("roll") == "end"][0]
    assert end["made"] == 50 and end["ok"]

    # idempotent: nothing twice
    assert ek_put.roll() == 0
    assert len(singles(apple)) == 58
    # a week later: one more Monday
    later = TODAY.replace(day=24)
    assert ek_put.roll(today=later) == 0
    assert "ex-yoga-20271220" in occurrences(docs)
    assert len(singles(apple)) == 59
    toks = [ek_untracked.token_of(e) for e in singles(apple)]
    assert len(toks) == len(set(toks))


def test_roll_leaves_ended_series_alone(docs, apple, state, capsys):
    taken_in(apple, docs)
    assert split() == 0
    n = len(singles(apple))
    capsys.readouterr()

    assert ek_put.roll() == 0

    assert len(singles(apple)) == n
    assert lines(capsys)[-1]["series"] == 0


def test_an_open_series_whose_rule_cannot_be_rolled_is_not_split(
        docs, apple, state, capsys, monkeypatch):
    yoga(apple)
    assert put(series_div()) == 0
    monkeypatch.setattr(ek_split, "unrollable", lambda t: "BYSETPOS")
    capsys.readouterr()

    assert split() == 1

    assert singles(apple) == [] and len(series_items(apple)) == 8
    assert "cannot be rolled" in lines(capsys)[-1]["err"]


def test_the_daily_job_rolls_after_the_catchup(docs, apple, state,
                                               monkeypatch):
    yoga(apple)
    assert put(series_div()) == 0
    assert split() == 0
    monkeypatch.setattr(ek_sync, "SERIES_STATE", str(state / "sc.json"))
    monkeypatch.setattr(ek_sync, "_series_today", lambda: TODAY)
    monkeypatch.setattr(ek_untracked, "answer",
                        lambda req, store=None, EventKit=None:
                        ek_split.answer(req, apple, Kit)
                        if req["kind"].startswith("split-") else
                        {"ok": True, "series": {}})

    ek_sync.series_daily()

    assert len([d for d in occurrences(docs) if d >= "ex-yoga-2027"]) == 50
    st = json.load(open(state / "sc.json"))
    assert st["rolled"] == 50


# --------------------------------------------------------------------------
# the rule expander
# --------------------------------------------------------------------------

def _days(text, start, until="2028-01-01"):
    return [v for v, _ in ek_split.expand(
        text, start, ek_sync._instant(until + "T00:00:00-08:00"))]


def test_expand_monthly_on_the_start_day_skips_short_months():
    got = _days("FREQ=MONTHLY", "2026-10-31", "2027-06-01")
    assert got == ["2026-10-31", "2026-12-31", "2027-01-31", "2027-03-31",
                   "2027-05-31"]


def test_expand_yearly_birthday_and_biweekly_saturdays():
    assert _days("FREQ=YEARLY", "2026-03-21") == ["2026-03-21", "2027-03-21"]
    got = _days("FREQ=WEEKLY;INTERVAL=2", "2026-09-26", "2026-11-01")
    assert got == ["2026-09-26", "2026-10-10", "2026-10-24"]


def test_expand_weekly_on_days_with_count():
    got = _days("FREQ=WEEKLY;BYDAY=TU,TH;COUNT=3",
                "2026-01-13T11:00:00-08:00")
    assert got == ["2026-01-13T11:00:00-08:00", "2026-01-15T11:00:00-08:00",
                   "2026-01-20T11:00:00-08:00"]


@pytest.mark.parametrize("rule", ["FREQ=MONTHLY;BYDAY=2MO",
                                  "FREQ=YEARLY;BYMONTH=3",
                                  "FREQ=MONTHLY;BYSETPOS=-1;BYDAY=FR"])
def test_rules_expand_cannot_follow_are_named(rule):
    assert ek_split.unrollable(rule)
    with pytest.raises(ValueError):
        ek_split.expand(rule, "2026-01-01", 2e9)


def test_an_old_series_is_split_from_its_first_occurrence(docs, apple, state,
                                                          capsys):
    """The catch-up looks two years back; the split takes every occurrence,
    since removing the series removes all of it."""
    from test_ek_intake import Day, Rule, ts
    old = ["2024-%02d-%02dT18:00:00-07:00" % md for md in
           ((6, 3), (6, 10), (6, 17))]
    rule = Rule(1, days=[Day(2)], until=ts("2024-06-18T00:00:00-07:00"))
    apple.series("S-YOGA", "瑜伽课", old, rule)
    assert put(series_div()) == 0
    assert occurrences(docs) == {}             # older than the catch-up looks

    assert split() == 0

    assert len(singles(apple)) == 3 and series_items(apple) == []
    assert sorted(occurrences(docs)) == ["ex-yoga-20240603", "ex-yoga-20240610",
                                         "ex-yoga-20240617"]


def test_a_detached_occurrence_with_a_rid_uid_gets_one_single_and_goes(
        docs, apple, state, capsys):
    """Real EventKit gives an occurrence moved on its own the series uid
    plus "/RID=<n>". Its single is made at the moved time, once, and the
    detached item leaves Calendar with the series."""
    taken_in(apple, docs)
    for e in apple.events:
        if getattr(e, "_detached", False):
            e.uid = "S-YOGA/RID=780904800"

    assert split() == 0

    assert [e for e in apple.events
            if ek_untracked.base_uid(e.uid or "") == "S-YOGA"] == []
    assert "S-YOGA/RID=780904800" in apple.removed
    moved = [e for e in singles(apple)
             if ek_untracked.token_of(e) == "ex-yoga-20261110"]
    assert len(moved) == 1
    assert moved[0].startDate().timeIntervalSince1970() == \
        ek_sync._instant("2026-11-10T19:00:00-08:00")
    assert len(singles(apple)) == 8



def test_occurrences_sharing_the_series_place_all_get_their_single(
        docs, apple, state, capsys):
    """The pilot: every occurrence of a real series shares the master's
    structured location. Copying that object into each single made the
    second save fail (1010). Each single gets a place of its own, with the
    same title and coordinates."""
    taken_in(apple, docs)
    shared = SharedPlace("Example Tennis Courts\n12 Example Dr", 34.55, -118.66)
    for e in series_items(apple):
        e._loc = shared.t
        e.structuredLocation = lambda s=shared: s
    capsys.readouterr()

    assert split() == 0

    evs = singles(apple)
    assert len(evs) == 8 and series_items(apple) == []
    assert all(e.location() == shared.t or (e._sl and e._sl.t == shared.t)
               for e in evs)
    assert not any(e._sl is shared for e in evs)
    assert all(e.alarms() == [] or e.alarms()[0].relativeOffset() is not None
               for e in evs)


def test_the_singles_are_committed_together_or_not_at_all(docs, apple, state,
                                                         capsys):
    taken_in(apple, docs)
    apple.fail_save = 5
    capsys.readouterr()

    assert split() == 1

    assert singles(apple) == [] and apple.made == 0
    err = [l for l in lines(capsys) if l.get("ok") is False][-1]["err"]
    assert "nothing was committed" in err


def test_split_check_reads_without_writing(docs, apple, state, capsys):
    taken_in(apple, docs)
    before = open(docs / LEDGER).read()
    capsys.readouterr()

    assert ek_put.main(["split", "--check", "ex-yoga"]) == 0
    end = lines(capsys)[-1]
    assert end["singles"] == 0 and end["series_occurrences"] == 8
    assert open(docs / LEDGER).read() == before and apple.commits == 0

    assert split() == 0
    capsys.readouterr()
    assert ek_put.main(["split", "--check", "ex-yoga"]) == 0
    out = lines(capsys)
    assert out[-1]["singles"] == 8 and out[-1]["series_occurrences"] == 0
    assert out[-1]["twice"] == [] and out[-1]["split"] == TODAY.isoformat()
    assert {l["title"] for l in out if l.get("check") == "single"} == {"瑜伽课"}



@pytest.fixture
def geo(monkeypatch):
    """CoreLocation stand-in: a CLLocation is its (lat, lon)."""
    monkeypatch.setattr(ek_sync, "_geo_location", lambda lat, lon: (lat, lon))


PLACE = "Example Tennis Courts\n12 Example Dr, Springfield, CA  90000"


def placed(apple, docs):
    taken_in(apple, docs)
    shared = SharedPlace(PLACE, 34.555555, -118.666666)
    for e in series_items(apple):
        e._loc = PLACE
        e.structuredLocation = lambda s=shared: s
    return shared


def test_each_single_keeps_the_place_text_and_coordinates(docs, apple, state,
                                                         geo, capsys):
    shared = placed(apple, docs)

    assert split() == 0

    evs = singles(apple)
    assert len(evs) == 8
    for e in evs:
        assert e.location() == PLACE
        assert ek_sync._event_geo(e) == (34.555555, -118.666666)
        assert e._sl is not shared
    made = [l for l in lines(capsys) if l.get("split") == "made"]
    assert made


def test_a_place_that_does_not_stick_undoes_the_split(docs, apple, state, geo,
                                                     capsys):
    placed(apple, docs)
    apple.place_broken = True
    before = open(docs / LEDGER).read()

    assert split() == 1

    assert singles(apple) == [] and len(series_items(apple)) == 8
    assert open(docs / LEDGER).read() == before
    err = [l for l in lines(capsys) if l.get("ok") is False][-1]["err"]
    assert "without their place" in err and "undone" in err


def test_repair_place_restores_only_the_place_from_the_backup(
        docs, apple, state, geo, capsys):
    placed(apple, docs)
    assert split() == 0
    # the pilot's state: the singles lost their place
    evs = singles(apple)
    for e in evs:
        e._sl, e._loc = None, None
    other = [e for e in evs if ek_untracked.token_of(e) == "ex-yoga-20261130"][0]
    other._loc = "Somewhere the user chose"
    keep = {e.uid: (e.title(), e.notes(), e.startDate().timeIntervalSince1970(),
                    e.endDate().timeIntervalSince1970(),
                    [a.relativeOffset() for a in e.alarms()]) for e in evs}
    capsys.readouterr()

    assert ek_put.main(["split", "--repair-place", "ex-yoga"]) == 0

    for e in evs:
        assert (e.title(), e.notes(), e.startDate().timeIntervalSince1970(),
                e.endDate().timeIntervalSince1970(),
                [a.relativeOffset() for a in e.alarms()]) == keep[e.uid]
        if e is other:
            assert e.location() == "Somewhere the user chose"
        else:
            assert e.location() == PLACE
            assert ek_sync._event_geo(e) == (34.555555, -118.666666)
    out = lines(capsys)
    end = [l for l in out if l.get("repair") == "end"][0]
    assert end["ok"] and end["set"] == 7 and end["had"] == 1
    singles_out = [l for l in out if l.get("check") == "single"]
    assert len(singles_out) == 8
    assert all(l["location"]["lat"] == 34.555555 for l in singles_out
               if l["token"] != "ex-yoga-20261130")



# --------------------------------------------------------------------------
# what a removal also takes: recurrence sets, adopted detached occurrences
# --------------------------------------------------------------------------

def raw(docs, div, ledger=LEDGER):
    """Test setup: a div as an earlier day left it, written straight into
    the ledger (put would check it against Apple first)."""
    path = docs / ledger
    if not path.exists():
        assert ek_put.main(["init", os.path.dirname(os.path.dirname(
            ledger))]) == 0
    text = path.read_text()
    i = text.rfind("</body>")
    path.write_text(text[:i] + div + "\n" + text[i:])


def _two_linked(apple, docs, links):
    from test_ek_intake import Day, Rule, ts
    taken_in(apple, docs)
    rule = Rule(1, days=[Day(4)], until=ts("2026-12-04T00:00:00-08:00"))
    apple.series("S-PIL", "普拉提", ["2026-11-25T18:00:00-08:00",
                                     "2026-12-02T18:00:00-08:00"], rule)
    assert put(series_div(i="ex-pil", uid="S-PIL", title="Pilates")) == 0
    apple.sets = [{"S-YOGA", "S-PIL"}]
    links["S-YOGA"] = {"set": ["S-PIL"], "detached": []}
    links["S-PIL"] = {"set": ["S-YOGA"], "detached": []}


def test_a_series_in_a_recurrence_set_is_not_split_alone(docs, apple, state,
                                                         links, capsys):
    _two_linked(apple, docs, links)
    capsys.readouterr()

    assert split() == 1

    err = lines(capsys)[-1]["err"]
    assert "S-PIL" in err and "split ex-yoga ex-pil" in err
    assert singles(apple) == []
    assert len(series_items(apple)) == 8 and series_items(apple, "S-PIL")


def test_a_recurrence_set_is_split_together(docs, apple, state, links, capsys):
    _two_linked(apple, docs, links)
    capsys.readouterr()

    assert ek_put.main(["split", "ex-yoga", "ex-pil"]) == 0

    assert series_items(apple) == [] and series_items(apple, "S-PIL") == []
    assert len(singles(apple)) == 10
    done = [l for l in lines(capsys) if l.get("split") == "done"]
    assert [d["series"] for d in done] == ["ex-yoga", "ex-pil"]
    assert all(d["ok"] and d["series_left"] == 0 and not d["twice"]
               for d in done)
    assert attrs_of(docs, "ex-pil")["data-split"] == TODAY.isoformat()


def test_a_set_member_no_ledger_holds_stops_the_split(docs, apple, state,
                                                     links, capsys):
    taken_in(apple, docs)
    links["S-YOGA"] = {"set": ["S-ELSE"], "detached": []}
    capsys.readouterr()

    assert split() == 1

    assert "take it in first" in lines(capsys)[-1]["err"]
    assert singles(apple) == []


def test_an_adopted_detached_occurrence_is_kept_with_its_token(
        docs, apple, state, links, capsys):
    """A detached occurrence taken in as an entry of its own (a /RID= uid
    and its own token) goes with its series in Calendar: it is made again
    with its token, and its div is pointed at the new event."""
    from test_ek_intake import Day, Rule, ts
    rule = Rule(1, days=[Day(2)], until=ts("2026-12-29T00:00:00-08:00"))
    evs = apple.series("S-YOGA", "瑜伽课", MONDAYS, rule,
                       moved={MONDAYS[1]: "2026-11-10T19:00:00-08:00"})
    moved = [e for e in evs if e._detached][0]
    moved.uid = "S-YOGA/RID=1"
    src = str(docs / "20_Areas/Other_Area/admin/calendar.html")
    moved._notes = "ek:other-yoga-20261110\n%s#other-yoga-20261110\n\nmy note" % src
    moved._alarms = [Alarm(-600)]
    raw(docs, '<div class="ek-event" id="other-yoga-20261110" '
        'data-uid="S-YOGA/RID=1" data-adopted="2026-12-16" '
        'data-start="2026-11-10T19:00:00-08:00" '
        'data-end="2026-11-10T20:00:00-08:00" data-calendar="Personal">'
        'Yoga, moved</div>', ledger="20_Areas/Other_Area/admin/calendar.html")
    assert put(series_div()) == 0
    links["S-YOGA"] = {"set": [], "detached": [
        {"uid": "S-YOGA/RID=1", "token": "other-yoga-20261110"}]}
    capsys.readouterr()

    assert split() == 0

    assert [e for e in apple.events
            if ek_untracked.base_uid(e.uid or "") == "S-YOGA"] == []
    kept = [e for e in apple.events
            if ek_untracked.token_of(e) == "other-yoga-20261110"]
    assert len(kept) == 1
    k = kept[0]
    assert k.title() == "瑜伽课" and k.notes().endswith("my note")
    assert k.startDate().timeIntervalSince1970() == \
        ek_sync._instant("2026-11-10T19:00:00-08:00")
    assert [a.relativeOffset() for a in k.alarms()] == [-600]
    a = attrs_of(docs, "other-yoga-20261110",
                 ledger="20_Areas/Other_Area/admin/calendar.html")
    assert a["data-uid"] == k.uid and a["data-adopted"] == "2026-12-16"
    # no single for its slot: it is the other entry's
    assert not [e for e in singles(apple) if e is not k and
                ek_untracked.token_of(e) == "ex-yoga-20261110"]
    out = lines(capsys)
    assert [l for l in out if l.get("split") == "kept"][0]["ok"]
    b = json.load(open(state / "archive/20261217-series-split/ex-yoga.kept.json"))
    assert b["kept"][0]["token"] == "other-yoga-20261110"


def test_unknown_links_split_nothing(docs, apple, state, monkeypatch, capsys):
    taken_in(apple, docs)

    def boom(uids, db=None):
        raise ek_split.LinksUnknown("no Calendar database")
    monkeypatch.setattr(ek_split, "calendar_links", boom)
    capsys.readouterr()

    assert split() == 1

    assert "cannot tell" in lines(capsys)[-1]["err"]
    assert singles(apple) == [] and len(series_items(apple)) == 8


def test_calendar_links_reads_sets_and_detached_from_the_database(tmp_path):
    import sqlite3
    db = str(tmp_path / "Calendar.sqlitedb")
    con = sqlite3.connect(db)
    con.execute("create table CalendarItem (ROWID integer primary key, "
                "unique_identifier text, orig_item_id integer, "
                "recurrence_set text, description text, start_date real)")
    con.execute("create table Recurrence (owner_id integer, end_date real)")
    con.executemany("insert into CalendarItem values (?,?,?,?,?,?)", [
        (1, "A", 0, "SET1", None, 100.0), (2, "B", 0, "SET1", None, 200.0),
        (3, "C", 0, None, None, 100.0),
        (4, "A/RID=5", 1, None, "ek:keep-me\n/x#keep-me", 150.0),
        (5, "A/RID=6", 1, None, "plain", 160.0),
        (6, "E", 0, "SET1", None, 500.0)])
    con.executemany("insert into Recurrence values (?,?)",
                    [(1, 300.0), (2, None), (6, 400.0)])   # E ends before it starts
    con.commit()
    con.close()
    got = REAL_LINKS(["A", "C"], db)
    assert got["A"]["set"] == ["B"] and got["A"]["empty"] == ["E"]
    assert sorted(d["token"] or "" for d in got["A"]["detached"]) == \
        ["", "keep-me"]
    assert got["C"] == {"set": [], "empty": [], "detached": []}


def test_an_empty_member_of_the_set_does_not_stop_the_split(
        docs, apple, state, links, capsys):
    taken_in(apple, docs)
    links["S-YOGA"] = {"set": [], "empty": ["S-HOLLOW"], "detached": []}
    capsys.readouterr()

    assert split() == 0

    out = lines(capsys)
    e = [l for l in out if l.get("split") == "empty"][0]
    assert e["uids"] == ["S-HOLLOW"]
    made = [l for l in out if l.get("split") == "made"][0]
    b = json.load(open(made["backup"], encoding="utf-8"))
    assert b["also_removed_empty"] == ["S-HOLLOW"]


def test_bound_divs_mirror_the_alarms_and_place(docs, apple, state, geo,
                                                capsys):
    placed(apple, docs)
    for e in series_items(apple):
        e._alarms = [Alarm(-1800)]

    assert split() == 0

    a = attrs_of(docs, "ex-yoga-20261123")
    assert json.loads(a["data-alarms"]) == [{"relativeOffset": -1800}]
    sl = json.loads(a["data-structuredlocation"])
    assert sl["lat"] == 34.555555 and sl["title"] == "Example Tennis Courts"


def test_mirror_backfills_divs_bound_without_alarms_or_place(
        docs, apple, state, geo, capsys):
    placed(apple, docs)
    assert split() == 0
    path = docs / LEDGER
    text = path.read_text()
    import re as _re
    text = _re.sub(r'\s+data-alarms="[^"]*"', "", text)
    text = _re.sub(r'\s+data-structuredLocation="[^"]*"', "", text)
    path.write_text(text)
    assert "data-alarms" not in attrs_of(docs, "ex-yoga-20261123")
    capsys.readouterr()

    assert ek_put.main(["split", "--mirror", "ex-yoga"]) == 0

    a = attrs_of(docs, "ex-yoga-20261123")
    assert "data-alarms" in a and json.loads(
        a["data-structuredlocation"])["lon"] == -118.666666
    end = lines(capsys)[-1]
    assert end["written"] == 8 and end["ok"]
    capsys.readouterr()
    assert ek_put.main(["split", "--mirror", "ex-yoga"]) == 0
    assert lines(capsys)[-1]["written"] == 0


# --------------------------------------------------------------------------
# split --restore
# --------------------------------------------------------------------------

def test_restore_remakes_lost_events_and_binds_their_divs(docs, apple, state,
                                                         geo, capsys,
                                                         tmp_path):
    from test_ek_intake import Day, Rule, ts
    rule = Rule(1, days=[Day(4)], until=ts("2026-09-03T00:00:00-07:00"))
    apple.series("S-LOST", "🎾 Tennis", ["2026-08-31T19:00:00-07:00"], rule)
    assert put(series_div(i="ex-tennis", uid="S-LOST", title="Tennis")) == 0
    apple.events[:] = [e for e in apple.events if e.uid != "S-LOST"]
    raw(docs, '<div class="ek-event" id="ex-tennis-sunset-20250904" '
        'data-uid="GONE/RID=9" data-adopted="2026-12-16" '
        'data-start="2025-09-04T21:00:00-07:00" '
        'data-end="2025-09-04T22:00:00-07:00">Tennis</div>')
    occ = sorted(occurrences(docs, sid="ex-tennis"))
    assert occ == ["ex-tennis-20260831"]
    spot = {"text": PLACE, "title": "Example Tennis Courts",
            "lat": 34.555555, "lon": -118.666666}
    spec = {"adopted": [{
        "div_id": "ex-tennis-sunset-20250904", "title": "🎾 Tennis",
        "user_notes": None, "start_epoch": ts("2025-09-04T21:00:00-07:00"),
        "end_epoch": ts("2025-09-04T22:00:00-07:00"),
        "time_zone": "America/Los_Angeles", "all_day": False,
        "calendar": "Personal", "location": spot,
        "alarms": [{"relativeOffset": -1800}], "url": None}],
        "series": [{"series_entry": "ex-tennis", "occurrences": [{
            "div_id": "ex-tennis-20260831", "detached": False,
            "title": "🎾 Tennis with Sam", "user_notes": "bring balls",
            "start_epoch": ts("2026-08-31T19:00:00-07:00"),
            "end_epoch": ts("2026-08-31T21:00:00-07:00"),
            "time_zone": "America/Los_Angeles", "all_day": False,
            "calendar": "Personal", "location": spot,
            "alarms": [{"relativeOffset": -1800}], "url": None}]}]}
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    capsys.readouterr()

    assert ek_put.main(["split", "--restore", str(path)]) == 0
    # twice: a token already in Calendar is reused, nothing is made again
    assert ek_put.main(["split", "--restore", str(path)]) == 0

    evs = singles(apple)
    assert len(evs) == 2
    by = {ek_untracked.token_of(e): e for e in evs}
    o = by["ex-tennis-20260831"]
    assert o.title() == "🎾 Tennis with Sam"
    assert o.notes().endswith("bring balls")
    assert o.location() == PLACE and ek_sync._event_geo(o) == (34.555555,
                                                               -118.666666)
    assert [x.relativeOffset() for x in o.alarms()] == [-1800]
    a = attrs_of(docs, "ex-tennis-20260831")
    assert a["data-uid"] == o.uid and "data-sync" not in a
    assert a["data-adopted"] == TODAY.isoformat()
    assert attrs_of(docs, "ex-tennis")["data-split"] == TODAY.isoformat()
    assert attrs_of(docs, "ex-tennis-sunset-20250904")["data-uid"] == \
        by["ex-tennis-sunset-20250904"].uid


def test_restore_replaces_a_fragile_item_keeping_its_token(docs, apple, state,
                                                          capsys, tmp_path):
    from test_ek_intake import ts
    old = Ev("D8/RID=1", "🎾 Tennis", "2026-09-18T19:00:00-07:00",
             "2026-09-18T21:00:00-07:00", cal=apple.cals["Personal"],
             notes="ek:ex-0918\n%s#ex-0918" % (docs / LEDGER))
    apple.events.append(old)
    raw(docs, '<div class="ek-event" id="ex-0918" data-uid="D8/RID=1" '
        'data-adopted="2026-12-16" data-start="2026-09-18T19:00:00-07:00" '
        'data-end="2026-09-18T21:00:00-07:00">Tennis</div>')
    spec = {"adopted": [{
        "div_id": "ex-0918", "replace_uid": "D8/RID=1", "title": "🎾 Tennis",
        "start_epoch": ts("2026-09-18T19:00:00-07:00"),
        "end_epoch": ts("2026-09-18T21:00:00-07:00"),
        "time_zone": "America/Los_Angeles", "calendar": "Personal",
        "alarms": [{"relativeOffset": -1800}]}]}
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    capsys.readouterr()

    assert ek_put.main(["split", "--restore", str(path)]) == 0

    assert old not in apple.events
    toks = [e for e in apple.events if ek_untracked.token_of(e) == "ex-0918"]
    assert len(toks) == 1 and toks[0].uid.startswith("NEW-")
    assert attrs_of(docs, "ex-0918")["data-uid"] == toks[0].uid
    assert lines(capsys)[-1]["replaced"] == 1



def test_a_series_taken_in_is_split_at_once(docs, apple, state, monkeypatch,
                                            capsys):
    monkeypatch.setattr(ek_put, "SPLIT_ON_INTAKE", True)
    from test_ek_intake import Day, Rule, ts
    rule = Rule(1, days=[Day(2)], until=ts("2026-12-29T00:00:00-08:00"))
    apple.series("S-YOGA", "瑜伽课", MONDAYS, rule)

    assert put(series_div()) == 0

    assert series_items(apple) == [] and len(singles(apple)) == 9
    assert attrs_of(docs, "ex-yoga")["data-split"] == TODAY.isoformat()
    assert [l for l in lines(capsys) if l.get("split") == "done"][0]["ok"]


def test_a_series_that_cannot_be_split_stays_record_only(docs, apple, state,
                                                         monkeypatch, capsys):
    monkeypatch.setattr(ek_put, "SPLIT_ON_INTAKE", True)
    yoga(apple)
    for e in series_items(apple):
        e.hasAttendees = lambda: True
    capsys.readouterr()

    assert put(series_div()) == 0

    a = attrs_of(docs, "ex-yoga")
    assert a["data-sync"] == "no" and "data-split" not in a
    assert singles(apple) == [] and len(series_items(apple)) == 8
    nr = [l for l in lines(capsys) if l.get("split") == "not-run"][0]
    assert nr["series"] == "ex-yoga" and "record-only" in nr["note"]


def test_a_split_stopped_by_the_push_is_finished_by_a_rerun(
        docs, apple, state, monkeypatch, capsys):
    """Seen 2026-12-17: the push timed out after the singles
    were made and bound. data-split is written only after the removal, and
    a rerun confirms the bound singles and removes the series."""
    taken_in(apple, docs)
    good = ek_put.sync_and_wait
    monkeypatch.setattr(ek_put, "sync_and_wait",
                        lambda ids, timeout=None: (None, {i: [] for i in ids}))

    assert split() == 1
    assert "data-split" not in attrs_of(docs, "ex-yoga")
    assert len(series_items(apple)) == 8 and len(singles(apple)) == 8

    monkeypatch.setattr(ek_put, "sync_and_wait", good)
    capsys.readouterr()
    assert split() == 0

    assert series_items(apple) == [] and len(singles(apple)) == 8
    assert attrs_of(docs, "ex-yoga")["data-split"] == TODAY.isoformat()
    out = lines(capsys)
    made = [l for l in out if l.get("split") == "made"][0]
    assert made["created"] == 0 and made["resumed"] == 8
    done = [l for l in out if l.get("split") == "done"][0]
    assert done["series_left"] == 0 and not done["twice"]


def test_an_entry_marked_split_whose_series_is_still_there_is_finished(
        docs, apple, state, monkeypatch, capsys):
    """The state the older code left: data-split written, the singles
    bound, the series still in Calendar."""
    taken_in(apple, docs)
    good = ek_put.sync_and_wait
    monkeypatch.setattr(ek_put, "sync_and_wait",
                        lambda ids, timeout=None: (None, {i: [] for i in ids}))
    assert split() == 1
    ek_put._mark_split(str(docs / LEDGER), "ex-yoga", TODAY)
    monkeypatch.setattr(ek_put, "sync_and_wait", good)

    assert split() == 0

    assert series_items(apple) == [] and len(singles(apple)) == 8


def test_mirror_round_trips_alarms_apple_returns_in_any_order(
        docs, apple, state, capsys):
    """A series' singles can have two alarms; EventKit hands them back in no fixed
    order, and --mirror rewrote them on every pass."""
    taken_in(apple, docs)
    for e in series_items(apple):
        e._alarms = [Alarm(-900), Alarm(-1800)]
    assert split() == 0
    a = attrs_of(docs, "ex-yoga-20261123")
    assert json.loads(a["data-alarms"]) == [{"relativeOffset": -1800},
                                            {"relativeOffset": -900}]
    for e in singles(apple):
        e._alarms.reverse()                     # the next read, other order
    capsys.readouterr()

    assert ek_put.main(["split", "--mirror", "ex-yoga"]) == 0
    assert lines(capsys)[-1]["written"] == 0
    for e in singles(apple):
        e._alarms.reverse()
    assert ek_put.main(["split", "--mirror", "ex-yoga"]) == 0
    assert lines(capsys)[-1]["written"] == 0
