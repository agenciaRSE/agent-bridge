"""Read-only wiring checks. The functional probe always uses a fresh temporary database."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import tomllib

from . import __version__
from .mail import Mail, home_dir, scope


def client_files(home,local,windows):
    warp_cli = (local/"warp/Warp/config/cli/.mcp.json" if windows else
                home/(".warp_cli/.mcp.json" if sys.platform=="darwin" else ".config/warp-terminal/cli/.mcp.json"))
    return {
        "agy": home/".gemini/config/mcp_config.json",
        "claude": home/".claude.json",
        "codex": home/".codex/config.toml",
        "opencode": home/".config/opencode/opencode.json",
        "deepseek": home/".deepseek/mcp.json",
        "deepseek-harness": home/".dsh/cordis.patch.yml",
        "kimi": home/".kimi/mcp.json",
        "kimi-code": home/".kimi-code/mcp.json",
        "warp": home/".warp/.mcp.json",
        "warp-cli": warp_cli,
    }


def configured(path,client,app):
    if client == "opencode" and not path.exists():
        path = path.with_suffix(".jsonc")
    text = path.read_text("utf-8-sig")
    if client == "deepseek-harness":
        sample = app.with_name("deepseek-harness.yaml").read_text("utf-8")
        return (sample.startswith("- insert:\n    - id: mcp-puente\n") and text.count(sample)==1
                and app.is_file() and json.dumps(app.as_posix()) in sample
                and json.dumps(str(home_dir())) in sample and json.dumps(Path(sys.executable).as_posix()) in sample)
    if client == "codex":
        cfg = tomllib.loads(text)["mcp_servers"]["puente"]
        if not cfg.get("enabled",True):
            return False
    elif client == "opencode":
        mcp = json.loads(text)["mcp"]
        entry = mcp.get("servers",mcp)["puente"]
        if entry.get("disabled") or not entry.get("enabled",True):
            return False
        command,*args = entry["command"]
        cfg = {"command":command,"args":args,"env":entry["environment"]}
    else:
        doc = json.loads(text)
        cfg = doc.get("mcpServers",doc.get("servers",{}))["puente"]
        if not cfg.get("enabled",True):
            return False
    key = "kimi" if client=="kimi-code" else client
    return (Path(cfg["command"]).is_file() and app.is_file()
            and cfg["args"]==["-I","-X","utf8",app.as_posix(),"mcp","--client",key]
            and Path(cfg["env"]["PUENTE_HOME"])==home_dir())


def examine():
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA",home/"AppData/Local")) if os.name=="nt" else home/".local/share"
    base = local/"Puente"
    if Path(sys.argv[0]).name=="puente.pyz":
        base = Path(sys.argv[0]).resolve().parent.parent
    manifest = base/"install.json"
    app = base/"app/puente.pyz"
    checks = {}
    if manifest.is_file():
        cfg = json.loads(manifest.read_bytes())
        paths = client_files(home,local,os.name=="nt")
        if "warp-cli" in cfg["clients"] and (local/"warp/Warp/config/cli/.mcp.json").exists():
            paths["warp-cli"] = local/"warp/Warp/config/cli/.mcp.json"
        for client in cfg["clients"]:
            try:
                checks[client] = configured(paths[client],client,app)
            except (OSError,ValueError,TypeError,KeyError,AttributeError):
                checks[client] = False
    file = home_dir()/"mail.sqlite3"
    state = "new"
    if file.exists():
        db = sqlite3.connect(file.as_uri()+"?mode=ro",uri=True,timeout=2)
        try:
            state = "ok" if db.execute("PRAGMA quick_check(1)").fetchone()[0]=="ok" else "error"
        finally:
            db.close()
    with tempfile.TemporaryDirectory(prefix="puente-doctor-") as tmp:
        probe = Mail(tmp)
        a,b = (probe.connect(scope(room="test"),"test",uid) for uid in ("a","b"))
        mid = probe.send(a["handle"],"local",to=b["id"])["id"]
        received = probe.inbox(b["handle"])["messages"]
        probe.ack(b["handle"],[mid])
        ok = received[0]["text"]=="local" and probe.receipt(a["handle"],mid)["pending"]==0
    return {"version":__version__,"state":state,"self_test":ok,"clients":checks,
            "ok":ok and all(checks.values()) and state!="error"}
