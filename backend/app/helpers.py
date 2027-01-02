import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import Request
from sqlalchemy.orm import Session

from . import ist
from .models import AuditLog
from .ratelimit import client_ip


def to_dict(obj) -> dict:
    out = {}
    for col in obj.__table__.columns:
        v = getattr(obj, col.name)
        if isinstance(v, Decimal):
            v = float(v)
        elif isinstance(v, (date, datetime)):
            v = v.isoformat()[:10] if isinstance(v, date) and not isinstance(v, datetime) else (v.isoformat() if v else None)
        out[col.name] = v
    return out


# Fields whose CONTENT must never reach the log. A change to them is recorded, but
# the values are not — an audit trail that quotes the password someone just set is
# worse than no trail at all.
_SECRET_FIELDS = {"password", "password_hash", "password_enc", "notes_enc",
                  "vault_recovery_hash", "token", "embedding", "endpoint",
                  "p256dh", "auth", "content_hash", "phash"}
# Fields that change on every write and would drown the useful entries.
_NOISE_FIELDS = {"id", "user_id", "created_at", "updated_at"}

_REDACTED = "•••"


def _short(value) -> str | None:
    """One-line, bounded representation — audit rows are read, not parsed."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, (date, datetime)):
        value = value.isoformat()
    text = str(value).replace("\n", " ").strip()
    return text if len(text) <= 80 else text[:79] + "…"


def snapshot(obj) -> dict:
    """Column values of an ORM row, for comparing before and after an edit."""
    return {col.name: getattr(obj, col.name) for col in obj.__table__.columns}


def changes(before: dict, after: dict) -> dict:
    """`{field: [old, new]}` for what actually changed.

    This is what turns "someone updated loan 3" into "someone changed the EMI from
    12,000 to 12,500" — the difference between a log that proves an action happened
    and one that shows what it did.
    """
    out: dict[str, list] = {}
    for key, new in after.items():
        if key in _NOISE_FIELDS:
            continue
        old = before.get(key)
        if old == new:
            continue
        if key in _SECRET_FIELDS:
            out[key] = [_REDACTED, _REDACTED]
        else:
            out[key] = [_short(old), _short(new)]
    return out


def audit(db: Session, user_id, action, entity=None, entity_id=None, meta=None,
          request: Request | None = None):
    """Append an audit row. Pass `request` on security-relevant actions (logins,
    permission changes, vault reveals) so the origin IP and client are recorded —
    without them the log can't answer 'who did this, from where'."""
    ip = ua = None
    if request is not None:
        ip = client_ip(request)[:45]
        ua = (request.headers.get("user-agent") or "")[:255] or None
    db.add(AuditLog(
        user_id=user_id, action=action, entity=entity, entity_id=entity_id,
        ip=ip, user_agent=ua,
        meta=json.dumps(meta) if meta else None, created_at=ist.now(),
    ))
    db.commit()


_TITLE_WORDS = frozenset("mr mrs ms miss dr prof sri shri smt kumari".split())


def mail_name(name, whole: bool = False) -> str:
    """A typed name, safe to greet someone with in an email ("Hi Priya").

    Letters, hyphens and apostrophes only, and it stops at the first word that
    is anything else. The name is typed by whoever fills in a form, and several
    emails go to an address nobody has confirmed yet, so "Hello
    https://pay-here.example" would have been a line written by a stranger
    inside a real email from us (found 1 January 2027). `whole` keeps up to
    four words ("Priya Sharma"); otherwise only the first. "there" when
    nothing is left."""
    out: list[str] = []
    for w in one_line(name).split():
        if not out and w.rstrip(".").lower() in _TITLE_WORDS:
            continue
        if not (all(c.isalpha() or c in "-'" for c in w) and any(c.isalpha() for c in w)):
            break
        out.append(w)
        if not whole or len(out) == 4:
            break
    return " ".join(out)[:40].strip() or "there"


def email_key(email) -> str:
    """One inbox, however its address was typed: "Priya.S+x@GoogleMail.com"
    and "priyas@gmail.com" give the same key.

    Lower case, no "+tag" (most providers deliver those to the same inbox),
    and for Gmail no dots either, because Gmail ignores them. Used to keep one
    open licence request per person and to see that a "new" address already
    holds a licence; never used to send mail, which goes to the address as
    typed."""
    e = str(email or "").strip().lower()
    local, at, domain = e.rpartition("@")
    if not at or not local or not domain:
        return e
    local = local.split("+", 1)[0] or local
    if domain == "googlemail.com":
        domain = "gmail.com"
    if domain == "gmail.com":
        local = local.replace(".", "") or local
    return f"{local}@{domain}"


def one_line(v) -> str:
    """A user-typed single-line field (a name, a subject): trimmed, with every
    control character turned into a space. A line break in a name would
    otherwise reach an email header, where it either fails the send or, with a
    looser mail library, injects headers (CWE-93)."""
    s = str(v if v is not None else "")
    return " ".join("".join(c if c.isprintable() else " " for c in s).split())
