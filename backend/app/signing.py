"""Short-lived signed URLs for private media.

Photo grids render hundreds of <img> tags, which cannot carry an Authorization
header. Instead the (authenticated, ownership-checked) list endpoints hand out
URLs carrying an HMAC that binds the file to one owner and an expiry — the same
shape as an S3 pre-signed URL. Nothing is guessable and nothing is permanent.
"""
import hashlib
import hmac
import time

from .config import settings



def _mac(owner_id: int, name: str, exp: int, key: str | None = None) -> str:
    msg = f"{owner_id}:{name}:{exp}".encode()
    k = (key if key is not None else settings.media_secret).encode()
    return hmac.new(k, msg, hashlib.sha256).hexdigest()[:32]


def sign(owner_id: int, name: str, ttl: int | None = None) -> str:
    """Return the `exp.mac` query token for one file belonging to one user."""
    exp = _bucketed_expiry(int(time.time()), ttl or settings.media_url_ttl)
    return f"{exp}.{_mac(owner_id, name, exp)}"


def _bucketed_expiry(now: int, ttl: int) -> int:
    """`now + ttl`, rounded UP to a bucket boundary (an hour for the 24 h TTL).

    With the raw `now + ttl` the token — and so the URL, which is the browser's
    cache key — changed every second, so every list refresh re-downloaded every
    thumbnail even though the response said max-age=3600. Rounded, the same file
    gets the same URL for the whole bucket and the browser cache works.

    Rounding up, never down: a URL is always valid for at least `ttl` (and at
    most ttl + bucket). The bucket is a quarter of the TTL capped at an hour, so
    a short-lived link stays short-lived."""
    bucket = max(1, min(3600, ttl // 4))
    return -(-(now + ttl) // bucket) * bucket


def verify(owner_id: int, name: str, token: str) -> bool:
    """Constant-time check that `token` was issued for this owner+file and is unexpired."""
    try:
        exp_s, mac = token.split(".", 1)
        exp = int(exp_s)
    except (ValueError, AttributeError):
        return False
    if exp < time.time():
        return False
    # During a rotation (docs/KEY_ROTATION.md) a URL handed out under the
    # previous secret stays valid until it expires; new ones use the new one.
    # Both are compared, so timing does not say which secret matched.
    ok = hmac.compare_digest(mac, _mac(owner_id, name, exp))
    if settings.media_secret_legacy:
        ok = hmac.compare_digest(mac, _mac(owner_id, name, exp, settings.media_secret_legacy)) or ok
    return ok
