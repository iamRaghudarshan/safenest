"""Lightweight in-memory, per-IP sliding-window rate limiter for sensitive
endpoints (login, vault reveal). Single-instance app, so an in-process store is
sufficient."""
import time
from collections import deque
from threading import Lock

from fastapi import HTTPException, Request, status

# key -> (window seconds, hit times). The window is kept with the bucket so the
# clean-up judges each bucket by its OWN window: judged by the caller's, a
# 60-second route's clean-up emptied every one-hour sign-in counter that had
# been quiet for a minute, which reset the limit an attacker was under.
_buckets: dict[str, tuple[int, deque]] = {}
_lock = Lock()

# Past this many live buckets the quietest half is dropped. Every bucket is a
# distinct visitor address, so only somebody holding thousands of addresses
# can get here, and memory must not be what they win.
_MAX_BUCKETS = 20000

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


def _prune(now: float) -> None:
    """Caller holds the lock."""
    for k in [k for k, (w, dq) in _buckets.items() if not dq or dq[-1] <= now - w]:
        _buckets.pop(k, None)
    if len(_buckets) > _MAX_BUCKETS:
        by_last = sorted(_buckets, key=lambda k: _buckets[k][1][-1])
        for k in by_last[:len(by_last) // 2]:
            _buckets.pop(k, None)


def rate_limit(request: Request, bucket: str, limit: int, window: int,
               per: str | None = None) -> None:
    """Allow at most `limit` hits per `window` seconds for this `bucket`.

    Counted per visitor IP, or per `per` when given (an account id, say), so a
    guess that needs a signed-in session cannot be spread across addresses.
    Raises 429 with Retry-After when exceeded."""
    now = time.time()
    key = f"{bucket}:{per if per is not None else client_ip(request)}"
    with _lock:
        w, dq = _buckets.get(key) or (window, deque())
        _buckets[key] = (max(w, window), dq)
        while dq and dq[0] <= now - window:
            dq.popleft()
        if len(dq) >= limit:
            retry = int(window - (now - dq[0])) + 1
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Too many attempts. Please wait a bit and try again.",
                headers={"Retry-After": str(retry)},
            )
        dq.append(now)
        if len(_buckets) > 5000:
            _prune(now)
