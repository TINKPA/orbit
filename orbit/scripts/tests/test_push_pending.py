"""The ledger wins a push only for the events written since the last good push.

Every other event keeps what the user did in Calendar: its drag is read back
into the ledger, never pushed over. ek_put records the ids it writes in
<state_dir>/push-pending.json; a push sends those with the ledger winning and
clears them only once it has really sent them. Missing or unreadable state
falls back to the old rule (ledger wins for every event) and says so.

Apple is an in-memory fake; nothing here reaches EventKit.
"""

import datetime
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ek_put  # noqa: E402
import ek_sync  # noqa: E402
from test_ek_sync import FakeAlarm, FakeCal, FakeEKEvent  # noqa: E402

A_OLD = ("2026-12-11T19:00:00-08:00", "2026-12-11T21:00:00-08:00")
A_NEW = ("2026-12-12T19:00:00-08:00", "2026-12-12T21:00:00-08:00")
B_LEDGER = ("2026-12-04T19:00:00-08:00", "2026-12-04T21:00:00-08:00")
B_DRAGGED = ("2026-12-18T19:00:00-08:00", "2026-12-18T21:00:00-08:00")

DIV = ('<div class="ek-event" id="{id}" data-uid="UID-{id}"\n'
       '     data-start="{s}" data-end="{e}" data-calendar="Personal">\n'
       '  {title}\n'
       '</div>')
DAY = ('<div class="ek-event" id="{id}" data-uid="UID-{id}"\n'
       '     data-start="{s}" data-calendar="Personal">\n'
       '  {title}\n'
       '</div>')


def ts(iso):
    return datetime.datetime.fromisoformat(iso).timestamp()


class Store:
    def __init__(self, events, fail_save=()):
        self.events = events             # uid -> FakeEKEvent
        self.saved = []
        self.fail_save = set(fail_save)

    def calendarItemsWithExternalIdentifier_(self, uid):
        ev = self.events.get(uid)
        return [ev] if ev is not None else []

    def saveEvent_span_commit_error_(self, ev, span, commit, err):
        if ev.eventIdentifier() in self.fail_save:
            return False, "disk full"
        self.saved.append(ev)
        return True, None


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A ledger with events a and b, Apple holding both, every other pass off."""
    led = tmp_path / "20_Areas/Example_Area/admin/calendar.html"
    led.parent.mkdir(parents=True)
    led.write_text("<body>\n" + DIV.format(id="a", s=A_OLD[0], e=A_OLD[1],
                                           title="Concert") + "\n\n" +
                   DIV.format(id="b", s=B_LEDGER[0], e=B_LEDGER[1],
                              title="Movie night") + "\n</body>\n",
                   encoding="utf-8")
    items = {i["attrs"]["id"]: i for i in ek_sync.extract(str(led))}

    def apple(eid, start, end, **kw):
        return FakeEKEvent(start, end, uid="UID-" + eid,
                           title=ek_sync.event_title(items[eid]),
                           notes=ek_sync.event_description(items[eid]),
                           alarms=[FakeAlarm(offset=0)], **kw)

    store = Store({"UID-a": apple("a", *A_OLD), "UID-b": apple("b", *B_DRAGGED)})
    monkeypatch.setattr(ek_sync, "_ek", lambda entity=None: (store, object(), None))
    monkeypatch.setattr(ek_sync, "_writable_calendars",
                        lambda s, k: {n: FakeCal(n) for n in ek_sync.ALLOWED_CALENDARS})
    monkeypatch.setattr(ek_sync, "_scan_tokens", lambda s, c, i: {})
    monkeypatch.setattr(ek_sync, "_scan_calendar", lambda s, c, i: ({}, []))
    for name in ("delete_pass", "reverse_pass"):
        monkeypatch.setattr(ek_sync, name, lambda items, **kw: set())
    monkeypatch.setattr(ek_sync, "complete_pass", lambda items: None)
    monkeypatch.setattr(ek_sync, "sync_reminders", lambda items, **kw: None)
    monkeypatch.setattr(ek_sync, "orphan_report", lambda claimed: 0)
    out = []
    monkeypatch.setattr(ek_sync, "emit", out.append)
    return {"led": led, "store": store, "emits": out, "apple": apple}


def edit_a(world, start, end):
    """What ek_put does: record the id, then write the ledger."""
    ek_sync.mark_pending(["a"])
    p = str(world["led"])
    ek_sync.patch_source_div(p, "a", {"data-start": start, "data-end": end})


def div(world, eid):
    return next(i for i in ek_sync.extract(str(world["led"]))
                if i["attrs"]["id"] == eid)["attrs"]


def apple_start(world, eid):
    return world["store"].events["UID-" + eid].startDate().timeIntervalSince1970()


def confirmed(world):
    """A state file a previous good push has confirmed."""
    ek_sync.settle_pending({}, set(), set())
    world["emits"].clear()


# --------------------------------------------------------------------------

def test_a_push_sends_the_written_event_and_reads_the_dragged_one_back(world):
    confirmed(world)
    edit_a(world, *A_NEW)

    ek_sync._run("push", [str(world["led"])])

    assert apple_start(world, "a") == ts(A_NEW[0])           # ledger won for a
    assert div(world, "b")["data-start"] == B_DRAGGED[0]     # Apple won for b
    assert apple_start(world, "b") == ts(B_DRAGGED[0])
    assert ek_sync.load_pending()[0]["ids"] == {}             # a was sent
    assert world["emits"][-1]["run"] == "ok"


def test_without_state_the_old_rule_holds_and_the_log_says_so(world):
    edit_a(world, *A_NEW)
    os.unlink(ek_sync.PENDING_PATH)

    ek_sync._run("push", [str(world["led"])])

    assert apple_start(world, "a") == ts(A_NEW[0])
    assert apple_start(world, "b") == ts(B_LEDGER[0])        # today's behaviour
    assert [e for e in world["emits"] if e.get("push-state") == "fallback"]
    st, _ = ek_sync.load_pending()
    assert st["complete"] is True and st["ids"] == {}         # next push is exact


def test_a_state_first_written_by_ek_put_is_not_trusted_yet(world):
    """No push has confirmed it: earlier unpushed edits may exist."""
    edit_a(world, *A_NEW)                    # creates the file, unconfirmed

    ek_sync._run("push", [str(world["led"])])

    assert apple_start(world, "b") == ts(B_LEDGER[0])
    assert [e for e in world["emits"] if e.get("push-state") == "fallback"]


def test_an_unreadable_state_file_falls_back_and_is_not_overwritten(world):
    confirmed(world)
    edit_a(world, *A_NEW)
    with open(ek_sync.PENDING_PATH, "w") as f:
        f.write("{not json")

    ek_sync._run("push", [str(world["led"])])

    assert apple_start(world, "a") == ts(A_NEW[0])           # edit not lost
    fb = [e for e in world["emits"] if e.get("push-state") == "fallback"]
    assert fb and "unreadable" in fb[0]["why"]


def test_a_crashed_push_keeps_the_id_pending(world, monkeypatch):
    confirmed(world)
    edit_a(world, *A_NEW)

    def boom(*a, **k):
        raise RuntimeError("EventKit fell over")
    monkeypatch.setattr(ek_sync, "orphan_report", boom)
    with pytest.raises(RuntimeError):
        ek_sync._run("push", [str(world["led"])])

    assert "a" in ek_sync.load_pending()[0]["ids"]


def test_a_failed_save_keeps_the_id_pending(world):
    confirmed(world)
    edit_a(world, *A_NEW)
    world["store"].fail_save.add("UID-a")

    ek_sync._run("push", [str(world["led"])])

    assert "a" in ek_sync.load_pending()[0]["ids"]


def test_a_reverse_run_does_not_read_apple_over_a_pending_edit(world):
    confirmed(world)
    edit_a(world, *A_NEW)

    ek_sync._run("reverse", [str(world["led"])])

    assert div(world, "a")["data-start"] == A_NEW[0]         # held
    assert div(world, "b")["data-start"] == B_DRAGGED[0]     # read back
    assert "a" in ek_sync.load_pending()[0]["ids"]            # still to push


def test_a_write_landing_mid_run_is_neither_overwritten_nor_cleared(
        world, monkeypatch):
    """ek_put writes b after the push read the ledgers: the reverse write-back
    must not put Apple's old time over it, and its pending mark stays."""
    confirmed(world)
    real = ek_sync.reverse_events

    def write_b_first(items, **kw):
        ek_sync.mark_pending(["b"])
        ek_sync.patch_source_div(str(world["led"]), "b",
                                 {"data-start": "2026-12-20T19:00:00-08:00",
                                  "data-end": "2026-12-20T21:00:00-08:00"})
        return real(items, **kw)
    monkeypatch.setattr(ek_sync, "reverse_events", write_b_first)

    ek_sync._run("push", [str(world["led"])])

    assert div(world, "b")["data-start"] == "2026-12-20T19:00:00-08:00"
    assert "b" in ek_sync.load_pending()[0]["ids"]


def test_an_id_written_again_during_the_push_stays_pending(world, monkeypatch):
    confirmed(world)
    edit_a(world, *A_NEW)
    real = ek_sync.sync_events

    def rewrite(items, **kw):
        out = real(items, **kw)
        ek_sync.mark_pending(["a"])          # a second writer, new token
        return out
    monkeypatch.setattr(ek_sync, "sync_events", rewrite)

    ek_sync._run("push", [str(world["led"])])

    assert "a" in ek_sync.load_pending()[0]["ids"]


def test_an_id_both_written_and_dragged_follows_the_ledger(world):
    confirmed(world)
    ek_sync.mark_pending(["b"])              # written after the drag

    ek_sync._run("push", [str(world["led"])])

    assert apple_start(world, "b") == ts(B_LEDGER[0])
    assert div(world, "b")["data-start"] == B_LEDGER[0]


def test_all_day_events_follow_the_same_rule(world, tmp_path):
    led = world["led"]
    led.write_text("<body>\n" + DAY.format(id="a", s="2026-12-11", title="Fair")
                   + "\n\n" + DAY.format(id="b", s="2026-12-04", title="Trip")
                   + "\n</body>\n", encoding="utf-8")
    items = {i["attrs"]["id"]: i for i in ek_sync.extract(str(led))}
    for eid, day in (("a", "2026-12-11"), ("b", "2026-12-18")):
        world["store"].events["UID-" + eid] = FakeEKEvent(
            day + "T00:00:00-08:00", day + "T00:00:00-08:00", uid="UID-" + eid,
            all_day=True, title=ek_sync.event_title(items[eid]),
            notes=ek_sync.event_description(items[eid]), alarms=[])
    confirmed(world)
    ek_sync.mark_pending(["a"])
    ek_sync.patch_source_div(str(led), "a", {"data-start": "2026-12-12"})

    ek_sync._run("push", [str(led)])

    assert apple_start(world, "a") == ts("2026-12-12")
    assert div(world, "b")["data-start"] == "2026-12-18"


def test_recurring_divs_are_left_to_the_ledger_as_before(world):
    """The reverse pass never reads a series back; nothing changes there."""
    confirmed(world)
    s = world["led"].read_text(encoding="utf-8").replace(
        'id="b" data-uid="UID-b"',
        'id="b" data-uid="UID-b" data-recurrence="FREQ=WEEKLY"')
    world["led"].write_text(s, encoding="utf-8")

    ek_sync._run("push", [str(world["led"])])

    assert div(world, "b")["data-start"] == B_LEDGER[0]
    assert [e for e in world["emits"]
            if e.get("id") == "b" and e.get("action") == "reverse-skip-recurring"]


# --------------------------------------------------------------------------
# what ek_put records
# --------------------------------------------------------------------------

EVT = ('<div class="ek-event" id="{id}" data-calendar="Personal"\n'
       '     data-start="{s}" data-end="{e}">\n'
       '  {title}\n'
       '</div>')
REM = ('<div class="ek-reminder" id="{id}"\n'
       '     data-due=\'{{"year":2026,"month":10,"day":25}}\'>\n'
       '  Verify the thing\n'
       '</div>')


@pytest.fixture
def docs(tmp_path, monkeypatch):
    for h in ("20_Areas/Example_Area", "20_Areas/Other_Area", "20_Areas/Style",
              "10_Projects/2026_Course_EX101", "10_Projects/2026_Research_ExamplePaper"):
        (tmp_path / h).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ek_put, "ROOT", str(tmp_path))
    monkeypatch.setattr(ek_put, "PUT_LOG", str(tmp_path / "nolog/ek-put.log"))
    monkeypatch.setattr(ek_sync, "SCAN_GLOBS", tuple(
        str(tmp_path / root / "*/admin" / name)
        for root in ("10_Projects", "20_Areas")
        for name in ("reminder.html", "calendar.html")))
    monkeypatch.setenv("EK_PUT_FORCE", "1")
    monkeypatch.setattr(ek_put, "sync_and_wait",
                        lambda ids, timeout=None:
                        ({"run": "ok", "mode": "push"}, {i: [] for i in ids}))
    monkeypatch.setattr(ek_put, "report_sync", lambda *a: None)
    return tmp_path


def pending():
    st, _ = ek_sync.load_pending()
    return set((st or {}).get("ids", {}))


CAL = "20_Areas/Example_Area/admin/calendar.html"


def test_put_of_a_new_event_marks_it(docs):
    assert ek_put.main(["put", CAL], EVT.format(id="x1", s=A_OLD[0], e=A_OLD[1],
                                                title="T")) == 0
    assert pending() == {"x1"}


def test_put_that_changes_only_the_title_does_not_mark_it(docs):
    """A get-edit-put of the title must not undo a drag made meanwhile."""
    ek_put.main(["put", CAL, "--no-sync"],
                EVT.format(id="x1", s=A_OLD[0], e=A_OLD[1], title="T"))
    confirmed_empty()
    ek_put.main(["put", CAL], EVT.format(id="x1", s=A_OLD[0], e=A_OLD[1],
                                         title="New title"))
    assert pending() == set()


def test_put_that_changes_the_time_marks_it(docs):
    ek_put.main(["put", CAL, "--no-sync"],
                EVT.format(id="x1", s=A_OLD[0], e=A_OLD[1], title="T"))
    confirmed_empty()
    ek_put.main(["put", CAL], EVT.format(id="x1", s=A_NEW[0], e=A_NEW[1],
                                         title="T"))
    assert pending() == {"x1"}


def confirmed_empty():
    ek_sync.settle_pending({}, set(), set())
    with open(ek_sync.PENDING_PATH, "w") as f:
        json.dump({"complete": True, "ids": {}}, f)


def test_set_of_a_time_marks_it_and_append_or_a_reminder_does_not(docs):
    ek_put.main(["put", CAL, "--no-sync"],
                EVT.format(id="x1", s=A_OLD[0], e=A_OLD[1], title="T"))
    ek_put.main(["put", "20_Areas/Example_Area/admin/reminder.html",
                 "--no-sync"], REM.format(id="r1"))
    confirmed_empty()
    ek_put.main(["append", "x1"], "<p>note</p>")
    ek_put.main(["set", "r1", "data-priority=1"])
    ek_put.main(["set", "x1", "data-deleted=2026-12-16"])
    assert pending() == set()
    ek_put.main(["set", "x1", "data-start=" + A_NEW[0], "data-end=" + A_NEW[1]])
    assert pending() == {"x1"}


def test_sync_of_an_id_marks_it(docs):
    """The documented way to push a correction the ledger already holds."""
    ek_put.main(["put", CAL, "--no-sync"],
                EVT.format(id="x1", s=A_OLD[0], e=A_OLD[1], title="T"))
    confirmed_empty()
    assert ek_put.main(["sync", "x1"]) == 0
    assert pending() == {"x1"}


def test_a_refused_write_marks_nothing(docs):
    confirmed_empty()
    assert ek_put.main(["put", CAL], EVT.format(id="x1", s="soon", e=A_OLD[1],
                                                title="T")) == 1
    assert pending() == set()
