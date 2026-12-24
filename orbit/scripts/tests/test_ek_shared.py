"""Two people, two trees, real processes: a member's ek_put writing a home
that lives in the owner's tree, and the home check on both sides.

The "mount" is the owner's root itself; the member's home is a link into it.
The push is a stand-in script that says ok for every id in the ledgers.
"""

import json
import os
import subprocess
import sys
import threading
import time
import types

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import ek_shared  # noqa: E402

EV = ('<div class="ek-event" id="{id}" data-start="2026-12-18T15:30:00-08:00" '
      'data-end="2026-12-18T16:30:00-08:00" data-calendar="Family"{x}>{t}'
      '<p>body</p></div>')
DOG = "20_Areas/Pet_Dog/admin/calendar.html"
JOURNAL = "20_Areas/Journal/admin/calendar.html"

FAKE_PUSH = """import glob, json, re, sys
print(json.dumps({"run": "start", "mode": "push"}))
for f in glob.glob(%r + "/*/*/admin/*.html"):
    t = re.sub(r"<!--.*?-->", "", open(f).read(), flags=re.S)
    for i in re.findall(r'id="([^"]+)"', t):
        print(json.dumps({"id": i, "action": "create", "ok": True}))
print(json.dumps({"run": "ok", "mode": "push"}))
"""


class Side:
    def __init__(self, root, cfg):
        self.root, self.cfg = root, cfg

    def run(self, *argv, stdin="", wait="20"):
        env = dict(os.environ, ORBIT_CONFIG=str(self.cfg), EK_SHARED_WAIT=wait)
        for k in ("EK_PUT_LOG", "EK_SYNC_LOG", "EK_PUT_FORCE"):
            env.pop(k, None)
        r = subprocess.run([sys.executable, os.path.join(HERE, "ek_put.py"),
                            *argv], input=stdin, capture_output=True,
                           text=True, env=env, timeout=60)
        assert "Traceback" not in r.stderr, r.stderr
        return r.returncode, r.stdout + r.stderr

    def text(self, rel):
        p = self.root / rel
        return p.read_text() if p.exists() else ""


@pytest.fixture
def house(tmp_path):
    own, mem = tmp_path / "owner", tmp_path / "member"
    for d in ("20_Areas/Pet_Dog/admin", "20_Areas/Private/admin",
              "20_Areas/ReadOnly/admin", "20_Areas/Journal/admin"):
        (own / d).mkdir(parents=True)
    (mem / "20_Areas/Journal/admin").mkdir(parents=True)
    for h in ("Pet_Dog", "ReadOnly"):
        (mem / "20_Areas" / h).symlink_to(own / "20_Areas" / h)
    (own / "20_Areas/Pet_Dog/README.md").write_text("# Pet_Dog\n\nThe dog.\n")
    (tmp_path / "homes.yaml").write_text(
        "homes:\n  - path: 20_Areas/Pet_Dog\n    about: the dog\n"
        "    claims: [Rex, 小狗]\n")
    (tmp_path / "grants.tsv").write_text(
        "20_Areas/Pet_Dog\trw\t2026-12-15\n20_Areas/ReadOnly\tro\t2026-12-15\n"
        "00_Vault/x.pdf\trw\t2026-12-15\n")
    box = own / ".outbox/kim"
    cfgs = {}
    for side, root in (("owner", own), ("member", mem)):
        push = tmp_path / (side + "_push.py")
        push.write_text(FAKE_PUSH % str(root))
        c = tmp_path / (side + ".yaml")
        c.write_text(
            f"root: {root}\nhomes: ['10_Projects/*', '20_Areas/*']\n"
            f"state_dir: {tmp_path}/{side}-state\n"
            f"sync_python: {sys.executable} {push}\n"
            "calendars:\n  default: Personal\n  Family: Family\n"
            f"homes_vocab: {tmp_path}/homes.yaml\n" + (
                f"member_outboxes:\n  - member: kim\n    path: {box}\n"
                f"    grants: {tmp_path}/grants.tsv\n" if side == "owner" else
                f"shared_mount: {own}\nshared_outbox: {box}\n"))
        (tmp_path / (side + "-state")).mkdir()
        cfgs[side] = Side(root, c)
    o, m = cfgs["owner"], cfgs["member"]
    o.box = box
    assert o.run("drain")[0] == 0              # creates the outbox folders
    return o, m


def ev(i, t="Rex paw trim", x=""):
    return EV.format(id=i, t=t, x=x)


class Draining:
    """The owner's drain job, while the member waits."""
    def __init__(self, owner):
        self.o, self.stop = owner, False

    def __enter__(self):
        def loop():
            while not self.stop:
                self.o.run("drain")
                time.sleep(.1)
        self.t = threading.Thread(target=loop)
        self.t.start()

    def __exit__(self, *a):
        self.stop = True
        self.t.join()


def test_member_put_lands_in_the_owners_ledger(house):
    o, m = house
    with Draining(o):
        rc, out = m.run("put", DOG, stdin=ev("dog-a"))
    assert rc == 0 and '"sync": "verdict"' in out and '"ok": true' in out
    assert 'id="dog-a"' in o.text(DOG)


def test_member_set_append_get_follow_the_id(house):
    o, m = house
    with Draining(o):
        m.run("put", DOG, stdin=ev("dog-a"))
        assert m.run("set", "dog-a", "data-deleted=2026-12-15")[0] == 0
        assert m.run("append", "dog-a", stdin="more news")[0] == 0
    assert 'data-deleted="2026-12-15"' in o.text(DOG)
    assert "more news" in o.text(DOG)
    rc, out = m.run("get", "dog-a")
    assert rc == 0 and "more news" in out


def test_own_homes_stay_local(house):
    o, m = house
    rc, out = m.run("put", JOURNAL, stdin=ev("j-a", "Dinner"))
    assert rc == 0 and 'id="j-a"' in m.text(JOURNAL)
    assert not os.listdir(o.box / "pending")


def test_wrong_home_is_refused_on_both_sides(house):
    for side in house:
        for title in ("Rex paw trim", "带小狗剪毛", "rex: bath"):
            rc, out = side.run("put", JOURNAL, stdin=ev("j-b", title))
            assert rc == 1 and "20_Areas/Pet_Dog/admin/calendar.html" in out
        assert "j-b" not in side.text(JOURNAL)


def test_claims_match_whole_words_in_the_title_only(house):
    o, _ = house
    assert o.run("put", JOURNAL, stdin=ev("j-c", "Rexford lecture"))[0] == 0
    body = ev("j-d", "Dentist").replace("body", "then take Rex out")
    assert o.run("put", JOURNAL, stdin=body)[0] == 0


def test_a_stated_reason_lets_it_through(house):
    o, _ = house
    assert o.run("put", JOURNAL, stdin=ev(
        "j-e", "Film: Rex", ' data-here="a film title"'))[0] == 0
    assert o.run("audit")[0] == 0


def test_an_archived_home_claims_nothing(house):
    o, _ = house
    (o.root / "20_Areas/Pet_Dog").rename(o.root / "Old_Dog")
    assert o.run("put", JOURNAL, stdin=ev("j-g"))[0] == 0


def test_an_existing_entry_can_still_be_updated(house):
    o, _ = house
    o.run("put", JOURNAL, stdin=ev("j-f", "Dinner"))
    assert o.run("put", JOURNAL, stdin=ev("j-f", "Dinner with Rex"))[0] == 0
    rc, out = o.run("audit")
    assert rc == 1 and "j-f" in out and "20_Areas/Pet_Dog" in out


def queue(o, name, **req):
    (o.box / "pending" / (name + ".json")).write_text(json.dumps(req))


@pytest.mark.parametrize("req", [
    dict(op="put", args=["20_Areas/Private/admin/calendar.html"],
         stdin=ev("x-a", "Hi")),
    dict(op="put", args=["20_Areas/ReadOnly/admin/calendar.html"],
         stdin=ev("x-a", "Hi")),
    dict(op="put", args=["20_Areas/Pet_Dog/../Private/admin/calendar.html"],
         stdin=ev("x-a", "Hi")),
    dict(op="init", args=["20_Areas/Private"]),
    dict(op="set", args=["priv-1", "data-deleted=2026-12-15"]),
    dict(op="append", args=["priv-1"], stdin="hi"),
    dict(op="sync", args=["dog-a", "priv-1"]),
    dict(op="set", args=["nope", "data-deleted=2026-12-15"]),
    dict(op="put", args=[3], stdin="x"),
    dict(op="drain", args=[]),
])
def test_a_member_cannot_touch_anything_else(house, req):
    o, _ = house
    o.run("put", "20_Areas/Private/admin/calendar.html", stdin=ev("priv-1", "Mine"))
    o.run("put", DOG, stdin=ev("dog-a"))
    before = {p: p.read_text() for p in o.root.rglob("admin/*.html")}
    queue(o, "r1", **req)
    o.run("drain")
    assert {p: p.read_text() for p in o.root.rglob("admin/*.html")} == before
    assert json.loads((o.box / "failed/r1.json").read_text())["ok"] is False


def test_links_do_not_widen_the_scope(house, tmp_path):
    o, _ = house
    # the member swaps the shared admin folder for a link to a private one
    o.run("put", "20_Areas/Private/admin/calendar.html", stdin=ev("priv-1", "Mine"))
    (o.root / "20_Areas/Pet_Dog/admin").rename(o.root / "20_Areas/Pet_Dog/old")
    (o.root / "20_Areas/Pet_Dog/admin").symlink_to(o.root / "20_Areas/Private/admin")
    queue(o, "r1", op="put", args=[DOG], stdin=ev("dog-x"))
    secret = tmp_path / "secret.json"
    secret.write_text('{"op": "x", "key": "hunter2"}')
    (o.box / "pending/r2.json").symlink_to(secret)
    assert o.run("drain")[0] == 3
    assert "dog-x" not in o.text("20_Areas/Private/admin/calendar.html")
    assert "hunter2" in secret.read_text()
    assert not (o.box / "failed/r2.json").exists()
    assert os.listdir(o.box / "pending") == []


def test_a_bad_request_does_not_block_the_next(house):
    o, _ = house
    (o.box / "pending/a.json").write_text("not json")
    (o.box / "pending/b.json").write_text("[1]")
    queue(o, "c", op="put", args=[DOG], stdin=ev("dog-c"))
    o.run("drain")
    assert 'id="dog-c"' in o.text(DOG) and os.listdir(o.box / "pending") == []


def test_a_replayed_append_is_not_doubled(house):
    o, _ = house
    o.run("put", DOG, stdin=ev("dog-a"))
    for n in "ab":
        queue(o, n, op="append", args=["dog-a"], stdin="only once")
        o.run("drain")
    assert o.text(DOG).count("only once") == 1


def test_owner_away_is_not_reported_as_done(house):
    o, m = house
    rc, out = m.run("put", DOG, stdin=ev("dog-a"), wait="1")
    assert rc == 5 and "NOT confirmed" in out and '"ok": true' not in out
    rid = os.listdir(o.box / "pending")[0][:-5]
    assert m.run("status", rid)[0] == 5
    o.run("drain")
    assert m.run("status", rid)[0] == 0


def test_mount_down_writes_nothing(house):
    o, m = house
    o.root.rename(o.root.parent / "gone")
    rc, out = m.run("put", DOG, stdin=ev("dog-a"))
    assert rc == 1 and "NOT written" in out


def test_homes_lists_shared_and_claims(house):
    _, m = house
    out = m.run("homes")[1]
    assert "20_Areas/Pet_Dog [shared] | the dog | claims: Rex, 小狗" in out


def test_concurrent_writers_lose_nothing(house):
    o, m = house
    ts = [threading.Thread(target=o.run, args=("put", DOG),
                           kwargs={"stdin": ev("own-%d" % i)}) for i in range(8)]
    for i in range(8):
        queue(o, "q%d" % i, op="put", args=[DOG], stdin=ev("mem-%d" % i))
    ts.append(threading.Thread(target=o.run, args=("drain",)))
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    text = o.text(DOG)
    assert all('id="own-%d"' % i in text and 'id="mem-%d"' % i in text
               for i in range(8))


def at(i, start, t):
    end = ' data-end="%s"' % start if "T" in start else ""
    return '<div class="ek-event" id="%s" data-start="%s"%s>%s<p>body</p></div>' % (
        i, start, end, t)


def test_audit_reports_one_event_written_in_two_homes(house):
    o, _ = house
    o.run("put", JOURNAL, stdin=at("j-1", "2026-12-04T17:45:00-08:00", "Acme Clinic"))
    o.run("put", JOURNAL, stdin=at("j-2", "2026-12-04T17:50:00-08:00", "Acme Clinic"))
    prv = "20_Areas/Private/admin/calendar.html"
    o.run("put", prv, stdin=at("p-1", "2026-12-05T02:15:00Z", "Seen at Acme Clinic"))
    o.run("put", prv, stdin=at("p-2", "2026-12-04T18:00:00-08:00", "Dinner"))
    o.run("put", prv, stdin=at("p-3", "2026-12-04", "Acme Clinic"))
    o.run("put", prv, stdin=at("p-4", "2026-12-04T19:30:00-08:00", "Acme Clinic"))
    rc, out = o.run("audit")
    assert rc == 0 and '"maybe_twice": 2' in out       # j-1 and j-2 with p-1
    assert '["j-1", "p-1"]' in out and "p-4" not in out
    o.run("set", "p-1", "data-deleted=2026-12-05")
    assert '"maybe_twice": 0' in o.run("audit")[1]


def test_names_in_cjk():
    assert ek_shared.names_in("带小狗剪毛") & ek_shared.names_in("小狗体检")
    assert not ek_shared.names_in("Dinner with Al") & ek_shared.names_in("Dinner 饭")
    assert not ek_shared.names_in("Quiz (5 pts)") & ek_shared.names_in("Essay (9 pts)")


def test_audit_finds_conflict_copies_and_what_only_they_hold(house):
    o, _ = house
    o.run("put", JOURNAL, stdin=ev("j-1", "Dinner"))
    led = o.root / JOURNAL
    (led.parent / "calendar 2.html").write_text(
        led.read_text() + ev("j-lost", "Lunch"))
    (led.parent / "calendar-notes 2.html").write_text("x")
    rc, out = o.run("audit")
    assert rc == 1 and '"conflict_copies": 1' in out
    assert '"ids_only_in_copy": ["j-lost"]' in out


def test_audit_names_claims_that_never_match(house):
    o, _ = house
    assert "dead-claims" not in o.run("audit")[1]      # an empty home says nothing
    o.run("put", DOG, stdin=ev("dog-a", "Paw trim"))
    rc, out = o.run("audit")
    assert rc == 0 and "dead-claims" in out
    o.run("put", DOG, stdin=ev("dog-b", "Rex paw trim"))
    assert "dead-claims" not in o.run("audit")[1]


def test_word_in():
    assert ek_shared.word_in("Milo", "[Pet] milo's bath")
    assert not ek_shared.word_in("Milo", "Milonga tasting")
    assert ek_shared.word_in("豆豆", "带豆豆去公园")


def test_home_default_calendar_and_list(house, tmp_path):
    """A new entry of a home with a default lands there, from either side; an
    entry that names its own, or another home, is left alone."""
    own, mem = house[0], house[1]
    (tmp_path / "homes.yaml").write_text(
        "homes:\n  - path: 20_Areas/Pet_Dog\n    about: the dog\n"
        "    claims: [Rex]\n    calendar: Family\n")
    bare = EV.replace(' data-calendar="Family"', "")
    rc, out = own.run("put", DOG, stdin=bare.format(id="dog-a-20261218", t="Rex bath", x=""))
    assert rc == 0, out
    assert own.text(DOG).count('data-calendar="Family"') == 1
    rc, out = own.run("put", DOG, stdin=bare.format(id="dog-a-20261218", t="Rex bath 2", x=""))
    assert rc == 0, out
    assert own.text(DOG).count('data-calendar="Family"') == 1
    rc, out = own.run("put", JOURNAL, stdin=bare.format(id="j-a-20261218", t="Lunch", x=""))
    assert rc == 0, out
    assert "data-calendar=" not in own.text(JOURNAL).split("j-a-20261218")[1][:200]


def test_a_members_write_marks_the_id_for_the_owners_push(house, tmp_path):
    """The drain applies it on the owner's sync host: the ledger must win the
    owner's push for that id, and the member's own state stays untouched."""
    o, m = house
    with Draining(o):
        assert m.run("put", DOG, stdin=ev("dog-a"))[0] == 0
        assert m.run("sync", "dog-a")[0] == 0
    st = json.loads((tmp_path / "owner-state/push-pending.json").read_text())
    assert "dog-a" in st["ids"]
    assert not (tmp_path / "member-state/push-pending.json").exists()


def test_list_and_calendar_names_are_checked_by_the_owner_only(house, tmp_path):
    """The member's config need not know the owner's names; the
    owner's drain still refuses a name the owner does not have."""
    o, m = house
    cfg = m.cfg.read_text().replace("  Family: Family\n", "")
    m.cfg.write_text(cfg)
    with Draining(o):
        rc, out = m.run("put", DOG, stdin=ev("dog-a"))
        assert rc == 0, out
        rc, out = m.run("put", DOG, stdin=ev("dog-b").replace(
            'data-calendar="Family"', 'data-calendar="Nowhere"'))
    assert rc != 0 and "Nowhere" in out
    assert 'id="dog-a"' in o.text(DOG) and 'id="dog-b"' not in o.text(DOG)


def test_a_note_whose_words_are_already_in_the_title_is_still_appended(house):
    """Only the same paragraph again is a replay."""
    o, _ = house
    o.run("put", DOG, stdin=ev("dog-e", "Rex bath, deposit not paid"))
    queue(o, "p", op="append", args=["dog-e"], stdin="paid")
    o.run("drain")
    assert "<p>paid</p>" in o.text(DOG)


def _unmount(o):
    """The share is gone and its mount point is an empty local folder."""
    o.root.rename(o.root.parent / "gone")
    o.root.mkdir()


def test_mount_down_init_or_mount_path_put_is_refused_and_creates_nothing(house):
    """The request must not be stranded under the mount point."""
    o, m = house
    _unmount(o)
    rc, out = m.run("init", "20_Areas/Pet_Dog", wait="1")
    assert rc == 1 and "NOT written" in out
    rc, out = m.run("put", str(o.root / DOG), stdin=ev("dog-a"), wait="1")
    assert rc == 1 and "NOT written" in out
    assert os.listdir(o.root) == []


def test_homes_and_audit_survive_a_missing_vocabulary(house, tmp_path):
    """No traceback; homes still lists the member's own homes."""
    o, m = house
    _unmount(o)
    (tmp_path / "homes.yaml").rename(tmp_path / "homes.yaml.away")
    rc, out = m.run("homes")
    assert rc == 0 and "20_Areas/Journal" in out and "unavailable" in out
    rc, out = m.run("audit")
    assert rc != 0 and "unavailable" in out


def test_mount_down_get_or_set_names_the_mount_not_a_missing_entry(house):
    """'No such entry' would invite a duplicate."""
    o, m = house
    with Draining(o):
        m.run("put", DOG, stdin=ev("dog-a"))
    _unmount(o)
    for argv in (("get", "dog-a"), ("set", "dog-a", "data-deleted=2026-12-15")):
        rc, out = m.run(*argv, wait="1")
        assert rc == 1 and "unreachable" in out and "in any ledger" not in out


def test_an_archived_home_keeps_its_defaults_but_claims_nothing(house, tmp_path):
    """With its path corrected to 99_Archives/, a late entry
    elsewhere naming the archived project is not sent to the archive."""
    o, _ = house
    (o.root / "99_Archives/2027_Event_TestParty/admin").mkdir(parents=True)
    (tmp_path / "homes.yaml").write_text(
        "homes:\n  - path: 99_Archives/2027_Event_TestParty\n"
        "    claims: [TestParty]\n    calendar: Family\n")
    assert ek_shared.load_homes(types.SimpleNamespace(
        homes_vocab=str(tmp_path / "homes.yaml"), root=str(o.root),
        shared_mount=""))[0] == {
        "path": "99_Archives/2027_Event_TestParty", "about": "", "claims": [],
        "calendar": "Family", "list": ""}
    rc, out = o.run("put", JOURNAL, stdin=ev("j-tp", "TestParty deposit"))
    assert rc == 0, out


def test_ek_list_on_the_members_side_includes_shared_homes(house):
    """The sync loop skips them, the listing must not."""
    o, m = house
    rem = ('<div class="ek-reminder" id="dog-r" '
           'data-due=\'{"year":2026,"month":12,"day":20}\'>Rex vet follow-up</div>')
    assert o.run("put", "20_Areas/Pet_Dog/admin/reminder.html", stdin=rem)[0] == 0
    env = dict(os.environ, ORBIT_CONFIG=str(m.cfg))
    r = subprocess.run([sys.executable, os.path.join(HERE, "ek_list.py"), "find",
                        "rex"], capture_output=True, text=True, env=env)
    assert "dog-r" in r.stdout and "20_Areas/Pet_Dog" in r.stdout, r.stderr


def test_audit_notes_events_gone_from_calendar_in_the_last_reverse_run(
        house, tmp_path):
    """A note, not a failure; only the last finished run counts."""
    o, _ = house
    st = tmp_path / "owner-state"
    st.mkdir(exist_ok=True)
    rows = [{"run": "start", "mode": "reverse"},
            {"action": "reverse-missing", "id": "old-1", "uid": "U1"},
            {"run": "ok", "mode": "reverse"},
            {"run": "start", "mode": "reverse"},
            {"run": "start", "mode": "push"},
            {"action": "reverse-missing", "id": "gone-1", "uid": "U2"},
            {"action": "reverse-missing", "id": "never-1", "uid": ""},
            {"run": "ok", "mode": "push"},
            {"action": "reverse-missing", "id": "gone-2", "uid": "U3"},
            {"run": "ok", "mode": "reverse"},
            {"run": "start", "mode": "reverse"},
            {"action": "reverse-missing", "id": "unfinished", "uid": "U4"}]
    (st / "ek-sync.log").write_text("".join(json.dumps(r) + "\n" for r in rows))
    rc, out = o.run("audit")
    assert rc == 0
    note = next(json.loads(l) for l in out.splitlines()
                if '"gone-from-calendar"' in l)
    assert note["ids"] == ["gone-1", "gone-2"] and "ok" not in note


def _with_book(house, tmp_path):
    (tmp_path / "places.yaml").write_text(
        'places:\n- slug: groomer\n  title: "Groomer West"\n'
        '  address: "1 Groom St, Springfield, CA 90000"\n'
        '  lat: 34.1\n  lon: -118.4\n  aliases: []\n  confirmed: "2026-12-16"\n')
    for side in house:
        side.cfg.write_text(side.cfg.read_text() +
                            f"places_vocab: {tmp_path}/places.yaml\n")


def test_a_members_place_and_end_travel_filled_in(house, tmp_path):
    o, m = house
    _with_book(house, tmp_path)
    no_end = ev("dog-p").replace(' data-end="2026-12-18T16:30:00-08:00"', "")
    with Draining(o):
        rc, out = m.run("put", DOG, "--place", "groomer", stdin=no_end)
        assert rc == 0, out
        rc, out = m.run("put", DOG, stdin=ev("dog-q", "Rex bath"))
        assert rc == 0, out
        # the member is told about the other Rex event that day, on the mount
        assert '"warn": "same-day"' in out and '"other": "dog-p"' in out
        assert m.run("set", "dog-q", "data-place=groomer")[0] == 0
    text = o.text(DOG)
    assert text.count("1 Groom St") == 2 and 'data-place="groomer"' in text
    assert "End time not in the source; default 1 hour." in text


def test_member_intake_by_uid_into_a_shared_home_is_refused_clearly(house):
    """The owner's side syncs a shared home and cannot see the member's own
    calendars: say so instead of "an event needs data-start"."""
    o, m = house
    div = '<div class="ek-event" id="dog-walk-20251117" data-uid="H-1">Walk</div>'
    rc, out = m.run("put", DOG, stdin=div)
    assert rc != 0
    assert "own calendar" in out and "data-here" in out
    assert 'id="dog-walk-20251117"' not in o.text(DOG)


def test_audit_names_tokens_that_did_not_stick_in_the_last_push(tmp_path):
    log = tmp_path / "ek-sync.log"
    rows = [{"run": "start", "mode": "push"},
            {"action": "token-missing", "id": "old-1", "ok": True},
            {"run": "ok", "mode": "push"},
            {"run": "start", "mode": "push"},
            {"action": "token-missing", "id": "a-1", "ok": True},
            {"action": "intake-conflict", "id": "b-2", "ok": False,
             "token": "c-3"},
            {"run": "ok", "mode": "push"},
            {"run": "start", "mode": "push"},
            {"action": "token-missing", "id": "z-9", "ok": True}]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    got = ek_shared.token_trouble(str(log))
    assert got == {"token-missing": ["a-1"], "intake-conflict": ["b-2"]}
