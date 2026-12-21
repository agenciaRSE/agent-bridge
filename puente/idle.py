"""One background Claude hook per idle conversation, including its other projects."""
from contextlib import contextmanager, closing, suppress
import os
import secrets
import sqlite3
import time

from .mail import RETENTION, identity_key, number


# Finish before the host's own timeout. A new Stop renews the wait.
MAX_WAIT = 7 * 86400
HEARTBEAT = 300


@contextmanager
def parent_wait():
    """Wait for the host to exit, including abrupt termination without SessionEnd."""
    parent = os.getppid()
    if os.name != "nt":
        def ended(seconds):
            time.sleep(seconds)
            return os.getppid() != parent
        yield ended
        return

    import ctypes
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    kernel.WaitForSingleObject.restype = w.DWORD
    kernel.CloseHandle.argtypes = [w.HANDLE]
    process = kernel.OpenProcess(0x00100000, False, parent)  # SYNCHRONIZE only
    if not process:
        raise OSError("Parent process unavailable")
    try:
        yield lambda seconds: kernel.WaitForSingleObject(process, int(seconds * 1000)) != 258
    finally:
        kernel.CloseHandle(process)


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='claude_idle'").fetchone()


def _waiters_installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_waiters'").fetchone()


def listeners(db, project, now):
    found = set()
    if _installed(db):
        found.update(r[0] for r in db.execute("""SELECT s.id FROM sessions s JOIN claude_idle w
                ON w.identity=s.identity WHERE s.client='claude' AND s.project=? AND s.closed=0
                AND w.expires>?""", (project,now)))
    if _waiters_installed(db):
        found.update(r[0] for r in db.execute("""SELECT s.id FROM sessions s JOIN session_waiters w
                ON w.session_id=s.id WHERE s.project=? AND s.closed=0
                AND w.expires>?""", (project,now)))
    return found


def cancel(mail, native):
    """A new prompt or SessionEnd supersedes the last Stop, whatever its cwd."""
    if not mail.path.exists():
        return
    with closing(mail._open()) as db:
        if _installed(db):
            db.execute("DELETE FROM claude_idle WHERE identity=?", (identity_key(native),))


def _pending(db, identity, now):
    # Never select a body, a handle, a project path or even a display name.
    return db.execute("""SELECT s.id, count(*) AS n, max(d.message) AS newest
        FROM sessions s JOIN deliveries d ON s.id=d.recipient JOIN messages m ON m.id=d.message
        WHERE s.client='claude' AND s.identity=? AND s.closed=0 AND d.confirmed IS NULL
          AND d.message>s.notified AND m.created>? AND m.target!='*'
        GROUP BY s.id ORDER BY s.id""", (identity, now-RETENTION)).fetchall()


def _check(db, identity, lease, now, refresh):
    """Return None to keep waiting, an empty list to exit, or one batch to announce."""
    def owns_wait():
        return db.execute("SELECT 1 FROM claude_idle WHERE identity=? AND lease=?",
                          (identity, lease)).fetchone()
    if not owns_wait():
        return []
    if not refresh and not _pending(db, identity, now):
        return None
    # Serialize with PostToolUse, ack and other waiters. Never hold a lock while idle.
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not owns_wait():
            return []
        if refresh:
            db.execute("UPDATE claude_idle SET expires=? WHERE identity=?", (now+2*HEARTBEAT,identity))
            db.execute("UPDATE sessions SET seen=? WHERE client='claude' AND identity=? AND closed=0",
                       (now,identity))
        batch = _pending(db, identity, now)
        if not batch:
            return None
        db.executemany("UPDATE sessions SET notified=? WHERE id=?",
                       [(r["newest"],r["id"]) for r in batch])
        return [(r["id"],r["n"]) for r in batch]


def wait_for_mail(mail, native, *, timeout=MAX_WAIT):
    """Observe committed changes without polling message bodies or starting any client."""
    identity, lease = identity_key(native), secrets.token_hex(16)
    with mail._transaction() as (db, now):
        # Additive so existing MCP processes and v1 databases keep working.
        db.execute("""CREATE TABLE IF NOT EXISTS claude_idle(
                   identity TEXT PRIMARY KEY, lease TEXT NOT NULL, expires INTEGER NOT NULL)""")
        # A long system sleep must not evict other live waiters when the PC resumes.
        db.execute("DELETE FROM claude_idle WHERE expires<=?", (now-MAX_WAIT,))
        db.execute("INSERT OR REPLACE INTO claude_idle VALUES(?,?,?)",
                   (identity,lease,now+2*HEARTBEAT))
    with parent_wait() as ended, closing(mail._open()) as db:
        end, next_refresh, version = time.monotonic()+timeout, 0, None
        try:
            while time.monotonic() < end:
                try:
                    changed = db.execute("PRAGMA data_version").fetchone()[0]
                    refresh = time.monotonic() >= next_refresh
                    if refresh or changed != version:
                        result = _check(db, identity, lease, int(mail.clock()), refresh)
                        if result is not None:
                            return result
                        version = changed
                        if refresh:
                            next_refresh = time.monotonic() + HEARTBEAT
                except sqlite3.OperationalError as ex:
                    if ex.sqlite_errorcode not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        raise
                if ended(min(1, max(0, end-time.monotonic()))):
                    break
        finally:
            with suppress(sqlite3.Error):
                db.execute("DELETE FROM claude_idle WHERE identity=? AND lease=?", (identity,lease))
    return []


def _pending_session(db, uid, now):
    return db.execute("""SELECT count(*) AS n, coalesce(max(d.message),0) AS newest
        FROM sessions s JOIN deliveries d ON s.id=d.recipient JOIN messages m ON m.id=d.message
        WHERE s.id=? AND s.closed=0 AND d.confirmed IS NULL
          AND d.message>s.notified AND m.created>?""", (uid, now-RETENTION)).fetchone()


def _check_session(db, uid, lease, now, refresh):
    def owns():
        return db.execute("""SELECT 1 FROM session_waiters w JOIN sessions s ON s.id=w.session_id
            WHERE w.session_id=? AND w.lease=? AND s.closed=0""", (uid, lease)).fetchone()
    if not owns():
        return (0, 0)
    row = _pending_session(db, uid, now)
    if not refresh and (not row or not row["n"]):
        return None
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not owns():
            return (0, 0)
        if refresh:
            db.execute("UPDATE session_waiters SET expires=? WHERE session_id=?", (now+2*HEARTBEAT, uid))
            db.execute("UPDATE sessions SET seen=? WHERE id=? AND closed=0", (now, uid))
        row = _pending_session(db, uid, now)
        if not row or not row["n"]:
            return None
        db.execute("UPDATE sessions SET notified=? WHERE id=?", (row["newest"], uid))
        return (row["n"], row["newest"])


def wait_for_handle(mail, handle, *, timeout=MAX_WAIT):
    """Wait until one new unnotified message arrives for a session handle, then exit."""
    number(timeout, "timeout", 0, MAX_WAIT)
    lease = secrets.token_hex(16)
    with mail._transaction() as (db, now):
        me = mail._me(db, now, handle, touch=True)
        uid = me["id"]
        db.execute("""CREATE TABLE IF NOT EXISTS session_waiters(
                   session_id TEXT PRIMARY KEY, lease TEXT NOT NULL, expires INTEGER NOT NULL)""")
        db.execute("DELETE FROM session_waiters WHERE expires<=?", (now-MAX_WAIT,))
        db.execute("INSERT OR REPLACE INTO session_waiters VALUES(?,?,?)",
                   (uid, lease, now+2*HEARTBEAT))
    with parent_wait() as ended, closing(mail._open()) as db:
        end, next_refresh, version = time.monotonic()+timeout, 0, None
        try:
            while True:
                try:
                    changed = db.execute("PRAGMA data_version").fetchone()[0]
                    refresh = time.monotonic() >= next_refresh
                    if refresh or changed != version:
                        result = _check_session(db, uid, lease, int(mail.clock()), refresh)
                        if result is not None:
                            pending, newest = result
                            return {"waited": True, "id": uid, "pending": pending, "newest": newest}
                        version = changed
                        if refresh:
                            next_refresh = time.monotonic() + HEARTBEAT
                except sqlite3.OperationalError as ex:
                    if ex.sqlite_errorcode not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        raise
                remaining = end - time.monotonic()
                if remaining <= 0 or ended(min(1, remaining)):
                    break
        finally:
            with suppress(sqlite3.Error):
                db.execute("DELETE FROM session_waiters WHERE session_id=? AND lease=?", (uid, lease))
    return {"waited": True, "id": uid, "pending": 0, "newest": 0}
