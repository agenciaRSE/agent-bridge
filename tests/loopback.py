"""Local protocol fixtures for client tests. No real credentials or conversations."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading


def exchange(temp, binary, env, command, api, box):
    topic = "test_" + secrets.token_hex(12)
    auth = "local-" + secrets.token_hex(24)
    prefix = "mcp__puente__puente_"
    test = {"step":0}

    def respond(request):
        body = json.dumps(request.get("messages",[]))
        if topic not in body:
            return None
        index = test["step"]
        test["step"] += 1
        if index == 0:
            names = [tool.get("name","") for tool in request.get("tools",[])]
            assert prefix+"inbox" in names, "MCP tools were not advertised"
            all_text = json.dumps(request)
            peers_now = api.tool("peers",{"handle":box["handle"]})["peers"]
            print("  SessionStart diagnostics", "found rules", "tu direcci" in all_text,
                  "handle text", "handle privado" in all_text, "peers", [p["client"] for p in peers_now])
            token = re.search(r"p_[A-Za-z0-9_-]{32}",all_text)
            assert token, "SessionStart did not supply a handle"
            test["handle"] = token.group()
            peers = api.tool("peers",{"handle":box["handle"]})["peers"]
            targets = [p for p in peers if p["client"]=="claude"]
            assert len(targets)==1, "Claude registration not visible from Codex"
            test["target"] = targets[0]["id"]
            msg = api.tool("send",{"handle":box["handle"],"to":test["target"],"text":"puente-ping"})
            test["mid"] = msg["id"]
            return ("inbox",{"handle":test["handle"]})
        if index == 1:
            assert "puente-ping" in body, "Claude Code did not see the Codex test message"
            return ("ack",{"handle":test["handle"],"ids":[test["mid"]]})
        if index == 2:
            receipt = api.tool("receipt",{"handle":box["handle"],"id":test["mid"]})
            assert receipt["pending"]==0, "Claude Code did not acknowledge"
            return ("send",{"handle":test["handle"],"reply_to":test["mid"],"text":"puente-pong"})
        if index == 3:
            answer = api.tool("inbox",{"handle":box["handle"]})["messages"]
            assert len(answer)==1 and answer[0]["from"]==test["target"], "Unexpected sender"
            assert answer[0]["reply_to"]==test["mid"] and answer[0]["text"]=="puente-pong"
            api.tool("ack",{"handle":box["handle"],"ids":[answer[0]["id"]]})
            test["passed"]=True
        return None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):
            pass

        def do_POST(self):
            if self.headers.get("x-api-key")!=auth or not self.path.startswith("/v1/messages"):
                self.send_error(404)
                return
            size = int(self.headers.get("Content-Length",0))
            if not 0<size<=2_097_152:
                self.send_error(400)
                return
            request = json.loads(self.rfile.read(size))
            if "count_tokens" in self.path:
                self.send_response(200)
                self.send_header("Content-Type","application/json")
                self.end_headers()
                self.wfile.write(b'{"input_tokens":20}')
                return
            try:
                reply = respond(request)
            except Exception as exc:
                test["failed"] = str(exc)
                reply = None
            eventid = secrets.token_hex(10)
            usage = {"input_tokens":10,"output_tokens":5}
            msg = {"id":"msg_"+eventid, "type":"message", "role":"assistant",
                   "model":request.get("model","sonnet"),"usage":usage,
                   "content":[], "stop_reason":None, "stop_sequence":None}
            stop = "tool_use" if reply else "end_turn"
            if reply:
                block = {"type":"tool_use","id":"toolu_"+eventid,"name":prefix+reply[0],"input":{}}
                delta = {"type":"input_json_delta","partial_json":json.dumps(reply[1])}
                filled = block | {"input":reply[1]}
            else:
                block = {"type":"text","text":""}
                delta = {"type":"text_delta","text":"ok"}
                filled = block | {"text":"ok"}
            if request.get("stream"):
                events = [
                    ("message_start",{"message":msg}),
                    ("content_block_start",{"index":0,"content_block":block}),
                    ("content_block_delta",{"index":0,"delta":delta}),
                    ("content_block_stop",{"index":0}),
                    ("message_delta",{"delta":{"stop_reason":stop,"stop_sequence":None},"usage":usage}),
                    ("message_stop",{}),
                ]
                content = "".join(f"event: {key}\ndata: "+json.dumps({"type":key,**value})+"\n\n"
                                  for key,value in events).encode()
                kind = "text/event-stream"
            else:
                content = json.dumps(msg | {"content":[filled],"stop_reason":stop}).encode()
                kind = "application/json"
            self.send_response(200)
            self.send_header("Content-Type",kind)
            self.send_header("Content-Length",str(len(content)))
            self.end_headers()
            self.wfile.write(content)

    settings = temp/"test-settings.json"
    hook = command[:-3]+["hook","--client","claude"]
    if os.name=="nt":
        cmd = subprocess.list2cmdline(hook)
    else:
        import shlex
        cmd = shlex.join(hook)
    settings.write_text(json.dumps({"hooks":{e:[{"hooks":[{"type":"command","command":cmd}]}]
                        for e in ("SessionStart","PostToolUse","SessionEnd")}}),encoding="utf-8")
    config = temp/"test-mcp.json"
    config.write_text(json.dumps({"mcpServers":{"puente":{"command":command[0],"args":command[1:],
        "env":{"PUENTE_HOME":str(temp/"mail")}}}}),encoding="utf-8")
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        env.update(ANTHROPIC_API_KEY=auth,ANTHROPIC_BASE_URL="http://127.0.0.1:"+str(server.server_port),
                   ENABLE_TOOL_SEARCH="false",NO_PROXY="127.0.0.1,localhost",CLAUDE_CODE_DISABLE_1M_CONTEXT="1")
        try:
            proc = subprocess.run([binary,"-p",topic,"--no-session-persistence","--tools","",
                "--allowedTools",prefix+"inbox",prefix+"ack",prefix+"send","--strict-mcp-config",
                "--mcp-config",str(config),"--settings",str(settings),"--debug-file",str(temp/"fixture-debug.log"),
                "--max-turns","5","--model","sonnet"],
                cwd=temp,env=env,input="",text=True,encoding="utf-8",errors="replace",
                capture_output=True,timeout=40)
        finally:
            server.shutdown()
            thread.join(3)
    print("  Claude <-> Codex",proc.returncode,"steps",test["step"],"roundtrip",bool(test.get("passed")))
    if "failed" in test:
        debug = temp/"fixture-debug.log"
        if debug.exists():
            lines = [line[:185] for line in debug.read_text("utf-8",errors="replace").splitlines()
                     if "hook" in line.lower() and any(k in line.lower() for k in (
                        "error","failed","sessionstart","hook output"," hook command","exit code","stdin","stderr"))]
            for line in lines[:20]:
                print("    ",re.sub(r"(local-[0-9a-f]{48}|p_[\w-]{32})","[redacted]",line))
        raise AssertionError(test["failed"])
    if not test.get("passed"):
        safe = re.sub(r"(local-[0-9a-f]{48}|p_[\w-]{32})","[redacted]",proc.stderr+" "+proc.stdout)
        raise AssertionError(safe[:350])


def fixture_command(client, temp, binary, env, endpoint, auth):
    """Configure only the local test endpoint in a fresh, credential-free client profile."""
    if client == "kimi-code":
        env["KIMI_CODE_HOME"]=str(temp/".kimi-code")
        env["PUENTE_TEST_KEY"]=auth
        path=temp/".kimi-code/config.toml"
        settings=('default_model = "fixture"\n[providers.puentetest]\ntype = "openai"\n'
                  'api_key_env = "PUENTE_TEST_KEY"\nbase_url = "'+endpoint+'"\n'
                  '[models.fixture]\nprovider = "puentetest"\nmodel = "fixture"\nmax_context_size = 128000\n')
        path.write_text(settings + path.read_text("utf-8"),encoding="utf-8")
        return [binary,"--model","fixture","-p","fixture"]
    if client == "deepseek-harness":
        env["DSH_HOME"]=str(temp/".dsh")
        env["PUENTE_TEST_KEY"]=auth
        path=temp/".dsh/cordis.patch.yml"
        local_model="""- id: agent-default-model
  name: '@deepseek-ai/dsh-agent-default-model'
  config:
    provider: puentetest
    model: fixture
- insert:
    - id: llm-pi-ai-puentetest
      name: '@deepseek-ai/dsh-llm-pi-ai/provider'
      config:
        provider: puentetest
        displayName: Fixture
        apiKeyEnv: PUENTE_TEST_KEY
        api: openai-completions
        baseURL: """+endpoint+"""
        models:
          - id: fixture
"""
        path.write_text(path.read_text("utf-8")+local_model,encoding="utf-8")
        command=[binary,"--profile","headless"]
        probe=subprocess.run([*command,"--dump-config"],cwd=temp/"work",env=env,input="",text=True,
                             encoding="utf-8",errors="replace",capture_output=True,timeout=35)
        assert not probe.returncode and endpoint in probe.stdout and "model: fixture" in probe.stdout
        assert re.search(r"- id: agent-default-model.{1,140}?provider: puentetest",probe.stdout,flags=re.S)
        assert probe.stdout.count("mcp-puente")==1 and "@deepseek-ai/dsh-mcp-client" in probe.stdout
        return [*command,"--json","fixture"]
    path = temp/".config/opencode/opencode.json"
    cfg=json.loads(path.read_bytes())
    common={"name":"Puente test","models":{"fixture":{"name":"fixture"}}}
    command=[binary,"run","--print-logs","--model","puentetest/fixture","--format","json"]
    if client=="opencode2":
        # A cold v2 "mcp list --standalone" can return before the plugins finish loading.
        # A real run waits for the tools and validates what the conversation actually receives.
        env["PUENTE_TEST_KEY"]=auth
        env.pop("OPENCODE_DISABLE_DEFAULT_PLUGINS",None)
        cfg["providers"]={"puentetest":common | {"package":"@opencode/ai/providers/openai-compatible",
            "settings":{"baseURL":endpoint},"env":["PUENTE_TEST_KEY"]}}
        command+=["--standalone","--title","Puente"]
    else:
        cfg["enabled_providers"] = ["puentetest"]
        cfg["provider"] = {"puentetest":common | {"npm":"@ai-sdk/openai-compatible",
            "options":{"baseURL":endpoint,"apiKey":auth}}}
    path.write_text(json.dumps(cfg),encoding="utf-8")
    return [*command,"fixture"]


def provider_context(temp, binary, env, installer, client):
    """Check client startup and MCP discovery with a local Chat Completions test double."""
    auth = "local-" + secrets.token_hex(24)
    test = {"seen":0,"notice":False,"tools":0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):
            pass

        def do_POST(self):
            if self.headers.get("authorization") != "Bearer "+auth or "/chat/completions" not in self.path:
                self.send_error(404)
                return
            size = int(self.headers.get("Content-Length",0))
            if not 0<size<=2_097_152:
                self.send_error(400)
                return
            request = json.loads(self.rfile.read(size))
            test["seen"] += 1
            if re.search(r"handle privado p_[A-Za-z0-9_-]{32}",json.dumps(request.get("messages",[]))):
                test["notice"]=True
            test["tools"] = max(test["tools"],sum("puente" in t.get("function",{}).get("name","")
                                                 for t in request.get("tools",[])))
            base = {"id":"chatcmpl-puente","model":"fixture","created":1800000000}
            if request.get("stream"):
                base["object"]="chat.completion.chunk"
                chunks = [base | {"choices":[{"index":0,"delta":{"role":"assistant","content":"ok"},"finish_reason":None}]},
                          base | {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}]
                content = ("".join("data: "+json.dumps(x)+"\n\n" for x in chunks)+"data: [DONE]\n\n").encode()
                kind = "text/event-stream"
            else:
                base["object"]="chat.completion"
                content = json.dumps(base | {"choices":[{"index":0,"message":{"role":"assistant","content":"ok"},
                                                         "finish_reason":"stop"}]}).encode()
                kind = "application/json"
            self.send_response(200)
            self.send_header("Content-Type",kind)
            self.send_header("Content-Length",str(len(content)))
            self.end_headers()
            self.wfile.write(content)

    target="opencode" if client=="opencode2" else client
    installer.plan([target],hooks=True).apply()
    env["PUENTE_HOME"] = installer.env["PUENTE_HOME"]
    work=temp/"work"
    work.mkdir()
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            endpoint="http://127.0.0.1:"+str(server.server_port)+"/v1"
            command=fixture_command(client,temp,binary,env,endpoint,auth)
            proc = subprocess.run(command,cwd=work,env=env,input="",text=True,encoding="utf-8",errors="replace",
                                  capture_output=True,timeout=180)
        finally:
            server.shutdown()
            thread.join(3)
    print("  Client",client,proc.returncode,test)
    notice_expected=client!="deepseek-harness"
    if proc.returncode or test["tools"]!=8 or (notice_expected and not test["notice"]):
        problem = re.sub(r"(local-[0-9a-f]{48}|p_[\w-]{32})","[redacted]",proc.stderr+" "+proc.stdout)
        for line in problem.splitlines()[-12:]:
            print("  ",line[:210])
        raise AssertionError("The host did not receive the expected tools or notice")
    return True
