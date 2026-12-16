"""One place where things that went WRONG are written down: errors.log.

Three sources share it, so a fault can be read in one file instead of being
pieced together from a phone screen, a browser console and a server window
nobody looks at:

- SERVER  an exception no route handled. The person gets a sentence and a
          short reference; the full traceback is written here under the same
          reference, so "it said ref 3f9c2a1b" finds the exact failure.
- WEB     the web app: a screen that failed to draw, or an error nothing in
          the page caught.
- PHONE   the same from the phone app.

Bounded on purpose. The client half is written by browsers and phones, so
entries are clipped, a client is limited to a few reports a minute, and the
file rolls over at 5 MB (one old copy kept). A diagnostic that can fill the
disk is a way to take the server down.
"""
from __future__ import annotations

import os
import threading
import time
import traceback
import uuid
from collections import defaultdict, deque

from fastapi import APIRouter, Body, Request

from . import ist
from .config import BACKEND_DIR

LOG = os.path.join(BACKEND_DIR, "errors.log")
MAX_BYTES = 5 * 1024 * 1024
_lock = threading.Lock()


def _write(lines: list[str]) -> None:
    try:
        with _lock:
            if os.path.exists(LOG) and os.path.getsize(LOG) > MAX_BYTES:
                os.replace(LOG, LOG + ".1")
            with open(LOG, "a", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
    except OSError:
        # Logging must never become the error it was recording.
        pass


def _clip(v, n: int) -> str:
    """One log line's worth of a client-supplied value.

    Every control character goes, newlines included: a report is written by
    whoever calls the endpoint, and a "message" carrying a line break could
    otherwise forge whole entries -- a fake SERVER line, say (CWE-117).
    """
    s = str(v if v is not None else "")[:n]
    return "".join(c if c.isprintable() else " " for c in s)


def _clip_block(v, n: int) -> str:
    """A stack trace: line breaks kept (each becomes an indented line), every
    other control character removed."""
    s = str(v if v is not None else "")[:n]
    return "\n".join("".join(c if c.isprintable() else " " for c in line)
                     for line in s.splitlines())


def new_ref() -> str:
    return uuid.uuid4().hex[:8]


def server_error(request: Request, exc: BaseException, ref: str) -> None:
    stamp = ist.now().strftime("%Y-%m-%d %H:%M:%S")
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    _write([f"{stamp}  SERVER ref={ref} {request.method} {request.url.path}",
            "    " + tb.rstrip().replace("\n", "\n    ")])


# ---------------------------------------------------------------- client reports

router = APIRouter(prefix="/api/system", tags=["system"])

_recent: dict[str, deque] = defaultdict(deque)
PER_MINUTE = 20


def _allowed(key: str) -> bool:
    now = time.monotonic()
    if len(_recent) >= 2000:         # bounded: a stream of new addresses must not grow it
        for k in [k for k, q in _recent.items() if not q or now - q[-1] > 60]:
            _recent.pop(k, None)
        if len(_recent) >= 2000:     # a burst inside one minute: drop the quietest half
            for k in sorted(_recent, key=lambda k: _recent[k][-1] if _recent[k] else 0)[:1000]:
                _recent.pop(k, None)
    q = _recent[key]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= PER_MINUTE:
        return False
    q.append(now)
    return True


@router.post("/client-error")
def client_error(request: Request, entries: list[dict] = Body(default=[])):
    """Errors the web or phone app hit, written to errors.log.

    No sign-in required: the failures most worth knowing about include the
    ones that happen before or during sign-in. That is why it is bounded
    (20 a minute per address, 10 entries a request, every field clipped) and
    why it only ever appends to a log - it reads nothing and changes nothing.
    """
    # The real visitor, not the tunnel's 127.0.0.1 -- or every internet caller
    # would share (and could use up) one allowance.
    from .ratelimit import client_ip
    ip = _clip(client_ip(request), 64)
    if not isinstance(entries, list) or not _allowed(ip):
        return {"ok": False}
    stamp = ist.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = []
    for e in entries[:10]:
        if not isinstance(e, dict):
            continue
        src = "PHONE" if e.get("source") == "phone" else "WEB"
        lines.append(f"{stamp}  {src} {_clip(e.get('where'), 80)} | {_clip(e.get('message'), 400)}"
                     f" | app {_clip(e.get('version'), 20)} | {_clip(e.get('agent'), 160)} | from {ip}")
        if e.get("stack"):
            lines.append("    " + _clip_block(e.get("stack"), 3000).replace("\n", "\n    "))
    if lines:
        _write(lines)
    return {"ok": True}
