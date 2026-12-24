"""The web address that came inside this copy's download.

When a licence is approved, the supplier reserves a free address in the owner's
name (routers/licences.py `reserve_address`) and the download carries it as
`hosting.json` beside the licence (bundler._carry_hosting):

    {"hostname": "priya.example.in", "url": "https://priya.example.in",
     "tunnel_token": "<connector token>"}

On the first start this module takes it up: the address is saved exactly as if
the owner had pressed "Use this address", and the connector is fetched and
started. The welcome screen then opens with step 1 already done.

It is taken up ONCE. A marker file (`hosting.adopted`) is left beside it, so
that an owner who later gives the address up, or moves to their own domain, is
never handed the old one back at the next start. The launcher restores
`hosting.json` into the records folder on every start (packaging/runner.py
`_SEED_ESSENTIALS`); the marker is what makes that harmless.

Nothing here can stop the app starting: every failure is printed and the copy
simply asks for an address on its welcome screen, as it always did.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

from . import ist
from .config import settings

FILE = "hosting.json"
MARKER = "hosting.adopted"
# The port the reserved address was pointed at when it was made.
RESERVED_PORT = 8080
_HOST = re.compile(r"^(?=.{4,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")


def folder() -> Path:
    """Where the licence is: the carried address sits beside it."""
    return settings.license_path.parent


def read(directory: Path | None = None) -> dict:
    """The carried address, or {} when there is none or it is not usable."""
    path = (directory or folder()) / FILE
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(info, dict):
        return {}
    host = str(info.get("hostname") or "").strip().lower()
    token = str(info.get("tunnel_token") or "").strip()
    if not _HOST.match(host) or not 20 <= len(token) <= 4096 or re.search(r"\s", token):
        return {}
    return {"hostname": host, "url": f"https://{host}", "tunnel_token": token}


def _mark(directory: Path, why: str) -> None:
    try:
        (directory / MARKER).write_text(f"{ist.now().isoformat()} {why}\n", encoding="utf-8")
    except OSError as exc:
        print(f"[address] could not leave the marker: {exc}", flush=True)


def adopt(db, port: int | None = None, directory: Path | None = None) -> str:
    """Take up the carried address, once. Returns the hostname taken, or "".

    Refused, and left for the welcome screen, when:
      * this is the supplier's own installation, or an unlicensed copy
      * it was taken up (or passed over) before: the marker is there
      * this copy already has an address or a connector of its own
      * the app is not on the port the address was pointed at: the address
        would open on nothing. The welcome screen's own "Use this address"
        points a name at the real port, so that path is left to do it.
    """
    from . import weburl
    directory = directory or folder()
    if settings.is_publisher or not settings.licensed_mode:
        return ""
    if (directory / MARKER).exists():
        return ""
    info = read(directory)
    if not info:
        return ""
    row = weburl._row(db)
    if (row.public_url or "").strip() or (row.tunnel_token or "").strip():
        _mark(directory, "this copy already had an address")
        return ""
    if port is None:
        try:
            port = int(os.environ.get("PORT") or RESERVED_PORT)
        except ValueError:
            port = RESERVED_PORT
    if port != RESERVED_PORT:
        print(f"[address] {info['hostname']} came with this copy but the app is on "
              f"port {port}, not {RESERVED_PORT}; left for the welcome screen", flush=True)
        return ""
    row.public_url = info["url"]
    row.tunnel_hostname = info["hostname"]
    row.tunnel_id = ""
    row.tunnel_token = info["tunnel_token"]
    row.updated_at = ist.now()
    db.commit()
    _mark(directory, f"took up {info['hostname']}")
    try:
        from .helpers import audit
        audit(db, None, "hosting_carried", "hosting", 1, {"label": info["hostname"]})
    except Exception as exc:
        print(f"[address] taken up, not noted in the log: {exc}", flush=True)
    print(f"[address] this copy answers at {info['url']}", flush=True)
    return info["hostname"]


def adopt_at_startup() -> None:
    """Called from the app's startup, before the connector thread starts.

    The database part is quick and done here. Fetching the connector program
    is a download, so that runs behind the start: the connector thread looks
    again every minute and starts it once the program is there.
    """
    try:
        from .database import SessionLocal
        db = SessionLocal()
        try:
            taken = adopt(db)
        finally:
            db.close()
    except Exception as exc:
        print(f"[address] the address that came with this copy was not taken up: {exc}", flush=True)
        return
    if not taken:
        return

    def fetch() -> None:
        try:
            from . import cfbinary, tunnelrun
            cfbinary.ensure()
            tunnelrun.restart()
        except Exception as exc:
            print(f"[address] the connector could not be fetched yet: {exc}", flush=True)

    threading.Thread(target=fetch, daemon=True, name="carried-address").start()
