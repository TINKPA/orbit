"""Tests for ek_put — the ledger write door.

tmp_path stands in for the Orbit root; SCAN_GLOBS is redirected there; the
push never runs (sync_and_wait is replaced by a recorder). Nothing here
touches Apple or a real state dir.

  python3 -m pytest scripts/tests/test_ek_put.py -v
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ek_put  # noqa: E402
import ek_sync  # noqa: E402
import orbit_config  # noqa: E402

REM = ('<div class="ek-reminder" id="{id}"\n'
       '     data-due=\'{{"year":2026,"month":10,"day":25,"hour":23,"minute":59}}\'\n'
       '     data-completed="">\n'
       '  Verify the thing\n'
       '</div>')
EVT = ('<div class="ek-event" id="{id}" data-calendar="Personal"\n'
       '     data-start="2026-10-02T19:00:00-07:00" data-end="2026-10-02T20:00:00-07:00">\n'
       '  Dinner\n'
       '\n'
       '  <p>First paragraph.</p>\n'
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
        for root in ("10_Projects", "20_Areas", "99_Archives")
        for name in ("reminder.html", "calendar.html")))
    monkeypatch.setenv("EK_PUT_FORCE", "1")
    kicked = []
    monkeypatch.setattr(ek_put, "sync_and_wait",
                        lambda ids, timeout=None: kicked.append(set(ids)) or
                        ({"run": "ok", "mode": "push"}, {i: [] for i in ids}))
    monkeypatch.setattr(ek_put, "report_sync", lambda *a: None)
    monkeypatch.setattr(ek_put, "_kicked", kicked, raising=False)
    return tmp_path


def run(argv, stdin=None):
    return ek_put.main(argv, stdin=stdin)


def ledger(docs, rel):
    return (docs / rel).read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# host guard
# --------------------------------------------------------------------------

def test_single_machine_mode_writes_here(docs, monkeypatch):
    monkeypatch.delenv("EK_PUT_FORCE")
    monkeypatch.setattr(ek_put.CFG, "sync_host", "local")
    assert run(["init", "20_Areas/Example_Area"]) == 0


def test_refuses_to_run_off_a_remote_sync_host(docs, monkeypatch, capsys):
    monkeypatch.delenv("EK_PUT_FORCE")
    monkeypatch.setattr(ek_put.CFG, "sync_host", "writer")
    monkeypatch.setattr(orbit_config.socket, "gethostname", lambda: "laptop.local")
    with pytest.raises(SystemExit) as e:
        run(["init", "20_Areas/Example_Area"])
    assert e.value.code == 2
    assert "ssh writer" in capsys.readouterr().out
    assert not (docs / "20_Areas/Example_Area/admin").exists()


def test_runs_on_the_remote_sync_host_itself(docs, monkeypatch):
    monkeypatch.delenv("EK_PUT_FORCE")
    monkeypatch.setattr(ek_put.CFG, "sync_host", "Writer")
    monkeypatch.setattr(orbit_config.socket, "gethostname", lambda: "writer.local")
    assert run(["init", "20_Areas/Example_Area"]) == 0


# --------------------------------------------------------------------------
# init / skeleton
# --------------------------------------------------------------------------

def test_init_creates_both_ledgers_from_skeleton(docs):
    assert run(["init", "10_Projects/2026_Course_EX101"]) == 0
    r = ledger(docs, "10_Projects/2026_Course_EX101/admin/reminder.html")
    c = ledger(docs, "10_Projects/2026_Course_EX101/admin/calendar.html")
    assert "<title>reminder · EX101</title>" in r and "ek-reminder" in r
    assert "<title>calendar · EX101</title>" in c and "ek-event" in c
    # the template div is inside a comment, so the loop never parses it
    assert ek_sync.extract(str(docs / "10_Projects/2026_Course_EX101/admin/reminder.html")) == []
    assert ek_put._kicked == []          # nothing to sync after init


def test_init_is_idempotent(docs):
    run(["init", "20_Areas/Example_Area"])
    before = ledger(docs, "20_Areas/Example_Area/admin/reminder.html")
    assert run(["init", "20_Areas/Example_Area"]) == 0
    assert ledger(docs, "20_Areas/Example_Area/admin/reminder.html") == before


def test_init_rejects_a_non_home_path(docs):
    assert run(["init", "20_Areas/Other_Area/Sub_Topic"]) == 1
    assert run(["init", "30_Resources/Books"]) == 1


# --------------------------------------------------------------------------
# put
# --------------------------------------------------------------------------

def test_put_creates_the_ledger_and_inserts_before_body_end(docs):
    assert run(["put", "20_Areas/Example_Area/admin/reminder.html"],
               REM.format(id="area-x-20261002")) == 0
    c = ledger(docs, "20_Areas/Example_Area/admin/reminder.html")
    assert c.index("area-x-20261002") < c.index("</body>")
    items = ek_sync.extract(str(docs / "20_Areas/Example_Area/admin/reminder.html"))
    assert [i["attrs"]["id"] for i in items] == ["area-x-20261002"]
    assert ek_put._kicked == [{"area-x-20261002"}]


def test_put_accepts_absolute_and_tilde_free_paths(docs):
    p = docs / "20_Areas/Example_Area/admin/calendar.html"
    assert run(["put", str(p)], EVT.format(id="area-e-20261002")) == 0
    assert "area-e-20261002" in ledger(docs, "20_Areas/Example_Area/admin/calendar.html")


def test_put_replaces_an_existing_div_and_keeps_system_fields(docs):
    run(["put", "20_Areas/Example_Area/admin/reminder.html"], REM.format(id="area-x-20261002"))
    p = docs / "20_Areas/Example_Area/admin/reminder.html"
    # the loop stamps a uid and the phone ticks it off
    ek_sync.patch_source_div(str(p), "area-x-20261002",
                             {"data-uid": "ABC-123", "data-completed": "2026-10-03"})
    new = REM.format(id="area-x-20261002").replace("Verify the thing", "Verify it twice")
    assert run(["put", "20_Areas/Example_Area/admin/reminder.html"], new) == 0
    items = ek_sync.extract(str(p))
    assert len(items) == 1
    a = items[0]["attrs"]
    assert items[0]["title"] == "Verify it twice"
    assert a["data-uid"] == "ABC-123"
    assert a["data-completed"] == "2026-10-03"


def test_put_lets_an_explicit_completion_through(docs):
    run(["put", "20_Areas/Example_Area/admin/reminder.html"], REM.format(id="area-x-20261002"))
    new = REM.format(id="area-x-20261002").replace('data-completed=""',
                                                      'data-completed="2026-10-02"')
    run(["put", "20_Areas/Example_Area/admin/reminder.html"], new)
    a = ek_sync.extract(str(docs / "20_Areas/Example_Area/admin/reminder.html"))[0]["attrs"]
    assert a["data-completed"] == "2026-10-02"


def test_put_rejects_wrong_ledger(docs):
    assert run(["put", "20_Areas/Example_Area/admin/reminder.html"],
               EVT.format(id="area-e-20261002")) == 1
    assert not (docs / "20_Areas/Example_Area/admin/reminder.html").exists()


def test_put_rejects_an_id_living_in_another_ledger(docs):
    run(["put", "20_Areas/Example_Area/admin/reminder.html"], REM.format(id="shared-20261002"))
    assert run(["put", "20_Areas/Other_Area/admin/reminder.html"],
               REM.format(id="shared-20261002")) == 1
    assert not (docs / "20_Areas/Other_Area/admin/reminder.html").exists()


@pytest.mark.parametrize("bad", [
    REM.replace('"minute":59}}', '"minute":59'),                              # bad JSON
    REM.replace('data-completed=""', 'data-completed="yesterday"'),     # bad date
    REM.replace("  Verify the thing\n", "  <p>only body</p>\n"),          # no title
    REM.replace('id="{id}"', ''),                                        # no id
])
def test_put_rejects_bad_divs(docs, bad):
    assert run(["put", "20_Areas/Example_Area/admin/reminder.html"],
               bad.format(id="area-bad-20261002")) == 1
    assert ek_put._kicked == []


@pytest.mark.parametrize("bad", [
    EVT.replace('data-calendar="Personal"', 'data-calendar="Work"'),
    # (a timed event with no end is given the default length: see below)
    EVT.replace('data-start="2026-10-02T19:00:00-07:00"', 'data-start="2026-10-02"'),  # all-day start, timed end
    EVT.replace("data-calendar", 'data-location="x" data-calendar'),
    EVT.replace("data-calendar", 'data-list="Shared" data-calendar'),    # lists are for reminders
])
def test_put_rejects_bad_events(docs, bad):
    assert run(["put", "20_Areas/Example_Area/admin/calendar.html"],
               bad.format(id="area-bad-20261002")) == 1


def test_put_accepts_day_records_and_month_records(docs):
    day = ('<div class="ek-event" id="area-day-20261002" data-start="2026-10-02">'
           'Day<p>x</p></div>')
    month = ('<div class="ek-event" id="area-month-202610" data-start="2026-10">'
             'Month<p>x</p></div>')
    assert run(["put", "20_Areas/Example_Area/admin/calendar.html"], day) == 0
    assert run(["put", "20_Areas/Example_Area/admin/calendar.html"], month) == 0


def test_put_rejects_empty_stdin(docs):
    assert run(["put", "20_Areas/Example_Area/admin/reminder.html"], "   ") == 1


def test_put_accepts_several_divs_and_upserts_each(docs):
    two = REM.format(id="a-1") + "\n\n" + REM.format(id="b-1")
    assert run(["put", "20_Areas/Example_Area/admin/reminder.html"], two) == 0
    text = ledger(docs, "20_Areas/Example_Area/admin/reminder.html")
    assert 'id="a-1"' in text and 'id="b-1"' in text
    assert ek_put._kicked[-1] == {"a-1", "b-1"}


def test_put_batch_with_one_bad_div_writes_nothing(docs):
    bad = REM.format(id="ok-1") + "\n\n" + REM.format(id="bad-1").replace('data-completed=""', 'data-completed="yesterday"')
    assert run(["put", "20_Areas/Example_Area/admin/reminder.html"], bad) == 1
    assert not (docs / "20_Areas/Example_Area/admin/reminder.html").exists()


def test_put_accepts_a_home_relative_path(docs, monkeypatch):
    """`<root name>/20_Areas/...` written relative to $HOME is the same path."""
    monkeypatch.setenv("HOME", str(docs.parent))
    assert run(["put", docs.name + "/20_Areas/Example_Area/admin/reminder.html"],
               REM.format(id="d-1")) == 0
    assert 'id="d-1"' in ledger(docs, "20_Areas/Example_Area/admin/reminder.html")


def test_kickstart_failure_after_write_exits_4(docs, monkeypatch):
    monkeypatch.setattr(ek_put, "sync_and_wait", lambda ids, timeout=None: ek_put.kickstart())
    monkeypatch.setattr(ek_put.time, "sleep", lambda s: None)
    monkeypatch.setattr(ek_put.subprocess, "run",
                        lambda *a, **k: type("R", (), {"returncode": 125, "stderr": "125"})())
    assert run(["put", "20_Areas/Example_Area/admin/reminder.html"], REM.format(id="k-1")) == 4
    assert 'id="k-1"' in ledger(docs, "20_Areas/Example_Area/admin/reminder.html")


def test_unmentioned_id_is_unverified_when_a_ledger_was_unreadable(capsys):
    with pytest.raises(SystemExit) as e:
        ek_put.report_sync({"x-1"}, {"run": "ok", "mode": "push",
                                     "unreadable": ["10_Projects/A/admin/reminder.html"]},
                           {"x-1": []})
    assert e.value.code == 3
    assert '"unverified"' in capsys.readouterr().out


def test_put_rejects_a_non_ledger_path(docs):
    assert run(["put", "20_Areas/Example_Area/README.md"], REM.format(id="x-1")) == 1
    assert run(["put", "20_Areas/Example_Area/admin/log.html"], REM.format(id="x-1")) == 1


def test_no_sync_flag_skips_the_kickstart(docs):
    assert run(["put", "20_Areas/Example_Area/admin/reminder.html", "--no-sync"],
               REM.format(id="area-x-20261002")) == 0
    assert ek_put._kicked == []
    assert run(["sync", "area-x-20261002"]) == 0
    assert ek_put._kicked == [{"area-x-20261002"}]


# --------------------------------------------------------------------------
# append / set / get
# --------------------------------------------------------------------------

def test_append_adds_a_paragraph_to_the_body_only(docs):
    run(["put", "20_Areas/Example_Area/admin/calendar.html"], EVT.format(id="area-e-20261002"))
    assert run(["append", "area-e-20261002"], "<p>Second paragraph.</p>") == 0
    it = ek_sync.extract(str(docs / "20_Areas/Example_Area/admin/calendar.html"))[0]
    assert it["title"] == "Dinner"
    assert "First paragraph." in it["body"] and "Second paragraph." in it["body"]
    c = ledger(docs, "20_Areas/Example_Area/admin/calendar.html")
    assert "  <p>Second paragraph.</p>\n</div>" in c      # indented like the rest
    assert "     <p>Second" not in c   # not the attribute-continuation indent


def test_append_wraps_bare_text_so_it_cannot_become_the_title(docs):
    run(["put", "20_Areas/Example_Area/admin/calendar.html"], EVT.format(id="area-e-20261002"))
    run(["append", "area-e-20261002"], "Bare words.")
    it = ek_sync.extract(str(docs / "20_Areas/Example_Area/admin/calendar.html"))[0]
    assert it["title"] == "Dinner" and "Bare words." in it["body"]


def test_append_unknown_id(docs):
    run(["init", "20_Areas/Example_Area"])
    assert run(["append", "nope-1"], "<p>x</p>") == 1


def test_set_patches_one_attribute_and_refuses_uid(docs):
    run(["put", "20_Areas/Example_Area/admin/reminder.html"], REM.format(id="area-x-20261002"))
    assert run(["set", "area-x-20261002", "data-completed=2026-10-02"]) == 0
    a = ek_sync.extract(str(docs / "20_Areas/Example_Area/admin/reminder.html"))[0]["attrs"]
    assert a["data-completed"] == "2026-10-02"
    assert run(["set", "area-x-20261002", "data-uid=HAND"]) == 1
    assert run(["set", "area-x-20261002", "data-completed=soon"]) == 1
    assert run(["set", "area-x-20261002", "title=x"]) == 1
    assert run(["set", "area-x-20261002", "data-deleted=2026-10-02"]) == 0
    a = ek_sync.extract(str(docs / "20_Areas/Example_Area/admin/reminder.html"))[0]["attrs"]
    assert a["data-deleted"] == "2026-10-02" and a["data-uid"] == "" if "data-uid" in a else True


def test_get_prints_the_div(docs, capsys):
    run(["put", "20_Areas/Example_Area/admin/reminder.html", "--no-sync"],
        REM.format(id="area-x-20261002"))
    capsys.readouterr()
    assert run(["get", "area-x-20261002"]) == 0
    out = capsys.readouterr()
    assert out.out.strip().startswith('<div class="ek-reminder" id="area-x-20261002"')
    assert out.out.strip().endswith("</div>")
    assert "20_Areas/Example_Area/admin/reminder.html" in out.err
    assert run(["get", "nope-1"]) == 1


def test_div_span_handles_nested_divs():
    c = ('x <div class="ek-event" id="a">T<div class="inner">i</div><p>b</p></div> '
         '<div class="ek-event" id="b">U</div>')
    s = ek_put.div_span(c, "a")
    assert c[s[0]:s[1]].endswith("<p>b</p></div>")
    s = ek_put.div_span(c, "b")
    assert c[s[0]:s[1]] == '<div class="ek-event" id="b">U</div>'
    assert ek_put.div_span(c, "zzz") is None


def test_ledger_output_is_still_what_the_loop_expects(docs):
    """End to end through the loop's own extract(): title, body, kind."""
    run(["put", "10_Projects/2026_Course_EX101/admin/calendar.html"],
        EVT.format(id="ex101-x-20261002"))
    run(["append", "ex101-x-20261002"], "<p>Notes.</p>")
    files = ek_sync.discover()
    assert files == [str(docs / "10_Projects/2026_Course_EX101/admin/calendar.html")]
    items, rejected = ek_sync.validate(ek_sync.extract(files[0]))
    assert rejected == 0 and len(items) == 1
    assert items[0]["title"] == "Dinner" and "Notes." in items[0]["body"]


def test_read_ledger_warms_a_cold_icloud_file(tmp_path, monkeypatch):
    f = tmp_path / "reminder.html"
    f.write_text("<html></html>", encoding="utf-8")
    real_open, calls = open, []

    def flaky(path, *a, **k):
        if str(path) == str(f) and not calls:
            calls.append(1)
            raise OSError(ek_put.errno.EDEADLK, "Resource deadlock avoided")
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", flaky)
    monkeypatch.setattr(ek_put.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(ek_put.time, "sleep", lambda s: None)
    assert ek_put.read_ledger(str(f)) == "<html></html>"


def test_new_lines_survives_a_log_truncated_under_it(tmp_path):
    log = tmp_path / "ek-sync.log"
    log.write_text('{"ts": "2026-11-21T10:00:00-08:00", "run": "ok"}\n', encoding="utf-8")
    off, lines = ek_put._new_lines(str(log), 10_000_000)
    assert lines and lines[0]["run"] == "ok"
    assert off == log.stat().st_size


def test_put_takes_a_reminder_for_an_allowed_list_and_refuses_any_other(docs):
    led = "20_Areas/Example_Area/admin/reminder.html"
    good = REM.replace('<div class="ek-reminder"', '<div class="ek-reminder" data-list="Shared"')
    assert run(["put", led], good.format(id="area-list-20261002")) == 0
    bad = good.replace('data-list="Shared"', 'data-list="Nope"')
    assert run(["put", led], bad.format(id="area-nolist-20261002")) == 1
    assert run(["set", "area-list-20261002", "data-list=Nope"]) == 1
    assert run(["set", "area-list-20261002", "data-list=Orbit Test"]) == 0


# --------------------------------------------------------------------------
# values the loop could not read are refused at the door
# --------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [
    EVT.replace("2026-10-02T19:00:00-07:00", "2026-02-30T19:00:00-07:00"),
    EVT.replace("2026-10-02T19:00:00-07:00", "2026-10-02T25:00:00-07:00"),
    EVT.replace('data-calendar="Personal"',
                'data-calendar="Personal" data-alarms=\'[{{"relativeOffset":"soon"}}]\''),
    EVT.replace('data-calendar="Personal"', 'data-calendar="Personal" data-alarms=\'{{"x":1}}\''),
])
def test_put_refuses_event_values_the_loop_cannot_read(docs, bad):
    assert run(["put", "20_Areas/Example_Area/admin/calendar.html"],
               bad.format(id="area-bad-20261002")) == 1


@pytest.mark.parametrize("bad", [
    REM.replace('"day":25', '"day":32'),
    REM.replace('"hour":23', '"hour":24'),
    REM.replace('data-completed=""',
                'data-alarms=\'[{{"absoluteDate":"tomorrow 9am"}}]\' data-completed=""'),
    REM.replace('data-completed=""', 'data-completed="2026-02-30"'),
    REM.replace('data-completed=""', 'data-priority="high" data-completed=""'),
])
def test_put_refuses_reminder_values_the_loop_cannot_read(docs, bad):
    assert run(["put", "20_Areas/Example_Area/admin/reminder.html"],
               bad.format(id="area-bad-20261002")) == 1


@pytest.mark.parametrize("pairs", [
    ["data-due=2026-12-18"],
    ["data-due="],
    ["data-due=year:2026", "data-due=month:12", "data-due=day:21"],
    ['data-alarms=[{"absoluteDate":"tomorrow 9am"}]'],
])
def test_set_refuses_a_value_the_loop_cannot_read(docs, pairs):
    run(["put", "20_Areas/Example_Area/admin/reminder.html", "--no-sync"],
        REM.format(id="r1"))
    before = ledger(docs, "20_Areas/Example_Area/admin/reminder.html")
    assert run(["set", "r1"] + pairs) == 1
    assert ledger(docs, "20_Areas/Example_Area/admin/reminder.html") == before


def test_set_refuses_a_bad_event_start_and_takes_a_good_one(docs):
    run(["put", "20_Areas/Example_Area/admin/calendar.html", "--no-sync"],
        EVT.format(id="e1"))
    assert run(["set", "e1", "data-start=Dec 20"]) == 1
    assert run(["set", "e1", "data-start=2026-10-03T19:00:00-07:00",
                "data-end=2026-10-03T20:00:00-07:00"]) == 0


# --------------------------------------------------------------------------
# one put is written whole or not at all
# --------------------------------------------------------------------------

CAL = "20_Areas/Example_Area/admin/calendar.html"


def test_a_batch_with_an_id_living_elsewhere_writes_nothing(docs):
    run(["put", "20_Areas/Other_Area/admin/calendar.html", "--no-sync"],
        EVT.format(id="old"))
    run(["put", CAL, "--no-sync"], EVT.format(id="keep"))
    before = ledger(docs, CAL)
    assert run(["put", CAL], EVT.format(id="new1") + "\n" + EVT.format(id="old")) == 1
    assert ledger(docs, CAL) == before


def test_a_batch_with_a_bad_home_default_writes_nothing(docs, monkeypatch):
    run(["put", CAL, "--no-sync"], EVT.format(id="keep"))
    before = ledger(docs, CAL)
    monkeypatch.setattr(ek_put.ek_shared, "home_default",
                        lambda cfg, rel, kind: {"data-calendar": "Nowhere"})
    two = EVT.format(id="n1") + "\n" + EVT.format(id="n2").replace(
        ' data-calendar="Personal"', "")
    assert run(["put", CAL], two) == 1
    assert ledger(docs, CAL) == before


def test_the_same_id_twice_in_one_batch_is_refused(docs):
    assert run(["put", CAL], EVT.format(id="d1") + "\n" + EVT.format(id="d1")) == 1


def test_an_append_that_would_hide_entries_is_refused(docs):
    run(["put", CAL, "--no-sync"], EVT.format(id="n1") + "\n" + EVT.format(id="n2"))
    before = ledger(docs, CAL)
    assert run(["append", "n1"], "<div>note") == 1
    assert ledger(docs, CAL) == before
    assert [i["attrs"]["id"] for i in ek_sync.extract(str(docs / CAL))] == ["n1", "n2"]


@pytest.mark.parametrize("bad", [
    EVT.replace('id="{id}"', "id='{id}'"),
    EVT.replace('data-calendar="Personal"',
                'data-calendar="Personal" '
                'data-structuredLocation=\'{{"title":"Exit 4 > Vet"}}\''),
])
def test_a_div_the_tag_matcher_would_misread_is_refused(docs, bad):
    run(["put", CAL, "--no-sync"], EVT.format(id="keep"))
    before = ledger(docs, CAL)
    assert run(["put", CAL], bad.format(id="g1")) == 1
    assert ledger(docs, CAL) == before


def test_text_around_a_single_div_is_not_stored(docs):
    for _ in range(3):
        assert run(["put", CAL], "Here is the div:\n" + EVT.format(id="s1")) == 0
    assert "Here is the div:" not in ledger(docs, CAL)


# --------------------------------------------------------------------------
# an update keeps where the entry lives
# --------------------------------------------------------------------------

def test_an_update_without_calendar_list_or_here_keeps_them(docs):
    first = EVT.replace('data-calendar="Personal"',
                        'data-calendar="Academic" data-here="on purpose"')
    run(["put", CAL, "--no-sync"], first.format(id="k1"))
    run(["put", CAL], EVT.replace(' data-calendar="Personal"', "").format(id="k1"))
    a = ek_sync.extract(str(docs / CAL))[0]["attrs"]
    assert a["data-calendar"] == "Academic" and a["data-here"] == "on purpose"


def test_an_insert_is_refused_when_the_home_vocabulary_cannot_be_read(
        docs, monkeypatch):
    def unreadable(cfg, rel, kind):
        raise OSError("permission denied")
    monkeypatch.setattr(ek_put.ek_shared, "home_default", unreadable)
    assert run(["put", CAL], EVT.format(id="u1")) == 1
    assert not (docs / CAL).exists()


# --------------------------------------------------------------------------
# a put names a home that exists
# --------------------------------------------------------------------------

def test_a_put_into_an_archived_home_is_refused_and_names_the_archive(docs, capsys):
    (docs / "99_Archives/2026_Archived_One").mkdir(parents=True)
    assert run(["put", "10_Projects/2026_Archived_One/admin/calendar.html"],
               EVT.format(id="a1")) == 1
    assert "99_Archives/2026_Archived_One" in capsys.readouterr().out
    assert not (docs / "10_Projects/2026_Archived_One").exists()


def test_a_put_into_a_wrongly_cased_home_is_refused(docs):
    assert run(["put", "20_Areas/example_area/admin/calendar.html"],
               EVT.format(id="c1")) == 1


def test_a_put_into_a_missing_home_is_refused(docs):
    assert run(["put", "20_Areas/No_Such_Area/admin/calendar.html"],
               EVT.format(id="c1")) == 1
    assert not (docs / "20_Areas/No_Such_Area").exists()


def test_init_of_an_archived_name_is_refused_but_a_new_one_works(docs):
    (docs / "99_Archives/2026_Archived_One").mkdir(parents=True)
    assert run(["init", "10_Projects/2026_Archived_One"]) == 1
    # a brand-new home whose folder has not synced here yet still gets ledgers
    assert run(["init", "10_Projects/2026_Brand_New"]) == 0


def test_a_skipped_reschedule_of_an_adopted_event_is_not_ok():
    """The time did not move in Calendar, so the write is not done."""
    line = {"action": "push-skip-adopted", "ok": True,
            "changed": {"data-start": {"old": "a", "new": "b"}}}
    ok, out = ek_put.judge({"e1"}, {"run": "ok", "mode": "push"}, {"e1": [line]})
    assert ok is False
    v = next(o for o in out if o.get("id") == "e1")
    assert v["ok"] is False and "data-takeover" in v["err"]


def test_an_adopted_event_differing_only_in_alarms_stays_ok():
    line = {"action": "push-skip-adopted", "ok": True,
            "changed": {"data-alarms": {"old": [], "new": [0]}}}
    ok, _ = ek_put.judge({"e1"}, {"run": "ok", "mode": "push"}, {"e1": [line]})
    assert ok is True


# --------------------------------------------------------------------------
# places, default length, same-day overlaps
# --------------------------------------------------------------------------

BOOK = '''places:
- slug: happypaw
  title: "Happypaw! Club Westside"
  address: "1200 Sample Ave, Springfield, CA 90000, United States"
  lat: 34.111111
  lon: -118.222222
  aliases: ["Happy Paw"]
  confirmed: "2026-12-16"
'''


@pytest.fixture
def book(docs, monkeypatch):
    p = docs / "places.yaml"
    p.write_text(BOOK, encoding="utf-8")
    monkeypatch.setattr(ek_put.CFG, "places_vocab", str(p))
    return p


def ev_div(i, title="Milo paw trim", start="2026-12-18T15:30:00-08:00",
           end="2026-12-18T16:30:00-08:00", extra=""):
    end_attr = ' data-end="%s"' % end if end is not None else ""
    return ('<div class="ek-event" id="%s" data-calendar="Personal"\n'
            '     data-start="%s"%s%s>\n  %s\n</div>' % (i, start, end_attr,
                                                       extra, title))


def div_of(docs, rel, i):
    for it in ek_put.parse_divs(ledger(docs, rel)):
        if it["attrs"]["id"] == i:
            return it


def out_lines(capsys):
    import json
    return [json.loads(l) for l in capsys.readouterr().out.splitlines()
            if l.startswith("{")]


def test_data_place_fills_the_structured_location(docs, book):
    import json
    led = "20_Areas/Example_Area/admin/calendar.html"
    assert run(["put", led], ev_div("ex-trim-20261218",
                                    extra=' data-place="happypaw"')) == 0
    it = div_of(docs, led, "ex-trim-20261218")
    loc = json.loads(it["attrs"]["data-structuredlocation"])
    assert loc == {"title": "Happypaw! Club Westside",
                   "address": "1200 Sample Ave, Springfield, CA 90000, United States",
                   "lat": 34.111111, "lon": -118.222222}
    assert it["attrs"]["data-place"] == "happypaw"


def test_place_option_names_the_place_of_every_event(docs, book):
    led = "20_Areas/Example_Area/admin/calendar.html"
    assert run(["put", led, "--place", "happypaw"], ev_div("ex-trim-20261218")) == 0
    it = div_of(docs, led, "ex-trim-20261218")
    assert it["attrs"]["data-place"] == "happypaw"
    assert "Sample" in it["attrs"]["data-structuredlocation"]


def test_unknown_place_is_refused(docs, book, capsys):
    led = "20_Areas/Example_Area/admin/calendar.html"
    assert run(["put", led], ev_div("ex-trim-20261218",
                                    extra=' data-place="nowhere"')) == 1
    assert "place.py" in out_lines(capsys)[-1]["err"]
    assert not (docs / led).exists()


def test_a_location_without_an_address_is_written_with_a_warning(docs, book, capsys):
    led = "20_Areas/Example_Area/admin/calendar.html"
    loc = " data-structuredLocation='{\"title\": \"Telehealth\"}'"
    assert run(["put", led], ev_div("ex-visit-20261218", extra=loc)) == 0
    warns = [l for l in out_lines(capsys) if l.get("warn") == "no-address"]
    assert warns and warns[0]["id"] == "ex-visit-20261218"
    assert div_of(docs, led, "ex-visit-20261218")


def test_a_reminder_takes_no_place(docs, book, capsys):
    led = "20_Areas/Example_Area/admin/reminder.html"
    div = REM.format(id="ex-r-20261025").replace(
        'data-completed=""', 'data-completed="" data-place="happypaw"')
    assert run(["put", led], div) == 1
    assert "events" in out_lines(capsys)[-1]["err"]


def test_set_data_place_fills_and_marks_for_push(docs, book, monkeypatch):
    led = "20_Areas/Example_Area/admin/calendar.html"
    assert run(["put", led], ev_div("ex-trim-20261218")) == 0
    marked = []
    monkeypatch.setattr(ek_put, "mark_for_push", lambda ids: marked.extend(ids))
    assert run(["set", "ex-trim-20261218", "data-place=happypaw"]) == 0
    it = div_of(docs, led, "ex-trim-20261218")
    assert "Sample" in it["attrs"]["data-structuredlocation"]
    assert marked == ["ex-trim-20261218"]
    assert ledger(docs, led).count("data-structuredLocation") == 1


def test_set_elsewhere_leaves_an_old_title_only_location_alone(docs):
    led = "20_Areas/Example_Area/admin/calendar.html"
    old = ev_div("ex-old-20261001", extra=" data-structuredLocation="
                 "'{\"title\": \"Clinic\"}'")
    (docs / "20_Areas/Example_Area/admin").mkdir(parents=True)
    (docs / led).write_text(ek_put.skeleton("Example_Area", "calendar")
                            .replace("</body>", old + "\n</body>"))
    assert run(["set", "ex-old-20261001", "data-deleted=2026-12-16"]) == 0


def test_an_event_with_no_end_gets_the_default_length(docs):
    led = "20_Areas/Example_Area/admin/calendar.html"
    assert run(["put", led], ev_div("ex-a-20261218", end=None)) == 0
    it = div_of(docs, led, "ex-a-20261218")
    assert it["attrs"]["data-end"] == "2026-12-18T16:30:00-08:00"
    assert "End time not in the source; default 1 hour." in it["body"]


def test_an_event_ending_when_it_starts_is_kept_with_a_warning(docs, capsys):
    """A deadline is a moment: an end the writer set equal to the start stays."""
    led = "20_Areas/Example_Area/admin/calendar.html"
    s0 = "2026-12-18T20:59:00-08:00"
    assert run(["put", led], ev_div("ex-b-20261218", start=s0, end=s0)) == 0
    it = div_of(docs, led, "ex-b-20261218")
    assert it["attrs"]["data-end"] == s0
    assert "End time not in the source" not in it["body"]
    warns = [l for l in out_lines(capsys) if l.get("warn") == "zero-length"]
    assert warns and warns[0]["id"] == "ex-b-20261218"


def test_a_same_day_event_elsewhere_is_named_not_refused(docs, book, capsys):
    other = "20_Areas/Other_Area/admin/calendar.html"
    assert run(["put", other], ev_div(
        "oth-groom-20261218", title="Milo 修脚毛（Happypaw! Club）",
        start="2026-12-18T15:00:00-08:00", end="2026-12-18T16:00:00-08:00",
        extra=' data-place="happypaw"')) == 0
    capsys.readouterr()
    led = "20_Areas/Example_Area/admin/calendar.html"
    assert run(["put", led], ev_div("ex-trim-20261218")) == 0
    warns = [l for l in out_lines(capsys) if l.get("warn") == "same-day"]
    assert len(warns) == 1 and warns[0]["other"] == "oth-groom-20261218"
    assert warns[0]["home"] == "20_Areas/Other_Area"
    assert "milo" in warns[0]["why"]
    # by place alone, with no word in common
    assert run(["put", led], ev_div("ex-x-20261218", title="Nails",
                                    extra=' data-place="happypaw"')) == 0
    warns = [l for l in out_lines(capsys) if l.get("warn") == "same-day"]
    assert {w["other"] for w in warns} == {"oth-groom-20261218"}
    assert "same place" in warns[0]["why"]


def test_an_update_and_another_day_raise_no_overlap(docs, capsys):
    led = "20_Areas/Example_Area/admin/calendar.html"
    assert run(["put", led], ev_div("ex-trim-20261218")) == 0
    assert run(["put", led], ev_div("ex-trim-20261218", title="Milo paw trim!")) == 0
    assert run(["put", led], ev_div("ex-trim-20261219",
                                    start="2026-12-19T15:30:00-08:00",
                                    end="2026-12-19T16:30:00-08:00")) == 0
    assert not [l for l in out_lines(capsys) if l.get("warn")]


def test_the_default_length_note_names_minutes_when_not_whole_hours(monkeypatch):
    monkeypatch.setattr(ek_put.CFG, "default_event_minutes", 90)
    assert ek_put.length_note() == (
        "<p>End time not in the source; default 90 minutes.</p>")
    monkeypatch.setattr(ek_put.CFG, "default_event_minutes", 120)
    assert "default 2 hours." in ek_put.length_note()


# -- areas in groups, and moving entries between homes ----------------------

EX, OTHER = "20_Areas/Example_Area", "20_Areas/Other_Area"


@pytest.fixture
def grouped(docs, tmp_path, monkeypatch):
    v = tmp_path / "areas.yaml"
    v.write_text("groups:\n  Finance:\n    holds: money\nsystem: [Style]\n")
    c = orbit_config.Config({"root": str(docs), "areas_vocab": str(v),
                             "ledger_stylesheet": "20_Areas/Style/components.css"})
    (docs / "20_Areas/Style/components.css").write_text("")
    (docs / "20_Areas/Finance/Taxes").mkdir(parents=True)
    monkeypatch.setattr(ek_put, "CFG", c)
    monkeypatch.setattr(ek_sync, "SCAN_GLOBS", c.scan_globs())
    return docs


def test_an_area_in_a_group_gets_ledgers_and_entries(grouped):
    assert run(["init", "20_Areas/Finance/Taxes"]) == 0
    led = "20_Areas/Finance/Taxes/admin/reminder.html"
    assert 'href="../../../Style/components.css"' in ledger(grouped, led)
    assert run(["put", led], REM.format(id="tax-a-1")) == 0
    assert run(["set", "tax-a-1", "data-completed=2026-10-03"]) == 0


def test_a_new_area_outside_the_groups_is_refused(grouped, capsys):
    (grouped / "20_Areas/Garden").mkdir()
    assert run(["init", "20_Areas/Garden"]) == 1
    assert "owner's decision" in capsys.readouterr().out
    assert run(["put", "20_Areas/Garden/admin/reminder.html"], REM.format(id="g-1")) == 1
    assert run(["init", "20_Areas/Finance"]) == 1
    assert not (grouped / "20_Areas/Garden/admin").exists()
    assert not (grouped / "20_Areas/Finance/admin").exists()


def test_a_flat_area_that_has_a_ledger_keeps_working(grouped):
    adm = grouped / EX / "admin"
    adm.mkdir()
    (adm / "calendar.html").write_text("<body></body>")
    assert run(["put", EX + "/admin/reminder.html"], REM.format(id="a-1")) == 0


def test_move_takes_the_entry_as_it_is(grouped):
    src, dest = EX + "/admin/calendar.html", "20_Areas/Finance/Taxes/admin/calendar.html"
    (grouped / EX / "admin").mkdir()
    (grouped / src).write_text("<body>\n</body>")
    for i in ("a-1", "a-2", "a-3"):
        assert run(["put", src], EVT.format(id=i)) == 0
    text = ledger(grouped, src).replace('id="a-2"', 'id="a-2" data-uid="U-2"')
    (grouped / src).write_text(text)
    a, b = ek_put.div_span(text, "a-2")
    assert run(["move", "20_Areas/Finance/Taxes", "a-2"]) == 0
    assert text[a:b] in ledger(grouped, dest)
    assert ek_put._ids(ledger(grouped, dest)) == ["a-2"]
    assert ek_put._ids(ledger(grouped, src)) == ["a-1", "a-3"]
    assert ek_put._kicked[-1] == {"a-2"}


def test_move_refuses_all_when_one_entry_cannot_go(docs, capsys):
    led = EX + "/admin/calendar.html"
    run(["put", led], EVT.format(id="a-1"))
    run(["put", led], EVT.format(id="s-1"))
    p = docs / led
    p.write_text(p.read_text().replace('id="s-1"', 'id="s-1" data-series-uid="S"'))
    before = p.read_text()
    assert run(["move", OTHER, "a-1", "s-1"]) == 1
    assert run(["move", OTHER, "a-1", "nope"]) == 1
    assert run(["move", EX, "a-1"]) == 1                # already there
    assert run(["move", "20_Areas/No_Such", "a-1"]) == 1
    assert p.read_text() == before and not (docs / OTHER / "admin").exists()


def test_init_sets_the_head_right_after_a_home_moved(grouped):
    (grouped / EX / "admin").mkdir()
    for w in ("calendar", "reminder"):
        (grouped / EX / "admin" / (w + ".html")).write_text(
            ek_put.skeleton("Example_Area", w, str(grouped / EX / "admin" / (w + ".html"))))
    run(["put", EX + "/admin/reminder.html"], REM.format(id="a-1"))
    cal = grouped / EX / "admin/calendar.html"
    cal.write_text(cal.read_text().replace("calendar ledger</h1>", "calendar 台账</h1>"))
    (grouped / EX).rename(grouped / "20_Areas/Finance/Household")
    assert run(["init", "20_Areas/Finance/Household"]) == 0
    t = ledger(grouped, "20_Areas/Finance/Household/admin/reminder.html")
    assert "<title>reminder · Household</title>" in t
    assert "<h1>Household · reminder ledger</h1>" in t
    assert "<h1>Household · calendar 台账</h1>" in ledger(
        grouped, "20_Areas/Finance/Household/admin/calendar.html")
    assert 'href="../../../Style/components.css"' in t and 'id="a-1"' in t
    assert run(["init", "20_Areas/Finance/Household"]) == 0
    assert ledger(grouped, "20_Areas/Finance/Household/admin/reminder.html") == t


def test_groups_are_left_out_of_the_list_of_homes(grouped, capsys):
    import ek_shared
    rels = [r for r, _ in ek_shared.home_dirs(ek_put.CFG)]
    assert "20_Areas/Finance/Taxes" in rels and "20_Areas/Finance" not in rels
