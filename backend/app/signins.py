"""Signed-in devices: where an account is signed in, and removing one of them.

WHY THIS EXISTS
A session is a JWT. On its own a JWT cannot be withdrawn: the one lever there
was, users.token_version, retires every token of the account at once. So
"my phone was stolen" could only be answered by signing out everything, and
nothing could say where the account was signed in to begin with.

Now every session token carries a `sid` naming a UserSession row, and
security.get_current_user reads that row on every request (check() below).
Remove sets revoked_at, and that one device is refused on its next request,
however long its token still had to run. Refresh and every other re-issue keep
the same sid, so one device is one row for as long as it stays signed in.

Tokens issued before this existed carry no sid. Each one is given a stable id
derived from its own claims (legacy_sid), so it appears in the list and can be
removed like any other, and the token it renews into carries that id from then
on. Nobody is signed out by this change.

WHAT IT CANNOT DO
Photo and file links are signed URLs that live up to a day (signing.py) and do
not pass through here, so a removed device can still open a link it already
had until that link expires. Removing a device stops it reaching anything new.
"""
from __future__ import annotations

import hashlib
import ipaddress
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status

from . import ist

#: The 401 a removed device gets. The phone app recognises it by the words
#: "removed from your signed-in devices" and says so on its sign-in screen,
#: instead of the generic "your session has ended".
REMOVED = "This device was removed from your signed-in devices. Sign in again to use it."

#: How often a device's "last used" is written. Every request reads the row;
#: writing it on every request would turn every page load into a database write.
TOUCH_SECONDS = 300

#: Seen this recently counts as "Active now". Wider than TOUCH_SECONDS, or a
#: device in use would flicker between "Active now" and "5 minutes ago".
ACTIVE_SECONDS = 600

#: No token outlives 30 days (security.MAX_SESSION_MINUTES), so a row nobody has
#: used for longer is a device that has signed itself out by going quiet.
LIVE_DAYS = 30

#: Ended rows are kept this long, then deleted. Longer than any token can live,
#: so a revoked row is never forgotten while its token could still be presented.
KEEP_DAYS = 40

VIA_TEXT = {
    "password": "Signed in with password",
    "2fa": "Password and 2-step code",
    "qr": "Connected by QR code",
    "setup": "Signed in when it was set up",
    "earlier": "Signed in earlier",
}


# ------------------------------------------------------------ describing ---

_APP_AGENT = re.compile(
    r"^SafeNest/(?P<ver>[0-9A-Za-z.+_-]{1,24})\s*\((?P<sys>[^;()]{1,40});\s*(?P<model>[^()]{1,80})\)")


def _clean(text, limit: int = 60) -> str:
    """Printable, single-spaced, cut to `limit`. These strings come from devices."""
    s = "".join(ch if ch.isprintable() else " " for ch in str(text or ""))
    return " ".join(s.split())[:limit]


def describe(user_agent: str | None, device: str | None = None) -> dict:
    """What to call a device, from its User-Agent.

    The phone app (from 2.0.15) sends "SafeNest/<version> (<OS>; <model>)", which
    names it exactly. Older phone apps send Dart's default agent, and fall back to
    what they called themselves when they scanned the QR code. Anything else is a
    browser, named as people name one: "Chrome on Windows".
    """
    ua = (user_agent or "").strip()
    m = _APP_AGENT.match(ua)
    if m:
        model = _clean(m["model"]) or _clean(device) or "Phone"
        kind = "tablet" if "ipad" in model.lower() else "phone"
        return {"kind": kind, "name": model, "system": _clean(m["sys"], 40),
                "app": _clean(m["ver"], 24)}
    if ua.startswith("Dart/") or (not ua and device):
        return {"kind": "phone", "name": _clean(device) or "SafeNest app",
                "system": "", "app": ""}

    low = ua.lower()
    if "edg/" in low or "edga/" in low or "edgios/" in low:
        browser = "Edge"
    elif "opr/" in low or "opera" in low:
        browser = "Opera"
    elif "samsungbrowser/" in low:
        browser = "Samsung Internet"
    elif "firefox/" in low or "fxios/" in low:
        browser = "Firefox"
    elif "crios/" in low or "chrome/" in low or "chromium/" in low:
        browser = "Chrome"
    elif "safari/" in low:
        browser = "Safari"
    else:
        browser = ""

    if "iphone" in low:
        system, kind = "iPhone", "phone"
    elif "ipad" in low:
        system, kind = "iPad", "tablet"
    elif "android" in low:
        system, kind = "Android", ("phone" if "mobile" in low else "tablet")
    elif "windows" in low:
        system, kind = "Windows", "computer"
    elif "macintosh" in low or "mac os x" in low:
        system, kind = "Mac", "computer"
    elif "cros" in low:
        system, kind = "Chromebook", "computer"
    elif "linux" in low:
        system, kind = "Linux", "computer"
    else:
        system, kind = "", "computer"

    if browser and system:
        name = f"{browser} on {system}"
    elif browser:
        name = browser
    elif system:
        name = f"Browser on {system}"
    else:
        name = "Unknown device"
    return {"kind": kind, "name": name, "system": "", "app": ""}


#: The address ranges a home router hands out. Named, rather than ip.is_private,
#: which also counts documentation and other reserved blocks as "private".
_HOME = [ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "fc00::/7", "fe80::/10")]


def network(ip: str | None) -> str:
    """Where a device is, in the words the screen uses."""
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return "Over the internet"
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    if addr.is_loopback:
        return "On this computer"
    if any(addr in net for net in _HOME if net.version == addr.version):
        return "Home Wi-Fi"
    return "Over the internet"


def _day(d: datetime | None) -> str:
    return f"{d.day} {d.strftime('%b %Y')}" if d else ""


def _when(d: datetime | None) -> str:
    """22 Dec 2026, 9:41 pm"""
    if not d:
        return ""
    hour = d.hour % 12 or 12
    return f"{_day(d)}, {hour}:{d.minute:02d} {'pm' if d.hour >= 12 else 'am'}"


def seen_text(last: datetime | None, now: datetime) -> tuple[str, bool]:
    """("Active now", True) or ("Last used 3 days ago", False)."""
    if not last:
        return "Not used yet", False
    secs = max(0, (now - last).total_seconds())
    if secs <= ACTIVE_SECONDS:
        return "Active now", True
    mins = int(secs // 60)
    if mins < 60:
        return f"Last used {mins} minutes ago", False
    hours = mins // 60
    if hours < 24:
        return ("Last used an hour ago" if hours == 1
                else f"Last used {hours} hours ago"), False
    days = (now.date() - last.date()).days
    if days <= 1:
        return "Last used yesterday", False
    if days < 30:
        return f"Last used {days} days ago", False
    return f"Last used on {_day(last)}", False


# ------------------------------------------------------------------ ids ---

def new_sid() -> str:
    return secrets.token_urlsafe(18)          # 24 characters


def legacy_sid(payload: dict) -> str:
    """A stable id for a token issued before tokens carried one.

    Derived from the token's own claims, so every request with that token lands
    on the same row, and removing the row refuses the token from then on. The
    prefix keeps it from ever equalling an id new_sid() made.
    """
    raw = f"{payload.get('sub')}:{payload.get('iat')}:{payload.get('exp')}:{payload.get('ver')}"
    return "L" + hashlib.sha256(raw.encode()).hexdigest()[:31]


def sid_of(payload: dict) -> str:
    sid = payload.get("sid")
    if isinstance(sid, str) and 0 < len(sid) <= 40:
        return sid
    return legacy_sid(payload)


def _from_unix(value) -> datetime | None:
    try:
        when = datetime.fromtimestamp(float(value), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return when.astimezone(ist.TZ).replace(tzinfo=None)


def _agent(request) -> str:
    if request is None:
        return ""
    return (request.headers.get("user-agent") or "")[:255]


def _ip(request) -> str:
    if request is None:
        return ""
    from .ratelimit import client_ip
    return client_ip(request)[:64]


def _better_agent(old: str | None, new: str) -> str | None:
    """The User-Agent to keep. The app's own wins over a browser's.

    A phone hands its session to a web view for the spreadsheet editor
    (auth.handoff), and the web view's requests carry the phone's sid with a
    browser's agent. Taking that one would rename "Pixel 7" to "Chrome on
    Android" every time a sheet was opened.
    """
    if not new:
        return old
    if old and old.startswith("SafeNest/") and not new.startswith("SafeNest/"):
        return old
    return new


# -------------------------------------------------------------- the check ---

def check(db, user, payload: dict, request=None) -> str | None:
    """Refuse a removed device; keep its row up to date. Returns the sid.

    Called by get_current_user once the token's signature and lifetime are
    good and its account is active. Raises 401 for a removed device, a token
    whose version has moved on, or a sid that belongs to another account.

    If the table cannot be read at all (a database the migration has not
    reached), returns the sid without checking. Every token is still held to
    its signature, lifetime and token_version, which is everything that was
    checked before this table existed; failing every request instead would
    lock everybody out over a missing table.
    """
    from .models import UserSession

    cred = HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    sid = sid_of(payload)
    ver = int(payload.get("ver", -1))
    try:
        row = db.query(UserSession).filter(UserSession.sid == sid).first()
    except Exception as exc:
        db.rollback()
        print(f"[signins] session table unreadable, not checked: {exc}")
        return sid

    if row is not None and row.user_id != user.id:
        raise cred
    if row is not None and row.revoked_at is not None:
        if row.revoked_why in ("removed", "others"):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, REMOVED)
        raise cred
    if ver != int(user.token_version or 0):
        raise cred
    if request is None:
        return sid                       # a yes/no question; nothing to record

    now = ist.now()
    agent, ip = _agent(request), _ip(request)
    try:
        if row is None:
            # A token from before sids, or one whose row was tidied away after
            # it ended. Either way the token itself is good: record it.
            issued = _from_unix(payload.get("iat"))
            row = UserSession(sid=sid, user_id=user.id, via="earlier",
                              user_agent=agent or None, ip=ip or None, token_ver=ver,
                              created_at=issued or now, last_seen_at=now)
            db.add(row)
            db.commit()
            return sid
        stale = (not row.last_seen_at
                 or (now - row.last_seen_at).total_seconds() >= TOUCH_SECONDS)
        keep = _better_agent(row.user_agent, agent)
        if stale or (ip and ip != row.ip) or row.token_ver != ver or keep != row.user_agent:
            row.last_seen_at = now
            row.ip = ip or row.ip
            row.user_agent = keep
            row.token_ver = ver
            db.commit()
    except Exception as exc:
        # Two first requests racing to record the same token both try the
        # INSERT, and one meets the unique sid. Recording is a courtesy; the
        # request itself is fine.
        db.rollback()
        print(f"[signins] could not record {sid[:6]}…: {exc}")
    return sid


# ---------------------------------------------------------------- start ---

def start(db, user, request, via: str, device: str = "") -> str | None:
    """A new sign-in. Records the device, emails the owner if it is new, and
    returns the sid for the token. None if it could not be recorded, in which
    case the token carries no sid and is treated like one from before."""
    from .models import UserSession

    now = ist.now()
    sid = new_sid()
    agent, ip = _agent(request), _ip(request)
    try:
        purge(db, user.id)
        known = bool(agent and ip and db.query(UserSession.id).filter(
            UserSession.user_id == user.id,
            UserSession.user_agent == agent,
            UserSession.ip == ip).first())
        row = UserSession(sid=sid, user_id=user.id, via=via,
                          user_agent=agent or None, device=_clean(device) or None,
                          ip=ip or None, token_ver=int(user.token_version or 0),
                          created_at=now, last_seen_at=now)
        db.add(row)
        db.commit()
    except Exception as exc:
        db.rollback()
        print(f"[signins] could not record a sign-in: {exc}")
        return None
    user._session_id = sid
    if not known:
        _alert(db, user, row)
    return sid


def live_row(db, user, sid: str | None):
    """The row for `sid` if it is a live session of this user, else None."""
    from .models import UserSession
    if not sid:
        return None
    try:
        row = db.query(UserSession).filter(UserSession.sid == sid,
                                           UserSession.user_id == user.id).first()
    except Exception:
        db.rollback()
        return None
    if row is None or row.revoked_at is not None:
        return None
    if row.token_ver is not None and row.token_ver != int(user.token_version or 0):
        return None
    return row


# ---------------------------------------------------------------- lists ---

def _is_live(row, user, now: datetime) -> bool:
    if row.revoked_at is not None:
        return False
    if row.token_ver is not None and row.token_ver != int(user.token_version or 0):
        return False
    return bool(row.last_seen_at) and now - row.last_seen_at <= timedelta(days=LIVE_DAYS)


def entry(row, current_sid: str | None, now: datetime) -> dict:
    info = describe(row.user_agent, row.device)
    seen, active = seen_text(row.last_seen_at, now)
    current = bool(current_sid) and row.sid == current_sid
    if current:
        seen, active = "Active now", True
    return {
        "id": row.id,
        "name": info["name"],
        "kind": info["kind"],
        "system": info["system"],
        "app": info["app"],
        "via": row.via or "earlier",
        "how": VIA_TEXT.get(row.via or "earlier", VIA_TEXT["earlier"]),
        "since": _day(row.created_at),
        "seen": seen,
        "active": active,
        "network": network(row.ip),
        "ip": row.ip or "",
        "current": current,
    }


def listing(db, user, current_sid: str | None) -> list[dict]:
    """The account's live sessions: this device first, then most recent."""
    from .models import UserSession
    now = ist.now()
    purge(db, user.id)
    rows = [r for r in db.query(UserSession).filter(UserSession.user_id == user.id).all()
            if _is_live(r, user, now)]
    rows.sort(key=lambda r: (r.sid != current_sid, -(r.last_seen_at.timestamp())))
    return [entry(r, current_sid, now) for r in rows]


def is_app(row) -> bool:
    """True when this sign-in is the phone app, not a browser on a phone.

    The app names itself in its User-Agent from 2.0.15. Before that it sent
    Dart's own, or nothing but the name it gave when it scanned the QR code. And
    only the app can scan that code, so a sign-in made with one is the app
    whatever it sends.
    """
    ua = (row.user_agent or "").strip()
    return bool(_APP_AGENT.match(ua) or ua.startswith("Dart/") or row.via == "qr"
                or (not ua and row.device))


def phone_apps(db, user) -> list[str]:
    """The phone apps signed in to this account now, by name, newest first.

    What "your phone is connected" means on the welcome screen: a browser on a
    phone is not it, because a browser cannot save the phone's photos by itself.
    """
    from .models import UserSession
    now = ist.now()
    rows = [r for r in db.query(UserSession).filter(UserSession.user_id == user.id).all()
            if _is_live(r, user, now) and is_app(r)]
    rows.sort(key=lambda r: -(r.last_seen_at.timestamp()))
    return [describe(r.user_agent, r.device)["name"] for r in rows]


def remove(db, user, session_id: int, current_sid: str | None):
    """End one session. Returns the row, or None if there is no such live one."""
    from .models import UserSession
    row = (db.query(UserSession)
           .filter(UserSession.id == session_id, UserSession.user_id == user.id).first())
    if row is None or not _is_live(row, user, ist.now()):
        return None
    if current_sid and row.sid == current_sid:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "This is the device you are using. Sign out here instead.")
    row.revoked_at = ist.now()
    row.revoked_why = "removed"
    db.commit()
    return row


def sign_out_others(db, user, current_sid: str | None) -> int:
    """End every session but this one. Returns how many were live.

    Also moves token_version on, so a token this table has never seen (one from
    before sids, on a device not opened since) is refused as well. The caller
    hands back a fresh token for the device asking, at the new version.
    """
    from .models import UserSession
    now = ist.now()
    count = 0
    for row in db.query(UserSession).filter(UserSession.user_id == user.id,
                                            UserSession.revoked_at.is_(None)).all():
        if current_sid and row.sid == current_sid:
            continue
        if _is_live(row, user, now):
            count += 1
        row.revoked_at = now
        row.revoked_why = "others"
    user.token_version = int(user.token_version or 0) + 1
    mine = live_row_unchecked(db, user, current_sid)
    if mine is not None:
        mine.token_ver = user.token_version
        mine.last_seen_at = now
    db.commit()
    return count


def live_row_unchecked(db, user, sid: str | None):
    from .models import UserSession
    if not sid:
        return None
    return (db.query(UserSession)
            .filter(UserSession.sid == sid, UserSession.user_id == user.id,
                    UserSession.revoked_at.is_(None)).first())


def end(db, user, sid: str | None) -> bool:
    """This device signed itself out. True if there was a session to end."""
    row = live_row_unchecked(db, user, sid)
    if row is None:
        return False
    row.revoked_at = ist.now()
    row.revoked_why = "signed_out"
    db.commit()
    return True


def purge(db, user_id: int) -> None:
    """Delete this account's rows that ended, or went quiet, long enough ago that
    no token for them can still be presented."""
    from .models import UserSession
    cut = ist.now() - timedelta(days=KEEP_DAYS)
    try:
        db.query(UserSession).filter(
            UserSession.user_id == user_id,
            ((UserSession.revoked_at.isnot(None)) & (UserSession.revoked_at < cut))
            | (UserSession.last_seen_at < cut)).delete(synchronize_session=False)
        db.commit()
    except Exception as exc:
        db.rollback()
        print(f"[signins] purge skipped: {exc}")


# --------------------------------------------------------------- alerts ---

def alerts_on(db, user) -> bool:
    """"Email me when a new device signs in". Read through a query, not the
    attribute: the column is DEFERRED (models.User), and a database whose
    migration has not run would fail a lazy load. NULL, and a missing column,
    both mean on."""
    from .models import User
    try:
        value = db.query(User.new_device_alerts).filter(User.id == user.id).scalar()
    except Exception:
        db.rollback()
        return True
    return value is None or bool(value)


def set_alerts(db, user, on: bool) -> None:
    from .models import User
    try:
        db.query(User).filter(User.id == user.id).update(
            {User.new_device_alerts: 1 if on else 0}, synchronize_session=False)
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(409, "This server needs updating before this can be changed.")


def can_email(db, user) -> bool:
    from . import mailer
    try:
        return bool((user.email or "").strip()) and mailer.is_configured(db)
    except Exception:
        db.rollback()
        return False


def _noun(kind: str) -> str:
    return {"phone": "phone", "tablet": "tablet"}.get(kind, "browser")


def alert_text(brand: str, first_name: str, info: dict, how: str, when: str,
               where: str, ip: str) -> tuple[str, str]:
    """(subject, body) of the new-device email. Pure, so it can be read in a test."""
    noun = _noun(info["kind"])
    name = info["name"]
    if info.get("system"):
        name = f"{name} ({info['system']})"
    place = where if where == "On this computer" else (
        f"{'On your home Wi-Fi' if where == 'Home Wi-Fi' else where}"
        + (f", from {ip}" if ip else ""))
    subject = f"A new {noun} signed in to your {brand}"
    body = (
        f"Hello {first_name or 'there'},\n\n"
        f"A new {noun} signed in to your {brand}:\n\n"
        f"  {name}\n"
        f"  {how}\n"
        f"  {when}\n"
        f"  {place}\n\n"
        f"If this was you, there is nothing to do.\n\n"
        f"If it was not: on your computer, open Profile › Connect devices, click "
        f"Remove next to this {noun}, and then change your password.\n\n"
        f"You get this email when a new phone or browser signs in. To stop it, turn "
        f"off \"Email me when a new device signs in\" in the same place.\n\n"
        f"{brand}\n")
    return subject, body


def _alert(db, user, row) -> None:
    """Email the owner about a sign-in from somewhere new. Never raises: a mail
    problem must not turn a correct sign-in into a failed one."""
    try:
        if row.via == "earlier" or network(row.ip) == "On this computer":
            return
        if not alerts_on(db, user) or not can_email(db, user):
            return
        from . import mailer
        from .routers.branding import app_name
        info = describe(row.user_agent, row.device)
        first = (user.name or "").split()[0] if (user.name or "").split() else ""
        how = {"2fa": "Signed in with password and 2-step code"}.get(
            row.via, VIA_TEXT.get(row.via, VIA_TEXT["earlier"]))
        subject, body = alert_text(app_name(db), first, info, how,
                                   _when(row.created_at), network(row.ip), row.ip or "")
        mailer.enqueue(db, user.email, subject, body, kind="security")
    except Exception as exc:
        db.rollback()
        print(f"[signins] new-device email not sent: {exc}")
