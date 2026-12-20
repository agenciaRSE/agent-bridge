"""Exercise Claude's installed hooks without launching Claude or contacting a model."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

from install import Installer


class ClaudeIdleTest(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="Puente idle ñ ")))
        self.cwd = home / "project"
        self.cwd.mkdir()
        setup = Installer(home, home / "Local", claude_cli=lambda remove, config: None)
        setup.plan(["claude"], hooks=True).apply()
        self.hooks = json.loads((home / ".claude/settings.json").read_bytes())["hooks"]
        self.cli_cmd = [*setup.cmd, "--json"]
        self.env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "TEMP", "TMP") if k in os.environ}
        self.env.update(HOME=str(home), USERPROFILE=str(home), LOCALAPPDATA=str(setup.local),
                        PUENTE_HOME=str(setup.base / "state"))
        self.session = {"CLAUDE_CODE_SESSION_ID": "idle-session"}

    def cli(self, *args, claude=False):
        env = self.env | self.session if claude else self.env
        prefix = [] if claude else ["--session", "sender"]
        result = subprocess.run([*self.cli_cmd, *prefix, *args], cwd=self.cwd, env=env,
                                capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def fire(self, event, **fields):
        data = dict(hook_event_name=event, cwd=str(self.cwd),
                    session_id=self.session["CLAUDE_CODE_SESSION_ID"], **fields)
        output, listeners = [], []
        for group in self.hooks.get(event, []):
            for hook in group["hooks"]:
                command = hook["command"]
                if "args" in hook:
                    command = [command, *hook["args"]]
                elif os.name != "nt":
                    command = shlex.split(command)
                proc = self.enterContext(subprocess.Popen(
                    command, cwd=self.cwd, env=self.env | self.session, encoding="utf-8",
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
                self.addCleanup(proc.kill)
                if hook.get("asyncRewake") is True:
                    # The idle hook must stay silent until mail arrives.
                    with self.assertRaises(subprocess.TimeoutExpired, msg="Hook exited before delivery"):
                        proc.communicate(json.dumps(data), timeout=0.5)
                    listeners.append(proc)
                else:
                    out, err = proc.communicate(json.dumps(data), timeout=hook.get("timeout", 10))
                    self.assertEqual(proc.returncode, 0, err)
                    output.append(out)
        return "".join(output), listeners

    def test_message_after_stop_wakes_idle_claude_without_acknowledging(self):
        start, _ = self.fire("SessionStart", source="startup")
        recipient = self.cli("join", claude=True)
        self.assertIn(recipient["id"], start)
        self.fire("UserPromptSubmit", prompt="PRIVATE-PROMPT")
        _, listeners = self.fire("Stop", stop_hook_active=False,
                                 last_assistant_message="PRIVATE-TURN")
        # No further hook or prompt runs after the sender delivers the message.
        msg = self.cli("send", recipient["id"], "PRIVATE-BODY")
        self.assertEqual(msg["recipients"], [recipient["id"]])
        self.assertEqual(len(listeners), 1, "No asyncRewake hook listening after Stop")
        listener = listeners[0]
        out, err = listener.communicate(timeout=10)
        self.assertEqual(listener.returncode, 2, "Claude only wakes on exit code 2")
        self.assertNotIn("PRIVATE", out + err)
        self.assertNotIn(recipient["handle"], out + err)
        self.assertIn("Puente", err)
        self.assertRegex(err, r"\b1\b")
        self.assertEqual(self.cli("receipt", str(msg["id"]))["pending"], 1)
        inbox = self.cli("inbox", claude=True)
        self.assertEqual([(m["id"], m["text"]) for m in inbox["messages"]],
                         [(msg["id"], "PRIVATE-BODY")])
