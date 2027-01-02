"""Sliding-window rate limiter for sensitive endpoints (sign-in, 2FA, vault
reveal, password checks).

The counts live in shared_state (the security_state table), not in this
process: a restart used to reset every limit, and a second worker process kept
its own counts, so an attacker got a fresh allowance per worker."""
from __future__ import annotations

import ipaddress
import time

from fastapi import HTTPException, Request, status

from . import shared_state

_PREFIX = "rl:"

# Forwarded-IP headers are only believed when the connection itself came from the
# loopback interface — i.e. from cloudflared / tailscale / a local reverse proxy.
# A client reaching the app directly (LAN HTTPS on 0.0.0.0:8443) can set any header
# it likes, so trusting these unconditionally would let anyone mint a fresh rate
# limit bucket per request and brute-force the login endpoint freely.
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def client_ip(request: Request) -> str:
    """Real visitor IP, resolved safely regardless of how the app is exposed.

    A forwarded value is used only when it IS an address. Any text at all used
    to be taken, so each made-up value was a fresh limit of its own."""
    peer = request.client.host if request.client else ""
    if peer in _LOOPBACK:
        for raw in (request.headers.get("cf-connecting-ip"),
                    (request.headers.get("x-forwarded-for") or "").split(",")[0]):
            value = (raw or "").strip()
            if value and _is_ip(value):
                return value
    return peer or "unknown"


def visitor(ip: str) -> str:
    """What ONE visitor controls: an IPv4 address, or an IPv6 /64 network.

    A home or phone on IPv6 is given a whole /64 (18 billion billion
    addresses) and may use any of them, so counting each address on its own
    gave every such visitor an endless supply of fresh limits: on the request
    form, on pairing and on sign-in (2 January 2027). An IPv4 address written
    inside IPv6 (::ffff:1.2.3.4) counts as that IPv4 address."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if addr.version == 6:
        if addr.ipv4_mapped:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def rate_limit(request: Request, bucket: str, limit: int, window: int,
               per: str | None = None) -> None:
    """Allow at most `limit` hits per `window` seconds for this `bucket`.

    Counted per visitor IP, or per `per` when given (an account id, say), so a
    guess that needs a signed-in session cannot be spread across addresses.
    Raises 429 with Retry-After when exceeded. Each bucket expires `window`
    seconds after its last hit, so it is judged by its own window."""
    now = time.time()
    who = per if per is not None else visitor(client_ip(request))
    key = f"{_PREFIX}{bucket}:{who}"[:190]

    def step(cur):
        hits = [t for t in (cur or []) if t > now - window]
        if len(hits) >= limit:
            return hits, int(window - (now - hits[0])) + 1
        hits.append(now)
        return hits, 0

    retry = shared_state.update(key, step, ttl=window)
    if retry:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many attempts. Please wait a bit and try again.",
            headers={"Retry-After": str(retry)},
        )


def reset() -> None:
    """Forget every count (tests)."""
    shared_state.delete_prefix(_PREFIX)


class _Compat:
    """`ratelimit._buckets.clear()` is what tests call between steps."""
    def clear(self) -> None:
        reset()


_buckets = _Compat()
