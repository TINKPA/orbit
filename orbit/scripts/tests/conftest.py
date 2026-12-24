"""Test harness for the ek scripts.

Before any script is imported, ORBIT_CONFIG points at a synthetic orbit.yaml
whose root and state dir live in a throwaway temp folder, so no test can
read the real tree or write the real logs and locks. EventKit is never
reached: every test module stubs `_ek`, and `Foundation` is replaced by an
epoch-carrying stand-in so the suite runs without PyObjC.

    python3 -m pytest scripts/tests -q        # or: uv run --with pytest ...
"""

import os
import sys
import tempfile
import types

import pytest

_TMP = tempfile.mkdtemp(prefix="orbit-ek-tests-")
_CFG = os.path.join(_TMP, "orbit.yaml")
with open(_CFG, "w", encoding="utf-8") as f:
    f.write(f"""# synthetic test config
root: {_TMP}/root
homes:
  - "10_Projects/*"
  - "20_Areas/*"
  - "99_Archives/*"
sync_host: local
state_dir: {_TMP}/state
reminder_list: Orbit Test
reminder_lists: [Shared]
calendars:
  default: Personal
  Research: Research
  Dev: Development
  Academic: Academic
""")
os.environ["ORBIT_CONFIG"] = _CFG
for var in ("EK_SYNC_LOG", "EK_SYNC_LOCK", "EK_SYNC_RUNLOCK", "EK_PUT_LOG"):
    os.environ.pop(var, None)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _fake_foundation():
    def date(t):
        return types.SimpleNamespace(timeIntervalSince1970=lambda: t)
    return types.SimpleNamespace(
        NSDate=types.SimpleNamespace(dateWithTimeIntervalSince1970_=date))


@pytest.fixture(autouse=True)
def no_pyobjc(monkeypatch):
    """Foundation is a stand-in; EventKit cannot be imported at all."""
    monkeypatch.setitem(sys.modules, "Foundation", _fake_foundation())
    monkeypatch.setitem(sys.modules, "EventKit", None)


@pytest.fixture(autouse=True)
def no_apple_anywhere(monkeypatch):
    """Hard stop for every module: reaching EventKit fails the test."""
    import ek_sync

    def boom(*a, **k):
        raise AssertionError("test tried to reach Apple")
    monkeypatch.setattr(ek_sync, "_ek", boom)


@pytest.fixture(autouse=True)
def own_push_state(tmp_path, monkeypatch):
    """Each test gets its own push-pending state file."""
    import ek_sync
    monkeypatch.setattr(ek_sync, "PENDING_PATH",
                        str(tmp_path / "state/push-pending.json"), raising=False)


@pytest.fixture(autouse=True)
def no_calendar_database(monkeypatch):
    """Calendar's own database is never read in a test: what a series
    removal would also take is unknown unless a test says so."""
    import ek_split

    def unknown(uids, db=None):
        raise ek_split.LinksUnknown("tests never read Calendar's database")
    monkeypatch.setattr(ek_split, "calendar_links", unknown)
