#!/usr/bin/env python3
"""ek_outbox: ledger writes from machines that cannot reach the sync host.

Every machine may write; only the sync host (the pusher) changes ledgers and
talks to Apple. A machine that is not the sync host and has `outbox` set in
orbit.yaml does not touch the ledger: ek_put validates the write and drops it
as one request file into the outbox, a folder inside the cloud-synced root.
The sync host drains the outbox (`ek_put.py drain`): it applies each request
in time order through the same code a direct write uses, runs one push, and
files a receipt.

    <outbox>/pending/<stamp>_<host>_<rand>.json   written by any machine
    <outbox>/done/<same name>                     request + verdicts, ok
    <outbox>/failed/<same name>                   request + reason
    <outbox>/status.json                          pusher heartbeat

One request is one file that only its writer creates and only the pusher
moves, so no two machines ever write the same file: the cloud has nothing to
merge. A ledger is written by the pusher alone, as before.

This module holds the file handling only; applying a request lives in ek_put.
"""

import datetime
import json
import os
import secrets
import socket
import stat
import subprocess

VERSION = 1
OPS = ("put", "append", "set", "init", "sync")


def now():
    return datetime.datetime.now().astimezone()


def host():
    return socket.gethostname().split(".")[0]


class Outbox:
    def __init__(self, path, stale_minutes=60):
        self.path = path
        self.stale = datetime.timedelta(minutes=stale_minutes)

    # -- layout --------------------------------------------------------------

    def dir(self, which):
        return os.path.join(self.path, which)

    @property
    def status_path(self):
        return os.path.join(self.path, "status.json")

    def ensure(self):
        for d in ("pending", "done", "failed"):
            os.makedirs(self.dir(d), exist_ok=True)

    # -- writer side -----------------------------------------------------------

    def enqueue(self, op, args, stdin=None):
        """Write one request atomically; return (request id, path)."""
        if op not in OPS:
            raise ValueError("op %r not in %s" % (op, OPS))
        self.ensure()
        t = now()
        rid = "%s_%s_%s" % (t.strftime("%Y%m%dT%H%M%S.%f"), host(),
                            secrets.token_hex(2))
        req = {"v": VERSION, "id": rid, "op": op, "args": list(args),
               "stdin": stdin, "by": host(),
               "queued_at": t.isoformat(timespec="seconds")}
        path = os.path.join(self.dir("pending"), rid + ".json")
        _write_json_atomic(path, req)
        return rid, path

    def backlog(self, by=None):
        """Pending requests (optionally only those written by `by`):
        (count, oldest queued_at or None)."""
        n, oldest = 0, None
        for name in self._names("pending"):
            if by and "_%s_" % by not in name:
                continue
            n += 1
            stamp = name.split("_", 1)[0]
            try:
                t = datetime.datetime.strptime(stamp, "%Y%m%dT%H%M%S.%f")
            except ValueError:
                continue
            oldest = t if oldest is None or t < oldest else oldest
        return n, oldest

    def health(self, by=None):
        """Warnings a writer should see before trusting the outbox: a pusher
        that has not run lately, or requests from this machine stuck in
        pending (the pusher is down, or this machine's cloud sync is)."""
        warn = []
        hb = self.heartbeat()
        if hb is None:
            warn.append("no pusher heartbeat yet (%s): has the sync host ever "
                        "drained this outbox?" % self.status_path)
        else:
            try:
                age = now() - datetime.datetime.fromisoformat(hb["at"])
                if age > self.stale:
                    warn.append("pusher %s last drained %s ago" % (
                        hb.get("pusher"), _human(age)))
            except (KeyError, ValueError, TypeError):
                warn.append("pusher heartbeat unreadable")
        n, oldest = self.backlog(by=by)
        if oldest is not None:
            age = datetime.datetime.now() - oldest
            if age > self.stale:
                warn.append("%d request(s) from %s still pending, oldest %s "
                            "old: the pusher is not draining, or this "
                            "machine's cloud sync is stuck" % (
                                n, by or "all machines", _human(age)))
        return warn

    def result(self, rid):
        """(state, record): state is 'done', 'failed', 'pending' or None."""
        for state in ("done", "failed", "pending"):
            p = os.path.join(self.dir(state), rid + ".json")
            if os.path.exists(p):
                try:
                    return state, _read_json(p)
                except (OSError, ValueError):
                    return state, None
        return None, None

    # -- pusher side -------------------------------------------------------------

    def pending(self):
        """Requests ready to apply, oldest first, as (path, request).
        iCloud placeholders are asked for and left for the next drain;
        unreadable or malformed files are filed as failed."""
        out = []
        d = self.dir("pending")
        try:
            names = sorted(os.listdir(d))
        except FileNotFoundError:
            return out
        for name in names:
            p = os.path.join(d, name)
            if name.startswith(".") and name.endswith(".icloud"):
                subprocess.run(["brctl", "download", p], capture_output=True)
                continue
            if name.startswith(".") or not name.endswith(".json"):
                continue
            if not stat.S_ISREG(os.lstat(p).st_mode):
                # a link could point at any file of the pusher's; never read it
                dest = os.path.join(self.dir("failed"), name + ".not-a-file")
                self.ensure()
                os.replace(p, dest)
                continue
            try:
                req = _read_json(p)
            except (OSError, ValueError) as e:
                self.finish(p, {"id": name[:-5]}, False,
                            error="unreadable request (%s)" % e)
                continue
            if not isinstance(req, dict):
                self.finish(p, {"id": name[:-5]}, False, error="malformed request")
                continue
            req["id"] = name[:-5]            # the file name is the identity
            if req.get("op") not in OPS or not isinstance(req.get("args"), list):
                self.finish(p, req, False, error="malformed request")
                continue
            out.append((p, req))
        return out

    def finish(self, path, req, ok, error=None, verdicts=None):
        """File the receipt in done/ or failed/ and take the request out of
        pending (a move, never a delete)."""
        rec = dict(req, ok=ok, finished_at=now().isoformat(timespec="seconds"),
                   pusher=host())
        if error:
            rec["error"] = error
        if verdicts is not None:
            rec["verdicts"] = verdicts
        self.ensure()
        dest = os.path.join(self.dir("done" if ok else "failed"),
                            os.path.basename(path))
        if os.path.exists(path):
            os.replace(path, dest)      # move first: nothing is ever deleted
        _write_json_atomic(dest, rec)   # then enrich it into the receipt
        return dest

    def beat(self, applied, failed):
        n, oldest = self.backlog()
        _write_json_atomic(self.status_path, {
            "pusher": host(), "at": now().isoformat(timespec="seconds"),
            "applied": applied, "failed": failed, "pending_after": n,
            "failed_total": len(self._names("failed"))})

    def heartbeat(self):
        try:
            return _read_json(self.status_path)
        except (OSError, ValueError):
            return None

    def _names(self, which):
        try:
            return sorted(n for n in os.listdir(self.dir(which))
                          if n.endswith(".json") and not n.startswith("."))
        except FileNotFoundError:
            return []


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write_json_atomic(path, obj):
    """Write to a dot-file in the same folder, then rename: a reader (or the
    cloud) never sees half a request."""
    d, base = os.path.split(path)
    tmp = os.path.join(d, ".%s.tmp-%s" % (base, secrets.token_hex(3)))
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def _human(delta):
    s = int(delta.total_seconds())
    if s < 3600:
        return "%dm" % (s // 60)
    if s < 86400:
        return "%dh%02dm" % (s // 3600, s % 3600 // 60)
    return "%dd%02dh" % (s // 86400, s % 86400 // 3600)
