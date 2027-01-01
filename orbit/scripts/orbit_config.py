#!/usr/bin/env python3
"""orbit_config: the one reader of ~/.config/orbit/orbit.yaml.

Every per-user value the scripts need (root, homes, sync host, calendars,
reminder list, state directory) comes from here; no script hard-codes a
path, host or calendar name. The file path can be overridden with
$ORBIT_CONFIG. A missing key takes the default below, and so does a missing
file on a first run. A file that should be there and is not (a link whose
target is gone, or a path named explicitly) stops the caller: defaults would
make this machine the sync host with the wrong calendars. The key reference
is references/config.md.

    python3 orbit_config.py          # print the resolved settings as JSON

Standard library only: PyYAML is used when importable, otherwise a small
parser that reads the subset orbit.yaml uses (block maps, block lists,
flow lists, quoted scalars, comments).
"""

import fnmatch
import json
import os
import re
import shutil
import socket
import sys

CONFIG_PATH = "~/.config/orbit/orbit.yaml"
SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The domain folder names are part of the Orbit standard, not per-user.
PROJECTS_DIR = "10_Projects"
AREAS_DIR = "20_Areas"
# what a reminder can be, by whose move it is and whether a day binds it
# (references/reminder-states.md). The words are fixed; orbit.yaml names the
# Reminders list of each (reminder_states).
REMINDER_STATES = ("deadline", "scheduled", "next", "waiting", "someday")

DEFAULTS = {
    "version": 1,
    "root": "~/Documents",
    "vault": "00_Vault",
    "inbox_dir": "~/Downloads",
    "workspace_dir": "~/Developer",
    "vocab": "~/.config/orbit/vocab.yaml",
    "filings": ".orbit/filings.jsonl",
    # keep / unsubscribe decisions on list mail (scripts/subscriptions.py)
    "subscriptions": ".orbit/subscriptions.jsonl",
    "index_cache": "~/.cache/orbit/vault_index.tsv",
    "extra_sources": [],
    "money_flow": {},
    "area_review": "quarterly",
    "sample_stylesheet": "",
    "addons": {},
    "homes": ["10_Projects/*", "20_Areas/*", "99_Archives/*"],
    "sync_host": "local",
    "ek_put_command": "",
    # how another machine runs filing.py on the sync host. Empty: derived
    "filing_command": "",
    # the same for subscriptions.py
    "subscriptions_command": "",
    "calendars": {
        "default": "Personal", "Research": "Research", "Dev": "Development",
        "Academic": "Academic", "Course": "Academic", "Admin": "Personal",
        "Legal": "Personal",
        "Asset": "Personal", "Career": "Personal", "Event": "Personal",
    },
    # false: an event with no data-calendar always goes to the default
    # calendar instead of the one its home's category maps to
    "calendar_by_category": True,
    "reminder_list": "Orbit",
    # other Reminders lists a reminder may name with data-list (for example a
    # list shared with the household). They must already exist: only
    # reminder_list is ever created.
    "reminder_lists": [],
    # state -> Reminders list (REMINDER_STATES below). A reminder that says
    # its state with data-state goes to that state's list. Empty: every
    # reminder goes to reminder_list. A list named only here is created when
    # first needed, like reminder_list.
    "reminder_states": {},
    "state_dir": "~/.orbit/ek",
    # launchd job that runs the push (`ek_sync.py --push`). Empty: ek_put runs
    # the push itself as a child process. Set it when the process calling
    # ek_put has no Calendar/Reminders grant (for example over ssh).
    "push_job": "",
    # folder (relative to root, or absolute) through which machines that are
    # not the sync host queue their ledger writes; the sync host drains it
    # (`ek_put.py drain`). Empty: such machines are refused, as before.
    "outbox": "",
    # a pusher heartbeat or a pending request older than this is reported
    "outbox_stale_minutes": 60,
    # what each home is for and which title words claim an entry (ek_shared)
    "homes_vocab": "",
    # the short, fixed list of first-level area groups (references/units.md,
    # "Areas on two levels"). Empty: areas sit directly in 20_Areas/.
    "areas_vocab": "",
    # the household place book: verified places by slug (scripts/place.py)
    "places_vocab": "",
    # a timed event written with no end, or end == start, gets this length
    "default_event_minutes": 60,
    # household member: the owner's tree as mounted here, and this member's
    # request folder inside it
    "shared_mount": "",
    "shared_outbox": "",
    # household owner: [{member, path, grants}]; grants = TSV of shared paths
    "member_outboxes": [],
    # interpreter command for ek_sync.py when ek_put runs the push itself.
    # Empty: this Python if it can import EventKit, else `uv run` with PyObjC.
    "sync_python": "",
    # delimiter word of the block the loop owns inside an event's notes
    "notes_marker": "Notes",
    # stylesheet linked from new ledgers (path relative to root, or absolute)
    "ledger_stylesheet": "",
    "sync_job": {"label": "com.orbit.ek-sync", "interval_minutes": 30},
    # files of the user's own procedures, read after the config (step 0)
    "owner_notes": [],
}

_LOCAL = ("", "local", "localhost", "127.0.0.1")


# --------------------------------------------------------------------------
# minimal YAML subset
# --------------------------------------------------------------------------

def _scalar(s):
    s = s.strip()
    if not s or s in ("~", "null"):
        return None
    if s[0] in "\"'" and s[-1] == s[0] and len(s) >= 2:
        body = s[1:-1]
        return body.replace('\\"', '"').replace("\\\\", "\\") if s[0] == '"' \
            else body.replace("''", "'")
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        return [_scalar(x) for x in _split_flow(inner)] if inner else []
    if s.startswith("{") and s.endswith("}"):
        inner = s[1:-1].strip()
        out = {}
        for part in _split_flow(inner) if inner else []:
            k, _, v = part.partition(":")
            out[_scalar(k)] = _scalar(v)
        return out
    low = s.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if re.fullmatch(r"[-+]?\d+", s):
        return int(s)
    return s


def _split_flow(s):
    out, cur, q, depth = [], "", None, 0
    for c in s:
        if q:
            cur += c
            if c == q:
                q = None
        elif c in "\"'":
            q, cur = c, cur + c
        elif c in "[{":
            depth, cur = depth + 1, cur + c
        elif c in "]}":
            depth, cur = depth - 1, cur + c
        elif c == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += c
    if cur.strip():
        out.append(cur)
    return out


def _strip_comment(line):
    q = None
    for i, c in enumerate(line):
        if q:
            if c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
    return line.rstrip()


def parse_yaml(text):
    lines = []
    for raw in text.splitlines():
        s = _strip_comment(raw)
        if s.strip() and s.strip() != "---":
            lines.append((len(s) - len(s.lstrip(" ")), s.strip()))
    pos = [0]

    def block(indent):
        if pos[0] >= len(lines):
            return None
        if lines[pos[0]][1].startswith("- ") or lines[pos[0]][1] == "-":
            return seq(lines[pos[0]][0])
        return mapping(lines[pos[0]][0])

    def mapping(indent):
        out = {}
        while pos[0] < len(lines):
            ind, s = lines[pos[0]]
            if ind < indent or s.startswith("- "):
                break
            key, _, rest = s.partition(":")
            pos[0] += 1
            if rest.strip():
                out[_scalar(key)] = _scalar(rest)
            elif pos[0] < len(lines) and lines[pos[0]][0] > ind:
                out[_scalar(key)] = block(lines[pos[0]][0])
            elif pos[0] < len(lines) and lines[pos[0]][0] == ind \
                    and lines[pos[0]][1].startswith("- "):
                out[_scalar(key)] = seq(ind)
            else:
                out[_scalar(key)] = None
        return out

    def seq(indent):
        out = []
        while pos[0] < len(lines):
            ind, s = lines[pos[0]]
            if ind != indent or not (s.startswith("- ") or s == "-"):
                break
            item = s[1:].strip()
            if re.match(r"^[^\"'\[{][^:]*:(\s|$)", item):
                # "- key: value" opens a mapping item
                lines[pos[0]] = (ind + 2, item)
                out.append(mapping(ind + 2))
            else:
                pos[0] += 1
                out.append(_scalar(item))
        return out

    return block(0) or {}


def read_file(path):
    text = open(path, encoding="utf-8").read()
    try:
        import yaml
        return yaml.safe_load(text) or {}
    except ImportError:
        return parse_yaml(text)


# --------------------------------------------------------------------------
# the resolved settings
# --------------------------------------------------------------------------

def _expand(p):
    return os.path.abspath(os.path.expandvars(os.path.expanduser(p))) if p else p


class Config:
    """Resolved settings. Attributes are plain values; methods answer
    questions that depend on a path or on this machine."""

    def __init__(self, raw=None, path=None):
        raw = dict(raw or {})
        ek = raw.get("ek") if isinstance(raw.get("ek"), dict) else {}

        def get(key):
            for src in (raw, ek):
                if src.get(key) not in (None, ""):
                    return src[key]
            return DEFAULTS[key]

        def under_root(key):
            """A path that, when not absolute, is relative to root."""
            p = os.path.expandvars(os.path.expanduser(str(get(key) or "")))
            return os.path.normpath(os.path.join(self.root, p)) if p else ""

        self.path = path
        self.version = get("version")
        self.root = _expand(get("root"))
        for key in ("vault", "inbox_dir", "workspace_dir", "vocab", "filings",
                    "subscriptions",
                    "index_cache", "sample_stylesheet", "outbox",
                    "ledger_stylesheet"):
            setattr(self, key, under_root(key))
        self.extra_sources = [str(x) for x in get("extra_sources")]
        mf = get("money_flow")
        mf = {"destination": mf} if isinstance(mf, str) else dict(mf)
        self.money_flow = {
            "destination": mf.get("destination") or "",
            "uploads_dir": _expand(mf.get("uploads_dir") or ""),
            "exceptions": mf.get("exceptions") or []}
        self.area_review = str(get("area_review"))
        self.addons = dict(get("addons") or {})
        self.addons_enabled = sorted(
            k for k, v in self.addons.items()
            if isinstance(v, dict) and v.get("enabled") is True)
        self.areas_vocab = _expand(str(get("areas_vocab") or ""))
        self.area_groups, self.area_system = self._read_areas()
        # a group only holds areas, so its children are homes and it is not
        self.group_dirs = tuple("%s/%s" % (AREAS_DIR, g) for g in self.area_groups)
        self.homes = []
        for h in (str(h).strip("/") for h in get("homes")):
            self.homes.append(h)
            if h == AREAS_DIR + "/*":
                self.homes += [g + "/*" for g in self.group_dirs]
        self.sync_host = str(get("sync_host")).strip()
        cals = get("calendars")
        if isinstance(cals, list):          # a plain list: the first is default
            cals = dict([("default", cals[0])] + [(c, c) for c in cals[1:]])
        self.calendars = dict(cals)
        self.calendars.setdefault("default", DEFAULTS["calendars"]["default"])
        self.calendar_by_category = get("calendar_by_category") not in (False, "false", "no", 0)
        self.reminder_list = str(get("reminder_list"))
        extra = get("reminder_lists") or []
        self.reminder_lists = [str(x) for x in
                               ([extra] if isinstance(extra, str) else extra)]
        self.reminder_states = self._read_states(get("reminder_states"))
        self.state_dir = _expand(get("state_dir"))
        self.push_job = str(get("push_job") or "")
        self.outbox_stale_minutes = int(get("outbox_stale_minutes"))
        self.homes_vocab = _expand(str(get("homes_vocab") or ""))
        self.places_vocab = _expand(str(get("places_vocab") or ""))
        self.default_event_minutes = int(get("default_event_minutes"))
        self.shared_mount = _expand(str(get("shared_mount") or ""))
        self.shared_outbox = _expand(str(get("shared_outbox") or ""))
        self.member_outboxes = [
            {"member": str(m["member"]), "path": _expand(str(m["path"])),
             "grants": _expand(str(m["grants"]))}
            for m in (get("member_outboxes") or [])]
        self.notes_marker = str(get("notes_marker"))
        job = dict(DEFAULTS["sync_job"], **(raw.get("sync_job") or {}))
        self.sync_job_label = str(job["label"])
        self.sync_job_interval = int(job["interval_minutes"])
        notes = get("owner_notes") or []
        self.owner_notes = [_expand(n) for n in ([notes] if isinstance(notes, str) else notes)]
        self._ek_put_command = str(get("ek_put_command") or "")
        self._filing_command = str(get("filing_command") or "")
        self._subscriptions_command = str(get("subscriptions_command") or "")
        self._sync_python = get("sync_python")

    @staticmethod
    def _read_states(raw):
        """{state: list name} of reminder_states. A name that is not a state
        raises: a misspelt state would send its reminders to the default
        list without a word."""
        if not raw:
            return {}
        if not isinstance(raw, dict):
            raise ValueError("reminder_states is a map of state: list name")
        unknown = sorted(str(k) for k in raw if str(k) not in REMINDER_STATES)
        if unknown:
            raise ValueError("reminder_states: %s is not a state (%s)" % (
                ", ".join(unknown), ", ".join(REMINDER_STATES)))
        return {k: str(raw[k]).strip() for k in REMINDER_STATES
                if raw.get(k) and str(raw[k]).strip()}

    def _read_areas(self):
        """({group: {holds, not}}, [flat system areas]) of areas_vocab. A
        configured but unreadable list raises: without it the loop would
        silently stop seeing every area inside a group."""
        if not self.areas_vocab:
            return {}, []
        v = read_file(self.areas_vocab)
        groups = v.get("groups") if isinstance(v, dict) else None
        if not isinstance(groups, dict) or not groups:
            raise ValueError("%s has no `groups` mapping" % self.areas_vocab)
        return ({str(k): (d if isinstance(d, dict) else {})
                 for k, d in groups.items()},
                [str(x) for x in v.get("system") or []])

    # -- calendars ---------------------------------------------------------

    @property
    def default_calendar(self):
        return self.calendars["default"]

    @property
    def allowed_calendars(self):
        """Every calendar the loop may write: the map's values, default first."""
        out = [self.default_calendar]
        for v in self.calendars.values():
            if v and v not in out:
                out.append(v)
        return tuple(out)

    @property
    def named_reminder_lists(self):
        """The lists a div may name with data-list: reminder_list first, then
        reminder_lists."""
        out = [self.reminder_list]
        for v in self.reminder_lists:
            if v and v not in out:
                out.append(v)
        return tuple(out)

    @property
    def allowed_reminder_lists(self):
        """Every Reminders list the loop may write and searches:
        named_reminder_lists, then the state lists."""
        out = list(self.named_reminder_lists)
        for v in self.reminder_states.values():
            if v not in out:
                out.append(v)
        return tuple(out)

    def calendar_for(self, source):
        """Calendar for an event div with no data-calendar: by the category of
        its home (2026_<Category>_..., the token after the year), else default."""
        if not self.calendar_by_category:
            return self.default_calendar
        home = os.path.basename(os.path.dirname(os.path.dirname(source or "")))
        m = re.match(r"^\d{4}_([^_]+)_", home)
        if m and m.group(1) in self.calendars:
            return self.calendars[m.group(1)]
        return self.default_calendar

    # -- homes and ledgers -------------------------------------------------

    def scan_globs(self):
        """Absolute globs of every ledger the loop scans, in a stable order."""
        return tuple(os.path.join(self.root, h, "admin", name)
                     for h in self.homes
                     for name in ("reminder.html", "calendar.html"))

    def match_home(self, rel):
        """True when `rel` (a path relative to root) is a home: it matches one
        of the `homes` globs segment by segment (`*` never spans a `/`) and
        is not a group of areas."""
        parts = [p for p in rel.split("/") if p]
        if "/".join(parts) in self.group_dirs:
            return False
        for h in self.homes:
            hp = h.split("/")
            if len(hp) == len(parts) and all(
                    fnmatch.fnmatchcase(a, b) for a, b in zip(parts, hp)):
                return True
        return False

    def new_area_error(self, rel):
        """Why a NEW area may not be created at `rel`, or None. Only with
        areas_vocab: the first level is a closed list the owner changes."""
        parts = [p for p in rel.split("/") if p]
        if not self.area_groups or parts[:1] != [AREAS_DIR] or len(parts) < 2:
            return None
        listed = ", ".join(self.area_groups)
        if "/".join(parts) in self.group_dirs:
            return ("%s is a group, not an area: create %s/<Area>" % (rel, rel))
        if parts[1] in self.area_groups or (
                len(parts) == 2 and parts[1] in self.area_system):
            return None
        return ("%s: %r is not a first-level area name. A new area goes inside "
                "one of: %s. Adding a name to that list is the owner's "
                "decision: ask first (%s)" % (rel, parts[1], listed,
                                              self.areas_vocab))

    # -- the sync host -----------------------------------------------------

    def is_sync_host(self):
        """True when this machine owns the ledgers (single-machine default)."""
        h = self.sync_host.lower()
        if h in _LOCAL:
            return True
        me = socket.gethostname().split(".")[0].lower()
        return h.split(".")[0] == me

    @property
    def ek_put_command(self):
        return self._ek_put_command or self._on_sync_host("ek_put.py")

    @property
    def filing_command(self):
        return self._filing_command or self._on_sync_host("filing.py")

    @property
    def subscriptions_command(self):
        return self._subscriptions_command or self._on_sync_host("subscriptions.py")

    def _on_sync_host(self, script):
        local = "python3 %s" % os.path.join(SKILL_DIR, "scripts", script)
        if self.sync_host.lower() in _LOCAL:
            return local
        return "ssh %s '%s'" % (self.sync_host, local)

    def sync_python(self):
        """Command list that runs a Python able to import EventKit."""
        v = self._sync_python
        if v:
            return list(v) if isinstance(v, list) else str(v).split()
        try:
            import importlib.util
            if importlib.util.find_spec("EventKit"):
                return [sys.executable]
        except (ImportError, ValueError):
            pass
        if shutil.which("uv"):
            return ["uv", "run", "--quiet", "--with",
                    "pyobjc-framework-EventKit", "--with",
                    "pyobjc-framework-CoreLocation", "python"]
        return [sys.executable]

    def as_dict(self):
        return {"config": self.path, "version": self.version,
                "root": self.root, "vault": self.vault,
                "inbox_dir": self.inbox_dir,
                "workspace_dir": self.workspace_dir, "homes": self.homes,
                "owner_notes": self.owner_notes,
                "addons_enabled": self.addons_enabled, "addons": self.addons,
                "vocab": self.vocab, "filings": self.filings,
                "subscriptions": self.subscriptions,
                "index_cache": self.index_cache,
                "extra_sources": self.extra_sources,
                "money_flow": self.money_flow,
                "area_review": self.area_review,
                "sample_stylesheet": self.sample_stylesheet,
                "sync_host": self.sync_host, "is_sync_host": self.is_sync_host(),
                "ek_put_command": self.ek_put_command,
                "filing_command": self.filing_command,
                "subscriptions_command": self.subscriptions_command,
                "calendars": self.calendars,
                "calendar_by_category": self.calendar_by_category,
                "allowed_calendars": list(self.allowed_calendars),
                "reminder_list": self.reminder_list,
                "reminder_lists": self.reminder_lists,
                "reminder_states": self.reminder_states,
                "allowed_reminder_lists": list(self.allowed_reminder_lists),
                "state_dir": self.state_dir, "push_job": self.push_job,
                "outbox": self.outbox,
                "outbox_stale_minutes": self.outbox_stale_minutes,
                "homes_vocab": self.homes_vocab,
                "areas_vocab": self.areas_vocab,
                "area_groups": self.area_groups,
                "area_system": self.area_system,
                "places_vocab": self.places_vocab,
                "default_event_minutes": self.default_event_minutes,
                "shared_mount": self.shared_mount,
                "shared_outbox": self.shared_outbox,
                "member_outboxes": self.member_outboxes,
                "notes_marker": self.notes_marker,
                "ledger_stylesheet": self.ledger_stylesheet,
                "sync_python": self._sync_python,
                "sync_job": {"label": self.sync_job_label,
                             "interval_minutes": self.sync_job_interval}}


def load(path=None):
    named = path or os.environ.get("ORBIT_CONFIG")
    path = _expand(named or CONFIG_PATH)
    if not os.path.exists(path):
        if named or os.path.lexists(path):
            sys.exit("orbit_config: orbit.yaml unreachable: %s (mount or "
                     "cloud folder down?)" % os.path.realpath(path))
        return Config({}, None)                     # a first run
    try:
        raw = read_file(path)
    except Exception as e:
        sys.exit("orbit_config: cannot parse %s: %s" % (path, e))
    if not isinstance(raw, dict):
        sys.exit("orbit_config: %s is not a mapping" % path)
    try:
        return Config(raw, path)
    except (OSError, ValueError) as e:
        sys.exit("orbit_config: areas_vocab unusable (mount or cloud folder "
                 "down?): %s" % e)


if __name__ == "__main__":
    print(json.dumps(load().as_dict(), indent=1, ensure_ascii=False))
