"""Profile > Connect devices > Signed-in devices. The rules live in signins.py.

Separate from /api/devices, which is the photo-upload tokens a Shortcut
carries: those can only ever send a picture in, while everything listed here
is a full session that can read the whole account.
"""
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import ist, signins
from ..database import get_db
from ..helpers import audit
from ..models import User, UserSession
from ..ratelimit import rate_limit
from ..security import create_token, get_current_user, verify_password

router = APIRouter(prefix="/api/signins", tags=["signins"])

#: A device that signed in with its password this recently may sign the others
#: out, or remove one, without typing the password again.
FRESH_MINUTES = 15


def _current(user: User) -> str | None:
    return getattr(user, "_session_id", None)


def _confirm_it_is_you(db: Session, user: User, body: dict | None, request: Request,
                       action: str) -> None:
    """Signing the other devices out, or removing one, is the first thing
    somebody holding a stolen phone or an open laptop would do, to keep the
    real owner out. So it needs the PASSWORD, or a device that signed in with
    it in the last FRESH_MINUTES; a session alone is not enough (2 January
    2027). 403, not 401: the web app signs the tab out on any 401.

    Counted per account as well as per address, like every password check."""
    pw = str((body or {}).get("password") or "")
    if pw:
        rate_limit(request, "password-check", limit=10, window=900, per=f"u{user.id}")
        if verify_password(pw, user.password_hash):
            return
        audit(db, user.id, f"{action}_bad_password", "user", user.id, request=request)
        raise HTTPException(403, "That password is not right.")
    if _signed_in_just_now(db, user):
        return
    raise HTTPException(403, "Type your password to do this.")


def _signed_in_just_now(db: Session, user: User) -> bool:
    """Did THIS device sign in with the password in the last FRESH_MINUTES?"""
    sid = _current(user)
    row = (db.query(UserSession).filter(UserSession.sid == sid,
                                        UserSession.user_id == user.id).first()
           if sid else None)
    return bool(row is not None and row.via in ("password", "2fa") and row.created_at
                and ist.now() - row.created_at <= ist.timedelta(minutes=FRESH_MINUTES))


@router.get("")
def listing(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    devices = signins.listing(db, user, _current(user))
    return {
        "devices": devices,
        "others": sum(1 for d in devices if not d["current"]),
        "alerts": signins.alerts_on(db, user),
        "can_email": signins.can_email(db, user),
        # So the Remove and "Sign out all other devices" boxes show a password
        # field only when the server will ask for one (see _confirm_it_is_you).
        "password_needed": not _signed_in_just_now(db, user),
    }


@router.delete("/{session_id}")
def remove(session_id: int, request: Request, body: dict | None = Body(default=None),
           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit(request, "signin-remove", limit=30, window=300, per=str(user.id))
    _confirm_it_is_you(db, user, body, request, "device_remove")
    row = signins.remove(db, user, session_id, _current(user))
    if row is None:
        raise HTTPException(404, "That device is not signed in any more.")
    name = signins.describe(row.user_agent, row.device)["name"]
    audit(db, user.id, "device_removed", "user", user.id, {"label": name}, request=request)
    return {"ok": True, "name": name}


@router.post("/sign-out-others")
def sign_out_others(request: Request, body: dict | None = Body(default=None),
                    user: User = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    """Every device but this one is signed out. The answer carries a new token
    for this device: the old one is retired with the rest, so the caller must
    switch to it or it signs itself out on its next request."""
    rate_limit(request, "signin-others", limit=10, window=300, per=str(user.id))
    _confirm_it_is_you(db, user, body, request, "devices_sign_out")
    count = signins.sign_out_others(db, user, _current(user))
    audit(db, user.id, "devices_signed_out", "user", user.id, {"count": count},
          request=request)
    return {"ok": True, "signed_out": count, "token": create_token(user)}


@router.put("/alerts")
def set_alerts(request: Request, body: dict = Body(...),
               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    on = bool(body.get("on"))
    signins.set_alerts(db, user, on)
    audit(db, user.id, "device_alerts", "user", user.id, {"on": on}, request=request)
    return {"alerts": signins.alerts_on(db, user)}
