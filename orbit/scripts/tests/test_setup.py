"""setup.py on a Mac that already has a config of its own."""

import os

import pytest

import setup


@pytest.fixture
def mac(tmp_path, monkeypatch):
    monkeypatch.delenv("ORBIT_CONFIG")
    loaded = set()
    monkeypatch.setattr(setup, "job_loaded", lambda label: label in loaded)
    for d, _ in setup.DOMAINS:
        (tmp_path / "Documents" / d).mkdir(parents=True)
    for d in ("Downloads", ".config/orbit", "Library/LaunchAgents", ".claude/skills",
              ".local/bin"):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / ".local/bin/uv").write_text("#!/bin/sh\n")
    (tmp_path / ".local/bin/uv").chmod(0o755)
    (tmp_path / ".claude/skills/orbit").symlink_to(setup.SKILL_DIR)
    (tmp_path / "words.yaml").write_text("categories: {}\n")
    conf = tmp_path / ".config/orbit/orbit.yaml"
    conf.write_text("vocab: ~/words.yaml\npush_job: my.push\n"
                    "sync_job: { label: my.sync }\n")
    monkeypatch.setattr(setup.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(os, "environ", dict(os.environ, PATH="/usr/bin"))

    def run(*args):
        return setup.main(list(args))
    run.home, run.conf, run.loaded = tmp_path, conf, loaded
    return run


def plist(mac, label):
    (mac.home / "Library/LaunchAgents" / (label + ".plist")).write_text("x")


def test_check_reads_labels_and_vocabulary_from_the_config(mac, capsys):
    for label in ("my.sync", "my.push"):
        plist(mac, label)
    mac.loaded.update(("my.sync", "my.push"))
    assert mac("--check") == 0, capsys.readouterr().out
    mac.loaded.remove("my.push")
    assert mac("--check") == 1
    assert "MISSING  job my.push" in capsys.readouterr().out


def test_install_job_never_adds_a_second_loop(mac, capsys, monkeypatch):
    mac.loaded.add("my.sync")
    monkeypatch.setattr(setup.subprocess, "run", lambda *a, **k: pytest.fail("loaded"))
    assert mac("--yes", "--install-job") == 0
    assert "my.sync is already loaded" in capsys.readouterr().out
    assert os.listdir(mac.home / "Library/LaunchAgents") == []


def test_install_job_stays_off_a_machine_that_is_not_the_sync_host(mac, capsys):
    mac.conf.write_text("sync_host: some-other-mac\n")
    assert mac("--yes", "--install-job") == 0
    assert "install the sync job on that machine" in capsys.readouterr().out
    assert os.listdir(mac.home / "Library/LaunchAgents") == []


def test_a_broken_config_link_is_named_not_replaced(mac, capsys):
    mac.conf.unlink()
    mac.conf.symlink_to(mac.home / "mount/orbit.yaml")
    assert mac("--check") == 1
    assert "cannot reach" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="cannot be reached"):
        mac("--yes")


def test_first_run_then_check(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ORBIT_CONFIG")
    home = str(tmp_path / "new")
    assert setup.main(["--yes", "--target", home, "--install-job"]) == 0
    (tmp_path / "new/Downloads").mkdir()
    monkeypatch.setattr(setup, "_has_eventkit", lambda: True)
    assert setup.main(["--check", "--target", home]) == 0, capsys.readouterr().out
