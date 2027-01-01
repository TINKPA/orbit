"""Tests for orbit_config: defaults, the YAML subset, and the derived answers."""

import os
import re

import pytest

import orbit_config

EXAMPLE = """\
# comment line
version: 1
root: ~/Orbit          # trailing comment
homes:
  - "10_Projects/*"
  - 20_Areas/*
sync_host: writer
calendars:
  default: Personal
  Research: "Lab: Main"
  Dev: Development
reminder_list: 'Inbox # not a comment'
addons: []
money_flow:
  exceptions:
    - kind: account statement
      to: 00_Vault/Banking
sync_job:
  label: com.example.ek
  interval_minutes: 15
"""


def cfg_from(tmp_path, text):
    p = tmp_path / "orbit.yaml"
    p.write_text(text, encoding="utf-8")
    return orbit_config.load(str(p))


def first_run(tmp_path, monkeypatch):
    monkeypatch.delenv("ORBIT_CONFIG")
    monkeypatch.setattr(orbit_config, "CONFIG_PATH", str(tmp_path / "orbit.yaml"))


def test_missing_file_means_all_defaults(tmp_path, monkeypatch):
    first_run(tmp_path, monkeypatch)
    c = orbit_config.load()
    assert c.path is None
    assert c.root == os.path.expanduser("~/Documents")
    assert c.homes == ["10_Projects/*", "20_Areas/*", "99_Archives/*"]
    assert c.sync_host == "local" and c.is_sync_host()
    assert c.reminder_list == "Orbit"
    assert c.default_calendar == "Personal"
    assert c.state_dir == os.path.expanduser("~/.orbit/ek")
    assert c.push_job == ""


def test_an_unreachable_config_never_means_defaults(tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="unreachable"):
        orbit_config.load(str(tmp_path / "absent.yaml"))
    monkeypatch.setenv("ORBIT_CONFIG", str(tmp_path / "absent.yaml"))
    with pytest.raises(SystemExit, match="unreachable"):
        orbit_config.load()
    first_run(tmp_path, monkeypatch)
    (tmp_path / "orbit.yaml").symlink_to(tmp_path / "mount/orbit.yaml")
    with pytest.raises(SystemExit, match="mount/orbit.yaml"):
        orbit_config.load()


def test_every_documented_key_is_printed():
    doc = open(os.path.join(orbit_config.SKILL_DIR, "references", "config.md"),
               encoding="utf-8").read()
    keys = {k.split(".")[0] for k in re.findall(r"^\| `([a-z_.<>]+)` \|", doc, re.M)}
    assert len(keys) > 25
    assert keys - set(orbit_config.Config({}).as_dict()) == set()


def test_filing_keys_and_addons(tmp_path):
    c = cfg_from(tmp_path, "root: /r\nvault: /v\nfilings: log.jsonl\n"
                 "money_flow: receipts\naddons:\n  a_b: { enabled: true }\n"
                 "  c: { enabled: false }\n  d:\n    enabled: true\n")
    assert (c.vault, c.filings) == ("/v", "/r/log.jsonl")
    assert c.money_flow == {"destination": "receipts", "uploads_dir": "",
                            "exceptions": []}
    assert c.addons_enabled == ["a_b", "d"]
    assert orbit_config.Config({"root": "/r"}).vault == "/r/00_Vault"


def test_yaml_subset_parses_what_orbit_yaml_uses():
    d = orbit_config.parse_yaml(EXAMPLE)
    assert d["root"] == "~/Orbit"
    assert d["homes"] == ["10_Projects/*", "20_Areas/*"]
    assert d["calendars"]["Research"] == "Lab: Main"
    assert d["reminder_list"] == "Inbox # not a comment"
    assert d["addons"] == []
    assert d["money_flow"]["exceptions"] == [
        {"kind": "account statement", "to": "00_Vault/Banking"}]
    assert d["sync_job"] == {"label": "com.example.ek", "interval_minutes": 15}


def test_the_shipped_example_config_parses():
    ex = os.path.join(orbit_config.SKILL_DIR, "examples", "orbit.yaml")
    if not os.path.exists(ex):
        pytest.skip("no examples/orbit.yaml")
    d = orbit_config.parse_yaml(open(ex, encoding="utf-8").read())
    assert isinstance(d.get("calendars"), dict) and d.get("homes")


def test_calendar_follows_the_home_category(tmp_path):
    c = cfg_from(tmp_path, EXAMPLE)
    led = "/r/10_Projects/2026_Research_ExamplePaper/admin/calendar.html"
    assert c.calendar_for(led) == "Lab: Main"
    assert c.calendar_for("/r/10_Projects/2026_Course_EX101/admin/calendar.html") == "Personal"
    assert c.calendar_for("/r/20_Areas/Finance_Planning/admin/calendar.html") == "Personal"
    assert c.calendar_for(None) == "Personal"
    assert c.allowed_calendars == ("Personal", "Lab: Main", "Development")


def test_homes_match_segment_by_segment(tmp_path):
    c = cfg_from(tmp_path, EXAMPLE)
    assert c.match_home("10_Projects/2026_Course_EX101")
    assert c.match_home("20_Areas/Finance_Planning")
    assert not c.match_home("20_Areas/Finance_Planning/Sub")
    assert not c.match_home("99_Archives/2025_Old")         # not in this config
    assert not c.match_home("30_Resources/Books")
    assert c.scan_globs()[0] == os.path.join(
        c.root, "10_Projects/*/admin/reminder.html")


def test_sync_host_and_the_derived_put_command(tmp_path, monkeypatch):
    c = cfg_from(tmp_path, EXAMPLE)
    monkeypatch.setattr(orbit_config.socket, "gethostname", lambda: "laptop.local")
    assert not c.is_sync_host()
    assert c.ek_put_command.startswith("ssh writer '")
    monkeypatch.setattr(orbit_config.socket, "gethostname", lambda: "WRITER.lan")
    assert c.is_sync_host()
    local = orbit_config.Config({})
    assert local.ek_put_command.startswith("python3 ") and "ek_put.py" in local.ek_put_command


@pytest.mark.parametrize("key,script", [
    ("filing_command", "filing.py"), ("subscriptions_command", "subscriptions.py")])
def test_a_log_command_is_derived_or_explicit(tmp_path, key, script):
    got = getattr(cfg_from(tmp_path, "sync_host: writer\n"), key)
    assert got.startswith("ssh writer 'python3 ") and got.endswith(f"/{script}'")
    c = cfg_from(tmp_path, f"sync_host: writer\n{key}: \"ssh w 'x'\"\n")
    assert getattr(c, key) == "ssh w 'x'"


def test_ek_section_is_read_as_a_fallback(tmp_path):
    c = cfg_from(tmp_path, "ek:\n  reminder_list: Tasks\n  state_dir: /tmp/x\n")
    assert c.reminder_list == "Tasks" and c.state_dir == "/tmp/x"
    c = cfg_from(tmp_path, "reminder_list: Top\nek:\n  reminder_list: Tasks\n")
    assert c.reminder_list == "Top"


def test_calendars_may_be_a_plain_list(tmp_path):
    c = cfg_from(tmp_path, "calendars: [Home, Work]\n")
    assert c.default_calendar == "Home"
    assert c.allowed_calendars == ("Home", "Work")


def test_sync_python_honours_an_explicit_command(tmp_path):
    c = cfg_from(tmp_path, "sync_python: /opt/py/bin/python3 -I\n")
    assert c.sync_python() == ["/opt/py/bin/python3", "-I"]


def test_relative_stylesheet_is_under_root(tmp_path):
    c = cfg_from(tmp_path, "root: /r\nledger_stylesheet: 20_Areas/Style/components.css\n")
    assert c.ledger_stylesheet == "/r/20_Areas/Style/components.css"


def test_calendar_by_category_off():
    import orbit_config
    on = orbit_config.Config({"calendars": {"default": "Life", "Dev": "Development"}})
    off = orbit_config.Config({"calendars": {"default": "Life", "Dev": "Development"},
                               "calendar_by_category": False})
    src = "/r/10_Projects/2026_Dev_X/admin/calendar.html"
    assert on.calendar_for(src) == "Development"
    assert off.calendar_for(src) == "Life"
    assert "Development" in off.allowed_calendars


def test_owner_notes_accepts_string_or_list():
    import orbit_config
    assert orbit_config.Config({}).owner_notes == []
    one = orbit_config.Config({"owner_notes": "~/notes.md"}).owner_notes
    assert len(one) == 1 and one[0].endswith("/notes.md") and "~" not in one[0]
    assert len(orbit_config.Config({"owner_notes": ["a.md", "b.md"]}).owner_notes) == 2


def test_places_vocab_and_default_event_length(tmp_path):
    """The place book is read like homes_vocab; an event's default length
    is 60 minutes unless set."""
    c = cfg_from(tmp_path, "root: %s\n" % tmp_path)
    assert c.places_vocab == "" and c.default_event_minutes == 60
    c = cfg_from(tmp_path, "root: %s\nplaces_vocab: ~/v/places.yaml\n"
                 "default_event_minutes: 30\n" % tmp_path)
    assert c.places_vocab == os.path.expanduser("~/v/places.yaml")
    assert c.default_event_minutes == 30
    d = c.as_dict()
    assert d["places_vocab"] == c.places_vocab
    assert d["default_event_minutes"] == 30


AREAS = ("groups:\n  Finance:\n    holds: money\n  Home:\n    holds: things\n"
         "system: [Logs]\n")


def with_areas(tmp_path, text=AREAS):
    (tmp_path / "areas.yaml").write_text(text)
    return cfg_from(tmp_path, "root: /r\nareas_vocab: %s\n" % (tmp_path / "areas.yaml"))


def test_areas_inside_a_group_are_homes_and_the_group_is_not(tmp_path):
    c = with_areas(tmp_path)
    assert c.match_home("20_Areas/Finance/Taxes")
    assert not c.match_home("20_Areas/Finance")
    assert not c.match_home("20_Areas/Finance/Taxes/notes")
    assert not c.match_home("20_Areas/Garden/notes")    # a flat area's folder
    assert c.match_home("20_Areas/Garden")              # still flat, still read
    assert os.path.join("/r", "20_Areas/Finance/*/admin/reminder.html") in c.scan_globs()


def test_a_new_area_goes_inside_a_listed_group(tmp_path):
    c = with_areas(tmp_path)
    assert c.new_area_error("20_Areas/Finance/Taxes") is None
    assert c.new_area_error("20_Areas/Logs") is None
    assert "Finance, Home" in c.new_area_error("20_Areas/Garden")
    assert "Finance, Home" in c.new_area_error("20_Areas/Garden/Roses")
    assert "is a group" in c.new_area_error("20_Areas/Finance")
    assert c.new_area_error("10_Projects/2026_Dev_X") is None
    assert cfg_from(tmp_path, "root: /r\n").new_area_error("20_Areas/Garden") is None


@pytest.mark.parametrize("text", [None, "system: [Logs]\n"])
def test_an_unusable_area_list_stops_instead_of_hiding_areas(tmp_path, text):
    if text:
        (tmp_path / "areas.yaml").write_text(text)
    p = tmp_path / "orbit.yaml"
    p.write_text("root: /r\nareas_vocab: %s\n" % (tmp_path / "areas.yaml"))
    with pytest.raises(SystemExit, match="areas_vocab unusable"):
        orbit_config.load(str(p))


def test_the_shipped_example_area_list_parses():
    d = orbit_config.parse_yaml(open(os.path.join(
        orbit_config.SKILL_DIR, "references", "areas.example.yaml"),
        encoding="utf-8").read())
    assert "Finance" in d["groups"] and d["groups"]["Finance"]["holds"]
    assert d["system"] == ["Life_Logging"]
