"""OS tools are started by full path, never by a bare name (CWE-426/427)."""
import os
import re
from pathlib import Path

from app.sysexe import sysexe

APP = Path(__file__).resolve().parents[1] / "app"
TOOLS = ("schtasks", "netsh", "powershell", "tasklist", "taskkill", "cmd",
         "ioreg", "pgrep", "tar", "launchctl", "codesign", "caffeinate", "pmset")


def test_known_tools_resolve_to_absolute_paths():
    names = ("netsh", "powershell", "schtasks", "tasklist", "cmd") if os.name == "nt" else ("tar",)
    for n in names:
        p = sysexe(n)
        assert os.path.isabs(p), n
        assert Path(p).is_file(), n


def test_unknown_tool_falls_back_to_its_name():
    assert sysexe("no-such-tool-xyz") == "no-such-tool-xyz"


def test_no_bare_tool_names_in_process_launches():
    bare = re.compile(r'(?:\[\s*|"runas",\s*)"(%s)"' % "|".join(TOOLS))
    hits = []
    for f in APP.rglob("*.py"):
        for i, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if bare.search(line) and "BLOCKED_EXT" not in line:
                hits.append(f"{f.name}:{i}: {line.strip()}")
    assert not hits, "\n".join(hits)
