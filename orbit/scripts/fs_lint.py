# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml"]
# ///
"""fs_lint.py: health check of the five domains — links, cloud duplicates, Vault names.

    uv run scripts/fs_lint.py              # read-only; prints one JSON report
    uv run scripts/fs_lint.py --fix-safe   # also repairs the three no-judgement classes

Reports:
  broken_links    symlinks whose target is gone
  absolute_links  working symlinks with an absolute target inside root
  dup_identical   cloud conflict copies "<stem> N<.ext>" byte-identical to their twin
  dup_links       duplicate symlinks "<stem> N<.ext>" next to a working twin
  dup_differing   conflict copies that differ from their twin (judgement needed)
  vault_names     Vault files whose name is not VNS and not an allowed exception

--fix-safe touches only these, and nothing else:
  absolute link  -> the same target, relative (checked to resolve to the same file)
  dup_identical  -> Trash
  dup_links      -> Trash
Trash is ~/.Trash/fs_lint/<date>/; nothing is ever deleted.

The rules it checks are references/vault.md (VNS, allowed exceptions) and
references/units.md (links between units are relative). What is particular to
one owner comes from the `lint:` section of the vocabulary (`vocab` in
orbit.yaml), never from this file:

  lint:
    protected: [<root-relative dir>, ...]   # never walked, never touched
    known_ok:  [<root-relative path>, ...]  # checked by hand: not a conflict copy
    vault_exempt: [<vault-relative glob>, ...]  # extra naming exceptions

Exit codes: 0 report printed (whatever it holds), 2 config error.
"""
import datetime
import fnmatch
import hashlib
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orbit_config  # noqa: E402

DOMAINS = ["00_Vault", "10_Projects", "20_Areas", "30_Resources", "99_Archives"]
SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".pytest_cache"}
DUP = re.compile(r"^(.*) (\d+)(\.[^./ ]+)?$")
VNS = re.compile(r"^\d{4}(-\d{2}){0,2}_[A-Z][A-Za-z]+_")
TAXYEAR = re.compile(r"^\d{4}_TaxForm_")
# A folder's own notes and indexes describe the files beside them; they are not documents.
SIDECAR = re.compile(r"^(SHA256SUMS\.txt|MANIFEST\.tsv|_.*\.md|CLAUDE\.md|README\.md|index\.html)$")
PACKAGES = (".numbers", ".pages", ".key", ".app", ".bundle")


def load_lint(cfg):
    try:
        v = orbit_config.read_file(cfg.vocab) if cfg.vocab and os.path.exists(cfg.vocab) else {}
    except Exception as e:  # noqa: BLE001
        print(f"fs_lint: cannot read vocabulary {cfg.vocab}: {e}", file=sys.stderr)
        sys.exit(2)
    lint = (v or {}).get("lint") or {}
    return ([p.rstrip("/") for p in lint.get("protected") or []],
            set(lint.get("known_ok") or []),
            list(lint.get("vault_exempt") or []))


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def vault_exempt(vrel, globs):
    """vrel: path relative to the Vault, e.g. 01_Identity/Doe_Jane/x.pdf."""
    parts = vrel.split("/")
    name = parts[-1]
    if name.startswith(".") or SIDECAR.match(name) or TAXYEAR.match(name):
        return True
    if any(p.endswith(PACKAGES) for p in parts[:-1]):
        return True
    if len(parts) >= 3 and "photos" in parts[-2].lower():
        return True  # a photo set in its own subfolder keeps the camera's names
    if len(parts) >= 3 and VNS.match(parts[-2]):
        return True  # files inside a VNS-named bundle folder (a letter, an evidence set)
    return any(fnmatch.fnmatch(vrel, g) for g in globs)


def main():
    fix = "--fix-safe" in sys.argv
    cfg = orbit_config.load()
    root = os.path.realpath(cfg.root)
    vault = os.path.relpath(os.path.realpath(cfg.vault), root)
    protected, known_ok, globs = load_lint(cfg)
    trash = os.path.expanduser(f"~/.Trash/fs_lint/{datetime.date.today()}")
    rep = {k: [] for k in ("broken_links", "absolute_links", "dup_identical",
                            "dup_links", "dup_differing", "vault_names")}
    fixed = []

    def to_trash(p, what):
        os.makedirs(trash, exist_ok=True)
        shutil.move(p, os.path.join(trash, p.replace("/", "__")))
        fixed.append(f"{what}: {p}")

    os.chdir(root)
    for r in [d for d in DOMAINS if os.path.isdir(d)] + ([vault] if vault not in DOMAINS and os.path.isdir(vault) else []):
        for dp, dn, fn in os.walk(r):
            if any(dp == p or dp.startswith(p + "/") for p in protected):
                dn[:] = []
                continue
            linked_dirs = [d for d in dn if os.path.islink(os.path.join(dp, d))]
            dn[:] = [d for d in dn if not d.startswith(".") and d not in SKIP_DIRS
                     and d not in linked_dirs]
            for n in fn + linked_dirs:
                p = os.path.join(dp, n)
                if os.path.islink(p):
                    t = os.readlink(p)
                    if not os.path.exists(p):
                        rep["broken_links"].append(f"{p} -> {t}")
                    elif os.path.isabs(t) and os.path.realpath(t).startswith(root + "/"):
                        rep["absolute_links"].append(p)
                        if fix:
                            nt = os.path.relpath(os.path.realpath(p), os.path.realpath(dp))
                            tmp = p + ".fslint-tmp"
                            os.symlink(nt, tmp)
                            if os.path.realpath(tmp) == os.path.realpath(p):
                                to_trash(p, "relative")
                                os.rename(tmp, p)
                            else:
                                os.unlink(tmp)
                m = DUP.match(n)
                if m and p not in known_ok:
                    tw = os.path.join(dp, m.group(1) + (m.group(3) or ""))
                    if os.path.lexists(tw):
                        if os.path.islink(p):
                            if os.path.islink(tw) and os.path.exists(tw):
                                rep["dup_links"].append(p)
                                if fix:
                                    to_trash(p, "dup link")
                        elif os.path.isfile(p) and os.path.isfile(tw) and not os.path.islink(tw):
                            if os.path.getsize(p) == os.path.getsize(tw) and sha(p) == sha(tw):
                                rep["dup_identical"].append(p)
                                if fix:
                                    to_trash(p, "dup file")
                            else:
                                rep["dup_differing"].append(p)
                        elif os.path.isdir(p):
                            rep["dup_differing"].append(p + "/")
                if (r == vault and os.path.isfile(p) and not os.path.islink(p)):
                    vrel = os.path.relpath(p, vault)
                    if vrel.count("/") >= 1 and not VNS.match(n) and not vault_exempt(vrel, globs):
                        rep["vault_names"].append(p)
    print(json.dumps({"date": str(datetime.date.today()),
                      "counts": {k: len(v) for k, v in rep.items()},
                      "fixed": fixed, "report": rep}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
