"""Licences for copies of the app handed to other people.

Two halves live in this one file because they must agree exactly:

  * the publisher side — signs a licence with a private key that never leaves the
    machine that issues it;
  * the customer side — verifies that signature against a public key baked into
    the build, checks the expiry, and asks the publisher whether the licence has
    been revoked since.

Ed25519 rather than a shared secret: a symmetric key would have to ship inside
every customer's copy, and anyone holding it could mint their own licences.

WHAT THIS DOES AND DOES NOT DO
The licence runs on hardware the customer controls. They own the clock, the
binary and the disk, so a determined person can defeat any of this. What it does
buy: an ordinary user cannot keep using an expired copy, cannot promote
themselves to admin by editing the database (the role is inside the signature),
and cannot pass a working copy to someone else without also passing a licence
that names them. That is the honest bar — inconvenience, not prevention.
"""
from __future__ import annotations

import base64
import json
import re
import secrets
from datetime import date, datetime, timedelta

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey,
)

from . import ist
from .sysexe import sysexe

PREFIX = "FINMATE-1"
GRACE_DAYS = 3          # after expiry, still opens read-only so data can be exported

OK = "ok"
EXPIRING = "expiring"   # valid, but worth warning about
GRACE = "grace"         # expired, inside the export window
EXPIRED = "expired"
REVOKED = "revoked"
INVALID = "invalid"     # signature failed, or the file is not a licence
MISSING = "missing"
OFFLINE = "offline"     # the supplier has not been reached for OFFLINE_DAYS

BLOCKING = {EXPIRED, REVOKED, INVALID, MISSING, OFFLINE}

#: How long a copy runs without a single answer from its supplier. The check
#: is what hears of a withdrawn licence, and it failed open for ever: a copy
#: kept away from the supplier (one line in a firewall) never heard, and a
#: licence with no end date then ran for good (2 January 2027). Two months is
#: far past any ordinary outage, on either side, and the copy opens again by
#: itself within minutes of the supplier answering.
OFFLINE_DAYS = 60


# --------------------------------------------------------------------- encoding
def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _canonical(payload: dict) -> bytes:
    """The exact bytes that get signed.

    Sorted keys and no incidental whitespace: the verifier re-serialises the
    payload it parsed, and any difference in ordering or spacing would look like
    a forged signature.
    """
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


# ------------------------------------------------------------ publisher: keys
def new_keypair() -> tuple[str, str]:
    """(private_hex, public_hex). Run once; keep the private half secret."""
    private = Ed25519PrivateKey.generate()
    from cryptography.hazmat.primitives import serialization as ser
    raw_priv = private.private_bytes(
        encoding=ser.Encoding.Raw, format=ser.PrivateFormat.Raw,
        encryption_algorithm=ser.NoEncryption())
    raw_pub = private.public_key().public_bytes(
        encoding=ser.Encoding.Raw, format=ser.PublicFormat.Raw)
    return raw_priv.hex(), raw_pub.hex()


def _private_key(hex_key: str) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(hex_key))


def _public_key(hex_key: str) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(bytes.fromhex(hex_key))


def new_key_id() -> str:
    """Short, unmistakable, and safe in a URL — it goes in the revocation path.

    48 random bits ("L-3F2A9C1B04DE"), up from 32 on 2 January 2027: a key id
    is not a secret, but the fewer of them can be guessed, the less anyone can
    ask about licences they were never given. Still within the 16 characters
    the column and every reader allow; older ids stay valid."""
    return "L-" + secrets.token_hex(6).upper()


# ------------------------------------------------------------ publisher: issue
def issue(private_key_hex: str, *, key_id: str, name: str, email: str,
          days: int | None, role: str = "user", modules: list[str] | None = None,
          issuer: str = "", note: str = "", seats: int = 1) -> tuple[str, dict]:
    """Sign a licence. Returns (token, payload).

    `days` counts from today, so a 30-day licence issued today expires 30 days
    from today — not 30 days from whenever the customer first opens the app. The
    alternative (start on first run) needs the customer's copy to report back,
    which is exactly the dependency this design avoids.

    `days=None` issues a perpetual licence. It carries an explicit `perpetual`
    flag rather than simply omitting `expires`: a token that has merely *lost* its
    expiry date must stay INVALID, and telling "sold outright" apart from "damaged"
    is not something to infer from an absence.

    `seats` is how many sign-ins the household may have — the licence holder plus
    their family. 0 means unlimited.
    """
    if days is not None and days < 1:
        raise ValueError("A licence must be valid for at least one day")
    if seats < 0:
        raise ValueError("Seats cannot be negative")
    today = ist.today()
    payload = {
        "kid": key_id,
        "name": name.strip(),
        "email": email.strip().lower(),
        "role": role,
        "issued": today.isoformat(),
        "issuer": (issuer or "").rstrip("/"),
        "seats": int(seats),
    }
    if days is None:
        payload["perpetual"] = True
    else:
        payload["expires"] = (today + timedelta(days=int(days))).isoformat()
    if modules:
        payload["modules"] = sorted(modules)
    if note:
        payload["note"] = note[:200]
    signature = _private_key(private_key_hex).sign(_canonical(payload))
    return f"{PREFIX}.{_b64(_canonical(payload))}.{_b64(signature)}", payload


# ------------------------------------------------------------ customer: verify
def parse(token: str, public_key_hex: str) -> dict:
    """Decode and check a licence token.

    Returns the payload with a "state" added. Never raises for bad input — an
    unreadable licence is a state to display, not a crash on startup.
    """
    if not token or not token.strip():
        return {"state": MISSING}
    parts = token.strip().split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        # app_name() opens its own session and swallows every failure, which
        # matters here: this runs at boot, before anyone can be sure the database
        # is answering, and an unreadable licence must stay a state to display.
        from .routers.branding import app_name
        return {"state": INVALID, "reason": f"This is not a {app_name()} licence."}
    try:
        raw = _unb64(parts[1])
        payload = json.loads(raw)
        _public_key(public_key_hex).verify(_unb64(parts[2]), _canonical(payload))
    except InvalidSignature:
        return {"state": INVALID, "reason": "The licence signature does not match."}
    except Exception:
        return {"state": INVALID, "reason": "The licence file is damaged."}

    # One of the two must be present. A perpetual licence has no expiry date by
    # design; a damaged one has neither, and is still rejected. The signature has
    # already been checked, so `perpetual` here cannot be something the holder
    # added themselves.
    if not isinstance(payload, dict) or not (payload.get("expires")
                                             or payload.get("perpetual")):
        return {"state": INVALID, "reason": "The licence is missing its expiry."}
    return {**payload, "state": OK}


def evaluate(payload: dict, *, revoked: bool = False, today: date | None = None,
             warn_within: int = 7) -> dict:
    """Turn a verified payload into a state the app can act on."""
    if payload.get("state") in (MISSING, INVALID):
        return payload
    if revoked:
        return {**payload, "state": REVOKED,
                "reason": "This licence has been withdrawn by the supplier."}

    today = today or ist.today()

    # Sold outright: no expiry to compare against, so none of the date arithmetic
    # below applies. Revocation is still checked above — a perpetual licence can
    # be withdrawn, it just never lapses on its own.
    if payload.get("perpetual"):
        return {**payload, "state": OK, "days_left": None, "expires_on": None}

    try:
        expires = date.fromisoformat(payload["expires"])
    except (KeyError, TypeError, ValueError):
        return {**payload, "state": INVALID, "reason": "The expiry date is unreadable."}

    left = (expires - today).days
    out = {**payload, "days_left": left,
           "expires_on": ist.fmt(expires, with_time=False)}
    if left < -GRACE_DAYS:
        return {**out, "state": EXPIRED,
                "reason": f"This licence expired on {out['expires_on']}."}
    if left < 0:
        return {**out, "state": GRACE,
                "reason": (f"This licence expired on {out['expires_on']}. You can still "
                           f"read and export your data for {GRACE_DAYS + left} more day(s).")}
    if left <= warn_within:
        return {**out, "state": EXPIRING,
                "reason": (f"This licence expires in {left} day(s), on {out['expires_on']}."
                           if left else "This licence expires today.")}
    return {**out, "state": OK}


def is_blocked(state: str) -> bool:
    return state in BLOCKING


def runs_later(new: dict, old: dict) -> bool:
    """Does the licence `new` last longer than `old`? Both are parsed payloads.

    The one test a renewal has to pass before it replaces the licence a copy
    holds: a licence that never ends beats one that does, a later end date
    beats an earlier one, and anything else (the same date, an earlier one, a
    date that cannot be read) is not a renewal and is left alone.
    """
    if old.get("perpetual"):
        return False
    if new.get("perpetual"):
        return True
    try:
        return date.fromisoformat(new["expires"]) > date.fromisoformat(old["expires"])
    except (KeyError, TypeError, ValueError):
        return False


# 0 means unlimited, everywhere this appears.
UNLIMITED_SEATS = 0


def seats_allowed(payload: dict) -> int:
    """How many sign-ins this licence permits. 0 = unlimited.

    A licence issued before seats existed has no `seats` key, and defaults to 1 —
    which is exactly what those copies can do today, since only the licence holder
    has an account and a customer copy could not create more. Defaulting to
    unlimited would silently widen every licence already in the field.
    """
    raw = payload.get("seats")
    if raw is None:
        return 1
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return 1
    return max(0, n)


EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def looks_like_email(value: str) -> bool:
    return bool(EMAIL.match((value or "").strip()))


# ---------------------------------------------------------------- customer side
CHECK_EVERY_HOURS = 24
_runtime: dict = {"checked_at": None, "state": None}


def _sidecar(path):
    """Where the last revocation answer is remembered, next to the licence."""
    return path.with_name(path.name + ".check")


def read_token(path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def install_token(path, token: str) -> None:
    """Write a licence into place, replacing whatever was there."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token.strip() + "\n", encoding="utf-8")
    _sidecar(path).unlink(missing_ok=True)     # the old answer was about another licence
    _runtime.update({"checked_at": None, "state": None})


def _cached_revocation(path) -> dict:
    try:
        return json.loads(_sidecar(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _remember_revocation(path, kid: str, revoked: bool) -> None:
    try:
        _sidecar(path).write_text(json.dumps(
            {"kid": kid, "revoked": bool(revoked), "at": ist.now().isoformat()}),
            encoding="utf-8")
    except OSError:
        pass                                    # a read-only disk must not stop the app


def _running_version() -> str:
    # Imported here, not at module top: licensing is imported very early and
    # updates pulls in packaging paths; keeping it local avoids any import-order
    # surprise at boot. updates has no app-internal imports, so this is cheap.
    from . import updates
    return updates.current_version()


def about_this_copy() -> dict:
    """What a copy tells its supplier about itself.

    Kept to four facts, all about the machine and the build — never about the
    records. This exact dictionary is also what the copy shows its own owner, so
    the list cannot quietly grow beyond what was disclosed.
    """
    import platform as _p
    import socket as _s
    system = _p.system().lower()
    return {
        "platform": "mac" if system == "darwin" else ("windows" if system == "windows"
                                                      else "linux"),
        "os": (f"macOS {_p.mac_ver()[0]}" if system == "darwin"
               else f"{_p.system()} {_p.release()}")[:120],
        # The REAL running version, not a constant. This value is stored as the
        # copy's last_version on the publisher and shown to the owner, so a
        # hard-coded "2.0" made every copy — 3.14 included — report as 2.0 and
        # was mistaken for an out-of-date install.
        "version": _running_version(),
        "host": _s.gethostname()[:120],
    }


def machine_id() -> str:
    """A stable, hashed fingerprint of THIS computer — the anchor for the activation
    lock (Option B). Derived from a hardware/OS id so it survives a reinstall: a
    fresh install of the app on the same machine must read as the SAME machine, or a
    legitimate reinstall would be refused as "already activated elsewhere". Hashed
    so the raw id never travels.
    """
    import hashlib
    import platform as _p
    import subprocess
    raw = ""
    sysname = _p.system().lower()
    try:
        if sysname == "windows":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SOFTWARE\Microsoft\Cryptography") as k:
                raw = winreg.QueryValueEx(k, "MachineGuid")[0]
        elif sysname == "darwin":
            out = subprocess.check_output(
                [sysexe("ioreg"), "-rd1", "-c", "IOPlatformExpertDevice"], timeout=5).decode()
            for line in out.splitlines():
                if "IOPlatformUUID" in line:
                    raw = line.split('"')[-2]
                    break
        else:
            for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
                try:
                    raw = open(p, encoding="utf-8").read().strip()
                    if raw:
                        break
                except OSError:
                    pass
    except Exception:
        raw = ""
    if not raw:
        raw = _p.node()                     # last resort: the computer's name
    return hashlib.sha256(("safenest-machine:" + raw).encode()).hexdigest()[:64]


# A sentinel the customer side recognises to tell "server said no" from "could not
# reach the server" — the two must produce different messages at activation.
BIND_UNREACHABLE = "__bind_unreachable__"


def bind_machine(kid: str, issuer: str, mid: str, timeout: float = 8.0,
                 licence: str = "") -> tuple[bool, str]:
    """Ask the publisher to bind this licence to this machine, at activation time.

    Returns (allowed, reason). FAILS CLOSED: if the publisher is unreachable we do
    NOT activate. Option B is a lock — allowing activation offline would let a
    shared key be activated on a second machine while the server was down, which is
    exactly what it exists to prevent. That is the deliberate cost of B over the
    fail-open revocation check.
    """
    if not issuer or not kid or not mid:
        return False, BIND_UNREACHABLE
    import requests
    try:
        # The signed licence goes with the id: it proves this copy HOLDS the
        # licence, so knowing (or guessing) an id is not enough to bind it.
        body = {"key_id": kid, "machine_id": mid}
        if licence:
            body["licence"] = licence
        r = requests.post(f"{issuer.rstrip('/')}/api/licence/bind",
                          json=body, timeout=timeout)
        if r.status_code == 200:
            return True, ""
        try:
            reason = r.json().get("detail") or ""
        except Exception:
            reason = ""
        return False, reason or "This licence could not be activated on this computer."
    except Exception:
        return False, BIND_UNREACHABLE


def proof_headers(path) -> dict:
    """The signed licence this copy holds, sent with its daily check-in and
    message collection so the supplier knows it is this licence asking, and
    not somebody who only knows its key id. The supplier issued it, so nothing
    leaves that they do not already have. Empty when there is no licence."""
    try:
        token = (read_token(path) or "").strip()
    except Exception:
        token = ""
    return {"X-Licence": token} if token and len(token) <= 8192 else {}


def check_revoked(kid: str, issuer: str, path, timeout: float = 6.0) -> bool:
    """Has the supplier withdrawn this licence?

    Deliberately fails open. The customer's internet being down, or the
    publisher's laptop being asleep, must not brick a copy that holds a valid
    signature and an unexpired date — that would hand every outage to the
    customer as a broken app. The offline expiry is still enforced regardless,
    so failing open costs at most the remaining days of a licence being pulled
    early.
    """
    remembered = _cached_revocation(path)
    if not issuer or not kid:
        return bool(remembered.get("revoked"))

    import requests
    try:
        r = requests.get(f"{issuer.rstrip('/')}/api/licence/check/{kid}",
                         params=about_this_copy(), headers=proof_headers(path),
                         timeout=timeout)
        if r.status_code == 200:
            revoked = bool(r.json().get("revoked"))
            _remember_revocation(path, kid, revoked)
            _note_server_date(path, r.headers.get("Date", ""))
            return revoked
    except Exception:
        pass
    # Unreachable — trust the last answer we did get, if it was about this licence.
    return bool(remembered.get("revoked")) if remembered.get("kid") == kid else False


def fetch_renewal(path, public_key_hex: str, issuer: str = "", timeout: float = 8.0) -> bool:
    """Ask the supplier for a renewed licence for this copy, and put it in.

    True when a newer licence was installed. This is "renewal by itself": the
    supplier extends the licence on their side, and the copy collects the new
    date here with no key to type. It runs in the same background trip as the
    withdrawal check, so it adds no new moment at which the copy calls out.

    WHAT IS SENT: the licence this copy already holds, and the hashed id of
    this computer. The supplier issued the first and was sent the second at
    activation, so nothing leaves that they do not already have, and nothing
    about the records is asked for or sent (see about_this_copy).

    IT CAN ONLY MAKE THINGS BETTER. The answer is installed only when it
    verifies under the SAME public key as the licence held now, names the SAME
    key id, and runs later. A wrong or hostile answer is dropped, an
    unreachable supplier changes nothing, and nothing here ever raises: a copy
    whose internet is down keeps the licence it has.
    """
    held = read_token(path)
    seen = parse(held, public_key_hex)
    if seen.get("state") != OK:
        return False                       # nothing valid to renew FROM
    issuer = issuer or seen.get("issuer", "")
    if not issuer:
        return False
    import requests
    try:
        r = requests.post(f"{issuer.rstrip('/')}/api/licence/renew",
                          json={"licence": held, "machine_id": machine_id()},
                          timeout=timeout)
        token = r.json().get("token") if r.status_code == 200 else None
    except Exception:
        return False
    if not token or not isinstance(token, str):
        return False
    new = parse(token, public_key_hex)
    if (new.get("state") != OK or new.get("kid") != seen.get("kid")
            or not runs_later(new, seen)):
        return False
    try:
        install_token(path, token)
    except OSError:                        # a read-only disk must not stop the app
        return False
    return True


def _due_for_check(path, kid: str) -> bool:
    remembered = _cached_revocation(path)
    if remembered.get("kid") != kid:
        return True
    if remembered.get("revoked"):
        return False                            # already withdrawn; nothing to re-ask
    try:
        seen = datetime.fromisoformat(remembered["at"])
        return (ist.now() - seen).total_seconds() > CHECK_EVERY_HOURS * 3600
    except Exception:
        return True


def status(path, public_key_hex: str, issuer: str = "",
           allow_network: bool = False, force: bool = False) -> dict:
    """The licence state this copy should act on.

    `allow_network` is off by default and every request path leaves it off. A
    revocation check that reaches over the internet belongs on a background
    thread — put it inline and one unreachable publisher turns every single
    request into a six-second wait, which is a far worse failure than the licence
    being a day stale.
    """
    payload = parse(read_token(path), public_key_hex)
    if payload.get("state") in (MISSING, INVALID):
        return payload

    kid = payload.get("kid", "")
    issuer = issuer or payload.get("issuer", "")
    if allow_network and (force or _due_for_check(path, kid)):
        revoked = check_revoked(kid, issuer, path)
    else:
        revoked = bool(_cached_revocation(path).get("revoked"))
    today = effective_today(path)
    out = evaluate(payload, revoked=revoked, today=today)
    if out.get("state") in (OK, EXPIRING, GRACE) and issuer:
        away = days_without_answer(path, payload, today)
        if away is not None and away > OFFLINE_DAYS:
            return {**out, "state": OFFLINE, "days_away": away,
                    "reason": (f"This copy has not reached its supplier for {away} days, "
                               f"so it cannot tell whether its licence still stands. "
                               f"Connect this computer to the internet: it checks by "
                               f"itself and opens again within a few minutes.")}
    return out


# ------------------------------------------------------- the date and contact
def _seen_file(path):
    """The latest day this copy has known, next to the licence."""
    return path.with_name(path.name + ".seen")


def _latest_seen(path) -> date | None:
    try:
        return date.fromisoformat(_seen_file(path).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _note_seen(path, day: date) -> None:
    seen = _latest_seen(path)
    if seen and seen >= day:
        return
    try:
        _seen_file(path).write_text(day.isoformat() + "\n", encoding="utf-8")
    except OSError:
        pass                                    # a read-only disk must not stop the app


def effective_today(path) -> date:
    """Today, as far as the licence is concerned: never earlier than a day this
    copy has already seen, by its own clock or by its supplier's.

    The end date is checked against the computer's clock, so turning the clock
    back made an ended licence good again (2 January 2027). A clock set wrong by
    accident moves the other way only, and by as much as it was wrong.
    """
    today = ist.today()
    seen = _latest_seen(path)
    if seen and seen > today:
        return seen
    _note_seen(path, today)
    return today


def _note_server_date(path, header: str) -> None:
    """Remember the supplier's own date (its reply's Date header): the one
    clock on the way that the customer does not set."""
    if not header:
        return
    try:
        from email.utils import parsedate_to_datetime
        when = parsedate_to_datetime(header)
        _note_seen(path, when.astimezone(ist.TZ).date())
    except Exception:
        pass


def days_without_answer(path, payload: dict, today: date) -> int | None:
    """Days since the supplier last answered this copy about this licence.

    Counted from the last answer (the .check file), or from the day the licence
    was issued when this copy has had none yet. None when neither can be read.
    """
    last = None
    remembered = _cached_revocation(path)
    if remembered.get("kid") == payload.get("kid"):
        try:
            last = datetime.fromisoformat(remembered["at"]).date()
        except (KeyError, TypeError, ValueError):
            last = None
    if last is None:
        try:
            last = date.fromisoformat(payload.get("issued") or "")
        except ValueError:
            return None
    return max(0, (today - last).days)


def refresh(path, public_key_hex: str, issuer: str = "") -> dict:
    """Ask the publisher, then report. For the background refresher only."""
    return status(path, public_key_hex, issuer, allow_network=True, force=True)


CACHE_SECONDS = 60


def cached_status(path, public_key_hex: str, issuer: str = "") -> dict:
    """Licence state for the request path — memoised, and never touches the network.

    Verifying a signature is microseconds, but doing it plus two small file reads
    on every request to every endpoint is waste for an answer that changes at
    most once a day.
    """
    now = ist.now()
    seen, value = _runtime.get("checked_at"), _runtime.get("state")
    if value and seen and (now - seen).total_seconds() < CACHE_SECONDS:
        return value
    value = status(path, public_key_hex, issuer)
    _runtime.update({"checked_at": now, "state": value})
    return value


def forget() -> None:
    """Drop the memoised state — after installing a new licence."""
    _runtime.update({"checked_at": None, "state": None})


# ----------------------------------------------------------- announcements
def _seen_file(path):
    """Which announcements this copy has already stored."""
    return path.with_name(path.name + ".news")


def _last_seen(path) -> int:
    try:
        return int(json.loads(_seen_file(path).read_text(encoding="utf-8")).get("last", 0))
    except (OSError, ValueError, TypeError):
        return 0


def _remember_seen(path, last: int) -> None:
    try:
        _seen_file(path).write_text(json.dumps({"last": int(last)}), encoding="utf-8")
    except OSError:
        pass


def pull_announcements(db, path, public_key_hex: str, issuer: str = "",
                       timeout: float = 8.0) -> int:
    """Fetch anything the supplier has said, and store it as notifications.

    Runs on the same background thread as the revocation check, and for the same
    reason: a copy on somebody else's laptop cannot be pushed to, so it has to
    ask. Turning each message into an ordinary notification means it behaves like
    every other one — it waits in the bell if the phone was off, and survives a
    push that never arrived.
    """
    payload = parse(read_token(path), public_key_hex)
    if payload.get("state") in (MISSING, INVALID):
        return 0
    kid = payload.get("kid", "")
    issuer = (issuer or payload.get("issuer", "")).rstrip("/")
    if not (kid and issuer):
        return 0

    import requests
    last = _last_seen(path)
    try:
        r = requests.get(f"{issuer}/api/licence/announcements/{kid}",
                         params={"since": last}, headers=proof_headers(path),
                         timeout=timeout)
        if r.status_code != 200:
            return 0
        items = (r.json() or {}).get("items") or []
    except Exception:
        return 0                # unreachable supplier is not the customer's problem
    if not items:
        return 0

    from .models import Notification, User
    from . import ist as _ist
    stored = 0
    users = [uid for (uid,) in db.query(User.id).filter(User.status == "active").all()]
    for item in items:
        title = (item.get("title") or "")[:160]
        body = item.get("body") or ""
        if not title:
            continue
        for uid in users:
            db.add(Notification(user_id=uid, kind="system", title=title, body=body,
                                url=(item.get("url") or "/")[:255], is_read=0, pushed=0,
                                created_at=_ist.now()))
            stored += 1
    db.commit()
    _remember_seen(path, max(int(i.get("id", 0)) for i in items))
    return stored
