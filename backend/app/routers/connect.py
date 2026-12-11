"""How a phone reaches this computer: directly on the home Wi-Fi, or over the
internet when it is away.

THE PROBLEM. The phone signs in once, usually to the internet address (the
tunnel). At home that is a round trip through Cloudflare to reach a machine a
few metres away -- slower, and dead whenever the internet is. The phone can
talk to the computer directly over plain http on the LAN, but it must not
simply try "http://192.168.1.5:8080" with its bearer token: on somebody else's
Wi-Fi that same address is somebody else's device, and the token would be
handed to it.

THE ANSWER. Two endpoints:

  * GET /api/connect/addresses -- signed in, so over the channel the phone
    already trusts (https, or the LAN it already proved). Returns the LAN and
    public addresses plus `server_id` and `lan_key`, a secret the phone keeps in
    its Keychain/Keystore.

  * POST /api/connect/prove -- no token, on purpose: it is asked BEFORE the
    phone will send one. The phone sends a fresh random nonce; only a server
    that knows `lan_key` can answer HMAC-SHA256(lan_key, nonce || server_id).
    An impostor at the same IP on another network cannot, so it never sees the
    token.

WHY PROVE ANSWERS ONLY ON THE LAN. An impostor could otherwise RELAY the nonce
to this server over the internet (the tunnel is public) and hand back a valid
answer. So /prove refuses anything that arrived through the tunnel -- a public
Host header, Cloudflare's headers, or a peer that is not a private address. A
relaying impostor would have to be on the owner's own LAN, where it could not
also hold the server's IP.

WHY THE KEY IS DERIVED, NOT STORED. `server_id` and `lan_key` are HMACs of the
install's own `jwt_secret` with fixed labels: stable across restarts and moves
(the secret travels with the install), different for every customer copy (each
gets its own secret), needing no table, column or file -- so nothing to migrate
on a live MySQL database and nothing for the bundler to carry or forget. HMAC is
one-way, so handing `lan_key` to a signed-in phone reveals nothing about the
signing secret. Rotating `jwt_secret` changes both, which is fine: it signs
every phone out too, and they fetch the new values at sign-in.

Every signed-in member of the household receives `lan_key`; the threat it
answers is a stranger's network, not a member of one's own household.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
import os

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import weburl
from ..config import settings
from ..database import get_db
from ..models import User
from ..ratelimit import rate_limit
from ..security import get_current_user

router = APIRouter(prefix="/api/connect", tags=["connect"])

_NONCE_BYTES = 32


def _derive(label: str) -> bytes:
    return hmac.new(settings.jwt_secret.encode("utf-8"),
                    f"safenest-connect/{label}".encode("utf-8"),
                    hashlib.sha256).digest()


def server_id() -> str:
    """A stable, non-secret id for this install (32 hex characters)."""
    return _derive("server-id")[:16].hex()


def lan_key() -> bytes:
    return _derive("lan-key")


def lan_key_b64() -> str:
    return base64.b64encode(lan_key()).decode("ascii")


def proof(nonce: bytes, sid: str | None = None) -> str:
    """HMAC-SHA256(lan_key, nonce || server_id), base64. The phone computes the
    same thing with the key it was given and compares in constant time."""
    sid = sid or server_id()
    mac = hmac.new(lan_key(), nonce + sid.encode("ascii"), hashlib.sha256).digest()
    return base64.b64encode(mac).decode("ascii")


def _is_private(host: str) -> bool:
    h = (host or "").strip().lower()
    if h.startswith("[") and "]" in h:                 # [::1]:8080
        h = h[1:h.index("]")]
    elif h.count(":") == 1:                            # 192.168.1.5:8080
        h = h.split(":")[0]
    if h == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False           # a name means the domain, i.e. the tunnel
    return ip.is_private or ip.is_loopback


def reached_on_lan(request: Request) -> bool:
    """True only for a request that came straight from the local network.

    All three must hold: no Cloudflare headers (the tunnel adds them and a LAN
    client has no reason to), a Host that is a private address rather than the
    domain, and a peer socket that is itself private or loopback.
    """
    for h in ("cf-connecting-ip", "cf-ray", "cf-visitor", "x-forwarded-host"):
        if request.headers.get(h):
            return False
    if not _is_private(request.headers.get("host", "")):
        return False
    peer = request.client.host if request.client else ""
    return _is_private(peer)


def _lan_port(request: Request) -> int:
    """The port uvicorn is actually listening on.

    From the socket (scope["server"]), not the URL: a request through the tunnel
    carries the domain in its Host header, so request.url.port reads 443 when
    the server is on 8080.
    """
    server = request.scope.get("server")
    if server and len(server) > 1 and server[1]:
        try:
            return int(server[1])
        except (TypeError, ValueError):
            pass
    try:
        return int(os.environ.get("PORT", "8080"))
    except ValueError:
        return 8080


@router.get("/addresses")
def addresses(request: Request, user: User = Depends(get_current_user),
              db: Session = Depends(get_db)):
    from .. import lanaccess
    rate_limit(request, "connect-addresses", limit=60, window=60)
    public = (weburl.public_url(db) or "").strip()
    if not public.lower().startswith("https://"):
        public = ""            # the phone never uses plain http over the internet
    return {
        "lan": lanaccess.lan_url(_lan_port(request)),
        "public": public,
        "server_id": server_id(),
        "lan_key": lan_key_b64(),
        # Display only: lets the phone say which Wi-Fi to join when a direct
        # connection fails. Trusted for nothing.
        "wifi": lanaccess.wifi_name(),
    }


@router.post("/prove")
def prove(request: Request, payload: dict = Body(...)):
    # Before the LAN check, so a flood is cut off however it arrives.
    rate_limit(request, "connect-prove", limit=30, window=60)
    if not reached_on_lan(request):
        # Not 401/403 with an explanation: an internet caller has no business
        # here at all, and the phone treats any failure as "not proven".
        raise HTTPException(404, "Not found")
    raw = payload.get("nonce") if isinstance(payload, dict) else None
    if not isinstance(raw, str):
        raise HTTPException(400, "nonce required")
    try:
        nonce = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "nonce must be base64")
    if len(nonce) != _NONCE_BYTES:
        raise HTTPException(400, f"nonce must be {_NONCE_BYTES} bytes")
    sid = server_id()
    return {"server_id": sid, "mac": proof(nonce, sid)}
