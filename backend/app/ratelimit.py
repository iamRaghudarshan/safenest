"""Sliding-window rate limiter for sensitive endpoints (sign-in, 2FA, vault
reveal, password checks).

The counts live in shared_state (the security_state table), not in this
process: a restart used to reset every limit, and a second worker process kept
its own counts, so an attacker got a fresh allowance per worker."""
from __future__ import annotations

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


def client_ip(request: Request) -> str:
    """Real visitor IP, resolved safely regardless of how the app is exposed."""
    peer = request.client.host if request.client else ""
    if peer in _LOOPBACK:
        cf = request.headers.get("cf-connecting-ip")
        if cf:
            return cf.strip()
        xff = request.headers.get("x-forwarded-for")
        if xff:
            return xff.split(",")[0].strip()
    return peer or "unknown"


def rate_limit(request: Request, bucket: str, limit: int, window: int,
               per: str | None = None) -> None:
    """Allow at most `limit` hits per `window` seconds for this `bucket`.

    Counted per visitor IP, or per `per` when given (an account id, say), so a
    guess that needs a signed-in session cannot be spread across addresses.
    Raises 429 with Retry-After when exceeded. Each bucket expires `window`
    seconds after its last hit, so it is judged by its own window."""
    now = time.time()
    who = per if per is not None else client_ip(request)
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
