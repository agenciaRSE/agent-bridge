"""Claude reminders are scoped to one native session, even across projects."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from puente.idle import wait_for_mail
from puente.mail import ACTIVE, Mail, scope

ENTRY = Path(__file__).resolve().parents[1] / "bridge.py"


class IdleTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="Puente vacío ")))
        self.home = self.path / "state"
        self.mail = Mail(self.home)
        self.main = scope(self.path)
        self.other = scope(room="project2")
        self.a = self.mail.connect(self.main, "claude", "native:abc", event="SessionStart")
        self.b = self.mail.connect(self.other, "claude", "native:abc")
        self.peer = self.mail.connect(self.other, "codex", "native:sender")
        self.env = {**os.environ, "PUENTE_HOME":str(self.home), "CLAUDE_CODE_SESSION_ID":"abc",
                    "CLAUDE_CODE_ENTRYPOINT":"cli","CLAUDE_CODE_SESSION_ATTENDED":"1"}

    def hook(self, event="Stop", *, idle=True, env=None, **extra):
        cmd = [sys.executable, "-I", "-X", "utf8", str(ENTRY), "hook", "--client", "claude"]
        if idle:
            cmd.append("--idle")
        p = self.enterContext(subprocess.Popen(cmd, cwd=self.path, env=self.env | (env or {}),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8"))
        self.addCleanup(p.kill)
        p.stdin.write(json.dumps({"hook_event_name":event, "session_id":"abc",
                                  "cwd":str(self.path), **extra}))
        p.stdin.close()
        p.stdin = None
        return p

    def result(self, proc, code=0):
        out, err = proc.communicate(timeout=6)
        self.assertEqual(proc.returncode, code, err)
        return out + err

    def await_listener(self, proc):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and proc.poll() is None:
            peers = self.mail.peers(self.peer["handle"])["peers"]
            if any(p["id"] == self.b["id"] and p.get("listening") for p in peers):
                return
            time.sleep(0.05)
        self.fail("Claude did not report an idle listener")

    def test_idle_on_start_is_discoverable_and_isolated_by_session(self):
        unrelated = self.mail.connect(self.other, "claude", "native:other")
        proc = self.hook("SessionStart", source="startup")
        self.await_listener(proc)
        visible = {p["id"]:p for p in self.mail.peers(self.peer["handle"])["peers"]}
        self.assertFalse(visible[unrelated["id"]]["listening"])
        self.assertNotIn("identity", visible[self.b["id"]])
        self.mail.send(self.peer["handle"], "message", to=self.b["id"])
        self.assertIn(self.b["id"], self.result(proc, 2))
        self.assertFalse(any(p["listening"] for p in self.mail.peers(self.peer["handle"])["peers"]))

    def test_long_idle_keeps_recipient_visible_until_parent_exits(self):
        # Simulate a long pause, then the host disappearing without SessionEnd.
        elapsed, start = 0, int(self.mail.clock())
        self.mail.clock = lambda: start + elapsed
        self.mail.leave(self.a["handle"])
        observer = self.mail.connect(self.main, "codex", "native:observer")

        def ended(seconds):
            nonlocal elapsed
            if not elapsed:
                elapsed = ACTIVE + 60
                return False
            peer, = self.mail.peers(self.peer["handle"])["peers"]
            self.assertEqual(peer["id"], self.b["id"])
            self.assertTrue(peer["listening"])
            self.assertEqual(peer["seen"], start + elapsed)
            closed, = self.mail.peers(observer["handle"], all=True)["peers"]
            self.assertFalse(closed["active"])
            return True

        with patch("puente.idle.parent_wait") as parent, \
                patch("puente.idle.time.monotonic", side_effect=lambda: elapsed):
            parent.return_value.__enter__.return_value = ended
            self.assertEqual(wait_for_mail(self.mail, "native:abc"), [])
            self.assertGreater(elapsed, ACTIVE)
        peer, = self.mail.peers(self.peer["handle"])["peers"]
        self.assertFalse(peer["listening"])

    def test_idle_across_projects_distinct_sessions_and_acks(self):
        wrong = self.mail.connect(self.other, "claude", "native:other")
        other_client = self.mail.connect(self.other, "codex", "native:abc")
        for box in (wrong, other_client):
            self.mail.send(self.peer["handle"], "irrelevant", to=box["id"])
        first = self.mail.send(self.peer["handle"], "private", to=self.b["id"], key="once")
        self.mail.send(self.peer["handle"], "private", to=self.b["id"], key="once")
        out = self.result(self.hook(), 2)
        self.assertIn(self.b["id"], out)
        for private in (self.a["id"],wrong["id"],other_client["id"],"private","p_",str(self.path)):
            self.assertNotIn(private, out)
        self.assertEqual(self.mail.receipt(self.peer["handle"], first["id"])["pending"], 1)
        # A Stop after a reminder must not loop on the same pending message.
        proc = self.hook()
        self.await_listener(proc)
        second = self.mail.send(self.peer["handle"], "another", to=self.b["id"])
        self.assertIn(self.b["id"], self.result(proc, 2))
        self.assertEqual([x["id"] for x in self.mail.inbox(self.b["handle"])["messages"]],
                         [first["id"], second["id"]])

    def test_concurrent_listeners_claim_one_batch_for_both_projects(self):
        sender = self.mail.connect(self.main, "codex", "native:sender")
        for recipient, origin in ((self.a,sender),(self.b,self.peer)):
            self.mail.send(origin["handle"], "private", to=recipient["id"])
        first, second = self.hook(), self.hook()
        deadline = time.monotonic() + 5
        while 2 not in (first.poll(), second.poll()) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.result(self.hook("SessionEnd", idle=False))
        outputs = [p.communicate(timeout=5) for p in (first,second)]
        self.assertEqual(sorted([first.returncode,second.returncode]), [0,2])
        notice = "".join(err for _,err in outputs)
        for box in (self.a,self.b):
            self.assertEqual(notice.count(box["id"]), 1)

    def test_rearm_cancel_and_no_replay_after_regular_notice(self):
        sender = self.mail.connect(self.main, "codex", "native:sender")
        self.mail.send(sender["handle"], "ping", to=self.a["id"])
        self.assertIn(self.a["id"], self.result(self.hook("PostToolUse", idle=False)))
        old = self.hook()
        self.await_listener(old)
        current = self.hook()
        self.assertEqual(self.result(old), "")
        self.result(self.hook("UserPromptSubmit", idle=False))
        self.assertEqual(self.result(current), "")
        final = self.hook()
        self.await_listener(final)
        self.result(self.hook("SessionEnd", idle=False))
        self.assertEqual(self.result(final), "")

    def test_only_direct_pending_mail_wakes_the_session(self):
        msg = self.mail.send(self.peer["handle"], "seen", to=self.b["id"])
        self.mail.ack(self.b["handle"], [msg["id"]])
        self.mail.send(self.peer["handle"], "news", to="*")
        self.mail.leave(self.b["handle"])
        self.mail.send(self.peer["handle"], "offline", to=self.b["id"])
        proc = self.hook()
        with self.assertRaises(subprocess.TimeoutExpired):
            proc.wait(timeout=0.8)
        sender = self.mail.connect(self.main, "codex", "native:sender")
        mid = self.mail.send(self.a["handle"], "ping", to=sender["id"])["id"]
        self.mail.send(sender["handle"], "pong", reply_to=mid)
        reminder = self.result(proc, 2)
        self.assertIn(self.a["id"], reminder)
        self.assertNotIn(self.b["id"], reminder)

    def test_disabled_invalid_and_subagent_events_exit_quietly(self):
        self.mail.send(self.peer["handle"], "private", to=self.b["id"])
        for args in ({"agent_id":"nested"}, {"env":{"PUENTE_DISABLE_HOOKS":"1"}},
                     {"env":{"PUENTE_DISABLE_WAKE":"1"}}, {"session_id":1},
                     {"env":{"CLAUDE_CODE_ENTRYPOINT":"sdk-cli"}},
                     {"env":{"CLAUDE_CODE_SESSION_ATTENDED":"0"}},
                     {"cwd":"relative/path"},
                     {"session_id":"other"}, {"event":"PostToolUse"}):
            with self.subTest(args=args):
                self.assertEqual(self.result(self.hook(**args)), "")

    def test_cli_wait_wakes_agy_session_marks_listening_and_omits_body(self):
        agy = self.mail.connect(self.main, "agy", "native:conv-42")
        sender = self.mail.connect(self.main, "claude", "native:sender-1")
        agy_env = {**os.environ, "PUENTE_HOME": str(self.home), "ANTIGRAVITY_CONVERSATION_ID": "conv-42"}
        agy_env.pop("CLAUDE_CODE_SESSION_ID", None)
        proc = self.enterContext(subprocess.Popen(
            [sys.executable, "-I", "-X", "utf8", str(ENTRY), "wait", "--timeout", "10"],
            cwd=self.path, env=agy_env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
        ))
        self.addCleanup(proc.kill)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and proc.poll() is None:
            peers = self.mail.peers(sender["handle"])["peers"]
            if any(p["id"] == agy["id"] and p.get("listening") for p in peers):
                break
            time.sleep(0.05)
        else:
            self.fail("agy wait did not report listening=True")
        self.mail.send(sender["handle"], "secreto-no-mostrar", to=agy["id"])
        out, err = proc.communicate(timeout=6)
        self.assertEqual(proc.returncode, 0, err)
        self.assertIn(agy["id"], out)
        self.assertIn("1 mensaje nuevo", out)
        self.assertNotIn("secreto-no-mostrar", out + err)
        self.assertNotIn("p_", out + err)
        # Re-running wait without new messages must not replay the already-notified message.
        again = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", str(ENTRY), "wait", "--timeout", "1", "--json"],
            cwd=self.path, env=agy_env, capture_output=True, encoding="utf-8", timeout=6,
        )
        self.assertEqual(again.returncode, 0, again.stderr)
        data = json.loads(again.stdout)
        self.assertEqual(data["id"], agy["id"])
        self.assertEqual(data["pending"], 0)
