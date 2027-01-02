"""The web address this copy answers on, changeable from inside the app.

Two audiences use this screen and both are administrators of their own copy:

  * the publisher, changing where their own installation lives, and
  * someone who bought a licensed copy, bought a domain, and wants to reach their
    records from outside the house.

Both need the same three things: set the address, put the tunnel credentials in,
and be told plainly whether it actually works.

WHAT THIS DELIBERATELY DOES NOT DO
It does not restart the tunnel. Writing a config file is safe and reversible;
stopping and starting a Windows service from inside a web request is neither, and
would cut off the very connection the request arrived on. The screen writes the
config and tells the person the one command to run.
"""
import ipaddress
import os
import re
import sys
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import autostart, ist, keepawake, tunnelrun, weburl
from ..config import settings
from ..database import get_db
from ..helpers import audit
from ..models import Hosting, License, User
from ..ratelimit import rate_limit
from ..security import get_current_user

router = APIRouter(prefix="/api/hosting", tags=["hosting"])


def can_manage(user: User, db: Session) -> bool:
    """Who is allowed to change how this machine is exposed.

    The SAME rule as household.can_manage: an administrator always, and in a
    LICENSED copy only the licence holder.

    It used to be "any signed-in user" in a licensed copy, which handed every
    household member the tunnel token, the tunnel config, the LAN firewall rule
    and the always-on service — i.e. the power to point the family's records at
    a hostname of their choosing, or open them to the whole local network. A
    child added to the household is a person who signs in, not the person who
    bought the domain.
    """
    from .household import can_manage as household_can_manage
    return household_can_manage(user, db)


def _manager(user: User = Depends(get_current_user),
             db: Session = Depends(get_db)) -> User:
    if not can_manage(user, db):
        raise HTTPException(
            403, "Only the owner of this copy can change how it is reached.")
    return user

# Where cloudflared keeps its credentials (cert.pem, the tunnel's <id>.json). This
# is the user profile of whoever set the tunnel up by hand.
CF_HOME = Path(os.path.expanduser("~")) / ".cloudflared"


def _tunnel_config_path() -> Path:
    """The config file the RUNNING tunnel actually reads.

    On the publisher's own machine the tunnel runs from a SYSTEM scheduled task
    that names the project's `cloudflared/config.yml` outright (see
    install-services.ps1: `--config <root>\\cloudflared\\config.yml`). A change
    written to `~/.cloudflared` — which for a SYSTEM process is the systemprofile,
    not the user who set things up — would never reach it, so the hostname would
    silently not change. Prefer that project file when it is present; fall back to
    `~/.cloudflared/config.yml` for a plain manual setup or a customer copy that
    has no source tree.
    """
    repo = Path(__file__).resolve().parents[3] / "cloudflared" / "config.yml"
    return repo if repo.parent.is_dir() else (CF_HOME / "config.yml")


def _credentials_line(cfg: Path, tunnel_id: str) -> str:
    """Reuse the credentials-file the working config already points at.

    The JSON is written once by `cloudflared tunnel create` and referenced by
    ABSOLUTE path; on this machine it lives in the user profile. Recomputing it
    from CF_HOME would, under the SYSTEM task, point at a systemprofile path that
    holds no credentials and the tunnel would fail to start. So keep the existing
    line whenever there is one.
    """
    if cfg.is_file():
        m = re.search(r"^\s*credentials-file:\s*(.+)$", cfg.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1).strip()
    return str(CF_HOME / f"{tunnel_id}.json")


def _mask(token: str) -> str:
    """Enough to recognise a token, never enough to use one."""
    t = (token or "").strip()
    if not t:
        return ""
    return f"{t[:6]}…{t[-4:]} ({len(t)} characters)" if len(t) > 14 else "…"


def _state(db: Session) -> dict:
    row = weburl._row(db)
    url = weburl.public_url(db)
    from_env = not (row.public_url or "").strip()
    cfg = _tunnel_config_path()
    return {
        "public_url": url,
        "hostname": weburl.hostname_of(url),
        # True when the address is still the one compiled into .env rather than
        # one chosen here — worth showing, because it explains "why is this
        # filled in when I never set it".
        "from_env": from_env and bool(url),
        "env_url": (settings.public_base_url or "").rstrip("/"),
        "tunnel_hostname": row.tunnel_hostname or "",
        "tunnel_id": row.tunnel_id or "",
        "has_token": bool((row.tunnel_token or "").strip()),
        "token_hint": _mask(row.tunnel_token or ""),
        "config_path": str(cfg),
        "config_written": cfg.is_file(),
        "updated_at": ist.fmt(row.updated_at) if row.updated_at else None,
    }


@router.get("")
def read(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Current address and tunnel state.

    Anyone who may change it sees everything; anyone else sees only the address
    itself, which is not a secret - it is what they type into a browser.
    """
    s = _state(db)
    if not can_manage(user, db):
        # Still useful to a plain user on a shared installation - it is the
        # address they would type on their phone - but nothing operational.
        return {"public_url": s["public_url"], "hostname": s["hostname"],
                "can_manage": False}
    return {**s, "can_manage": True}


@router.put("")
def update(request: Request, body: dict = Body(...),
           admin: User = Depends(_manager), db: Session = Depends(get_db)):
    """Set the address this copy is reachable at.

    Changing it does NOT move licences that are already out there. Their issuer is
    inside a signed token and cannot be rewritten from here, so the old address has
    to keep working or those copies lose contact. The response says so explicitly
    and the screen repeats it — this is the kind of thing that is discovered
    months later otherwise.
    """
    raw = body.get("public_url", "")
    try:
        url = weburl.normalise(raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc))

    row = weburl._row(db)
    previous = weburl.public_url(db)
    row.public_url = url
    row.updated_at = ist.now()
    row.updated_by = admin.id
    db.commit()

    # How many copies are still pointed at the old address?
    stale = 0
    if previous and url and previous != url:
        stale = db.query(License).filter(License.revoked_at.is_(None)).count()

    audit(db, admin.id, "hosting_update", "hosting", 1,
          {"label": url or "not published", "was": previous}, request=request)
    return {**_state(db), "previous_url": previous, "licences_on_old_url": stale}


@router.put("/tunnel")
def set_tunnel(request: Request, body: dict = Body(...),
               admin: User = Depends(_manager), db: Session = Depends(get_db)):
    """Store the Cloudflare tunnel id and token for this address."""
    row = weburl._row(db)
    tunnel_id = (body.get("tunnel_id") or "").strip()[:64]
    token = (body.get("tunnel_token") or "").strip()
    hostname = (body.get("hostname") or "").strip().lower()[:255]

    if hostname:
        try:
            hostname = weburl.hostname_of(weburl.normalise(hostname))
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    row.tunnel_hostname = hostname or weburl.hostname_of(weburl.public_url(db))
    if tunnel_id:
        row.tunnel_id = tunnel_id
    # An empty token means "leave the one already stored alone" — the screen never
    # shows the full token back, so it cannot round-trip it.
    if token:
        row.tunnel_token = token
    row.updated_at = ist.now()
    row.updated_by = admin.id
    db.commit()
    audit(db, admin.id, "hosting_tunnel", "hosting", 1,
          {"label": row.tunnel_hostname}, request=request)
    return _state(db)


@router.post("/config")
def write_config(request: Request, admin: User = Depends(_manager),
                 db: Session = Depends(get_db)):
    """Write the tunnel config from what is stored here, into the file the running
    connector actually reads (see `_tunnel_config_path`).

    Deliberately does not restart anything — see the module note. Returns the exact
    step to run, so the person is not left guessing.
    """
    row = weburl._row(db)
    host = row.tunnel_hostname or weburl.hostname_of(weburl.public_url(db))
    if not host:
        raise HTTPException(422, "Set the web address first.")
    if not row.tunnel_id:
        raise HTTPException(
            422, "Set the tunnel id first — cloudflared prints it when you run "
                 "'cloudflared tunnel create'.")

    cfg = _tunnel_config_path()
    creds_line = _credentials_line(cfg, row.tunnel_id)
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(
        f"# Written by the app — edit it here or in the Web address screen.\n"
        f"# Change the hostname below and then run 'Restart App Tunnel.bat'.\n"
        f"tunnel: {row.tunnel_id}\n"
        f"credentials-file: {creds_line}\n"
        f"\n"
        f"ingress:\n"
        f"  - hostname: {host}\n"
        f"    service: http://127.0.0.1:8080\n"
        f"  - service: http_status:404\n",
        encoding="utf-8")

    creds_present = Path(creds_line).is_file()
    audit(db, admin.id, "hosting_config", "hosting", 1, {"label": host},
          request=request)
    return {
        **_state(db),
        "written_to": str(cfg),
        "credentials_present": creds_present,
        # On this machine the tunnel is a SYSTEM task, not a `cloudflared` service,
        # so `net stop/start cloudflared` does nothing. The helper self-elevates,
        # restarts the AppTunnel task and clears any stray connectors.
        "next_command": "Double-click 'Restart App Tunnel.bat' and say Yes.",
        "note": ("The credentials file is missing. Run 'cloudflared tunnel login' "
                 "then 'cloudflared tunnel create <name>' on this computer."
                 if not creds_present else ""),
    }


@router.post("/check")
def check(admin: User = Depends(_manager), db: Session = Depends(get_db)):
    """Ask the public address whether it reaches *this* server.

    Comparing a build marker rather than just looking for a 200 matters: a domain
    that resolves to somebody else's site, or to an older copy of this app on
    another machine, answers 200 perfectly happily. That is the failure worth
    catching, because everything looks fine from the outside.
    """
    url = weburl.public_url(db)
    if not url:
        return {"ok": False, "reason": "No web address is set."}
    import requests
    try:
        r = requests.get(f"{url}/api/health", timeout=12)
    except requests.exceptions.SSLError:
        return {"ok": False, "url": url,
                "reason": "The address answered but its certificate was rejected."}
    except Exception:
        return {"ok": False, "url": url,
                "reason": "Nothing answered. The tunnel may be stopped, or DNS has "
                          "not finished pointing at it yet."}
    if r.status_code != 200:
        return {"ok": False, "url": url,
                "reason": f"The address answered with {r.status_code}, not the app."}
    try:
        body = r.json()
    except Exception:
        return {"ok": False, "url": url,
                "reason": "Something answered, but it is not this app."}
    if body.get("service") != "finmate-api":
        return {"ok": False, "url": url,
                "reason": "That address belongs to a different site."}
    return {"ok": True, "url": url, "reason": "Reachable, and it is this server."}


# ----------------------------------------------------- set the domain up for them
@router.post("/auto")
def auto_setup(request: Request, body: dict = Body(...),
               user: User = Depends(_manager), db: Session = Depends(get_db)):
    """Domain in, working address out — steps 4 to 7 of the walkthrough, done here.

    The two steps before this still need a person: only the owner can add a domain
    to their Cloudflare account and change the nameservers at their registrar.
    Everything after is Cloudflare's API, so there is no reason to make somebody
    type it into a terminal.

    The API token is used and dropped. It can edit DNS and create tunnels across
    the whole zone, which is far more than this app should hold on to; the tunnel
    token it produces is scoped to one tunnel and is the only thing kept.
    """
    from .. import cfbinary, cfsetup, tunnelrun

    raw = (body.get("public_url") or body.get("domain") or "").strip()
    token = (body.get("cf_api_token") or "").strip()
    if not token:
        raise HTTPException(422, "Paste your Cloudflare API token.\n\n"
                                 + cfsetup.TOKEN_HELP)
    if not cfsetup.looks_like_token(token):
        raise HTTPException(422, "That does not look like an API token. Copy the "
                                 "whole value Cloudflare showed you — not the "
                                 "token *id*, which is the short one beside it.")
    try:
        url = weburl.normalise(raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    host = weburl.hostname_of(url)

    # The connector first, as the free address does: a computer that has never
    # had cloudflared gets Cloudflare's own signed copy here, instead of being
    # sent to a terminal afterwards. Nothing is created in Cloudflare if this
    # cannot be had.
    try:
        cfbinary.ensure()
    except cfbinary.ConnectorError as exc:
        raise HTTPException(422, str(exc))

    # The port this server listens on, not the one in the browser's address: a
    # setup done through the web address itself arrived on 443.
    port = _listen_port(request)
    try:
        result = cfsetup.setup(token, host, port=port,
                               tunnel_name=(body.get("tunnel_name") or "").strip())
    except cfsetup.SetupError as exc:
        raise HTTPException(422, str(exc))
    tunnelrun.remember_port(port)

    row = weburl._row(db)
    previous = weburl.public_url(db)
    # Moving from the free address to their own domain gives the free one back,
    # so the name can be reused. Only after the new domain is set up, and never
    # fatal: their own domain already works either way.
    if _is_free(row.tunnel_hostname or ""):
        try:
            release_free(db)
        except Exception:
            pass
    row.public_url = url
    row.tunnel_hostname = host
    row.tunnel_id = result["tunnel_id"]
    row.tunnel_token = result["tunnel_token"]
    row.updated_at = ist.now()
    row.updated_by = user.id
    db.commit()

    # Restarting our own supervised connector is safe -- it is a child process of
    # this app, not the Windows service, and it is not carrying this request.
    try:
        tunnelrun.restart()
    except Exception:
        pass

    stale = 0
    if previous and previous != url:
        stale = db.query(License).filter(License.revoked_at.is_(None)).count()
    audit(db, user.id, "hosting_auto", "hosting", 1, {"label": host}, request=request)
    return {**_state(db), "created": not result["reused"],
            "tunnel_name": result["tunnel_name"], "zone": result["zone"],
            "connector": tunnelrun.status(), "licences_on_old_url": stale}


@router.post("/auto/check")
def auto_check(body: dict = Body(...), user: User = Depends(_manager)):
    """Confirm the token and the domain fit together, before changing anything.

    Separate from /auto so the two failures people actually hit -- a token for the
    wrong account, and nameservers that have not switched over yet -- are reported
    while nothing has been created.
    """
    from .. import cfsetup
    token = (body.get("cf_api_token") or "").strip()
    raw = (body.get("public_url") or body.get("domain") or "").strip()
    try:
        host = weburl.hostname_of(weburl.normalise(raw))
        zone = cfsetup.find_zone(token, host)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except cfsetup.SetupError as exc:
        raise HTTPException(422, str(exc))
    return {"ok": True, "zone": zone.get("name"), "hostname": host,
            "status": zone.get("status")}


# ------------------------------------------------------ reaching it on the Wi-Fi
def _request_port(request: Request) -> int:
    """The port this very request arrived on.

    Read from the live connection rather than from configuration: the launcher
    moves to another port when 8080 is busy, so anything derived from a setting
    can name a port nothing is listening on.
    """
    try:
        return int(request.url.port or (443 if request.url.scheme == "https" else 80))
    except Exception:
        return 8080


def _reached_locally(host: str) -> bool:
    """True when this request arrived on a LAN or loopback address, not the domain.

    Decides whether it is safe to hand back this machine's private IP. A client
    already talking to us over the LAN learns nothing it did not already have; the
    public internet, reaching us through the tunnel with the domain in its Host
    header, has no business being told the internal address and could not use it
    anyway. So the switcher only ever offers "reach this from anywhere" to someone
    at home — never "switch to 192.168.x" to a stranger on the far side of the
    tunnel.
    """
    h = (host or "").split(":")[0].strip().lower()
    if not h or h == "localhost":
        return bool(h)          # "" is unknown; "localhost" is local
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return False            # a hostname/domain means we were reached over the internet


@router.get("/addresses")
def addresses(request: Request, db: Session = Depends(get_db)):
    """The addresses this copy answers on, for the sign-in screen's connection
    switch. Public on purpose — it sits before anyone has a token, exactly like
    /api/branding, and returns only addresses, nothing about users or data.

    `lan` is populated only for a client that reached us locally (see
    _reached_locally); `public` is the address the owner published, which is
    already public by definition. Either may be "" — the switcher simply shows
    nothing it cannot offer.
    """
    from .. import lanaccess
    rate_limit(request, "addresses", limit=120, window=60)
    local = _reached_locally(request.headers.get("host", ""))
    # Someone signed in owns this computer's addresses already (Profile shows
    # them), so they get the Wi-Fi address on the internet too: the sign-in
    # page remembers it and offers "Switch to Wi-Fi" next time. A stranger on
    # the far side of the tunnel still gets nothing private.
    known = local or _signed_in(request, db)
    return {
        "current": "lan" if local else "internet",
        "lan": lanaccess.lan_url(_request_port(request) if local else _listen_port(request))
               if known else "",
        "wifi": lanaccess.wifi_name() if known else "",
        "public": weburl.public_url(db),
    }


def _listen_port(request: Request) -> int:
    """The port this server listens on, for a request that came through the
    tunnel -- whose URL carries the domain's port, not the computer's."""
    try:
        server = request.scope.get("server")
        if server and server[1]:
            return int(server[1])
    except Exception:
        pass
    return 8080


def _signed_in(request: Request, db: Session) -> bool:
    """A valid session token on this request? Never raises."""
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return False
    try:
        get_current_user(auth[7:].strip(), db)
        return True
    except HTTPException:
        return False
    except Exception:
        return False


def _platform_name() -> str:
    """Which Wi-Fi row the Profile screen shows: windows, mac or other."""
    if os.name == "nt":
        return "windows"
    return "mac" if sys.platform == "darwin" else "other"


@router.get("/local-network")
def local_network(request: Request, user: User = Depends(_manager)):
    """Can a phone on the same Wi-Fi reach this computer?

    Its own section because it fails in a way nothing else reports: the launcher
    prints a phone address, uvicorn really is listening on it, and Windows
    Firewall drops the connection in between. From the phone that is an
    indistinguishable timeout, so the app has to be the thing that says so.
    """
    from .. import lanaccess
    rule = lanaccess.exists()
    private = lanaccess.on_private_network()
    allowed = lanaccess.wanted() and private
    return {"platform": _platform_name(),
            # "This computer only" chosen. With `allowed` it tells the Mac row's
            # three states apart: off / allowed on this Wi-Fi / a different Wi-Fi.
            "lan_off": lanaccess.choice_off(),
            # Reported separately because they fail the same way and are fixed
            # differently: a missing rule is ours to add, a Public network is a
            # Windows setting only the person there should change.
            "rule": rule,
            "private_network": private,
            "networks": lanaccess.networks(),
            # The owner's own choice, which the app now keeps and honours on
            # every platform (lanaccess, main.py::lan_gate).
            "allowed": allowed,
            "address": lanaccess.lan_url(_request_port(request)),
            "advice": "" if allowed else lanaccess.advice(0)}


@router.post("/local-network/private")
def set_network_private(request: Request, user: User = Depends(_manager),
                        db: Session = Depends(get_db)):
    """Mark the connected Wi-Fi as Private so the firewall rule applies at all."""
    from .. import lanaccess
    ok, how = lanaccess.make_private(elevate=True)
    if not ok:
        raise HTTPException(422, f"Windows would not change it ({how}). On the "
                                 f"Wi-Fi settings screen, set this network to "
                                 f"Private and try again.")
    audit(db, user.id, "lan_private", "hosting", 1, {"label": how}, request=request)
    return {"private_network": lanaccess.on_private_network(),
            "networks": lanaccess.networks(), "how": how}


@router.post("/local-network")
def allow_local_network(request: Request, user: User = Depends(_manager),
                        db: Session = Depends(get_db)):
    """Add the firewall rule, asking for permission if this copy lacks it.

    Elevation is requested here and not at startup: a UAC dialog nobody asked for,
    appearing at login on a machine somebody was handed, reads as malware. Asked
    for by someone who has just pressed "Allow on my Wi-Fi", it reads as the
    thing they pressed.
    """
    from .. import lanaccess
    ok, how = lanaccess.ensure(elevate=True)
    if not ok:
        raise HTTPException(422, f"Windows would not allow it ({how}). "
                                 f"{lanaccess.advice(0)}")
    audit(db, user.id, "lan_allow", "hosting", 1, {"label": how}, request=request)
    return {"allowed": True, "how": how,
            "address": lanaccess.lan_url(_request_port(request))}


@router.delete("/local-network")
def block_local_network(request: Request, user: User = Depends(_manager),
                        db: Session = Depends(get_db)):
    from .. import lanaccess
    ok = lanaccess.remove()
    audit(db, user.id, "lan_block", "hosting", 1, {"label": "removed"}, request=request)
    return {"allowed": not ok, "address": lanaccess.lan_url(_request_port(request))}


# --------------------------------------------------------- always-on behaviour
@router.get("/always-on")
def always_on(user: User = Depends(_manager)):
    """Is this computer set up to serve the owner's records whenever it is on?

    Two separate things have to be true, and saying which is which matters: the
    app has to start at login, and the connector has to be running. Reporting one
    combined "on/off" would hide a half-set-up state, which is exactly the state
    that produces "my address stopped working and I don't know why".
    """
    return {"startup": autostart.status(), "tunnel": tunnelrun.status(),
            "awake": keepawake.status()}


@router.post("/always-on")
def enable_always_on(request: Request, admin: User = Depends(_manager),
                     db: Session = Depends(get_db)):
    """Start with the computer. No administrator rights needed — see autostart.py."""
    try:
        st = autostart.enable()
    except RuntimeError as exc:
        raise HTTPException(422, str(exc))
    audit(db, admin.id, "autostart_on", "hosting", 1, {"label": st.get("path", "")},
          request=request)
    return {"startup": st, "tunnel": tunnelrun.status()}


@router.delete("/always-on")
def disable_always_on(request: Request, admin: User = Depends(_manager),
                      db: Session = Depends(get_db)):
    try:
        st = autostart.disable()
    except RuntimeError as exc:
        raise HTTPException(422, str(exc))
    audit(db, admin.id, "autostart_off", "hosting", 1, {"label": "disabled"},
          request=request)
    return {"startup": st, "tunnel": tunnelrun.status()}


@router.post("/keep-awake")
def enable_keep_awake(request: Request, admin: User = Depends(_manager),
                      db: Session = Depends(get_db)):
    """Don't sleep while plugged in. No administrator rights -- see keepawake.py."""
    try:
        st = keepawake.set_enabled(True)
    except RuntimeError as exc:
        raise HTTPException(422, str(exc))
    audit(db, admin.id, "keepawake_on", "hosting", 1, {"label": "on"}, request=request)
    return {"awake": st}


@router.delete("/keep-awake")
def disable_keep_awake(request: Request, admin: User = Depends(_manager),
                       db: Session = Depends(get_db)):
    try:
        st = keepawake.set_enabled(False)
    except RuntimeError as exc:
        raise HTTPException(422, str(exc))
    audit(db, admin.id, "keepawake_off", "hosting", 1, {"label": "off"}, request=request)
    return {"awake": st}


# ------------------------------------------------- a free address from the supplier
# The no-domain choice: `<name>.<supplier's domain>` (e.g. meera.safenesthub.in),
# asked for from this screen. The supplier's server makes the tunnel and the DNS
# record; this copy only runs the connector. Records never pass through the
# supplier: the tunnel runs from Cloudflare straight to this computer.

def _licence_ctx() -> dict:
    """What this copy sends to prove it may have an address: its signed licence
    and this machine's id, and where to send them (the licence's issuer)."""
    from .. import licensing
    if not settings.licensed_mode:
        raise HTTPException(409, "Free addresses are for licensed copies. On this "
                                 "server, use your own domain.")
    token = licensing.read_token(settings.license_path)
    seen = licensing.parse(token, settings.license_public_key_hex)
    if seen.get("state") != licensing.OK or not seen.get("issuer"):
        raise HTTPException(409, "Activate this copy's licence first.")
    return {"licence": token, "machine_id": licensing.machine_id(),
            "issuer": str(seen["issuer"]).rstrip("/")}


def _ask_supplier(method: str, path: str, **kw) -> dict:
    import requests
    ctx = kw.pop("ctx")
    try:
        r = requests.request(method, f"{ctx['issuer']}{path}", timeout=60, **kw)
    except requests.RequestException:
        raise HTTPException(502, "Could not reach the address service. Check the "
                                 "internet connection and try again.")
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code != 200:
        raise HTTPException(r.status_code if r.status_code in (403, 409, 422, 503) else 502,
                            body.get("detail") or "The address service refused that.")
    return body


def free_domain() -> str:
    """The domain free addresses hang off, read from this copy's licence issuer
    (app.safenesthub.in -> safenesthub.in). "" on an unlicensed server."""
    if not settings.licensed_mode:
        return ""
    try:
        from .. import cfsetup
        return cfsetup.apex_of(weburl.hostname_of(_licence_ctx()["issuer"]))
    except Exception:
        return ""


def _is_free(host: str) -> bool:
    d = free_domain()
    return bool(d and host and host.endswith("." + d))


@router.get("/free")
def free_info(user: User = Depends(_manager), db: Session = Depends(get_db)):
    """Is a free address on offer here, and is this copy using one?"""
    row = weburl._row(db)
    host = row.tunnel_hostname or ""
    return {"available": bool(free_domain()), "domain": free_domain(),
            "active": _is_free(host), "hostname": host if _is_free(host) else "",
            "connector": tunnelrun.status()}


@router.get("/free/check")
def free_check(name: str = "", user: User = Depends(_manager)):
    ctx = _licence_ctx()
    return _ask_supplier("GET", "/api/licence/address/check",
                         params={"name": (name or "")[:40]}, ctx=ctx)


def _holder() -> tuple[str, str]:
    """The name and email on this copy's licence: what a free name is made from."""
    from .. import licensing
    seen = licensing.parse(licensing.read_token(settings.license_path),
                           settings.license_public_key_hex)
    return str(seen.get("name") or ""), str(seen.get("email") or "")


@router.get("/free/suggest")
def free_suggest(typed: str = "", user: User = Depends(_manager)):
    """Free names to offer, best first, each already checked with the supplier.

    Made from the name on this copy's licence (Priya Sharma -> priya,
    priyasharma, priya-home). When their own pick was taken, `typed` is that
    pick and the names are built on it instead. An empty list is a normal
    answer: the screen then starts with an empty box, as it always did.
    """
    from .. import cftunnel
    ctx = _licence_ctx()
    name, email = _holder()
    wanted = cftunnel.free_name_candidates(name, email, (typed or "")[:40])
    if not wanted:
        return {"names": []}
    got = _ask_supplier("POST", "/api/licence/address/check-many", ctx=ctx,
                        json={"names": wanted})
    # Only names this copy asked about, in its own order.
    free = set(got.get("free") or [])
    return {"names": [n for n in wanted if n in free][:4]}


@router.post("/free")
def free_claim(request: Request, body: dict = Body(...),
               user: User = Depends(_manager), db: Session = Depends(get_db)):
    """Take (or rename) the free address and start answering on it."""
    from .. import cfbinary
    ctx = _licence_ctx()
    # The connector first: if it cannot be had, nothing is claimed for nothing.
    try:
        cfbinary.ensure()
    except cfbinary.ConnectorError as exc:
        raise HTTPException(422, str(exc))
    # The port this server listens on. The browser's address carried 443 when
    # the owner renamed from their phone or through the web address itself,
    # and the address was then pointed at a port nothing listens on.
    port = _listen_port(request)
    got = _ask_supplier("POST", "/api/licence/address", ctx=ctx, json={
        "licence": ctx["licence"], "machine_id": ctx["machine_id"],
        "name": (body.get("name") or "").strip().lower()[:40],
        "port": port})
    tunnelrun.remember_port(port)
    row = weburl._row(db)
    previous = weburl.public_url(db)
    row.public_url = got["url"]
    row.tunnel_hostname = got["hostname"]
    row.tunnel_id = got["tunnel_id"]
    row.tunnel_token = got["tunnel_token"]
    row.updated_at = ist.now()
    row.updated_by = user.id
    db.commit()
    try:
        tunnelrun.restart()
    except Exception:
        pass
    audit(db, user.id, "hosting_free", "hosting", 1,
          {"label": got["hostname"], "was": previous}, request=request)
    return {**_state(db), "free": True, "connector": tunnelrun.status(),
            "dns_ready": _wait_public_dns(got["hostname"])}


def _wait_public_dns(host: str, budget: float = 30) -> bool:
    """Hold the answer until public DNS knows the new name.

    Found by the end-to-end check: a request sent a second after the record
    was made got "no such name", and the router then cached that answer for up
    to 30 minutes, so the address looked broken long after it worked. Asking
    Cloudflare's resolver directly (DNS over HTTPS) caches nothing locally, and
    the screen only says "ready" once it answers.
    """
    import time

    import requests
    end = time.time() + budget
    while time.time() < end:
        try:
            ans = requests.get("https://1.1.1.1/dns-query", params={"name": host, "type": "A"},
                               headers={"accept": "application/dns-json"},
                               timeout=8).json().get("Answer") or []
            if any(a.get("type") == 1 for a in ans):
                return True
        except Exception:
            pass
        time.sleep(3)
    return False


def release_free(db: Session) -> bool:
    """Give a free address back to the supplier. Best effort: True when done."""
    row = weburl._row(db)
    if not _is_free(row.tunnel_hostname or ""):
        return False
    ctx = _licence_ctx()
    _ask_supplier("POST", "/api/licence/address/release", ctx=ctx,
                  json={"licence": ctx["licence"], "machine_id": ctx["machine_id"]})
    return True


@router.delete("/free")
def free_release(request: Request, user: User = Depends(_manager),
                 db: Session = Depends(get_db)):
    """Stop using the free address. Wi-Fi access at home is unaffected."""
    row = weburl._row(db)
    host = row.tunnel_hostname or ""
    if not _is_free(host):
        raise HTTPException(409, "This copy is not using a free address.")
    release_free(db)
    row.public_url = ""
    row.tunnel_hostname = ""
    row.tunnel_id = ""
    row.tunnel_token = None
    row.updated_at = ist.now()
    row.updated_by = user.id
    db.commit()
    try:
        tunnelrun.restart()
    except Exception:
        pass
    audit(db, user.id, "hosting_free_release", "hosting", 1, {"label": host},
          request=request)
    return {**_state(db), "free": False}
