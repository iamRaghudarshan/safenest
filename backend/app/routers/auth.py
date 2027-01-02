import hmac
import io
import ipaddress
import json
import os
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta

from fastapi import (APIRouter, Body, Depends, File, HTTPException, Request,
                     UploadFile, status)
from fastapi.responses import FileResponse
from PIL import Image
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import crypto, email_mfa, ist, shared_state, signins, totp
from .. import storage
from ..database import SessionLocal, get_db
from ..helpers import audit
from ..models import User, UserModule, UserSession
from ..ratelimit import rate_limit
from ..security import (check_password_strength, create_2fa_challenge,
                        spend_2fa_challenge,
                        create_token, get_current_user, hash_password,
                        licence_grants_admin, read_2fa_challenge,
                        verify_password)
from ..signing import sign, verify
# routers/storage.py, the recovery screen's own module, not app/storage.py above.
from .storage import _at_the_machine
# This computer's own id: public, stable, one per install (routers/connect.py).
# Every sign-in answer carries it, so the phone can tell which computer a copy
# of offline records belongs to before it shows any of them, with no second
# request -- and with none that a lapsed licence would refuse.
from .connect import server_id

router = APIRouter(prefix="/api/auth", tags=["auth"])

MAX_ATTEMPTS = 5
LOCK_MINUTES = 15
AVATAR_MAX = 8 * 1024 * 1024  # 8 MB upload cap
AVATAR_PX = 320               # stored size; avatars are only ever shown small
ALL_MODULES = ["loans", "cards", "insurance", "investments", "expenses", "reminders", "todo", "habits", "gallery", "vault", "documents", "notes", "memory", "track"]

# Compared against when the email doesn't exist, so a miss costs the same bcrypt
# work as a hit — otherwise response timing alone reveals which emails are real.
_DUMMY_HASH = hash_password("timing-equalisation-placeholder")


#: Failed sign-ins for addresses that have no account, in shared_state
#: ("ph:<email>" -> [count, locked until]). It only has to make a miss look
#: like a hit: the same MAX_ATTEMPTS / LOCK_MINUTES as a real account, whose
#: count lives in the users table and so also survives a restart.
_PHANTOM_TTL = 24 * 3600


def _phantom_failure(email: str) -> int:
    """Count a failure for a non-existent address; minutes left if now locked."""
    now = time.time()

    def step(cur):
        count, until = cur or (0, 0.0)
        if until > now:
            return [count, until], int((until - now) // 60) + 1
        count += 1
        if count >= MAX_ATTEMPTS:
            return [0, now + LOCK_MINUTES * 60], 0
        return [count, 0.0], 0

    # A real account answers 401 on the attempt that locks it and 423 after, so
    # this does too: the lock applies from the NEXT attempt.
    return shared_state.update(f"ph:{email}"[:190], step, ttl=_PHANTOM_TTL)


class LoginIn(BaseModel):
    email: str
    password: str


def public_user(u: User) -> dict:
    parts = (u.name or "").split()
    initials = ((parts[0][:1] if parts else "") + (parts[-1][:1] if len(parts) > 1 else "")).upper()
    avatar_url = (f"/api/auth/avatar/{u.id}/{u.avatar}?t={sign(u.id, f'avatar/{u.avatar}')}"
                  if u.avatar else None)
    return {
        "id": u.id, "name": u.name, "email": u.email, "role": u.role,
        "status": u.status, "phone": u.phone, "initials": initials,
        "avatar_url": avatar_url,
        # What this account may ACTUALLY do, not what its row says. The screens
        # were reading `role` and drawing User management, Licences and the
        # whole-installation export from it -- so an account whose row said admin
        # kept being offered all of it while every one of those calls came back
        # 403. Buttons that cannot work are worse than no buttons: the customer
        # reads them as things the supplier can do on their machine.
        #
        # Same rule as hosting.can_manage: the server decides, the screen asks.
        # Working it out in the frontend is how the two halves drift apart.
        "can_admin": licence_grants_admin(u) and u.role == "admin",
    }


def modules_for(u: User, db: Session) -> list[str]:
    if u.role == "admin":
        return ALL_MODULES
    rows = db.query(UserModule).filter(UserModule.user_id == u.id, UserModule.can_view == 1).all()
    return [r.module_key for r in rows]


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    # Per-IP throttle (on top of the per-account lockout below) — 10 tries / 5 min.
    rate_limit(request, "login", limit=10, window=300)
    email = body.email.strip().lower()
    user = db.query(User).filter(User.email == email).first()
    invalid = HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")

    if not user:
        verify_password(body.password, _DUMMY_HASH)  # constant-ish work on a miss
        audit(db, None, "login_failed", "user", None, {"email": email[:190]}, request=request)
        # An address with no account locks exactly like a real one, or five
        # wrong guesses answered "locked" for real accounts only and told an
        # attacker which emails exist (CWE-204).
        mins = _phantom_failure(email)
        if mins:
            raise HTTPException(status.HTTP_423_LOCKED, f"Account locked. Try again in {mins} min.")
        raise invalid

    # A LOCKED ACCOUNT IS REFUSED BEFORE THE PASSWORD IS LOOKED AT.
    #
    # This check used to sit after the password comparison, so during a lockout
    # a WRONG guess answered 401 and the RIGHT one answered 423 -- the lockout
    # told an attacker exactly when they had found the password, and every
    # guess made "while locked" was as good as one made before it. The only
    # brake left was the per-IP limit, which a handful of addresses walks past.
    # Now every attempt during the lock gets the same answer, whatever was
    # typed, and does not count towards (or extend) the lock.
    if user.locked_until and user.locked_until > ist.now():
        verify_password(body.password, _DUMMY_HASH)  # same work either way
        mins = int((user.locked_until - ist.now()).total_seconds() // 60) + 1
        audit(db, user.id, "login_locked", "user", user.id, request=request)
        raise HTTPException(status.HTTP_423_LOCKED, f"Account locked. Try again in {mins} min.")

    if not verify_password(body.password, user.password_hash):
        user.failed_logins = (user.failed_logins or 0) + 1
        if user.failed_logins >= MAX_ATTEMPTS:
            user.locked_until = ist.now() + timedelta(minutes=LOCK_MINUTES)
            user.failed_logins = 0
        db.commit()
        audit(db, user.id, "login_failed", "user", user.id, request=request)
        raise invalid

    # The password is correct from here on, so account-state messages no longer
    # leak anything to a stranger — only someone who already proved they know it.
    if user.status != "active":
        audit(db, user.id, "login_suspended", "user", user.id, request=request)
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account is suspended. Contact your administrator.")

    # THE SECOND FACTOR, if this account has one.
    #
    # No session token is issued here — only a short-lived challenge that says
    # "this password was right, now prove the other thing". Handing out the real
    # token and checking the code afterwards would make the second factor
    # decorative: anyone who could read the response already had the session.
    if _needs_second_factor(db, user):
        # failed_logins is NOT reset here. It is the one counter shared by both
        # steps, and zeroing it on every correct password meant somebody holding
        # the password could alternate "password, four wrong codes, password,
        # four wrong codes..." and never reach the lockout -- the second factor
        # was the door with no limit behind it after all. It is cleared when the
        # code is right (login_2fa), which is when the sign-in has actually
        # succeeded.
        user.locked_until = None
        db.commit()
        audit(db, user.id, "login_2fa_challenge", "user", user.id, request=request)
        # Named so the screen can offer the right thing, and so somebody who has
        # lost their phone is not left guessing that a recovery code goes in the
        # same box.
        methods = _methods(db, user)
        out = {
            "two_factor": True,
            "challenge": create_2fa_challenge(user),
            "methods": methods,
        }
        if "email" in methods:
            out["email_hint"] = email_mfa.mask(user.email)
        elif email_mfa.enabled(db, user):
            # Email codes are on for the account but this server can no longer
            # send mail. Said out loud so the screen can explain why only the
            # recovery codes are offered, instead of the option just vanishing.
            out["email_unavailable"] = True
        return out

    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = ist.now()
    db.commit()
    audit(db, user.id, "login", "user", user.id, request=request)
    sid = signins.start(db, user, request, "password")
    return {"token": create_token(user, sid=sid), "user": public_user(user),
            "modules": modules_for(user, db), "server_id": server_id()}


@router.post("/login/2fa")
def login_2fa(body: dict = Body(...), request: Request = None,
              db: Session = Depends(get_db)):
    """Finish a sign-in that asked for a code.

    Rate limited harder than the password step: six digits is 1,000,000
    possibilities, and an unthrottled endpoint turns that into an afternoon's
    work. The challenge is single-use and short-lived, so an attacker cannot
    keep one and grind at it either.
    """
    rate_limit(request, "login-2fa", limit=8, window=300)
    challenge = str(body.get("challenge") or "")
    code = str(body.get("code") or "")
    # Optional: "totp" | "email" | "recovery". Without it every method the
    # account has is tried in turn, which is what clients from before email
    # codes send.
    method = body.get("method") or None
    if method not in (None, "totp", "email", "recovery"):
        raise HTTPException(422, "Unknown sign-in method.")
    invalid = HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "That code is not right. Try the next one."
                            if method != "email" else "That code is not right.")

    seen = read_2fa_challenge(challenge)
    if not seen:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "That sign-in expired. Enter your password again.")
    uid, ver = seen
    user = db.query(User).filter(User.id == uid).first()
    if not user or not _needs_second_factor(db, user):
        raise invalid
    # A challenge outlives a password change by up to five minutes otherwise.
    # Everything else keyed to token_version dies the moment it is bumped; this
    # was the one door left open behind it.
    if int(user.token_version or 0) != ver:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "That sign-in expired. Enter your password again.")
    # Wrong codes lock the account below; a challenge minted BEFORE the lock
    # must not keep working through it, or each one is five more guesses that
    # the lockout never sees.
    if user.locked_until and user.locked_until > ist.now():
        mins = int((user.locked_until - ist.now()).total_seconds() // 60) + 1
        audit(db, user.id, "login_locked", "user", user.id, request=request)
        raise HTTPException(status.HTTP_423_LOCKED, f"Account locked. Try again in {mins} min.")

    if _consume_second_factor(db, user, code, method):
        # Burn it BEFORE handing back a session, so a correct code plus a
        # captured challenge cannot be replayed into a second one.
        spend_2fa_challenge(challenge)
        user.last_login_at = ist.now()
        user.failed_logins = 0
        db.commit()
        audit(db, user.id, "login", "user", user.id, request=request)
        sid = signins.start(db, user, request, "2fa")
        return {"token": create_token(user, sid=sid), "user": public_user(user),
                "modules": modules_for(user, db), "server_id": server_id()}

    # A wrong code counts towards the same lockout the password uses. Otherwise
    # the second factor would be the one door with no limit behind it.
    user.failed_logins = (user.failed_logins or 0) + 1
    if user.failed_logins >= MAX_ATTEMPTS:
        user.locked_until = ist.now() + timedelta(minutes=LOCK_MINUTES)
        user.failed_logins = 0
    db.commit()
    audit(db, user.id, "login_2fa_failed", "user", user.id, request=request)
    raise invalid


@router.post("/login/2fa/email")
def login_2fa_email(body: dict = Body(...), request: Request = None,
                    db: Session = Depends(get_db)):
    """Email a sign-in code to an account that has email codes on.

    Needs a live challenge — i.e. the password was right a moment ago — so this
    cannot be used to fill a stranger's inbox by knowing their address. Asking
    does not spend one of the challenge's tries (it is not a guess). Limited to
    one email a minute and five an hour per account (email_mfa.send_code), plus
    a per-address limit here for the endpoint itself.
    """
    rate_limit(request, "login-2fa-email", limit=10, window=300)
    expired = HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "That sign-in expired. Enter your password again.")
    seen = read_2fa_challenge(str(body.get("challenge") or ""), count=False)
    if not seen:
        raise expired
    uid, ver = seen
    user = db.query(User).filter(User.id == uid).first()
    if not user or int(user.token_version or 0) != ver:
        raise expired
    if user.locked_until and user.locked_until > ist.now():
        mins = int((user.locked_until - ist.now()).total_seconds() // 60) + 1
        raise HTTPException(status.HTTP_423_LOCKED, f"Account locked. Try again in {mins} min.")
    if not email_mfa.enabled(db, user):
        raise HTTPException(409, "Email codes are not turned on for this account.")
    if not email_mfa.available(db):
        raise HTTPException(409, "This server cannot send email right now. "
                                 "Use a recovery code instead.")
    out = email_mfa.send_code(db, user, email_mfa.LOGIN)
    audit(db, user.id, "login_2fa_email_sent", "user", user.id, request=request)
    return out


def _totp_on(user: User) -> bool:
    return bool(user.two_factor_enabled and user.totp_secret_enc)


def _needs_second_factor(db: Session, user: User) -> bool:
    """Does signing in to this account need more than the password?

    Email codes count even when the server can no longer send mail — see
    email_mfa's docstring: failing open there would let "switch the mail server
    off" remove every account's second factor.
    """
    return _totp_on(user) or email_mfa.enabled(db, user)


def _methods(db: Session, user: User) -> list[str]:
    """What the sign-in screen may offer, in the order it should offer them."""
    out = []
    if _totp_on(user):
        out.append("totp")
    if email_mfa.enabled(db, user) and email_mfa.available(db):
        out.append("email")
    out.append("recovery")
    return out


def _require_password(db: Session, user: User, body: dict, request: Request,
                      action: str) -> None:
    """Changing how this account signs in needs the PASSWORD, not just a session.

    403 rather than 401 on purpose: the web client treats any 401 on an
    authenticated call as "the session died" and signs the tab out, so a typo
    in this box used to throw the owner back to the login screen.

    Counted per ACCOUNT as well as per address: whoever holds a stolen session
    could otherwise guess the password from many addresses at once.
    """
    rate_limit(request, "password-check", limit=10, window=900, per=f"u{user.id}")
    if not verify_password(str(body.get("password") or ""), user.password_hash):
        audit(db, user.id, f"{action}_bad_password", "user", user.id, request=request)
        raise HTTPException(status.HTTP_403_FORBIDDEN, "That password is not right.")


def _issue_recovery_codes(user: User) -> list[str]:
    codes = totp.new_recovery_codes()
    user.recovery_codes = json.dumps([totp.hash_recovery(c) for c in codes])
    return codes


# Last TOTP step accepted per account, in memory. The database column
# (users.totp_last_step) is the durable record; this covers a database whose
# migration has not run yet, and is checked under the lock either way so two
# requests carrying the same code cannot both pass the "unused" test.
_TOTP_STEPS: dict[int, int] = {}
_TOTP_LOCK = threading.Lock()


def _last_totp_step(db: Session, user: User) -> int | None:
    seen = [_TOTP_STEPS.get(user.id)]
    try:
        seen.append(db.query(User.totp_last_step).filter(User.id == user.id).scalar())
    except Exception:
        db.rollback()          # column not added yet; memory is the record
    seen = [int(s) for s in seen if s is not None]
    return max(seen) if seen else None


def _claim_totp_step(db: Session, user: User, step: int) -> bool:
    """Record `step` as used. False if it (or a later one) already was.

    A conditional UPDATE rather than read-then-write, so the database itself
    decides which of two simultaneous requests got there first.
    """
    from sqlalchemy import or_
    with _TOTP_LOCK:
        mem = _TOTP_STEPS.get(user.id)
        if mem is not None and step <= mem:
            return False
        try:
            n = (db.query(User)
                 .filter(User.id == user.id,
                         or_(User.totp_last_step.is_(None), User.totp_last_step < step))
                 .update({User.totp_last_step: step}, synchronize_session=False))
            db.commit()
            if n == 0:
                return False
        except Exception:
            db.rollback()
        _TOTP_STEPS[user.id] = step
        return True


def _accept_totp(db: Session, user: User, secret: str, code: str) -> bool:
    """A valid TOTP for a step not already used on this account."""
    step = totp.matching_step(secret, code, after=_last_totp_step(db, user))
    return step is not None and _claim_totp_step(db, user, step)


def _bump_sessions(user: User) -> None:
    """Retire every token minted so far for this account."""
    user.token_version = int(user.token_version or 0) + 1


def _client_adopts_token(body: dict) -> bool:
    """Has the caller said it will switch to the token in the response?

    Enabling 2FA and replacing recovery codes both answer with codes that are
    readable exactly once. The web screen that shows them still refreshes its
    status right after, with the OLD token — so retiring that token
    unconditionally would sign the tab out (api.ts drops to the login screen on
    any 401) and take the codes off the screen before they were written down.
    A client that sends {"adopt_token": true} gets its other sessions retired
    and a fresh token back; one that does not keeps today's behaviour. Once
    every client sends it this can become unconditional.
    """
    return bool(body.get("adopt_token"))


def _consume_second_factor(db: Session, user: User, code: str,
                           method: str | None = None) -> bool:
    """True if `code` is a valid, UNUSED TOTP, emailed code or recovery code.

    A recovery code is REMOVED as it is accepted — that is what makes it single
    use, and it is the difference between a spare key and a copied one. A TOTP
    is single use too: its time step is recorded and that step, and every one
    before it, is refused from then on. An emailed code is dropped on use and
    after five wrong guesses (email_mfa.verify).

    `method` narrows it to one kind; None tries every kind the account has on.
    TOTP is only accepted while it is ENABLED: /2fa/setup stores a secret before
    it is switched on, and an account protected by email codes alone must not
    be enterable with codes from a secret a stolen session just set up.
    """
    if method in (None, "totp") and _totp_on(user):
        secret = crypto.decrypt(user.totp_secret_enc)
        if secret and _accept_totp(db, user, secret, code):
            return True

    if method in (None, "email") and email_mfa.enabled(db, user):
        if email_mfa.verify(user.id, email_mfa.LOGIN, code):
            return True

    if method not in (None, "recovery"):
        return False
    stored = json.loads(user.recovery_codes or "[]")
    wanted = totp.hash_recovery(code)
    # compare_digest against each, rather than `in`, so the check does not leak
    # timing about how many codes remain or how close one was.
    for i, h in enumerate(stored):
        if hmac.compare_digest(h, wanted):
            stored.pop(i)
            user.recovery_codes = json.dumps(stored)
            db.commit()
            return True
    return False


@router.get("/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"user": public_user(user), "modules": modules_for(user, db),
            "server_id": server_id()}


@router.post("/refresh")
def refresh(request: Request, user: User = Depends(get_current_user)):
    """Swap a live session token for a fresh one — sliding renewal.

    Sessions now last 30 days (security.MAX_SESSION_MINUTES) instead of a year.
    A client that calls this when it opens, or once a day while in use, never
    sees a sign-in screen; a token that stops being used still dies on its own.
    Only a token that is valid right now can be renewed — an expired or
    retired one (password change, 2FA change, removal) gets 401 like anywhere
    else, so this cannot resurrect anything.
    """
    rate_limit(request, f"refresh:{user.id}", limit=30, window=300)
    from ..security import session_minutes
    return {"token": create_token(user), "expires_in": session_minutes() * 60}


@router.post("/logout")
def logout(request: Request, user: User = Depends(get_current_user),
           db: Session = Depends(get_db)):
    """This device is signing out. Ends its session, so the token stops working
    at once and the device leaves Profile > Connect devices, instead of
    lingering there as "last used 3 days ago" until the token runs out.

    The client forgets the token whatever this answers: signing out has to
    work offline, so this is the courtesy, not the mechanism.
    """
    if signins.end(db, user, getattr(user, "_session_id", None)):
        audit(db, user.id, "logout", "user", user.id, request=request)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Handing a signed-in session to a web view, without a second sign-in.
#
# The phone opens the spreadsheet editor — which is the web app's — inside a
# web view. That web view has no token: it is a fresh browser. Putting the real
# token in the URL would write it into the web view's history, the server's
# access log and every proxy between; so the phone asks for a CODE here (an
# authenticated call), puts only the code in the URL, and the page swaps it for
# a session the moment it loads. The code is random, lives ninety seconds, and
# dies on first use, so a URL that leaks afterwards opens nothing.
#
# Kept in shared_state, so a code minted by one server process can be redeemed
# by another. Stored under a SHA-256 of the code, never the code itself: the
# table then holds nothing that opens a session. It is still bound to the
# token_version, so a password change kills an outstanding code.

HANDOFF_SECONDS = 90


def _handoff_key(code: str) -> str:
    import hashlib
    return "ho:" + hashlib.sha256(code.encode()).hexdigest()


@router.post("/handoff")
def handoff(request: Request, user: User = Depends(get_current_user)):
    """A one-time code that becomes this session in another browser."""
    rate_limit(request, "handoff", limit=30, window=300)
    code = secrets.token_urlsafe(32)
    # The device's sid travels with the code, so the web view's session IS that
    # device's session: it is not listed as a second device, and removing the
    # phone signs its web view out with it (signins.py).
    entry = [user.id, int(user.token_version or 0), getattr(user, "_session_id", None)]
    shared_state.update(_handoff_key(code), lambda _c: (entry, None), ttl=HANDOFF_SECONDS)
    return {"code": code, "expires_in": HANDOFF_SECONDS}


@router.post("/handoff/redeem")
def redeem_handoff(body: dict = Body(...), request: Request = None,
                   db: Session = Depends(get_db)):
    """Spend a handoff code for a session. Single use; a wrong or old code is 401."""
    rate_limit(request, "handoff-redeem", limit=20, window=300)
    code = str(body.get("code") or "")
    # Read and delete in one step: used is gone, even with two redeems racing.
    entry = shared_state.update(_handoff_key(code), lambda c: (None, c), ttl=0) if code else None
    expired = HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "That link has expired. Open it again from the app.")
    if not entry:
        raise expired
    uid, ver = entry[0], entry[1]
    parent = entry[2] if len(entry) > 2 else None
    first_run = len(entry) > 3 and entry[3] == FIRST_RUN
    user = db.query(User).filter(User.id == uid).first()
    # A password change bumps token_version; a code minted before it must die
    # with the session it came from, like everything else keyed to it.
    if not user or user.status != "active" or int(user.token_version or 0) != ver:
        raise expired
    # And so must a code whose device was removed in the ninety seconds since.
    if parent and signins.live_row(db, user, parent) is None:
        raise expired
    if first_run:
        # Spent only by the browser on the computer that made it. Anything that
        # arrives through the web address or from another device on the Wi-Fi is
        # refused, and the code is gone either way (it was deleted on read).
        if not _own_browser(request):
            audit(db, user.id, "login_first_run_refused", "user", user.id, request=request)
            raise expired
        # No device handed this one over, so it is a sign-in of its own and is
        # listed, and can be removed, like any other.
        parent = signins.start(db, user, request, "setup")
        audit(db, user.id, "login_first_run", "user", user.id, request=request)
    else:
        audit(db, user.id, "login_handoff", "user", user.id, request=request)
    return {"token": create_token(user, sid=parent), "user": public_user(user),
            "modules": modules_for(user, db), "server_id": server_id()}


# ---------------------------------------------------------------------------
# First run: the browser opens already signed in.
#
# The first-run window has just had the owner choose a password. A second later
# the browser opened the app and asked for that same password again. So the
# launcher (packaging/runner.py) now makes a handoff code for the account it
# created and opens the browser with it. The page spends it exactly as it
# spends the phone's (frontend/src/handoff.ts), so nothing on the page is new.
#
# This is a function and NOT an endpoint, and that is the point: nothing that
# reaches this server over a network can ask for one. Only the process that
# created the account can, by calling it. It is also spent only from this
# computer (redeem_handoff above), and otherwise lives and dies like any
# handoff code: random, hashed at rest, ninety seconds, one use, and dead the
# moment the password changes.
#
# And it is only ever made for an account that is minutes old and that nobody
# has signed in to yet. That is what "first run" means, and it is checked here
# rather than left to the caller: whoever comes to call this later, an account
# that is already in use is signed in to properly, second step and all, and
# never through this.

FIRST_RUN = "first-run"

#: How long after an account is made its first-run code can still be made.
#: Generous on purpose: in between, Windows may be showing its firewall box
#: and waiting for an answer.
FIRST_RUN_MINUTES = 15


def _own_name(host: str | None) -> bool:
    """Is this Host header one of this computer's names for itself?

    '127.0.0.1:8080', 'localhost' and '[::1]:8080' are. A name that only starts
    like one of them ('127.0.0.1.example.com') is somebody else's.
    """
    name = (host or "").strip().lower()
    if name.startswith("["):
        name = name[1:].split("]")[0]
    elif ":" in name:
        name = name.rsplit(":", 1)[0]
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _own_browser(request: Request) -> bool:
    """Is this the browser on this very computer, at the address the launcher opened?

    Two things, and both must hold. It passes the same test as the records-folder
    buttons (_at_the_machine): it comes from loopback, nobody is carrying it in
    for somebody else, and it is not another site's page. And the address it asked
    for is this computer's own. The launcher opens http://127.0.0.1:<port>, while
    anything brought in through the web address names that address instead, which
    still shows when whatever carried it says nothing about itself.
    """
    try:
        _at_the_machine(request)
    except HTTPException:
        return False
    return _own_name(request.headers.get("host"))


def first_run_code(email: str, db: Session | None = None) -> str:
    """A one-time code that signs this computer's browser in as `email`.

    "" when that is not an active account made in the last few minutes that
    nobody has signed in to yet. The caller then simply opens the ordinary
    address and the sign-in page, which is what every launch did before.
    """
    own = db is None
    db = db or SessionLocal()
    try:
        user = db.query(User).filter(User.email == (email or "").strip().lower()).first()
        if not user or user.status != "active":
            return ""
        made = user.created_at
        if made is None or abs(ist.now() - made) > timedelta(minutes=FIRST_RUN_MINUTES):
            return ""
        if db.query(UserSession.id).filter(UserSession.user_id == user.id).first():
            return ""
        code = secrets.token_urlsafe(32)
        entry = [user.id, int(user.token_version or 0), None, FIRST_RUN]
        shared_state.update(_handoff_key(code), lambda _c: (entry, None), ttl=HANDOFF_SECONDS)
        return code
    finally:
        if own:
            db.close()


# ---------------------------------------------------------------------------
# Pairing a phone by QR code ("Connect my phone").
#
# The computer shows a QR code; the phone app scans it and is signed in, with
# nothing typed. The code inside is a handoff code with three differences:
#
#   * it lives two minutes, not ninety seconds: it has to survive somebody
#     fetching their phone, unlocking it and opening the app;
#   * it carries a pairing id, so the screen showing the code can ask whether
#     it has been used and say "connected" the moment the phone is in, without
#     the code itself ever travelling in a status request;
#   * it is redeemed by the phone app, never by a browser.
#
# Holding the code IS being this user, which is why the screen says so beside
# it, why it dies on first use, why only its hash is stored, and why it is
# bound to the token_version (a password change kills an outstanding code).

PAIR_SECONDS = 120
PAIR_DONE_SECONDS = 600


def _pair_key(code: str) -> str:
    import hashlib
    return "pair:" + hashlib.sha256(code.encode()).hexdigest()


def _pair_done_key(pair_id: str) -> str:
    import hashlib
    return "pairdone:" + hashlib.sha256(pair_id.encode()).hexdigest()


def _device_label(raw) -> str:
    """What the phone calls itself, cut down to something safe to show."""
    text = "".join(ch if ch.isprintable() else " " for ch in str(raw or ""))
    return " ".join(text.split())[:60]


@router.post("/pair")
def pair_start(request: Request, user: User = Depends(get_current_user)):
    """A one-time code for the QR code a phone scans to sign in as this user."""
    rate_limit(request, "pair", limit=30, window=300, per=str(user.id))
    code = secrets.token_urlsafe(24)
    pair_id = secrets.token_urlsafe(16)
    entry = [user.id, int(user.token_version or 0), pair_id]
    shared_state.update(_pair_key(code), lambda _c: (entry, None), ttl=PAIR_SECONDS)
    return {"code": code, "id": pair_id, "expires_in": PAIR_SECONDS}


@router.post("/pair/status")
def pair_status(request: Request, body: dict = Body(...),
                user: User = Depends(get_current_user)):
    """Has the phone used the code yet? Only ever answers the user who made it."""
    rate_limit(request, "pair-status", limit=240, window=300, per=str(user.id))
    pair_id = str(body.get("id") or "")[:64]
    done = shared_state.get(_pair_done_key(pair_id)) if pair_id else None
    if isinstance(done, dict) and done.get("uid") == user.id:
        return {"state": "connected", "device": done.get("device") or "",
                "at": done.get("at") or ""}
    return {"state": "waiting"}


@router.post("/pair/redeem")
def pair_redeem(body: dict = Body(...), request: Request = None,
                db: Session = Depends(get_db)):
    """The phone spends the scanned code for a session. Single use; 401 otherwise."""
    rate_limit(request, "pair-redeem", limit=20, window=300)
    code = str(body.get("code") or "")[:200]
    # Read and delete in one step, so two phones racing for one code cannot
    # both get in.
    entry = shared_state.update(_pair_key(code), lambda c: (None, c), ttl=0) if code else None
    expired = HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "That code has expired. Show a new one on your computer "
                            "and scan it again.")

    def refused(reason: str, uid=None) -> HTTPException:
        # The phone hears the same sentence whatever the reason, so the reason
        # is kept here instead. This server keeps no request log, and "every
        # code says expired" once had to be traced through the database.
        audit(db, uid, "login_pair_refused", "user", uid, {"reason": reason}, request=request)
        return expired

    if not entry or len(entry) != 3:
        raise refused("no live code: never made, already used, or past its two minutes")
    uid, ver, pair_id = entry
    user = db.query(User).filter(User.id == uid).first()
    if not user or user.status != "active":
        raise refused("account missing or not active", uid)
    if int(user.token_version or 0) != ver:
        raise refused("signed out everywhere after the code was made", uid)
    device = _device_label(body.get("device")) or "Phone"
    shared_state.update(
        _pair_done_key(pair_id),
        lambda _c: ({"uid": user.id, "device": device, "at": ist.fmt(ist.now())}, None),
        ttl=PAIR_DONE_SECONDS)
    audit(db, user.id, "login_pair", "user", user.id, {"label": device}, request=request)
    sid = signins.start(db, user, request, "qr", device=device)
    return {"token": create_token(user, sid=sid), "user": public_user(user),
            "modules": modules_for(user, db), "server_id": server_id()}


class ProfileIn(BaseModel):
    name: str


@router.put("/profile")
def update_profile(body: ProfileIn, request: Request,
                   user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Users may rename themselves but NOT change their own email — the address is
    the login identity and the admin's handle on the account, so only an admin can
    move it. Role and status are likewise off-limits here."""
    name = (body.name or "").strip()
    if len(name) < 2:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Name must be at least 2 characters")
    if len(name) > 120:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Name is too long")
    user.name = name
    user.updated_at = ist.now()
    db.commit()
    audit(db, user.id, "profile_update", "user", user.id, request=request)
    return {"user": public_user(user)}


@router.post("/avatar")
async def upload_avatar(file: UploadFile = File(...), request: Request = None,
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Store a square, downscaled JPEG as the user's profile picture."""
    raw = await file.read(AVATAR_MAX + 1)
    if not raw:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Empty file")
    if len(raw) > AVATAR_MAX:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Image too large (max 8 MB)")
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except Exception:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "That file isn’t a readable image")

    # Centre-crop to a square, then downscale — avatars are only ever shown small.
    img = img.convert("RGB")
    side = min(img.width, img.height)
    left, top = (img.width - side) // 2, (img.height - side) // 2
    img = img.crop((left, top, left + side, top + side)).resize((AVATAR_PX, AVATAR_PX), Image.LANCZOS)
    buf = io.BytesIO(); img.save(buf, format="JPEG", quality=88)

    name = f"{uuid.uuid4().hex}.jpg"
    old = user.avatar
    storage.save(storage.AVATARS, user.id, storage.ORIGINAL, name, buf.getvalue())
    user.avatar = name
    user.updated_at = ist.now()
    db.commit()
    if old and old != name:
        storage.remove(storage.AVATARS, user.id, storage.ORIGINAL, old)
    audit(db, user.id, "avatar_update", "user", user.id, request=request)
    return {"user": public_user(user)}


@router.delete("/avatar")
def remove_avatar(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.avatar:
        storage.remove(storage.AVATARS, user.id, storage.ORIGINAL, user.avatar)
    user.avatar = None
    user.updated_at = ist.now()
    db.commit()
    return {"user": public_user(user)}


@router.get("/avatar/{user_id}/{name}")
def get_avatar(user_id: int, name: str, t: str = ""):
    """Signed, expiring URL so an <img> tag can load it without a bearer header.

    No database session: the signature alone authorises it, and a session held
    by a streaming response is held until the last byte (database.release)."""
    if not storage.is_safe_name(name) or not verify(user_id, f"avatar/{name}", t):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    path = storage.media_path(storage.AVATARS, user_id, storage.ORIGINAL, name)
    if not os.path.isfile(path):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return FileResponse(path, media_type="image/jpeg", content_disposition_type="inline",
                        headers={"Cache-Control": "private, max-age=3600"})


class ChangePwIn(BaseModel):
    current_password: str
    new_password: str


@router.post("/change-password")
def change_password(body: ChangePwIn, request: Request,
                    user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    # Throttled: this endpoint is an oracle for the current password.
    rate_limit(request, "change-pw", limit=5, window=300)
    rate_limit(request, "password-check", limit=10, window=900, per=f"u{user.id}")
    if not verify_password(body.current_password, user.password_hash):
        audit(db, user.id, "password_change_failed", "user", user.id, request=request)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")
    check_password_strength(body.new_password)
    if body.new_password == body.current_password:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "New password must be different")
    user.password_hash = hash_password(body.new_password)
    # Retire every token minted before this change — including any an attacker holds.
    user.token_version = int(user.token_version or 0) + 1
    user.updated_at = ist.now()
    db.commit()
    audit(db, user.id, "password_change", "user", user.id, request=request)
    # Hand back a fresh token so the caller isn't logged out by its own change.
    return {"ok": True, "token": create_token(user)}


# ------------------------------------------------------- security status ---

@router.get("/security")
def security_status(user: User = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    """Profile > Security: this account's own protections, and the result of
    the last audit of SafeNest itself (security_audit.py)."""
    from .. import security_audit
    left = len(json.loads(user.recovery_codes or "[]"))
    two = _needs_second_factor(db, user)
    return {
        "account": {"two_factor": two, "recovery_left": left if two else None},
        "audit": {**security_audit.AUDIT, "total": security_audit.total()},
    }


# ------------------------------------------------------ deleting yourself ---
#
# Both stores require it (Google Play's account-deletion policy, App Store
# guideline 5.1.1(v)): somebody with an account must be able to delete it from
# inside the app, not only by asking an administrator. Same purge as the
# household screen and the admin list (accounts.purge) — every row, every file,
# the audit entries that name their records — so "deleted" means gone.
#
# The owner of a copy and the last administrator are refused, by the same rule
# every other deletion path uses: removing them leaves a copy nobody can open.
# The screen says so before anyone types a password (GET below).


@router.get("/delete-account")
def delete_account_info(user: User = Depends(get_current_user),
                        db: Session = Depends(get_db)):
    """Can this account delete itself, and what would go with it."""
    from .. import accounts
    reason = accounts.protected_reason(db, user)
    if reason is None and db.query(User).count() <= 1:
        reason = "This is the only sign-in on this copy."
    return {"allowed": reason is None, "reason": reason,
            "summary": accounts.summarise(db, user.id)}


@router.post("/delete-account")
def delete_account(body: dict = Body(...), request: Request = None,
                   user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    """Delete the signed-in account and everything it stored. Needs the
    password and the word DELETE, so a session alone — an unlocked phone on a
    table — cannot do it, and neither can a stray tap."""
    from .. import accounts
    rate_limit(request, f"delete-account:{user.id}", limit=6, window=600)
    if str(body.get("confirm") or "").strip().upper() != "DELETE":
        raise HTTPException(422, "Type DELETE to confirm.")
    _require_password(db, user, body, request, "account_delete")
    reason = accounts.protected_reason(db, user)
    if reason is None and db.query(User).count() <= 1:
        reason = "This is the only sign-in on this copy."
    if reason:
        raise HTTPException(409, reason)

    uid = user.id
    removed = accounts.purge(db, uid)
    db.delete(user)
    db.commit()
    # Logged with no user and no name or email: the record that a deletion
    # happened survives, the person it was about does not.
    audit(db, None, "account_self_delete", "user", uid,
          {"rows": removed.get("totalRows", 0), "files": removed.get("files", 0)},
          request=request)
    return {"deleted": True}



# ------------------------------------------------------------ two-factor ---
#
# Turned on by the account holder, for their own account, and never by an
# administrator for somebody else: a second factor somebody else set up is a
# second factor somebody else holds.
#
# Two methods, either or both: an authenticator app (TOTP) and codes sent by
# email. One set of recovery codes covers both. Every change — turning either
# on or off, replacing the recovery codes — asks for the PASSWORD as well as
# the session. Turning one ON used to need only the session, which let a stolen
# session switch on a second factor the owner did not hold and lock them out of
# their own account.


def _last_method_gone(db: Session, user: User) -> None:
    """Called after a method is switched off: with none left, the recovery
    codes and the "on since" date mean nothing and go too."""
    if not _totp_on(user) and not email_mfa.enabled(db, user):
        user.recovery_codes = None
        user.two_factor_at = None


@router.get("/2fa")
def two_factor_status(user: User = Depends(get_current_user),
                      db: Session = Depends(get_db)):
    """Which methods are on, whether email is possible here, recovery codes left.

    `enabled` keeps its old meaning — the authenticator app — for clients that
    predate email codes; `totp` says the same thing by name.
    """
    left = len(json.loads(user.recovery_codes or "[]"))
    totp_on = _totp_on(user)
    email_on = email_mfa.enabled(db, user)
    return {
        "enabled": totp_on,
        "totp": totp_on,
        "email": email_on,
        "email_available": email_mfa.available(db),
        "email_hint": email_mfa.mask(user.email),
        "any": totp_on or email_on,
        "recovery_left": left,
        "since": user.two_factor_at.isoformat() if user.two_factor_at else None,
    }


@router.post("/2fa/setup")
def two_factor_setup(request: Request, user: User = Depends(get_current_user),
                     db: Session = Depends(get_db)):
    """Make a secret and hand back what an authenticator app needs.

    NOT enabled yet. The secret is stored so the code they type next can be
    checked against it, but two_factor_enabled stays 0 until they prove the app
    is actually working — otherwise a mistyped setup locks somebody out of
    their own records with no way back in. A stored-but-not-enabled secret is
    never accepted at sign-in (_consume_second_factor checks _totp_on).
    """
    rate_limit(request, f"2fa-setup:{user.id}", limit=10, window=600)
    if user.two_factor_enabled:
        raise HTTPException(409, "Two-step sign-in is already on for this account.")

    secret = totp.new_secret()
    user.totp_secret_enc = crypto.encrypt(secret)
    db.commit()

    from .branding import app_name
    return {
        "secret": secret,                     # shown once, for typing by hand
        "uri": totp.provisioning_uri(secret, user.email, app_name(db)),
        "digits": totp.DIGITS,
        "period": totp.STEP,
    }


@router.post("/2fa/enable")
def two_factor_enable(body: dict = Body(...), request: Request = None,
                      user: User = Depends(get_current_user),
                      db: Session = Depends(get_db)):
    """Prove the app works AND the password, then turn it on and hand over
    a fresh set of recovery codes."""
    rate_limit(request, f"2fa-enable:{user.id}", limit=10, window=600)
    if user.two_factor_enabled:
        raise HTTPException(409, "Two-step sign-in is already on for this account.")
    if not user.totp_secret_enc:
        raise HTTPException(409, "Start the setup first.")
    _require_password(db, user, body, request, "2fa_enable")
    secret = crypto.decrypt(user.totp_secret_enc)
    # Through the same single-use check as sign-in, so the code typed here
    # cannot then be replayed into a sign-in in the same 90 seconds.
    if not _accept_totp(db, user, secret, str(body.get("code") or "")):
        raise HTTPException(422, "That code is not right. Check the time on your "
                                 "phone is set automatically, then try the next one.")

    codes = _issue_recovery_codes(user)
    user.two_factor_enabled = 1
    user.two_factor_at = user.two_factor_at or ist.now()
    # Every other session was signed in with the password alone. Turning the
    # second factor on is pointless if a session stolen before it stays open,
    # so they are retired; this one carries on with the token handed back.
    adopt = _client_adopts_token(body)
    if adopt:
        _bump_sessions(user)
    db.commit()
    audit(db, user.id, "2fa_enabled", "user", user.id, request=request)
    # The ONLY time these are readable. They are stored hashed, so this response
    # is the one chance to write them down — which the screen has to say.
    out = {"enabled": True, "recovery_codes": codes}
    if adopt:
        out["token"] = create_token(user)
    return out


@router.post("/2fa/disable")
def two_factor_disable(body: dict = Body(...), request: Request = None,
                       user: User = Depends(get_current_user),
                       db: Session = Depends(get_db)):
    """Turn the authenticator app off — and ask for the PASSWORD to do it.

    A session token is enough for most things and deliberately not for this: an
    unlocked phone left on a table should not be able to remove the second
    factor from an account. Email codes, if on, stay on — and so do the
    recovery codes, which cover them too.
    """
    rate_limit(request, f"2fa-disable:{user.id}", limit=6, window=600)
    _require_password(db, user, body, request, "2fa_disable")
    user.two_factor_enabled = 0
    user.totp_secret_enc = None
    _last_method_gone(db, user)
    _bump_sessions(user)
    db.commit()
    audit(db, user.id, "2fa_disabled", "user", user.id, request=request)
    return {"enabled": False, "token": create_token(user)}


@router.post("/2fa/recovery/new")
def two_factor_new_recovery(body: dict = Body(...), request: Request = None,
                            user: User = Depends(get_current_user),
                            db: Session = Depends(get_db)):
    """A fresh set, when the old ones are used up or were seen by somebody.

    Also password-guarded, and it REPLACES the old set — leaving the previous
    codes valid would mean "regenerate" quietly added spare keys instead of
    changing the lock.
    """
    rate_limit(request, f"2fa-recovery:{user.id}", limit=6, window=600)
    if not _needs_second_factor(db, user):
        raise HTTPException(409, "Two-step sign-in is not on for this account.")
    _require_password(db, user, body, request, "2fa_recovery")
    codes = _issue_recovery_codes(user)
    # Replacing the codes usually means somebody saw the old ones — and could
    # have used one to sign in already. Retire those sessions too.
    adopt = _client_adopts_token(body)
    if adopt:
        _bump_sessions(user)
    db.commit()
    audit(db, user.id, "2fa_recovery_replaced", "user", user.id, request=request)
    out = {"recovery_codes": codes}
    if adopt:
        out["token"] = create_token(user)
    return out


# ------------------------------------------------------------ email codes ---

@router.post("/2fa/email/start")
def email_mfa_start(body: dict = Body(...), request: Request = None,
                    user: User = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    """Step one of turning email codes on: check the password, send a code.

    The code goes to the account's own address, and the next step needs it —
    so turning this on proves both that the person knows the password and that
    the inbox is really theirs and really receiving. Turning on a factor for an
    address that never gets the mail is a lockout with extra steps.
    """
    rate_limit(request, f"2fa-email-start:{user.id}", limit=6, window=600)
    if email_mfa.enabled(db, user):
        raise HTTPException(409, "Email codes are already on for this account.")
    if not email_mfa.available(db):
        raise HTTPException(409, "This server is not set up to send email, so email "
                                 "codes cannot be turned on. Use an authenticator app instead.")
    _require_password(db, user, body, request, "2fa_email_start")
    out = email_mfa.send_code(db, user, email_mfa.ENABLE)
    audit(db, user.id, "2fa_email_code_sent", "user", user.id, request=request)
    return out


@router.post("/2fa/email/enable")
def email_mfa_enable(body: dict = Body(...), request: Request = None,
                     user: User = Depends(get_current_user),
                     db: Session = Depends(get_db)):
    """Step two: the code that arrived. Turns email codes on and hands over a
    fresh set of recovery codes, shown once."""
    rate_limit(request, f"2fa-email-enable:{user.id}", limit=10, window=600)
    if email_mfa.enabled(db, user):
        raise HTTPException(409, "Email codes are already on for this account.")
    if not email_mfa.pending(user.id, email_mfa.ENABLE):
        raise HTTPException(409, "That code has expired. Ask for a new one.")
    if not email_mfa.verify(user.id, email_mfa.ENABLE, str(body.get("code") or "")):
        raise HTTPException(422, "That code is not right. Check the latest email we sent.")

    email_mfa.set_enabled(db, user, True)
    codes = _issue_recovery_codes(user)
    user.two_factor_at = user.two_factor_at or ist.now()
    adopt = _client_adopts_token(body)
    if adopt:
        _bump_sessions(user)
    db.commit()
    audit(db, user.id, "2fa_email_enabled", "user", user.id, request=request)
    out = {"email": True, "recovery_codes": codes}
    if adopt:
        out["token"] = create_token(user)
    return out


@router.post("/2fa/email/disable")
def email_mfa_disable(body: dict = Body(...), request: Request = None,
                      user: User = Depends(get_current_user),
                      db: Session = Depends(get_db)):
    """Turn email codes off. Password required, other sessions retired — the
    same rules as switching the authenticator app off."""
    rate_limit(request, f"2fa-email-disable:{user.id}", limit=6, window=600)
    if not email_mfa.enabled(db, user):
        raise HTTPException(409, "Email codes are not on for this account.")
    _require_password(db, user, body, request, "2fa_email_disable")
    email_mfa.set_enabled(db, user, False)
    email_mfa.discard(user.id)
    db.flush()
    _last_method_gone(db, user)
    _bump_sessions(user)
    db.commit()
    audit(db, user.id, "2fa_email_disabled", "user", user.id, request=request)
    return {"email": False, "token": create_token(user)}
