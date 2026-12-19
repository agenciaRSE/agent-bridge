"""MCP stdio server with legacy handshake and per-request 2026-07-28 support."""
import json
import sqlite3
import sys
import threading

from . import __version__
from .api import INSTRUCTIONS, TOOLS, dispatch
from .mail import Error

LEGACY = ("2025-11-25","2025-06-18","2025-03-26","2024-11-05")
MODERN = "2026-07-28"
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
INFO = {"name":"puente","version":__version__}
CAPS = {"tools":{}}
CACHE = {"ttlMs":300000,"cacheScope":"public"}
MAX_LINE = 1024 * 1024


def rpc_error(code, message, data=None):
    value = {"code":code, "message":message}
    if data is not None:
        value["data"] = data
    return {"error":value}


def result(obj, modern):
    return {"result": ({"resultType":"complete"} if modern else {}) | obj}


def invoke(method, params, client, cancel=None):
    if not isinstance(params,dict) or not isinstance(params.get("_meta",{}),dict):
        return rpc_error(-32602, "Invalid parameters")
    meta = params.get("_meta",{})
    version = meta.get(VERSION_KEY)
    modern = version is not None or method == "server/discover"
    if version is not None and version != MODERN:
        return rpc_error(-32022, "Unsupported protocol version",
                         {"supported":[MODERN,*LEGACY],"requested":version})
    if method == "server/discover":
        return result({"supportedVersions":[MODERN,*LEGACY], "capabilities":CAPS,
                       "_meta":{"io.modelcontextprotocol/serverInfo":INFO},
                       "instructions":INSTRUCTIONS, **CACHE},True)
    if method == "initialize":
        requested = params.get("protocolVersion")
        return result({"serverInfo":INFO,"capabilities":CAPS, "instructions":INSTRUCTIONS,
                       "protocolVersion":requested if requested in LEGACY else LEGACY[0]},False)
    if method == "ping":
        return result({},modern)
    if method == "tools/list":
        return result({"tools":[{"name":k,**v} for k,v in TOOLS.items()],
                       **(CACHE if modern else {})},modern)
    if method != "tools/call":
        return rpc_error(-32601, "Method not found")
    name = params.get("name")
    if not isinstance(name,str) or name not in TOOLS:
        return rpc_error(-32602, "Unknown tool")
    try:
        value = dispatch(name,params.get("arguments",{}),client,meta,cancel)
    except Error as ex:
        value = ex.data()
    except (OSError, sqlite3.Error, RuntimeError, UnicodeError):
        value = Error("STORAGE", "Buzón no disponible. Revisa la ruta y los permisos locales.").data()
    return result({"content":[{"type":"text","text":json.dumps(value,ensure_ascii=False,separators=(",",":"))}],
                   "isError":"error" in value},modern)


def valid_id(value):
    return type(value) in (str,int)


def serve(client):
    """Only waits run in separate threads. No mailbox, socket or task is created at discovery."""
    lock = threading.Lock()
    pending = {}

    def send(rid, response):
        msg = {"jsonrpc":"2.0", "id":rid, **response}
        line = json.dumps(msg,ensure_ascii=True,separators=(",",":")).encode("ascii") + b"\n"
        with lock:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()

    def handle(rid,method,params,cancel=None):
        try:
            response = invoke(method,params,client,cancel)
        except Exception:
            # Protocol diagnostics must never dump prompts, filesystem paths or env.
            response = rpc_error(-32603, "Internal error")
        if cancel is None or not cancel.is_set():
            send(rid, response)
        if cancel is not None:
            with lock:
                pending.pop(rid,None)

    def receive(line):
        try:
            msg = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            send(None,rpc_error(-32700,"Parse error"))
            return
        if not isinstance(msg,dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"),str):
            send(None,rpc_error(-32600,"Invalid request"))
            return
        method = msg["method"]
        params = msg.get("params",{})
        if "id" not in msg:
            if method == "notifications/cancelled" and isinstance(params,dict):
                target = params.get("requestId")
                if valid_id(target):
                    with lock:
                        if target in pending:
                            pending[target][0].set()
            return
        rid = msg["id"]
        if not valid_id(rid):
            send(None,rpc_error(-32600,"Invalid request ID"))
            return
        if rid in pending:
            send(rid,rpc_error(-32600,"Duplicate request ID"))
            return
        if (method == "tools/call" and isinstance(params,dict) and params.get("name") == "puente_inbox"
            and isinstance(params.get("arguments"),dict) and params["arguments"].get("timeout")):
            if len(pending) >= 8:
                send(rid,rpc_error(-32603,"Too many concurrent waits"))
                return
            cancel = threading.Event()
            worker = threading.Thread(target=handle,args=(rid,method,params,cancel))
            with lock:
                pending[rid] = (cancel,worker)
            worker.start()
        else:
            handle(rid,method,params)

    try:
        while line := sys.stdin.buffer.readline(MAX_LINE+1):
            if len(line)>MAX_LINE:
                while line and not line.endswith(b"\n"):
                    line = sys.stdin.buffer.readline(MAX_LINE+1)
                send(None,rpc_error(-32600,"Request too large"))
            elif line.strip():
                receive(line)
    finally:
        with lock:
            waiting = list(pending.values())
            for cancel,_ in waiting:
                cancel.set()
        for _,worker in waiting:
            worker.join()
