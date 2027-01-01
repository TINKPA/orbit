# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml"]
# ///
"""filing.py: Orbit inbox bookkeeping (dedup, name check, filing log).

    uv run scripts/filing.py config                  # show the resolved paths
    uv run scripts/filing.py index [--rebuild]       # SHA-256 index of the Vault (+ money-flow originals)
    uv run scripts/filing.py lookup FILE...          # is this exact file already filed? new / duplicate / filed-before-now-missing
    uv run scripts/filing.py lookup --origin ID      # was this origin id (e.g. a mail Message-ID) filed before?
    uv run scripts/filing.py check NAME...           # is this a valid Vault (VNS) file name?
    uv run scripts/filing.py record --json '{...}'   # append one filing to the filing log
    uv run scripts/filing.py log [--days 30]         # recent filings as a table

All paths come from ~/.config/orbit/orbit.yaml (override with $ORBIT_CONFIG);
missing keys fall back to defaults (root ~/Documents, vocab ~/.config/orbit/vocab.yaml,
filings <root>/.orbit/filings.jsonl).
Read-only except `index` (writes its cache) and `record` (appends one line).
Never moves or deletes anything.

The log has one writer, the sync host (`sync_host`): two machines appending to
a cloud-synced file lose lines, because the cloud keeps one whole version.
Elsewhere `record` checks the filing here (the file is here, the cloud may not
have carried it over yet) and sends the line to the sync host through
`filing_command`. `recorded: true` means the line was read back from the log
there. `lookup` and `log` read this machine's copy, which follows when the
cloud has synced.

Exit codes: 0 ok, 1 a check failed (bad name, record rejected, duplicate
with --fail-on-dup), 2 usage / config error.
"""
import datetime
import fcntl
import hashlib
import json
import os
import re
import shlex
import stat
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orbit_config
from orbit_config import read_file as read_yaml  # PyYAML if present, else the built-in subset parser

SF_DATALESS = 0x40000000          # macOS iCloud placeholder: reading it would trigger a download
SCHEMA_VERSION = 1
FORWARD_TIMEOUT = 90              # seconds for one try at the sync host
LEGACY_HINT = {}

KINDS = {"vault", "money-flow", "project", "area", "resource", "trash", "skip"}
KEPT = {"vault", "money-flow", "project", "area", "resource"}
# Core sources. Add-ons register more through extra_sources in orbit.yaml.
CORE_SOURCES = {"downloads", "desktop", "mail-eml", "portal-download", "chat-text", "url", "in-place"}


def expand(p):
    return os.path.abspath(os.path.expandvars(os.path.expanduser(p))) if p else p


def load_config():
    """What this script needs from orbit.yaml, read by orbit_config."""
    try:
        c = orbit_config.load()
    except SystemExit as e:
        print(f"filing: {e.code}", file=sys.stderr)
        sys.exit(2)
    return {
        "config": c.path,
        "root": c.root,
        "inbox_dir": c.inbox_dir,
        "vault": c.vault,
        "vocab": c.vocab if os.path.exists(c.vocab) else None,
        "filings": c.filings,
        "index_cache": c.index_cache,
        "money_flow_destination": c.money_flow["destination"],
        "money_flow_uploads": c.money_flow["uploads_dir"],
        "sources": CORE_SOURCES | set(c.extra_sources),
        "sync_host": c.sync_host,
        "is_sync_host": c.is_sync_host(),
        "filing_command": c.filing_command,
        "lock": os.path.join(c.state_dir, "filings.lock"),
    }


def load_vocab(cfg):
    """(active, all, project_only) category sets; None when no vocabulary is configured."""
    if not cfg["vocab"]:
        return None
    v = read_yaml(cfg["vocab"])
    cats = v.get("categories") or {}
    active = {k for k, c in cats.items() if (c or {}).get("status", "active") == "active"}
    global LEGACY_HINT
    LEGACY_HINT = {k: ("money-flow: send to the money-flow destination, not the Vault"
                       if (c or {}).get("route") == "money_flow"
                       else f"use {(c or {}).get('use_instead', 'an active category')}")
                   for k, c in cats.items() if (c or {}).get("status") == "legacy"}
    return active, set(cats), set((v.get("project_only") or {}).keys())


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_dataless(st):
    return bool(getattr(st, "st_flags", 0) & SF_DATALESS)


def tilde(p):
    home = os.path.expanduser("~")
    return ("~" + p[len(home):]) if p and p.startswith(home + os.sep) else p


# ---------------------------------------------------------------- index
def read_cache(path):
    rows = {}
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            parts = line.rstrip("\n").split("\t")
            if len(parts) == 4 and not line.startswith("#"):
                digest, size, mtime, rel = parts
                rows[rel] = (digest, int(size), float(mtime))
    return rows


def cmd_index(cfg, args):
    cache_path = cfg["index_cache"]
    vault = cfg["vault"]
    if not os.path.isdir(vault):
        print(f"filing: vault {vault} does not exist", file=sys.stderr)
        return 2
    old = {} if "--rebuild" in args else read_cache(cache_path)
    new, hashed, skipped_dataless, unreadable = {}, 0, 0, 0
    for d, subdirs, files in os.walk(vault):
        subdirs[:] = [s for s in subdirs if not s.startswith(".")]
        for f in files:
            if f.startswith("."):
                continue
            p = os.path.join(d, f)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            rel = os.path.relpath(p, vault)
            prev = old.get(rel)
            if prev and prev[1] == st.st_size and prev[2] == st.st_mtime:
                new[rel] = prev
                continue
            if is_dataless(st):
                skipped_dataless += 1
                continue
            try:
                new[rel] = (sha256(p), st.st_size, st.st_mtime)
            except OSError:
                unreadable += 1
                continue
            hashed += 1
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    tmp = cache_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(f"# sha256\tsize\tmtime\tpath-under-vault  (schema_version {SCHEMA_VERSION})\n")
        for rel, (digest, size, mtime) in sorted(new.items()):
            fh.write(f"{digest}\t{size}\t{mtime}\t{rel}\n")
    os.replace(tmp, cache_path)
    print(json.dumps({"indexed": len(new), "hashed_now": hashed,
                      "skipped_dataless": skipped_dataless, "unreadable": unreadable,
                      "money_flow_originals": len(money_flow_hashes(cfg)),
                      "cache": tilde(cache_path)}, ensure_ascii=False))
    return 0


def money_flow_hashes(cfg):
    """Optional: a money-flow store that keeps each original as <sha256>.<ext>."""
    d = cfg.get("money_flow_uploads")
    out = {}
    if d and os.path.isdir(d):
        for f in os.listdir(d):
            stem = f.split(".", 1)[0]
            if re.fullmatch(r"[0-9a-f]{64}", stem):
                out[stem] = f
    return out


def read_filings(path):
    if not os.path.exists(path):
        return []
    out = []
    for line in open(path, encoding="utf-8"):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def verdict(recs, indexed=()):
    """(status, dest) for the log lines about one item, oldest first.

    A log line says the item was filed then, not that it is there now: the
    copy may have been withdrawn or archived since. Only a kept item with a
    local path can be tested; trashed ones and ids in another tool stand."""
    if not recs:
        return "new", None

    def there(r):
        dest = str(r.get("dest") or "")
        return (r.get("kind") not in KEPT or not dest.startswith(("/", "~"))
                or r.get("sha256") in indexed or os.path.exists(expand(dest)))

    last = recs[-1]
    if not there(last):
        live = [r for r in recs if r.get("kind") in KEPT and there(r)]
        if not live:
            return "filed-before-now-missing", last.get("dest")
        last = live[-1]
    return "duplicate", last.get("dest")


def cmd_lookup(cfg, args):
    fail_on_dup = "--fail-on-dup" in args
    by_hash = {}
    for rel, (digest, _s, _m) in read_cache(cfg["index_cache"]).items():
        by_hash.setdefault(digest, []).append(tilde(os.path.join(cfg["vault"], rel)))
    mf = money_flow_hashes(cfg)
    if "--origin" in args:
        i = args.index("--origin")
        if i + 1 >= len(args):
            print("usage: filing.py lookup --origin ID", file=sys.stderr)
            return 2
        return lookup_origin(cfg, args[i + 1], fail_on_dup, by_hash, mf)
    files = [a for a in args if not a.startswith("--")]
    if not files:
        print("usage: filing.py lookup FILE... | lookup --origin ID", file=sys.stderr)
        return 2
    if not os.path.exists(cfg["index_cache"]):
        print("filing: no index yet; run `filing.py index` first", file=sys.stderr)
    filed = {}
    for r in read_filings(cfg["filings"]):
        filed.setdefault(r.get("sha256"), []).append(r)
    rc = 0
    for f in files:
        try:
            digest = sha256(f)
        except OSError as e:
            print(json.dumps({"file": f, "error": str(e)}))
            rc = 2
            continue
        status, dest = verdict(filed.get(digest, []))
        rec = {"file": f, "sha256": digest, "vault": by_hash.get(digest, []),
               "money_flow": mf.get(digest), "filings": dest}
        rec["status"] = "duplicate" if rec["vault"] or rec["money_flow"] else status
        if rec["status"] == "duplicate" and fail_on_dup:
            rc = max(rc, 1)
        print(json.dumps(rec, ensure_ascii=False))
    return rc


def lookup_origin(cfg, origin, fail_on_dup, by_hash, mf):
    """Same item, other bytes (e.g. one email exported with LF vs CRLF): match its origin id."""
    key = origin.strip().strip("<>")
    recs = [r for r in read_filings(cfg["filings"]) if key and
            (key in (r.get("origin_id") or "") or key in (r.get("original") or ""))]
    status, _ = verdict(recs, {**by_hash, **mf})
    hits = [{"date": r.get("date"), "kind": r.get("kind"), "dest": r.get("dest")} for r in recs]
    print(json.dumps({"origin": origin, "filings": hits, "status": status}, ensure_ascii=False))
    return 1 if (status == "duplicate" and fail_on_dup) else 0


# ---------------------------------------------------------------- VNS check
VNS_RE = re.compile(r"^(\d{4}(?:-\d{2}){0,2})_([A-Z][A-Za-z]+)_([^_\s][^\s]*?)_([^\s]+)\.([A-Za-z0-9]+)$")


def check_name(name, vocab):
    m = VNS_RE.match(os.path.basename(name))
    if not m:
        return "not YYYY-MM-DD_Category_Entity_description.ext (no spaces)"
    date, cat = m.group(1), m.group(2)
    try:
        parts = [int(x) for x in date.split("-")]
        datetime.date(parts[0], parts[1] if len(parts) > 1 else 1, parts[2] if len(parts) > 2 else 1)
    except ValueError:
        return f"bad date {date}"
    if vocab is None:
        return None
    active, all_cats, project_only = vocab
    if cat in active or cat in project_only:
        return None
    if cat in all_cats:
        return f"category {cat} is legacy: {LEGACY_HINT.get(cat, 'use an active category')}"
    return f"category {cat} is not in the vocabulary"


def cmd_check(cfg, args):
    if not args:
        print("usage: filing.py check NAME...", file=sys.stderr)
        return 2
    vocab = load_vocab(cfg)
    if vocab is None:
        print("note: no vocabulary file found; checking the format only", file=sys.stderr)
    rc = 0
    for n in args:
        err = check_name(n, vocab)
        print(f"{'ok  ' if not err else 'FAIL'} {n}" + (f"  -- {err}" if err else ""))
        rc |= bool(err)
    return rc


# ---------------------------------------------------------------- record
REQUIRED = ("source", "original", "kind", "dest")


def validate(rec, cfg, here=True):
    """here=False: a line another machine sent. It checked that dest exists;
    the cloud may not have brought the file to this machine yet."""
    errs = []
    for k in REQUIRED:
        if not rec.get(k):
            errs.append(f"missing {k}")
    kind = rec.get("kind")
    if kind and kind not in KINDS:
        errs.append(f"kind must be one of {sorted(KINDS)}")
    if rec.get("source") and rec["source"] not in cfg["sources"]:
        errs.append(f"source must be one of {sorted(cfg['sources'])} "
                    "(an add-on registers a new one in extra_sources)")
    if kind in KEPT and not re.fullmatch(r"[0-9a-f]{64}", rec.get("sha256", "")):
        errs.append("sha256 (64 hex) is required for anything kept")
    raw = rec.get("dest", "")
    local = raw.startswith(("/", "~"))
    dest = expand(raw) if kind in KEPT and local else ""
    if kind == "vault":
        err = check_name(rec.get("dest", ""), load_vocab(cfg))
        if err:
            errs.append(f"dest name: {err}")
        if dest and not dest.startswith(cfg["vault"] + os.sep):
            errs.append(f"vault dest must be under {tilde(cfg['vault'])}")
    if here and dest and not os.path.exists(dest):
        errs.append("dest does not exist yet: record after the move, not before")
    if kind == "money-flow" and not local and not (rec.get("mf_id") or rec.get("mf_status") in ("dedup", "near_dup")):
        errs.append("money-flow filings to an external tool need mf_id (or mf_status dedup/near_dup)")
    if kind in KEPT - {"money-flow"} and raw and not local:
        errs.append("dest must be an absolute or ~ path")
    if len(rec.get("note", "")) > 200:
        errs.append("note > 200 chars: the story belongs in the project's calendar record")
    return errs


def has_line(path, line):
    if not os.path.exists(path):
        return False
    with open(path, "rb") as fh:
        return any(row.rstrip(b"\n") == line for row in fh)


def append_line(cfg, text, once=False):
    """Append one line under the lock, then read the file again. Returns None,
    or why the line is not in the log. once=True (a forwarded line, which may
    be sent twice): a line that is there already is not written again."""
    path, line = cfg["filings"], text.encode("utf-8")
    try:
        for p in (path, cfg["lock"]):
            os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(cfg["lock"], "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if once and has_line(path, line):
                return None
            with open(path, "a+b") as fh:
                torn = b""
                if fh.seek(0, os.SEEK_END):
                    fh.seek(-1, os.SEEK_END)
                    torn = b"" if fh.read(1) == b"\n" else b"\n"
                fh.write(torn + line + b"\n")
                fh.flush()
                os.fsync(fh.fileno())
            # by path, not by handle: a cloud client may have put another
            # version in its place meanwhile
            if not has_line(path, line):
                return "written, but the line is not in the log: record it again"
    except OSError as e:
        return f"cannot write the log: {e}"
    return None


def line_id(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def forward(cfg, text):
    """Have the sync host append the line. Returns (its answer, None) or
    (None, why). A lost connection is tried once more; the host does not
    write the same line twice."""
    cmd = shlex.split(cfg["filing_command"]) + ["record", "--forwarded"]
    why = ""
    for _ in range(2):
        try:
            p = subprocess.run(cmd, input=text + "\n", capture_output=True,
                               text=True, timeout=FORWARD_TIMEOUT)
        except subprocess.TimeoutExpired:
            why = f"no answer in {FORWARD_TIMEOUT} s"
            continue
        except OSError as e:
            return None, str(e)
        try:
            ans = json.loads(p.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            ans = None
        if isinstance(ans, dict) and ans.get("recorded") is False:
            return None, "; ".join(map(str, ans.get("errors") or ["refused"]))
        if p.returncode == 0 and isinstance(ans, dict) \
                and ans.get("recorded") is True and ans.get("line") == line_id(text):
            return ans, None
        why = (p.stderr or p.stdout).strip()[-300:] or f"exit {p.returncode}"
        if p.returncode != 255:                   # 255: ssh itself failed
            break
    return None, why


def not_recorded(errs):
    print(json.dumps({"recorded": False, "errors": errs}, ensure_ascii=False))
    return 1


def cmd_record_forwarded(cfg):
    """The sync host's end of forward(): one finished line on stdin."""
    if not cfg["is_sync_host"]:
        return not_recorded([f"this machine is not the sync host ({cfg['sync_host']})"])
    text = sys.stdin.read().strip()
    try:
        rec = json.loads(text)
        if not isinstance(rec, dict) or "\n" in text or not rec.get("ts"):
            raise ValueError("not one finished log line")
    except ValueError as e:
        return not_recorded([f"bad line: {e}"])
    errs = validate(rec, cfg, here=False)
    err = None if errs else append_line(cfg, text, once=True)
    if errs or err:
        return not_recorded(errs or [err])
    print(json.dumps({"recorded": True, "file": tilde(cfg["filings"]),
                      "line": line_id(text)}, ensure_ascii=False))
    return 0


def cmd_record(cfg, args):
    if "--forwarded" in args:
        return cmd_record_forwarded(cfg)
    if "--json" not in args or args.index("--json") + 1 >= len(args):
        print("usage: filing.py record --json '{...}'", file=sys.stderr)
        return 2
    try:
        rec = json.loads(args[args.index("--json") + 1])
    except ValueError as e:
        return not_recorded([f"bad json: {e}"])
    rec.setdefault("date", datetime.date.today().isoformat())
    errs = validate(rec, cfg)
    if errs:
        return not_recorded(errs)
    rec = {"schema_version": SCHEMA_VERSION,
           "ts": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), **rec}
    if cfg["is_sync_host"]:
        err = append_line(cfg, json.dumps(rec, ensure_ascii=False))
        if err:
            return not_recorded([err])
        print(json.dumps({"recorded": True, "file": tilde(cfg["filings"])}, ensure_ascii=False))
        return 0
    if rec["kind"] in KEPT:
        rec["dest"] = tilde(rec["dest"])          # the home folder may differ there
    ans, err = forward(cfg, json.dumps(rec, ensure_ascii=False))
    if err:
        return not_recorded([f"the sync host ({cfg['sync_host']}) did not record it: {err}",
                             "nothing was written on this machine; record it again when "
                             "the sync host answers"])
    print(json.dumps({"recorded": True, "file": ans.get("file"), "host": cfg["sync_host"]},
                     ensure_ascii=False))
    return 0


def cmd_log(cfg, args):
    days = int(args[args.index("--days") + 1]) if "--days" in args else 30
    since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    rows = [r for r in read_filings(cfg["filings"]) if r.get("date", "") >= since]
    print("| date | source | kind | dest | project | ledger id | note |")
    print("|---|---|---|---|---|---|---|")
    for r in sorted(rows, key=lambda r: r.get("ts", ""), reverse=True):
        print(f"| {r.get('date','')} | {r.get('source','')} | {r.get('kind','')} | {tilde(r.get('dest',''))} "
              f"| {r.get('project','')} | {r.get('ledger_id','')} | {r.get('note','')} |")
    return 0


def cmd_config(cfg, _args):
    out = {k: (sorted(v) if isinstance(v, set) else tilde(v) if isinstance(v, str) else v)
           for k, v in cfg.items()}
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    cmds = {"config": cmd_config, "index": cmd_index, "lookup": cmd_lookup,
            "check": cmd_check, "record": cmd_record, "log": cmd_log}
    if argv[0] not in cmds:
        print(__doc__)
        return 2
    return cmds[argv[0]](load_config(), argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
