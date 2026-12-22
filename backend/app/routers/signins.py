"""Profile > Connect devices > Signed-in devices. The rules live in signins.py.

Separate from /api/devices, which is the photo-upload tokens a Shortcut
carries: those can only ever send a picture in, while everything listed here
is a full session that can read the whole account.
"""
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .. import signins
from ..database import get_db
from ..helpers import audit
from ..models import User
from ..ratelimit import rate_limit
from ..security import create_token, get_current_user

router = APIRouter(prefix="/api/signins", tags=["signins"])


def _current(user: User) -> str | None:
    return getattr(user, "_session_id", None)


@router.get("")
def listing(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    devices = signins.listing(db, user, _current(user))
    return {
        "devices": devices,
        "others": sum(1 for d in devices if not d["current"]),
        "alerts": signins.alerts_on(db, user),
        "can_email": signins.can_email(db, user),
    }


@router.delete("/{session_id}")
def remove(session_id: int, request: Request,
           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit(request, "signin-remove", limit=30, window=300, per=str(user.id))
    row = signins.remove(db, user, session_id, _current(user))
    if row is None:
        raise HTTPException(404, "That device is not signed in any more.")
    name = signins.describe(row.user_agent, row.device)["name"]
    audit(db, user.id, "device_removed", "user", user.id, {"label": name}, request=request)
    return {"ok": True, "name": name}


@router.post("/sign-out-others")
def sign_out_others(request: Request, user: User = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    """Every device but this one is signed out. The answer carries a new token
    for this device: the old one is retired with the rest, so the caller must
    switch to it or it signs itself out on its next request."""
    rate_limit(request, "signin-others", limit=10, window=300, per=str(user.id))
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
