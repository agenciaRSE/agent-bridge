"""Terminal and JSON adapters for Puente."""
import argparse
from datetime import datetime
import json
import os
import sqlite3
import sys

from . import __version__
from .identity import hook, local_identity
from .idle import MAX_WAIT
from .mail import Error, Mail, check, scope, UNSAFE


def parser():
    top = argparse.ArgumentParser(prog="puente", allow_abbrev=False,
        description="Mensajes entre sesiones del mismo proyecto en este equipo.",
        epilog="Ejemplos: puente list  |  puente send codex «Aviso»  |  puente inbox  |  puente watch")
    top.add_argument("-V","--version",action="version",version="Puente "+__version__)
    group = top.add_mutually_exclusive_group()
    group.add_argument("--room",metavar="SALA",help="sala compartida entre carpetas")
    group.add_argument("--project",metavar="RUTA",help="carpeta del proyecto, por defecto la actual")
    top.add_argument("--client",help="nombre de la aplicación")
    top.add_argument("--session",help="clave de sesión estable cuando el cliente no identifica el hilo")
    top.add_argument("--json",action="store_true",help="resultado JSON UTF-8")
    subs = top.add_subparsers(dest="action",metavar="orden")
    def add(name,help):
        child = subs.add_parser(name,help=help,description=help,allow_abbrev=False)
        child.add_argument("--json",action="store_true",default=argparse.SUPPRESS,help=argparse.SUPPRESS)
        return child
    join = add("join","conectar y elegir un nombre")
    join.add_argument("--name",help="nombre visible en la lista")
    peers = add("list","ver sesiones, pendientes y reservas del proyecto")
    peers.add_argument("--all",action="store_true",help="incluir sesiones inactivas")
    add("rooms","ver proyectos y salas con sesiones activas")
    add("doctor","verificar la instalación y probar un buzón temporal")
    for action,desc in [("send","enviar por @id o nombre"),("reply","responder al remitente de un mensaje"),
                        ("broadcast","avisar a las demás sesiones activas del proyecto")]:
        p = add(action,desc)
        if action == "send":
            p.add_argument("to",help="dirección pública @id o nombre único")
        if action == "reply":
            p.add_argument("reply_to",type=int,metavar="ID")
        p.add_argument("text",metavar="TEXTO",help="texto entre comillas o - para leer de la entrada estándar")
        p.add_argument("--key",help="clave única para reintentos del mismo envío")
    for action,desc in [("inbox","leer pendientes sin confirmarlos"),("watch","escuchar en esta terminal hasta Ctrl+C")]:
        p = add(action,desc)
        p.add_argument("--after",type=int,default=0,help="solo mensajes posteriores al ID")
        p.add_argument("--limit",type=int,default=20,help="tamaño de página de 1 a 100")
        if action == "inbox":
            p.add_argument("--history",action="store_true",help="incluir los ya confirmados")
            p.add_argument("--timeout",type=int,default=0,help="esperar hasta 300 segundos")
    wait = add("wait","esperar en reposo hasta que llegue un mensaje nuevo y salir")
    wait.add_argument("--timeout",type=int,default=MAX_WAIT,help="espera máxima en segundos")
    add("ack","confirmar mensajes atendidos").add_argument("ids",type=int,nargs="+",metavar="ID")
    add("receipt","ver quién ha confirmado un envío").add_argument("id",type=int,metavar="ID")
    for action,desc in [("claim","reservar archivos o etiquetas"),("release","liberar reservas propias")]:
        p = add(action,desc)
        p.add_argument("resources",nargs="+",metavar="RECURSO")
        if action == "claim":
            p.add_argument("--ttl",type=int,default=900,help="duración de 30 a 14400 segundos")
    add("leave","cerrar presencia y liberar reservas")
    launch = add("run","abrir un cliente de terminal con un buzón propio hasta que cierre")
    launch.add_argument("--name",help="nombre visible en la lista")
    launch.add_argument("program",nargs=argparse.REMAINDER,metavar="-- PROGRAMA [ARGUMENTOS]")
    add("tools","exportar el catálogo JSON de funciones para agentes con API")
    for k,desc in [("call","ejecutar una función de Puente recibida como JSON por stdin"),
                   ("mcp","iniciar el servidor local MCP por stdio"),("hook","recibir un evento de sesión")]:
        command = add(k,desc)
        command.add_argument("--client",default=argparse.SUPPRESS,help="aplicación que invoca Puente")
        if k == "hook":
            command.add_argument("--idle",action="store_true",help=argparse.SUPPRESS)
    return top


def date(seconds):
    return datetime.fromtimestamp(seconds).strftime("%d/%m %H:%M")


def present(data, machine=False):
    if machine:
        print(json.dumps(data, ensure_ascii=False, separators=(",",":")), flush=True)
        return
    lines = []
    if "self_test" in data:
        state = {"new":"sin mensajes todavía","ok":"correcto","error":"revisar"}
        lines.append("Puente "+data["version"]+"   ·   Buzón "+state[data["state"]])
        lines.append("Prueba local de envío y confirmación: "+("correcta" if data["self_test"] else "fallida"))
        for client,ok in data["clients"].items():
            lines.append(f"  {client}  ·  "+("configurado" if ok else "revisar configuración"))
        if "codex" in data["clients"]:
            lines.append("Codex permite revisar los avisos automáticos en /hooks.")
    elif "peers" in data:
        lines.append(f"{data['project']}   ·   {data['name']} {data['id']}   ·   {data['pending']} pendientes")
        for peer in data["peers"]:
            state = "activa" if peer["active"] else "inactiva"
            if peer.get("listening"):
                state = "a la escucha"
            lines.append(f"  {peer['id']}  {peer['name']}  ({peer['client']}, {state}, {date(peer['seen'])})")
        if not data["peers"]:
            lines.append("  Sin otras sesiones visibles. Usa «puente list --all» para ver inactivas.")
        for claim in data["claims"]:
            lines.append(f"  {claim['resource']}  ·  {claim['owner']} hasta {date(claim['expires'])}")
        if data.get("pending"):
            lines.append("Lee con «puente inbox».")
    elif "rooms" in data:
        lines = [f"{r['project']}  ·  {r['active']} activas  ·  {date(r['seen'])}" for r in data["rooms"]]
        if not lines:
            lines = ["Sin proyectos activos."]
    elif "messages" in data:
        for msg in data["messages"]:
            reply = f"  ↪ #{msg['reply_to']}" if msg["reply_to"] else ""
            status = "confirmado" if msg["confirmed"] else "pendiente"
            lines.append(f"#{msg['id']}  {msg['name']} {msg['from']}  ·  {date(msg['created'])}  ·  {status}{reply}")
            lines.extend("  │ "+line for line in msg["text"].splitlines())
        if not lines:
            lines.append("Sin mensajes en esta consulta.")
        elif data["pending"]:
            lines.append("Para confirmar un mensaje recibido, usa «puente ack ID».")
    elif "recipients" in data:
        state = "Ya enviado" if data["duplicate"] else "En cola"
        lines.append(f"{state} #{data['id']} → "+", ".join(data["recipients"]))
    elif "deliveries" in data:
        for d in data["deliveries"]:
            status = "confirmado "+date(d["confirmed"]) if d["confirmed"] else "pendiente"
            lines.append(f"#{data['id']}  {d['recipient']}  ·  {status}")
    elif "resources" in data:
        lines.append(("Liberado" if data["released"] else "Reservado hasta "+date(data["expires"]))+
                     "  ·  "+", ".join(data["resources"]))
    elif "changed" in data:
        lines.append(f"Confirmaciones nuevas: {data['changed']}")
    elif "waited" in data:
        if data["pending"]:
            n = data["pending"]
            unit = "mensaje nuevo" if n == 1 else "mensajes nuevos"
            lines.append(f"Puente · {n} {unit} en {data['id']}. Consulta puente_inbox y confirma solo los atendidos.")
        else:
            lines.append(f"Sin mensajes nuevos en {data['id']}.")
    elif "closed" in data:
        lines.append(f"Sesión cerrada {data['closed']}.")
    if data.get("more"):
        lines.append("Hay más resultados.")
    print(UNSAFE.sub("�","\n".join(lines)),flush=True)


def function_call(client):
    from .api import dispatch
    buf = sys.stdin.buffer.read(1_048_577)
    check(len(buf) <= 1_048_576,"Petición demasiado grande.")
    try:
        msg = json.loads(buf)
        check(isinstance(msg,dict),"Se esperaba un objeto JSON.")
        if "function" in msg:
            check(msg.get("type") == "function" and isinstance(msg["function"], dict) and "name" not in msg,
                  "Se esperaba una única llamada de función.")
            msg = msg["function"]
        args = msg.get("arguments",{})
        if isinstance(args,str):
            args = json.loads(args)
    except (UnicodeError,json.JSONDecodeError,RecursionError) as ex:
        raise Error("JSON","Entrada JSON inválida.") from ex
    return dispatch(msg.get("name"),args,client or "api")


def command(args):
    action = args.action
    if action == "rooms":
        return Mail().rooms()
    if action == "tools":
        from .api import functions
        return functions()
    if action == "call":
        return function_call(args.client)
    db = Mail()
    handle = os.getenv("PUENTE_HANDLE")
    if handle:
        check(not any((args.session,args.room,args.project,args.client,getattr(args,"name",None))),
              "No mezcles PUENTE_HANDLE con parámetros de otra sesión.")
    else:
        client, native = local_identity(args.client,args.session)
        room = args.room or (os.getenv("PUENTE_ROOM") if not args.project else None)
        me = db.connect(scope(args.project,room),client,native,getattr(args,"name",None))
        handle = me["handle"]
    if action == "join":
        view = db.peers(handle)
        return view | (me if not os.getenv("PUENTE_HANDLE") else {"handle":handle})
    if action in (None,"list"):
        return db.peers(handle,getattr(args,"all",False))
    if action in ("send","broadcast","reply"):
        text = sys.stdin.buffer.read(32769).decode("utf-8-sig") if args.text == "-" else args.text
        target = "*" if action == "broadcast" else getattr(args,"to",None)
        return db.send(handle,text,to=target,reply_to=getattr(args,"reply_to",None),key=args.key)
    if action == "inbox":
        return db.inbox(handle,args.limit,args.after,args.history,args.timeout)
    if action == "wait":
        from .idle import wait_for_handle
        return wait_for_handle(db,handle,timeout=args.timeout)
    if action == "watch":
        if not args.json:
            print("Escuchando. Ctrl+C para terminar.", flush=True)
        cursor = args.after
        while True:
            batch = db.inbox(handle,args.limit,cursor,timeout=60)
            if batch["messages"]:
                cursor = batch["messages"][-1]["id"]
                present(batch,args.json)
    if action == "ack":
        return db.ack(handle,args.ids)
    if action == "receipt":
        return db.receipt(handle,args.id)
    if action in ("claim","release"):
        return db.reserve(handle,args.resources,ttl=getattr(args,"ttl",900),release=action=="release")
    if action == "leave":
        return db.leave(handle)
    raise Error("ACTION","Orden desconocida.")


def launch(args):
    """Explicit terminal-only launcher. No messages or model data become command arguments."""
    from pathlib import Path
    import secrets
    import subprocess
    parts = args.program[1:] if args.program[:1]==["--"] else args.program
    check(parts and parts[0],"Indica un programa después de --.")
    check(not args.json,"run conecta directamente la terminal del programa.")
    if os.name == "nt":
        from .windows import launcher
        parts = launcher(parts)
    db = Mail()
    client = args.client or Path(parts[0]).stem or "terminal"
    session = args.session or secrets.token_urlsafe(24)
    room = args.room or (os.getenv("PUENTE_ROOM") if not args.project else None)
    me = db.connect(scope(args.project,room),client,"custom:"+session,args.name)
    env = dict(os.environ, PUENTE_HOME=str(db.home), PUENTE_HANDLE=me["handle"])
    print(f"Puente · {me['name']} {me['id']} · {me['project']} · {me['pending']} pendientes",file=sys.stderr)
    try:
        try:
            proc = subprocess.Popen(parts,env=env)
        except OSError as ex:
            raise Error("PROGRAM","No se pudo iniciar el programa especificado.") from ex
        while True:
            try:
                code = proc.wait()
                return 128-code if code<0 else code
            except KeyboardInterrupt:
                # The foreground child receives Ctrl+C too. Do not close its mailbox
                # if the client treats the interrupt as "cancel this turn".
                if proc.poll() is not None:
                    return 130
    finally:
        db.leave(me["handle"])


def main():
    if os.name != "nt":
        os.umask(0o077)
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,"reconfigure"):
            stream.reconfigure(encoding="utf-8",errors="backslashreplace")
    if sys.argv[1:3] == ["hook","--client"] and len(sys.argv)==4:
        hook(sys.argv[3])
        return 0
    args = parser().parse_args()
    machine = args.json or args.action in ("tools","call")
    try:
        if args.action == "doctor":
            from .doctor import examine
            report = examine()
            present(report,machine)
            return 0 if report["ok"] else 1
        if args.action == "run":
            return launch(args)
        if args.action == "hook":
            return hook(args.client or "agent", idle=args.idle) or 0
        elif args.action == "mcp":
            from .mcp import serve
            serve(args.client or "mcp")
        else:
            present(command(args),machine)
        return 0
    except (KeyboardInterrupt,BrokenPipeError):
        return 130
    except (Error, OSError, UnicodeError, sqlite3.Error) as ex:
        if not isinstance(ex,Error):
            ex = Error("STORAGE", "Comprueba los permisos, la ruta del buzón y la codificación UTF-8.")
        if machine:
            present(ex.data(),True)
        else:
            print(str(ex), file=sys.stderr)
            if ex.details:
                print(json.dumps(ex.details,ensure_ascii=False),file=sys.stderr)
        return 2
