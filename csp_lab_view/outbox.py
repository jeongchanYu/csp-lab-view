"""Durable per-destination FIFO. Never hold a writer transaction during HTTP."""
import hashlib
import json
import os
import sqlite3
import ssl
import sys
import threading
import time
from contextlib import closing
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError

RETRY_SECONDS = 30
_boxes = {}
_guard = threading.Lock()


def _report(message):
    try:
        print("[CSP Lab View] " + message, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass  # Logging to a disconnected terminal must not stop delivery.


def shared(transport):
    key = (os.getpid(), transport.destination, transport.timeout, transport._password)
    with _guard:
        if key not in _boxes:
            _boxes[key] = Outbox(transport)
        return _boxes[key]


def shutdown():
    # A short shared grace period for normal exits, even when many runs are open.
    end = time.monotonic() + 2
    for key, box in list(_boxes.items()):
        if key[0] == os.getpid() and box.path.exists():
            box.flush(max(0, end - time.monotonic()))


class Outbox:
    def __init__(self, transport):
        self.transport = transport
        root = Path(os.getenv("CSP_LAB_VIEW_QUEUE_DIR") or Path.home() / ".csp_lab_view" / "outbox")
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = root.resolve() / (hashlib.sha256(transport.destination.encode()).hexdigest() + ".db")
        self.path.touch(mode=0o600, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS pending (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, stamp INTEGER, body BLOB);
                CREATE INDEX IF NOT EXISTS pending_source ON pending(source);
                CREATE TABLE IF NOT EXISTS rejected (source TEXT PRIMARY KEY, status INTEGER);
            """)
        self.wake = threading.Event()
        self.thread = None
        self.lock = threading.Lock()
        self.offline = False
        self.auth_failed = False

    def put(self, source, body):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO pending(source,stamp,body) VALUES(?,?,?)",
                       (source, time.time_ns(), body))
        self.start()

    def start(self):
        with self.lock:
            if self.auth_failed:
                return
            self.wake.set()
            if not self.thread or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._work, daemon=True,
                                               name="csp-lab-view-upload")
                self.thread.start()

    def pending(self, source=None, *, available=False):
        with closing(sqlite3.connect(self.path)) as db:
            sql = "SELECT 1 FROM pending WHERE 1"
            if available:
                sql += " AND source NOT IN (SELECT source FROM rejected)"
            if source is not None:
                sql += " AND source=?"
            return db.execute(sql + " LIMIT 1", () if source is None else (source,)).fetchone() is not None

    def flush(self, timeout, source=None):
        end = time.monotonic() + timeout
        while self.pending(source, available=True):
            if self.auth_failed or time.monotonic() >= end:
                return False
            time.sleep(min(.05, max(0, end - time.monotonic())))
        return not self.pending(source)

    def drain(self):
        # A separate SQLite file acts as a process lock released on exit/crash.
        with closing(sqlite3.connect(str(self.path) + ".lock", timeout=0)) as gate:
            try:
                gate.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as error:
                if "locked" in str(error):
                    return "busy"
                raise
            with closing(sqlite3.connect(self.path)) as db:
                while True:
                    row = db.execute("""SELECT id,source,stamp,body FROM pending
                        WHERE source NOT IN (SELECT source FROM rejected)
                        ORDER BY id LIMIT 1""").fetchone()
                    if not row:
                        return "blocked" if self.pending() else "empty"
                    seq, source, stamp, body = row
                    payload = json.loads(body)
                    payload["delivery"] = dict(seq=seq, stamp=stamp,
                        delay=max(0, (time.time_ns()-stamp)//1_000_000))
                    try:
                        saved = self.transport.deliver(json.dumps(
                            payload, ensure_ascii=False, allow_nan=False).encode())
                        if saved != 1:
                            raise ValueError("Unexpected acknowledgement")
                    except HTTPError as error:
                        error.close()
                        if error.code in (401, 403):
                            _report(f"HTTP {error.code}: check credentials, then run python -m csp_lab_view.sync")
                            return "auth"
                        if error.code in (400, 409, 413, 422):
                            with db:
                                db.execute("INSERT OR REPLACE INTO rejected VALUES(?,?)", (source, error.code))
                            _report(f"HTTP {error.code}: {payload['run']!r} retained locally; upload paused for this run.")
                            continue
                        raise
                    with db:
                        db.execute("DELETE FROM pending WHERE id=?", (seq,))
                    if self.offline:
                        _report("Reconnected. Resuming queued uploads.")
                        self.offline = False

    def attempt(self):
        try:
            return self.drain()
        except (OSError, HTTPException, ValueError, KeyError, TypeError, sqlite3.Error) as error:
            if not self.offline:
                reason = getattr(error, "reason", error)
                if isinstance(reason, ssl.SSLCertVerificationError):
                    _report(f"HTTPS verification failed: {reason.verify_message}. Check server address and CA.")
                _report(f"Upload unavailable ({type(error).__name__}). Saved locally in {self.path}. "
                        f"Retrying in {RETRY_SECONDS}s while running.")
                self.offline = True
            return "offline"

    def _work(self):
        while True:
            self.wake.clear()
            state = self.attempt()
            if state == "auth":
                self.auth_failed = True
                return
            if state in ("offline", "busy"):
                time.sleep(RETRY_SECONDS if state == "offline" else .5)
            else:
                self.wake.wait()
