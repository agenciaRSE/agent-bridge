"""SQLite mailbox. Each operation has one short transaction, never held while waiting."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import secrets
import sqlite3
import time
import unicodedata

ACTIVE = 45 * 60
RETENTION = 30 * 86400
MAX_TEXT = 8192
MAX_NUMBER = (1 << 63) - 1
UNSAFE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")
NAME = re.compile(r"[\w][\w .-]{0,62}", re.UNICODE)
ROOM = re.compile(r"[\w][\w.-]{0,79}", re.UNICODE)
ADDRESS = re.compile(r"@[a-f0-9]{14}")
TOKEN = re.compile(r"p_[a-zA-Z0-9_-]{32}")


class Error(ValueError):
    def __init__(self, code, message, **details):
        self.code, self.message, self.details = code, message, details
        super().__init__(f"{code} · {message}")

    def data(self):
        return {"error": {"code": self.code, "message": self.message, **self.details}}


def check(condition, message, code="INVALID", **details):
    if not condition:
        raise Error(code, message, **details)


def string(value, field, size=128, *, multiline=False):
    check(isinstance(value, str) and value.strip() and len(value) <= size
          and not UNSAFE.search(value) and (multiline or not re.search(r"[\t\n\u2028\u2029]", value)),
          f"Valor inválido para {field}. Máximo {size} caracteres sin controles.")
    return value


def number(value, field, minimum=1, maximum=MAX_NUMBER):
    check(type(value) is int and minimum <= value <= maximum,
          f"{field} debe ser un entero entre {minimum} y {maximum}.")
    return value


def public(value):
    check(not TOKEN.search(value),
          "No compartas identificadores privados de Puente. Usa el @id público.")
    return value


def identity_key(native):
    return hashlib.sha256(string(native, "sesión", 512).encode()).hexdigest()


def label(value, field="nombre"):
    name = unicodedata.normalize("NFC", string(value, field, 63).strip())
    check(NAME.fullmatch(name), f"{field} debe empezar por una letra, número o guion bajo.")
    return public(name)


def scope(cwd=None, room=None):
    if room is not None:
        check(cwd is None, "Usa un proyecto o una sala, no los dos.")
        name = unicodedata.normalize("NFC", string(room, "sala", 80))
        check(ROOM.fullmatch(name), "Usa letras, números, punto, guion o guion bajo para la sala.")
        return "#" + public(name).casefold()
    path = Path.cwd() if cwd is None else Path(string(os.fspath(cwd), "carpeta", 4096))
    root = path.expanduser().resolve()
    check(root.is_dir(), "La carpeta del proyecto no existe.", "PROJECT")
    for parent in (root, *root.parents):
        if (parent / ".git").exists():
            root = parent
            break
    return os.path.normcase(str(root))


def home_dir():
    if "PUENTE_HOME" in os.environ:
        path = Path(os.environ["PUENTE_HOME"])
        check(path.is_absolute(), "PUENTE_HOME debe ser absoluto.")
        return path
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Puente" / "state"
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "puente"


def resource_key(raw):
    value = string(raw, "recurso", 512).strip().replace("\\", "/")
    norm = posixpath.normpath(public(value))
    check(norm not in (".", "..") and not norm.startswith(("../", "/"))
          and not re.match(r"^[A-Za-z]:", norm), "Usa una ruta relativa al proyecto o una etiqueta.")
    return norm.casefold() if os.name == "nt" else norm


SCHEMA = """
CREATE TABLE sessions(
    id TEXT PRIMARY KEY, handle TEXT NOT NULL UNIQUE,
    project TEXT NOT NULL, client TEXT NOT NULL, identity TEXT NOT NULL,
    name TEXT NOT NULL, seen INTEGER NOT NULL, closed INTEGER NOT NULL DEFAULT 0,
    notified INTEGER NOT NULL DEFAULT 0,
    UNIQUE(project, client, identity)
);
CREATE INDEX recent ON sessions(project, seen);
CREATE TABLE messages(
    id INTEGER PRIMARY KEY AUTOINCREMENT, sender TEXT NOT NULL REFERENCES sessions(id),
    created INTEGER NOT NULL, body TEXT NOT NULL, reply INTEGER,
    target TEXT NOT NULL, retry_key TEXT,
    UNIQUE(sender, retry_key)
);
CREATE INDEX age ON messages(created);
CREATE TABLE deliveries(
    recipient TEXT NOT NULL REFERENCES sessions(id),
    message INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    confirmed INTEGER, PRIMARY KEY(recipient, message)
);
CREATE INDEX receipts ON deliveries(message);
CREATE INDEX pending ON deliveries(recipient, confirmed, message);
CREATE TABLE claims(
    project TEXT NOT NULL, resource TEXT NOT NULL, owner TEXT NOT NULL REFERENCES sessions(id),
    expires INTEGER NOT NULL, PRIMARY KEY(project, resource)
);
CREATE INDEX claim_owner ON claims(owner);
CREATE TABLE housekeeping(id INTEGER PRIMARY KEY, last INTEGER NOT NULL);
INSERT INTO housekeeping VALUES(1,0);
PRAGMA user_version=1;
"""


class Mail:
    def __init__(self, home=None, *, clock=time.time, timeout=6):
        self.home = Path(home) if home is not None else home_dir()
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = self.home / "mail.sqlite3"
        self.clock, self.timeout = clock, timeout

    def _open(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=self.timeout)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute(f"PRAGMA busy_timeout={max(1, int(self.timeout * 1000))}")
        return db

    @contextmanager
    def _transaction(self, *, write=True):
        db = self._open()
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            check(version in (0, 1), "Actualiza Puente para abrir este buzón.", "VERSION")
            if version == 0:
                # A second simultaneous first user may finish creation before we lock.
                for retry in range(5):
                    try:
                        db.execute("PRAGMA journal_mode=WAL")
                        break
                    except sqlite3.OperationalError as ex:
                        if "locked" not in str(ex) or retry == 4:
                            raise
                        time.sleep(0.03 * (retry + 1))
            db.execute("BEGIN IMMEDIATE" if write or not version else "BEGIN")
            if version == 0 and not db.execute("PRAGMA user_version").fetchone()[0]:
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
            now = int(self.clock())
            if write and db.execute("SELECT last FROM housekeeping").fetchone()[0] < now - 3600:
                db.execute("DELETE FROM claims WHERE expires <= ?", (now,))
                db.execute("DELETE FROM messages WHERE created <= ?", (now - RETENTION,))
                db.execute("""DELETE FROM sessions WHERE seen <= ?
                            AND id NOT IN (SELECT sender FROM messages)
                            AND id NOT IN (SELECT recipient FROM deliveries)
                            AND id NOT IN (SELECT owner FROM claims)""", (now - RETENTION,))
                db.execute("UPDATE housekeeping SET last=?", (now,))
            yield db, now
            db.commit()
        finally:
            db.close()

    @staticmethod
    def _me(db, now, handle, *, touch=True):
        check(isinstance(handle, str) and TOKEN.fullmatch(handle),
              "Usa el identificador privado devuelto por connect.", "HANDLE")
        me = db.execute("SELECT * FROM sessions WHERE handle=?", (handle,)).fetchone()
        check(me, "Buzón inexistente o caducado. Vuelve a conectar.", "HANDLE")
        if touch and (me["closed"] or now > me["seen"]):
            db.execute("UPDATE sessions SET closed=0, seen=? WHERE id=?", (now, me["id"]))
        return me

    @staticmethod
    def _counts(db, uid, now):
        return db.execute("""SELECT count(*) AS pending, coalesce(max(message),0) AS latest
            FROM deliveries d JOIN messages m ON m.id=d.message
            WHERE recipient=? AND confirmed IS NULL AND created>?""", (uid, now-RETENTION)).fetchone()

    @staticmethod
    def _public(user, now):
        return {k: user[k] for k in ("id", "name", "client", "seen")} | {
            "active": not user["closed"] and user["seen"] > now-ACTIVE}

    def connect(self, project, client, native, name=None, *, event=None):
        client = label(client, "cliente").casefold()
        identity = identity_key(native)
        if name is not None:
            name = label(name)
        if event in ("PostToolUse", "UserPromptSubmit") and self.path.exists():
            with self._transaction(write=False) as (db, now):
                row = db.execute("SELECT * FROM sessions WHERE project=? AND client=? AND identity=?",
                                 (project, client, identity)).fetchone()
                if row and not row["closed"] and (name is None or row["name"] == name):
                    counts = self._counts(db, row["id"], now)
                    fresh = counts["latest"] > row["notified"]
                    if event == "PostToolUse" and not fresh and now - row["seen"] < 60:
                        return {}
                    if event == "UserPromptSubmit" and not counts["pending"] and now - row["seen"] < 60:
                        return {"id": row["id"], "handle": row["handle"], "client": client,
                                "name": row["name"], "project": project, "pending": 0}
        with self._transaction() as (db, now):
            row = db.execute("SELECT * FROM sessions WHERE project=? AND client=? AND identity=?",
                             (project, client, identity)).fetchone()
            if event == "SessionEnd":
                if row:
                    self._close(db, row["id"])
                return {}
            if row:
                uid, handle = row["id"], row["handle"]
                name = name or row["name"]
                if row["closed"] or now != row["seen"] or row["name"] != name:
                    db.execute("UPDATE sessions SET name=?,seen=?,closed=0 WHERE id=?", (name,now,uid))
            else:
                uid = "@" + secrets.token_hex(7)
                handle = "p_" + secrets.token_urlsafe(24)
                name = name or client
                db.execute("""INSERT INTO sessions(id,handle,project,client,identity,name,seen)
                    VALUES(?,?,?,?,?,?,?)""", (uid,handle,project,client,identity,name,now))
            counts = self._counts(db, uid, now)
            if event:
                fresh = counts["latest"] > (row["notified"] if row else 0)
                if event == "PostToolUse" and not fresh:
                    return {}
                if fresh:
                    db.execute("UPDATE sessions SET notified=? WHERE id=?", (counts["latest"], uid))
            return {"id": uid, "handle": handle, "client": client, "name": name, "project": project,
                    "pending": counts["pending"]}

    def peers(self, handle, all=False):
        check(type(all) is bool, "all debe ser booleano.")
        with self._transaction() as (db, now):
            me = self._me(db, now, handle)
            rows = db.execute("""SELECT * FROM sessions WHERE project=? AND id != ?
                AND (? OR (closed=0 AND seen>?)) ORDER BY seen DESC,id LIMIT 201""",
                (me["project"], me["id"], all, now-ACTIVE)).fetchall()
            claims = db.execute("""SELECT resource,owner,expires FROM claims WHERE project=?
                AND expires>? ORDER BY resource LIMIT 201""", (me["project"], now)).fetchall()
            peers = [self._public(p, now) for p in rows[:200]]
            if any(p["client"]=="claude" for p in peers):
                from .idle import listeners
                waiting = listeners(db, me["project"], now)
                for p in peers:
                    if p["client"]=="claude":
                        p["listening"] = p["id"] in waiting
            return {"id": me["id"], "name": me["name"], "project": me["project"],
                    "pending": self._counts(db, me["id"], now)["pending"],
                    "peers": peers,
                    "claims": [dict(p) for p in claims[:200]],
                    "more": len(rows) > 200 or len(claims) > 200}

    def rooms(self):
        with self._transaction(write=False) as (db, now):
            return {"rooms": [dict(r) for r in db.execute("""SELECT project,count(*) AS active,
                max(seen) AS seen FROM sessions WHERE seen>? AND closed=0 GROUP BY project
                ORDER BY seen DESC LIMIT 200""", (now-ACTIVE,))]}

    @staticmethod
    def _recipients(db, now, me, to, reply_to):
        if reply_to is not None:
            row = db.execute("""SELECT sender FROM deliveries d JOIN messages m ON d.message=m.id
                WHERE d.recipient=? AND d.message=? AND m.created>?""",
                (me["id"], reply_to, now-RETENTION)).fetchone()
            check(row, "Solo se puede responder a un mensaje recibido.", "MESSAGE")
            return [row["sender"]]
        base = "SELECT id,name FROM sessions WHERE project=? AND id != ?"
        args = (me["project"], me["id"])
        if ADDRESS.fullmatch(to):
            rows = db.execute(base + " AND id=?", args + (to,)).fetchall()
        else:
            rows = db.execute(base + " AND closed=0 AND seen>? ORDER BY id", args + (now-ACTIVE,)).fetchall()
            if to != "*":
                rows = [r for r in rows if r["name"].casefold() == to.casefold()]
                check(len(rows) < 2, "Hay varias sesiones con ese nombre. Elige un @id.",
                      "AMBIGUOUS", candidates=[r["id"] for r in rows])
        check(rows, "No hay destinatario en el proyecto. Consulta peers o usa un @id.", "DESTINATION")
        return [r["id"] for r in rows]

    @staticmethod
    def _sent(db, mid, duplicate=False):
        recipients = [r[0] for r in db.execute(
            "SELECT recipient FROM deliveries WHERE message=? ORDER BY recipient", (mid,))]
        return {"id": mid, "recipients": recipients, "duplicate": duplicate}

    def send(self, handle, text, to=None, reply_to=None, key=None):
        check((to is None) != (reply_to is None), "Indica to o reply_to.")
        if to is not None:
            to = string(to, "destino", 80).strip()
        if reply_to is not None:
            number(reply_to, "reply_to")
        if key is not None:
            string(key, "key")
        if isinstance(text, str):
            text = text.replace("\r\n", "\n")
        string(text, "mensaje", MAX_TEXT, multiline=True)
        public(text)
        with self._transaction() as (db, now):
            me = self._me(db, now, handle)
            target = to if to is not None else ""
            if key is not None:
                old = db.execute("SELECT * FROM messages WHERE sender=? AND retry_key=?",
                                 (me["id"], key)).fetchone()
                if old:
                    check((target,reply_to,text) == (old["target"],old["reply"],old["body"]),
                          "Esta clave ya corresponde a otro envío.", "KEY")
                    return self._sent(db, old["id"], True)
            recipients = self._recipients(db, now, me, to, reply_to)
            mid = db.execute("""INSERT INTO messages(sender,created,body,reply,target,retry_key)
                              VALUES(?,?,?,?,?,?)""", (me["id"],now,text,reply_to,target,key)).lastrowid
            db.executemany("INSERT INTO deliveries(recipient,message) VALUES(?,?)",
                           [(uid,mid) for uid in recipients])
            return self._sent(db, mid)

    def inbox(self, handle, limit=20, after=0, history=False, timeout=0, *, cancel=None):
        number(limit, "limit", 1, 100)
        number(after, "after", 0)
        number(timeout, "timeout", 0, 300)
        check(type(history) is bool, "history debe ser booleano.")
        start = time.monotonic()
        end = start + timeout
        query = """SELECT m.id,m.sender AS "from",s.name,m.created,m.body AS text,
                m.reply AS reply_to,d.confirmed FROM deliveries d
            JOIN messages m ON d.message=m.id JOIN sessions s ON s.id=m.sender
            WHERE d.recipient=? AND d.message>? AND (? OR d.confirmed IS NULL)
            AND m.created>? ORDER BY d.message LIMIT ?"""
        with self._transaction(write=True) as (db, now):
            me = self._me(db, now, handle, touch=True)
            uid = me["id"]
            rows = db.execute(query, (uid, after, history, now-RETENTION, limit+1)).fetchall()
            if rows or timeout == 0 or time.monotonic() >= end or (cancel and cancel.is_set()):
                return {"messages": [dict(r) for r in rows[:limit]], "more": len(rows)>limit,
                        "pending": self._counts(db, uid, now)["pending"],
                        "untrusted": True}
        db = self._open()
        try:
            while True:
                elapsed = time.monotonic() - start
                step = 0.025 if elapsed < 2 else (0.05 if elapsed < 10 else 0.1)
                pause = min(step, max(0, end - time.monotonic()))
                if pause > 0:
                    if cancel:
                        cancel.wait(pause)
                    else:
                        time.sleep(pause)
                db.execute("BEGIN")
                try:
                    now = int(self.clock())
                    rows = db.execute(query, (uid, after, history, now-RETENTION, limit+1)).fetchall()
                    done = bool(rows) or time.monotonic() >= end or (cancel and cancel.is_set())
                    if done:
                        pending = self._counts(db, uid, now)["pending"]
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
                if done:
                    return {"messages": [dict(r) for r in rows[:limit]], "more": len(rows)>limit,
                            "pending": pending, "untrusted": True}
        finally:
            db.close()

    def ack(self, handle, ids):
        check(isinstance(ids, list) and 1 <= len(ids) <= 100, "Indica entre 1 y 100 mensajes.")
        selected = sorted({number(n, "id") for n in ids})
        placeholders = ",".join("?" * len(selected))
        with self._transaction() as (db, now):
            me = self._me(db, now, handle)
            args = (me["id"], *selected)
            count = db.execute(f"""SELECT count(*) FROM deliveries d JOIN messages m ON d.message=m.id
                WHERE d.recipient=? AND d.message IN ({placeholders}) AND m.created>?""",
                args + (now-RETENTION,)).fetchone()[0]
            check(count == len(selected), "Solo se pueden confirmar mensajes recibidos.", "MESSAGE")
            updated = db.execute(f"""UPDATE deliveries SET confirmed=? WHERE recipient=?
                AND message IN ({placeholders}) AND confirmed IS NULL""", (now,*args))
            return {"ids": selected, "changed": updated.rowcount}

    def receipt(self, handle, id):
        number(id, "id")
        with self._transaction() as (db, now):
            me = self._me(db, now, handle)
            rows = db.execute("""SELECT d.recipient,d.confirmed FROM messages m
                JOIN deliveries d ON m.id=d.message WHERE m.sender=? AND m.id=? AND m.created>?
                ORDER BY d.recipient""", (me["id"],id,now-RETENTION)).fetchall()
            check(rows, "Solo se pueden consultar los mensajes enviados por esta sesión.", "MESSAGE")
            return {"id": id, "pending": sum(r["confirmed"] is None for r in rows),
                    "deliveries": [dict(r) for r in rows]}

    def reserve(self, handle, resources, ttl=900, release=False):
        check(isinstance(resources, list) and 1 <= len(resources) <= 50, "Indica de 1 a 50 recursos.")
        check(type(release) is bool, "release debe ser booleano.")
        number(ttl, "ttl", 30, 14400)
        paths = sorted({resource_key(r) for r in resources})
        with self._transaction() as (db, now):
            me = self._me(db, now, handle)
            for path in paths:
                key = (me["project"],path)
                row = db.execute("SELECT owner,expires FROM claims WHERE project=? AND resource=?",key).fetchone()
                if row and row["owner"] != me["id"] and row["expires"] > now:
                    raise Error("OWNER" if release else "BUSY", "Otra sesión tiene reservado este recurso.",
                                resource=path,owner=row["owner"],expires=row["expires"])
                if release:
                    db.execute("DELETE FROM claims WHERE project=? AND resource=? AND owner=?", (*key,me["id"]))
                else:
                    db.execute("INSERT OR REPLACE INTO claims VALUES(?,?,?,?)", (*key,me["id"],now+ttl))
            return {"resources": paths, "expires": None if release else now+ttl, "released": release}

    @staticmethod
    def _close(db, uid):
        db.execute("DELETE FROM claims WHERE owner=?", (uid,))
        db.execute("UPDATE sessions SET closed=1 WHERE id=?", (uid,))

    def leave(self, handle):
        with self._transaction() as (db, now):
            me = self._me(db, now, handle, touch=False)
            self._close(db, me["id"])
            return {"closed": me["id"]}
