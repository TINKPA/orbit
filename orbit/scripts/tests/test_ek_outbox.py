"""Tests for the outbox: writers off the sync host queue, the sync host drains.

tmp_path is the Orbit root; the outbox lives inside it as it would in the
cloud-synced tree. The push never runs (sync_and_wait is a recorder).

  python3 -m pytest scripts/tests/test_ek_outbox.py -v
"""

import datetime
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ek_outbox  # noqa: E402
import ek_put  # noqa: E402
import ek_sync  # noqa: E402
import orbit_config  # noqa: E402

REM = ('<div class="ek-reminder" id="{id}"\n'
       '     data-due=\'{{"year":2026,"month":10,"day":25,"hour":23,"minute":59}}\'\n'
       '     data-completed="">\n'
       '  Verify the thing\n'
       '</div>')
LEDGER = "20_Areas/Example_Area/admin/reminder.html"


@pytest.fixture
def box(tmp_path, monkeypatch):
    for h in ("20_Areas/Example_Area", "20_Areas/Other_Area", "20_Areas/Style",
              "10_Projects/2026_Course_EX101", "10_Projects/2026_Research_ExamplePaper"):
        (tmp_path / h).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ek_put, "ROOT", str(tmp_path))
    monkeypatch.setattr(ek_put, "PUT_LOG", str(tmp_path / "nolog/ek-put.log"))
    monkeypatch.setattr(ek_sync, "SCAN_GLOBS", tuple(
        str(tmp_path / root / "*/admin" / name)
        for root in ("10_Projects", "20_Areas", "99_Archives")
        for name in ("reminder.html", "calendar.html")))
    monkeypatch.delenv("EK_PUT_FORCE", raising=False)
    monkeypatch.setattr(ek_put.CFG, "sync_host", "pusher")
    monkeypatch.setattr(ek_put.CFG, "state_dir", str(tmp_path / "state"))
    ob = ek_outbox.Outbox(str(tmp_path / ".orbit-outbox"), stale_minutes=60)
    monkeypatch.setattr(ek_put, "OUTBOX", ob)
    pushed = []

    def fake_sync(ids, timeout=None):
        pushed.append(set(ids))
        return ({"run": "ok", "mode": "push"},
                {i: [{"id": i, "action": "create", "ok": True, "uid": "U-" + i}]
                 for i in ids})
    monkeypatch.setattr(ek_put, "sync_and_wait", fake_sync)
    ob.pushed = pushed
    return tmp_path, ob


def as_host(monkeypatch, name):
    monkeypatch.setattr(orbit_config.socket, "gethostname", lambda: name + ".local")


def run(argv, stdin=None):
    return ek_put.main(argv, stdin=stdin)


def pending(ob):
    return sorted(os.listdir(ob.dir("pending"))) if os.path.isdir(
        ob.dir("pending")) else []


# --------------------------------------------------------------------------
# writer side
# --------------------------------------------------------------------------

def test_writer_queues_instead_of_writing(box, monkeypatch, capsys):
    root, ob = box
    as_host(monkeypatch, "laptop")
    assert run(["put", LEDGER], REM.format(id="ex-a-20261001")) == 5
    assert not (root / LEDGER).exists()                 # ledger untouched
    files = pending(ob)
    assert len(files) == 1 and "_laptop_" in files[0]
    req = json.loads((root / ".orbit-outbox/pending" / files[0]).read_text())
    assert req["op"] == "put" and req["args"] == [LEDGER]
    assert 'id="ex-a-20261001"' in req["stdin"]
    out = capsys.readouterr().out
    assert '"queued"' in out and "not done yet" in out


def test_writer_rejects_a_bad_div_before_queuing(box, monkeypatch):
    root, ob = box
    as_host(monkeypatch, "laptop")
    bad = REM.format(id="ex-b-20261001").replace('"day":25,', "")
    assert run(["put", LEDGER], bad) == 1
    assert pending(ob) == []


def test_writer_rejects_a_bad_set(box, monkeypatch):
    _, ob = box
    as_host(monkeypatch, "laptop")
    assert run(["set", "ex-a", "data-uid=X"]) == 1
    assert pending(ob) == []


def test_writer_cannot_drain(box, monkeypatch):
    as_host(monkeypatch, "laptop")
    assert run(["drain"]) == 1


def test_no_outbox_still_refuses(box, monkeypatch):
    as_host(monkeypatch, "laptop")
    monkeypatch.setattr(ek_put, "OUTBOX", None)
    with pytest.raises(SystemExit) as e:
        run(["init", "20_Areas/Example_Area"])
    assert e.value.code == 2


def test_writer_warns_without_a_heartbeat(box, monkeypatch, capsys):
    as_host(monkeypatch, "laptop")
    run(["init", "20_Areas/Example_Area"])
    assert "no pusher heartbeat" in capsys.readouterr().out


# --------------------------------------------------------------------------
# pusher side
# --------------------------------------------------------------------------

def test_drain_applies_in_order_pushes_once_and_files_receipts(box, monkeypatch):
    root, ob = box
    as_host(monkeypatch, "laptop")
    run(["put", LEDGER], REM.format(id="ex-a-20261001"))
    run(["append", "ex-a-20261001"], "second thought")
    as_host(monkeypatch, "pusher")
    assert run(["drain"]) == 0
    text = (root / LEDGER).read_text()
    assert 'id="ex-a-20261001"' in text and "<p>second thought</p>" in text
    assert ob.pushed == [{"ex-a-20261001"}]             # one push for the batch
    assert pending(ob) == []
    done = sorted(os.listdir(ob.dir("done")))
    assert len(done) == 2
    rec = json.loads((root / ".orbit-outbox/done" / done[0]).read_text())
    assert rec["ok"] is True and rec["pusher"] == "pusher"
    assert any(v.get("sync") == "verdict" for v in rec["verdicts"])
    hb = ob.heartbeat()
    assert hb["pusher"] == "pusher" and hb["applied"] == 2


def test_drain_files_a_rejected_request_as_failed(box, monkeypatch):
    root, ob = box
    as_host(monkeypatch, "pusher")
    run(["put", "20_Areas/Other_Area/admin/reminder.html"],
        REM.format(id="ex-dup-20261001"))
    as_host(monkeypatch, "laptop")
    run(["put", LEDGER], REM.format(id="ex-dup-20261001"))   # id lives elsewhere
    as_host(monkeypatch, "pusher")
    assert run(["drain"]) == 3                          # a failure is reported
    failed = os.listdir(ob.dir("failed"))
    assert len(failed) == 1
    rec = json.loads((root / ".orbit-outbox/failed" / failed[0]).read_text())
    assert rec["ok"] is False and "already lives" in rec["error"]
    assert not (root / LEDGER).exists()


def test_drain_marks_a_bad_push_verdict_failed(box, monkeypatch):
    root, ob = box
    as_host(monkeypatch, "laptop")
    run(["put", LEDGER], REM.format(id="ex-c-20261001"))
    monkeypatch.setattr(ek_put, "sync_and_wait", lambda ids, timeout=None: (
        {"run": "ok", "mode": "push"},
        {i: [{"id": i, "action": "create", "ok": False, "err": "denied"}]
         for i in ids}))
    as_host(monkeypatch, "pusher")
    assert run(["drain"]) == 3
    assert len(os.listdir(ob.dir("failed"))) == 1
    assert 'id="ex-c-20261001"' in (root / LEDGER).read_text()   # written


def test_drain_leaves_icloud_placeholders_for_later(box, monkeypatch):
    root, ob = box
    ob.ensure()
    ph = root / ".orbit-outbox/pending/.20261001T000000.000000_x_ab.json.icloud"
    ph.write_text("")
    calls = []
    monkeypatch.setattr(ek_outbox.subprocess, "run",
                        lambda *a, **k: calls.append(a[0]))
    as_host(monkeypatch, "pusher")
    assert run(["drain"]) == 0
    assert ph.exists() and calls and calls[0][:2] == ["brctl", "download"]


def test_drain_files_malformed_requests(box, monkeypatch):
    root, ob = box
    ob.ensure()
    (root / ".orbit-outbox/pending/20261001T000000.000000_x_ab.json").write_text("{nope")
    as_host(monkeypatch, "pusher")
    assert run(["drain"]) == 0
    assert os.listdir(ob.dir("failed")) == ["20261001T000000.000000_x_ab.json"]


# --------------------------------------------------------------------------
# status and health
# --------------------------------------------------------------------------

def test_status_follows_a_request_from_pending_to_done(box, monkeypatch, capsys):
    root, ob = box
    as_host(monkeypatch, "laptop")
    run(["put", LEDGER], REM.format(id="ex-d-20261001"))
    rid = pending(ob)[0][:-5]
    assert run(["status", rid]) == 5
    as_host(monkeypatch, "pusher")
    run(["drain"])
    capsys.readouterr()
    assert run(["status", rid]) == 0
    assert '"ok": true' in capsys.readouterr().out
    assert run(["status", "nope"]) == 1


def test_health_reports_a_stale_pusher_and_a_stuck_backlog(box, monkeypatch):
    root, ob = box
    as_host(monkeypatch, "laptop")
    ob.ensure()
    old = (datetime.datetime.now() - datetime.timedelta(hours=3))
    name = old.strftime("%Y%m%dT%H%M%S.%f") + "_laptop_abcd.json"
    (root / ".orbit-outbox/pending" / name).write_text(
        json.dumps({"op": "sync", "args": ["x"]}))
    ek_outbox._write_json_atomic(ob.status_path, {
        "pusher": "pusher", "at": (ek_outbox.now() - datetime.timedelta(
            hours=2)).isoformat(timespec="seconds")})
    warns = ob.health(by="laptop")
    assert any("last drained 2h" in w for w in warns)
    assert any("1 request(s) from laptop still pending" in w for w in warns)
    assert ob.health(by="someone-else")[1:] == []       # only the stale pusher


def test_receipt_moves_never_deletes(box, monkeypatch):
    root, ob = box
    as_host(monkeypatch, "laptop")
    run(["sync", "ex-z"])
    as_host(monkeypatch, "pusher")
    run(["drain"])
    names = os.listdir(ob.dir("done"))
    assert len(names) == 1
    assert json.loads((root / ".orbit-outbox/done" / names[0]).read_text())[
        "op"] == "sync"


def test_config_resolves_outbox_under_root(tmp_path):
    cfg = orbit_config.Config({"root": str(tmp_path), "outbox": ".orbit-outbox"})
    assert cfg.outbox == str(tmp_path / ".orbit-outbox")
    assert orbit_config.Config({"root": str(tmp_path)}).outbox == ""
