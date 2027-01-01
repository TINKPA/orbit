"""filing.py: what the log proves about a file that arrives again, and that a
recorded line is in the log, whichever machine recorded it."""

import hashlib
import json
import os
import socket
import subprocess
import sys

import host_log
import pytest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "filing.py")
BYTES = b"the document"
SHA = hashlib.sha256(BYTES).hexdigest()


@pytest.fixture
def box(tmp_path):
    (tmp_path / "root/00_Vault").mkdir(parents=True)
    (tmp_path / "in.pdf").write_bytes(BYTES)
    (tmp_path / "orbit.yaml").write_text(
        f"root: {tmp_path}/root\nfilings: log.jsonl\nindex_cache: {tmp_path}/index.tsv\n"
        f"state_dir: {tmp_path}/state\n")

    class Box:
        dir = tmp_path

        def log(self, *recs):
            (tmp_path / "root/log.jsonl").write_text("".join(
                json.dumps({"sha256": SHA, "origin_id": "<m1@x>", **r}) + "\n"
                for r in recs))

        def run(self, *args):
            env = dict(os.environ, ORBIT_CONFIG=str(tmp_path / "orbit.yaml"))
            return subprocess.run([sys.executable, SCRIPT, *args], env=env,
                                  capture_output=True, text=True)

        def both(self):
            """status by content and by origin id; they must agree"""
            a, b = (json.loads(self.run("lookup", *x).stdout)["status"] for x in
                    ([str(tmp_path / "in.pdf")], ["--origin", "<m1@x>"]))
            assert a == b
            return a
    return Box()


def test_nothing_logged_is_new(box):
    assert box.both() == "new"


def test_a_filed_copy_that_is_there_is_a_duplicate(box):
    (box.dir / "kept.pdf").write_bytes(BYTES)
    box.log({"kind": "project", "dest": str(box.dir / "kept.pdf")})
    assert box.both() == "duplicate"


def test_a_filed_copy_that_is_gone_is_not(box):
    box.log({"kind": "project", "dest": str(box.dir / "gone.pdf")})
    assert box.both() == "filed-before-now-missing"
    r = box.run("lookup", str(box.dir / "in.pdf"), "--fail-on-dup")
    assert r.returncode == 0 and "gone.pdf" in r.stdout


def test_an_earlier_line_may_hold_the_live_copy(box):
    (box.dir / "kept.pdf").write_bytes(BYTES)
    box.log({"kind": "area", "dest": str(box.dir / "kept.pdf")},
            {"kind": "project", "dest": str(box.dir / "gone.pdf")})
    assert box.both() == "duplicate"


def test_a_file_moved_inside_the_vault_is_found_by_hash(box):
    (box.dir / "root/00_Vault/new-name.pdf").write_bytes(BYTES)
    box.log({"kind": "vault", "dest": str(box.dir / "root/00_Vault/old.pdf")})
    assert box.run("index").returncode == 0
    assert box.both() == "duplicate"


@pytest.mark.parametrize("rec", [
    {"kind": "trash", "dest": "~/.Trash/ad.pdf"},
    {"kind": "ra", "dest": "receipt-assistant"},
    {"kind": "money-flow", "dest": "receipts", "mf_id": "t1"}])
def test_rejected_files_and_outside_ids_stay_known(box, rec):
    box.log(rec)
    assert box.both() == "duplicate"


def test_an_unreachable_config_stops_it(box):
    (box.dir / "orbit.yaml").unlink()
    r = box.run("log")
    assert r.returncode == 2 and "unreachable" in r.stderr


# ---------------------------------------------------------------- record
# Two machines, one log: each has its own config and its own state folder.
# "ssh" is a plain local command here.

def line(n=0, **kw):
    return json.dumps({"source": "downloads", "original": f"scan_{n}.pdf",
                       "kind": "trash", "dest": "~/.Trash/scan.pdf", **kw})


@pytest.fixture
def two(tmp_path):
    (tmp_path / "root/00_Vault").mkdir(parents=True)
    me = socket.gethostname().split(".")[0]
    remote = f"env ORBIT_CONFIG={tmp_path}/host.yaml {sys.executable} {SCRIPT}"

    class Two:
        dir = tmp_path
        file = tmp_path / "root/log.jsonl"

        def conf(self, name, sync_host, command):
            (tmp_path / f"{name}.yaml").write_text(
                f"root: {tmp_path}/root\nfilings: log.jsonl\n"
                f"state_dir: {tmp_path}/state-{name}\n"
                f"sync_host: {sync_host}\nfiling_command: \"{command}\"\n")

        def start(self, name, *args):
            env = dict(os.environ, ORBIT_CONFIG=str(tmp_path / f"{name}.yaml"))
            return subprocess.Popen([sys.executable, SCRIPT, *args], env=env, text=True,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE)

        def run(self, name, *args, stdin=""):
            p = self.start(name, *args)
            out, err = p.communicate(stdin)
            return p.returncode, json.loads(out.strip().splitlines()[-1]), err

        def rows(self):
            return [json.loads(x) for x in self.file.read_text().splitlines()] \
                if self.file.exists() else []
    t = Two()
    t.conf("host", me, "false")
    t.conf("laptop", "some-other-mac", remote)
    return t


def test_one_machine_appends_and_says_so(box):
    r = box.run("record", "--json", line())
    assert json.loads(r.stdout) == {"recorded": True, "file": str(box.dir / "root/log.jsonl")}
    assert len((box.dir / "root/log.jsonl").read_text().splitlines()) == 1


def test_off_the_sync_host_the_host_writes(two):
    rc, ans, _ = two.run("laptop", "record", "--json", line(1, note="引号 \" ' $HOME `x`"))
    assert rc == 0 and ans["recorded"] is True and ans["host"] == "some-other-mac"
    assert [r["note"] for r in two.rows()] == ["引号 \" ' $HOME `x`"]
    assert (two.dir / "state-host/filings.lock").exists()
    assert not (two.dir / "state-laptop").exists()


def test_both_machines_at_once_lose_nothing(two):
    ps = [two.start(m, "record", "--json", line(f"{m}{i}"))
          for i in range(20) for m in ("host", "laptop")]
    for p in ps:
        out, err = p.communicate()
        assert json.loads(out)["recorded"] is True, err
    assert len({r["original"] for r in two.rows()}) == len(two.rows()) == 40


@pytest.mark.parametrize("command", [
    "false", "no-such-command-here", "sh -c 'exit 255'",
    "echo '{\\\"recorded\\\": true}'"])       # an answer that is not about this line
def test_a_host_that_did_not_write_is_a_failure(two, command):
    two.conf("laptop", "some-other-mac", command)
    rc, ans, _ = two.run("laptop", "record", "--json", line())
    assert rc == 1 and ans["recorded"] is False and two.rows() == []


def test_the_laptop_checks_the_file_the_host_need_not_have_it(two):
    gone = line(kind="project", sha256=SHA, dest=str(two.dir / "gone.pdf"))
    rc, ans, _ = two.run("laptop", "record", "--json", gone)
    assert rc == 1 and "does not exist" in ans["errors"][0]
    sent = json.dumps({"ts": "2026-06-02T10:15:00-07:00", **json.loads(gone)})
    rc, ans, _ = two.run("host", "record", "--forwarded", stdin=sent)
    assert rc == 0 and ans["recorded"] is True


def test_a_line_sent_twice_is_written_once(two):
    sent = json.dumps({"ts": "2026-06-02T10:15:00-07:00", **json.loads(line())})
    for _ in range(2):
        assert two.run("host", "record", "--forwarded", stdin=sent)[1]["recorded"] is True
    assert len(two.rows()) == 1


def test_a_forwarded_line_is_never_passed_on(two):
    sent = json.dumps({"ts": "2026-06-02T10:15:00-07:00", **json.loads(line())})
    rc, ans, _ = two.run("laptop", "record", "--forwarded", stdin=sent)
    assert rc == 1 and "not the sync host" in ans["errors"][0] and two.rows() == []


def test_a_torn_last_line_is_not_joined(two):
    two.file.write_text('{"original": "old"}')
    assert two.run("host", "record", "--json", line())[1]["recorded"] is True
    assert len(two.rows()) == 2


def test_a_line_that_did_not_stay_is_a_failure(two, monkeypatch):
    monkeypatch.setattr(host_log, "has_line", lambda path, text: False)
    log = host_log.HostLog(str(two.file), str(two.dir / "l/lock"), "", "local", True)
    assert "not in the log" in log.append(line())
