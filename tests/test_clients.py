from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from puente.mail import Mail, scope

ENTRY = Path(__file__).resolve().parents[1] / "bridge.py"
PYTHON = [sys.executable, "-I", "-X", "utf8", str(ENTRY)]
MODERN = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
          "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
          "io.modelcontextprotocol/clientCapabilities": {}}


class Pipe:
    def __init__(self, client, env, cwd, argv=None):
        self.proc = subprocess.Popen(argv or [*PYTHON, "mcp", "--client", client],
            text=True, encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env, cwd=cwd)
        self.reader = ThreadPoolExecutor(1)
        self.count = 0

    def write(self, request):
        self.proc.stdin.write(json.dumps(request) + "\n")
        self.proc.stdin.flush()

    def read(self):
        line = self.reader.submit(self.proc.stdout.readline).result(timeout=8)
        return json.loads(line)

    def request(self, method, **params):
        self.count += 1
        self.write({"id": self.count, "jsonrpc": "2.0", "method": method, "params": params})
        response = self.read()
        assert response["id"] == self.count, response
        return response

    def tool(self, operation, meta=None, fail=False, **args):
        reply = self.request("tools/call", name="puente_"+operation, arguments=args, _meta=meta or {})
        result = reply["result"]
        assert bool(result.get("isError")) == fail, reply
        return json.loads(result["content"][0]["text"])

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            raise
        finally:
            self.reader.shutdown()
            self.proc.stdout.close()
            self.proc.stderr.close()


class ClientsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="Puente con ñ ")
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        self.home = self.cwd / "mail"
        self.env = dict(os.environ, PUENTE_HOME=str(self.home))

    def pipe(self, client, modern=False):
        p = Pipe(client, self.env, self.cwd)
        self.addCleanup(p.close)
        if not modern:
            init = p.request("initialize", protocolVersion="2025-11-25",
                clientInfo={"name": client, "version": "1"}, capabilities={})["result"]
            self.assertEqual(init["protocolVersion"], "2025-11-25")
            p.write({"jsonrpc":"2.0","method":"notifications/initialized"})
        return p

    def cli(self, *args, data="", env=None, ok=True, parse=True):
        cmd = [*PYTHON,"--json",*args]
        res = subprocess.run(cmd, input=data, text=True, encoding="utf-8", timeout=12,
                             cwd=self.cwd, env=self.env | (env or {}), capture_output=True)
        self.assertEqual(res.returncode == 0, ok, (res.stdout,res.stderr))
        return json.loads(res.stdout) if parse else res.stdout

    def test_cli_mcp_roundtrip_across_processes(self):
        a = self.pipe("claude")
        alice = a.tool("connect", name="Backend", room="shop")
        prefix = ["--room","shop","--session","front","--client","deepseek"]
        bob = self.cli(*prefix, "join","--name","Frontend")
        self.assertEqual(a.tool("peers",handle=alice["handle"])["peers"][0]["id"],bob["id"])
        msg = a.tool("send",handle=alice["handle"],to="Frontend",text="¡año! 🚀")
        self.assertEqual(self.cli(*prefix, "inbox")["messages"][0]["text"],"¡año! 🚀")
        self.cli(*prefix,"ack",str(msg["id"]))
        self.cli(*prefix,"reply",str(msg["id"]),"-",data="bien\nhecho")
        self.assertEqual(a.tool("receipt",handle=alice["handle"],id=msg["id"])["pending"],0)
        self.assertEqual(a.tool("inbox",handle=alice["handle"])["messages"][0]["text"],"bien\nhecho")
        self.assertEqual(self.cli(*prefix,"leave")["closed"], bob["id"])

    def test_modern_stateless_and_legacy_discovery(self):
        a = self.pipe("deepseek",modern=True)
        info = a.request("server/discover",_meta=MODERN)["result"]
        self.assertIn("2026-07-28",info["supportedVersions"])
        self.assertEqual(info["resultType"],"complete")
        modern = a.request("tools/list",_meta=MODERN)["result"]
        self.assertEqual(modern["cacheScope"], "public")
        legacy = self.pipe("kimi").request("tools/list")["result"]
        self.assertEqual(legacy["tools"],modern["tools"])
        self.assertNotIn("resultType",legacy)
        self.assertGreaterEqual(len(modern["tools"]),8)
        alice = a.tool("connect",meta=MODERN)
        bob = a.tool("connect",meta=MODERN)
        self.assertNotEqual(alice["id"],bob["id"])
        self.assertEqual(self.pipe("warp").tool("peers",handle=alice["handle"])["peers"][0]["id"],bob["id"])
        bad = MODERN | {"io.modelcontextprotocol/protocolVersion":"2099-01-01"}
        self.assertEqual(a.request("tools/list",_meta=bad)["error"]["code"], -32022)

    def test_mcp_no_mailbox_on_probe_and_invalid_inputs(self):
        a = self.pipe("opencode")
        self.assertTrue(a.request("tools/list")["result"]["tools"])
        self.assertFalse((self.home / "mail.sqlite3").exists())
        self.assertEqual(a.request("unknown")["error"]["code"], -32601)
        self.assertEqual(a.request("tools/call", name="run", arguments={})["error"]["code"], -32602)
        self.assertIn("error",a.tool("peers",fail=True))
        self.assertIn("error",a.tool("connect",fail=True,foo="abc"))
        self.assertIn("error",a.tool("connect",fail=True,cwd=42))
        self.assertIn("error",a.tool("connect",fail=True,room="a",cwd=str(self.cwd)))
        self.assertIn("error",a.tool("connect",fail=True,room=None))
        self.assertIn("error",a.tool("inbox",fail=True,handle="@123",timeout=600))
        a.write({"jsonrpc":"2.0","method":"tools/call","params":{"name":"puente_connect","arguments":{}}})
        self.assertEqual(a.request("ping")["result"],{})
        self.assertFalse((self.home / "mail.sqlite3").exists() and Mail(self.home).rooms()["rooms"])

    def test_legacy_and_shared_clients_do_not_mix_threads(self):
        a = self.pipe("codex")
        x = a.tool("connect",meta={"threadId":"x"})
        y = a.tool("connect",meta={"threadId":"y"})
        self.assertEqual(x["handle"],a.tool("connect",meta={"threadId":"x"})["handle"])
        self.assertNotEqual(x["id"],y["id"])
        cli = self.cli("join", env={"CODEX_THREAD_ID":"x","CODEX_SESSION_ID":"root"})
        self.assertEqual(cli["handle"],x["handle"])
        self.assertNotEqual(self.cli("join",env={"CODEX_THREAD_ID":"y","CODEX_SESSION_ID":"root"})["id"],x["id"])
        generic = self.pipe("warp")
        self.assertNotEqual(generic.tool("connect")["handle"],generic.tool("connect")["handle"])

    def test_opencode_and_codex_metadata_and_claude_inherited_id(self):
        for client, field in (("opencode","ai.opencode/sessionID"), ("codex","sessionId")):
            api = self.pipe(client)
            x = api.tool("connect", meta={field:"native-1"})
            same = api.tool("connect", meta={field:"native-1"})
            y = api.tool("connect", meta={field:"native-2"})
            self.assertEqual(x["handle"],same["handle"])
            self.assertNotEqual(x["handle"],y["handle"])
        self.env["CLAUDE_CODE_SESSION_ID"] = "native-3"
        self.assertEqual(self.cli("join")["id"],self.pipe("claude").tool("connect")["id"])

    def test_wait_does_not_block_delivery_or_ping(self):
        a = self.pipe("opencode")
        x,y = a.tool("connect"), a.tool("connect")
        a.write({"jsonrpc":"2.0","id":77,"method":"tools/call","params":{"name":"puente_inbox",
            "arguments":{"handle":x["handle"],"timeout":5}}})
        start = time.monotonic()
        self.assertEqual(a.request("ping")["result"],{})
        a.tool("send",handle=y["handle"],to=x["id"],text="ok")
        result = a.read()
        self.assertEqual(result["id"],77)
        self.assertEqual(json.loads(result["result"]["content"][0]["text"])["pending"],1)
        self.assertLess(time.monotonic()-start,3.5)

    def test_hooks_share_cli_identity_notify_only_counts_and_release(self):
        for client, env in [("claude",{"CLAUDE_CODE_SESSION_ID":"native-a"}),
                            ("codex",{"CODEX_THREAD_ID":"native-a"})]:
            def hook(event):
                data = {"hook_event_name":event, "session_id":"native-a",
                    "prompt":"PRIVATE-PROMPT", "cwd":str(self.cwd), "tool_response":"PRIVATE-TOOL"}
                return self.cli("hook","--client",client,data=json.dumps(data),parse=False)
            notice = hook("SessionStart")
            joined = self.cli("join",env=env)
            self.assertIn(joined["handle"],notice)
            self.assertNotIn("PRIVATE",notice)
            self.assertFalse(hook("PostToolUse").strip())
            db = Mail(self.home)
            other = db.connect(scope(self.cwd),"sender","other")
            msg = db.send(other["handle"],"BODY-DO-NOT-INJECT",to=joined["id"])
            alert = hook("PostToolUse")
            self.assertIn("1",json.loads(alert)["hookSpecificOutput"]["additionalContext"])
            self.assertNotIn("BODY",alert)
            self.assertFalse(hook("PostToolUse").strip())
            self.assertIn(joined["id"],hook("UserPromptSubmit"))
            self.cli("ack",str(msg["id"]),env=env)
            self.cli("claim","lib/main.py",env=env)
            hook("SessionEnd")
            self.assertFalse(db.peers(other["handle"])["claims"])
            self.assertNotIn(b"PRIVATE", (self.home/"mail.sqlite3").read_bytes())

    def test_hooks_silent_when_unavailable_or_malformed(self):
        for data in ("", "{}", "{invalid", '{"hook_event_name":"SessionStart","session_id":1}'):
            self.assertFalse(self.cli("hook","--client","codex",data=data,parse=False).strip())

    def test_agy_hooks_cli_and_two_agy_sessions_exchange_messages(self):
        def agy_hook(event, conv, *, invocation=None, use_workspace_paths=False):
            data = {"hookEventName": event, "conversationId": conv, "lastUserInput": "PRIVATE-PROMPT"}
            if use_workspace_paths:
                data["workspacePaths"] = [str(self.cwd)]
            else:
                data["cwd"] = str(self.cwd)
            if invocation is not None:
                data["invocationNum"] = invocation
            return json.loads(self.cli("hook","--client","agy",data=json.dumps(data),parse=False))

        start_a = agy_hook("SessionStart", "conv-a", use_workspace_paths=True)
        start_b = agy_hook("SessionStart", "conv-b")
        msg_a = start_a["injectSteps"][0]["systemMessage"]["systemMessage"]
        msg_b = start_b["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertNotIn("PRIVATE", msg_a)

        env_a = {"ANTIGRAVITY_CONVERSATION_ID": "conv-a"}
        env_b = {"ANTIGRAVITY_CONVERSATION_ID": "conv-b"}
        box_a = self.cli("join", "--name", "agy-a", env=env_a)
        box_b = self.cli("join", "--name", "agy-b", env=env_b)
        self.assertEqual(box_a["client"], "agy")
        self.assertEqual(box_b["client"], "agy")
        self.assertNotEqual(box_a["id"], box_b["id"])
        self.assertIn(box_a["handle"], msg_a)
        self.assertIn(box_b["handle"], msg_b)

        # No pending messages -> PreInvocation returns empty JSON object.
        self.assertEqual(agy_hook("PreInvocation", "conv-b", invocation=0), {})
        self.assertEqual(agy_hook("PreInvocation", "conv-b", invocation=1), {})

        # Session A sends to Session B via MCP using its handle from SessionStart.
        api = self.pipe("agy")
        sent = api.tool("send", handle=box_a["handle"], to=box_b["id"], text="Hola desde agy A")

        # Mid-turn PreInvocation (invocationNum=1) notifies once for the fresh message.
        alert = agy_hook("PreInvocation", "conv-b", invocation=1)
        alert_text = alert["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("Pendientes: 1", alert_text)
        self.assertNotIn("Hola desde agy A", alert_text)
        # Subsequent mid-turn PreInvocation without new messages is silent ({}).
        self.assertEqual(agy_hook("PreInvocation", "conv-b", invocation=2), {})
        # Next user turn (invocationNum=0) still reminds because message is unacknowledged.
        remind = agy_hook("PreInvocation", "conv-b", invocation=0)
        self.assertIn("Pendientes: 1", remind["injectSteps"][0]["systemMessage"]["systemMessage"])

        # Session B reads, replies, and acknowledges via MCP.
        inbox = api.tool("inbox", handle=box_b["handle"])["messages"]
        self.assertEqual(inbox[0]["text"], "Hola desde agy A")
        api.tool("send", handle=box_b["handle"], reply_to=sent["id"], text="Recibido en agy B")
        api.tool("ack", handle=box_b["handle"], ids=[sent["id"]])
        self.assertEqual(agy_hook("PreInvocation", "conv-b", invocation=0), {})
        self.assertEqual(api.tool("receipt", handle=box_a["handle"], id=sent["id"])["pending"], 0)
        self.assertEqual(api.tool("inbox", handle=box_a["handle"])["messages"][0]["text"], "Recibido en agy B")

        # Stop hook wakes agy if a fresh message arrives right before turn end, without looping.
        def stop_hook(conv, *, reason="NO_TOOL_CALL", continuing=False):
            data = {"hookEventName": "Stop", "conversationId": conv, "cwd": str(self.cwd),
                    "terminationReason": reason, "continuationActive": continuing}
            return json.loads(self.cli("hook","--client","agy",data=json.dumps(data),parse=False))

        self.assertEqual(stop_hook("conv-b"), {})
        api.tool("send", handle=box_a["handle"], to=box_b["id"], text="Espera antes de parar")
        self.assertEqual(stop_hook("conv-b", reason="USER_CANCELED"), {})
        self.assertEqual(stop_hook("conv-b", continuing=True), {})
        wake = stop_hook("conv-b")
        self.assertEqual(wake["decision"], "continue")
        self.assertIn("Pendientes: 1", wake["reason"])
        self.assertNotIn("Espera antes de parar", wake["reason"])
        # Already notified -> second Stop does not loop.
        self.assertEqual(stop_hook("conv-b"), {})

    def test_cli_unknown_target_and_claim_collision(self):
        a = ["--session","a"]
        b = ["--session","b"]
        self.assertEqual(self.cli(*a,"send","ghost","x",ok=False)["error"]["code"],"DESTINATION")
        self.cli(*a,"claim","src/app.py")
        self.assertEqual(self.cli(*b,"claim","src/app.py",ok=False)["error"]["code"],"BUSY")
        self.cli(*a,"release","src/app.py")
        self.cli(*b,"claim","src/app.py")
        self.assertEqual(len(self.cli(*a,"list")["claims"]),1)

    def test_cancel_long_wait_and_recover_after_malformed_input(self):
        api = self.pipe("warp")
        a = api.tool("connect")
        api.write({"jsonrpc":"2.0","id":97,"method":"tools/call","params":{"name":"puente_inbox",
            "arguments":{"handle":a["handle"],"timeout":25}}})
        api.write({"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":97}})
        api.proc.stdin.write("{not-json}\n")
        api.proc.stdin.flush()
        self.assertEqual(api.read()["error"]["code"], -32700)
        self.assertEqual(api.request("ping")["result"],{})

    def test_installed_warp_oz_kimi_and_deepseek_configs_work_together(self):
        from install import Installer
        home = self.cwd / "profile"
        local = home/"Local"
        installer = Installer(home,local,windows=True)
        installer.plan(["warp","warp-cli","deepseek","kimi","kimi-code"]).apply()
        configs = []
        for config in (home/".warp/.mcp.json",local/"warp/Warp/config/cli/.mcp.json",
                       home/".deepseek/mcp.json",home/".kimi/mcp.json",home/".kimi-code/mcp.json"):
            configs.append(json.loads(config.read_bytes())["mcpServers"]["puente"])
        # The local Oz --mcp option consumes a name-to-server map with no outer mcpServers key.
        configs.append(json.loads((installer.app/"oz.json").read_bytes())["puente"])
        joined = []
        for index,cfg in enumerate(configs):
            self.assertEqual(cfg["env"],installer.env)
            api=Pipe(None,self.env | cfg["env"],self.cwd,argv=[cfg["command"],*cfg["args"]])
            self.addCleanup(api.close)
            api.request("initialize",protocolVersion="2025-11-25",
                        clientInfo={"name":"fixture","version":"1"},capabilities={})
            api.write({"jsonrpc":"2.0","method":"notifications/initialized"})
            self.assertEqual(len(api.request("tools/list")["result"]["tools"]),8)
            box=api.tool("connect",cwd=str(self.cwd),name=f"terminal{index}")
            joined.append((api,box))
        self.assertEqual([box["client"] for _,box in joined],
                         ["warp","warp-cli","deepseek","kimi","kimi","oz"])
        leader,me=joined[0]
        msg=leader.tool("send",handle=me["handle"],to="*",text="edición terminada")
        self.assertEqual(len(set(msg["recipients"])),5)
        for api,box in joined[1:]:
            messages=api.tool("inbox",handle=box["handle"])["messages"]
            self.assertEqual([(m["from"],m["text"]) for m in messages],[(me["id"],"edición terminada")])
            api.tool("ack",handle=box["handle"],ids=[msg["id"]])
        self.assertEqual(leader.tool("receipt",handle=me["handle"],id=msg["id"])["pending"],0)

    def test_windows_run_finds_command_shims_by_name_without_interpreting_arguments(self):
        if os.name!="nt":
            return
        bin_dir = self.cwd/"client bin"
        bin_dir.mkdir()
        (bin_dir/"sample-agent.cmd").write_text(
            "@echo off\nif not defined PUENTE_HANDLE exit /b 92\n"
            "echo sample-%~1\nexit /b 23\n", encoding="ascii")
        env = self.env | {"PATH":str(bin_dir)+os.pathsep+self.env["PATH"]}
        def run(arg):
            return subprocess.run([*PYTHON,"run","--","sample-agent",arg],
                cwd=self.cwd,env=env,capture_output=True,encoding="utf-8",timeout=10)
        value=run("one two")
        self.assertEqual(value.returncode,23,value.stderr)
        self.assertIn("sample-one two",value.stdout)
        for arg in ("x&echo","%SYSTEMROOT%","abc^def",'x"y'):
            blocked=run(arg)
            self.assertEqual(blocked.returncode,2)
            self.assertNotIn("sample-",blocked.stdout)

    def test_generic_program_keeps_identity_in_fresh_shells_and_propagates_exit(self):
        helper = self.cwd / "generic_tool.py"
        helper.write_text(
            "import json,sys,subprocess\n"
            "prefix = "+repr(PYTHON)+"\n"
            "def call(*args):\n"
            "    return json.loads(subprocess.check_output([*prefix,'--json',*args]))\n"
            "a=call('list')\n"
            "b=call('claim','test')\n"
            "c=call('list')\n"
            "assert c['id']==a['id'] and len(c['claims'])==1\n"
            "assert a['project']=='#ral' and a['name']=='lector'\n"
            "print('RUN_OK')\nsys.exit(17)\n", encoding="utf-8")
        res = subprocess.run([*PYTHON,"--client","localai","--room","ral","run","--name","lector","--",
                              sys.executable,"-I",str(helper)],cwd=self.cwd,env=self.env,
                             capture_output=True,encoding="utf-8",timeout=10)
        self.assertEqual(res.returncode,17,res.stderr)
        self.assertIn("RUN_OK",res.stdout)
        other = self.cli("--room","ral","--session","other","list")
        self.assertFalse(other["peers"])
        self.assertFalse(other["claims"])

    def test_independent_processes_cold_start_and_atomic_claim(self):
        def start(i):
            return self.cli("--session",f"worker{i}","join","--name",f"worker{i}")
        with ThreadPoolExecutor(8) as pool:
            result = list(pool.map(start,range(8)))
        self.assertEqual(len({entry["id"] for entry in result}),8)
        def race(i):
            res = subprocess.run([*PYTHON,"--json","--session",f"worker{i}","claim","index.py"],
                                 env=self.env,cwd=self.cwd,encoding="utf-8",capture_output=True,timeout=20)
            data = json.loads(res.stdout)
            return "OK" if res.returncode==0 else data["error"]["code"]
        with ThreadPoolExecutor(8) as pool:
            winners = list(pool.map(race,range(8)))
        self.assertEqual(winners.count("OK"),1)
        self.assertEqual(winners.count("BUSY"),7)

    def test_function_call_adapter_only_dispatches_allowlisted_functions(self):
        tools = self.cli("tools")
        self.assertTrue(any(t["function"]["name"] == "puente_send" for t in tools))
        args = {"name":"puente_connect","arguments":json.dumps({"name":"API","room":"main"})}
        me = self.cli("call","--client","deepseek",data=json.dumps(args))
        self.assertTrue(me["handle"].startswith("p_"))
        self.assertEqual(me["client"],"deepseek")
        other = self.cli("--client","terminal","--session","human","--room","main","join")
        call = {"id":"call_x","type":"function","function":{"name":"puente_send",
                "arguments":json.dumps({"to":other["id"],"text":"Hola","handle":me["handle"]})}}
        sent = self.cli("call","--client","deepseek",data=json.dumps(call))
        self.assertEqual(sent["recipients"],[other["id"]])
        with self.subTest("no arbitrary method"):
            bogus = {"name":"__import__","arguments":{"command":"whoami"}}
            self.assertEqual(self.cli("call",data=json.dumps(bogus),ok=False)["error"]["code"],"TOOL")
