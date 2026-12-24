"""filing.py lookup: what the log proves about a file that arrives again."""

import hashlib
import json
import os
import subprocess
import sys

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
        f"root: {tmp_path}/root\nfilings: log.jsonl\nindex_cache: {tmp_path}/index.tsv\n")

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
