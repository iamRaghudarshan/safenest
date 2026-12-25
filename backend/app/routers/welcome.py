"""The welcome screen's three steps (E7, 24 December 2026).

A new copy opens on a screen with three things left to do: choose a web address,
connect a phone, make a spare copy. Whether each one is done is read here from
records the app already keeps, so the screen has no list of its own to drift
away from the truth:

  address   this copy has a public address (the hosting row)
  phone     the account has a live sign-in from the phone app (user_sessions)
  spare     the account has made a copy that holds its records (the audit rows
            the export history is drawn from)

Nothing is stored for the screen itself. A phone that was removed, or an address
that was turned off, shows as not done again, which is what it is.

The screen belongs to the one person who can do all three: whoever may change
how this copy is reached (hosting.can_manage). Everyone else is told `mine:
false` and the web app sends them Home. The publisher's own installation gets no
reminder in Profile: it was set up long ago and is looked after another way.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import ist, reserved_address, signins, weburl
from ..config import settings
from ..database import get_db
from ..models import AuditLog, User
from ..security import get_current_user
from . import hosting

router = APIRouter(prefix="/api/welcome", tags=["welcome"])

#: How far back to look for a spare copy. The history is short: the tool allows
#: six copies in ten minutes and nobody makes hundreds.
_LOOK_BACK = 200


def this_platform() -> str:
    """The kind of computer this copy runs on, in the copy tool's own words."""
    if sys.platform.startswith("win"):
        return "windows"
    return "mac" if sys.platform == "darwin" else ""


def spare_copy_at(db: Session, user: User) -> datetime | None:
    """When this account last made a copy that holds its records.

    Not every row counts. A copy that failed made nothing; one made with the
    data switched off is an empty app; and a licensed build is software handed
    to a customer, with nobody's records in it.
    """
    rows = (db.query(AuditLog)
            .filter(AuditLog.action == "export_bundle", AuditLog.user_id == user.id)
            .order_by(AuditLog.id.desc()).limit(_LOOK_BACK).all())
    for row in rows:
        try:
            meta = json.loads(row.meta) if row.meta else {}
        except ValueError:
            continue
        if not isinstance(meta, dict):
            continue
        if meta.get("state", "done") != "done" or not meta.get("with_data"):
            continue
        if meta.get("scope") == "licence":
            continue
        return row.created_at
    return None


def state(db: Session, user: User, wait: float = 0.0) -> dict:
    mine = hosting.can_manage(user, db)
    # The address the supplier may be keeping for this copy, being fetched on
    # its first start (reserved_address.py). Read BEFORE the address itself, so
    # one that lands in between shows as done rather than as neither.
    coming = reserved_address.progress(wait if mine else 0.0)
    url = weburl.public_url(db)
    phones = signins.phone_apps(db, user)
    made = spare_copy_at(db, user)
    domain = hosting.free_domain() if mine else ""
    # A phone that is connected settles the address question either way: it has
    # the address in it, or its owner chose home Wi-Fi only.
    all_done = bool(phones) and made is not None
    return {
        "mine": mine,
        # The reminder in Profile: until all three are done, on a copy somebody
        # is still setting up.
        "show": mine and not all_done and not settings.is_publisher,
        "all_done": all_done,
        "name": (user.name or "").strip().split(" ")[0],
        "platform": this_platform(),
        "address": {"done": bool(url), "url": url, "host": weburl.hostname_of(url),
                    "pending": bool(coming["pending"] and not url),
                    "coming": coming["host"] if not url else ""},
        "free": {"available": bool(domain), "domain": domain},
        "phone": {"done": bool(phones), "device": phones[0] if phones else "",
                  "count": len(phones)},
        "spare": {"done": made is not None,
                  "at": made.isoformat(timespec="seconds") if made else None,
                  "days": (ist.now().date() - made.date()).days if made else None},
    }


@router.get("")
def read(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Which of the three steps are done, for the welcome screen and for the
    reminder in Profile."""
    # Held for a moment while the supplier is asked about a kept address, so
    # the first screen is not the name box swapped out a second later.
    return state(db, user, wait=4.0)
