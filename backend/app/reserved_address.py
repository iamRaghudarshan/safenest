"""The web address the supplier is keeping for this copy.

When a licence is approved, the supplier reserves a free address in the owner's
name (routers/licences.py `reserve_address`). The copy does not carry it. On its
first start it ASKS for it:

    POST {issuer}/api/licence/address/mine
         {"licence": <the signed licence>, "machine_id": <this computer>,
          "port": <the port this copy is really on>}
    ->   {"hostname": "priya.example.in", "url": "https://priya.example.in",
          "tunnel_id": "...", "tunnel_token": "<connector token>"}
         or {"hostname": ""} when nothing is kept

and saves the answer exactly as if the owner had pressed "Use this address"
(routers/hosting.py `free_claim`): the connector is fetched, the address saved,
the connector started. The welcome screen then opens with step 1 done.

WHY IT ASKS (25 December 2026). The first version put the address inside the
download as a file. Three things were wrong with that, and only the supplier can
know any of them:

  * the same download installed on two computers gave both the same connector
    token, and Cloudflare then sends visitors to either one of them;
  * a download kept and used after the owner renamed the address, or gave it up,
    took up a name that was dead or by then somebody else's;
  * the address was pointed at port 8080 when it was made, and the app is not
    always on 8080.

Asking answers all three. The supplier ties the licence to the first computer
that asks and refuses any other, answers with the address as it is today, and
points it at the port this copy says it is on.

IT ASKS UNTIL IT IS ANSWERED, THEN NEVER AGAIN. A marker (`address.asked`) is
left beside the licence once the supplier has said yes or "nothing kept", so an
owner who later gives the address up, or moves to their own domain, is not
handed it back at the next start. No answer (no internet, the supplier down)
leaves no marker: it tries a few more times, then at the next start. A refusal
(another computer already has this licence) leaves none either, so the copy
gets its address by itself once the supplier moves the licence to it.

Nothing here can stop the app starting. Every failure is printed and the copy
simply offers the name box on its welcome screen, as it always did.
"""
from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

from . import ist
from .config import settings

MARKER = "address.asked"
#: Waits before trying again when there was no answer. After the last one it is
#: left for the next start.
RETRY_AFTER = (30, 120, 600)
#: The welcome screen stops saying "getting it ready" after this long, whatever
#: is still going on behind it, and offers the name box.
PENDING_FOR = 300.0

# What one try came to.
TAKEN = "taken"          # an address was kept, and this copy now answers on it
NONE = "none"            # the supplier keeps nothing for this licence
REFUSED = "refused"      # the supplier said no (another computer, a stopped licence)
LATER = "later"          # no answer: worth trying again
SKIP = "skip"            # nothing to ask (already has an address, already asked)

_HOST = re.compile(r"^(?=.{4,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
                   r"(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
_TUNNEL_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")

_lock = threading.Lock()
_thread: threading.Thread | None = None
# The first try, for the welcome screen: is it still going, since when, and the
# name the supplier has answered with while the connector is being fetched.
_first = {"going": False, "since": 0.0, "host": ""}
# Set whenever the supplier's answer is NOT being waited for.
_answered = threading.Event()
_answered.set()


class _NoAnswer(Exception):
    """The supplier could not be asked, or could not say. Try again later."""


class _No(Exception):
    """The supplier refused, or does not keep addresses. Not worth repeating."""


def folder() -> Path:
    """Where the licence is: the marker sits beside it."""
    return settings.license_path.parent


def asked(directory: Path | None = None) -> bool:
    """Has the supplier already answered this copy, one way or the other?"""
    return ((directory or folder()) / MARKER).exists()


def _mark(directory: Path, why: str) -> None:
    try:
        (directory / MARKER).write_text(f"{ist.now().isoformat()} {why}\n", encoding="utf-8")
    except OSError as exc:
        print(f"[address] could not leave the marker: {exc}", flush=True)


def _port() -> int:
    """The port this copy is really on. The launcher publishes it before the
    app is imported, moving off 8080 when something else has it."""
    try:
        port = int(os.environ.get("PORT") or 8080)
    except ValueError:
        port = 8080
    return port if 1 <= port <= 65535 else 8080


def _has_address(db) -> bool:
    """Does this copy already answer somewhere, or have a connector of its own?"""
    from . import weburl
    row = weburl._row(db)
    return bool((row.public_url or "").strip() or (row.tunnel_token or "").strip()
                or weburl.public_url(db))


def wanted(db, directory: Path | None = None) -> bool:
    """Should this copy ask the supplier for its address?

    Not on the supplier's own installation, not on an unlicensed copy, not once
    it has been answered, and not when it already has an address: that copy is
    marked as answered so it is never asked on its behalf later.
    """
    directory = directory or folder()
    if settings.is_publisher or not settings.licensed_mode:
        return False
    if asked(directory):
        return False
    if _has_address(db):
        _mark(directory, "this copy already had an address")
        return False
    return True


def _ask(ctx: dict, port: int) -> dict:
    """One question to the supplier. Returns the address ({} when none is kept).

    Raises _No when it is not worth asking again in this run, _NoAnswer when it
    is. The answer is checked before it is believed: it ends up in the database
    and on a command line.
    """
    import requests
    try:
        r = requests.post(f"{ctx['issuer']}/api/licence/address/mine", timeout=30, json={
            "licence": ctx["licence"], "machine_id": ctx["machine_id"], "port": port})
    except requests.RequestException as exc:
        raise _NoAnswer(f"the supplier could not be reached ({type(exc).__name__})") from exc
    if r.status_code == 403:
        raise _No("the supplier has this licence on another computer, or has stopped it")
    if r.status_code in (404, 405):
        raise _No("the supplier does not keep addresses for its copies")
    if r.status_code == 503:
        raise _No("the supplier is not giving free addresses just now")
    if r.status_code != 200:
        raise _NoAnswer(f"the supplier answered {r.status_code}")
    try:
        body = r.json()
    except ValueError as exc:
        raise _NoAnswer("the supplier's answer could not be read") from exc
    if not isinstance(body, dict):
        raise _NoAnswer("the supplier's answer could not be read")
    host = str(body.get("hostname") or "").strip().lower()
    if not host:
        return {}
    token = str(body.get("tunnel_token") or "").strip()
    if not _HOST.match(host) or not 20 <= len(token) <= 4096 or re.search(r"\s", token):
        raise _NoAnswer("the supplier's answer was not an address")
    tid = str(body.get("tunnel_id") or "").strip()
    return {"hostname": host, "url": f"https://{host}", "tunnel_token": token,
            "tunnel_id": tid if _TUNNEL_ID.match(tid) else ""}


def _save(db, got: dict, directory: Path) -> bool:
    """Save the address as this copy's own. False when the owner set one by hand
    while this was being fetched: theirs stands."""
    from . import weburl
    if _has_address(db):
        _mark(directory, "this copy already had an address")
        return False
    row = weburl._row(db)
    row.public_url = got["url"]
    row.tunnel_hostname = got["hostname"]
    row.tunnel_id = got["tunnel_id"]
    row.tunnel_token = got["tunnel_token"]
    row.updated_at = ist.now()
    db.commit()
    _mark(directory, f"took up {got['hostname']}")
    try:
        from .helpers import audit
        audit(db, None, "hosting_reserved", "hosting", 1, {"label": got["hostname"]})
    except Exception as exc:
        print(f"[address] taken up, not noted in the log: {exc}", flush=True)
    return True


def run_once(directory: Path | None = None) -> str:
    """Ask once and act on the answer. Returns what it came to (see the top).

    Order matters. The connector is fetched BEFORE the address is saved, as the
    owner's own "Use this address" does: an address on the screen with nothing
    behind it yet is worse than one that appears a minute later.
    """
    from fastapi import HTTPException

    from . import cfbinary, tunnelrun
    from .database import SessionLocal
    from .routers import hosting
    directory = directory or folder()

    db = SessionLocal()
    try:
        if not wanted(db, directory):
            return SKIP
    finally:
        db.close()
    try:
        ctx = hosting._licence_ctx()
    except HTTPException:
        return SKIP                     # no licence installed yet: nothing to prove with

    try:
        got = _ask(ctx, _port())
    except _No as exc:
        print(f"[address] no address was taken up: {exc}", flush=True)
        return REFUSED
    except _NoAnswer as exc:
        print(f"[address] could not ask for this copy's address yet: {exc}", flush=True)
        return LATER
    finally:
        _answered.set()
    if not got:
        _mark(directory, "the supplier keeps no address for this copy")
        return NONE

    with _lock:
        if _first["going"]:
            _first["host"] = got["hostname"]
    try:
        cfbinary.ensure()
    except Exception as exc:
        print(f"[address] {got['hostname']} is kept for this copy, but the connector "
              f"could not be fetched yet: {exc}", flush=True)
        return LATER

    db = SessionLocal()
    try:
        if not _save(db, got, directory):
            return SKIP
    finally:
        db.close()
    tunnelrun.remember_port(_port())       # the port the supplier pointed it at
    try:
        tunnelrun.restart()
    except Exception as exc:
        print(f"[address] saved, but the connector did not start: {exc}", flush=True)
    print(f"[address] this copy answers at {got['url']}", flush=True)
    return TAKEN


def _try(directory: Path | None) -> str:
    try:
        return run_once(directory)
    except Exception as exc:            # the database, the disk, anything
        print(f"[address] could not ask for this copy's address: {exc}", flush=True)
        return LATER


def _run(directory: Path | None, sleep=time.sleep) -> None:
    """The background part: the first try, then a few more if there was no answer."""
    try:
        outcome = _try(directory)
    finally:
        with _lock:
            _first.update(going=False, host="")
        _answered.set()
    for wait in RETRY_AFTER:
        if outcome != LATER:
            return
        sleep(wait)
        outcome = _try(directory)


def ask_soon(directory: Path | None = None) -> bool:
    """Start asking, behind whatever called this. True when a try was started.

    Called when the app starts, and again when a licence key is pasted in (that
    copy had nothing to prove itself with until then). Returns at once. Does
    nothing while an earlier call is still at it, or when there is nothing to
    ask. SAFENEST_NO_TUNNEL, the switch a test copy is started with so that it
    leaves the real tunnel alone, also keeps it from asking: asking ties the
    licence to the computer the test runs on.
    """
    global _thread
    try:
        if os.environ.get("SAFENEST_NO_TUNNEL"):
            return False
        if settings.is_publisher or not settings.licensed_mode or asked(directory):
            return False
        with _lock:
            if _thread is not None and _thread.is_alive():
                return False
            _first.update(going=True, since=time.monotonic(), host="")
            _answered.clear()
            _thread = threading.Thread(target=_run, args=(directory,), daemon=True,
                                       name="reserved-address")
            _thread.start()
        return True
    except Exception as exc:
        with _lock:
            _first.update(going=False, host="")
        _answered.set()
        print(f"[address] could not ask for this copy's address: {exc}", flush=True)
        return False


def progress(wait: float = 0.0) -> dict:
    """For the welcome screen: is an address on its way, and which?

    {"pending": bool, "host": str}. `wait` holds the answer for up to that many
    seconds while the supplier is being asked (a second or two as a rule), so
    the screen is not drawn with the name box only to swap it straight away.
    Fetching the connector can take a minute or more and is never waited for:
    that is what `pending` with a `host` tells the screen.
    """
    if wait > 0:
        _answered.wait(wait)
    with _lock:
        going = _first["going"] and time.monotonic() - _first["since"] < PENDING_FOR
        return {"pending": bool(going), "host": _first["host"] if going else ""}
