"""Full paths for the operating-system tools this app starts.

A bare "netsh" or "powershell" is looked up the way Windows CreateProcess /
ShellExecute look it up: the program's own folder and the CURRENT folder come
before System32. A file called netsh.exe or powershell.exe dropped into either
would run instead of the real one -- and two of these calls run elevated
(lanaccess.py asks UAC for "runas"), so a planted copy would be handed
administrator rights. Naming the real file closes that (CWE-426/427).

Unknown or missing tools fall back to the bare name, so a machine laid out
differently keeps working exactly as it did before rather than breaking.
"""
from __future__ import annotations

import os
from pathlib import Path

_WIN_SUBDIRS = {
    "powershell": ("WindowsPowerShell", "v1.0"),
}

_POSIX_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")


def sysexe(name: str) -> str:
    """The absolute path of an OS tool, or `name` itself if it is not found."""
    if os.name == "nt":
        root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
        exe = name if name.lower().endswith(".exe") else name + ".exe"
        p = Path(root, "System32", *_WIN_SUBDIRS.get(name.lower(), ()), exe)
        return str(p) if p.is_file() else name
    for d in _POSIX_DIRS:
        p = Path(d, name)
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return name
