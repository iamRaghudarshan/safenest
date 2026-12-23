"""Account lifecycle — the counterpart to the per-user storage layout.

Organising data per user is only half the job; the other half is being able to
account for and remove all of it. Previously deleting a user dropped just the
`users` and `user_modules` rows, leaving their photos, documents (ID scans),
vault passwords and financial history behind forever — in the database and on
disk. These helpers keep that from happening, and make the cost of a deletion
visible before it is confirmed.

THE LIST IS CHECKED, NOT TRUSTED. OWNED_MODELS used to be a hand-kept list, and
it fell behind: notes, habits, memories, location history, document folders and
versions, device tokens and sync records were all added to models.py after it
was written, so removing a household member left every one of them behind under
an id nobody owned. tests/test_security_round2.py now walks every model on Base
and fails if one with a `user_id` column is in neither OWNED_MODELS nor
NOT_OWNED below — so the next table added cannot be forgotten silently.
"""
from fastapi import HTTPException

from .models import (Album, AlbumPhoto, AuditLog, AutoImport, CardCycleEdit, CardPayment, CreditCard,
                     DeviceToken, Document, DocumentFolder, DocumentVersion, Expense,
                     GalleryPhoto, Habit, HabitLog, Insurance, Investment, Loan,
                     LoanPayment, Master, MasterList, Memory, MemoryFact, Note, NoteItem,
                     Notification, NotificationPref, Person, PhotoFace, PhotoLabel,
                     PhotoPerson, PhotoVector, PushSubscription, Reminder, SearchOpen,
                     Suggestion,
                     SyncOp, Todo, TrackPlace, TrackPoint, UserModule, UserSession,
                     VaultItem)
from . import storage

# Every table keyed directly by user_id. Deleting an account has to leave nothing
# behind — including the pieces that aren't obviously "their data": the devices
# their notifications were being pushed to, the notifications themselves, the
# sync receipts and the search vectors derived from their photos.
OWNED_MODELS = [
    ("photos", GalleryPhoto), ("documents", Document), ("vault items", VaultItem),
    ("loans", Loan), ("loan payments", LoanPayment), ("cards", CreditCard),
    ("card payments", CardPayment), ("card bill dates", CardCycleEdit), ("policies", Insurance), ("investments", Investment),
    ("expenses", Expense), ("reminders", Reminder), ("tasks", Todo),
    ("people", Person), ("faces", PhotoFace), ("albums", Album),
    ("custom lists", Master), ("list definitions", MasterList),
    ("permissions", UserModule),
    ("notifications", Notification), ("notification settings", NotificationPref),
    ("registered devices", PushSubscription),
    ("notes", Note), ("note items", NoteItem),
    ("habits", Habit), ("habit check-ins", HabitLog),
    ("document folders", DocumentFolder), ("document versions", DocumentVersion),
    ("photo labels", PhotoLabel), ("photo search vectors", PhotoVector),
    ("suggestions", Suggestion), ("auto-imports", AutoImport),
    ("device tokens", DeviceToken), ("sync records", SyncOp),
    ("signed-in devices", UserSession),
    ("memories", Memory), ("memory facts", MemoryFact),
    ("location points", TrackPoint), ("places", TrackPlace),
    ("search history", SearchOpen),
]

# Tables that carry a user_id but are NOT one person's data, each with the reason.
# Anything with a user_id must be in exactly one of the two lists (enforced by a
# test), so adding a table forces somebody to decide which.
NOT_OWNED = {
    # Purged separately in purge() below, after the owned rows, with its own count.
    "audit_logs": "purged separately (the deletion itself is then logged by the admin)",
    # Public support inbox: written with user_id=None (support.py), keyed by email.
    "tickets": "support tickets are never linked to a local account (user_id is None)",
}

# Every module directory under PRIVATE_ROOT that is partitioned by user id.
FILE_MODULES = storage.MODULES


def protected_reason(db, user) -> str | None:
    """Why this account must never be deleted, or None.

    The owner (the licence holder, or the first account on an unlicensed copy)
    and the last administrator are the two accounts whose loss leaves a copy
    that nobody can manage — and a licensed copy has no administrator anywhere
    to rescue it. Checked inside purge() itself, so EVERY deletion path — the
    household screen and the admin user list alike — is covered, including any
    added later that forgets to check.
    """
    from .models import User
    from .routers.household import _owner_id

    try:
        owner = _owner_id(db)
    except Exception:
        owner = None
    if owner is not None and int(user.id) == int(owner):
        return "The owner of this copy cannot be removed."
    if user.role == "admin" and db.query(User).filter(User.role == "admin").count() <= 1:
        return "Cannot delete the last admin."
    return None


def fresh_user_id(db) -> int:
    """An id no account, and no record, has ever carried.

    SQLite (every customer copy) reuses the highest INTEGER PRIMARY KEY once that
    row is deleted. Removing the newest household member and then adding someone
    else therefore handed the new person the SAME id — and with it everything
    still filed under it: the removed person's vault, photos, documents and
    notes, and their phone's session token, which then signed in as the new
    person because a fresh account starts at token_version 0 exactly as the old
    one did.

    So a new account is given an id above every user_id anywhere in the
    database, and above every account the audit trail has ever named. Tables an
    older database does not have yet are skipped rather than failing the add.
    """
    from sqlalchemy import func, select

    from .database import Base
    from .models import User

    top = db.query(func.max(User.id)).scalar() or 0
    for table in Base.metadata.sorted_tables:
        cols = [table.c[name] for name in ("user_id",) if name in table.c]
        if table.name == AuditLog.__tablename__:
            cols.append(table.c.entity_id)
        for col in cols:
            try:
                q = select(func.max(col))
                if col is getattr(table.c, "entity_id", None):
                    q = q.where(table.c.entity == "user")
                val = db.execute(q).scalar()
            except Exception:
                db.rollback()
                continue
            try:
                top = max(top, int(val or 0))
            except (TypeError, ValueError):
                pass
    return int(top) + 1


def summarise(db, user_id: int) -> dict:
    """What a deletion would destroy — shown to the admin before they confirm."""
    counts = {}
    for label, model in OWNED_MODELS:
        n = db.query(model).filter(model.user_id == user_id).count()
        if n:
            counts[label] = n
    # Avatars are small but they ARE the user's files, and they get deleted too —
    # so the figure shown before confirming should include them.
    usage = storage.usage_for(user_id)
    return {
        "counts": counts,
        "totalRows": sum(counts.values()),
        "files": usage["files"],
        "bytes": usage["bytes"],
    }


def purge(db, user_id: int) -> dict:
    """Remove every trace of one user's data: owned rows, join rows, stored files.
    Returns what was removed, for the audit entry. Does NOT delete the user row —
    the caller does that so it stays inside its own transaction.

    Refuses (HTTP 409) for the owner and the last administrator — see
    protected_reason."""
    from .models import User

    user = db.query(User).get(user_id)
    if user is not None:
        reason = protected_reason(db, user)
        if reason:
            raise HTTPException(409, reason)

    removed = summarise(db, user_id)

    # Join rows first — they're keyed by photo/person, not user_id, so they'd be
    # left dangling if the parents went first.
    photo_ids = [i for (i,) in db.query(GalleryPhoto.id).filter(GalleryPhoto.user_id == user_id)]
    person_ids = [i for (i,) in db.query(Person.id).filter(Person.user_id == user_id)]
    album_ids = [i for (i,) in db.query(Album.id).filter(Album.user_id == user_id)]
    for i in range(0, len(photo_ids), 500):
        chunk = photo_ids[i:i + 500]
        db.query(PhotoPerson).filter(PhotoPerson.photo_id.in_(chunk)).delete(synchronize_session=False)
        db.query(AlbumPhoto).filter(AlbumPhoto.photo_id.in_(chunk)).delete(synchronize_session=False)
    for i in range(0, len(person_ids), 500):
        chunk = person_ids[i:i + 500]
        db.query(PhotoPerson).filter(PhotoPerson.person_id.in_(chunk)).delete(synchronize_session=False)
    for i in range(0, len(album_ids), 500):
        chunk = album_ids[i:i + 500]
        db.query(AlbumPhoto).filter(AlbumPhoto.album_id.in_(chunk)).delete(synchronize_session=False)

    # Every one of these tables exists on both engines: startup runs create_all
    # (which builds missing tables) before anything else on SQLite and MySQL.
    for _label, model in OWNED_MODELS:
        db.query(model).filter(model.user_id == user_id).delete(synchronize_session=False)

    # The audit trail goes too. It used to be kept deliberately, but its `meta` now
    # carries the names of the records acted on — "Deleted loan 'HDFC Home Loan'",
    # photo captions, document titles — so leaving it behind would leave exactly the
    # personal detail the deletion is meant to erase. The administrator's own record
    # OF the deletion is written afterwards under their id, so the fact that it
    # happened, and who did it, still survives.
    gone = (db.query(AuditLog).filter(AuditLog.user_id == user_id)
            .delete(synchronize_session=False))
    if gone:
        removed["counts"]["audit entries"] = gone
        removed["totalRows"] += gone
    db.commit()

    # Files last: if anything above fails we'd rather keep orphaned files than
    # delete files whose rows survived.
    for module in FILE_MODULES:
        storage.purge_user(module, user_id)

    return removed


# ------------------------------------------------------------- migrations ---

def ensure_security_columns(engine) -> list[str]:
    """Add the columns the security round needs to an existing database.

    Idempotent and safe on both engines. SQLite copies already get these from
    main._sqlite_topup (it derives columns from the models); the publisher's
    MySQL uses a hand-kept list in main.py, so this exists to be called from
    startup there. Until it runs nothing breaks: users.totp_last_step is a
    DEFERRED column, never selected unless asked for, and auth falls back to an
    in-memory record of used codes.
    """
    from sqlalchemy import inspect, text

    wanted = [("users", "totp_last_step", "INT NULL"),
              # Email codes as a second factor (email_mfa.py).
              ("users", "mfa_email_enabled", "INT NULL DEFAULT 0"),
              # "Email me when a new device signs in" (signins.py). NULL = on.
              ("users", "new_device_alerts", "INT NULL"),
              # Who gets the website alerts, and CC/BCC on queued mail (mailer.py).
              ("mail_settings", "alert_to", "VARCHAR(500) NULL"),
              ("mail_settings", "alert_cc", "VARCHAR(500) NULL"),
              ("mail_settings", "alert_bcc", "VARCHAR(500) NULL"),
              # "Tell customers when their address is unreachable" (onboarding.py).
              ("mail_settings", "address_alerts", "INT NULL"),
              ("mail_log", "cc_addrs", "VARCHAR(500) NULL"),
              ("mail_log", "bcc_addrs", "VARCHAR(500) NULL")]
    added = []
    insp = inspect(engine)
    for table, column, kind in wanted:
        try:
            if not insp.has_table(table):
                continue
            have = {c["name"] for c in insp.get_columns(table)}
            if column in have:
                continue
            with engine.begin() as conn:
                conn.execute(text(f'ALTER TABLE {table} ADD COLUMN {column} {kind}'))
            added.append(f"{table}.{column}")
        except Exception as exc:  # never stop the app over this
            print(f"[migrate] could not add {table}.{column}: {exc}")
    return added
