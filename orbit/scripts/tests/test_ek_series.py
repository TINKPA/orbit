"""Recurring Apple Calendar series in the ledgers (references/ek.md, "Series").

One series entry per series (record-only, data-series-uid, data-recurrence),
and one record-only occurrence div per occurrence that has happened, written
by the catch-up. Everything runs against the in-memory Apple of
test_ek_intake, extended with what a series has: a master item (the one
calendarItemsWithExternalIdentifier_ returns), occurrence dates, detached
(moved) occurrences. Nothing reaches EventKit.
"""

import datetime
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ek_put  # noqa: E402
import ek_shared  # noqa: E402
import ek_sync  # noqa: E402
import ek_untracked  # noqa: E402
from test_ek_intake import (D, Day, Ev, FakeApple, Rule, attrs_of,  # noqa: E402,F401
                            docs, ts)

TODAY = datetime.date(2026, 12, 17)
LEDGER = "20_Areas/Example_Area/admin/calendar.html"
OTHER = "20_Areas/Other_Area/admin/calendar.html"


class Occ(Ev):
    """One occurrence of a series as eventsMatchingPredicate_ returns it."""

    def __init__(self, *a, occurrence=None, detached=False, master=False, **k):
        super().__init__(*a, **k)
        self._occ = D(ts(occurrence)) if occurrence else self._start
        self._detached, self.master = detached, master

    def occurrenceDate(self):
        return self._occ

    def isDetached(self):
        return self._detached


class SeriesApple(FakeApple):
    def __init__(self):
        super().__init__()
        self.saves = []

    def series(self, uid, title, slots, rule, cal="Personal", minutes=60,
               moved=None, cancelled=(), all_day=False):
        """slots: the series' start instants (the first is the master);
        moved: {slot: new start}; cancelled: slots with no occurrence."""
        moved = moved or {}
        out = []
        for n, s in enumerate(slots):
            if s in cancelled:
                continue
            start = moved.get(s, s)
            if all_day:
                end = start[:10] + "T23:59:59" + start[19:]
            else:
                end = (datetime.datetime.fromisoformat(start) +
                       datetime.timedelta(minutes=minutes)).isoformat()
            ev = Occ(uid, title, start, end, cal=self.cals[cal], rules=[rule],
                     occurrence=s, detached=s in moved, master=n == 0,
                     all_day=all_day)
            self.events.append(ev)
            out.append(ev)
        return out

    def calendarItemsWithExternalIdentifier_(self, uid):
        # EventKit: a series answers with its master, plus one item per
        # detached occurrence; a plain event with itself
        return [e for e in self.events if e.uid == uid
                and (not isinstance(e, Occ) or e.master or e._detached)]

    def saveEvent_span_commit_error_(self, ev, span, commit, err):
        self.saves.append(ev.uid)
        return True, None


@pytest.fixture
def apple(monkeypatch):
    a = SeriesApple()
    monkeypatch.setattr(ek_sync, "_ek", lambda entity=None: (a, FakeApple, None))

    def no_build(*x, **k):
        raise AssertionError("the push tried to create a new Apple event")
    monkeypatch.setattr(ek_sync, "_build_event", no_build)
    monkeypatch.setattr(ek_untracked, "ask",
                        lambda req, timeout=None: ek_untracked.answer(req, a, FakeApple))
    monkeypatch.setattr(ek_put, "_today", lambda: TODAY)
    return a


WEEKLY = Rule(1, days=[Day(2)])
MONDAYS = ["2026-11-%02dT18:00:00-08:00" % d for d in (2, 9, 16, 23, 30)] + \
          ["2026-12-%02dT18:00:00-08:00" % d for d in (7, 14, 21, 28)]


def yoga(apple, **k):
    """Monday yoga: the 9th moved to Tuesday 19:00, the 16th cancelled."""
    return apple.series("S-YOGA", "瑜伽课", MONDAYS, WEEKLY,
                        moved={MONDAYS[1]: "2026-11-10T19:00:00-08:00"},
                        cancelled=(MONDAYS[2],), **k)


def series_div(i="ex-yoga", uid="S-YOGA", title="Yoga class", extra=""):
    return ('<div class="ek-event" id="%s" data-series-uid="%s"%s>\n  %s\n'
            '  <p>Weekly class at the studio.</p>\n</div>' % (i, uid, extra, title))


def put(text, ledger=LEDGER):
    return ek_put.main(["put", ledger], stdin=text)


def lines(capsys):
    return [json.loads(l) for l in capsys.readouterr().out.splitlines()
            if l.startswith("{")]


def items(docs, ledger=LEDGER):
    p = docs / ledger
    return ek_sync.extract(str(p)) if p.exists() else []


def occurrences(docs, sid="ex-yoga", ledger=LEDGER):
    return {it["attrs"]["id"]: it["attrs"] for it in items(docs, ledger)
            if it["attrs"].get("data-series") == sid}


# --------------------------------------------------------------------------
# taking a series in
# --------------------------------------------------------------------------

def test_taking_a_series_in_writes_the_entry_and_backfills_the_past(
        docs, apple, capsys):
    yoga(apple)
    notes = [(e.uid, e.notes()) for e in apple.events]

    assert put(series_div()) == 0

    s = attrs_of(docs, "ex-yoga")
    assert s["data-sync"] == "no" and s["data-series-uid"] == "S-YOGA"
    assert s["data-recurrence"] == "FREQ=WEEKLY;BYDAY=MO"
    assert (s["data-start"], s["data-end"]) == ("2026-11-02T18:00:00-08:00",
                                                "2026-11-02T19:00:00-08:00")
    assert s["data-calendar"] == "Personal"
    assert "data-uid" not in s
    occ = occurrences(docs)
    # up to yesterday; the moved one at its moved time, the cancelled one not
    assert sorted(occ) == ["ex-yoga-20261102", "ex-yoga-20261110",
                           "ex-yoga-20261123", "ex-yoga-20261130",
                           "ex-yoga-20261207", "ex-yoga-20261214"]
    moved = occ["ex-yoga-20261110"]
    assert (moved["data-start"], moved["data-end"]) == (
        "2026-11-10T19:00:00-08:00", "2026-11-10T20:00:00-08:00")
    assert moved["data-occurrence"] == "2026-11-09T18:00:00-08:00"
    assert all(a["data-sync"] == "no" and "data-uid" not in a
               and a["data-calendar"] == "Personal" for a in occ.values())
    titles = {it["attrs"]["id"]: it["title"] for it in items(docs)}
    assert titles["ex-yoga-20261123"] == "Yoga class"
    # Apple untouched: no save, no token, no new item
    assert apple.saves == [] and apple.saved == []
    assert [(e.uid, e.notes()) for e in apple.events] == notes
    out = lines(capsys)
    cu = [l for l in out if l.get("catchup") == "series"]
    assert cu and cu[0]["series"] == "ex-yoga" and cu[0]["written"] == 6
    v = [l for l in out if l.get("sync") in ("verdict", "no-op")]
    assert all(l["ok"] for l in v)


def test_the_push_leaves_series_and_occurrences_alone(docs, apple):
    yoga(apple)
    assert put(series_div()) == 0
    os.remove(ek_sync.PENDING_PATH)              # the old ledger-wins-all rule
    ek_sync._run("push", ek_sync.discover())     # _build_event would raise
    assert apple.saves == [] and apple.saved == []
    assert all(e.notes() is None for e in apple.events)


def test_untracked_treats_a_held_series_as_tracked(docs, apple):
    yoga(apple)
    apple.add("H-1", "Haircut", "2026-11-05T10:00:00-08:00",
              "2026-11-05T10:30:00-08:00")
    recs, _ = ek_untracked.untracked(datetime.date(2026, 1, 1),
                                     datetime.date(2027, 1, 1))
    assert {r["uid"] for r in recs} == {"S-YOGA", "H-1"}
    assert put(series_div()) == 0
    recs, _ = ek_untracked.untracked(datetime.date(2026, 1, 1),
                                     datetime.date(2027, 1, 1))
    assert [r["uid"] for r in recs] == ["H-1"]


def test_a_daily_all_day_series_gets_one_div_per_day(docs, apple):
    days = ["2026-12-%02dT00:00:00-08:00" % d for d in range(10, 20)]
    apple.series("S-MED", "冥想", days, Rule(0), all_day=True)
    assert put(series_div("ex-med", "S-MED", "Meditation")) == 0
    s = attrs_of(docs, "ex-med")
    assert s["data-recurrence"] == "FREQ=DAILY" and s["data-start"] == "2026-12-10"
    occ = occurrences(docs, "ex-med")
    assert sorted(occ) == ["ex-med-202612%02d" % d for d in range(10, 17)]
    assert occ["ex-med-20261210"]["data-start"] == "2026-12-10"
    assert occ["ex-med-20261210"]["data-occurrence"] == "2026-12-10"


# --------------------------------------------------------------------------
# the catch-up: idempotent, restart-safe, follows Apple
# --------------------------------------------------------------------------

def test_catchup_never_writes_an_occurrence_twice(docs, apple, capsys,
                                                  monkeypatch):
    yoga(apple)
    assert put(series_div()) == 0
    before = (docs / LEDGER).read_text(encoding="utf-8")

    assert ek_put.main(["catchup"]) == 0
    assert (docs / LEDGER).read_text(encoding="utf-8") == before

    # a week later: only the new one
    monkeypatch.setattr(ek_put, "_today", lambda: datetime.date(2026, 12, 24))
    capsys.readouterr()
    assert ek_put.main(["catchup"]) == 0
    occ = occurrences(docs)
    assert len(occ) == 7 and "ex-yoga-20261221" in occ
    out = lines(capsys)
    assert next(l for l in out if l.get("catchup") == "series")["written"] == 1


def test_an_interrupted_catchup_picks_up_where_it_stopped(docs, apple):
    yoga(apple)
    assert put(series_div()) == 0
    # as if a run died before this occurrence was written
    p = docs / LEDGER
    text = p.read_text(encoding="utf-8")
    span = ek_put.div_span(text, "ex-yoga-20261207")
    p.write_text(text[:span[0]] + text[span[1]:], encoding="utf-8")
    assert "ex-yoga-20261207" not in occurrences(docs)

    assert ek_put.catchup(out=lambda o: None) == 0
    assert "ex-yoga-20261207" in occurrences(docs)
    assert len(occurrences(docs)) == 6


def test_two_occurrences_on_one_day_get_the_time_in_the_id(docs, apple):
    days = ["2026-12-%02dT07:00:00-08:00" % d for d in range(5, 12)]
    apple.series("S-RUN", "Run", days, Rule(0),
                 moved={days[2]: "2026-12-08T20:00:00-08:00"})
    assert put(series_div("ex-run", "S-RUN", "Morning run")) == 0
    occ = occurrences(docs, "ex-run")
    assert occ["ex-run-20261208"]["data-start"] == "2026-12-08T07:00:00-08:00"
    assert occ["ex-run-20261208-2000"]["data-occurrence"] == \
        "2026-12-07T07:00:00-08:00"
    assert "ex-run-20261207" not in occ and len(occ) == 7
    assert ek_put.catchup(out=lambda o: None) == 0
    assert len(occurrences(docs, "ex-run")) == 7


def test_an_occurrence_moved_after_it_was_written_follows_apple(docs, apple,
                                                                capsys):
    evs = yoga(apple)
    assert put(series_div()) == 0
    ev = next(e for e in evs if e.startDate().timeIntervalSince1970()
              == ts("2026-11-30T18:00:00-08:00"))
    ev.setStartDate_(D(ts("2026-11-30T17:00:00-08:00")))
    ev.setEndDate_(D(ts("2026-11-30T18:30:00-08:00")))
    capsys.readouterr()

    assert ek_put.main(["catchup"]) == 0
    a = occurrences(docs)["ex-yoga-20261130"]
    assert (a["data-start"], a["data-end"]) == ("2026-11-30T17:00:00-08:00",
                                                "2026-11-30T18:30:00-08:00")
    moved = [l for l in lines(capsys) if l.get("catchup") == "occurrence-moved"]
    assert moved and moved[0]["div"] == "ex-yoga-20261130"


def test_an_occurrence_deleted_after_it_was_written_is_reported_and_kept(
        docs, apple, capsys):
    evs = yoga(apple)
    assert put(series_div()) == 0
    apple.events.remove(next(e for e in evs if e.startDate().timeIntervalSince1970()
                             == ts("2026-12-07T18:00:00-08:00")))
    capsys.readouterr()
    assert ek_put.main(["catchup"]) == 0
    assert "ex-yoga-20261207" in occurrences(docs)
    gone = [l for l in lines(capsys) if l.get("catchup") == "occurrence-gone"]
    assert gone and gone[0]["div"] == "ex-yoga-20261207"


def test_a_series_edited_in_calendar_updates_its_entry(docs, apple, capsys):
    evs = yoga(apple)
    assert put(series_div()) == 0
    # "this and future events" ends the old series; Apple sets an UNTIL
    ended = Rule(1, days=[Day(2)], until=ts("2026-12-01T07:59:59+00:00"))
    for e in evs:
        e._rules = [ended]
    capsys.readouterr()
    assert ek_put.main(["catchup"]) == 0
    s = attrs_of(docs, "ex-yoga")
    assert s["data-recurrence"] == "FREQ=WEEKLY;BYDAY=MO;UNTIL=20261201T075959Z"
    out = lines(capsys)
    upd = [l for l in out if l.get("catchup") == "series-updated"]
    assert upd and "data-recurrence" in upd[0]["changed"]
    assert next(l for l in out if l.get("catchup") == "series")["ended"] is True


def test_a_series_whose_uid_is_gone_is_reported_not_guessed(docs, apple, capsys):
    evs = yoga(apple)
    assert put(series_div()) == 0
    before = (docs / LEDGER).read_text(encoding="utf-8")
    for e in evs:                       # uid changed: same events, new uid
        e.uid = "S-NEW"
    capsys.readouterr()
    assert ek_put.main(["catchup"]) == 1
    assert (docs / LEDGER).read_text(encoding="utf-8") == before
    gone = [l for l in lines(capsys) if l.get("catchup") == "series-gone"]
    assert gone and gone[0]["series"] == "ex-yoga" and gone[0]["uid"] == "S-YOGA"


def test_a_series_whose_uid_changed_can_be_pointed_at_the_new_one(docs, apple):
    evs = yoga(apple)
    assert put(series_div()) == 0
    for e in evs:
        e.uid = "S-NEW"
    assert put(series_div(uid="S-NEW")) == 0
    assert attrs_of(docs, "ex-yoga")["data-series-uid"] == "S-NEW"
    assert len(occurrences(docs)) == 6          # nothing written twice


def test_a_series_is_not_pointed_elsewhere_while_its_uid_lives(docs, apple,
                                                               capsys):
    yoga(apple)
    apple.series("S-2", "Other", MONDAYS[:3], WEEKLY)
    assert put(series_div()) == 0
    capsys.readouterr()
    assert put(series_div(uid="S-2")) == 1
    err = next(l["err"] for l in lines(capsys) if l.get("ok") is False)
    assert "still names" in err
    assert attrs_of(docs, "ex-yoga")["data-series-uid"] == "S-YOGA"


def test_catchup_reads_only_the_named_series(docs, apple, capsys):
    yoga(apple)
    apple.series("S-RUN", "Run", ["2026-12-%02dT07:00:00-08:00" % d
                                  for d in range(10, 13)], Rule(0))
    assert put(series_div()) == 0
    assert put(series_div("ex-run", "S-RUN", "Morning run")) == 0
    capsys.readouterr()
    assert ek_put.main(["catchup", "ex-run"]) == 0
    assert {l["series"] for l in lines(capsys)
            if l.get("catchup") == "series"} == {"ex-run"}
    assert ek_put.main(["catchup", "ex-nope"]) == 1


def test_catchup_starts_two_years_back_for_an_old_series(docs, apple):
    slots = ["%d-06-01T09:00:00-07:00" % y for y in range(2020, 2027)]
    apple.series("S-OLD", "Checkup", slots, Rule(3))
    assert put(series_div("ex-chk", "S-OLD", "Annual checkup")) == 0
    assert attrs_of(docs, "ex-chk")["data-start"] == "2020-06-01T09:00:00-07:00"
    assert sorted(occurrences(docs, "ex-chk")) == ["ex-chk-20250601",
                                                   "ex-chk-20260601"]


# --------------------------------------------------------------------------
# refusals
# --------------------------------------------------------------------------

def _refused(docs, apple, text, capsys, ledger=LEDGER):
    path = docs / ledger
    before = path.read_text(encoding="utf-8") if path.exists() else None
    capsys.readouterr()
    assert put(text, ledger) == 1
    assert (path.read_text(encoding="utf-8") if path.exists() else None) == before
    assert apple.saves == [] and apple.saved == []
    return next(l["err"] for l in lines(capsys) if l.get("ok") is False)


def test_a_single_event_is_not_a_series(docs, apple, capsys):
    apple.add("H-1", "Haircut", "2026-11-05T10:00:00-08:00",
              "2026-11-05T10:30:00-08:00")
    err = _refused(docs, apple, series_div("ex-hair", "H-1", "Haircut"), capsys)
    assert "not a recurring series" in err and "data-uid" in err


def test_a_series_id_carries_no_date(docs, apple, capsys):
    yoga(apple)
    err = _refused(docs, apple, series_div("ex-yoga-20261102"), capsys)
    assert "no date" in err


def test_one_series_one_entry(docs, apple, capsys):
    yoga(apple)
    assert put(series_div()) == 0
    err = _refused(docs, apple, series_div("oth-yoga"), capsys, OTHER)
    assert "already held by ex-yoga" in err


@pytest.mark.parametrize("extra,why", [
    (' data-uid="S-YOGA"', "never both"),
    (' data-sync="yes"', 'data-sync="no"'),
    (' data-series="ex-x"', "never both"),
])
def test_a_series_entry_stays_record_only(docs, apple, capsys, extra, why):
    yoga(apple)
    err = _refused(docs, apple, series_div(extra=extra), capsys)
    assert why in err


def test_a_series_outside_the_allowed_calendars_is_refused(docs, apple, capsys):
    from test_ek_intake import Cal
    apple.cals["Work"] = Cal("Work")
    yoga(apple, cal="Work")
    err = _refused(docs, apple, series_div(), capsys)
    assert "calendar 'Work'" in err


def test_without_apple_a_series_is_not_taken_in(docs, apple, capsys,
                                                monkeypatch):
    yoga(apple)

    def down(req, timeout=None):
        raise ek_untracked.Unanswered("no answer within 300s")
    monkeypatch.setattr(ek_untracked, "ask", down)
    err = _refused(docs, apple, series_div(), capsys)
    assert "cannot check" in err


def test_set_cannot_touch_the_series_fields(docs, apple, capsys):
    yoga(apple)
    assert put(series_div()) == 0
    for pair in ("data-series-uid=S-2", "data-series=ex-x",
                 "data-occurrence=2026-11-02", "data-sync=yes"):
        div = "ex-yoga" if "uid" in pair else "ex-yoga-20261102"
        capsys.readouterr()
        assert ek_put.main(["set", div, pair]) == 1, pair


def test_a_reput_occurrence_keeps_its_series_fields(docs, apple):
    yoga(apple)
    assert put(series_div()) == 0
    a = occurrences(docs)["ex-yoga-20261123"]
    text = ('<div class="ek-event" id="ex-yoga-20261123" data-start="%s" '
            'data-end="%s">\n  Yoga class\n  <p>Hard one.</p>\n</div>'
            % (a["data-start"], a["data-end"]))
    assert put(text) == 0
    b = occurrences(docs)["ex-yoga-20261123"]
    assert b["data-sync"] == "no" and b["data-series"] == "ex-yoga"
    assert b["data-occurrence"] == a["data-occurrence"]
    assert apple.saves == [] and apple.saved == []


# --------------------------------------------------------------------------
# the daily run: inside the scheduled reverse job, once a day
# --------------------------------------------------------------------------

def test_the_reverse_job_runs_the_catchup_once_a_day(docs, apple, monkeypatch,
                                                     tmp_path):
    yoga(apple)
    assert put(series_div()) == 0
    p = docs / LEDGER
    text = p.read_text(encoding="utf-8")
    span = ek_put.div_span(text, "ex-yoga-20261214")
    p.write_text(text[:span[0]] + text[span[1]:], encoding="utf-8")
    state = tmp_path / "state/series-catchup.json"
    monkeypatch.setattr(ek_sync, "SERIES_STATE", str(state))
    monkeypatch.setattr(ek_sync, "_series_today", lambda: TODAY)
    monkeypatch.setattr(ek_sync, "lock_age", lambda: None)
    monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--reverse-only"])

    ek_sync.main()

    assert "ex-yoga-20261214" in occurrences(docs)
    st = json.loads(state.read_text())
    assert st["date"] == "2026-12-17" and st["ok"] is True
    # the second run that day reads nothing
    monkeypatch.setattr(ek_untracked, "answer",
                        lambda *a, **k: pytest.fail("asked Apple twice a day"))
    ek_sync.main()


def test_a_failed_daily_catchup_is_tried_again_next_run(docs, apple, monkeypatch,
                                                         tmp_path):
    yoga(apple)
    assert put(series_div()) == 0
    state = tmp_path / "state/series-catchup.json"
    monkeypatch.setattr(ek_sync, "SERIES_STATE", str(state))
    monkeypatch.setattr(ek_sync, "_series_today", lambda: TODAY)

    def broken(*a, **k):
        raise RuntimeError("store hiccup")
    monkeypatch.setattr(ek_untracked, "answer", broken)
    ek_sync.series_daily()                       # never raises
    assert not state.exists()
    crash = [l for l in ek_put._push_lines if l.get("catchup") == "crash"]
    assert crash


def test_the_daily_catchup_waits_while_a_hand_edit_holds_the_lock(
        docs, apple, monkeypatch, tmp_path):
    state = tmp_path / "state/series-catchup.json"
    monkeypatch.setattr(ek_sync, "SERIES_STATE", str(state))
    monkeypatch.setattr(ek_sync, "lock_age", lambda: 60.0)
    monkeypatch.setattr(ek_untracked, "answer",
                        lambda *a, **k: pytest.fail("ran under the hand lock"))
    ek_sync.series_daily()
    assert not state.exists()


# --------------------------------------------------------------------------
# same-day warnings and audit
# --------------------------------------------------------------------------

def test_same_day_never_pairs_a_series_with_itself(docs, apple, capsys):
    days = ["2026-12-%02dT07:00:00-08:00" % d for d in range(5, 12)]
    apple.series("S-RUN", "Run", days, Rule(0),
                 moved={days[2]: "2026-12-08T20:00:00-08:00"})
    assert put(series_div("ex-run", "S-RUN", "Morning Run")) == 0
    assert not [l for l in lines(capsys) if l.get("warn") == "same-day"]
    # a single event the same day with a name in common is still named
    single = ('<div class="ek-event" id="ex-race-20261208" data-sync="no"'
              ' data-calendar="Personal"'
              ' data-start="2026-12-08T07:00:00-08:00"'
              ' data-end="2026-12-08T08:00:00-08:00">\n  Charity Run\n</div>')
    assert put(single) == 0
    warns = [l for l in lines(capsys) if l.get("warn") == "same-day"]
    assert warns and {w["other"] for w in warns} <= {
        "ex-run", "ex-run-20261208", "ex-run-20261208-2000"}
    assert "ex-run-20261208" in {w["other"] for w in warns}


def test_twins_skip_one_series_and_catch_an_occurrence_written_twice():
    t = lambda iso: datetime.datetime.fromisoformat(iso).timestamp()  # noqa: E731
    ev = [
        (t("2026-12-08T07:00:00-08:00"), "A", "run-20261208", "Morning Run", "run"),
        (t("2026-12-08T07:30:00-08:00"), "A", "run-20261208-0730", "Morning Run", "run"),
        (t("2026-12-08T07:10:00-08:00"), "A", "race-20261208", "Charity Run", None),
        (t("2026-12-09T07:00:00-08:00"), "A", "run-20261209", "Morning Run", "run"),
        (t("2026-12-09T07:05:00-08:00"), "B", "b-run-20261209", "Run club", None),
        (t("2026-12-10T07:00:00-08:00"), "A", "x-1", "Dinner Acme", None),
        (t("2026-12-10T07:05:00-08:00"), "A", "x-2", "Acme Dinner", None),
    ]
    pairs = {(a[2], b[2]) for a, b in ek_shared.twins(ev)}
    assert ("run-20261208", "run-20261208-0730") not in pairs
    assert ("run-20261208", "race-20261208") in pairs or \
        ("race-20261208", "run-20261208") in pairs
    assert ("run-20261209", "b-run-20261209") in pairs
    assert ("x-1", "x-2") not in pairs           # one home, no series: as before


def test_audit_leaves_one_series_alone_and_names_a_twin(tmp_path, monkeypatch):
    root = tmp_path / "root"
    led = root / "20_Areas/Running/admin/calendar.html"
    led.parent.mkdir(parents=True)
    occ = ('<div class="ek-event" id="run-{d}{x}" data-sync="no" data-series="run"'
           ' data-occurrence="2026-12-{dd}T07:00:00-08:00"'
           ' data-start="2026-12-{dd}T{hh}:00:00-08:00"'
           ' data-end="2026-12-{dd}T{hh}:30:00-08:00">Morning Run</div>')
    led.write_text(
        "<body>\n"
        '<div class="ek-event" id="run" data-sync="no" data-series-uid="S"'
        ' data-recurrence="FREQ=DAILY" data-start="2026-12-08T07:00:00-08:00"'
        ' data-end="2026-12-08T07:30:00-08:00">Morning Run</div>\n'
        + occ.format(d="20261208", x="", dd="08", hh="07")
        + occ.format(d="20261208", x="-0730", dd="08", hh="07").replace(
            "T07:00:00-08:00\" data-end", "T07:30:00-08:00\" data-end")
        + occ.format(d="20261209", x="", dd="09", hh="07")
        + '<div class="ek-event" id="race-20261209" data-start='
        '"2026-12-09T07:15:00-08:00" data-end="2026-12-09T08:00:00-08:00">'
        "Charity Run</div>\n</body>\n", encoding="utf-8")
    cfg = type("C", (), {"root": str(root), "homes": ["20_Areas/*"],
                         "homes_vocab": "", "shared_mount": ""})()
    out = []
    monkeypatch.setattr(ek_put, "emit", out.append)
    monkeypatch.setattr(ek_shared, "_homes_or_none", lambda c, e: ([], True))
    ek_shared.audit(cfg, ek_put)
    twice = [l["ids"] for l in out if l.get("audit") == "maybe-twice"]
    assert twice == [["run-20261209", "race-20261209"]]


def test_a_gone_series_from_the_daily_run_shows_in_audit(docs, apple,
                                                         monkeypatch, tmp_path):
    evs = yoga(apple)
    assert put(series_div()) == 0
    for e in evs:
        e.uid = "S-NEW"
    state = tmp_path / "state/series-catchup.json"
    monkeypatch.setattr(ek_sync, "SERIES_STATE", str(state))
    monkeypatch.setattr(ek_sync, "_series_today", lambda: TODAY)
    ek_sync.series_daily()
    st = json.loads(state.read_text())
    assert st["ok"] is False and st["problems"] == [
        {"catchup": "series-gone", "series": "ex-yoga", "uid": "S-YOGA"}]
    cfg = type("C", (), {"root": str(docs), "homes": ["20_Areas/*"],
                         "homes_vocab": "", "shared_mount": "",
                         "state_dir": str(tmp_path / "state")})()
    out = []
    monkeypatch.setattr(ek_put, "emit", out.append)
    monkeypatch.setattr(ek_shared, "_homes_or_none", lambda c, e: ([], True))
    ek_shared.audit(cfg, ek_put)
    sc = [l for l in out if l.get("audit") == "series-catchup"]
    assert sc and sc[0]["problems"][0]["series"] == "ex-yoga"


def test_an_occurrence_div_must_say_record_only(docs, apple, capsys):
    text = ('<div class="ek-event" id="ex-yoga-20261102" data-series="ex-yoga"'
            ' data-start="2026-11-02T18:00:00-08:00"'
            ' data-end="2026-11-02T19:00:00-08:00">\n  Yoga class\n</div>')
    err = _refused(docs, apple, text, capsys)
    assert 'data-sync="no"' in err


def test_catchup_leaves_a_shared_home_to_the_owners_side(docs, apple,
                                                         monkeypatch):
    """A member sees a shared Family series too; only the owner's side,
    which writes shared homes, may append its occurrences."""
    yoga(apple)
    assert put(series_div()) == 0
    n = len(occurrences(docs))
    monkeypatch.setattr(ek_put, "_today", lambda: datetime.date(2026, 12, 24))
    monkeypatch.setattr(ek_put.ek_shared, "shared_rel",
                        lambda cfg, p: "20_Areas/Example" if p.endswith(
                            "calendar.html") else None)
    assert ek_put.main(["catchup"]) == 0
    assert len(occurrences(docs)) == n


def test_occurrences_carry_the_series_data_here(docs, apple):
    """A series filed here on purpose (data-here) passes that on, so audit
    does not call each occurrence misfiled."""
    yoga(apple)
    assert put(series_div(extra=' data-here="20_Areas/Other"')) == 0
    occ = occurrences(docs)
    assert occ and all(a.get("data-here") == "20_Areas/Other"
                       for a in occ.values())


def test_a_member_does_not_take_in_a_series_both_people_see(docs, apple,
                                                            monkeypatch):
    """Nothing in Apple marks a series as taken in, and the member cannot
    read the owner's own ledgers: a Family series is the owner's to take."""
    monkeypatch.setattr(ek_put, "_vocab_on_mount", lambda: True)
    monkeypatch.setattr(ek_put, "_both_see", lambda: {"Personal"})
    apple.series("S-FAM", "Movie night", MONDAYS, WEEKLY)
    assert put(series_div(i="ex-movie", uid="S-FAM")) == 1
    assert not occurrences(docs, sid="ex-movie")


def test_a_detached_occurrence_with_a_rid_uid_is_written_and_not_listed(
        docs, apple):
    """Real EventKit gives an occurrence moved on its own the series uid
    plus "/RID=<n>": it is still one of the series' occurrences."""
    yoga(apple)
    for e in apple.events:
        if getattr(e, "_detached", False):
            e.uid = "S-YOGA/RID=780904800"
    assert put(series_div()) == 0
    occ = occurrences(docs)
    assert "ex-yoga-20261110" in occ
    recs, _ = ek_untracked.untracked(datetime.date(2026, 10, 1),
                                     datetime.date(2026, 12, 20))
    assert not [r for r in recs if r["uid"].startswith("S-YOGA")]


def test_a_series_ended_by_count_reads_ended(docs, apple, capsys):
    apple.series("S-CNT", "Lab", MONDAYS[:3], Rule(1, days=[Day(2)], count=3))
    capsys.readouterr()
    assert put(series_div(i="ex-lab", uid="S-CNT", title="Lab")) == 0
    cu = [l for l in lines(capsys) if l.get("catchup") == "series"]
    assert cu and cu[0]["written"] == 3 and cu[0]["ended"] is True
