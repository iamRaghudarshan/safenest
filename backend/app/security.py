import secrets
import time
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
# PyJWT rather than python-jose. python-jose pulls in `ecdsa`, which carries an
# unfixed Minerva timing vulnerability (PYSEC-2026-1325) that its maintainers
# have declared out of scope. This app only ever signs with HS256, so the flawed
# code was never reached — but a dependency with a permanent known-vulnerable
# status is not worth carrying for a library doing two lines of work. PyJWT does
# the same job and drops ecdsa, rsa and pyasn1 with it.
import jwt
from jwt import InvalidSignatureError, PyJWTError
from sqlalchemy.orm import Session

from . import shared_state
from .config import settings
from .database import get_db
from .models import User, UserModule

oauth2 = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)


def hash_password(p: str) -> str:
    # bcrypt has a 72-byte cap; PHP-created $2y$ hashes verify fine here too
    return bcrypt.hashpw(p.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(p: str, h: str) -> bool:
    try:
        return bcrypt.checkpw(p.encode()[:72], h.encode())
    except Exception:
        return False


MIN_PASSWORD_LEN = 12


def check_password_strength(pw: str) -> None:
    """Reject passwords that are trivially guessable. Length does most of the work;
    the character-class rule just stops 'aaaaaaaaaaaa'."""
    if len(pw or "") < MIN_PASSWORD_LEN:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"Password must be at least {MIN_PASSWORD_LEN} characters")
    if len(set(pw)) < 5:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Password is too repetitive — mix in more distinct characters")


# The longest a session token may live, whatever JWT_EXPIRE_MINUTES says.
#
# It was a year (config default and .env). A token is a bearer credential to
# somebody's whole financial history, and a year meant a phone sold, a laptop
# lent or a token copied out of a backup kept working for twelve months unless
# the password was changed. Thirty days, renewed by POST /api/auth/refresh while
# the app is in use, so somebody who opens it weekly never notices — and one
# that stops being used dies on its own.
MAX_SESSION_MINUTES = 30 * 24 * 60

# Tokens minted before this change carry no `iat` and up to a year of `exp`.
# Refusing them outright would sign every phone out the moment this ships; they
# are honoured until this date instead (30 days after release), by which time a
# client in use has refreshed onto a short token and the rest simply expire.
LEGACY_TOKEN_CUTOFF = datetime(2027, 1, 6, tzinfo=timezone.utc)


def session_minutes() -> int:
    return max(1, min(int(settings.jwt_expire_minutes or MAX_SESSION_MINUTES),
                      MAX_SESSION_MINUTES))


def create_token(user: User, sid: str | None = None) -> str:
    """A session token. `sid` names the device's row in user_sessions
    (signins.py); when it is not given, the one get_current_user found for this
    request is kept, so a refresh or a password change re-issues the SAME
    device's session rather than starting a new one."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "ver": int(user.token_version or 0),  # invalidated when the user's version moves on
        "iat": now,
        "exp": now + timedelta(minutes=session_minutes()),
    }
    sid = sid or getattr(user, "_session_id", None)
    if sid:
        payload["sid"] = sid
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


# How long somebody has to type a six-digit code after their password is
# accepted. Long enough to unlock a phone and open an app; short enough that a
# challenge left on a screen is not a way in later.
TWOFA_CHALLENGE_MINUTES = 5


# A challenge is a JWT, so by itself it carries no state and can be presented as
# many times as its five minutes allow. That is what this table fixes.
#
# It was not a theoretical hole: login_2fa's own docstring said "the challenge is
# single-use ... so an attacker cannot keep one and grind at it", and an
# end-to-end test signed in TWICE with one challenge and one code. The rate limit
# was doing all of the work the design credited to single use, and a rate limit
# is per-IP.
#
# Kept in shared_state (the security_state table) under "2fa:<jti>", so a
# restart does not hand a half-guessed challenge a fresh set of tries and a
# second worker process sees the same count. Each row expires with its
# challenge.
_2FA_MAX_ATTEMPTS = 5


def _2fa_key(jti: str) -> str:
    return f"2fa:{jti}"[:190]


def decode_token(token: str, **kw) -> dict:
    """jwt.decode under the live secret, then the previous one during a rotation.

    Only a bad SIGNATURE falls through to the legacy secret; an expired or
    malformed token fails exactly as before. See docs/KEY_ROTATION.md."""
    try:
        return jwt.decode(token, settings.jwt_secret,
                          algorithms=[settings.jwt_algorithm], **kw)
    except InvalidSignatureError:
        if not settings.jwt_secret_legacy:
            raise
        return jwt.decode(token, settings.jwt_secret_legacy,
                          algorithms=[settings.jwt_algorithm], **kw)


def create_2fa_challenge(user: User) -> str:
    """A token that proves the PASSWORD step passed, and nothing else.

    Deliberately not a session token with a flag on it. `typ` is checked on the
    way back in, and get_current_user rejects anything carrying it — so if this
    ever leaked into an Authorization header it would open nothing. A flag on a
    real token would have been one missing check away from skipping the second
    factor entirely.
    """
    payload = {
        "sub": str(user.id),
        "typ": "2fa",
        "ver": int(user.token_version or 0),
        # Names this one challenge so it can be spent. Without it every challenge
        # for a given user in a given five minutes is interchangeable.
        "jti": secrets.token_urlsafe(12),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=TWOFA_CHALLENGE_MINUTES),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def read_2fa_challenge(token: str, *, count: bool = True) -> tuple[int, int] | None:
    """The (user id, token_version) inside a live challenge, or None.

    `count=False` checks the challenge without spending one of its tries — for
    "email me a code", which is not a guess, and would otherwise use up the
    tries meant for typing the code that arrives.

    Counts the attempt. A challenge is allowed a few tries, because people mistype
    six digits and forcing a full re-login for one typo teaches them to turn the
    feature off — but it is a FEW, and they are spent whether the code was right
    or wrong. Call `spend_2fa_challenge` once the code verifies, so a success can
    never be replayed at all.
    """
    try:
        payload = decode_token(token)
        if payload.get("typ") != "2fa":
            return None
        uid = int(payload.get("sub"))
        ver = int(payload.get("ver", 0))
        jti = payload.get("jti")
        exp = float(payload.get("exp", 0))
    except (PyJWTError, TypeError, ValueError):
        return None

    # A challenge minted before this fix shipped has no jti and cannot be
    # tracked. Refuse it rather than wave it through: the window is five minutes,
    # so at worst somebody signs in again.
    if not jti:
        return None

    ttl = max(1.0, exp - time.time())

    def step(seen):
        seen = seen or {"tries": 0, "spent": False}
        if seen["spent"] or seen["tries"] >= _2FA_MAX_ATTEMPTS:
            return seen, False
        if count:
            seen["tries"] += 1
        return seen, True

    if not shared_state.update(_2fa_key(jti), step, ttl=ttl):
        return None
    return uid, ver


def spend_2fa_challenge(token: str) -> None:
    """Burn a challenge so a correct code cannot be presented twice."""
    try:
        payload = decode_token(token, options={"verify_exp": False})
        jti = payload.get("jti")
        exp = float(payload.get("exp", 0))
    except (PyJWTError, TypeError, ValueError):
        return
    if not jti:
        return
    shared_state.update(_2fa_key(jti),
                        lambda _cur: ({"tries": _2FA_MAX_ATTEMPTS, "spent": True}, None),
                        ttl=max(1.0, exp - time.time()))


def _lifetime_ok(payload: dict) -> bool:
    """Is this session inside the 30-day ceiling, however it was minted?

    `exp` alone is not enough: a token signed while the lifetime was a year
    carries a year of `exp`. So a token with an `iat` must also be younger than
    the ceiling (plus a minute of clock slack), and one without (minted before
    `iat` was added) is honoured only until LEGACY_TOKEN_CUTOFF.
    """
    now = datetime.now(timezone.utc)
    iat = payload.get("iat")
    if iat is None:
        return now < LEGACY_TOKEN_CUTOFF
    issued = datetime.fromtimestamp(float(iat), tz=timezone.utc)
    if issued > now + timedelta(minutes=1):
        return False                       # minted in the future: not ours
    return now - issued <= timedelta(minutes=MAX_SESSION_MINUTES + 1)


def get_current_user(token: str = Depends(oauth2), db: Session = Depends(get_db),
                     request: Request = None) -> User:
    cred_exc = HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    if not token:
        raise cred_exc
    try:
        payload = decode_token(token)
        # A half-finished sign-in is NOT a session. Without this, the challenge
        # handed out after a correct password would work as a bearer token and
        # the second factor could simply be skipped by using it directly.
        if payload.get("typ") == "2fa":
            raise cred_exc
        uid = int(payload.get("sub"))
        ver = int(payload.get("ver", -1))
        if not _lifetime_ok(payload):
            raise cred_exc
    except (PyJWTError, TypeError, ValueError):
        raise cred_exc
    user = db.query(User).get(uid)
    if not user or user.status != "active":
        raise cred_exc
    # The device this token belongs to: refused if it was removed from Profile >
    # Connect devices, and its "last used" kept current (signins.py). Before the
    # version check below, so a device signed out by "Sign out all other
    # devices" is told it was removed rather than just "not authenticated".
    from . import signins
    sid = signins.check(db, user, payload, request)
    # A password change / admin reset bumps token_version, retiring every older token.
    if ver != int(user.token_version or 0):
        raise cred_exc
    user._session_id = sid
    # The role is re-read from the database on every request, so a demotion takes
    # effect immediately instead of lingering until the token expires.
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required")
    if not licence_grants_admin(user):
        # A licensed copy has no administrator by design (see §10). The startup
        # sweep in main.py corrects the rows, but a sweep is a tidy-up and this is
        # the guarantee: whatever a row says, the signed licence decides, and it
        # decides on every request rather than once at boot.
        #
        # It matters because the row could be wrong. A customer was made an admin
        # by a first-run bug, and an admin can create more admins -- accounts the
        # sweep does not know to look for. This closes that off whether or not
        # anything was ever tidied.
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "This copy is licensed to be used, not administered.")
    return user


def licence_grants_admin(user: User) -> bool:
    """May this account act as an administrator on this installation?

    True everywhere except a licensed copy, where the Ed25519 licence is the
    authority: only the person it names, and only if it says `role: admin`.
    Nothing a customer can edit takes part in this decision.
    """
    if not settings.licensed_mode:
        return True
    from . import licensing
    payload = licensing.parse(licensing.read_token(settings.license_path),
                              settings.license_public_key_hex) or {}
    if payload.get("state") in (licensing.INVALID, licensing.MISSING):
        return False
    email = (payload.get("email") or "").strip().lower()
    return bool(email and payload.get("role") == "admin"
                and (user.email or "").strip().lower() == email)


def guard(module: str, action: str = "view"):
    """Dependency factory enforcing per-module RBAC (admins bypass)."""

    def _dep(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
        if user.role == "admin":
            return user
        perm = (
            db.query(UserModule)
            .filter(UserModule.user_id == user.id, UserModule.module_key == module)
            .first()
        )
        if not perm or not getattr(perm, f"can_{action}"):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"You don't have permission to {action} {module}")
        return user

    return _dep
