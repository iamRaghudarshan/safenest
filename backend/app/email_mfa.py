"""A second factor by EMAIL — a six-digit code sent to the account's address.

Offered beside the authenticator app (totp.py), never instead of it being
possible: somebody without a smartphone, or who will not install an app, still
gets something better than a password alone.

WHY ONLY WHERE MAIL IS CONFIGURED. The code goes out through the SMTP settings
an administrator entered (mailer.py). With none, a code could never arrive, so
email codes cannot be turned on and are not offered at sign-in. An account that
already had them on when mail was later switched off is NOT waved through on its
password: the sign-in offers recovery codes (and the app, if that is on too).
Failing open there would make "turn off the mail server" a way to remove
everybody's second factor.

WHY IN MEMORY. A code lives ten minutes and the app is one uvicorn process,
like the 2FA challenge table in security.py. A restart forgets every pending
code, which costs somebody one "send it again" — and a code minted before a
restart was for a sign-in that may well have been the reason for it. If the app
is ever run with --workers this has to move to shared storage.

The codes are stored as an HMAC under the server's JWT secret, bound to the
account and the purpose, so a code asked for while turning the feature on cannot
finish a sign-in and vice versa, and a memory dump does not hand out live codes.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import threading
import time
from collections import deque

from fastapi import HTTPException

from . import mailer
from .config import settings

CODE_TTL = 10 * 60          # seconds a code stays valid
CODE_DIGITS = 6
MAX_TRIES = 5               # wrong guesses at ONE code before it is thrown away
RESEND_GAP = 60             # at most one email per minute per account...
HOURLY_MAX = 5              # ...and five an hour, so this is not a mail cannon

LOGIN = "login"
ENABLE = "enable"

_lock = threading.Lock()
_codes: dict[tuple[int, str], dict] = {}     # (user id, purpose) -> {hash, exp, tries}
_sends: dict[int, deque] = {}                # user id -> send times, every purpose


# ------------------------------------------------------------- availability --

def available(db) -> bool:
    """Can this server send a code at all?"""
    try:
        return mailer.is_configured(db)
    except Exception:
        db.rollback()
        return False


def enabled(db, user) -> bool:
    """Has this account turned email codes on?

    Read through a query rather than the attribute: the column is DEFERRED (see
    models.User), and on a MySQL database whose migration has not run yet the
    lazy load would raise inside whatever request touched it. Missing column
    means nobody can have turned it on, so False is the true answer.
    """
    from .models import User
    try:
        return bool(db.query(User.mfa_email_enabled).filter(User.id == user.id).scalar())
    except Exception:
        db.rollback()
        return False


def set_enabled(db, user, on: bool) -> None:
    from .models import User
    try:
        db.query(User).filter(User.id == user.id).update(
            {User.mfa_email_enabled: 1 if on else 0}, synchronize_session=False)
    except Exception:
        db.rollback()
        raise HTTPException(409, "This server needs updating before email codes can be used.")


def mask(email: str) -> str:
    """r•••@gmail.com — enough to know which inbox to open, no more."""
    local, _, domain = (email or "").partition("@")
    if not domain:
        return "your email"
    return f"{local[:1]}•••@{domain}"


# -------------------------------------------------------------- the codes ---

def _digest(uid: int, purpose: str, code: str) -> str:
    msg = f"{uid}:{purpose}:{code}".encode()
    return hmac.new(settings.jwt_secret.encode(), msg, hashlib.sha256).hexdigest()


def _clean(code: str) -> str:
    return "".join(ch for ch in (code or "") if ch.isdigit())


def _reap(now: float) -> None:
    """Caller holds the lock."""
    for k in [k for k, v in _codes.items() if v["exp"] <= now]:
        _codes.pop(k, None)
    for uid in [u for u, dq in _sends.items() if not dq or dq[-1] <= now - 3600]:
        _sends.pop(uid, None)


def _wait_locked(uid: int, now: float) -> int:
    """Caller holds the lock."""
    dq = _sends.get(uid)
    if not dq:
        return 0
    while dq and dq[0] <= now - 3600:
        dq.popleft()
    wait = 0.0
    if dq and now - dq[-1] < RESEND_GAP:
        wait = dq[-1] + RESEND_GAP - now
    if len(dq) >= HOURLY_MAX:
        wait = max(wait, dq[0] + 3600 - now)
    return max(0, math.ceil(wait))


def retry_after(uid: int, now: float | None = None) -> int:
    """Seconds until this account may be sent another code (0 = now)."""
    now = time.time() if now is None else now
    with _lock:
        return _wait_locked(uid, now)


def pending(uid: int, purpose: str) -> bool:
    now = time.time()
    with _lock:
        e = _codes.get((uid, purpose))
        return bool(e and e["exp"] > now)


def discard(uid: int, purpose: str | None = None) -> None:
    with _lock:
        for k in [k for k in _codes if k[0] == uid and (purpose is None or k[1] == purpose)]:
            _codes.pop(k, None)


def send_code(db, user, purpose: str) -> dict:
    """Make a fresh code, email it, and remember only its digest.

    Rate limited PER ACCOUNT, not per address: the thing being protected is the
    owner's inbox and the mail server's reputation, and an attacker holding the
    password can come from as many addresses as they like. A new code replaces
    any earlier one for the same purpose, so at most one is ever live.

    Raises 429 (with Retry-After) when asked too often, 424 when the mail
    server refused. The send counts towards the limit even when it fails, so a
    broken SMTP server is not hammered by a resend button.
    """
    now = time.time()
    # Check and reserve under ONE lock, so two simultaneous requests cannot
    # both see an empty slot and both send.
    with _lock:
        wait = _wait_locked(user.id, now)
        if not wait:
            _reap(now)
            _sends.setdefault(user.id, deque()).append(now)
            _codes.pop((user.id, purpose), None)
    if wait:
        raise HTTPException(429, f"Please wait {wait} s before asking for another code.",
                            headers={"Retry-After": str(wait)})
    code = f"{secrets.randbelow(10 ** CODE_DIGITS):0{CODE_DIGITS}d}"

    subject, text, html = compose(db, code, purpose)
    # Sent directly, NOT through mailer.enqueue: the queue writes the body to the
    # mail_log table, which would leave every code readable in the database.
    ok, _msg = mailer.send(db, user.email, subject, text, html=html)
    if not ok:
        raise HTTPException(424, "The code could not be emailed. Try again in a minute, "
                                 "or use another way to sign in.")
    with _lock:
        _codes[(user.id, purpose)] = {"hash": _digest(user.id, purpose, code),
                                      "exp": now + CODE_TTL, "tries": 0}
    return {"sent": True, "email_hint": mask(user.email),
            "expires_in": CODE_TTL, "resend_in": RESEND_GAP}


def verify(uid: int, purpose: str, code: str) -> bool:
    """True once, for the live code. Wrong guesses count; the fifth kills it.

    The digest is computed and compared with compare_digest whether or not a
    code is pending, so timing says nothing about either.
    """
    code = _clean(code)
    wanted = _digest(uid, purpose, code)
    now = time.time()
    with _lock:
        e = _codes.get((uid, purpose))
        if not e:
            hmac.compare_digest(wanted, wanted)
            return False
        if e["exp"] <= now:
            _codes.pop((uid, purpose), None)
            return False
        if len(code) == CODE_DIGITS and hmac.compare_digest(e["hash"], wanted):
            _codes.pop((uid, purpose), None)        # single use
            return True
        e["tries"] += 1
        if e["tries"] >= MAX_TRIES:
            _codes.pop((uid, purpose), None)
        return False


# --------------------------------------------------------------- the email --

def compose(db, code: str, purpose: str) -> tuple[str, str, str]:
    """Subject, plain text and HTML. Short, no links — a code email with a
    link in it is exactly what a phishing copy looks like, and teaching people
    to expect one helps the copy."""
    from .routers.branding import app_name
    name = app_name(db)
    doing = ("to turn on email codes for your account" if purpose == ENABLE
             else "to finish signing in")
    subject = f"Your {name} verification code"
    text = (f"Your {name} code is {code}\n\n"
            f"Enter it {doing}. It expires in 10 minutes.\n"
            f"Never share this code with anyone.\n\n"
            f"If this wasn't you, someone may know your password - "
            f"change your password now.\n")
    html = mailer.alert_html(
        db, title=f"Your code: {code}",
        intro=f"Enter this code {doing}. Never share it with anyone.",
        rows=[("Code", code), ("Expires in", "10 minutes")],
        footer="If this wasn't you, someone may know your password - "
               "change your password now.",
        emoji="🔐")
    return subject, text, html


def _reset_for_tests() -> None:
    with _lock:
        _codes.clear()
        _sends.clear()
