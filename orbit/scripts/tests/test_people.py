"""people.py against a synthetic address book and a synthetic Orbit root."""

import json
import os
import sqlite3
import subprocess
import sys

import pytest

import orbit_config

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "people.py")
UID = "0a1b2c3d-0000-4000-8000-000000000001"


def _make_ab(root):
    src = os.path.join(root, "Sources", "SRC1")
    os.makedirs(src)
    con = sqlite3.connect(os.path.join(src, "AddressBook-v22.abcddb"))
    con.executescript("""
    CREATE TABLE Z_PRIMARYKEY (Z_ENT INTEGER, Z_NAME TEXT);
    INSERT INTO Z_PRIMARYKEY VALUES (22, 'ABCDContact');
    CREATE TABLE ZABCDRECORD (Z_PK INTEGER, Z_ENT INTEGER, ZEXTERNALUUID TEXT,
      ZFIRSTNAME TEXT, ZMIDDLENAME TEXT, ZLASTNAME TEXT, ZNICKNAME TEXT,
      ZORGANIZATION TEXT, ZJOBTITLE TEXT);
    CREATE TABLE ZABCDPHONENUMBER (ZOWNER INTEGER, ZFULLNUMBER TEXT);
    CREATE TABLE ZABCDEMAILADDRESS (ZOWNER INTEGER, ZADDRESS TEXT);
    """)
    con.execute("INSERT INTO ZABCDRECORD VALUES (1, 22, ?, 'Ada', NULL, 'Example', NULL, 'Example Lab', 'Advisor')",
                (UID.upper(),))
    con.execute("INSERT INTO ZABCDRECORD VALUES (2, 22, NULL, 'Local', NULL, 'Only', NULL, NULL, NULL)")
    con.execute("INSERT INTO ZABCDPHONENUMBER VALUES (1, '+1 555 010 0199')")
    con.execute("INSERT INTO ZABCDEMAILADDRESS VALUES (1, 'ada@example.org')")
    con.commit()
    con.close()


@pytest.fixture
def env(tmp_path):
    ab = tmp_path / "ab"
    _make_ab(str(ab))
    root = orbit_config.load().root
    home = os.path.join(root, "10_Projects", "2026_Research_Test_People")
    os.makedirs(os.path.join(home, "admin"), exist_ok=True)
    with open(os.path.join(home, "admin", "calendar.html"), "w") as f:
        f.write('<html><body><div class="ek-event" id="ppl-init-20260101"></div></body></html>')
    e = dict(os.environ, ORBIT_ADDRESSBOOK=str(ab))
    yield e, home
    for name in ("people.html", "calendar.html"):
        p = os.path.join(home, "admin", name)
        if os.path.exists(p):
            os.unlink(p)


def run(e, *args):
    return subprocess.run([sys.executable, SCRIPT, *args], env=e, capture_output=True, text=True)


def test_find_by_name_and_phone(env):
    e, _ = env
    r = run(e, "find", "ada")
    assert r.returncode == 0 and json.loads(r.stdout.splitlines()[0])["uid"] == UID
    assert json.loads(run(e, "find", "0100199").stdout)["name"] == "Ada Example"
    local = json.loads(run(e, "find", "local").stdout)
    assert local["uid"] is None and "local-only" in local["note"]
    assert run(e, "find", "nobody").returncode == 1


def test_add_list_set_check(env):
    e, home = env
    r = run(e, "add", "10_Projects/2026_Research_Test_People", UID, "--role", "Advisor on the paper")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["id"] == "ppl-adaexample"
    page = open(os.path.join(home, "admin", "people.html")).read()
    assert "{{" not in page and 'data-card-uid="%s"' % UID in page
    assert "555" not in page and "ada@example.org" not in page   # pointer only
    # second add of the same card is refused
    assert run(e, "add", home, UID, "--role", "x").returncode != 0
    rows = json.loads(run(e, "list", home, "--json").stdout)
    assert rows[0]["card"] == "ok" and rows[0]["emails"] == ["ada@example.org"]
    assert run(e, "set", "ppl-adaexample", "--until", "2026-06-30").returncode == 0
    assert 'data-until="2026-06-30"' in open(os.path.join(home, "admin", "people.html")).read()
    assert run(e, "check", home).returncode == 0


def test_dangling_and_outside_root(env, tmp_path):
    e, home = env
    run(e, "add", home, UID, "--role", "Advisor")
    empty = tmp_path / "ab2"
    os.makedirs(empty / "Sources")
    r = run(dict(e, ORBIT_ADDRESSBOOK=str(empty)), "check", home)
    assert r.returncode == 2 and '"dangling": 1' in r.stdout
    assert run(e, "list", str(tmp_path)).returncode != 0


def test_unreadable_people_file_is_skipped(env):
    e, home = env
    run(e, "add", home, UID, "--role", "Advisor")
    p = os.path.join(home, "admin", "people.html")
    os.chmod(p, 0)
    try:
        if os.access(p, os.R_OK):      # running as root: cannot test
            pytest.skip("file still readable")
        r = run(e, "check", home)
        assert r.returncode == 0 and "not readable" in r.stderr
    finally:
        os.chmod(p, 0o644)
