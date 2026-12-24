#!/usr/bin/env python3
"""Orbit first-run setup.

Gets a Mac ready for Orbit, in order: links the skill into
~/.claude/skills/orbit, creates the five domain folders (and a CLAUDE.md stub
in each) under the root, writes ~/.config/orbit/orbit.yaml and a starter
vocabulary, prints (or, with --install-job, installs) the launchd job that
runs the ek sync loop, and with --apple asks for Calendar and Reminders
access and checks (with --create-calendars, creates) the calendars and list.
--check changes nothing and reports what is still missing.

Nothing is ever overwritten: existing folders and CLAUDE.md files are left
alone, and an existing orbit.yaml is kept unless --force is given.

  python3 setup.py                          # interactive
  python3 setup.py --yes                    # accept every default
  python3 setup.py --yes --dry-run          # show what would happen
  python3 setup.py --yes --target DIR     # treat DIR as $HOME (tests)
  python3 setup.py --apple --create-calendars   # Apple step (permission dialogs)
  python3 setup.py --check                  # verify; exit 1 if anything is missing

Standard library only; the YAML is written by hand so no PyYAML is needed.
"""
from __future__ import annotations

import argparse
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))
import orbit_config  # noqa: E402

JOB_LABEL = "com.orbit.ek-sync"

DOMAINS = [
    ("00_Vault", "vault"),
    ("10_Projects", "projects"),
    ("20_Areas", "areas"),
    ("30_Resources", "resources"),
    ("99_Archives", "archives"),
]

# Category -> Apple calendar. Categories are the first token after the year
# in a project folder name (2026_Research_ExamplePaper -> Research).
DEFAULT_CALENDARS = {
    "default": "Personal",
    "Research": "Research",
    "Dev": "Development",
    "Academic": "Academic",
    "Course": "Academic",
    "Admin": "Personal",
    "Legal": "Personal",
    "Asset": "Personal",
    "Career": "Personal",
    "Event": "Personal",
}

STUBS = {
    "vault": """# 00_Vault

Immutable facts: identity, assets, records, filed returns. The single source
of truth for documents that must not change.

- File names: `YYYY-MM-DD_Category_Entity_description.ext` (rules in the
  Orbit skill's `references/vault.md`; categories in the vocabulary file).
- Folders: one per kind of fact (Identity, Assets, Financial, Legal,
  Academic, Medical, Personal), numbered `01_` .. `07_`.
- Never edit a file in place. A corrected version is a new file.
- Projects and areas reference Vault files by relative symlink; they never
  copy them.
""",
    "projects": """# 10_Projects

Active work with an end. One folder per project:
`YYYY_Category_Entity_Description` (e.g. `2026_Research_ExamplePaper`).

Every project is a home with the same shell: `CLAUDE.md`, `README.md`
(goal and Definition of Done), `notes/`, `admin/` with the ledgers
`calendar.html`, `reminder.html` and (once anyone else is involved)
`people.html`. Heavy artifacts (code, paper, data) live in their own repos
under the workspace directory and are symlinked in.

Write ledgers only through the ledger command (`scripts/ek_put.py`), never
by editing the file.
When a project is done, archive it to `99_Archives/`.
""",
    "areas": """# 20_Areas

Capabilities and systems you keep up indefinitely (health, finance,
a language, a homelab). An area is a home with exactly the same shell as a
project; the only difference is that it never ends. Review it
periodically; when it stops mattering, retire it to `99_Archives/`.

Folder names are PascalCase without a year (e.g. `Finance_Planning`).
""",
    "resources": """# 30_Resources

External material you collected for reference: articles, books, manuals,
datasets. Read-only library; nothing here is your own work in progress.
Group by subject folder; keep the original file names unless they are
meaningless.
""",
    "archives": """# 99_Archives

Finished projects and retired areas, moved here whole (shell, ledgers and
all). Archived ledgers are still scanned by the sync loop, so history stays
visible; nothing new is added to them. To revive one, move the folder back.
""",
}


# ---------------------------------------------------------------- helpers

def expand(p: str, home: Path) -> Path:
    """Expand ~ against `home` (the real one, or --target)."""
    if p == "~" or p.startswith("~/"):
        return home / p[2:] if p != "~" else home
    return Path(p)


def tildify(p: Path, home: Path) -> str:
    try:
        return "~/" + str(p.relative_to(home)) if p != home else "~"
    except ValueError:
        return str(p)


def ask(prompt: str, default: str, interactive: bool) -> str:
    if not interactive:
        return default
    ans = input(f"{prompt} [{default}]: ").strip()
    return ans or default


def yq(s: str) -> str:
    """Quote a scalar for YAML if it needs it."""
    if s == "" or any(c in s for c in ":#{}[],&*!|>'\"%@`") or s != s.strip() \
            or s.lower() in ("yes", "no", "true", "false", "null", "on", "off", "~"):
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return s


def render_config(cfg: dict) -> str:
    cal = cfg["calendars"]
    lines = [
        "# Orbit configuration. Reference: <orbit skill>/references/config.md",
        "version: 1",
        "",
        f"root: {yq(cfg['root'])}",
        f"inbox_dir: {yq(cfg['inbox_dir'])}",
        f"workspace_dir: {yq(cfg['workspace_dir'])}",
        "",
        "# Folders scanned for homes (projects, areas, archives), relative to root.",
        "homes:",
        *[f"  - {yq(g)}" for g in cfg["homes"]],
        "",
        "# 'local' or an ssh alias of the machine that owns the ledgers and",
        "# talks to Apple Calendar / Reminders.",
        f"sync_host: {yq(cfg['sync_host'])}",
        "# Empty = derived from sync_host (see config.md).",
        f"ek_put_command: {yq(cfg['ek_put_command'])}",
        "",
        "# Apple calendar per project category; 'default' catches the rest.",
        "calendars:",
        *[f"  {k}: {yq(v)}" for k, v in cal.items()],
        f"reminder_list: {yq(cfg['reminder_list'])}",
        "",
        "# Where proof-of-payment documents go instead of the Vault (optional).",
        *([f"money_flow:", f"  destination: {yq(cfg['money_flow'])}"]
          if cfg["money_flow"] else
          ["# money_flow:", "#   destination: receipts   # or a folder; unset = 00_Vault/03_Financial/"]),
        "",
        "# Optional add-ons under <orbit skill>/addons/, all off by default.",
        "addons: {}" if not cfg["addons"] else "addons:",
        *[f"  {a.replace('-', '_')}: {{ enabled: true }}" for a in cfg["addons"]],
        "",
        "sync_job:",
        f"  label: {yq(cfg['sync_job']['label'])}",
        f"  interval_minutes: {cfg['sync_job']['interval_minutes']}",
        "",
    ]
    return "\n".join(lines)


def job_plist(cfg: dict, home: Path) -> bytes:
    logs = home / "Library/Logs/orbit"
    # The periodic job only pulls Apple-side changes back; pushes are started
    # by ek_put.py after each write. It needs a Python that imports EventKit.
    py = sync_python()
    prog = [*py, str(SKILL_DIR / "scripts" / "ek_sync.py"), "--reverse-only"]
    return plistlib.dumps({
        "Label": cfg["sync_job"]["label"],
        "ProgramArguments": prog,
        "StartInterval": int(cfg["sync_job"]["interval_minutes"]) * 60,
        "RunAtLoad": True,
        "StandardOutPath": str(logs / "ek-sync.out.log"),
        "StandardErrorPath": str(logs / "ek-sync.err.log"),
        "EnvironmentVariables": {"ORBIT_CONFIG": str(
            home / ".config/orbit/orbit.yaml")},
    })


def job_loaded(label: str) -> bool:
    return subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{label}"],
                          capture_output=True).returncode == 0


def sync_python() -> list[str]:
    """Interpreter for ek_sync.py, with absolute paths (launchd has no PATH)."""
    cmd = orbit_config.Config({}).sync_python()
    exe = shutil.which(cmd[0]) or cmd[0]
    return [exe, *cmd[1:]]


# ---------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Orbit first-run setup.")
    ap.add_argument("--root", help="root of the five domains (default ~/Documents)")
    ap.add_argument("--inbox", help="inbox folder (default ~/Downloads)")
    ap.add_argument("--workspace", help="workspace repos folder (default ~/Developer)")
    ap.add_argument("--calendar", help="default Apple calendar (default Personal)")
    ap.add_argument("--category-calendar", action="append", default=[],
                    metavar="CATEGORY=CALENDAR",
                    help="map a project category to a calendar; repeatable")
    ap.add_argument("--reminder-list", help="Apple Reminders list (default Orbit)")
    ap.add_argument("--sync-host", help="'local' (default) or an ssh alias")
    ap.add_argument("--money-flow", default=None,
                    help="optional destination for receipts: a folder, or 'receipts' for the add-on")
    ap.add_argument("--addon", action="append", default=[],
                    help="enable an add-on by name; repeatable")
    ap.add_argument("--interval", type=int, default=30,
                    help="sync job interval in minutes (default 30)")
    ap.add_argument("--install-job", action="store_true",
                    help="write the launchd plist to ~/Library/LaunchAgents and load it")
    ap.add_argument("--force", action="store_true",
                    help="overwrite an existing orbit.yaml (folders and stubs are never overwritten)")
    ap.add_argument("--dry-run", action="store_true", help="print actions, write nothing")
    ap.add_argument("--target", help="use this directory as $HOME (for tests)")
    ap.add_argument("--yes", "-y", action="store_true", help="no prompts; use flags and defaults")
    ap.add_argument("--apple", action="store_true",
                    help="ask for Calendar/Reminders access and check the calendars and list")
    ap.add_argument("--create-calendars", action="store_true",
                    help="with --apple (or --check --apple): create missing calendars and the list")
    ap.add_argument("--no-link", action="store_true",
                    help="do not link the skill into ~/.claude/skills/orbit")
    ap.add_argument("--check", action="store_true",
                    help="change nothing; report what is missing (exit 1 if anything is)")
    a = ap.parse_args(argv)

    home = Path(a.target).expanduser().resolve() if a.target else Path.home()
    if a.check:
        return check(home, a)
    interactive = not a.yes and sys.stdin.isatty()
    dry = a.dry_run
    if a.target and not dry:
        home.mkdir(parents=True, exist_ok=True)

    root_s = a.root or ask("Root folder for the five domains", "~/Documents", interactive)
    inbox_s = a.inbox or ask("Inbox folder", "~/Downloads", interactive)
    ws_s = a.workspace or ask("Workspace repos folder", "~/Developer", interactive)
    cals = dict(DEFAULT_CALENDARS)
    cals["default"] = a.calendar or ask("Default Apple calendar", cals["default"], interactive)
    for pair in a.category_calendar:
        if "=" not in pair:
            ap.error(f"--category-calendar needs CATEGORY=CALENDAR, got {pair!r}")
        k, v = pair.split("=", 1)
        cals[k.strip()] = v.strip()
    # Categories that only pointed at the old default follow the new one.
    for k, v in DEFAULT_CALENDARS.items():
        if k != "default" and v == DEFAULT_CALENDARS["default"] and \
                not any(p.split("=", 1)[0].strip() == k for p in a.category_calendar):
            cals[k] = cals["default"]
    rlist = a.reminder_list or ask("Apple Reminders list", "Orbit", interactive)
    host = a.sync_host or ask("Sync host ('local' or an ssh alias)", "local", interactive)

    cfg = {
        "root": root_s, "inbox_dir": inbox_s, "workspace_dir": ws_s,
        "homes": ["10_Projects/*", "20_Areas/*", "99_Archives/*"],
        "sync_host": host, "ek_put_command": "",
        "calendars": cals, "reminder_list": rlist,
        "money_flow": a.money_flow or "", "addons": a.addon,
        "sync_job": {"label": JOB_LABEL, "interval_minutes": a.interval},
    }

    tag = "[dry-run] " if dry else ""
    root = expand(root_s, home)

    # 0. the skill itself
    if not a.no_link:
        link = home / ".claude/skills/orbit"
        if link.exists() or link.is_symlink():
            same = link.resolve() == SKILL_DIR
            print(f"exists   {link}" + ("" if same else f" (points elsewhere: {link.resolve()}; left alone)"))
        else:
            print(f"{tag}link     {link} -> {SKILL_DIR}")
            if not dry:
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(SKILL_DIR)

    # 1. domain folders + CLAUDE.md stubs
    for folder, key in DOMAINS:
        d = root / folder
        if d.is_dir():
            print(f"exists   {d}")
        else:
            print(f"{tag}mkdir    {d}")
            if not dry:
                d.mkdir(parents=True)
        stub = d / "CLAUDE.md"
        if stub.exists():
            print(f"exists   {stub}")
        else:
            print(f"{tag}write    {stub}")
            if not dry:
                stub.write_text(STUBS[key])
    inbox = expand(inbox_s, home)
    if not inbox.is_dir():
        print(f"note     inbox {inbox} does not exist; create it or change inbox_dir")

    # 2. config
    conf = home / ".config/orbit/orbit.yaml"
    text = render_config(cfg)
    if conf.is_symlink() and not conf.exists():
        sys.exit(f"setup: {conf} links to {conf.resolve()}, which cannot be "
                 "reached (mount or cloud folder down?)")
    here = host == "local"
    if conf.exists() and not a.force:
        print(f"exists   {conf} (kept; pass --force to replace)")
        # the kept file, not the flags, says which job runs and where
        kept = orbit_config.load(str(conf))
        host, here = kept.sync_host, kept.is_sync_host()
        cfg["sync_job"] = {"label": kept.sync_job_label,
                           "interval_minutes": kept.sync_job_interval}
    else:
        print(f"{tag}write    {conf}")
        if not dry:
            conf.parent.mkdir(parents=True, exist_ok=True)
            conf.write_text(text)
    if dry:
        print("\n--- orbit.yaml ---\n" + text)

    # 3. vocabulary (starter copy; never overwritten)
    vocab = vocab_path(conf, home)
    if vocab.exists():
        print(f"exists   {vocab}")
    else:
        print(f"{tag}write    {vocab} (from references/vocab.example.yaml)")
        if not dry:
            vocab.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SKILL_DIR / "references" / "vocab.example.yaml", vocab)

    # 4. sync job
    plist = job_plist(cfg, home)
    label = cfg["sync_job"]["label"]
    dest = home / "Library/LaunchAgents" / f"{label}.plist"
    if not here:
        print(f"note     sync_host={host}: install the sync job on that machine, not here")
    if a.install_job and here and not a.target and job_loaded(label):
        print(f"exists   job {label} is already loaded; left alone "
              f"(to replace it: launchctl bootout gui/{os.getuid()}/{label})")
    elif a.install_job and here:
        if dest.exists() and not a.force:
            print(f"exists   {dest} (kept; pass --force to replace)")
        else:
            print(f"{tag}write    {dest}")
            if not dry:
                dest.parent.mkdir(parents=True, exist_ok=True)
                (home / "Library/Logs/orbit").mkdir(parents=True, exist_ok=True)
                dest.write_bytes(plist)
        load = ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(dest)]
        if dry or a.target:
            print(f"{tag}skip     {' '.join(load)}")
        else:
            r = subprocess.run(load, capture_output=True, text=True)
            print(f"load     rc={r.returncode} {r.stderr.strip()}")
    else:
        print(f"\n--- launchd job (not installed; rerun with --install-job, "
              f"it goes to {tildify(dest, home)}) ---")
        print(plist.decode())

    # 5. Apple: access, calendars, Reminders list
    rc = 0
    if a.apple and here:
        if dry or a.target:
            print(f"{tag}skip     Apple step (needs the real Mac; run without --dry-run/--target)")
        else:
            rc = run_apple(conf, a.create_calendars)
    elif here:
        print("next     python3 setup.py --apple --create-calendars   "
              "(Calendar/Reminders permission dialogs; answer them at the Mac)")

    print("\ndone. Verify with: python3 setup.py --check --apple" if not dry
          else "\ndry run: nothing written.")
    return rc


def vocab_path(conf: Path, home: Path) -> Path:
    """`vocab` of an existing config, else the default place."""
    raw = orbit_config.read_file(str(conf)) if conf.exists() else {}
    return expand(str(raw.get("vocab") or "~/.config/orbit/vocab.yaml"), home)


def run_apple(conf: Path, create: bool) -> int:
    cmd = [*sync_python(), str(SKILL_DIR / "scripts" / "apple_setup.py")]
    if create:
        cmd.append("--create")
    env = dict(os.environ, ORBIT_CONFIG=str(conf))
    r = subprocess.run(cmd, env=env, text=True, capture_output=True)
    for line in (r.stdout + r.stderr).splitlines():
        print(f"apple    {line}")
    return r.returncode


def check(home: Path, a) -> int:
    """Report every setup item as ok / MISSING with the fix. Writes nothing."""
    rows = []

    def row(ok, item, fix=""):
        rows.append((ok, item, fix))

    row(sys.version_info >= (3, 9), f"python {sys.version.split()[0]} (need 3.9+)",
        "install a newer python3")
    # a non-login ssh shell has neither of these two folders on its PATH
    path = os.pathsep.join([os.environ.get("PATH", ""), str(home / ".local/bin"),
                            "/opt/homebrew/bin"])
    row(bool(shutil.which("uv", path=path)) or _has_eventkit(), "uv (or a Python with pyobjc EventKit)",
        "brew install uv")
    link = home / ".claude/skills/orbit"
    row(link.exists() and link.resolve() == SKILL_DIR, f"skill linked at {link}",
        "python3 setup.py (or ln -s <skill> ~/.claude/skills/orbit)")
    conf = Path(os.environ.get("ORBIT_CONFIG") or home / ".config/orbit/orbit.yaml")
    cfg = None
    if conf.exists():
        try:
            raw = orbit_config.read_file(str(conf))
            cfg = orbit_config.Config(raw, path=str(conf))
            row(True, f"config {conf}")
        except Exception as e:  # noqa: BLE001
            row(False, f"config {conf} parses", f"fix the file: {e}")
    elif conf.is_symlink():
        row(False, f"config {conf}", f"cannot reach {conf.resolve()}: "
            "bring the mount or cloud folder back")
    else:
        row(False, f"config {conf}", "python3 setup.py")
    if cfg is not None:
        d = raw  # unexpanded, so --target homes resolve against the test $HOME
        root = expand(str(d.get("root") or "~/Documents"), home)
        for folder, _ in DOMAINS:
            row((root / folder).is_dir(), f"folder {root / folder}", "python3 setup.py")
        inbox = expand(str(d.get("inbox_dir") or "~/Downloads"), home)
        row(inbox.is_dir(), f"inbox {inbox}", "create it or change inbox_dir")
        vocab = vocab_path(conf, home)
        row(vocab.exists(), f"vocabulary {vocab}", "python3 setup.py")
        if cfg.is_sync_host():
            for label, fix in (
                    (cfg.sync_job_label, "python3 setup.py --install-job"),
                    (cfg.push_job, "load the job named by push_job")):
                if label:
                    plist = home / "Library/LaunchAgents" / f"{label}.plist"
                    row(plist.exists() and (bool(a.target) or job_loaded(label)),
                        f"job {label} installed and loaded", fix)
        else:
            row(True, f"sync job: runs on {d.get('sync_host')} (remote-host add-on)")
    for ok, item, fix in rows:
        print(f"{'ok     ' if ok else 'MISSING'}  {item}" + ("" if ok else f"   -> {fix}"))
    rc = 0 if all(r[0] for r in rows) else 1
    if a.apple and not a.target:
        print("-- Apple (Calendar / Reminders) --")
        rc = run_apple(conf, a.create_calendars) or rc
    print("\nall set." if rc == 0 else "\nsomething is missing; see above.")
    return rc


def _has_eventkit() -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec("EventKit") is not None
    except (ImportError, ValueError):
        return False


if __name__ == "__main__":
    sys.exit(main())
