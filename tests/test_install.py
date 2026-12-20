import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from install import Installer, Conflict, CLIENTS


class InstallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="Puente perfil ñ ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.local = self.home / "Local"
        self.base = self.local / "Puente"
        self.codex = self.home / ".codex/config.toml"
        self.settings = self.home / ".claude/settings.json"
        self.cc = self.home / ".claude.json"
        self.claude = self.home / ".claude/CLAUDE.md"
        self.original = b'# preserved\nmodel="xyz"\n[hooks.state]\n[mcp_servers.other]\ncommand = "abc"\n'
        self.write(self.codex,self.original)
        self.write(self.cc,b'{"unrelated":5,"mcpServers":{"other":{"command":"abc"}}}')
        self.write(self.settings,b'{"language":"es","hooks":{"SessionStart":[{"hooks":[{"type":"command","command":"old"}]}]}}')
        self.write(self.claude,b"# Rules\nKeep these.\n")
        self.write(self.home/".codex/AGENTS.md",b"generated - read only")
        self.calls = []

    def write(self,path,raw):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(raw)

    def cli(self,remove,config):
        self.calls.append(remove)
        data = json.loads(self.cc.read_bytes())
        if remove:
            del data["mcpServers"]["puente"]
        else:
            data["mcpServers"]["puente"] = config
        self.write(self.cc,json.dumps(data).encode())

    def setup(self):
        return Installer(self.home,self.local,claude_cli=self.cli,windows=True)

    def plan(self,remove=False):
        return self.setup().plan(CLIENTS,hooks=True,rules=True,remove=remove)

    def test_planning_is_side_effect_free_and_install_repeatable(self):
        plan = self.plan()
        self.assertFalse(self.base.exists())
        self.assertFalse(self.calls)
        plan.apply()
        self.assertTrue(plan.backup.is_dir())
        self.assertEqual(self.calls,[False])
        files = {p:p.read_bytes() for p in self.home.rglob("*") if p.is_file()}
        self.plan().apply()
        self.assertEqual(files,{p:p.read_bytes() for p in self.home.rglob("*") if p.is_file()})
        self.assertEqual(self.calls,[False])
        self.assertEqual((self.home/".codex/AGENTS.md").read_bytes(),b"generated - read only")
        self.assertIn("Keep these.",self.claude.read_text("utf-8"))
        self.assertIn("puente_connect",self.claude.read_text("utf-8"))
        self.assertTrue((self.home/".agents/AGENTS.md").exists())
        self.assertFalse((self.home/".config/opencode/AGENTS.md").exists())
        self.assertEqual(json.loads(self.cc.read_bytes())["unrelated"],5)
        self.assertTrue(self.codex.read_bytes().startswith(self.original))
        config = tomllib.loads(self.codex.read_text("utf-8"))
        self.assertEqual(config["mcp_servers"]["other"]["command"],"abc")
        self.assertIn("puente",config["mcp_servers"])
        self.assertEqual(config["hooks"]["state"],{})
        old = json.loads(self.settings.read_bytes())
        self.assertEqual(old["language"],"es")
        self.assertEqual(old["hooks"]["SessionStart"][0]["hooks"][0]["command"],"old")
        self.assertIn("PostToolUse",old["hooks"])

    def test_every_configuration_points_to_same_archive_and_state(self):
        self.plan().apply()
        paths = [self.cc,self.home/".gemini/config/mcp_config.json",self.home/".kimi/mcp.json",
                 self.home/".kimi-code/mcp.json",self.home/".deepseek/mcp.json",
                 self.local/"warp/Warp/config/cli/.mcp.json",self.home/".warp/.mcp.json"]
        for p in paths:
            config = json.loads(p.read_bytes())["mcpServers"]["puente"]
            self.assertTrue(Path(config["command"]).is_file())
            self.assertIn("-I",config["args"])
            self.assertEqual(Path(config["env"]["PUENTE_HOME"]),self.base/"state")
            self.assertTrue(Path(config["args"][3]).is_file())
        op = json.loads((self.home/".config/opencode/opencode.json").read_bytes())
        client = op["mcp"]["servers"]["puente"]
        self.assertEqual(client["type"],"local")
        self.assertTrue(Path(client["command"][4]).is_file())
        self.assertTrue((self.base/"app/deepseek-harness.yaml").is_file())
        self.assertTrue((self.home/".local/bin/puente.cmd").is_file())
        self.assertTrue((self.home/".local/bin/puente").is_file())
        binary = self.base/"app/puente.pyz"
        env = dict(os.environ)
        env.pop("PUENTE_HOME",None)
        self.write(self.home/"sqlite3.py", b'raise RuntimeError("untrusted project")\n')
        proc = subprocess.run([sys.executable,"-I",str(binary),"join","--json"],env=env,cwd=self.home,
                              encoding="utf-8",capture_output=True,timeout=10)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertIn("id",json.loads(proc.stdout))
        self.assertTrue((self.base/"state/mail.sqlite3").is_file())

    def test_idle_upgrade_preserves_existing_stop_hooks_and_is_reversible(self):
        setup = self.setup()
        other = {"hooks":[{"type":"command","command":setup.python,"args":["other.py"]}]}
        original = json.loads(self.settings.read_bytes())
        original["hooks"]["Stop"] = [other]
        self.write(self.settings, json.dumps(original).encode())
        setup.plan(["claude","codex"],hooks=True).apply()
        current = json.loads(self.settings.read_bytes())
        for event in ("SessionStart","Stop"):
            listeners = [h for group in current["hooks"][event] for h in group["hooks"]
                         if h.get("asyncRewake")]
            self.assertEqual(len(listeners), 1)
            self.assertEqual(listeners[0]["args"], [*setup.cmd[1:],"hook","--client","claude","--idle"])
        self.assertNotIn("--idle", (self.home/".codex/hooks.json").read_text("utf-8"))
        # A pre-upgrade profile has only Puente's synchronous entries.
        for event in ("SessionStart","Stop"):
            current["hooks"][event] = [g for g in current["hooks"][event] if
                                       not g["hooks"][0].get("asyncRewake")]
        self.write(self.settings, json.dumps(current).encode())
        setup.plan(["claude"],hooks=True).apply()
        self.assertFalse(setup.plan(["claude"],hooks=True).changes)
        settings = json.loads(self.settings.read_bytes())
        self.assertEqual(settings["hooks"]["Stop"][0], other)
        self.assertEqual(len(settings["hooks"]["Stop"]), 2)
        setup.plan([],remove=True).apply()
        self.assertEqual(json.loads(self.settings.read_bytes()), original)

    def test_uninstall_preserves_other_changes_and_messages(self):
        self.plan().apply()
        self.write(self.base/"state/sentinel",b"mail")
        self.write(self.codex,self.codex.read_bytes()+b'\n[projects.zz]\ntrust_level="untrusted"\n')
        config = json.loads(self.settings.read_bytes())
        config["model"]="revised"
        self.write(self.settings,json.dumps(config).encode())
        self.plan(remove=True).apply()
        self.assertEqual(self.calls,[False,True])
        self.assertNotIn("puente",self.codex.read_text("utf-8"))
        self.assertIn("projects.zz",self.codex.read_text("utf-8"))
        self.assertNotIn("puente_connect",self.claude.read_text("utf-8"))
        self.assertEqual(json.loads(self.settings.read_bytes())["model"],"revised")
        self.assertEqual((self.base/"state/sentinel").read_bytes(),b"mail")
        self.assertFalse((self.home/".local/bin/puente.cmd").exists())
        self.assertNotIn("puente",json.loads(self.cc.read_bytes())["mcpServers"])
        self.plan(remove=True).apply()
        self.assertEqual(self.calls,[False,True])

    def test_guide_images_are_available_offline_and_removed_with_the_guide(self):
        source = Path(__file__).resolve().parents[1]
        app = self.base/"app"
        media = Path("docs/assets")
        self.setup().plan([]).apply()
        guide = (app/"LEEME.md").read_bytes()
        files = json.loads((self.base/"install.json").read_bytes())["files"]
        self.assertEqual(guide,(source/"README.md").read_bytes())
        images = [p for p in (source/media).iterdir() if p.suffix in (".png",".gif",".webp")]
        self.assertEqual({".gif",".png",".webp"},{p.suffix for p in images})
        for path in images:
            key = (media/path.name).as_posix()
            self.assertIn(key.encode(),guide)
            self.assertIn(key,files)
            self.assertEqual((app/key).read_bytes(),path.read_bytes())
        self.assertFalse(self.setup().plan([]).changes)
        # A partial checkout must not turn a tracked illustration into an unmanaged file.
        from install import read
        missing = source/media/"puente.webp"
        with patch("install.read",side_effect=lambda path: None if path==missing else read(path)):
            self.assertFalse(self.setup().plan([]).changes)
        extra = app/media/"other.png"
        self.write(extra,b"unrelated")
        self.setup().plan([],remove=True).apply()
        self.assertEqual(list((app/media).iterdir()),[extra])

    def test_modified_guide_image_is_preserved(self):
        self.setup().plan([]).apply()
        cover = self.base/"app/docs/assets/puente.webp"
        self.assertTrue(cover.is_file())
        self.write(cover,b"local edit")
        for remove in (False,True):
            with self.assertRaises(Conflict):
                self.setup().plan([],remove=remove)
            self.assertEqual(cover.read_bytes(),b"local edit")

    def test_conflicts_abort_before_writing(self):
        self.write(self.home/".kimi/mcp.json",b'{"mcpServers":{"puente":{"command":"foreign"}}}')
        with self.assertRaises(Conflict):
            self.plan().apply()
        self.assertEqual(self.codex.read_bytes(),self.original)
        self.assertFalse(self.base.exists())
        self.assertFalse(self.calls)

    def test_concurrent_edits_preserved(self):
        plan = self.plan()
        self.write(self.settings,b'{"concurrent":true}')
        with self.assertRaises(Conflict):
            plan.apply()
        self.assertEqual(self.settings.read_bytes(),b'{"concurrent":true}')
        self.assertEqual(self.codex.read_bytes(),self.original)
        self.assertFalse(self.calls)

    def test_unowned_launcher_protected_and_toml_parse_required(self):
        self.write(self.home/".local/bin/puente.cmd",b"existing")
        with self.assertRaises(Conflict):
            self.plan().apply()
        self.assertEqual(self.codex.read_bytes(),self.original)
        self.write(self.codex,b"[broken")
        with self.assertRaises(Conflict):
            self.plan().apply()

    def test_failure_during_registration_rolls_back(self):
        setup = self.setup()
        def fail(*args):
            raise Conflict("cli failure")
        setup.claude_cli=fail
        with self.assertRaises(Conflict):
            setup.plan(CLIENTS,hooks=True,rules=True).apply()
        self.assertEqual(self.codex.read_bytes(),self.original)
        self.assertEqual(self.claude.read_bytes(),b"# Rules\nKeep these.\n")
        self.assertFalse((self.base/"app/puente.pyz").exists())

    def test_doctor_checks_config_without_creating_presence_or_exposing_secrets(self):
        self.plan().apply()
        archive = self.base/"app/puente.pyz"
        def doctor():
            env = dict(os.environ, HOME=str(self.home),USERPROFILE=str(self.home),LOCALAPPDATA=str(self.local))
            env.pop("PUENTE_HOME",None)
            result = subprocess.run([sys.executable,"-I",str(archive),"doctor","--json"],env=env,cwd=self.home,
                                   encoding="utf-8",capture_output=True,timeout=10)
            self.assertNotIn("sensitive-example",result.stdout+result.stderr)
            return result.returncode,json.loads(result.stdout)
        rc,status = doctor()
        self.assertEqual(rc,0,status)
        self.assertEqual(set(status["clients"]),set(CLIENTS))
        self.assertTrue(all(status["clients"].values()))
        self.assertTrue(status["self_test"])
        self.assertFalse((self.base/"state/mail.sqlite3").exists())
        self.write(self.home/".kimi/mcp.json",b'{"missing":"sensitive-example"}')
        rc,status = doctor()
        self.assertNotEqual(rc,0)
        self.assertFalse(status["clients"]["kimi"])

    def test_opencode_uses_the_thread_for_cli_and_count_only_notices(self):
        import shutil
        self.setup().plan(["opencode"],hooks=True).apply()
        plugin = self.home/".config/opencode/plugins/puente.js"
        self.assertTrue(plugin.exists())
        if shutil.which("node"):
            test = self.home/"fixture.mjs"
            # Load the generated source as ESM independently of OpenCode's module loader.
            test.write_text("""import {readFileSync} from "node:fs"
const source = readFileSync(process.argv[2])
const plugin = (await import("data:text/javascript;base64," + source.toString("base64"))).default
const api = await plugin.server({directory:process.cwd()})
const input = {sessionID:"my-test"}
const shell = {env:{}}
await api["shell.env"](input,shell)
const output = {system:[]}
await api["experimental.chat.system.transform"](input,output)
console.log(JSON.stringify({env:shell.env,context:output.system}))
""",encoding="utf-8")
            env=dict(os.environ)
            env.pop("PUENTE_HOME",None)
            result = subprocess.run(["node",str(test),str(plugin)],cwd=self.home,env=env,encoding="utf-8",
                                    capture_output=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            info = json.loads(result.stdout)
            self.assertEqual(info["env"]["OPENCODE_SESSION_ID"],"my-test")
            self.assertIn("handle privado",info["context"][0])
            self.assertTrue((self.base/"state/mail.sqlite3").is_file())
        self.plan(remove=True).apply()
        self.assertFalse(plugin.exists())

    def test_harness_inserts_new_plugin_and_roundtrips_existing_profile(self):
        path = self.home/".dsh/cordis.patch.yml"
        before = b"# existing patch\r\n- id: existing\r\n  name: unchanged\r\n"
        self.write(path,before)
        self.plan().apply()
        raw = path.read_bytes()
        self.assertTrue(raw.startswith(before))
        self.assertEqual(raw.count(b"- insert:"),1)
        self.assertIn(b"    - id: mcp-puente\r\n",raw)
        self.assertIn(b"serverName: puente",raw)
        self.assertNotIn(b"\n",raw.replace(b"\r\n",b""))
        sample = self.base/"app/deepseek-harness.yaml"
        self.assertIn(sample.read_text("utf-8"),path.read_text("utf-8"))
        self.assertFalse(self.plan().changes)
        later = b"- id: new\r\n  name: other\r\n"
        self.write(path,raw+later)
        self.plan(remove=True).apply()
        self.assertEqual(path.read_bytes(),before+later)

    def test_harness_rejects_unmanaged_entries_and_unsupported_yaml(self):
        path = self.home/".dsh/cordis.patch.yml"
        for text in ("- id: mcp-puente\n  name: mine\n",
                     "- insert:\n    - id: other\n      config:\n        serverName: 'puente'\n",
                     "other: 3\n","---\n[]\n","- id: first\n...\n"):
            with self.subTest(text=text):
                self.write(path,text.encode())
                with self.assertRaises(Conflict):
                    self.plan()
                self.assertEqual(path.read_text("utf-8"),text)
                self.assertFalse(self.base.exists())

    def test_harness_install_uninstall_preserves_empty_file_and_undoes_new_one(self):
        path = self.home/".dsh/cordis.patch.yml"
        self.plan().apply()
        self.assertTrue(path.is_file())
        self.plan(remove=True).apply()
        self.assertFalse(path.exists())
        self.write(path,b"# empty here\n")
        self.plan().apply()
        self.plan(remove=True).apply()
        self.assertEqual(path.read_bytes(),b"# empty here\n")

    def test_partial_install(self):
        self.setup().plan(["codex"],hooks=False,rules=False).apply()
        self.assertFalse((self.home/".codex/hooks.json").exists())
        self.assertFalse((self.home/".kimi/mcp.json").exists())
        self.assertEqual(self.calls,[])
        self.assertIn("mcp_servers.puente",self.codex.read_text("utf-8"))

    def test_agy_install_handles_empty_mcp_config_and_hooks(self):
        mcp_path = self.home/".gemini/config/mcp_config.json"
        hooks_path = self.home/".gemini/config/hooks.json"
        self.write(mcp_path,b"")
        self.write(hooks_path,b'{"other":{"SessionStart":[{"type":"command","command":"echo hi"}]}}')
        self.setup().plan(["agy"],hooks=True,rules=True).apply()
        mcp_doc = json.loads(mcp_path.read_bytes())
        self.assertEqual(mcp_doc["mcpServers"]["puente"]["args"][-2:],["--client","agy"])
        hooks_doc = json.loads(hooks_path.read_bytes())
        self.assertIn("other",hooks_doc)
        self.assertEqual(set(hooks_doc["puente"]),{"SessionStart","PreInvocation","Stop"})
        self.assertIn("hook --client agy",hooks_doc["puente"]["SessionStart"][0]["command"])
        self.assertFalse(self.setup().plan(["agy"],hooks=True,rules=True).changes)
        self.setup().plan(["agy"],remove=True).apply()
        self.assertFalse(mcp_path.exists())
        self.assertEqual(json.loads(hooks_path.read_bytes()),
                         {"other":{"SessionStart":[{"type":"command","command":"echo hi"}]}})
