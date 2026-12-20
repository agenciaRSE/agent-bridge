import concurrent.futures
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from puente.mail import Mail, Error, scope, ACTIVE, RETENTION


class MailTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "puente"
        self.now = 1800000000
        self.db = Mail(self.home, clock=lambda: self.now)
        self.room = scope(room="edicion")
        self.a = self.join("claude", "1")
        self.b = self.join("codex", "2")

    def join(self, client, native, room=None, name=None):
        return self.db.connect(room or self.room, client, native, name)

    def test_identity_survives_restart_and_does_not_depend_on_display_name(self):
        again = Mail(self.home).connect(self.room, "claude", "1", "Docs")
        self.assertEqual(self.a["handle"], again["handle"])
        self.assertEqual(self.a["id"], again["id"])
        self.assertEqual(again["name"], "Docs")
        self.assertNotEqual(self.a["id"], self.join("claude", "2")["id"])
        self.assertNotEqual(self.a["id"], self.join("kimi", "1")["id"])

    def test_implicit_worktree_and_explicit_room(self):
        (self.root / ".git").mkdir()
        sub = self.root / "árbol" / "sub"
        sub.mkdir(parents=True)
        self.assertEqual(scope(self.root), scope(sub))
        (sub / ".git").write_text("gitdir: ../unrelated")
        self.assertNotEqual(scope(self.root), scope(sub))
        self.assertEqual(scope(room="Edicion"), self.room)
        with self.assertRaises(Error):
            scope(self.root, "x")

    def test_active_peers_are_public_metadata_only(self):
        result = self.db.peers(self.a["handle"])
        self.assertEqual([self.b["id"]], [p["id"] for p in result["peers"]])
        self.assertNotIn(self.b["handle"], json.dumps(result))
        self.assertNotIn("native", json.dumps(result))

    def test_scope_and_handle_guards(self):
        other = self.join("codex", "2", scope(room="otra"))
        self.assertNotEqual(self.b["id"], other["id"])
        with self.assertRaisesRegex(Error, "DESTINATION"):
            self.db.send(self.a["handle"], "Privado", to=other["id"])
        with self.assertRaisesRegex(Error, "HANDLE"):
            self.db.inbox(self.a["id"])
        with self.assertRaisesRegex(Error, "DESTINATION"):
            self.db.send(self.a["handle"], "Privado", to=self.a["id"])

    def test_durable_explicit_ack_reply_and_receipt(self):
        msg = self.db.send(self.a["handle"], "¿Editas el pie? 📨", to="codex")
        mid = msg["id"]
        b = self.b["handle"]
        self.assertEqual(self.db.receipt(self.a["handle"], mid)["pending"], 1)
        for _ in range(2):
            pending = Mail(self.home, clock=lambda: self.now).inbox(b)
            self.assertEqual(pending["messages"][0]["text"], "¿Editas el pie? 📨")
            self.assertEqual(pending["messages"][0]["from"], self.a["id"])
        with self.assertRaisesRegex(Error, "MESSAGE"):
            self.db.ack(self.a["handle"], [mid])
        with self.assertRaisesRegex(Error, "MESSAGE"):
            self.db.receipt(b, mid)
        answer = self.db.send(b, "Ya está listo", reply_to=mid)
        self.assertEqual(self.db.inbox(self.a["handle"])["messages"][0]["reply_to"], mid)
        self.assertEqual(answer["recipients"], [self.a["id"]])
        self.assertEqual(self.db.ack(b, [mid])["changed"], 1)
        self.assertEqual(self.db.ack(b, [mid])["changed"], 0)
        self.assertEqual(self.db.receipt(self.a["handle"], mid)["pending"], 0)
        self.assertFalse(self.db.inbox(b)["messages"])
        self.assertEqual(len(self.db.inbox(b, history=True)["messages"]), 1)

    def test_ack_batch_is_atomic_and_pagination_preserves_order(self):
        ids = [self.db.send(self.a["handle"], str(i), to="codex")["id"] for i in range(4)]
        b = self.b["handle"]
        with self.assertRaisesRegex(Error, "MESSAGE"):
            self.db.ack(b, [ids[0], ids[-1] + 88])
        first = self.db.inbox(b, limit=2)
        self.assertTrue(first["more"])
        self.assertEqual(first["pending"], 4)
        self.assertEqual([m["id"] for m in first["messages"]], ids[:2])
        self.assertEqual([m["id"] for m in self.db.inbox(b, after=ids[1])["messages"]], ids[2:])

    def test_ambiguous_names_and_duplicate_key(self):
        self.join("codex", "3")
        with self.assertRaisesRegex(Error, "AMBIGUOUS"):
            self.db.send(self.a["handle"], "x", to="codex")
        def attempt(text):
            return self.db.send(self.a["handle"], text, to=self.b["id"], key="op-42")
        self.assertEqual(attempt("x")["id"], attempt("x")["id"])
        self.assertEqual(self.db.inbox(self.b["handle"])["pending"], 1)
        with self.assertRaisesRegex(Error, "KEY"):
            attempt("y")

    def test_broadcast_is_a_snapshot_and_excludes_sender_and_inactive(self):
        c = self.join("opencode", "1")
        d = self.join("kimi", "1")
        self.db.leave(d["handle"])
        result = self.db.send(self.a["handle"], "Aviso", to="*", key="once")
        self.assertCountEqual(result["recipients"], [self.b["id"], c["id"]])
        self.join("kimi", "1")
        self.assertEqual(self.db.send(self.a["handle"], "Aviso", to="*", key="once")["id"], result["id"])
        self.assertEqual(self.db.inbox(d["handle"])["pending"], 0)
        self.assertEqual(self.db.inbox(self.a["handle"])["pending"], 0)
        self.db.ack(self.b["handle"], [result["id"]])
        self.assertEqual(self.db.receipt(self.a["handle"], result["id"])["pending"], 1)
        self.assertEqual(self.db.inbox(c["handle"])["pending"], 1)

    def test_offline_delivery_and_expiry(self):
        self.now += ACTIVE + 1
        self.assertFalse(self.db.peers(self.a["handle"])["peers"])
        self.assertFalse(self.db.peers(self.a["handle"], all=True)["peers"][0]["active"])
        msg = self.db.send(self.a["handle"], "Revisar", to=self.b["id"])
        self.assertEqual(self.db.inbox(self.b["handle"])["messages"][0]["id"], msg["id"])
        self.now += RETENTION + 1
        resumed = self.join("codex", "2")
        self.assertFalse(self.db.inbox(resumed["handle"])["messages"])
        with self.assertRaisesRegex(Error, "HANDLE"):
            self.db.inbox(self.b["handle"])

    def test_reject_invalid_inputs_and_unsafe_terminal_sequences(self):
        for text in ["  ", None, 1, "x"*9000, "a\x1b[2J", "\x00", "\ud800", "abc\u202eabc"]:
            with self.subTest(text=repr(text)[:20]), self.assertRaises(Error):
                self.db.send(self.a["handle"], text, to="codex")
        for mid in [0, -1, "1", True, 2**80]:
            with self.assertRaises(Error):
                self.db.ack(self.b["handle"], [mid])
        for room in ["", "a\x00", "x/y", "../bin", "  ", "*"]:
            with self.assertRaises(Error):
                scope(room=room)

    def test_reservations_atomic_conflict_expiry_and_owner_release(self):
        a,b = self.a["handle"], self.b["handle"]
        self.db.reserve(a, ["src/./doc.md"], ttl=60)
        with self.assertRaisesRegex(Error, "BUSY"):
            self.db.reserve(b, ["free.txt", "src/doc.md"])
        self.assertEqual(len(self.db.peers(b)["claims"]), 1)
        with self.assertRaisesRegex(Error, "OWNER"):
            self.db.reserve(b, ["src/doc.md"], release=True)
        self.now += 61
        self.db.reserve(b, ["src/doc.md"])
        self.db.leave(b)
        self.assertFalse(self.db.peers(a)["claims"])

    def test_private_handles_stay_out_of_public_fields(self):
        handle=self.a["handle"]
        with self.assertRaises(Error):
            self.join("codex","user",name=handle)
        with self.assertRaises(Error):
            self.db.reserve(handle,["file/"+handle])
        with self.assertRaises(Error):
            scope(room=handle)
        with self.assertRaises(Error):
            self.db.send(handle,"aviso-"+handle+"-fin",to="codex")
        self.assertNotIn(handle,json.dumps(self.db.peers(self.b["handle"])))

    def test_private_handle_is_not_message_content(self):
        with self.assertRaises(Error):
            self.db.send(self.b["handle"], "No reenviar " + self.b["handle"], to="claude")

    def test_batch_rollback_after_successful_first_insert(self):
        self.db.reserve(self.a["handle"], ["zzz"])
        with self.assertRaisesRegex(Error, "BUSY"):
            self.db.reserve(self.b["handle"], ["aaa", "zzz"])
        self.assertEqual(["zzz"], [r["resource"] for r in self.db.peers(self.a["handle"])["claims"]])

    def test_concurrent_retries_and_independent_messages(self):
        def send(i):
            return self.db.send(self.a["handle"], "test", to=self.b["id"], key=f"k{i%12}")["id"]
        with concurrent.futures.ThreadPoolExecutor(12) as pool:
            result = list(pool.map(send, range(60)))
        self.assertEqual(len(set(result)), 12)
        self.assertEqual(self.db.inbox(self.b["handle"])["pending"], 12)
        with sqlite3.connect(self.home / "mail.sqlite3") as c:
            self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())
        c.close()
