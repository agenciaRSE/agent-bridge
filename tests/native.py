"""Native client tests. Temporary profiles and a local deterministic test double. No model or login."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
from queue import Queue
import threading
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.dont_write_bytecode = True
from install import Installer, archive

APP = ROOT / "bridge.py"
PYTHON = Path(sys.executable).as_posix()
HOME = Path.home()
KIMI_PY = Path(os.getenv("APPDATA",HOME)) / "uv/tools/kimi-cli/Scripts/python.exe"


def clean_env(temp):
    env = {k:v for k,v in os.environ.items() if k.upper() in (
        "PATH","PATHEXT","SYSTEMROOT","SYSTEMDRIVE","COMSPEC","PROGRAMFILES","PROGRAMFILES(X86)",
        "WINDIR","USERNAME","USERDOMAIN","TEMP","TMP","OS","NUMBER_OF_PROCESSORS","PROCESSOR_ARCHITECTURE",
        "HOMEDRIVE","LANG","LC_ALL","PROGRAMDATA","PSMODULEPATH")}
    env.update(HOME=str(temp),USERPROFILE=str(temp),APPDATA=str(temp/"AppData/Roaming"),
        LOCALAPPDATA=str(temp/"AppData/Local"),XDG_CONFIG_HOME=str(temp/".config"),
        XDG_CACHE_HOME=str(temp/".cache"),XDG_DATA_HOME=str(temp/".local/share"),
        XDG_STATE_HOME=str(temp/".local/state"),PUENTE_HOME=str(temp/"mail"),
        CODEX_HOME=str(temp/".codex"),CLAUDE_CONFIG_DIR=str(temp/".claude"),
        OPENCODE_TEST_HOME=str(temp),OPENCODE_DISABLE_AUTOUPDATE="1",
        OPENCODE_DISABLE_MODELS_FETCH="1",OPENCODE_DISABLE_PROJECT_CONFIG="1",
        OPENCODE_DISABLE_DEFAULT_PLUGINS="1",CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        DISABLE_AUTOUPDATER="1",NO_COLOR="1",CI="1",PYTHONUTF8="1")
    return env


def argv(client):
    return [PYTHON, "-I", "-X", "utf8", APP.as_posix(), "mcp", "--client",client]


def write(path,content):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(content,encoding="utf-8")


def invoke(temp,args, timeout=30):
    try:
        res = subprocess.run(args,cwd=temp,env=clean_env(temp),capture_output=True,encoding="utf-8",
                             errors="replace",stdin=subprocess.DEVNULL,timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124,"TIMEOUT"
    text = re.sub(r"\x1b\[[\d;]*[a-zA-Z]","",res.stdout+"\n"+res.stderr)
    return res.returncode,text.strip()


def claude(temp,binary):
    rc,text = invoke(temp,[binary,"mcp","add","--scope","user","puente","-e","PUENTE_HOME="+str(temp/"mail"),"--",*argv("claude")])
    print("CLAUDE ADD",rc,text[:300])
    if rc:
        return False
    for p in (temp/".claude/.claude.json",temp/".claude.json"):
        if p.exists():
            obj = json.loads(p.read_bytes()).get("mcpServers",{}).get("puente",{})
            if obj:
                assert obj=={"type":"stdio","command":PYTHON,"args":argv("claude")[1:],"env":{"PUENTE_HOME":str(temp/"mail")}},list(obj)
                print("  config verified:",p.name)
    rc,text = invoke(temp,[binary,"mcp","get","puente"])
    print("CLAUDE GET",rc,text[:450])
    return not rc and ("connected" in text.lower() or "conectado" in text.lower())


def opencode(temp,binary):
    rc,version=invoke(temp,[binary,"--version"])
    if not rc and re.search(r"\bv?2\.\d+\.\d+",version):
        return opencode2(temp,binary)
    passed = []
    for mode in ("classic","nested"):
        path = temp/mode
        path.mkdir()
        server = {"type":"local","command":argv("opencode"),"environment":{"PUENTE_HOME":str(path/"mail")}}
        section = {"puente":server} if mode=="classic" else {"servers":{"puente":server | {"codemode":False}}}
        write(path/".config/opencode/opencode.json",json.dumps({"mcp":section}))
        rc,text = invoke(path,[binary,"mcp","list"])
        print("OPENCODE",mode,rc,text[:550])
        if rc == 0 and "puente" in text and "connected" in text.lower():
            passed.append(mode)
    print("OPENCODE accepted",passed)
    if passed:
        folder = temp/"e2e"
        folder.mkdir()
        return provider(folder,binary,"opencode")
    return False


def provider(temp,binary,client):
    sys.path.insert(0,str(ROOT/"tests"))
    from loopback import provider_context
    setup=Installer(temp,temp/"AppData/Local")
    return provider_context(temp,binary,clean_env(temp),setup,client)


def opencode2(temp,binary):
    return provider(temp,binary,"opencode2")


def kimi2(temp,binary):
    return provider(temp,binary,"kimi-code")


def dsh(temp,binary):
    return provider(temp,binary,"deepseek-harness")


class CodexRPC:
    """Open an empty local thread and call the MCP transport directly. No turn/start."""
    def __init__(self, temp, binary):
        self.temp = temp
        self.proc = subprocess.Popen([binary,"app-server","--listen","stdio://"],
            cwd=temp, env=clean_env(temp),stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,encoding="utf-8",text=True)
        self.messages = Queue()
        self.thread = threading.Thread(target=self.read,daemon=True)
        self.thread.start()
        self.seq = 0

    def read(self):
        for line in self.proc.stdout:
            self.messages.put(json.loads(line))
        self.messages.put({})

    def call(self, method, params, notify=False):
        self.seq += 1
        message = {"method":method,"params":params}
        if not notify:
            message["id"] = self.seq
        self.proc.stdin.write(json.dumps(message)+"\n")
        self.proc.stdin.flush()
        if not notify:
            while True:
                out = self.messages.get(timeout=15)
                if not out:
                    raise RuntimeError("app-server closed")
                if out.get("id")==self.seq:
                    if "error" in out:
                        raise ValueError(out["error"]["message"])
                    return out["result"]

    def connect(self):
        self.call("initialize",{"clientInfo":{"name":"puente_test","title":"Puente test","version":"1.0.0"},
                                 "capabilities":{"experimentalApi":True}})
        self.call("initialized",{},notify=True)
        result = self.call("thread/start",{"ephemeral":True,"cwd":str(self.temp)})
        self.id = result["thread"]["id"]
        tools = self.call("mcpServerStatus/list",{"threadId":self.id})
        print("  Codex transport:",[(t["name"],len(t["tools"])) for t in tools["data"] if t["name"]=="puente"])
        return self.tool("connect",{"name":"codex-test","cwd":str(self.temp)})

    def tool(self, name, args):
        value = self.call("mcpServer/tool/call",{"threadId":self.id,"server":"puente",
                           "tool":"puente_"+name,"arguments":args})
        if "content" not in value:
            print("  tool response fields", list(value))
            value = value["result"]
        return json.loads(value["content"][0]["text"])

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        self.thread.join(timeout=3)
        self.proc.stdout.close()


def codex(temp,binary):
    cmd,*args = argv("codex")
    cfg = "[mcp_servers.puente]\ncommand = "+json.dumps(cmd)+"\nargs = "+json.dumps(args)+"\n"
    cfg += "env = { PUENTE_HOME = " + json.dumps(str(temp / "mail")) + " }\n"
    tomllib.loads(cfg)
    write(temp/".codex/config.toml", cfg)
    rc,text = invoke(temp,[binary,"mcp","get","puente","--json"])
    print("CODEX GET",rc,text[:530])
    success = rc==0 and json.JSONDecoder().raw_decode(text)[0].get("name")=="puente"
    api = CodexRPC(temp,binary)
    try:
        box = api.connect()
        assert (temp/"mail/mail.sqlite3").is_file(), "External host did not pass the state directory"
        rc,text = invoke(temp,[*argv("terminal")[:-3],"--json","--session","smoke","send",box["id"],"ping"])
        assert rc == 0,text
        msg = api.tool("inbox",{"handle":box["handle"]})["messages"][0]
        assert msg["text"]=="ping"
        api.tool("ack",{"handle":box["handle"],"ids":[msg["id"]]})
        api.tool("send",{"handle":box["handle"],"reply_to":msg["id"],"text":"pong"})
        rc,text = invoke(temp,[*argv("terminal")[:-3],"--json","--session","smoke","inbox"])
        assert json.loads(text)["messages"][0]["text"]=="pong"
        print("  Codex MCP roundtrip: connect, inbox, ack and reply OK")
        if shutil.which("claude"):
            sys.path.insert(0,str(ROOT/"tests"))
            sys.dont_write_bytecode = True
            from loopback import exchange
            exchange(temp,shutil.which("claude"),clean_env(temp),argv("claude"),api,box)
    finally:
        api.close()
    return success


def kimi(temp,python):
    cmd,*args = argv("kimi")
    write(temp/".kimi/mcp.json",json.dumps({"mcpServers":{"puente":{"command":cmd,"args":args}}}))
    rc,text = invoke(temp,[str(python),"-I","-X","utf8",str(Path(__file__).resolve()),"sdk"])
    print("KIMI SDK",rc,text[-750:])
    return not rc


async def sdk():
    import importlib.metadata
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    print("mcp",importlib.metadata.version("mcp"))
    server = json.loads((Path.cwd()/".kimi/mcp.json").read_bytes())["mcpServers"]["puente"]
    async with stdio_client(StdioServerParameters(**server,env={"PUENTE_HOME":os.environ["PUENTE_HOME"]})) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert len(tools)>=8
            x = await session.call_tool("puente_connect",{"name":"prueba-kimi"})
            data = json.loads(x.content[0].text)
            assert not x.isError and data["client"]=="kimi"
            y = await session.call_tool("puente_peers",{"handle":data["handle"]})
            assert not y.isError
            print("connected",len(tools),"tools, connect + peers OK")


def shells(temp,python):
    setup = Installer(temp,temp/"AppData/Local")
    setup.plan([],hooks=False,rules=False).apply()
    env = clean_env(temp)
    env["PATH"] = str(temp/".local/bin")+os.pathsep+env["PATH"]
    env["PUENTE_SESSION"] = "terminal"
    shells = []
    if os.name=="nt":
        shells += [["powershell.exe","-NoProfile","-NonInteractive","-Command","puente join --json"],
                   ["cmd.exe","/d","/c","puente join --json"]]
        gitbash = Path(os.environ["ProgramFiles"])/"Git/bin/bash.exe"
        if gitbash.exists():
            shells += [[str(gitbash),"--noprofile","--norc","-c","puente join --json"]]
    else:
        shells = [["/bin/sh","-c","puente join --json"]]
    keys = set()
    for shell in shells:
        res = subprocess.run(shell,env=env,cwd=temp,capture_output=True,encoding="utf-8",errors="replace",timeout=15)
        print("  shell",Path(shell[0]).name,"exit",res.returncode)
        assert not res.returncode,res.stderr[:350]
        keys.add(json.loads(res.stdout.strip())["id"])
    assert len(keys)==1
    print("  shell agreement OK")
    env.pop("PUENTE_SESSION")
    for shell in shells:
        pair = shell[:-1] + ["puente join --json" + (" & " if "cmd.exe" in shell else " ; ") + "puente list --json"]
        result = subprocess.run(pair,env=env,cwd=temp,capture_output=True,encoding="utf-8",errors="replace",timeout=15)
        assert not result.returncode,result.stderr[:200]
        boxes = [json.loads(line)["id"] for line in result.stdout.splitlines() if line.startswith("{")]
        print("  automatic session",shell[0],"results",len(boxes),"addresses",len(set(boxes)))
        assert len(boxes)==2 and len(set(boxes))==1, "The same shell did not keep its address"
    return True


@contextmanager
def temporary_profile():
    profile=tempfile.TemporaryDirectory(prefix="Puente native ")
    try:
        yield profile.name
    finally:
        # Electron can release its native addon cache just after the CLI child exits.
        deadline=time.monotonic()+8
        while True:
            try:
                profile.cleanup()
                break
            except OSError as exc:
                if getattr(exc,"winerror",None) not in (5,32,145) or time.monotonic()>=deadline:
                    raise
                time.sleep(0.2)


def run():
    global APP
    passed = True
    targets = [(shells,PYTHON),(claude,shutil.which("claude")),(codex,shutil.which("codex")),
               (opencode,shutil.which("opencode.cmd" if os.name=="nt" else "opencode")),
               (opencode2,shutil.which("opencode2")),
               (kimi, KIMI_PY if KIMI_PY.is_file() else None),
               (kimi2,shutil.which("kimi2")),(dsh,shutil.which("dsh"))]
    for fn,binary in targets:
        if len(sys.argv)>1 and fn.__name__ not in sys.argv[1:]:
            continue
        if not binary:
            print(fn.__name__,"not installed")
            continue
        with temporary_profile() as tmp:
            try:
                APP = Path(tmp)/"puente.pyz"
                APP.write_bytes(archive(Path(tmp)/"mail"))
                if not fn(Path(tmp),binary):
                    passed=False
            except Exception as exc:
                passed=False
                print(fn.__name__,"failed",str(exc)[:240])
    return int(not passed)


if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8",line_buffering=True)
    if sys.argv[1:]==["sdk"]:
        import asyncio
        asyncio.run(sdk())
    else:
        sys.exit(run())
