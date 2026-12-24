"""Single-machine mode and the per-user settings the ek scripts take from
orbit_config. The push child process is always faked: nothing here starts
ek_sync for real or reaches Apple."""

import json
import os
import subprocess
import sys
import types

import pytest

import ek_put
import ek_sync

REM = ('<div class="ek-reminder" id="{id}" data-completed="">\n'
       '  Do the thing\n'
       '</div>')


@pytest.fixture
def root(tmp_path, monkeypatch):
    for h in ("20_Areas/Example_Area", "20_Areas/Other_Area", "20_Areas/Style",
              "10_Projects/2026_Course_EX101", "10_Projects/2026_Research_ExamplePaper"):
        (tmp_path / h).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ek_put, "ROOT", str(tmp_path))
    monkeypatch.setattr(ek_put, "PUT_LOG", str(tmp_path / "nolog/ek-put.log"))
    monkeypatch.setattr(ek_sync, "SCAN_GLOBS", tuple(
        str(tmp_path / r / "*/admin" / n)
        for r in ("10_Projects", "20_Areas", "99_Archives")
        for n in ("reminder.html", "calendar.html")))
    monkeypatch.setattr(ek_put, "PUSH_JOB", "")
    return tmp_path


def fake_push(monkeypatch, lines, returncode=0, stderr="", calls=None):
    out = "\n".join(json.dumps(l) for l in lines) + "\nnot json\n"

    def run(cmd, **kw):
        if calls is not None:
            calls.append((cmd, kw))
        assert cmd[-1] == "--push" and cmd[-2].endswith("ek_sync.py")
        return types.SimpleNamespace(returncode=returncode, stdout=out,
                                     stderr=stderr)
    monkeypatch.setattr(ek_put.subprocess, "run", run)


# --------------------------------------------------------------------------
# the push as a child process
# --------------------------------------------------------------------------

def test_put_runs_the_push_here_and_reports_ok(root, monkeypatch, capsys):
    calls = []
    fake_push(monkeypatch, [
        {"run": "start", "mode": "push"},
        {"kind": "reminder", "id": "a-1", "action": "create", "ok": True,
         "uid": "U1"},
        {"run": "ok", "mode": "push", "rejected": 0, "deleted": 0, "orphans": 0},
    ], calls=calls)
    assert ek_put.main(["put", "20_Areas/Example_Area/admin/reminder.html"],
                       stdin=REM.format(id="a-1")) == 0
    out = [json.loads(l) for l in capsys.readouterr().out.splitlines()]
    verdict = next(o for o in out if o.get("sync") == "verdict")
    assert verdict["id"] == "a-1" and verdict["ok"] is True
    assert verdict["actions"][0]["uid"] == "U1"
    assert calls[0][1]["env"]["EK_SYNC_TRIGGER"] == "ek-put"


def test_a_failed_action_exits_3(root, monkeypatch):
    fake_push(monkeypatch, [
        {"run": "start", "mode": "push"},
        {"kind": "event", "id": "a-1", "action": "error-no-calendar",
         "ok": False, "err": "calendar missing"},
        {"run": "ok", "mode": "push"},
    ])
    with pytest.raises(SystemExit) as e:
        ek_put.main(["put", "20_Areas/Example_Area/admin/reminder.html"],
                    stdin=REM.format(id="a-1"))
    assert e.value.code == 3


def test_a_push_that_dies_without_a_summary_is_a_failure(root, monkeypatch,
                                                          capsys):
    fake_push(monkeypatch, [], returncode=1,
              stderr="ModuleNotFoundError: No module named 'EventKit'")
    with pytest.raises(SystemExit) as e:
        ek_put.main(["sync", "a-1"])
    assert e.value.code == 3
    assert "EventKit" in capsys.readouterr().out


def test_a_push_that_hangs_is_a_timeout(root, monkeypatch):
    def run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
    monkeypatch.setattr(ek_put.subprocess, "run", run)
    summary, per_id = ek_put.local_sync_and_wait({"a-1"}, timeout=1)
    assert summary is None and per_id == {"a-1": []}


def test_a_push_that_cannot_start_is_exit_4(root, monkeypatch):
    def run(cmd, **kw):
        raise FileNotFoundError(cmd[0])
    monkeypatch.setattr(ek_put.subprocess, "run", run)
    assert ek_put.main(["put", "20_Areas/Example_Area/admin/reminder.html"],
                       stdin=REM.format(id="a-1")) == 4
    assert 'id="a-1"' in (root / "20_Areas/Example_Area/admin/reminder.html").read_text()


def test_unreadable_ledgers_travel_into_the_summary():
    summary, per_id = ek_put._collect([
        {"kind": "source", "action": "unreadable", "file": "x.html"},
        {"run": "ok", "mode": "push"}], {"a-1"})
    assert summary["unreadable"] == ["x.html"] and per_id == {"a-1": []}


def test_a_configured_push_job_is_kickstarted_instead(root, monkeypatch):
    seen = []
    monkeypatch.setattr(ek_put, "PUSH_JOB", "gui/0/com.example.ek-push")
    monkeypatch.setattr(ek_put, "job_sync_and_wait",
                        lambda ids, timeout=None: seen.append(ids) or (None, {}))
    monkeypatch.setattr(ek_put, "local_sync_and_wait",
                        lambda *a, **k: pytest.fail("ran the push locally"))
    assert ek_put.sync_and_wait({"a-1"}) == (None, {})
    assert seen == [{"a-1"}]


# --------------------------------------------------------------------------
# per-user settings
# --------------------------------------------------------------------------

def test_reminder_list_and_calendars_come_from_the_config():
    assert ek_sync.LIST_NAME == "Orbit Test"
    assert ek_sync.ALLOWED_LISTS == ("Orbit Test", "Shared")
    assert ek_sync.DEFAULT_CAL == "Personal"
    assert ek_sync.ALLOWED_CALENDARS == ("Personal", "Research", "Development",
                                         "Academic")
    assert ek_sync.LOG_PATH.startswith(ek_sync.CFG.state_dir)
    assert ek_sync.NOTES_BLOCK_START == "----( Notes )----"


def test_an_event_without_data_calendar_follows_its_home_category():
    it = {"kind": "ek-event", "attrs": {"id": "x"},
          "source": "/r/10_Projects/2026_Research_ExamplePaper/admin/calendar.html"}
    assert ek_sync.event_calendar(it) == "Research"
    it["source"] = "/r/20_Areas/Finance_Planning/admin/calendar.html"
    assert ek_sync.event_calendar(it) == "Personal"
    it["attrs"]["data-calendar"] = "Academic"
    assert ek_sync.event_calendar(it) == "Academic"


def test_reverse_changes_compare_against_the_home_default():
    actual = {"data-start": "2026-01-01T10:00:00-08:00",
              "data-end": "2026-01-01T11:00:00-08:00", "data-calendar": "Research"}
    attrs = dict(actual)
    del attrs["data-calendar"]
    assert ek_sync.event_reverse_changes(attrs, actual, "Research") == {}
    assert "data-calendar" in ek_sync.event_reverse_changes(attrs, actual)


def test_new_ledgers_are_english_and_name_a_configured_calendar(root):
    assert ek_put.main(["init", "10_Projects/2026_Research_ExamplePaper",
                        "--no-sync"]) == 0
    c = (root / "10_Projects/2026_Research_ExamplePaper/admin/calendar.html").read_text()
    assert '<html lang="en">' in c and 'data-calendar="Research"' in c
    assert "stylesheet" not in c                 # none configured
    assert not any("一" <= ch <= "鿿" for ch in c)


def test_a_configured_stylesheet_is_linked_relative_to_the_ledger(root, monkeypatch):
    monkeypatch.setattr(ek_put.CFG, "ledger_stylesheet",
                        str(root / "20_Areas/Style/components.css"))
    ek_put.main(["init", "20_Areas/Example_Area"])
    r = (root / "20_Areas/Example_Area/admin/reminder.html").read_text()
    assert 'href="../../Style/components.css"' in r


def test_runs_never_overlap_and_the_run_lock_is_released(tmp_path, monkeypatch):
    monkeypatch.setattr(ek_sync, "RUN_LOCK_PATH", str(tmp_path / "s/run.lock"))
    monkeypatch.setattr(ek_sync, "LOCK_PATH", str(tmp_path / "s/push.lock"))
    f = tmp_path / "20_Areas/A/admin/reminder.html"
    f.parent.mkdir(parents=True)
    f.write_text("<p>empty</p>", encoding="utf-8")
    runs = []
    monkeypatch.setattr(ek_sync, "_run", lambda mode, files: runs.append(mode))
    for _ in range(2):          # a held lock would deadlock the second call
        monkeypatch.setattr(sys, "argv", ["ek_sync.py", "--push", str(f)])
        ek_sync.main()
    assert runs == ["push", "push"]
    assert os.path.exists(tmp_path / "s/run.lock")


def test_a_push_that_skips_as_not_the_sync_host_fails_at_once():
    """It ran, wrote nothing, and said so: that is an ending, not a wait."""
    summary, _ = ek_put._collect([{"run": "skip-not-sync-host", "mode": "push",
                                   "host": "Mac"}], {"a-1"})
    ok, lines = ek_put.judge({"a-1"}, summary, {"a-1": []})
    assert summary["run"] == "skip-not-sync-host" and ok is False


def test_the_push_job_skipping_as_not_the_sync_host_ends_the_wait(
        root, monkeypatch, tmp_path):
    log = tmp_path / "ek-sync.log"
    log.write_text("")
    monkeypatch.setattr(ek_sync, "LOG_PATH", str(log))
    monkeypatch.setattr(ek_put, "PUSH_JOB", "gui/0/com.example.ek-push")
    monkeypatch.setattr(ek_put.time, "sleep", lambda s: None)

    def kick():
        import datetime
        ts = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        with open(log, "a") as f:
            f.write(json.dumps({"ts": ts, "run": "skip-not-sync-host",
                                "mode": "push", "host": "Mac"}) + "\n")
    monkeypatch.setattr(ek_put, "kickstart", kick)
    t0 = __import__("time").time()

    summary, _ = ek_put.job_sync_and_wait({"a-1"}, timeout=5)

    assert summary and summary["run"] == "skip-not-sync-host"
    assert __import__("time").time() - t0 < 4
