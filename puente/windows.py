"""Identify the shell behind a short-lived Windows batch launcher."""
import ctypes
from ctypes import wintypes as w
import os


def launcher(parts):
    """Resolve Windows CLI shims from PATH without consulting an implicit project directory."""
    from pathlib import Path
    from .mail import check
    program = parts[0]
    if os.path.dirname(program):
        candidates = [Path(program)]
    else:
        candidates = [Path(folder.strip('"'))/program for folder in os.get_exec_path()
                      if os.path.isabs(folder.strip('"'))]
    types = (".com",".exe",".bat",".cmd")
    extensions = ("",) if Path(program).suffix.lower() in types else types
    target = next((path for item in candidates for ext in extensions
                   if (path := Path(str(item)+ext)).is_file()),None)
    check(target is not None, "Programa no encontrado en PATH.", "PROGRAM")
    args = [str(target.absolute()),*parts[1:]]
    if target.suffix.lower() in (".cmd",".bat"):
        # Windows starts batch files through its command processor even when shell=False.
        # Avoid expansions and operators. Use the underlying .exe for complex arguments.
        check(not any(c in arg for arg in args for c in '%!&|<>^"\r\n')
              and not any(c in arg for arg in args[1:] for c in "()"),
              "Para esos caracteres, invoca el ejecutable directamente en lugar del archivo por lotes.",
              "PROGRAM")
    return args


class ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("size",w.DWORD),("usage",w.DWORD),("pid",w.DWORD),("heap",ctypes.c_size_t),
        ("module",w.DWORD),("threads",w.DWORD),("parent",w.DWORD),("priority",w.LONG),
        ("flags",w.DWORD),("executable",w.WCHAR*260),
    ]


def shell_identity():
    kernel = ctypes.WinDLL("kernel32")

    def function(name,result,*args):
        f = getattr(kernel,name)
        f.argtypes,f.restype = args,result
        return f

    snapshot = function("CreateToolhelp32Snapshot",w.HANDLE,w.DWORD,w.DWORD)
    first = function("Process32FirstW",w.BOOL,w.HANDLE,ctypes.POINTER(ProcessEntry))
    next_entry = function("Process32NextW",w.BOOL,w.HANDLE,ctypes.POINTER(ProcessEntry))
    close = function("CloseHandle",w.BOOL,w.HANDLE)
    open_process = function("OpenProcess",w.HANDLE,w.DWORD,w.BOOL,w.DWORD)
    times = function("GetProcessTimes",w.BOOL,w.HANDLE,*([ctypes.POINTER(w.FILETIME)]*4))

    pid = os.getppid()
    # Query only the two ancestors involved in launching us. No command lines.
    snap = snapshot(0x00000002,0)
    if snap and snap != w.HANDLE(-1).value:
        try:
            def lookup(target):
                entry = ProcessEntry()
                entry.size = ctypes.sizeof(entry)
                ok = first(snap,ctypes.byref(entry))
                while ok:
                    if entry.pid == target:
                        return entry.executable.lower(),entry.parent
                    ok = next_entry(snap,ctypes.byref(entry))
                return "",0

            name,parent = lookup(pid)
            if name in ("cmd.exe","sh.exe","bash.exe") and parent:
                outer,_ = lookup(parent)
                if outer in ("pwsh.exe","powershell.exe","bash.exe","zsh.exe","nu.exe","sh.exe"):
                    pid = parent
        finally:
            close(snap)

    # Avoid inheriting old mailboxes when a PID is reused by Windows.
    handle = open_process(0x1000,False,pid)
    if handle:
        try:
            stamps = [w.FILETIME() for _ in range(4)]
            if times(handle,*(ctypes.byref(v) for v in stamps)):
                stamp = (stamps[0].dwHighDateTime << 32) + stamps[0].dwLowDateTime
                return f"shell:{pid}:{stamp}"
        finally:
            close(handle)
    window = function("GetConsoleWindow",w.HWND)
    if hwnd := window():
        return f"winconsole:{hwnd}"
    return f"shell:{pid}"
