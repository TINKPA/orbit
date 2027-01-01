"""host_log.py: append-only JSONL logs that only the sync host writes.

Two machines appending to one cloud-synced file lose lines, because the cloud
keeps one whole version. So on the sync host a line is appended under a lock
and read back; any other machine sends its finished line there, on stdin of
`<command> record --forwarded`. Used by filing.py and subscriptions.py.

A finished line is one JSON object with `ts`, the moment it was made. `ts`
tells a line sent twice from the same content recorded again later.

Standard library only.
"""
import datetime
import fcntl
import hashlib
import json
import os
import shlex
import subprocess
import sys

FORWARD_TIMEOUT = 90              # seconds for one try at the sync host


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def tilde(p):
    home = os.path.expanduser("~")
    return ("~" + p[len(home):]) if p and p.startswith(home + os.sep) else p


def line_id(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def has_line(path, line):
    if not os.path.exists(path):
        return False
    with open(path, "rb") as fh:
        return any(row.rstrip(b"\n") == line for row in fh)


class HostLog:
    """path: the log. lock: a file in this machine's state folder (never in
    the cloud). command: how another machine runs the script on the host."""

    def __init__(self, path, lock, command, sync_host, is_sync_host):
        self.path, self.lock, self.command = path, lock, command
        self.sync_host, self.is_sync_host = sync_host, is_sync_host

    def append(self, text, once=False):
        """Append one line under the lock, then read the file again. Returns
        None, or why the line is not in the log. once=True (a forwarded line,
        which may be sent twice): a line that is there already is not written
        again."""
        line = text.encode("utf-8")
        try:
            for p in (self.path, self.lock):
                os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(self.lock, "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if once and has_line(self.path, line):
                    return None
                with open(self.path, "a+b") as fh:
                    torn = b""
                    if fh.seek(0, os.SEEK_END):
                        fh.seek(-1, os.SEEK_END)
                        torn = b"" if fh.read(1) == b"\n" else b"\n"
                    fh.write(torn + line + b"\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                # by path, not by handle: a cloud client may have put another
                # version in its place meanwhile
                if not has_line(self.path, line):
                    return "written, but the line is not in the log: record it again"
        except OSError as e:
            return f"cannot write the log: {e}"
        return None

    def forward(self, text):
        """Have the sync host append the line. Returns (its answer, None) or
        (None, why). A lost connection is tried once more; the host does not
        write the same line twice."""
        why = ""
        for _ in range(2):
            try:
                cmd = shlex.split(self.command) + ["record", "--forwarded"]
                p = subprocess.run(cmd, input=text + "\n", capture_output=True,
                                   text=True, timeout=FORWARD_TIMEOUT)
            except subprocess.TimeoutExpired:
                why = f"no answer in {FORWARD_TIMEOUT} s"
                continue
            except (OSError, ValueError) as e:    # ValueError: unbalanced quotes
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
            if p.returncode != 255:               # 255: ssh itself failed
                break
        return None, why

    def write(self, text):
        """Record one finished line from whichever machine this is. Returns
        (facts, []) with the log's `file` (and `host` when it was sent there),
        or (None, errors)."""
        if self.is_sync_host:
            err = self.append(text)
            return (None, [err]) if err else ({"file": tilde(self.path)}, [])
        ans, err = self.forward(text)
        if err:
            return None, [f"the sync host ({self.sync_host}) did not record it: {err}",
                          "nothing was written on this machine; record it again when "
                          "the sync host answers"]
        return {"file": ans.get("file"), "host": self.sync_host}, []

    def receive(self, validate):
        """The sync host's end of forward(): one finished line on stdin, the
        answer on stdout. validate(rec) gives the reasons to refuse it.
        Returns the exit code."""
        text, errs = self._receive(validate)
        if errs:
            print(json.dumps({"recorded": False, "errors": errs}, ensure_ascii=False))
            return 1
        print(json.dumps({"recorded": True, "file": tilde(self.path),
                          "line": line_id(text)}, ensure_ascii=False))
        return 0

    def _receive(self, validate):
        if not self.is_sync_host:
            return "", [f"this machine is not the sync host ({self.sync_host})"]
        text = sys.stdin.read().strip()
        try:
            rec = json.loads(text)
            if not isinstance(rec, dict) or "\n" in text or not rec.get("ts"):
                raise ValueError("not one finished log line")
        except ValueError as e:
            return text, [f"bad line: {e}"]
        errs = validate(rec)
        if not errs:
            err = self.append(text, once=True)
            errs = [err] if err else []
        return text, errs
