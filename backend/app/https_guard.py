"""Send plain-HTTP visitors arriving through the tunnel to HTTPS.

WHY AT THE ORIGIN
Cloudflare's "Always Use HTTPS" is a dashboard switch on somebody's account — a
customer's copy may have it off, and nothing in this program could tell. A
request that reached the tunnel over plain http has already crossed the
internet in the clear once; answering it with the sign-in page (or a JSON body)
over the same plain connection invites the next request, with a password or a
token in it, to do the same. So the origin refuses to serve it and redirects.

WHO IS NEVER REDIRECTED
The phone app talks plain http to the computer on the home Wi-Fi (192.168.x.x),
and the desktop browser talks to 127.0.0.1. Neither carries a forwarding
header, and neither has a certificate to be redirected to — redirecting them
would simply break the app at home. So the decision is made ONLY from what the
tunnel adds:

  * CF-Visitor: {"scheme":"http"}   (cloudflared, always)
  * X-Forwarded-Proto: http         (cloudflared and most proxies)

and a request with neither is served exactly as before. A LAN client that
forges one of them only gets itself redirected, which costs nobody anything.

Pure ASGI rather than @app.middleware("http"): BaseHTTPMiddleware wraps every
response body in a streaming shim, and this sits in front of large media
downloads. It also never reads the request body.
"""
from __future__ import annotations

import json
import re

__all__ = ["HttpsRedirectMiddleware", "hsts_header_value", "forwarded_scheme"]

# A Host header we are willing to put in a Location. Anything else (spaces,
# slashes, "@", CRLF) is refused rather than echoed into a redirect.
_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?$")


def hsts_header_value(max_age: int = 63072000, include_subdomains: bool = True,
                      preload: bool = True) -> str:
    """The Strict-Transport-Security value. Defaults meet hstspreload.org's bar
    (two years, includeSubDomains, preload).

    Preload is a commitment, not a header: once the domain is on the browsers'
    built-in list, EVERY subdomain must serve HTTPS for as long as it is on it,
    and coming off takes months. Only send preload for a domain whose every
    subdomain is behind the tunnel.
    """
    out = f"max-age={int(max_age)}"
    if include_subdomains:
        out += "; includeSubDomains"
    if preload:
        out += "; preload"
    return out


def _header(scope, name: bytes) -> str | None:
    for k, v in scope.get("headers") or ():
        if k.lower() == name:
            return v.decode("latin-1")
    return None


def forwarded_scheme(scope) -> str | None:
    """'http' / 'https' as the tunnel saw the visitor, or None if not tunnelled.

    CF-Visitor first: cloudflared always sets it and it is JSON, so it cannot be
    a comma-joined list built up by intermediate hops. X-Forwarded-Proto may be
    a list ("http, https"); its FIRST value is the visitor's.
    """
    visitor = _header(scope, b"cf-visitor")
    if visitor:
        try:
            scheme = str(json.loads(visitor).get("scheme") or "").strip().lower()
            if scheme in ("http", "https"):
                return scheme
        except (ValueError, AttributeError):
            pass
    xfp = _header(scope, b"x-forwarded-proto")
    if xfp:
        scheme = xfp.split(",")[0].strip().lower()
        if scheme in ("http", "https"):
            return scheme
    return None


def _https_location(scope) -> str | None:
    host = (_header(scope, b"host") or "").strip()
    if not _HOST.match(host):
        return None
    name, _, port = host.partition(":")
    # :80 was the plain-http port; carrying it into an https URL would point at
    # nothing. Any other explicit port is kept as given.
    if port == "80":
        host = name
    path = scope.get("raw_path") or scope.get("path", "/").encode("utf-8")
    if isinstance(path, bytes):
        path = path.decode("latin-1")
    if not path.startswith("/") or path.startswith("//"):
        path = "/" + path.lstrip("/")      # never a scheme-relative Location
    query = scope.get("query_string") or b""
    if query:
        path += "?" + query.decode("latin-1")
    return f"https://{host}{path}"


class HttpsRedirectMiddleware:
    """301 to https for tunnelled plain-http requests; optional HSTS on https.

    `hsts`: a Strict-Transport-Security value (see hsts_header_value) to put on
    responses that arrived through the tunnel over HTTPS. None leaves HSTS to
    whatever the app already sends.
    """

    def __init__(self, app, hsts: str | None = None):
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        scheme = forwarded_scheme(scope)
        if scheme == "http":
            location = _https_location(scope)
            if location is None:
                await _plain(send, 400, b"Bad Request")
                return
            # 301 as asked for GET/HEAD. Anything with a body gets 308, the
            # permanent redirect that forbids turning a POST into a GET — a 301
            # there makes browsers drop the body and re-send as GET.
            method = scope.get("method", "GET").upper()
            status = 301 if method in ("GET", "HEAD") else 308
            await send({"type": "http.response.start", "status": status,
                        "headers": [(b"location", location.encode("latin-1")),
                                    (b"content-length", b"0"),
                                    (b"cache-control", b"no-store")]})
            await send({"type": "http.response.body", "body": b""})
            return

        if scheme == "https" and self.hsts:
            value = self.hsts.encode("latin-1")

            async def send_with_hsts(message):
                if message.get("type") == "http.response.start":
                    headers = [(k, v) for k, v in message.get("headers") or []
                               if k.lower() != b"strict-transport-security"]
                    headers.append((b"strict-transport-security", value))
                    message = {**message, "headers": headers}
                await send(message)

            await self.app(scope, receive, send_with_hsts)
            return

        await self.app(scope, receive, send)


async def _plain(send, status: int, body: bytes) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                            (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})
