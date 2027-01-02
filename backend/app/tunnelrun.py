"""Keep the Cloudflare tunnel running alongside the app.

WHY THE APP SUPERVISES IT
The product's promise is "reachable from anywhere while your computer is on".
That needs two processes alive, not one — the app and the connector. Asking a
customer to arrange that themselves means asking them to install a Windows
service (which needs administrator rights they may not have) or to remember to
start a second program after every reboot. Either way the address goes dark and
they do not know why.

So the app starts the connector itself when one is configured, and restarts it if
it dies. One thing to set up at login instead of two.

It is deliberately quiet about failure: no tunnel simply means the app is
reachable on the local network, which is a perfectly good state and not an error
worth interrupting anybody over.
"""
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from .sysexe import sysexe

_proc: subprocess.Popen | None = None
_stop = threading.Event()

# Where cloudflared installs itself on each platform, in the order worth trying.
_CANDIDATES = [
    r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
    r"C:\Program Files\cloudflared\cloudflared.exe",
    "/opt/homebrew/bin/cloudflared",
    "/usr/local/bin/cloudflared",
    "/usr/bin/cloudflared",
]


def binary() -> str:
    """The connector, or "" when it is not installed."""
    found = shutil.which("cloudflared")
    if found:
        return found
    for path in _CANDIDATES:
        if Path(path).is_file():
            return path
    # The copy the app fetched itself for a free address (cfbinary.ensure).
    from .cfbinary import local_binary
    if local_binary().is_file():
        return str(local_binary())
    return ""


def config_path() -> Path:
    return Path(os.path.expanduser("~")) / ".cloudflared" / "config.yml"


def stored_token() -> str:
    """The connector token saved by the automatic setup, if there is one.

    A tunnel created with `config_src: cloudflare` keeps its routing at
    Cloudflare, so the connector needs nothing on disk but this string — no
    cert.pem, no credentials JSON, no config.yml. That is the whole reason the
    automatic setup can skip the terminal.
    """
    try:
        from .database import SessionLocal
        from . import weburl
        db = SessionLocal()
        try:
            return (weburl._row(db).tunnel_token or "").strip()
        finally:
            db.close()
    except Exception:
        return ""


def _launch() -> tuple[list, dict] | None:
    """How to start the connector: (command, extra environment), or None when
    there is nothing to start.

    Token first: it is the arrangement the app sets up itself and needs no files.
    The config file remains supported for installations that were set up by hand
    before this existed, and for anyone who prefers to manage it themselves.

    The token travels in the environment (TUNNEL_TOKEN, which cloudflared reads
    for `tunnel run`), never on the command line: any program on the computer,
    under any account, can list other programs' command lines (Task Manager,
    `ps`), and the token is the whole key to this address (2 January 2027).
    """
    exe = binary()
    if not exe:
        return None
    token = stored_token()
    if token:
        flags = ["--no-autoupdate"] if os.name == "nt" else []
        return [exe, "tunnel", *flags, "run"], {"TUNNEL_TOKEN": token}
    if config_path().is_file():
        return [exe, "--config", str(config_path()), "tunnel", "run"], {}
    return None


def _command() -> list | None:
    """The command alone (no token in it). None when there is nothing to start."""
    got = _launch()
    return got[0] if got else None


# ------------------------------------------------- the port the address uses
#: Beside the licence: the port this copy's web address sends visitors to.
PORT_FILE = ".web-port"


def _port_file() -> Path | None:
    try:
        from .config import settings
        return settings.license_path.parent / PORT_FILE
    except Exception:
        return None


def remember_port(port: int) -> None:
    """Note the port the web address was just pointed at.

    The launcher starts on it next time (packaging/runner.py). The address
    sends visitors to 127.0.0.1:<that port>, and the launcher used to move to
    8081 by itself whenever something else had 8080 -- which handed the
    family's visits, sign-ins included, to whatever program held 8080, possibly
    one of another account on the same computer (2 January 2027).
    """
    path = _port_file()
    if path is None or not 1 <= int(port) <= 65535:
        return
    try:
        path.write_text(f"{int(port)}\n", encoding="utf-8")
    except OSError as exc:
        print(f"[tunnel] could not note the address's port: {exc}", flush=True)


def remembered_port(path: Path | None = None) -> int | None:
    """The port noted by remember_port, or None."""
    path = path or _port_file()
    try:
        port = int((path.read_text(encoding="utf-8") if path else "").strip())
    except (OSError, ValueError):
        return None
    return port if 1 <= port <= 65535 else None


def note_port_of_an_older_address() -> None:
    """A copy that had its address before the port was noted: the address was
    made for 8080 (reserved_address.py), so that is noted."""
    if remembered_port() is None and stored_token():
        remember_port(8080)


def configured(db=None) -> tuple[bool, str]:
    """Is there a tunnel to run? Returns (yes, why-not)."""
    if not binary():
        return False, "cloudflared is not installed on this computer"
    if _command() is None:
        return False, "no tunnel set up yet"
    return True, ""


def _run_forever() -> None:
    """Start the connector and keep it up, backing off if it fails repeatedly."""
    global _proc
    delay = 5
    while not _stop.is_set():
        ok, _why = configured()
        if not ok:
            # Nothing to do yet. Re-check occasionally: the owner may set the
            # tunnel up from the Web address screen while the app is running.
            if _stop.wait(60):
                return
            continue
        try:
            flags = 0
            if os.name == "nt":
                # No console window: this is a background helper, and a black box
                # appearing at every login looks like something went wrong.
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            got = _launch()
            if got is None:          # set up, then unset, between the two checks
                if _stop.wait(60):
                    return
                continue
            cmd, extra = got
            _proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=flags, env={**os.environ, **extra})
            print("[tunnel] connector started")
            _proc.wait()
            if _stop.is_set():
                return
            print("[tunnel] connector exited — restarting")
            delay = 5
        except Exception as exc:
            print(f"[tunnel] could not start the connector: {exc}")
            # Back off so a permanent problem (missing binary, bad config) does
            # not spin. Capped, because the cause may be temporary.
            delay = min(delay * 2, 300)
        if _stop.wait(delay):
            return


_thread: threading.Thread | None = None


def start() -> None:
    """Begin supervising, in the background. Safe to call when nothing is set up.

    Idempotent on purpose: restart() calls it, and a second supervisor thread
    would race the first over `_proc` and leave an orphaned connector running.
    """
    global _thread
    if os.environ.get("SAFENEST_NO_TUNNEL"):
        return
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_run_forever, daemon=True, name="tunnel")
    _thread.start()


def stop() -> None:
    _stop.set()
    if _proc and _proc.poll() is None:
        try:
            _proc.terminate()
        except Exception:
            pass


def restart() -> None:
    """Pick up a tunnel that was just set up, without waiting for the app to close.

    Only ever kills the connector this app started — a child process of ours. The
    Windows service, if somebody set one up by hand, is left alone: stopping a
    service from inside a web request is the thing the Web address screen has
    always refused to do, and for the same reason.
    """
    global _proc
    proc, _proc = _proc, None
    if proc and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            pass
    # If the supervisor is already looping it sees the process exit and starts the
    # new command on its next pass. start() is idempotent, so this only matters
    # when nothing was supervising yet — the usual case right after setup.
    start()


def _foreign_connector() -> bool:
    """Is a cloudflared running that this app did not start?

    It reported "On this network only" on a machine that was answering the public
    internet at that moment, because `_proc` only ever knows about a connector
    THIS process launched. On any installation where the connector is a Windows
    service or a scheduled task — which is how it is set up when somebody wants it
    up before anyone logs in — that is every time.

    Saying "unreachable" to somebody whose site is live is worse than saying
    nothing: it sends them to fix a tunnel that is already working.
    """
    try:
        if os.name == "nt":
            out = subprocess.run(
                [sysexe("tasklist"), "/fi", "imagename eq cloudflared.exe", "/nh"],
                capture_output=True, text=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            return "cloudflared" in out.lower()
        out = subprocess.run([sysexe("pgrep"), "-x", "cloudflared"],
                             capture_output=True, text=True, timeout=10).stdout
        return bool(out.strip())
    except Exception:
        # A detection failure must not be reported as "not running" with any
        # confidence, but there is nothing better to say, so fall back to what we
        # do know for certain: our own child process.
        return False


def status() -> dict:
    ok, why = configured()
    ours = bool(_proc and _proc.poll() is None)
    theirs = False if ours else _foreign_connector()
    return {
        "installed": bool(binary()),
        "configured": ok,
        "running": ours or theirs,
        # True when the connector is alive but belongs to a service or a scheduled
        # task rather than to us. The screen needs this: offering to "set up my
        # web address" to fix a tunnel that is already up is the wrong advice, and
        # stopping it is not ours to do.
        "external": theirs,
        "config_path": str(config_path()),
        "reason": "" if ok else why,
    }
