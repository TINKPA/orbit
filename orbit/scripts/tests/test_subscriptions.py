"""subscriptions.py: the remembered keep / unsubscribe decisions on list mail."""

import json
import os
import subprocess
import sys

import pytest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "subscriptions.py")


@pytest.fixture
def box(tmp_path):
    (tmp_path / "root").mkdir()
    (tmp_path / "orbit.yaml").write_text(
        f"root: {tmp_path}/root\nsubscriptions: subs.jsonl\n")

    class Box:
        log = tmp_path / "root/subs.jsonl"

        def run(self, *args):
            env = dict(os.environ, ORBIT_CONFIG=str(tmp_path / "orbit.yaml"))
            return subprocess.run([sys.executable, SCRIPT, *args], env=env,
                                  capture_output=True, text=True)

        def record(self, **rec):
            return self.run("record", "--json", json.dumps(rec))

        def check(self, *args):
            r = self.run("check", *args)
            assert r.returncode == 0, r.stderr
            return json.loads(r.stdout)

    return Box()


def test_unknown_sender_is_offered(box):
    out = box.check("--from", "news@shop.example")
    assert out["decision"] == "none" and out["ask_unsubscribe"] is True


def test_missing_log_is_not_an_error(box):
    assert not box.log.exists()
    assert box.check("--from", "a@b.example")["decision"] == "none"


def test_keep_is_never_offered_again(box):
    r = box.record(decision="keep", sender="weekly@uni.example",
                   date="2026-12-17", why="owner wants it")
    assert r.returncode == 0, r.stderr
    out = box.check("--from", "Weekly@Uni.example")
    assert out["decision"] == "keep" and out["ask_unsubscribe"] is False
    assert out["entry"]["why"] == "owner wants it"


def test_list_id_beats_sender(box):
    box.record(decision="keep", sender="news@shop.example", date="2026-12-01", why="x")
    box.record(decision="unsubscribed", list_id="<deals.shop.example>",
               date="2026-12-02", link="https://shop.example/u", result="confirmed page")
    out = box.check("--from", "news@shop.example", "--list-id", "deals.shop.example")
    assert out["decision"] == "unsubscribed"
    assert box.check("--from", "news@shop.example")["decision"] == "keep"


def test_domain_entry_covers_every_sender(box):
    box.record(decision="keep", domain="bank.example", date="2026-12-01", why="statements")
    assert box.check("--from", "alerts@mail.bank.example")["decision"] == "keep"
    assert box.check("--from", "x@notbank.example")["decision"] == "none"


def test_latest_decision_wins(box):
    box.record(decision="keep", sender="a@s.example", date="2026-11-01", why="then")
    box.record(decision="unsubscribed", sender="a@s.example", date="2026-12-01",
               link="mailto:u@s.example", result="sent")
    assert box.check("--from", "a@s.example")["decision"] == "unsubscribed"


def test_mailbox_scoped_entry(box):
    box.record(decision="keep", sender="a@s.example", mailbox="me@home.example",
               date="2026-12-01", why="only here")
    assert box.check("--from", "a@s.example", "--mailbox", "me@home.example")["decision"] == "keep"
    assert box.check("--from", "a@s.example", "--mailbox", "other@x.example")["decision"] == "none"
    assert box.check("--from", "a@s.example")["decision"] == "none"


def test_still_arriving_after_unsubscribe_is_flagged(box):
    box.record(decision="unsubscribed", sender="a@s.example", date="2026-12-01",
               link="https://s.example/u", result="confirmed")
    out = box.check("--from", "a@s.example")
    assert out["ask_unsubscribe"] is False and "still arriving" in out["note"]


@pytest.mark.parametrize("rec", [
    {"decision": "maybe", "sender": "a@s.example"},
    {"decision": "keep"},                                        # nothing to match
    {"decision": "unsubscribed", "sender": "a@s.example"},       # no link / result
    {"decision": "keep", "sender": "a@s.example", "date": "17/12/2026"},
    {"decision": "keep", "sender": "not-an-address"},
])
def test_bad_records_rejected(box, rec):
    r = box.record(**rec)
    assert r.returncode == 1
    assert not box.log.exists()


def test_record_defaults_date_and_appends(box):
    box.record(decision="keep", sender="a@s.example", why="w")
    box.record(decision="keep", sender="b@s.example", why="w")
    lines = [json.loads(x) for x in box.log.read_text().splitlines()]
    assert len(lines) == 2 and all(len(x["date"]) == 10 for x in lines)
    assert lines[0]["sender"] == "a@s.example"


def test_list_shows_current_decisions(box):
    box.record(decision="keep", sender="a@s.example", date="2026-11-01", why="w")
    box.record(decision="unsubscribed", sender="a@s.example", date="2026-12-01",
               link="https://s.example/u", result="ok")
    box.record(decision="keep", list_id="l.example", date="2026-12-01", why="w")
    r = box.run("list", "--json")
    rows = json.loads(r.stdout)
    assert {(x["key"], x["decision"]) for x in rows} == {
        ("sender:a@s.example", "unsubscribed"), ("list_id:l.example", "keep")}


# ---- read: To Read instead of Trash -------------------

def test_read_decision_moves_to_to_read(box):
    r = box.record(decision="read", sender="weekly@campus.example", date="2026-12-17",
                   why="wants to read these; 14-day To Read")
    assert r.returncode == 0, r.stderr
    out = box.check("--from", "weekly@campus.example")
    assert out["decision"] == "read" and out["ask_unsubscribe"] is False
    assert out["action"] == "to-read" and out["to_read"] == {"mailbox": "To Read", "days": 14}


def test_actions_of_other_decisions(box):
    assert box.check("--from", "x@y.example")["action"] == "trash"
    box.record(decision="keep", sender="k@y.example", why="w")
    assert box.check("--from", "k@y.example")["action"] == "trash"


def test_read_after_keep_wins(box):
    box.record(decision="keep", sender="a@s.example", date="2026-12-17", why="kept")
    box.record(decision="read", sender="a@s.example", date="2026-12-17", why="now read")
    assert box.check("--from", "a@s.example")["decision"] == "read"


def test_read_needs_why(box):
    assert box.record(decision="read", sender="a@s.example").returncode == 1


def expire(box, rows, today):
    r = subprocess.run([sys.executable, SCRIPT, "expire", "--today", today],
                       input="".join(json.dumps(x) + "\n" for x in rows),
                       env=dict(os.environ, ORBIT_CONFIG=str(box.log.parent.parent / "orbit.yaml")),
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return [json.loads(x) for x in r.stdout.splitlines()]


def test_expire_read_or_14_days(box):
    rows = [
        {"id": 1, "date": "2026-12-16T09:00", "read": True},    # read -> due
        {"id": 2, "date": "2026-12-16T09:00", "read": False},   # fresh, unread -> stays
        {"id": 3, "date": "2026-12-03T09:00", "read": False},   # 14 days -> due
        {"id": 4, "date": "2026-12-04T09:00", "read": False},   # 13 days -> stays
    ]
    out = {x["id"]: x for x in expire(box, rows, "2026-12-17")}
    assert out[1]["due"] and out[1]["why"] == "read"
    assert out[3]["due"] and out[3]["why"] == "14 days"
    assert not out[2]["due"] and not out[4]["due"]


def test_expire_without_date_is_kept_and_flagged(box):
    out = expire(box, [{"id": 9, "date": None, "read": False}], "2026-12-17")
    assert out[0]["due"] is False and "no date" in out[0]["why"]
