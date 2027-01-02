"""Issuing and withdrawing licences for copies of the app given to other people.

Three audiences, three prefixes, and the split matters:

  /api/licences        publisher, admin only — issue, extend, withdraw.
  /api/licence/check   public, no authentication — a customer's copy asking
                       whether its own licence still stands. It answers about
                       one key id at a time and reveals nothing else, because
                       anyone on the internet can call it.
  /api/licence         the local copy's own state, for its own screens.
"""
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

import time

from .. import cftunnel, ist, licensing, onboarding, shared_state, weburl
from ..config import settings
from ..database import get_db
from ..helpers import audit
from ..models import AddressHold, Broadcast, BroadcastReceipt, License, User, UserModule
from ..ratelimit import client_ip, rate_limit
from ..security import check_password_strength, hash_password, get_current_user, require_admin
from .auth import ALL_MODULES

router = APIRouter(prefix="/api/licences", tags=["licences"])
public = APIRouter(prefix="/api/licence", tags=["licence"])

APP_VERSION = "2.0"
MAX_DAYS = 3650          # ten years; anything longer is a typo, not a decision


def _cf_failed(what: str, exc: Exception) -> str:
    """What a CUSTOMER's copy is told when Cloudflare fails: a plain sentence.

    These routes answer anyone holding a licence, and Cloudflare's own text can
    carry the account and zone ids, or a whole API URL when the connection fails
    (found 1 January 2027). The detail goes to this server's log, where the
    publisher can read it."""
    print(f"[licence] Cloudflare could not {what}: {exc}", flush=True)
    return (f"Could not {what} just now. Nothing was changed on your computer. "
            "Please try again in a few minutes.")


def _days(body: dict) -> int | None:
    """Validity in days, or None for a licence that never expires.

    `int(body.get("days") or 30)` reads naturally and is wrong: 0 is falsy, so
    asking for a zero-day licence quietly issues a thirty-day one. Absent and
    zero have to be told apart explicitly.
    """
    # Perpetual is its own flag rather than days=0 or a huge number: "sold
    # outright" is a different thing from "valid for a very long time", and the
    # licence says so in as many words.
    if body.get("perpetual") in (True, "true", "1", 1):
        return None
    raw = body.get("days")
    if raw is None or raw == "":
        return 30
    try:
        days = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(422, "Validity must be a number of days")
    if not 1 <= days <= MAX_DAYS:
        raise HTTPException(422, f"Validity must be between 1 and {MAX_DAYS} days")
    return days


MAX_SEATS = 50           # a household, not a company; beyond this is a typo


def _seats(body: dict) -> int:
    """How many sign-ins the customer may create. 0 = unlimited.

    Same falsy-zero care as _days(): here 0 is a real and meaningful answer, so
    "not stated" has to be distinguished from "no limit" rather than collapsed.
    """
    if body.get("unlimited_seats") in (True, "true", "1", 1):
        return licensing.UNLIMITED_SEATS
    raw = body.get("seats")
    if raw is None or raw == "":
        return 1
    try:
        seats = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(422, "People allowed must be a number")
    if seats == licensing.UNLIMITED_SEATS:
        return seats
    if not 1 <= seats <= MAX_SEATS:
        raise HTTPException(422, f"People allowed must be between 1 and {MAX_SEATS}")
    return seats


def _require_publisher():
    if not settings.is_publisher:
        from .branding import app_name
        raise HTTPException(
            409, f"This copy of {app_name()} cannot issue licences — "
                 "it has no signing key.")


def _row(lic: License) -> dict:
    """One licence, with its live state worked out rather than stored.

    Storing "expired" would mean something has to notice the day it turns, and
    nothing here runs on a schedule. Computing it on read cannot drift.
    """
    payload = licensing.parse(lic.token or "", settings.license_public_key_hex)
    state = licensing.evaluate(payload, revoked=bool(lic.revoked_at))
    if lic.suspended_at and not lic.revoked_at and state.get("state") not in ("invalid", "missing"):
        state = {**state, "state": "suspended"}
    return {
        "id": lic.id,
        "key_id": lic.key_id,
        "name": lic.name,
        "email": lic.email,
        "role": lic.role,
        "note": lic.note,
        "issued_on": ist.fmt(lic.issued_on, with_time=False),
        "expires_on": ist.fmt(lic.expires_on, with_time=False) if lic.expires_on else None,
        "days_left": state.get("days_left"),
        # Read from the signed token, not the row: the token is what the
        # customer's copy actually enforces, and a row edited by hand must not be
        # able to disagree with it.
        "perpetual": bool(payload.get("perpetual")),
        "seats": licensing.seats_allowed(payload),
        "state": state.get("state"),
        "revoked_at": ist.fmt(lic.revoked_at),
        "revoke_reason": lic.revoke_reason,
        "bundle_at": ist.fmt(lic.bundle_at),
        "created_at": ist.fmt(lic.created_at),
        "hostname": lic.hostname,
        "url": f"https://{lic.hostname}" if lic.hostname else None,
        "hosted": bool(lic.hostname and lic.tunnel_id),
        "suspended": bool(lic.suspended_at),
        "suspended_at": ist.fmt(lic.suspended_at),
        "suspend_reason": lic.suspend_reason,
        # Activation lock (Option B): whether this key has been claimed by a machine.
        "activated": bool(lic.machine_id),
        "activated_at": ist.fmt(lic.activated_at),
        # What the copy last told us about itself.
        "last_seen": ist.fmt(lic.last_seen_at),
        "last_ip": lic.last_ip,
        "last_platform": lic.last_platform,
        "last_os": lic.last_os,
        "last_version": lic.last_version,
        "last_hostname": lic.last_hostname,
        "checkins": int(lic.checkins or 0),
        # Approved -> downloaded -> opened, for the Getting started column.
        "getting_started": onboarding.progress(lic),
    }


def issue_and_store(db: Session, *, name: str, email: str, days: int | None,
                    seats: int, note: str, created_by: int,
                    allow_duplicate: bool = False) -> tuple[License, str]:
    """Mint a signed licence and write its row — the shared core of issuing.

    Used by the storefront's approve endpoint so it cannot drift from create() on
    the essentials: a unique key id, the signed token, and the row that lets a
    licence be re-sent or withdrawn later. Hosting and account-creation are
    create()'s own extras and stay there — a storefront approval needs neither,
    because the customer activates a generic build and makes their own account at
    first run.

    Refuses a duplicate live licence for the same email (same rule as create), so
    approving a request from an existing customer routes to a renewal rather than
    a second copy, unless allow_duplicate is set.
    """
    e = (email or "").strip().lower()
    if not allow_duplicate:
        dup = (db.query(License)
               .filter(func.lower(License.email) == e, License.revoked_at.is_(None))
               .order_by(License.id.desc()).first())
        if dup:
            raise HTTPException(409,
                f"{e} already holds a licence ({dup.key_id}). Renew it instead, "
                "or choose 'issue a separate licence'.")
    key_id = licensing.new_key_id()
    while db.query(License).filter(License.key_id == key_id).first():
        key_id = licensing.new_key_id()
    token, _payload = licensing.issue(
        settings.license_signing_key_hex, key_id=key_id, name=name, email=email,
        days=days, role="user", issuer=weburl.public_url(db), note=note, seats=seats)
    now = ist.now()
    lic = License(key_id=key_id, name=name, email=email, role="user",
                  issued_on=ist.today(),
                  expires_on=None if days is None else ist.today() + ist.timedelta(days=days),
                  seats=seats, note=(note or "")[:200], token=token,
                  created_by=created_by, created_at=now, updated_at=now)
    db.add(lic)
    return lic, token


@router.get("")
def index(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    _require_publisher()
    rows = db.query(License).order_by(License.id.desc()).all()
    out = [_row(r) for r in rows]
    # Whether each customer's own web address is answering, in Cloudflare's word.
    # Absent means "not known" (no address, or Cloudflare did not answer), which
    # the screen must not show as "off".
    if any(r.tunnel_id for r in rows):
        states = onboarding.address_states()
        for r, o in zip(rows, out):
            st = states.get(r.tunnel_id or "")
            if st:
                o["address"] = {"status": st["status"], "since": ist.fmt(st["since"]),
                                "days": onboarding.days_since(st["since"])}
    live = sum(1 for r in out if r["state"] in (licensing.OK, licensing.EXPIRING))
    return {"licences": out, "live": live, "total": len(out),
            "public_key": settings.license_public_key_hex,
            "hosting": {"available": settings.licence_hosting_enabled,
                        "domain": settings.licence_domain}}


@router.get("/lookup")
def lookup(email: str = "", admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Does this email already hold a live (non-withdrawn) licence?

    The issue screen calls this as the address is typed, so an accidental duplicate
    is steered toward a renewal BEFORE anything is signed — rather than only being
    caught by the 409 on submit.
    """
    _require_publisher()
    e = (email or "").strip().lower()
    if not licensing.looks_like_email(e):
        return {"existing": None}
    lic = (db.query(License)
           .filter(func.lower(License.email) == e, License.revoked_at.is_(None))
           .order_by(License.id.desc()).first())
    return {"existing": _row(lic) if lic else None}


@router.post("")
def create(request: Request, body: dict = Body(...),
           admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Issue a licence, optionally creating the account that goes with it.

    The two are separate on purpose. Issuing to someone who already has an
    account (a renewal) must not try to create it again, and issuing a licence
    for a machine that has not been set up yet must not require inventing a
    password today.
    """
    _require_publisher()
    name = (body.get("name") or "").strip()
    email = (body.get("email") or "").strip().lower()
    days = _days(body)
    seats = _seats(body)

    if not name:
        raise HTTPException(422, "Name is required")
    if not licensing.looks_like_email(email):
        raise HTTPException(422, "A valid email address is required")

    # Do not silently issue a SECOND live licence to the same person — the slip that
    # quietly creates duplicate customers. An existing licence (even expired, as long
    # as it is not withdrawn) should be RENEWED, not duplicated. allow_duplicate is
    # the deliberate escape hatch for a genuine second household.
    if not body.get("allow_duplicate"):
        dup = (db.query(License)
               .filter(func.lower(License.email) == email, License.revoked_at.is_(None))
               .order_by(License.id.desc()).first())
        if dup:
            raise HTTPException(409,
                f"{email} already holds a licence ({dup.key_id}). Renew it instead, "
                "or choose 'issue a separate licence' to add another.")

    key_id = licensing.new_key_id()
    while db.query(License).filter(License.key_id == key_id).first():
        key_id = licensing.new_key_id()

    # Optional hosting: their own subdomain, provisioned here so the customer never
    # needs a Cloudflare account. Done before the licence row is written — if
    # Cloudflare refuses, nothing has been recorded that would need unpicking.
    host = {"hostname": None, "tunnel_id": None, "token": None}
    if body.get("hosting"):
        if not settings.licence_hosting_enabled:
            raise HTTPException(409, "Hosting is not set up on this server — add "
                                     "CF_API_TOKEN, CF_ACCOUNT_ID and CF_ZONE_ID.")
        label = (body.get("subdomain") or "").strip().lower() \
            or cftunnel.suggest_label(name, email)
        if not cftunnel.valid_label(label):
            raise HTTPException(422, "The address must be letters, numbers and hyphens only.")
        wanted = cftunnel.hostname_for(label)
        if db.query(License).filter(License.hostname == wanted,
                                    License.revoked_at.is_(None)).first():
            raise HTTPException(409, f"{wanted} is already in use by another licence.")
        try:
            host = cftunnel.provision(label)
        except cftunnel.CloudflareError as exc:
            raise HTTPException(502, f"Cloudflare: {exc}")

    token, payload = licensing.issue(
        settings.license_signing_key_hex, key_id=key_id, name=name, email=email,
        days=days, role="user", issuer=weburl.public_url(db),
        note=(body.get("note") or "").strip(), seats=seats)

    now = ist.now()
    lic = License(key_id=key_id, name=name, email=email, role="user",
                  issued_on=ist.today(),
                  # NULL expiry is what "never expires" looks like in the table.
                  expires_on=None if days is None
                  else ist.today() + ist.timedelta(days=days),
                  seats=seats,
                  note=(body.get("note") or "").strip()[:200], token=token,
                  hostname=host.get("hostname"), tunnel_id=host.get("tunnel_id"),
                  tunnel_token=host.get("token"),
                  created_by=admin.id, created_at=now, updated_at=now)
    db.add(lic)

    # Optionally create the sign-in that ships with the copy. Always a plain user:
    # the whole point is that the customer administers nothing.
    created_user = None
    if body.get("create_user"):
        password = body.get("password") or ""
        check_password_strength(password)
        if db.query(User).filter(User.email == email).first():
            raise HTTPException(409, "A user with that email already exists")
        created_user = User(name=name, email=email, password_hash=hash_password(password),
                            role="user", status="active", created_at=now, updated_at=now)
        db.add(created_user); db.flush()
        for m in ALL_MODULES:
            db.add(UserModule(user_id=created_user.id, module_key=m,
                              can_view=1, can_create=1, can_edit=1, can_delete=1))

    db.commit(); db.refresh(lic)
    audit(db, admin.id, "licence_issue", "licence", lic.id,
          # .get, not []: a perpetual licence carries no "expires" key at all, and
          # indexing it raised a KeyError that surfaced as a 500 with the licence
          # already written — issued, recorded, and reported as a server fault.
          {"label": f"{name} ({key_id})", "email": email,
           "days": days, "seats": seats,
           "expires": payload.get("expires", "never")}, request=request)
    return {**_row(lic), "token": token, "user_id": created_user.id if created_user else None}


@router.post("/{id}/extend")
def extend(id: int, request: Request, body: dict = Body(...),
           admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Re-sign for a longer run.

    A signature cannot be edited, so extending means issuing a fresh token under
    the same key id. The old one stays valid until its own expiry — there is no
    way to recall it, which is what withdrawal is for.

    HOW THE CUSTOMER GETS IT. A copy from RENEWS_BY_ITSELF_FROM on fetches the
    new licence by itself (renew() below, licensing.fetch_renewal). An older
    copy must still be given the new licence to put in.

    THE SIGN-INS ARE KEPT. Until 31 December 2026 this re-signed every licence
    with the default of ONE sign-in, whatever the family had: a household
    approved for five was quietly cut to one by its own renewal. The number
    now comes from the licence's own row, and can be changed here by sending
    `seats` or `unlimited_seats`.
    """
    _require_publisher()
    lic = db.query(License).get(id)
    if not lic:
        raise HTTPException(404, "Licence not found")
    if lic.revoked_at:
        raise HTTPException(409, "This licence is withdrawn — restore it before extending.")
    days = _days(body)
    seats = _seats(body) if ("seats" in body or "unlimited_seats" in body) else seats_of(lic)

    token, payload = licensing.issue(
        settings.license_signing_key_hex, key_id=lic.key_id, name=lic.name,
        email=lic.email, days=days, role=lic.role,
        issuer=weburl.public_url(db), note=lic.note or "", seats=seats)
    lic.token = token
    lic.seats = seats
    lic.issued_on = ist.today()
    # NULL is what "never expires" looks like in the table (see create()).
    lic.expires_on = None if days is None else ist.today() + ist.timedelta(days=days)
    lic.revoked_at = None            # extending an withdrawn licence reinstates it
    lic.revoke_reason = None
    lic.updated_at = ist.now()
    db.commit(); db.refresh(lic)
    audit(db, admin.id, "licence_extend", "licence", lic.id,
          {"label": f"{lic.name} ({lic.key_id})", "days": days, "seats": seats,
           "expires": payload.get("expires", "never")}, request=request)
    return {**_row(lic), "token": token}


def seats_of(lic: License) -> int:
    """The sign-ins this licence was given, for re-signing it.

    From the row, which is the publisher's own record of what was agreed. Only
    a licence from before seats existed has no number there, and that one is
    read from the token it carries (which says 1, as those copies do today).
    The row and not the token on purpose: a licence already cut to one sign-in
    by the old extend() still has its true number in the row, and gets it back
    the next time it is extended.
    """
    if lic.seats is not None:
        return max(0, int(lic.seats))
    return licensing.seats_allowed(licensing.parse(lic.token or "", _public_key_hex()))


@router.post("/{id}/revoke")
def revoke(id: int, request: Request, body: dict = Body(default={}),
           admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Withdraw a licence.

    Only bites once the customer's copy can reach this server — the signature it
    already holds stays cryptographically valid until its expiry. Withdrawal is
    therefore a same-week measure, not an instant kill switch.
    """
    _require_publisher()
    lic = db.query(License).get(id)
    if not lic:
        raise HTTPException(404, "Licence not found")
    lic.revoked_at = ist.now()
    lic.revoke_reason = (body.get("reason") or "").strip()[:200] or None
    lic.updated_at = ist.now()

    # If we host them, this is the part that bites immediately. Deleting the DNS
    # record stops their address resolving within seconds, which is the only
    # instant control here — the signed licence they hold stays cryptographically
    # valid until its expiry no matter what this row says.
    cut = {}
    if lic.hostname or lic.tunnel_id:
        try:
            cut = cftunnel.deprovision(lic.hostname or "", lic.tunnel_id or "")
            lic.tunnel_token = None          # no longer usable; do not keep it
            lic.tunnel_id = None
        except cftunnel.CloudflareError as exc:
            cut = {"error": str(exc)}

    db.commit(); db.refresh(lic)
    audit(db, admin.id, "licence_revoke", "licence", lic.id,
          {"label": f"{lic.name} ({lic.key_id})", "reason": lic.revoke_reason,
           "hosting": cut}, request=request)
    return {**_row(lic), "hosting_removed": cut}


@router.post("/{id}/suspend")
def suspend(id: int, request: Request, body: dict = Body(default={}),
            admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Stop a copy working, reversibly.

    Separate from withdrawal on purpose: an unpaid invoice is not a cancelled
    contract, and lifting a suspension must not require re-issuing a licence.
    Takes effect when that copy next reaches this server.
    """
    _require_publisher()
    lic = db.query(License).get(id)
    if not lic:
        raise HTTPException(404, "Licence not found")
    lic.suspended_at = ist.now()
    lic.suspend_reason = (body.get("reason") or "").strip()[:200] or None
    lic.updated_at = ist.now()
    db.commit(); db.refresh(lic)
    audit(db, admin.id, "licence_suspend", "licence", lic.id,
          {"label": f"{lic.name} ({lic.key_id})", "reason": lic.suspend_reason},
          request=request)
    return _row(lic)


@router.post("/{id}/unsuspend")
def unsuspend(id: int, request: Request, admin: User = Depends(require_admin),
              db: Session = Depends(get_db)):
    _require_publisher()
    lic = db.query(License).get(id)
    if not lic:
        raise HTTPException(404, "Licence not found")
    lic.suspended_at = None
    lic.suspend_reason = None
    lic.updated_at = ist.now()
    db.commit(); db.refresh(lic)
    audit(db, admin.id, "licence_unsuspend", "licence", lic.id,
          {"label": f"{lic.name} ({lic.key_id})"}, request=request)
    return _row(lic)


@router.post("/{id}/notice")
def notice(id: int, request: Request, body: dict = Body(...),
           admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """A message for one customer rather than everyone."""
    _require_publisher()
    lic = db.query(License).get(id)
    if not lic:
        raise HTTPException(404, "Licence not found")
    title = (body.get("title") or "").strip()[:160]
    text = (body.get("body") or "").strip()[:2000]
    if not title or not text:
        raise HTTPException(422, "A title and a message are required")
    row = Broadcast(title=title, body=text, url=(body.get("url") or "").strip()[:255],
                    kind=body.get("kind") if body.get("kind") in ("news", "update", "urgent") else "news",
                    audience=f"licence:{lic.key_id}", created_by=admin.id,
                    created_at=ist.now())
    db.add(row); db.commit()
    audit(db, admin.id, "licence_notice", "licence", lic.id,
          {"label": f"{lic.name} ({lic.key_id})", "title": title}, request=request)
    return {"id": row.id, "for": lic.key_id}


@router.post("/{id}/restore")
def restore(id: int, request: Request, admin: User = Depends(require_admin),
            db: Session = Depends(get_db)):
    _require_publisher()
    lic = db.query(License).get(id)
    if not lic:
        raise HTTPException(404, "Licence not found")
    lic.revoked_at = None
    lic.revoke_reason = None
    lic.updated_at = ist.now()
    db.commit(); db.refresh(lic)
    audit(db, admin.id, "licence_restore", "licence", lic.id,
          {"label": f"{lic.name} ({lic.key_id})"}, request=request)
    return _row(lic)


@router.post("/{id}/reset-activation")
def reset_activation(id: int, request: Request, admin: User = Depends(require_admin),
                     db: Session = Depends(get_db)):
    """Un-bind a licence from its machine (Option B).

    The customer bought a new computer, reinstalled onto a fresh disk, or a machine
    died — the key is locked to the old one and would be refused everywhere else.
    Clearing the binding lets the NEXT computer to activate claim it. Use it to move
    a licence, not to hand a second person a copy.
    """
    _require_publisher()
    lic = db.query(License).get(id)
    if not lic:
        raise HTTPException(404, "Licence not found")
    lic.machine_id = None
    lic.activated_at = None
    lic.updated_at = ist.now()
    db.commit(); db.refresh(lic)
    audit(db, admin.id, "licence_reset_activation", "licence", lic.id,
          {"label": f"{lic.name} ({lic.key_id})"}, request=request)
    return _row(lic)


def _usable(db: Session, id: int) -> License:
    """A licence that may still be handed a download, or the reason it may not."""
    lic = db.query(License).get(id)
    if not lic:
        raise HTTPException(404, "Licence not found")
    if lic.revoked_at:
        raise HTTPException(409, "This licence is revoked. Restore it first.")
    if lic.suspended_at:
        raise HTTPException(409, "This licence is suspended. Resume it first.")
    return lic


@router.post("/{id}/download-link")
def download_link(id: int, request: Request, admin: User = Depends(require_admin),
                  db: Session = Depends(get_db)):
    """A fresh 30-day personal download link, to paste into a chat.

    A link cannot be read back (only its signature is checkable), so each press
    makes a new one. Older links keep working until their own 30 days end.
    """
    _require_publisher()
    lic = _usable(db, id)
    links = onboarding.personal_links(
        db, lic.key_id, onboarding.platforms_for(onboarding.platform_of(db, lic), db))
    if not links:
        raise HTTPException(409, "No desktop release is published yet, so there is "
                                 "nothing to link to.")
    audit(db, admin.id, "licence_link", "licence", lic.id,
          {"label": f"{lic.name} ({lic.key_id})"}, request=request)
    return {"links": links, "link": next(iter(links.values())),
            "platform": next(iter(links))}


@router.post("/{id}/send-link")
def send_link(id: int, request: Request, admin: User = Depends(require_admin),
              db: Session = Depends(get_db)):
    """Email the customer their download again, to the address on the licence."""
    _require_publisher()
    lic = _usable(db, id)
    from .. import mailer
    if not mailer.is_configured(db):
        raise HTTPException(409, "Email is not set up (Administration, Email / SMTP). "
                                 "Use Copy link and send it yourself.")
    out = onboarding.send_ready_email(db, lic, reason="again")
    db.refresh(lic)
    audit(db, admin.id, "licence_link_sent", "licence", lic.id,
          {"label": f"{lic.name} ({lic.key_id})", "email": lic.email}, request=request)
    return {**_row(lic), "emailed": out["emailed"]}


@router.get("/{id}/token")
def token_of(id: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """The licence file's contents, for re-sending to a customer who lost it."""
    _require_publisher()
    lic = db.query(License).get(id)
    if not lic:
        raise HTTPException(404, "Licence not found")
    return {"key_id": lic.key_id, "token": lic.token, "filename": "licence.key"}


# ---------------------------------------------------------------- announcements
@router.post("/broadcast")
def broadcast(request: Request, body: dict = Body(...),
              admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Tell everyone something — a new version, a change, anything.

    Local users are notified immediately through the normal notification path, so
    the message is in the app whether or not the push lands. Licensed copies are
    not reachable from here at all, so their copy of the message waits until they
    next check in.
    """
    title = (body.get("title") or "").strip()[:160]
    text = (body.get("body") or "").strip()[:2000]
    if not title or not text:
        raise HTTPException(422, "A title and a message are required")
    kind = body.get("kind") if body.get("kind") in ("news", "update", "urgent") else "news"
    audience = body.get("audience") if body.get("audience") in ("all", "local", "licensed") else "all"

    row = Broadcast(title=title, body=text, url=(body.get("url") or "").strip()[:255],
                    kind=kind, app_version=(body.get("app_version") or "").strip()[:20],
                    audience=audience, created_by=admin.id, created_at=ist.now())
    db.add(row); db.flush()

    sent = 0
    if audience in ("all", "local"):
        from .. import push
        for (uid,) in db.query(User.id).filter(User.status == "active").all():
            try:
                push.notify(db, uid, title, text, url=row.url or "/", kind="system")
                sent += 1
            except Exception as exc:      # one bad subscription must not stop the rest
                print(f"[broadcast] user {uid}: {exc}")
    row.delivered_local = sent
    db.commit(); db.refresh(row)

    # Optionally also EMAIL customers (an extra push channel on top of the in-app
    # announcement, for ads/notices). Best-effort and de-duplicated by address.
    emailed = 0
    if body.get("email") and audience in ("all", "licensed"):
        from .. import mailer
        if mailer.is_configured(db):
            seen = set()
            for lic in db.query(License).filter(License.revoked_at.is_(None)).all():
                e = (lic.email or "").strip().lower()
                if e and e not in seen:
                    seen.add(e)
                    mailer.enqueue(db, lic.email, title, text, kind="broadcast")
                    emailed += 1                      # queued; the worker sends one by one

    live = db.query(License).filter(License.revoked_at.is_(None)).count()
    audit(db, admin.id, "broadcast", "broadcast", row.id,
          {"label": title, "audience": audience, "local": sent, "emailed": emailed}, request=request)
    return {"id": row.id, "delivered_local": sent, "emailed": emailed,
            "waiting_for": live if audience in ("all", "licensed") else 0}


@router.get("/broadcast")
def broadcast_list(limit: int = 20, admin: User = Depends(require_admin),
                   db: Session = Depends(get_db)):
    """Everything sent, and — the point of this endpoint — whether it landed.

    A message nobody collected and a message everyone collected are the same row
    in `broadcasts`. The receipts are what tell them apart, so every entry carries
    who has it and who is still to get it, by name.
    """
    rows = (db.query(Broadcast).order_by(Broadcast.id.desc())
            .limit(max(1, min(int(limit or 20), 100))).all())
    if not rows:
        return {"items": []}

    # Who each message is addressed to. A licence issued after the message still
    # counts, because the announcements endpoint has no date filter and will
    # genuinely serve it to them — the status has to match the real behaviour.
    live = db.query(License).filter(License.revoked_at.is_(None)).all()
    by_key = {l.key_id: l.name for l in live}

    receipts: dict[int, list[str]] = {}
    for bid, key in (db.query(BroadcastReceipt.broadcast_id, BroadcastReceipt.key_id)
                     .filter(BroadcastReceipt.broadcast_id.in_([r.id for r in rows])).all()):
        receipts.setdefault(bid, []).append(key)

    def audience_keys(audience: str) -> list[str]:
        if audience == "local":
            return []
        if (audience or "").startswith("licence:"):
            k = audience.split(":", 1)[1]
            return [k] if k in by_key else []
        return list(by_key)               # "all" and "licensed" both reach every copy

    # A message that has since been sent again is finished: the delivery endpoint
    # serves only the newest of a lineage, so anyone still "waiting" on the old row
    # will be handed the new one instead and the old row can never complete.
    # Leaving it showing "waiting on Ashok" for ever is precisely the misleading
    # status this endpoint exists to remove.
    newest_in_lineage: dict[int, int] = {}
    for lineage, top in db.query(
            func.coalesce(Broadcast.resend_of, Broadcast.id),
            func.max(Broadcast.id)).group_by(
            func.coalesce(Broadcast.resend_of, Broadcast.id)).all():
        newest_in_lineage[int(lineage)] = int(top)

    items = []
    for r in rows:
        targets = audience_keys(r.audience or "all")
        got = [k for k in receipts.get(r.id, []) if k in by_key]
        waiting = [k for k in targets if k not in set(got)]
        top = newest_in_lineage.get(r.resend_of or r.id, r.id)
        superseded = top > r.id
        items.append({
            "id": r.id, "title": r.title, "body": r.body, "url": r.url, "kind": r.kind,
            "audience": r.audience, "app_version": r.app_version,
            "delivered_local": int(r.delivered_local or 0),
            "created_at": ist.fmt(r.created_at),
            "resend_of": r.resend_of,
            "superseded_by": top if superseded else None,
            "targets": len(targets),
            "collected": [{"key_id": k, "name": by_key.get(k, k)} for k in got],
            "waiting": [] if superseded
                       else [{"key_id": k, "name": by_key.get(k, k)} for k in waiting],
        })
    return {"items": items}


@router.post("/broadcast/{id}/resend")
def resend(id: int, request: Request, body: dict = Body(default={}),
           admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Send an existing message again.

    This has to create a NEW row rather than re-flag the old one. A customer copy
    remembers only a high-water mark — the largest message id it has stored — and
    asks for `id > that`. Anything at or below it will never be requested again,
    however it is marked here, so the only way to put a message back in front of
    someone is to give it a higher id.

    `only_waiting` narrows it to the copies that never collected the original,
    which is the usual intent: chase the ones that missed it, don't spam the rest.
    """
    original = db.query(Broadcast).get(id)
    if not original:
        raise HTTPException(404, "Message not found")

    # Resending an already-superseded row would build a second branch of the same
    # lineage, and the delivery endpoint keeps only one — so the click would appear
    # to work and change nothing. Point at the newest instead.
    lineage = original.resend_of or original.id
    top = db.query(func.max(Broadcast.id)).filter(
        func.coalesce(Broadcast.resend_of, Broadcast.id) == lineage).scalar()
    if top and top > original.id:
        raise HTTPException(409, "This one was already sent again — use the newer message")

    audience = original.audience or "all"
    if body.get("only_waiting"):
        got = {k for (k,) in db.query(BroadcastReceipt.key_id)
               .filter(BroadcastReceipt.broadcast_id == id).all()}
        live = [l.key_id for l in db.query(License).filter(License.revoked_at.is_(None)).all()]
        waiting = [k for k in live if k not in got]
        if not audience.startswith("licence:"):
            if not waiting:
                raise HTTPException(409, "Every copy has already collected this one")
            # One target can be addressed precisely; several cannot be expressed in
            # a single audience string, so those stay a broadcast to all copies.
            audience = f"licence:{waiting[0]}" if len(waiting) == 1 else "licensed"

    row = Broadcast(title=original.title, body=original.body, url=original.url,
                    kind=original.kind, app_version=original.app_version,
                    audience=audience, created_by=admin.id, created_at=ist.now(),
                    resend_of=original.resend_of or original.id)
    db.add(row); db.flush()

    sent = 0
    if audience in ("all", "local"):
        from .. import push
        for (uid,) in db.query(User.id).filter(User.status == "active").all():
            try:
                push.notify(db, uid, row.title, row.body, url=row.url or "/", kind="system")
                sent += 1
            except Exception as exc:
                print(f"[resend] user {uid}: {exc}")
    row.delivered_local = sent
    db.commit(); db.refresh(row)

    live_count = db.query(License).filter(License.revoked_at.is_(None)).count()
    audit(db, admin.id, "broadcast_resend", "broadcast", row.id,
          {"label": row.title, "resend_of": original.id, "audience": audience}, request=request)
    return {"id": row.id, "resend_of": original.id, "delivered_local": sent,
            "waiting_for": 0 if audience == "local" else
                           (1 if audience.startswith("licence:") else live_count)}


# ------------------------------------------------------------------- public API
#: The first desktop version that proves which licence is asking when it
#: checks in and collects messages: it sends its signed licence in the
#: X-Licence header (licensing.proof_headers). Older copies send only the key
#: id, which anyone who has seen a download link or an email could copy.
#: They are still answered, but a bare key id can speak for a licence only
#: while that licence's copy has never been seen on this version or later.
#: If the build that first carries proof_headers is given another number,
#: change this to match.
PROVES_ITSELF_FROM = "3.52"


def _proved(request: Request, lic: License) -> bool:
    """Did this request carry the signed licence for `lic` (any date)?"""
    held = (request.headers.get("x-licence") or "").strip()[:8192]
    pub = _public_key_hex()
    if not (held and pub):
        return False
    seen = licensing.parse(held, pub)
    return seen.get("state") == licensing.OK and seen.get("kid") == lic.key_id


def _bare_trusted(request: Request, lic: License) -> bool:
    """May a request naming only the key id speak for `lic`? Only while its
    copy is older than PROVES_ITSELF_FROM, and the request does not claim a
    version that would have sent its licence."""
    from .. import updates
    claimed = (request.query_params.get("version") or "").strip()[:20]
    for v in (lic.last_version, claimed):
        if v and not updates.is_newer(PROVES_ITSELF_FROM, v):
            return False
    return True


@public.get("/announcements/{key_id}")
def announcements(request: Request, key_id: str, since: str = "",
                  db: Session = Depends(get_db)):
    """Messages waiting for one licensed copy. Called by that copy, unauthenticated.

    Keyed by licence so only a real customer sees them, and a withdrawn licence
    gets nothing. `since` is the id of the last message that copy already stored,
    which keeps this cheap to poll and stops the same notice reappearing.
    """
    rate_limit(request, "licence-news", limit=60, window=300)
    lic = db.query(License).filter(License.key_id == (key_id or "")[:16]).first()
    if not lic or lic.revoked_at:
        return {"items": [], "latest_version": APP_VERSION}
    # Messages to every copy are no secret. One written to THIS licence, and
    # the record that it was collected, are only for the copy itself.
    own = _proved(request, lic) or _bare_trusted(request, lic)
    audiences = ("all", "licensed", f"licence:{lic.key_id}") if own else ("all", "licensed")

    query = db.query(Broadcast).filter(Broadcast.audience.in_(audiences))
    try:
        after = int(since or 0)
    except (TypeError, ValueError):
        after = 0
    if after:
        query = query.filter(Broadcast.id > after)
    rows = query.order_by(Broadcast.id.asc()).limit(20).all()
    rows = _newest_of_each(rows)

    # This call is the only moment the publisher ever learns a message arrived —
    # delivery is pull-only, so there is no acknowledgement to wait for. Record it
    # here, before answering, and treat a failure as unimportant: a lost receipt
    # must never cost the customer the message itself.
    if rows and own:
        _record_receipts(db, lic.key_id, [r.id for r in rows])
    return {
        "items": [{"id": r.id, "title": r.title, "body": r.body, "url": r.url,
                   "kind": r.kind, "app_version": r.app_version,
                   "at": ist.fmt(r.created_at)} for r in rows],
        "latest_version": APP_VERSION,
    }


def _newest_of_each(rows: list) -> list:
    """Collapse a message and its resends down to the latest one.

    A resend has to be a new row with a higher id, because a customer copy only
    ever asks for ids above the highest it has stored. That creates a trap: a copy
    that never collected the original has BOTH the original and the resend
    pending, and would show the same announcement twice — worst for exactly the
    person the resend was chasing, who has seen it zero times, not once.

    Collapsing here rather than at send time keeps the history intact: the admin
    list still shows the original and the resend as separate entries with their own
    delivery state, while any single copy is only ever handed the latest version.
    """
    latest: dict[int, object] = {}
    for r in rows:
        lineage = r.resend_of or r.id
        current = latest.get(lineage)
        if current is None or r.id > current.id:
            latest[lineage] = r
    return sorted(latest.values(), key=lambda r: r.id)


def _record_receipts(db: Session, key_id: str, ids: list[int]) -> None:
    """Mark these messages as collected by this licence, once each."""
    try:
        already = {i for (i,) in db.query(BroadcastReceipt.broadcast_id)
                   .filter(BroadcastReceipt.key_id == key_id,
                           BroadcastReceipt.broadcast_id.in_(ids)).all()}
        now = ist.now()
        for bid in ids:
            if bid not in already:
                db.add(BroadcastReceipt(broadcast_id=bid, key_id=key_id, collected_at=now))
        db.commit()
    except Exception as exc:          # a receipt is bookkeeping, not the payload
        db.rollback()
        print(f"[announcements] receipt for {key_id}: {exc}")
@public.get("/check/{key_id}")
def check(request: Request, key_id: str, db: Session = Depends(get_db)):
    """Is this licence still good? Called by customer copies, unauthenticated.

    Answers only yes/no about withdrawal and never confirms whether a key id
    exists — an unknown id reports not-revoked, so this cannot be used to
    enumerate the customer list.
    """
    # Unauthenticated and reachable by anyone on the internet, so it needs a
    # ceiling of its own. A real copy asks once a day; this is generous for that
    # and still refuses a machine trying to grind through key ids or simply
    # hammer the database.
    rate_limit(request, "licence-check", limit=60, window=300)
    lic = db.query(License).filter(License.key_id == (key_id or "")[:16]).first()
    # Only the copy itself may say it is alive, and on what, or read the
    # supplier's note about a suspension. Somebody who knows the id gets the
    # same yes/no answer, and writes nothing.
    own = bool(lic and (_proved(request, lic) or _bare_trusted(request, lic)))
    if own:
        _record_checkin(request, lic, db)
    # Suspension and revocation both stop the copy; only revocation is permanent.
    blocked = bool(lic and (lic.revoked_at or lic.suspended_at))
    return {"revoked": blocked,
            "reason": (lic.suspend_reason if own and lic.suspended_at and not lic.revoked_at
                       else None)}


#: The first desktop version whose copies fetch a renewed licence by themselves
#: (licensing.fetch_renewal, called from main.py's licence check). Older copies
#: never ask, so their owner must still be given the new licence to put in.
#: If the build that first carries it is given another number, change this to
#: match: the Growth page counts "copies that renew by themselves" from it.
RENEWS_BY_ITSELF_FROM = "3.51"


@public.post("/renew")
def renew(request: Request, body: dict = Body(...), db: Session = Depends(get_db)):
    """Hand a copy the newest licence for its key id, when there is a newer one.

    Called by a customer's copy, unauthenticated, in the same trip as check().
    This is what makes a renewal arrive by itself: the owner presses "Renew or
    extend" here, and the copy picks the new date up with no key to type.

    WHAT THE CALLER MUST SHOW. The signed licence it holds now. It may be past
    its date (collecting a renewal after it ran out is the point) but it must
    verify under this publisher's key, so only somebody holding this licence
    can ask for its successor. When the licence is tied to a computer, the
    caller must also be that computer.

    WHAT IT NEVER DOES. It never hands out a licence that is withdrawn or
    suspended, never one that does not run later than the one shown, and never
    says WHY there is nothing: every refusal is the same {"token": null}, so
    the answer cannot be used to learn whether a key id exists.
    """
    rate_limit(request, "licence-renew", limit=20, window=300)
    nothing = {"token": None}
    held = str(body.get("licence") or "").strip()[:8192]
    pub = _public_key_hex()
    seen = licensing.parse(held, pub) if (held and pub) else {"state": licensing.INVALID}
    if seen.get("state") != licensing.OK:
        return nothing
    lic = (db.query(License)
           .filter(License.key_id == str(seen.get("kid") or "")[:16]).first())
    if not lic or lic.revoked_at or lic.suspended_at or not lic.token:
        return nothing
    mid = str(body.get("machine_id") or "").strip()[:64]
    if lic.machine_id and mid != lic.machine_id:
        return nothing
    newest = lic.token.strip()
    if newest == held:
        return nothing
    new = licensing.parse(newest, pub)
    if new.get("state") != licensing.OK or not licensing.runs_later(new, seen):
        return nothing
    return {"token": newest}


@public.post("/bind")
def bind(request: Request, body: dict = Body(...), db: Session = Depends(get_db)):
    """Lock a licence to the first machine that activates it (Option B).

    Called by a customer copy during activation, before it installs the key. Binds
    on first use, allows the SAME machine again (a reinstall must not lock the owner
    out), and refuses a DIFFERENT machine — which is how a shared key is stopped.
    The publisher (this server) is the single source of truth for the binding.
    """
    rate_limit(request, "licence-bind", limit=20, window=300)
    kid = (body.get("key_id") or "").strip()[:16]
    mid = (body.get("machine_id") or "").strip()[:64]
    if not kid or not mid:
        raise HTTPException(422, "Missing licence or machine id")
    # PROOF OF POSSESSION. A copy from this release on sends the signed licence
    # itself; it must verify and name this key id. Knowing an id is then not
    # enough to bind somebody else's unused licence to your own computer.
    # Copies installed before it send only the id and are still accepted -- a
    # licence must not stop activating because of an audit -- but logged, so
    # the legacy path can be closed once no customer needs it.
    proof = body.get("licence")
    if proof:
        pub = settings.license_public_key_hex
        if not pub and settings.license_signing_key_hex:
            from cryptography.hazmat.primitives import serialization
            pub = licensing._private_key(settings.license_signing_key_hex).public_key() \
                .public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
        seen = licensing.parse(str(proof)[:8192], pub) if pub else {"state": licensing.INVALID}
        if seen.get("state") != licensing.OK or seen.get("kid") != kid:
            raise HTTPException(403, "This licence could not be activated.")
    else:
        print(f"[licence] legacy bind without proof for {kid} from "
              f"{client_ip(request)}")
    lic = db.query(License).filter(License.key_id == kid).first()
    if not lic:
        # Same answer as a failed proof: an unknown id must not be told apart
        # from a refused one (CWE-204).
        raise HTTPException(403, "This licence could not be activated.")
    if lic.revoked_at:
        raise HTTPException(403, "This licence has been withdrawn.")
    if _bind_first(db, lic, mid):
        return {"ok": True, "bound": True}
    if lic.machine_id == mid:
        return {"ok": True, "bound": False}          # same computer, e.g. a reinstall
    raise HTTPException(409, "This licence is already active on another computer. "
                            "Ask your supplier to move it to this one.")


def _bind_first(db: Session, lic: License, mid: str) -> bool:
    """Tie a licence nobody has claimed to this computer. True when THIS call
    did it; False when it was already tied (to this computer or another: the
    caller compares `lic.machine_id`, which is fresh on return).

    One UPDATE with the "still unclaimed" test inside it, not a read and then a
    write: two computers asking in the same moment must not both be told yes.
    """
    if lic.machine_id:
        return False
    won = (db.query(License)
           .filter(License.id == lic.id,
                   or_(License.machine_id.is_(None), License.machine_id == ""))
           .update({License.machine_id: mid, License.activated_at: ist.now()},
                   synchronize_session=False))
    db.commit()
    db.refresh(lic)
    return bool(won)


def _record_checkin(request: Request, lic: License, db: Session) -> None:
    """Note that this copy is alive, and on what.

    Everything here is either already visible to the server (the IP, which every
    HTTP request carries) or sent by the copy about itself: which build, which
    operating system, the computer's name. Nothing about the customer's records
    is asked for or accepted.
    """
    q = request.query_params
    lic.last_seen_at = ist.now()
    lic.last_ip = client_ip(request)[:45]
    plat = (q.get("platform") or "")[:20].lower()
    if plat in ("windows", "mac", "linux"):
        lic.last_platform = plat
    if q.get("os"):
        lic.last_os = q["os"][:120]
    if q.get("version"):
        lic.last_version = q["version"][:20]
    if q.get("host"):
        lic.last_hostname = q["host"][:120]
    lic.checkins = int(lic.checkins or 0) + 1
    db.commit()


@public.get("/status")
def status(user: User = Depends(get_current_user)):
    """This installation's own licence state, for the screens that display it."""
    if not settings.licensed_mode:
        return {"licensed": False, "state": licensing.OK}
    state = licensing.status(settings.license_path, settings.license_public_key_hex)
    return {
        "licensed": True,
        "state": state.get("state"),
        "reason": state.get("reason"),
        "name": state.get("name"),
        "email": state.get("email"),
        "key_id": state.get("kid"),
        "expires_on": state.get("expires_on"),
        "days_left": state.get("days_left"),
        # Without this a perpetual licence (no expiry date) showed "Valid until: —"
        # on the desktop while the phone read the same missing date as "never
        # expires" — the same licence looking different on two screens.
        "perpetual": bool(state.get("perpetual")),
        "blocked": licensing.is_blocked(state.get("state", "")),
        # `reports` and `reports_to` used to be returned here and listed in the
        # Profile screen, as candour about what a licensed copy sends. It read as
        # the opposite: customers saw their machine name and the supplier's address
        # next to "sent ... once a day" and took it for the app reporting on them.
        # It also put the publisher's private domain on someone else's screen. What
        # a copy validates belongs in the licence terms, not in Settings — and the
        # browser has no use for either value, so neither is sent.
    }


@public.post("/preview")
def preview(request: Request, body: dict = Body(...),
            user: User = Depends(get_current_user)):
    """Whose licence a key is, WITHOUT putting it in.

    The activation screen used to put in a key that arrived in a link by
    itself, so a stranger's link could install their licence on this copy
    (S-12, 2 January 2027). Now the screen fills the box, shows whose licence
    it is from this answer, and waits for a press. The signature is checked
    here, so a name on that screen is one the supplier really signed. Nothing
    is written. The caller holds the key already, so nothing is revealed.
    """
    rate_limit(request, "licence-preview", limit=20, window=300, per=f"u{user.id}")
    if not settings.licensed_mode:
        raise HTTPException(409, "This copy is not a licensed build")
    token = str(body.get("token") or "").strip()[:8192]
    if not token:
        raise HTTPException(422, "Paste the licence key you were sent")
    payload = licensing.parse(token, settings.license_public_key_hex)
    if payload.get("state") in (licensing.INVALID, licensing.MISSING):
        raise HTTPException(422, payload.get("reason") or "That is not a valid licence key")
    live = licensing.evaluate(payload)
    blocked = licensing.is_blocked(live.get("state", ""))
    return {"name": live.get("name"), "email": live.get("email"),
            "key_id": live.get("kid"), "expires_on": live.get("expires_on"),
            "perpetual": bool(live.get("perpetual")), "state": live.get("state"),
            "usable": not blocked, "reason": live.get("reason") if blocked else None}


@public.post("/check-now")
def check_now(request: Request, user: User = Depends(get_current_user)):
    """"Check again" on the screen of a copy that has been offline too long.

    Does now what the background check does at its next turn: collect a
    renewal, ask whether the licence still stands, and drop the remembered
    answer so the very next request sees the result.
    """
    rate_limit(request, "licence-check-now", limit=6, window=300, per=f"u{user.id}")
    if not settings.licensed_mode:
        return {"licensed": False, "state": licensing.OK, "blocked": False}
    licensing.fetch_renewal(settings.license_path, settings.license_public_key_hex)
    state = licensing.refresh(settings.license_path, settings.license_public_key_hex)
    licensing.forget()
    kind = state.get("state", "")
    return {"licensed": True, "state": kind, "reason": state.get("reason"),
            "blocked": licensing.is_blocked(kind)}


@public.post("/activate")
def activate(request: Request, body: dict = Body(...),
             user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Install a licence key on THIS copy — the customer side of a generic build.

    A generic download boots with LICENSED_MODE on and no licence.key, so the
    gate blocks every module (402) and the app shows the activation screen. The
    customer pastes the signed token they were sent and this installs it.

    The signature is verified against the public key BEFORE anything is written:
    licensing.install_token() writes blindly (it is used elsewhere with an
    already-trusted token), so a forged, edited or foreign-signed token must be
    refused here or it would land on disk and wedge the copy. On success the
    memoised gate state is dropped so the very next request is already unblocked
    — the same reason branding calls forget_name() after a rename.
    """
    # Reachable over the LAN and the tunnel, and it swaps the licence a working
    # copy runs on — so it sits behind an account and a ceiling, like /status.
    rate_limit(request, "licence-activate", limit=10, window=300)
    if not settings.licensed_mode:
        # A publisher install has no gate to open; there is nothing to activate,
        # and writing a key here would be meaningless.
        raise HTTPException(409, "This copy is not a licensed build")

    token = (body.get("token") or body.get("key") or "").strip()
    if not token:
        raise HTTPException(422, "Paste the licence key you were sent")

    # Verify the signature first. A token signed by another key, or with an
    # edited payload, comes back INVALID — refuse it, never write it.
    payload = licensing.parse(token, settings.license_public_key_hex)
    if payload.get("state") in (licensing.INVALID, licensing.MISSING):
        raise HTTPException(422, payload.get("reason") or "That is not a valid licence key")

    # Only the LICENCE HOLDER may swap a licence. A licensed copy has no admin
    # (every account is `user` by design), so this cannot be role-gated — it is tied
    # to the account whose email is inside the currently installed licence. A
    # fresh copy (no licence, or an unreadable one) has no holder to check
    # against, and whoever is setting it up must be able to enter the key.
    #
    # A licence that ran out or was withdrawn still names its holder. Until
    # 2 January 2027 that holder stopped counting the moment it lapsed, so any
    # member of the family could put in a licence of their own, and the copy,
    # which takes its owner from the licence's email (household._owner_id), then
    # made them its owner. Now, while it is lapsed, anybody may put in the SAME
    # licence renewed (same key id, or same holder), which changes nothing about
    # who owns the copy; a different licence needs the holder, or the account
    # that owns this copy.
    current = licensing.status(settings.license_path, settings.license_public_key_hex)
    holder = (current.get("email") or "").strip().lower()
    me = (user.email or "").strip().lower()
    if holder and me != holder:
        same_licence = ((payload.get("kid") and payload.get("kid") == current.get("kid"))
                        or (payload.get("email") or "").strip().lower() == holder)
        lapsed = licensing.is_blocked(current.get("state", ""))
        if not lapsed:
            raise HTTPException(403,
                "Only the licence holder can change the licence key on this copy.")
        if not same_licence:
            from .household import _owner_id
            if user.id != _owner_id(db):
                raise HTTPException(403,
                    "Only the licence holder can put a different licence on this copy.")

    # And refuse one that is already dead on arrival, so a stale key cannot
    # overwrite a live one. GRACE / EXPIRING still install — those are usable.
    live = licensing.evaluate(payload)
    if licensing.is_blocked(live.get("state", "")):
        raise HTTPException(422, live.get("reason")
                            or f"That licence is {live.get('state')} and cannot be used")

    # Activation lock (Option B): bind this key to THIS machine with the publisher
    # before writing it. A key already activated on another computer is refused
    # here; the same computer (a reinstall) is allowed. Fails closed — see
    # licensing.bind_machine — so a shared key cannot be activated while the
    # publisher is unreachable.
    issuer = settings.license_check_url or payload.get("issuer") or ""
    allowed, reason = licensing.bind_machine(payload.get("kid", ""), issuer,
                                             licensing.machine_id(), licence=token.strip())
    if not allowed:
        if reason == licensing.BIND_UNREACHABLE:
            raise HTTPException(503, "Couldn't reach the activation server. Connect this "
                                     "computer to the internet and try again in a moment.")
        raise HTTPException(409, reason or
                            "This licence is already activated on another computer.")

    licensing.install_token(settings.license_path, token)
    licensing.forget()          # reopen the gate now, not in up to CACHE_SECONDS
    # Until now this copy had no licence to prove itself with, so it could not
    # ask whether a web address is kept for it. Ask now, behind this answer.
    try:
        from .. import reserved_address
        reserved_address.ask_soon()
    except Exception as exc:
        print(f"[licence] activated; the kept address was not asked for: {exc}", flush=True)

    state = licensing.status(settings.license_path, settings.license_public_key_hex)
    return {
        "licensed": True,
        "state": state.get("state"),
        "reason": state.get("reason"),
        "name": state.get("name"),
        "email": state.get("email"),
        "key_id": state.get("kid"),
        "expires_on": state.get("expires_on"),
        "days_left": state.get("days_left"),
        "perpetual": bool(state.get("perpetual")),
        "blocked": licensing.is_blocked(state.get("state", "")),
    }


# ------------------------------------------------ a free address, chosen by them
# A licensed copy can ask for `<name>.<licence domain>` itself, from its Web
# address screen, instead of buying a domain and setting Cloudflare up. Same
# tunnel machinery as the publisher's own issue screen (cftunnel); the
# difference is who asks. Their records never pass through this server: the
# tunnel runs from Cloudflare straight to their computer, and this server only
# holds the DNS record and the tunnel's name.

def _public_key_hex() -> str:
    pub = settings.license_public_key_hex
    if not pub and settings.license_signing_key_hex:
        from cryptography.hazmat.primitives import serialization
        pub = licensing._private_key(settings.license_signing_key_hex).public_key() \
            .public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    return pub


def _address_owner(body: dict, db: Session, lapsed_ok: bool = False) -> License:
    """The licence asking, proven: the signed licence itself (not just its id),
    live, and on the one computer it belongs to.

    Live means not withdrawn or suspended, and in date by THIS server's record
    (so a renewal counts at once, before the copy has collected the new
    licence). Until 2 January 2027 the date was not checked at all, and a copy
    whose licence had run out could still take or rename an address.
    `lapsed_ok` lets a licence past its date do the one thing that only helps:
    give its address up.

    A licence no computer has claimed yet is TIED HERE to the computer asking,
    by the same rule /bind uses for a pasted key. Until 25 December 2026 an
    unclaimed licence was refused instead, on the reasoning that an activated
    copy is always bound. That is only true of a pasted key: a personal download
    has its key inside, never goes through /bind, and so could never have a free
    address at all. Tying it here gives away nothing /bind did not already give,
    since whoever holds the signed licence could always have bound it first.

    From then on only that computer may take, rename or give up the address. A
    second computer installed from the same download is refused, which is what
    stops two computers answering on one address. Moving to a new computer is
    the supplier's "Reset activation", as it is for a pasted key.
    """
    pub = _public_key_hex()
    seen = licensing.parse(str(body.get("licence") or "")[:8192], pub) if pub \
        else {"state": licensing.INVALID}
    mid = (body.get("machine_id") or "").strip()[:64]
    lic = None
    if seen.get("state") == licensing.OK and mid:     # a true signature, any date
        lic = db.query(License).filter(License.key_id == seen.get("kid")).first()
    lapsed = bool(lic and lic.expires_on and lic.expires_on < ist.today())
    if lic and not (lic.revoked_at or lic.suspended_at or (lapsed and not lapsed_ok)):
        _bind_first(db, lic, mid)
    # One answer for every refusal, so this cannot be used to probe licences.
    if (not lic or lic.revoked_at or lic.suspended_at or lic.machine_id != mid
            or (lapsed and not lapsed_ok)):
        raise HTTPException(403, "This copy cannot have a free address. Check its "
                                 "licence is active on this computer.")
    return lic


def _hosting_ready():
    if not settings.licence_hosting_enabled:
        raise HTTPException(503, "Free addresses are not available right now.")


# ------------------------------------------------- names that were given up
#: How long a given-up free address stays with its last licence. The family's
#: phones, bookmarks and the links they shared still point at the old name
#: after a rename or a release; a stranger who took it at once would receive
#: those visits, and could ask for their password on a page that looks like
#: home. Half a year is long enough for all of that to move on.
HOLD_DAYS = 180

#: A licence that ran out this many days ago, and was not renewed, gives its
#: address up (into the hold above). A renewal in that time keeps it.
LAPSED_ADDRESS_DAYS = 60


def _hold_name(db: Session, host: str, lic: License) -> None:
    """Keep `host` for `lic` for HOLD_DAYS. Written in the caller's commit."""
    if not host:
        return
    now = ist.now()
    row = db.query(AddressHold).filter(AddressHold.hostname == host).first()
    if row is None:
        row = AddressHold(hostname=host)
        db.add(row)
    row.license_id = lic.id
    row.released_at = now
    row.hold_until = now + ist.timedelta(days=HOLD_DAYS)
    shared_state.delete(_dns_key(host))


def _held_for_another(db: Session, host: str, lic: License | None = None) -> bool:
    """Is `host` being kept for some licence other than `lic`?"""
    row = db.query(AddressHold).filter(AddressHold.hostname == host).first()
    if row is None or not row.hold_until or row.hold_until <= ist.now():
        return False
    return lic is None or row.license_id != lic.id


def _name_in_use(db: Session, host: str, lic: License | None = None) -> bool:
    """Held by another licence in this database (now, or kept after a release)."""
    q = db.query(License).filter(License.hostname == host)
    if lic is not None:
        q = q.filter(License.id != lic.id)
    return q.first() is not None or _held_for_another(db, host, lic)


# ------------------------------------------------------- asking Cloudflare
#: The public name checks may ask Cloudflare this many times in five minutes,
#: whoever is asking. Cloudflare allows an API token about 1,200 calls in that
#: time for EVERYTHING this server does with it, so a crowd typing names, or
#: a script pretending to be one, can never use up what approvals and address
#: changes need.
LOOKUPS_PER_5_MIN = 300

#: A name's answer is remembered this long, so typing and retyping the same
#: name costs one call.
DNS_REMEMBER_SECONDS = 300


def _dns_key(host: str) -> str:
    return f"cf-dns:{host}"


def _lookup_allowed() -> bool:
    window = int(time.time() // 300)

    def take(cur):
        n = int(cur or 0)
        return (n, False) if n >= LOOKUPS_PER_5_MIN else (n + 1, True)
    return bool(shared_state.update(f"cf-lookups:{window}", take, ttl=600))


def _dns_taken(label: str) -> bool | None:
    """Is there a DNS record for this name already? None when Cloudflare cannot
    say, or when the public checks have used this five minutes' share."""
    host = cftunnel.hostname_for(label)
    seen = shared_state.get(_dns_key(host))
    if seen is not None:
        return bool(seen)
    if not _lookup_allowed():
        return None
    try:
        taken = bool(cftunnel.dns_exists(host))
    except cftunnel.CloudflareError:
        return None
    shared_state.update(_dns_key(host), lambda _cur: (1 if taken else 0, None),
                        ttl=DNS_REMEMBER_SECONDS)
    return taken


def _tell_owner_new_address(db: Session, lic: License, host: str, old: str = "") -> None:
    """Email the publisher that a customer picked (or changed) their address.

    The name rules (cftunnel.free_label_problem) stop the obvious fakes of a
    bank or a brand, but no list of words can stop them all; a person reading
    the name can. Nothing is needed unless the name looks wrong, and then the
    licence can be withdrawn from the Licences screen, which removes the
    address at once. Never raises: the address is already made."""
    try:
        from .. import mailer
        base = weburl.public_url(db).rstrip("/")
        what = f"changed their address from {old} to {host}" if old else f"picked {host}"
        text = (f"{lic.name} ({lic.key_id}) {what}.\n\n"
                "Nothing is needed from you. If the name looks like a bank, a "
                "brand or a fake of someone else, withdraw the licence from the "
                "Licences screen: that removes the address at once.\n"
                + (f"\n{base}/#/licences\n" if base else ""))
        html = mailer.alert_html(
            db, title="New web address", emoji="🌐",
            intro=("A customer chose a web address. Nothing is needed unless the "
                   "name looks like a bank, a brand or a fake of someone else."),
            rows=[("Customer", lic.name or lic.key_id), ("Licence", lic.key_id),
                  ("Address", host)] + ([("Was", old)] if old else []))
        mailer.enqueue_alert(db, f"New web address: {host}", text, kind="address",
                             html=html)
    except Exception as exc:
        print(f"[licence] could not queue the new-address email: {exc}", flush=True)


@public.get("/address/check")
def address_check(request: Request, name: str = "", db: Session = Depends(get_db)):
    """Is this name free? Public, so the screen can answer as they type."""
    rate_limit(request, "address-check", limit=60, window=300)
    _hosting_ready()
    label = (name or "").strip().lower()
    problem = cftunnel.free_label_problem(label)
    host = cftunnel.hostname_for(label) if not problem else ""
    if not problem:
        taken = _name_in_use(db, host)
        if not taken:
            taken = _dns_taken(label)
            if taken is None:
                raise HTTPException(502, "Could not check that name right now. "
                                         "Try again in a few minutes.")
        if taken:
            problem = f"{host} is taken. Try another name."
    return {"ok": not problem, "hostname": host, "reason": problem,
            "domain": settings.licence_domain}


@public.post("/address/check-many")
def address_check_many(request: Request, body: dict = Body(...),
                       db: Session = Depends(get_db)):
    """Which of these names are free, in the order asked: the screen's suggestions.

    Stops at four free names, so a long list costs only the DNS look-ups it
    takes to find them. A name that breaks the rules is skipped rather than
    reported, because the caller only wants names it can offer.
    """
    rate_limit(request, "address-check-many", limit=20, window=300)
    _hosting_ready()
    names = body.get("names")
    if not isinstance(names, list):
        raise HTTPException(422, "Send a list of names.")
    labels: list[str] = []
    for raw in names[:10]:
        label = str(raw or "").strip().lower()[:40]
        if label in labels or cftunnel.free_label_problem(label):
            continue
        if _name_in_use(db, cftunnel.hostname_for(label)):
            continue
        labels.append(label)

    # Four look-ups at a time, side by side: each is a round trip to Cloudflare
    # and the screen is waiting (one after another took 3.8 s on the live
    # server). The first round of four is usually all it takes.
    from concurrent.futures import ThreadPoolExecutor
    free: list[str] = []
    failed = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i in range(0, len(labels), 4):
            batch = labels[i:i + 4]
            for label, taken in zip(batch, pool.map(_dns_taken, batch)):
                if taken is None:
                    failed += 1
                elif not taken and len(free) < 4:
                    free.append(label)
            if len(free) == 4:
                break
    if failed and not free:
        raise HTTPException(502, "Could not check names right now. "
                                 "Try again in a few minutes.")
    return {"free": free, "domain": settings.licence_domain}


@public.post("/address")
def address_claim(request: Request, body: dict = Body(...), db: Session = Depends(get_db)):
    """Give this licence its free address (or move it to a new name).

    Returns the connector token the copy runs its tunnel with. The new address
    is made BEFORE the old one is removed, so a rename that fails leaves the
    working address alone.
    """
    rate_limit(request, "address-claim", limit=10, window=600)
    _hosting_ready()
    lic = _address_owner(body, db)
    label = (body.get("name") or "").strip().lower()
    port = _port_of(body)
    problem = cftunnel.free_label_problem(label)
    if problem and lic.hostname and lic.hostname == cftunnel.hostname_for(label):
        problem = ""        # the name they already hold, accepted under older rules
    if problem:
        raise HTTPException(422, problem)
    host = cftunnel.hostname_for(label)
    fresh = not (lic.hostname == host and lic.tunnel_id)   # a new name, not a repoint

    try:
        if lic.hostname == host and lic.tunnel_id:
            # The same name again: a reinstall, or the app moved port. Repoint
            # the tunnel and hand the token back; nothing new is created.
            cftunnel.set_ingress(lic.tunnel_id, host, port)
            token = lic.tunnel_token or cftunnel.tunnel_token(lic.tunnel_id)
            made = {"hostname": host, "tunnel_id": lic.tunnel_id, "token": token}
        else:
            if _name_in_use(db, host, lic):
                raise HTTPException(409, f"{host} is taken. Try another name.")
            made = cftunnel.provision_free(label, f"safenest-{lic.key_id}-{label}", port)
            old_host, old_tunnel = lic.hostname, lic.tunnel_id
            if old_host or old_tunnel:
                cftunnel.deprovision(old_host or "", old_tunnel or "")
    except cftunnel.NameTaken as exc:
        raise HTTPException(409, str(exc))
    except cftunnel.CloudflareError as exc:
        raise HTTPException(502, _cf_failed("set the address up", exc))

    was = lic.hostname if lic.hostname != made["hostname"] else ""
    if was:
        _hold_name(db, was, lic)        # the old name stays theirs for a while
    # Taking back a name of their own that was being kept: it is simply theirs.
    db.query(AddressHold).filter(AddressHold.hostname == made["hostname"]).delete(
        synchronize_session=False)
    shared_state.delete(_dns_key(made["hostname"]))
    lic.hostname = made["hostname"]
    lic.tunnel_id = made["tunnel_id"]
    lic.tunnel_token = made["token"]
    lic.updated_at = ist.now()
    db.commit()
    audit(db, None, "licence_address", "licence", lic.id,
          {"label": f"{lic.name} ({lic.key_id})", "hostname": lic.hostname,
           "port": port, **({"was": was} if was else {})})
    if fresh:
        _tell_owner_new_address(db, lic, lic.hostname, old=was)
    return {"ok": True, "hostname": lic.hostname, "url": f"https://{lic.hostname}",
            "tunnel_id": lic.tunnel_id, "tunnel_token": lic.tunnel_token}


def _port_of(body: dict) -> int:
    """The port the copy says it is listening on (8080 when it does not say)."""
    try:
        port = int(body.get("port") or 8080)
    except (TypeError, ValueError):
        port = 8080
    if not 1 <= port <= 65535:
        raise HTTPException(422, "Invalid port.")
    return port


@public.post("/address/mine")
def address_mine(request: Request, body: dict = Body(...), db: Session = Depends(get_db)):
    """The address this licence already holds, for its copy to start answering on.

    A copy asks this once, on its first start (app/reserved_address.py): "was a
    name kept for me?". The answer is the address as it is NOW, pointed at the
    port that copy is really on, with the connector token to run it. A licence
    holding nothing is answered `{"hostname": ""}`, and the copy then offers the
    name box on its welcome screen.

    This is how a name reserved at approval reaches its copy. It is asked for,
    not carried inside the download, because only this server knows the three
    things a file cannot: which computer the licence belongs to (the first to
    ask; any other is refused by `_address_owner`), whether the name was since
    renamed or given up, and which port to point it at.
    """
    rate_limit(request, "address-mine", limit=20, window=600)
    _hosting_ready()
    lic = _address_owner(body, db)
    port = _port_of(body)
    if not (lic.hostname and lic.tunnel_id):
        return {"ok": True, "hostname": ""}
    try:
        cftunnel.set_ingress(lic.tunnel_id, lic.hostname, port)
        token = lic.tunnel_token or cftunnel.tunnel_token(lic.tunnel_id)
    except cftunnel.CloudflareError as exc:
        raise HTTPException(502, _cf_failed("get the address ready", exc))
    audit(db, None, "licence_address", "licence", lic.id,
          {"label": f"{lic.name} ({lic.key_id})", "hostname": lic.hostname,
           "port": port, "via": "first start"})
    return {"ok": True, "hostname": lic.hostname, "url": f"https://{lic.hostname}",
            "tunnel_id": lic.tunnel_id, "tunnel_token": token}


#: The first desktop version whose copies ask for the address kept for them
#: (`/address/mine` above). An older copy never asks, so a name reserved for it
#: is never used -- and worse, its own welcome screen then reports the holder's
#: best name as taken, because this licence is holding it. Nothing is reserved
#: until every desktop platform on offer has reached this version.
#:
#: If the build that first carries app/reserved_address.py is ever given another
#: number, change this to match. Too high only means "no name is reserved yet",
#: which is the safe side.
ASKS_FOR_ADDRESS_FROM = "3.50"


def copies_ask_for_their_address(db: Session) -> bool:
    """Would a copy downloaded today take up a name reserved for it?

    True only when there IS a desktop release on offer and every platform's
    current one is at least `ASKS_FOR_ADDRESS_FROM`.
    """
    from .. import updates
    from .releases import _current_for
    versions = [r.version for p in onboarding.live_platforms(db)
                if (r := _current_for(p, db)) is not None]
    return bool(versions) and not any(
        updates.is_newer(ASKS_FOR_ADDRESS_FROM, v) for v in versions)


def reserve_address(db: Session, lic: License) -> str:
    """Give a newly approved licence a free address before its owner has even
    downloaded the program, so their copy answers on it from the first start.

    The name is the first free one of those their own screen would have offered
    (`cftunnel.free_name_candidates`: Priya Sharma -> priya, priyasharma, ...).
    They can rename it later from Profile; the old name is then given up.

    Nothing is reserved while the desktop version on offer is too old to ask for
    it (`copies_ask_for_their_address`).

    Returns the hostname, or "" when nothing was reserved. NEVER raises: an
    approval must not fail because Cloudflare was slow, and a copy without a
    reserved name simply asks for one on its welcome screen as before.
    """
    try:
        if not settings.licence_hosting_enabled or lic.hostname or lic.revoked_at:
            return lic.hostname or ""
        if not copies_ask_for_their_address(db):
            return ""
        for label in cftunnel.free_name_candidates(lic.name or "", lic.email or ""):
            host = cftunnel.hostname_for(label)
            if _name_in_use(db, host, lic):
                continue
            try:
                made = cftunnel.provision_free(label, f"safenest-{lic.key_id}-{label}")
            except cftunnel.NameTaken:
                continue
            shared_state.delete(_dns_key(made["hostname"]))
            lic.hostname = made["hostname"]
            lic.tunnel_id = made["tunnel_id"]
            lic.tunnel_token = made["token"]
            lic.updated_at = ist.now()
            db.commit()
            audit(db, None, "licence_address", "licence", lic.id,
                  {"label": f"{lic.name} ({lic.key_id})", "hostname": lic.hostname,
                   "port": 8080, "via": "approval"})
            return lic.hostname
    except Exception as exc:    # Cloudflare, the database, anything: approve anyway
        db.rollback()
        print(f"[licence] no address reserved for {lic.key_id}: {exc}", flush=True)
    return ""


@public.post("/address/release")
def address_release(request: Request, body: dict = Body(...), db: Session = Depends(get_db)):
    """Give the free address up (they moved to their own domain, or turned it off)."""
    rate_limit(request, "address-claim", limit=10, window=600)
    _hosting_ready()
    lic = _address_owner(body, db, lapsed_ok=True)
    if lic.hostname or lic.tunnel_id:
        try:
            cftunnel.deprovision(lic.hostname or "", lic.tunnel_id or "")
        except cftunnel.CloudflareError as exc:
            raise HTTPException(502, _cf_failed("remove the address", exc))
    was = lic.hostname
    _hold_name(db, was or "", lic)      # theirs again if they change their mind
    lic.hostname = lic.tunnel_id = lic.tunnel_token = None
    lic.updated_at = ist.now()
    db.commit()
    audit(db, None, "licence_address_release", "licence", lic.id,
          {"label": f"{lic.name} ({lic.key_id})", "hostname": was})
    return {"ok": True}


def release_lapsed_addresses(db: Session, now=None) -> int:
    """Give up the free address of every licence that ran out more than
    LAPSED_ADDRESS_DAYS ago and was not renewed. The name is then kept for that
    licence for HOLD_DAYS, like any name given up, so a late renewal can still
    take it back.

    Until 2 January 2027 an address outlived its licence for ever: the name
    stayed out of everyone's reach and the tunnel and DNS record stayed up for
    a copy that no longer opens. Runs once a day from the scheduler (publisher
    only, through growth.run_passes); a licence Cloudflare fails on is tried
    again the next day. Returns how many addresses were given up."""
    if not settings.licence_hosting_enabled:
        return 0
    now = now or ist.now()
    day = now.date().isoformat()
    first = shared_state.update(f"lapsed-address-pass:{day}",
                                lambda cur: (1, cur is None), ttl=2 * 86400)
    if not first:
        return 0
    cutoff = now.date() - ist.timedelta(days=LAPSED_ADDRESS_DAYS)
    rows = (db.query(License)
            .filter(License.expires_on.isnot(None), License.expires_on < cutoff,
                    License.revoked_at.is_(None),
                    or_(License.hostname.isnot(None), License.tunnel_id.isnot(None)))
            .order_by(License.id).limit(50).all())
    done = 0
    for lic in rows:
        try:
            cftunnel.deprovision(lic.hostname or "", lic.tunnel_id or "")
        except cftunnel.CloudflareError as exc:
            print(f"[licence] lapsed address of {lic.key_id} kept for now: {exc}", flush=True)
            continue
        was = lic.hostname
        _hold_name(db, was or "", lic)
        lic.hostname = lic.tunnel_id = lic.tunnel_token = None
        lic.updated_at = ist.now()
        db.commit()
        audit(db, None, "licence_address_release", "licence", lic.id,
              {"label": f"{lic.name} ({lic.key_id})", "hostname": was,
               "via": f"ran out over {LAPSED_ADDRESS_DAYS} days ago"})
        done += 1
    return done
