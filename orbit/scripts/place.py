#!/usr/bin/env python3
"""place: the household place book (`places_vocab` in orbit.yaml).

An event's location is never typed by hand. It comes from the place book,
whose entries were resolved through Apple Maps (MapKit) and checked against
the provider's own address, or from a fresh `resolve`. Before writing an
event, look the place up; when the book has it, write `data-place="<slug>"`
and ek_put fills `data-structuredLocation` (title, address, lat, lon).

  place.py find <text> [--home <home>] [--id <id>]
      Book entries whose slug, title or alias matches the text; locations
      the ledgers already used for it ("used"); and, with --id, the latest
      entries of the same series (same id prefix, the date cut off) with
      their place and calendar. Exit 1 when nothing matched.
  place.py resolve <query>
      Apple Maps candidates (title, address, lat, lon). Read-only. Needs
      PyObjC MapKit: when this Python lacks it, re-runs itself under
      `uv run --with pyobjc-framework-MapKit`.
  place.py add <slug> <query> [--pick N] [--title T] [--alias A]...
                              [--expect "<street address the provider gives>"]
      Resolve the query, take candidate N (default 1), and append the entry
      to the book. --expect refuses a candidate whose address does not hold
      that street line (the check against the provider's own address). The
      book is the owner's: where it is read-only (a household member reads it
      through the mount), add writes nothing, prints the entry and exits 5;
      the owner adds it (see references/ek.md, "Places").
  place.py show <slug>          one entry, as data-structuredLocation JSON

Output: JSON lines. Standard library only, apart from resolve.
"""

import datetime
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orbit_config  # noqa: E402

OWNER_ONLY = 5
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
DATE_TAIL = re.compile(r"-\d{8}$")


class PlaceError(Exception):
    pass


# --------------------------------------------------------------------------
# the book
# --------------------------------------------------------------------------

def _float(v):
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def load(cfg):
    """[{slug, title, address, lat, lon, aliases, confirmed}] from
    places_vocab; [] when unset. An unreadable configured file raises."""
    if not cfg.places_vocab:
        return []
    raw = orbit_config.read_file(cfg.places_vocab) or {}
    rows = raw.get("places") if isinstance(raw, dict) else None
    out = []
    for r in rows or []:
        if not isinstance(r, dict) or not r.get("slug"):
            continue
        al = r.get("aliases") or []
        out.append({"slug": str(r["slug"]), "title": str(r.get("title") or ""),
                    "address": str(r.get("address") or ""),
                    "lat": _float(r.get("lat")), "lon": _float(r.get("lon")),
                    "aliases": [str(a) for a in ([al] if isinstance(al, str)
                                                 else al)],
                    "confirmed": str(r.get("confirmed") or "")})
    return out


def by_slug(places, slug):
    return next((p for p in places if p["slug"] == slug), None)


def structured(entry):
    """The data-structuredLocation value of a book entry."""
    out = {"title": entry["title"], "address": entry["address"]}
    if entry.get("lat") is not None and entry.get("lon") is not None:
        out["lat"], out["lon"] = entry["lat"], entry["lon"]
    return out


def location_json(entry):
    return json.dumps(structured(entry), ensure_ascii=False)


def norm(text):
    """Case, spaces and punctuation ignored; CJK kept."""
    return re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", str(text or "").casefold())


def norm_address(addr):
    a = re.sub(r",?\s*United States$", "", str(addr or "").strip())
    a = re.sub(r"\b(suite|ste|unit|#)\b", "unit", a, flags=re.I)
    return norm(a)


def _hit(text, cand):
    """'exact', 'contains' or None for one name against the query."""
    t, c = norm(text), norm(cand)
    if not t or not c:
        return None
    if t == c:
        return "exact"
    if (len(c) >= 3 and c in t) or (len(t) >= 3 and t in c):
        return "contains"
    return None


def find_places(places, text):
    """[(entry, via, how)] best first: exact before contains."""
    out = []
    for p in places:
        best = None
        for via, names in (("slug", [p["slug"]]), ("title", [p["title"]]),
                           ("alias", p["aliases"])):
            for n in names:
                how = _hit(text, n)
                if how and (best is None or (how == "exact" and best[1] != "exact")):
                    best = ("%s:%s" % (via, n), how)
        if best:
            out.append((p, best[0], best[1]))
    out.sort(key=lambda x: x[2] != "exact")
    return out


# --------------------------------------------------------------------------
# what the ledgers already say
# --------------------------------------------------------------------------

def ledger_events(cfg, root=None):
    """[(home_rel, attrs, title)] of every event in every ledger this
    machine sees, the shared homes on a member's mount included."""
    root = root or cfg.root
    import ek_shared
    import ek_sync
    paths = [p for p in ek_sync.discover() if p.endswith("calendar.html")]
    paths += [p for p in ek_shared.shared_ledgers(cfg)
              if p.endswith("calendar.html") and p not in paths]
    out = []
    for p in paths:
        try:
            text = open(p, encoding="utf-8").read()
        except OSError:
            continue
        d = os.path.dirname(os.path.dirname(p))
        rel = ek_shared.shared_rel(cfg, d) or os.path.relpath(d, root)
        parser = ek_sync.EkParser()
        parser.feed(text)
        for it in parser.items:
            out.append((rel, it["attrs"], it["title"]))
    return out


def _loc(attrs):
    try:
        v = json.loads(attrs.get("data-structuredlocation") or "null")
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def series_prefix(div_id):
    return DATE_TAIL.sub("", div_id or "")


def series(events, div_id, home=None, n=3):
    """The latest n earlier entries of the series div_id belongs to."""
    pre = series_prefix(div_id)       # a bare prefix is its own series
    rows = [(a.get("data-start") or "", rel, a, t) for rel, a, t in events
            if (a.get("id") or "") != div_id
            and series_prefix(a.get("id") or "") == pre
            and not a.get("data-deleted")
            and (home is None or rel == home)]
    rows.sort(key=lambda r: r[0], reverse=True)
    return rows[:n]


def used(events, text, home=None, n=5):
    """Distinct locations the ledgers used for events whose title or
    location names the text, latest first."""
    seen, out = set(), []
    rows = sorted(events, key=lambda e: e[1].get("data-start") or "",
                  reverse=True)
    for rel, a, title in rows:
        loc = _loc(a)
        if not loc or a.get("data-deleted") or (home and rel != home):
            continue
        if not (_hit(text, loc.get("title")) or _hit(text, title)):
            continue
        key = norm_address(loc.get("address")) or norm(loc.get("title"))
        if key in seen:
            continue
        seen.add(key)
        out.append((rel, a, title, loc))
        if len(out) >= n:
            break
    return out


# --------------------------------------------------------------------------
# Apple Maps
# --------------------------------------------------------------------------

def mapkit_search(query, limit=5):
    """Candidates from MKLocalSearch: [{title, address, lat, lon}]."""
    import threading
    import time
    import MapKit
    from Foundation import NSDate, NSRunLoop
    req = MapKit.MKLocalSearchRequest.alloc().init()
    req.setNaturalLanguageQuery_(query)
    search = MapKit.MKLocalSearch.alloc().initWithRequest_(req)
    done, box = threading.Event(), {}

    def cb(resp, err):                  # must return None (PyObjC block rule)
        box["resp"], box["err"] = resp, err
        done.set()

    search.startWithCompletionHandler_(cb)
    end = time.time() + 20
    while not done.is_set() and time.time() < end:
        NSRunLoop.currentRunLoop().runMode_beforeDate_(
            "kCFRunLoopDefaultMode", NSDate.dateWithTimeIntervalSinceNow_(0.1))
    resp = box.get("resp")
    if resp is None:
        raise PlaceError("MapKit: %s" % (box.get("err") or "timeout"))
    out = []
    for mi in resp.mapItems():
        pm = mi.placemark()
        c = pm.coordinate()
        out.append({"title": str(mi.name()),
                    "address": re.sub(r"\s+", " ", str(pm.title() or "")).strip(),
                    "lat": round(c.latitude, 6), "lon": round(c.longitude, 6)})
    return out[:limit]


def _has_mapkit():
    try:
        import importlib.util
        return bool(importlib.util.find_spec("MapKit"))
    except (ImportError, ValueError):
        return False


def _uv():
    for c in (shutil.which("uv"), os.path.expanduser("~/.local/bin/uv"),
              "/opt/homebrew/bin/uv"):
        if c and os.path.exists(c):
            return c
    return None


def resolve(query):
    """Candidates, in this process when MapKit imports, else in a child
    `uv run --with pyobjc-framework-MapKit`."""
    if _has_mapkit():
        return mapkit_search(query)
    uv = _uv()
    if not uv or os.environ.get("ORBIT_PLACE_CHILD"):
        raise PlaceError("resolve needs PyObjC MapKit (pip install "
                         "pyobjc-framework-MapKit) or uv on PATH")
    r = subprocess.run([uv, "run", "--quiet", "--no-project", "--with",
                        "pyobjc-framework-MapKit", "python",
                        os.path.abspath(__file__), "resolve", query],
                       capture_output=True, text=True, timeout=300,
                       env=dict(os.environ, ORBIT_PLACE_CHILD="1"))
    for line in r.stdout.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("resolve") == "ok":
            return rec["candidates"]
        if rec.get("ok") is False:
            raise PlaceError(rec.get("err") or "resolve failed")
    raise PlaceError("resolve failed: %s" % (r.stderr.strip()[-500:] or r.returncode))


# --------------------------------------------------------------------------
# adding
# --------------------------------------------------------------------------

def _q(s):
    return json.dumps(str(s), ensure_ascii=False)


def entry_yaml(e):
    lines = ["- slug: %s" % e["slug"],
             "  title: %s" % _q(e["title"]),
             "  address: %s" % _q(e["address"])]
    if e.get("lat") is not None and e.get("lon") is not None:
        lines += ["  lat: %s" % e["lat"], "  lon: %s" % e["lon"]]
    lines += ["  aliases: [%s]" % ", ".join(_q(a) for a in e.get("aliases") or []),
              "  confirmed: %s" % _q(e["confirmed"])]
    if e.get("source"):
        lines.append("  source: %s" % _q(e["source"]))
    return "\n".join(lines) + "\n"


def writable(cfg):
    """True when this machine may write the book: it is set, not on the
    household mount, and the file (or its folder) is writable."""
    p = cfg.places_vocab
    if not p:
        return False
    if cfg.shared_mount:
        rp, top = os.path.realpath(p), os.path.realpath(cfg.shared_mount)
        if rp.startswith(top + os.sep):
            return False
    return os.access(p if os.path.exists(p) else os.path.dirname(p), os.W_OK)


def street_matches(address, expect):
    """True when the expected street line (number and street name, a unit
    or suite too if given) appears in the address."""
    a = norm_address(address)
    first = norm_address(expect.split(",")[0])
    if not first or first not in a:
        return False
    rest = [norm_address(x) for x in expect.split(",")[1:]]
    return all(x in a for x in rest if x and any(ch.isdigit() for ch in x))


def make_entry(places, slug, cand, query, title=None, aliases=(), today=None):
    if not SLUG_RE.match(slug):
        raise PlaceError("slug %r: lower case letters, digits and - only" % slug)
    if by_slug(places, slug):
        raise PlaceError("slug %r is already in the book" % slug)
    if not cand.get("address"):
        raise PlaceError("the candidate has no address; not a place to keep")
    dup = [p for p in places
           if norm_address(p["address"]) == norm_address(cand["address"])]
    if dup and norm(dup[0]["title"]) == norm(title or cand["title"]):
        raise PlaceError("already in the book as %r" % dup[0]["slug"])
    return {"slug": slug, "title": title or cand["title"],
            "address": cand["address"], "lat": cand.get("lat"),
            "lon": cand.get("lon"), "aliases": list(aliases),
            "confirmed": today or datetime.date.today().isoformat(),
            "source": "MapKit: %s" % query}


def append_entry(cfg, entry):
    """Append to the book in place: the file keeps its ACL (a shared file
    replaced by a new one loses it) and its comments."""
    p = cfg.places_vocab
    new = not os.path.exists(p)
    with open(p, "a", encoding="utf-8") as f:
        if new:
            f.write("places:\n")
        f.write(entry_yaml(entry))
    back = by_slug(load(cfg), entry["slug"])
    if not back or back["address"] != entry["address"]:
        raise PlaceError("written, but %s does not read back the entry: "
                         "check the file by hand" % p)
    return back


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def emit(obj):
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def _opts(args, multi=("--alias",)):
    pos, opt = [], {}
    i = 0
    while i < len(args):
        a = args[i]
        if a.startswith("--") and i + 1 < len(args):
            if a in multi:
                opt.setdefault(a, []).append(args[i + 1])
            else:
                opt[a] = args[i + 1]
            i += 2
        else:
            pos.append(a)
            i += 1
    return pos, opt


def cmd_find(cfg, text, home=None, div_id=None):
    n = 0
    for p, via, how in find_places(load(cfg), text):
        emit({"match": "place", "slug": p["slug"], "title": p["title"],
              "address": p["address"], "via": via, "how": how,
              "use": 'data-place="%s"' % p["slug"]})
        n += 1
    events = ledger_events(cfg)
    if div_id:
        for start, rel, a, t in series(events, div_id, home):
            emit({"match": "series", "id": a.get("id"), "home": rel,
                  "start": start, "title": t,
                  "calendar": a.get("data-calendar"),
                  "place": a.get("data-place"), "location": _loc(a)})
            n += 1
    for rel, a, t, loc in used(events, text, home):
        emit({"match": "used", "id": a.get("id"), "home": rel,
              "start": a.get("data-start"), "title": t,
              "place": a.get("data-place"), "location": loc})
        n += 1
    if not n:
        emit({"match": None, "note": "nothing in the book or the ledgers; "
              "resolve it (place.py resolve) and confirm with the user"})
    return 0 if n else 1


def main(argv=None, cfg=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cfg = cfg or orbit_config.load()
    cmd, (pos, opt) = argv[0], _opts(argv[1:])
    try:
        if cmd == "find" and pos:
            return cmd_find(cfg, " ".join(pos), opt.get("--home"),
                            opt.get("--id"))
        if cmd == "show" and len(pos) == 1:
            p = by_slug(load(cfg), pos[0])
            if not p:
                raise PlaceError("no place %r in the book" % pos[0])
            emit(dict(p, location=structured(p)))
            return 0
        if cmd == "resolve" and pos:
            q = " ".join(pos)
            emit({"resolve": "ok", "query": q, "candidates": resolve(q)})
            return 0
        if cmd == "add" and len(pos) >= 2:
            slug, query = pos[0], " ".join(pos[1:])
            cands = resolve(query)
            pick = int(opt.get("--pick", 1))
            if not 1 <= pick <= len(cands):
                raise PlaceError("no candidate %d (%d found): %s" % (
                    pick, len(cands), cands))
            cand = cands[pick - 1]
            if opt.get("--expect") and not street_matches(
                    cand["address"], opt["--expect"]):
                raise PlaceError("candidate %d is at %r, not at the "
                                 "provider's %r: NOT added" % (
                                     pick, cand["address"], opt["--expect"]))
            places = load(cfg)
            entry = make_entry(places, slug, cand, query, opt.get("--title"),
                               opt.get("--alias", []))
            if not writable(cfg):
                emit({"add": "owner-only", "ok": None, "entry": entry,
                      "yaml": entry_yaml(entry),
                      "note": "the place book is the owner's and read-only "
                              "here: nothing written. Use the location inline "
                              "for now (data-structuredLocation) and ask the "
                              "owner to add this entry"})
                return OWNER_ONLY
            emit({"add": "ok", "ok": True, "entry": append_entry(cfg, entry),
                  "file": cfg.places_vocab})
            return 0
    except PlaceError as e:
        emit({cmd: "error", "ok": False, "err": str(e)})
        return 1
    except (OSError, ValueError) as e:
        emit({cmd: "error", "ok": False, "err": "%s: %s" % (type(e).__name__, e)})
        return 1
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
