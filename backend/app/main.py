import json
import os
import re
import threading
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .config import BACKEND_DIR, settings
from .crypto import reencrypt_legacy_items
from .database import Base, engine
from .models import (Album, AlbumPhoto, AppHost, Branding, Broadcast, AutoImport, BroadcastReceipt, DeviceToken, Document, Habit, HabitLog, Hosting, License, LicenceRequest, MailLog, MailSettings, Release,
                     DocumentFolder, DocumentVersion, Master, MasterList, Note,
                     NoteItem, PhotoLabel, Notification, NotificationPref, PhotoVector, PushSubscription, SiteStat, SyncOp, Ticket, TicketMessage,
                     UserModule, User)
from .routers import (activity, admin, alerts, auth, branding, autoimports, connect, connectpage, dashboard, devices, documents, habits, hosting, household, masters, briefing, cards, releases,
                      expenses, gallery, licences, loans, mail, memories, notes, notifications, people, reminders,
                      signins,
                      track,
                      resources, search, sheets, docs, mobile, storage, storefront, support, sync, system, todos, vault,
                      welcome)
from . import autoimport, autostart, backup, errorlog, hosts, indexer, ist, keepawake, licensing, mailer, scheduler, tunnelrun


def _sqlite_topup() -> int:
    """Add columns a customer's existing database has not got yet. Returns how many.

    WHY THIS EXISTS
    This used to be `create_all()` and nothing else, on the reasoning that a SQLite
    file is either brand new or was written by this same version. Shipping updates
    breaks that assumption outright: create_all() creates missing TABLES and never
    missing COLUMNS, so a customer who updated to a build with a new field kept the
    old table and every query touching it failed with "no such column". Their data
    was still there and the app could not read it, which is the worst shape a data
    problem can take.

    Derived from the models rather than a hand-kept list, because the list is what
    gets forgotten: anything added to models.py is carried into existing customer
    databases automatically, and the publisher's MySQL list stays as it is.

    Columns are added NULLable whatever the model says. SQLite cannot add a NOT
    NULL column without a constant default, and a nullable column that the app
    then populates is recoverable where a refused migration is not.
    """
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy.schema import CreateColumn

    insp = sa_inspect(engine)
    added = 0
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue          # create_all() will build it whole
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                try:
                    kind = col.type.compile(engine.dialect)
                except Exception:
                    kind = "TEXT"
                ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {kind}'
                default = getattr(col, "server_default", None)
                if default is not None and getattr(default, "arg", None) is not None:
                    ddl += f" DEFAULT {default.arg}"
                elif col.default is not None and getattr(col.default, "is_scalar", False):
                    value = col.default.arg
                    ddl += f" DEFAULT {value!r}" if isinstance(value, str) else f" DEFAULT {value}"
                try:
                    conn.execute(text(ddl))
                    added += 1
                    print(f"[migrate] {table.name}.{col.name} added")
                except Exception as exc:
                    # One column that will not go on must not stop the rest, and
                    # must not stop the app: the customer's records are readable
                    # either way, and a refused start helps nobody.
                    print(f"[migrate] could not add {table.name}.{col.name}: {exc}")
    return added


def _backup_sqlite(reason: str) -> str:
    """Copy the database aside before touching its schema. Returns the path, or "".

    Cheap insurance on a machine nobody administers: if a top-up goes wrong there
    is no DBA to call, and the customer's whole financial history is in this one
    file. Kept beside the database so it is found by whoever goes looking.
    """
    import shutil
    src = settings.sqlite_path
    if not src.is_file():
        return ""
    stamp = ist.now().strftime("%Y%m%d-%H%M%S")
    dest = src.with_name(f"{src.stem}-before-{reason}-{stamp}{src.suffix}")
    try:
        shutil.copy2(src, dest)
        # WAL contents are not in the main file yet; without these the copy can be
        # missing the most recent writes.
        for extra in ("-wal", "-shm"):
            side = src.with_name(src.name + extra)
            if side.is_file():
                shutil.copy2(side, dest.with_name(dest.name + extra))
        print(f"[migrate] database backed up to {dest.name}")
        return str(dest)
    except OSError as exc:
        print(f"[migrate] could not back up the database: {exc}")
        return ""


def _sqlite_pending() -> bool:
    """Is there any schema change to make? Checked before backing anything up.

    Without this every single launch would copy the database, which on a library
    of years of records is both slow and a way to fill a disk.
    """
    from sqlalchemy import inspect as sa_inspect
    try:
        insp = sa_inspect(engine)
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                return True
            have = {c["name"] for c in insp.get_columns(table.name)}
            if any(c.name not in have for c in table.columns):
                return True
    except Exception:
        return False
    return False


#: (index name, table, columns). Every lookup index the app relies on, each on
#: ITS OWN table. create_all() adds model indexes only to tables it creates, and
#: most of these tables (or the columns) predate the index, so they are asked for
#: by name at every startup. Names match what SQLAlchemy derives from
#: `index=True` (ix_<table>_<column>) where a model already declares one, so a
#: fresh install and an upgraded one end up with the same set, not two copies.
_LOOKUP_INDEXES = (
    # Gallery: dedup keys and the listing shapes.
    ("ix_gallery_photos_content_hash", "gallery_photos", "content_hash"),
    ("ix_gallery_photos_phash", "gallery_photos", "phash"),
    ("ix_gallery_photos_source_hash", "gallery_photos", "source_hash"),
    ("ix_gallery_photos_place", "gallery_photos", "place"),
    # /media/{variant}/{name} looks every image request up by filename; with no
    # index each thumbnail of a grid was a full table scan.
    ("ix_gallery_photos_filename", "gallery_photos", "filename"),
    ("ix_gallery_user_trash_taken", "gallery_photos", "user_id, is_trashed, taken_at"),
    # The timeline's whole filter + sort, so a page is read in index order
    # instead of filesorting the user's entire library on every scroll.
    ("ix_gallery_timeline", "gallery_photos",
     "user_id, is_trashed, is_archived, taken_at, shot_at, id"),
    # Documents: the folder view, the bin and the dedup key.
    ("ix_documents_user_id", "documents", "user_id"),
    ("ix_documents_folder", "documents", "user_id, folder_id, is_trashed"),
    ("ix_documents_folder_id", "documents", "folder_id"),
    ("ix_documents_content_hash", "documents", "content_hash"),
    # Faces and people.
    ("ix_pp_person_photo", "photo_people", "person_id, photo_id"),
    ("ix_pp_photo", "photo_people", "photo_id"),
    ("ix_people_user", "people", "user_id"),
    # Money: a month's expenses are a range on txn_date within one user.
    ("ix_expenses_user_date", "expenses", "user_id, txn_date"),
    ("ix_audit_user_id", "audit_logs", "user_id, id"),
    # Small per-user tables: every query is "this user's rows".
    ("ix_reminders_user", "reminders", "user_id"),
    ("ix_todos_user", "todos", "user_id"),
    ("ix_habits_user", "habits", "user_id"),
    ("ix_habit_logs_habit_date", "habit_logs", "habit_id, log_date"),
    ("ix_habit_logs_user", "habit_logs", "user_id"),
    ("ix_vault_items_user", "vault_items", "user_id"),
    ("ix_loans_user", "loans", "user_id"),
    ("ix_credit_cards_user", "credit_cards", "user_id"),
    ("ix_insurance_user", "insurance", "user_id"),
    ("ix_investments_user", "investments", "user_id"),
)


def _ensure_indexes() -> None:
    """Create any missing lookup index. Idempotent; safe on MySQL and SQLite.

    A failure is LOGGED, never swallowed: the loop this replaced said
    `except: pass`, which is how ix_documents_folder failed on every boot for
    months (no such column on gallery_photos) and ix_documents_content_hash
    went onto the wrong table, with nothing in any log.
    """
    sqlite = settings.is_sqlite
    with engine.connect() as conn:
        if not sqlite:
            # The old loop created this on gallery_photos, where it duplicates
            # ix_gallery_photos_content_hash. It belongs on documents (below).
            try:
                misplaced = conn.execute(text(
                    "SELECT COUNT(*) FROM information_schema.statistics "
                    "WHERE table_schema = DATABASE() AND table_name = 'gallery_photos' "
                    "AND index_name = 'ix_documents_content_hash'")).scalar()
                if misplaced:
                    conn.execute(text("DROP INDEX ix_documents_content_hash ON gallery_photos"))
                    conn.commit()
                    print("[migrate] dropped misplaced ix_documents_content_hash on gallery_photos")
            except Exception as exc:
                conn.rollback()
                print(f"[migrate] could not drop misplaced index: {exc}")

        for name, table, cols in _LOOKUP_INDEXES:
            try:
                if sqlite:
                    conn.execute(text(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({cols})"))
                else:
                    have = conn.execute(text(
                        "SELECT COUNT(*) FROM information_schema.statistics "
                        "WHERE table_schema = DATABASE() AND table_name = :t "
                        "AND index_name = :i"), {"t": table, "i": name}).scalar()
                    if have:
                        continue
                    conn.execute(text(f"CREATE INDEX {name} ON {table} ({cols})"))
                    print(f"[migrate] index {name} created on {table}")
                conn.commit()
            except Exception as exc:
                conn.rollback()
                print(f"[migrate] index {name} on {table} NOT created: {exc}")


def _security_expiry_to_double(conn) -> bool:
    """Make security_state.expires_at a DOUBLE on MySQL. True if it changed.

    It was FLOAT, and MySQL returns a FLOAT rounded to six significant digits,
    so unix seconds came back up to 5000 s out (1797953891 read as 1797950000).
    Pairing and sign-in codes, lockouts and rate limits were then forgotten the
    moment they were written, or kept up to 83 minutes too long. Found when
    "Connect my phone" said every code had expired. Only a column that is still
    FLOAT is changed, so this runs once per install.
    """
    kind = conn.execute(text(
        "SELECT DATA_TYPE FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = 'security_state' "
        "AND column_name = 'expires_at'")).scalar()
    if not kind or kind.lower() != "float":
        return False
    conn.execute(text("ALTER TABLE security_state MODIFY COLUMN expires_at DOUBLE NOT NULL"))
    return True


def _migrate() -> None:
    """Idempotent schema top-ups for tables created before a column existed.

    The ALTER list below carries long-lived MySQL installs forward. SQLite — every
    customer copy — is handled generically by _sqlite_topup() from the models.
    """
    if settings.is_sqlite:
        # Ordered deliberately: back up before altering, create whole new tables,
        # then add columns missing from tables that already exist.
        needed = _sqlite_pending()
        if needed:
            _backup_sqlite("update")
        Base.metadata.create_all(bind=engine)
        if needed:
            _sqlite_topup()
        # create_all() above only adds constraints to tables it CREATES, and on
        # every existing copy gallery_photos is already there — so the unique
        # index has to be asked for by name. This is the customer path: the
        # MySQL branch below reaches one machine, this one reaches all of them.
        # Same rule as there — a failure here is reported, never swallowed.
        with engine.begin() as conn:
            try:
                conn.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_gallery_user_content "
                    "ON gallery_photos (user_id, content_hash)"))
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_gallery_user_trash_taken "
                    "ON gallery_photos (user_id, is_trashed, taken_at)"))
            except Exception as exc:
                dupes = conn.execute(text(
                    "SELECT COUNT(*) FROM (SELECT user_id, content_hash "
                    "FROM gallery_photos WHERE content_hash IS NOT NULL "
                    "GROUP BY user_id, content_hash HAVING COUNT(*) > 1)")).scalar()
                print("[migrate] uq_gallery_user_content NOT created: %s" % exc)
                if dupes:
                    print("[migrate] %d duplicated photo(s) already in this database. "
                          "Resolve them in Gallery -> Duplicates, then restart to "
                          "finish applying the fix. Nothing has been deleted."
                          % dupes)
        _ensure_indexes()
        _seed_module_grants()
        return

    # FIRST, before any ALTER: create whatever tables do not exist yet.
    #
    # Everything below this line assumes the tables are already there — the top-ups
    # ALTER them and the checkfirst creates cover only tables added since 2026. On a
    # BRAND-NEW MySQL database none of the base tables exist, so the very first
    # statement (`ALTER TABLE licenses ...`) raised "Table 'finmate.licenses'
    # doesn't exist", the exception left _migrate() entirely, and _on_startup()'s
    # `except Exception` printed "[migrate] skipped" and carried on. The result was
    # an app that booted, answered /api/health perfectly — health does not touch the
    # database — and had ZERO tables. Every sign-in failed with no clue why.
    #
    # It never showed on this installation because its tables were created years of
    # releases ago, which is exactly the shape of bug that waits for the day someone
    # follows §5 and sets the app up on a new machine. create_all defaults to
    # checkfirst=True, so on an existing install this is a no-op and the top-ups
    # below then find every column present and skip.
    Base.metadata.create_all(bind=engine)
    from .accounts import ensure_security_columns
    ensure_security_columns(engine)   # users.totp_last_step (one-time 2FA codes)

    stmts = [
        # How many sign-ins a licensed household may have (added August 2026).
        # NULL on rows issued before this, which seats_allowed() reads as 1.
        ("licenses", "seats", "ALTER TABLE licenses ADD COLUMN seats INT NULL"),
        # Card details (17 Dec 2026): issuing bank, network, valid-thru.
        ("credit_cards", "issuer_bank", "ALTER TABLE credit_cards ADD COLUMN issuer_bank VARCHAR(120) NULL"),
        ("credit_cards", "network", "ALTER TABLE credit_cards ADD COLUMN network VARCHAR(20) NULL"),
        ("credit_cards", "expiry_month", "ALTER TABLE credit_cards ADD COLUMN expiry_month INT NULL"),
        ("credit_cards", "expiry_year", "ALTER TABLE credit_cards ADD COLUMN expiry_year INT NULL"),
        # Content-hash exact-dup key for gallery photos (added July 2026).
        ("gallery_photos", "content_hash",
         "ALTER TABLE gallery_photos ADD COLUMN content_hash VARCHAR(64) NULL"),
        # Perceptual-hash (dHash) near-dup key for gallery photos (added July 2026).
        ("gallery_photos", "phash",
         "ALTER TABLE gallery_photos ADD COLUMN phash VARCHAR(16) NULL"),
        # Session-invalidation counter: bumped on password change so old JWTs die.
        ("users", "token_version",
         "ALTER TABLE users ADD COLUMN token_version INT NOT NULL DEFAULT 0"),
        # "Email me when a new device signs in" (signins.py, December 2026).
        # NULL on every existing account, which reads as on.
        ("users", "new_device_alerts",
         "ALTER TABLE users ADD COLUMN new_device_alerts INT NULL"),
        # Document recycle bin + multi-page scans.
        ("documents", "is_trashed",
         "ALTER TABLE documents ADD COLUMN is_trashed TINYINT NOT NULL DEFAULT 0"),
        ("documents", "trashed_at", "ALTER TABLE documents ADD COLUMN trashed_at DATETIME NULL"),
        ("documents", "pages", "ALTER TABLE documents ADD COLUMN pages INT NOT NULL DEFAULT 1"),
        # Starred folders (December 2026).
        ("document_folders", "is_favorite",
         "ALTER TABLE document_folders ADD COLUMN is_favorite TINYINT NOT NULL DEFAULT 0"),
        # Photo capture metadata read from EXIF (added July 2026). All nullable —
        # older photos simply show "not recorded" for the fields they never had.
        ("gallery_photos", "orig_name",
         "ALTER TABLE gallery_photos ADD COLUMN orig_name VARCHAR(255) NULL"),
        ("gallery_photos", "width", "ALTER TABLE gallery_photos ADD COLUMN width INT NULL"),
        ("gallery_photos", "height", "ALTER TABLE gallery_photos ADD COLUMN height INT NULL"),
        ("gallery_photos", "camera",
         "ALTER TABLE gallery_photos ADD COLUMN camera VARCHAR(120) NULL"),
        ("gallery_photos", "lens", "ALTER TABLE gallery_photos ADD COLUMN lens VARCHAR(120) NULL"),
        ("gallery_photos", "lat", "ALTER TABLE gallery_photos ADD COLUMN lat DOUBLE NULL"),
        ("gallery_photos", "lon", "ALTER TABLE gallery_photos ADD COLUMN lon DOUBLE NULL"),
        ("gallery_photos", "shot_at",
         "ALTER TABLE gallery_photos ADD COLUMN shot_at DATETIME NULL"),
        # Hosting provisioned per licence (added July 2026).
        ("licenses", "hostname", "ALTER TABLE licenses ADD COLUMN hostname VARCHAR(255) NULL"),
        ("licenses", "tunnel_id", "ALTER TABLE licenses ADD COLUMN tunnel_id VARCHAR(64) NULL"),
        ("licenses", "tunnel_token", "ALTER TABLE licenses ADD COLUMN tunnel_token TEXT NULL"),
        # Activation lock (Option B): bind a licence to its first machine.
        ("licenses", "machine_id", "ALTER TABLE licenses ADD COLUMN machine_id VARCHAR(64) NULL"),
        ("licenses", "activated_at", "ALTER TABLE licenses ADD COLUMN activated_at DATETIME NULL"),
        # Getting started (23 Dec 2026): has their copy been downloaded, when was
        # the download email last sent, and was the address-off email sent.
        ("licenses", "downloaded_at", "ALTER TABLE licenses ADD COLUMN downloaded_at DATETIME NULL"),
        ("licenses", "download_platform",
         "ALTER TABLE licenses ADD COLUMN download_platform VARCHAR(16) NULL"),
        ("licenses", "downloads", "ALTER TABLE licenses ADD COLUMN downloads INT NULL"),
        ("licenses", "link_sent_at", "ALTER TABLE licenses ADD COLUMN link_sent_at DATETIME NULL"),
        ("licenses", "off_notified_at",
         "ALTER TABLE licenses ADD COLUMN off_notified_at DATETIME NULL"),
        # Text read out of documents and photos (added July 2026).
        ("documents", "ocr_text", "ALTER TABLE documents ADD COLUMN ocr_text TEXT NULL"),
        ("documents", "ocr_at", "ALTER TABLE documents ADD COLUMN ocr_at DATETIME NULL"),
        ("gallery_photos", "ocr_text", "ALTER TABLE gallery_photos ADD COLUMN ocr_text TEXT NULL"),
        ("gallery_photos", "ocr_at", "ALTER TABLE gallery_photos ADD COLUMN ocr_at DATETIME NULL"),
        # Links a resent message back to the original (added July 2026).
        ("broadcasts", "resend_of", "ALTER TABLE broadcasts ADD COLUMN resend_of INT NULL"),
        # A reminder can now name an hour, not just a day (added August 2026).
        # NULL on every existing row, which is exactly right: those were set
        # before there was a time to give, and they keep arriving with the daily
        # summary as they always did.
        ("reminders", "due_time", "ALTER TABLE reminders ADD COLUMN due_time VARCHAR(5) NULL"),
        ("reminders", "notified_on", "ALTER TABLE reminders ADD COLUMN notified_on DATE NULL"),
        # Queued emails can carry a branded HTML part alongside the plain text.
        ("mail_log", "html", "ALTER TABLE mail_log ADD COLUMN html TEXT NULL"),
        # Videos in the gallery. DEFAULT 'photo' rather than NULL: every row
        # that existed before videos did is a photo, and a NULL would make
        # every kind= filter say "or null" for the rest of the app's life.
        ("gallery_photos", "kind",
         "ALTER TABLE gallery_photos ADD COLUMN kind VARCHAR(8) NOT NULL DEFAULT 'photo'"),
        ("gallery_photos", "duration_ms",
         "ALTER TABLE gallery_photos ADD COLUMN duration_ms INT NULL"),
        # Two-factor. two_factor_enabled was already on the model and used by
        # nothing; these are what make it mean something.
        ("users", "totp_secret_enc", "ALTER TABLE users ADD COLUMN totp_secret_enc TEXT NULL"),
        ("users", "recovery_codes", "ALTER TABLE users ADD COLUMN recovery_codes TEXT NULL"),
        ("users", "two_factor_at", "ALTER TABLE users ADD COLUMN two_factor_at DATETIME NULL"),
        # Phone push. 'web' for a browser subscription, 'fcm' for the app.
        ("push_subscriptions", "kind",
         "ALTER TABLE push_subscriptions ADD COLUMN kind VARCHAR(8) NOT NULL DEFAULT 'web'"),
        # A phone that rings its own reminders, so the server does not push a
        # second copy (4626ac3). Missing from this list until 2 Dec 2026: the
        # model had it, so every push and digest query failed on this MySQL
        # with "Unknown column push_subscriptions.handles_reminders".
        ("push_subscriptions", "handles_reminders",
         "ALTER TABLE push_subscriptions ADD COLUMN handles_reminders INT NULL DEFAULT 0"),
        # Card bill alerts by email (22 Dec 2026). On unless switched off.
        ("notification_prefs", "email_bills",
         "ALTER TABLE notification_prefs ADD COLUMN email_bills INT NULL DEFAULT 1"),
        # Lets a phone ask what the server already has before uploading it.
        ("gallery_photos", "source_hash",
         "ALTER TABLE gallery_photos ADD COLUMN source_hash VARCHAR(64) NULL"),
        # Retention clock for the gallery bin. Existing trashed rows are stamped
        # at upgrade (below) rather than left NULL, so the countdown starts the
        # day this ships and nobody loses a photo they binned last week.
        ("gallery_photos", "trashed_at",
         "ALTER TABLE gallery_photos ADD COLUMN trashed_at DATETIME NULL"),
        # Documents become a folder tree (Drive-shaped). NULL = the top level,
        # which is exactly where every pre-existing document belongs, so no
        # backfill is needed and nothing has to be guessed.
        ("documents", "folder_id", "ALTER TABLE documents ADD COLUMN folder_id INT NULL"),
        ("documents", "content_hash",
         "ALTER TABLE documents ADD COLUMN content_hash VARCHAR(64) NULL"),
        # People management (hide, and "me"). Both default 0, which is what
        # every existing person already is.
        ("people", "is_hidden",
         "ALTER TABLE people ADD COLUMN is_hidden TINYINT NOT NULL DEFAULT 0"),
        ("people", "is_me",
         "ALTER TABLE people ADD COLUMN is_me TINYINT NOT NULL DEFAULT 0"),
        # Null on every existing row, which is exactly right: it means "work
        # out this person's best face the next time somebody looks".
        ("people", "portrait_face_id",
         "ALTER TABLE people ADD COLUMN portrait_face_id INT NULL"),
        ("people", "portrait_ok",
         "ALTER TABLE people ADD COLUMN portrait_ok TINYINT NULL"),
        # Archive: out of the timeline, still in the library. Every existing
        # photo is un-archived, which is what DEFAULT 0 already says.
        ("gallery_photos", "is_archived",
         "ALTER TABLE gallery_photos ADD COLUMN is_archived TINYINT NOT NULL DEFAULT 0"),
        # What kind of document this is, and who decided (see app/doctype.py).
        ("documents", "kind", "ALTER TABLE documents ADD COLUMN kind VARCHAR(24) NULL"),
        ("documents", "kind_confidence",
         "ALTER TABLE documents ADD COLUMN kind_confidence DOUBLE NULL"),
        ("documents", "kind_source",
         "ALTER TABLE documents ADD COLUMN kind_source VARCHAR(8) NULL"),
        # Smart albums: a saved query instead of a hand-picked list.
        ("albums", "rule", "ALTER TABLE albums ADD COLUMN rule TEXT NULL"),
        # Where a photo was taken, resolved to a name once rather than on
        # every request.
        ("gallery_photos", "place", "ALTER TABLE gallery_photos ADD COLUMN place VARCHAR(120) NULL"),
        # The edit applied to a photo, so it can be re-rendered or reverted.
        ("gallery_photos", "edit", "ALTER TABLE gallery_photos ADD COLUMN edit TEXT NULL"),
        # One inbox however it was typed (2 Jan 2027). NULL on older requests,
        # which are matched on `email` as before.
        ("licence_requests", "email_key",
         "ALTER TABLE licence_requests ADD COLUMN email_key VARCHAR(160) NULL"),
    ]

    # Face embeddings moved from JSON text to a packed float16 blob (July 2026).
    # The old external face service never ran, so no row was ever written — there
    # is nothing to convert, only a column type to correct.
    with engine.begin() as conn:
        kind = conn.execute(text(
            "SELECT data_type FROM information_schema.columns WHERE table_schema = DATABASE() "
            "AND table_name = 'photo_faces' AND column_name = 'embedding'")).scalar()
        if kind and kind.lower() in ("text", "longtext", "mediumtext"):
            conn.execute(text("DELETE FROM photo_faces"))
            conn.execute(text("ALTER TABLE photo_faces MODIFY COLUMN embedding BLOB NULL"))
    with engine.begin() as conn:
        for table, column, ddl in stmts:
            exists = conn.execute(text(
                "SELECT COUNT(*) FROM information_schema.columns "
                "WHERE table_schema = DATABASE() AND table_name = :t AND column_name = :c"
            ), {"t": table, "c": column}).scalar()
            if not exists:
                conn.execute(text(ddl))
        # Sizes were INT, which tops out at 2,147,483,647 bytes: a file over
        # 2 GB uploaded completely and then failed to be recorded. BIGINT holds
        # any size a disk can. Only columns still INT are changed, so this runs
        # once per install.
        for table, column in (("documents", "size_bytes"), ("document_versions", "size_bytes"),
                              ("gallery_photos", "size_bytes")):
            kind = conn.execute(text(
                "SELECT DATA_TYPE FROM information_schema.columns "
                "WHERE table_schema = DATABASE() AND table_name = :t AND column_name = :c"
            ), {"t": table, "c": column}).scalar()
            if kind and kind.lower() == "int":
                conn.execute(text(f"ALTER TABLE {table} MODIFY COLUMN {column} BIGINT NULL DEFAULT 0"))
    # Its own block, so a refusal is reported and cannot stop the steps below.
    try:
        with engine.begin() as conn:
            if _security_expiry_to_double(conn):
                print("[migrate] security_state.expires_at is DOUBLE now (was FLOAT)")
    except Exception as exc:
        print(f"[migrate] security_state.expires_at NOT changed to DOUBLE: {exc}")
    # Lookup indexes: see _ensure_indexes (it used to be a loop here that put
    # every index on gallery_photos, whatever table it was meant for).
    _ensure_indexes()

    # The one index that is NOT allowed to fail quietly.
    #
    # uq_gallery_user_content is what stops two devices uploading the same
    # photo from creating two rows (see GalleryPhoto.__table_args__). Wrapping
    # it in `except: pass` like the lookup indexes above would be worse than
    # not adding it: the code downstream now treats an IntegrityError as "the
    # other request won", so an install where this index is silently absent
    # keeps duplicating photos while every log line says the fix shipped.
    #
    # It can legitimately fail on ONE database: an install that already holds
    # duplicate rows from before the fix. Those are the user's photos and this
    # function does not get to delete them — the Duplicates screen already
    # exists for exactly that, and a human decides. So: say so, loudly, once
    # per boot, and leave the app working.
    with engine.begin() as conn:
        exists = conn.execute(text(
            "SELECT COUNT(*) FROM information_schema.statistics "
            "WHERE table_schema = DATABASE() AND table_name = 'gallery_photos' "
            "AND index_name = 'uq_gallery_user_content'")).scalar()
        if not exists:
            try:
                conn.execute(text(
                    "CREATE UNIQUE INDEX uq_gallery_user_content "
                    "ON gallery_photos (user_id, content_hash)"))
                print("[migrate] uq_gallery_user_content created")
            except Exception as exc:
                dupes = conn.execute(text(
                    "SELECT COUNT(*) FROM (SELECT user_id, content_hash "
                    "FROM gallery_photos WHERE content_hash IS NOT NULL "
                    "GROUP BY user_id, content_hash HAVING COUNT(*) > 1) d")).scalar()
                print("[migrate] uq_gallery_user_content NOT created: %s" % exc)
                if dupes:
                    print("[migrate] %d duplicated photo(s) already in this database. "
                          "Resolve them in Gallery -> Duplicates, then restart to "
                          "finish applying the fix. Nothing has been deleted."
                          % dupes)

    # New Documents module (added July 2026): create its table and grant it to every
    # existing non-admin user who doesn't have it yet (admins bypass RBAC).
    Document.__table__.create(bind=engine, checkfirst=True)
    DocumentFolder.__table__.create(bind=engine, checkfirst=True)
    DocumentVersion.__table__.create(bind=engine, checkfirst=True)
    Master.__table__.create(bind=engine, checkfirst=True)  # user-managed lookup lists
    # Lists people define themselves, beyond the four the product ships with
    # (added August 2026). Seeded from masters.py's dict on first read, so an
    # installation that never opens the screen behaves exactly as it always did.
    MasterList.__table__.create(bind=engine, checkfirst=True)
    # Push notifications (added July 2026).
    PushSubscription.__table__.create(bind=engine, checkfirst=True)
    NotificationPref.__table__.create(bind=engine, checkfirst=True)
    # In-app notification list (added July 2026).
    Notification.__table__.create(bind=engine, checkfirst=True)
    # CLIP photo embeddings for search-by-content (added July 2026).
    PhotoVector.__table__.create(bind=engine, checkfirst=True)
    PhotoLabel.__table__.create(bind=engine, checkfirst=True)
    # Photo albums (added July 2026).
    Album.__table__.create(bind=engine, checkfirst=True)
    AlbumPhoto.__table__.create(bind=engine, checkfirst=True)
    # Notes module — Keep-style notes + checklist lines (added August 2026).
    Note.__table__.create(bind=engine, checkfirst=True)
    NoteItem.__table__.create(bind=engine, checkfirst=True)
    # Which computers the app has run on (added July 2026).
    AppHost.__table__.create(bind=engine, checkfirst=True)
    # Licences issued to other people (added July 2026, publisher side only).
    License.__table__.create(bind=engine, checkfirst=True)
    # Messages sent to licensed copies (added July 2026).
    Broadcast.__table__.create(bind=engine, checkfirst=True)
    # Versions published to customers (added August 2026).
    Release.__table__.create(bind=engine, checkfirst=True)
    # Storefront licence requests, publisher side only (added August 2026).
    LicenceRequest.__table__.create(bind=engine, checkfirst=True)
    # SMTP settings for emailing customers, publisher side only (added August 2026).
    MailSettings.__table__.create(bind=engine, checkfirst=True)
    # Email send queue/log, site-visit stats, and support tickets (added August 2026).
    MailLog.__table__.create(bind=engine, checkfirst=True)
    SiteStat.__table__.create(bind=engine, checkfirst=True)
    Ticket.__table__.create(bind=engine, checkfirst=True)
    TicketMessage.__table__.create(bind=engine, checkfirst=True)
    # Delivery receipts for those messages (added July 2026). Without them the admin
    # list cannot tell "never collected" from "collected days ago".
    BroadcastReceipt.__table__.create(bind=engine, checkfirst=True)
    # The app's own name and icon, editable by an admin (added July 2026).
    Branding.__table__.create(bind=engine, checkfirst=True)
    # The public web address, editable from inside the app (added July 2026).
    Hosting.__table__.create(bind=engine, checkfirst=True)
    # Phone upload credentials for the Shortcuts route (added August 2026).
    DeviceToken.__table__.create(bind=engine, checkfirst=True)
    # A folder the app watches for new photos (added August 2026).
    AutoImport.__table__.create(bind=engine, checkfirst=True)
    # Habit tracker: the habits and their daily check-ins (added August 2026).
    Habit.__table__.create(bind=engine, checkfirst=True)
    HabitLog.__table__.create(bind=engine, checkfirst=True)
    # What the phone has already had accepted while it was offline (added
    # August 2026). Without it a retried replay makes a second copy of a real
    # record -- see the model.
    SyncOp.__table__.create(bind=engine, checkfirst=True)
    _seed_module_grants()


def _seed_module_grants() -> None:
    """Grant the Documents module to existing non-admin users and finish any vault
    key rotation. Engine-agnostic — both startup paths end here."""
    from .database import SessionLocal
    db = SessionLocal()
    try:
        # Modules added after the first release: grant them to every existing
        # non-admin user on upgrade, or their copies would show a module the gate
        # then 403s — the "shipped but unreachable" trap.
        for module_key in ("documents", "habits", "notes", "memory", "track"):
            have = {uid for (uid,) in db.query(UserModule.user_id)
                    .filter(UserModule.module_key == module_key).all()}
            for (uid,) in db.query(User.id).filter(User.role != "admin").all():
                if uid not in have:
                    db.add(UserModule(user_id=uid, module_key=module_key,
                                      can_view=1, can_create=1, can_edit=1, can_delete=1))
        db.commit()

        # Move any vault secrets still under a rotated-out key onto the current one.
        moved = reencrypt_legacy_items(db)
        if moved:
            print(f"[migrate] re-encrypted {moved} vault secret(s) with the current key")
        elif settings.vault_key_legacy_hex:
            print("[migrate] no vault secrets remain on the legacy key — "
                  "you can now delete VAULT_KEY_LEGACY_HEX from .env")
    finally:
        db.close()


# Lets the licence poller stop promptly on shutdown instead of sleeping out
# its interval while the process tries to exit.
_stop_licence = threading.Event()

# No public /docs, /redoc or /openapi.json. They answered anyone on the
# internet with a 200 KB map of every route this server has — admin, licence and
# hosting included — which is a reconnaissance gift and nothing a user needs.
# The schema is still served at /openapi.json to a request made ON this machine
# (see _local_openapi below), because the endpoint sweep in CLAUDE.md §13 and
# _audit_sweep.ps1 read it from 127.0.0.1.
app = FastAPI(title="API", version="2.0", docs_url=None, redoc_url=None,
              openapi_url=None)
# Titled at startup instead of here: the name lives in the database, which
# is not open yet at import time.


@app.exception_handler(IntegrityError)
async def _integrity_error(request: Request, exc: IntegrityError):
    """A database constraint reaching the client as a bare 500 tells the user
    nothing and looks like the app is broken. Translate the common cases into a
    readable 422 instead — and still log the original for diagnosis."""
    raw = str(getattr(exc, "orig", exc))
    print(f"[integrity] {request.method} {request.url.path}: {raw}")

    msg = "Some required information is missing. Please check the form and try again."
    m = re.search(r"Column '([^']+)' cannot be null", raw)
    if m:
        field = m.group(1).replace("_", " ")
        msg = f"{field.capitalize()} is required."
    elif "Duplicate entry" in raw:
        msg = "That value already exists."
    elif "Data too long" in raw:
        msg = "One of the values is too long."
    return JSONResponse(status_code=422, content={"detail": msg})


#: What branding._row() used to write when nothing had set a name. A row holding
#: exactly this was created BY an older build, not chosen by anybody.
_STOCK_BRANDING = "App"


def _adopt_build_branding() -> None:
    """Replace a placeholder name left by an older build with this build's own.

    A customer's login screen said "App" over the stock rupee mark for days. The
    row was written by branding._row(), which creates one the first moment
    anything asks what the app is called, and older builds wrote a hard-coded
    "App" there.

    Three attempts to repair it failed, and they failed the same way: each copied
    the row out of the database the bundle ships, so each depended on that bundle
    still being beside the app. It is not, after an in-app update — a release is
    one file for every customer and cannot carry anyone's shipped data — and the
    repair then had nothing to read and said nothing about it.

    This needs no files. The build knows its own name (branding._build_brand),
    so a row that is still the old placeholder is simply corrected, on every
    platform, after any update, however the copy got into that state.

    A name somebody set on purpose is left alone: it only replaces a row where
    every part is still the placeholder.
    """
    from .database import SessionLocal
    from .models import Branding
    from .routers import branding as b
    if not b.DEFAULT_NAME or b.DEFAULT_NAME == _STOCK_BRANDING:
        return                      # this build has no name of its own to offer
    db = SessionLocal()
    try:
        row = db.query(Branding).filter(Branding.id == 1).first()
        if row is None:
            return                  # _row() will create it from the build's brand
        stale = ((not row.app_name or row.app_name == _STOCK_BRANDING)
                 and not (row.tagline or "").strip()
                 and int(row.icon_version or 0) == 0)
        if not stale:
            return
        row.app_name = b.DEFAULT_NAME
        row.short_name = b.DEFAULT_SHORT
        row.tagline = b.DEFAULT_TAGLINE
        row.theme_color = b.DEFAULT_THEME
        row.updated_at = ist.now()
        db.commit()
        b.forget_name()
        print(f"[branding] this copy had no name of its own — using "
              f"{b.DEFAULT_NAME}")
    finally:
        db.close()


def _enforce_licence_role() -> None:
    """The signed licence decides the holder's role; the database may not disagree.

    A licensed copy is meant to have no administrator at all -- an administrator
    there can reach User management, the Licences screen and "Move everything to
    another computer", none of which belong to a customer.

    It went wrong for a real customer. `licence.key` travels read-only inside the
    .app and is copied out on first run, and in the build that customer installed
    that copy happened *after* the first-run account was created. So the account
    was made with no licence in sight, the launcher fell to its "this is somebody's
    own installation" branch, and it made them an admin. The current build copies
    the licence out first, but that does not help a copy already in someone's
    hands: records live in Application Support and survive the app being replaced,
    so the wrong role outlives every update.

    Hence a correction at startup rather than a fix in the installer alone. The
    licence is Ed25519-signed and carries `role`, so it -- not a row anyone could
    have edited -- is the authority on what its holder may do. Matched on the
    licence's own email, so it can only ever demote the person the licence names.
    """
    if not settings.licensed_mode:
        return
    payload = licensing.parse(licensing.read_token(settings.license_path),
                              settings.license_public_key_hex) or {}
    # An unreadable or unsigned licence says nothing about anybody's role. Acting
    # on one would let an edited file change what an account may do, which is the
    # opposite of the point.
    if payload.get("state") in (licensing.INVALID, licensing.MISSING):
        return
    # Whoever the licence names AND grants admin to, if anyone. Everybody else in
    # a licensed copy is a user -- not just the licence holder. The holder was the
    # one made an admin by the first-run bug, but an admin can create more admins,
    # and those accounts are exactly the ones a check aimed at the holder would
    # walk straight past.
    keep = ""
    if payload.get("role") == "admin":
        keep = (payload.get("email") or "").strip().lower()

    from .database import SessionLocal
    from .models import User
    db = SessionLocal()
    try:
        wrong = [u for u in db.query(User).filter(User.role == "admin").all()
                 if (u.email or "").strip().lower() != keep]
        for u in wrong:
            u.role = "user"
            # Retire their existing sessions too. Leaving a token alive that was
            # minted while the row said admin is how a demotion becomes cosmetic.
            u.token_version = int(u.token_version or 0) + 1
        if wrong:
            db.commit()
            print(f"[licence] this copy is licensed to be used, not administered "
                  f"— corrected {', '.join(u.email for u in wrong)}")
    finally:
        db.close()


_data_gone = threading.Event()   # set once the records' drive is confirmed unplugged


def _watch_data_drive() -> None:
    """Stop cleanly the moment the drive holding the records is unplugged.

    A customer may keep their records on an external disk (that is now allowed —
    see bundle/wizard.py). The danger with SQLite on removable storage is that a
    yank mid-write corrupts the file, and historically it also killed the process
    with an uncatchable SIGBUS from the memory-mapped WAL. Two belts now handle
    it: the database opens with mmap off (database.py), turning a vanished drive
    into a catchable I/O error rather than a crash; and this watchdog notices the
    folder disappear and shuts the app down at once, before another write can be
    attempted against storage that is no longer there.

    Only for SQLite on a folder that can actually go away — the internal disk
    never does, so there is nothing to watch. The check is a cheap `os.stat` of
    the data folder, and a single blip does not count: the drive must be missing
    for two checks in a row (a brief bus reset or sleep/wake must not close the
    app), after which we exit immediately. Exiting is safe for the records: every
    committed transaction is already on the drive, and refusing to touch it again
    is exactly the point. When the owner plugs the drive back in and reopens the
    app, resolve_data_dir() finds their records untouched.
    """
    if not settings.is_sqlite:
        return
    data_dir = settings.sqlite_path.parent

    def _reachable() -> bool:
        try:
            os.stat(data_dir)
            return True
        except OSError:
            return False

    def _loop() -> None:
        misses = 0
        while True:
            time.sleep(3)
            if _reachable():
                misses = 0
                continue
            misses += 1
            if misses < 2:
                continue   # one blip is a bus reset or a wake, not an unplug
            _data_gone.set()
            print(f"\n[data] the drive holding your records ({data_dir}) is no "
                  f"longer connected. Closing now to keep them safe — plug the "
                  f"drive back in and reopen the app.\n", flush=True)
            # Hard exit on purpose: do NOT let any shutdown handler run a query
            # against storage that is gone. The last committed record is already
            # written; nothing here is lost.
            os._exit(3)

    threading.Thread(target=_loop, name="finmate-drive-watch", daemon=True).start()


@app.on_event("startup")
def _on_startup() -> None:
    # BEFORE anything opens the database: if the file is corrupt (a bad unplug of
    # an external drive, a power cut mid-write), restore the newest good backup in
    # its place rather than migrate and serve a broken or blank database over
    # someone's real records. No-op when the database is fine or simply absent.
    try:
        backup.ensure_healthy_or_restore()
        # Leave a trace. Before this, a records drive could fail, be worked
        # around, and leave nothing on the machine saying it had ever happened --
        # so "has this happened before?" was unanswerable and every recurrence
        # was diagnosed from scratch.
        from . import incidents as _inc
        _inc.note_startup_faults()
    except Exception as e:
        print(f"[backup] startup health check skipped: {e}")
    try:
        _migrate()
    except Exception as e:  # never block boot on a migration hiccup
        print(f"[migrate] skipped: {e}")
    # Cards added before the bank picker (17 Dec 2026) had only a name: fill
    # in the bank from it ("HDFC SWIGGY" -> HDFC Bank). Only empty ones.
    try:
        from .database import SessionLocal as _S
        from .routers.cards import backfill_issuers
        _db = _S()
        try:
            n = backfill_issuers(_db)
            if n:
                print(f"[cards] bank filled in for {n} card(s) from their names")
        finally:
            _db.close()
    except Exception as e:
        print(f"[cards] bank backfill skipped: {e}")
    try:
        _adopt_build_branding()
    except Exception as e:
        print(f"[branding] name check skipped: {e}")
    try:
        _enforce_licence_role()
    except Exception as e:
        print(f"[licence] role check skipped: {e}")
    # After the migration, so the branding table is certain to exist. This is what
    # /docs and any generated client are titled.
    app.title = f"{_app_name()} API"
    # Note which computer this is. A move shows up here as a new row, which is the
    # only signal anyone gets that the app is being served from somewhere else.
    try:
        from .database import SessionLocal
        db = SessionLocal()
        try:
            host = hosts.record(db)
            print(f"[host] running on {host.hostname} ({host.os_name}) at {host.local_ip}")
        finally:
            db.close()
    except Exception as e:
        print(f"[host] could not record: {e}")
    # Ask the publisher whether this copy's licence still stands. On a thread and
    # never awaited: the answer is not worth delaying startup for, and a customer
    # whose internet is down must still get their app.
    if settings.licensed_mode:
        def _wait_seconds(state: dict) -> float:
            """How long before asking the publisher again.

            Driven by the expiry date, not the clock. A copy with ten months left
            has nothing to learn from asking every fifteen minutes, and a customer
            who notices their records machine contacting the supplier all day reads
            it as the app reporting on them — which is a fair reading, and not what
            this is for.

            So: once at startup, then once a day until the licence is close to
            running out, then attentively while it matters. Expiry itself needs no
            network at all — the date is inside the signed licence and is checked
            offline on every request. This trip exists to hear about a withdrawal,
            and to show the supplier is still being reached (licensing.OFFLINE).
            """
            days = state.get("days_left")
            if state.get("state") == licensing.OFFLINE or not isinstance(days, int):
                return settings.licence_poll_minutes * 60
            if days <= settings.licence_watch_days:
                return settings.licence_poll_minutes * 60
            # Sleep until the watch window opens, waking a little early so a
            # renewal that lands during it is still noticed -- but never more
            # than a day. A copy now stops when its supplier has not answered
            # for licensing.OFFLINE_DAYS, and sleeping for months between
            # checks would have stopped a copy that was simply never restarted.
            return min(86400.0, max(3600.0, (days - settings.licence_watch_days) * 86400.0))

        def _check_licence():
            # Still a loop, not a single check at startup: a withdrawal has to be
            # able to land on a machine that is left running for weeks, which was a
            # real failure once -- a suspended copy kept working indefinitely
            # because the licence was only read at boot. What changed is the
            # cadence: see _wait_seconds().
            first = True
            delay = settings.licence_poll_minutes * 60
            while True:
                if not first:
                    _stop_licence.wait(delay)
                    if _stop_licence.is_set():
                        return
                first = False
                try:
                    # Renewal by itself: if the supplier has extended this
                    # licence, collect the new one before reading the state,
                    # so a copy that ran out starts again with no key to type.
                    # Same trip as the check below; fetch_renewal never raises
                    # and only ever installs a licence that runs LATER.
                    if licensing.fetch_renewal(settings.license_path,
                                               settings.license_public_key_hex):
                        print("[licence] a renewed licence arrived and was installed")
                    s = licensing.refresh(settings.license_path,
                                          settings.license_public_key_hex)
                    delay = _wait_seconds(s)
                    when = (f", next check in {delay / 86400:.0f} days"
                            if delay >= 86400 else "")
                    print(f"[licence] {s.get('state')} — "
                          f"{s.get('reason') or 'valid'}{when}")
                    # Same trip, same thread: anything the supplier has announced
                    # since last time becomes a notification here.
                    db = SessionLocal()
                    try:
                        got = licensing.pull_announcements(
                            db, settings.license_path, settings.license_public_key_hex)
                        if got:
                            print(f"[licence] {got} announcement(s) received")
                    finally:
                        db.close()
                except Exception as e:
                    # Offline, or the supplier is down. Neither is the customer's
                    # fault and neither should stop the app — try again next tick.
                    print(f"[licence] check skipped: {e}")
        threading.Thread(target=_check_licence, daemon=True).start()

    # Watch the records' drive: if it is an external disk that gets unplugged,
    # close cleanly before a write can corrupt the file. No-op on the internal
    # disk (it never vanishes) and on MySQL.
    try:
        _watch_data_drive()
    except Exception as e:
        print(f"[data] drive watch could not start: {e}")

    # Take a backup to the internal disk if the last one is a day old. Done after
    # the migration so the snapshot matches the current schema, and on a thread so
    # a large database never delays the app becoming reachable. The scheduler keeps
    # it going daily thereafter.
    try:
        threading.Thread(target=lambda: backup.maybe_backup("startup"),
                         name="finmate-backup", daemon=True).start()
    except Exception as e:
        print(f"[backup] startup backup skipped: {e}")

    scheduler.start()
    # The email queue worker — sends queued customer mail one at a time in the
    # background, so a bulk broadcast never blocks the request that started it.
    try:
        mailer.start_worker()
    except Exception as exc:
        print(f"[startup] mail worker: {exc}")
    # Photo indexing resumes itself: anything uploaded while the app was down, or
    # left over from an interrupted pass, gets picked up without anyone asking.
    try:
        indexer.start_if_idle_work()
    except Exception as e:
        print(f"[indexer] could not start: {e}")

    # The watched folder, if anyone has set one. Started unconditionally: the
    # thread checks for enabled rows itself, and a backup that only resumes when
    # somebody opens the settings screen is not a backup.
    try:
        autoimport.start()
    except Exception as e:
        print(f"[autoimport] could not start: {e}")

    # Keep the tunnel up alongside the app. The promise is that the owner's
    # records are reachable while their computer is on, and that needs the
    # connector alive too — not just this process. Inside the startup hook, not
    # at import: importing this module must not launch a subprocess, or every
    # tool that merely inspects the app would start a tunnel.
    #
    # Also ask the supplier, in the background, whether it is keeping a web
    # address for this copy (reserved_address.py). Only until it has answered
    # once; returns at once and never raises.
    from . import reserved_address
    reserved_address.ask_soon()
    if settings.licensed_mode:
        try:
            tunnelrun.note_port_of_an_older_address()
        except Exception as e:
            print(f"[tunnel] could not note the address's port: {e}")
    tunnelrun.start()

    # "Don't sleep while plugged in" (Profile > Keep it running). Off unless the
    # owner turned it on; the thread only follows a marker file beside the data.
    try:
        keepawake.start(settings.sqlite_path.parent if settings.is_sqlite
                        else BACKEND_DIR / "data")
    except Exception as e:
        print(f"[keep-awake] could not start: {e}")

    # A licensed copy IS somebody's personal server, so it starts with their
    # computer from day one rather than waiting to be told. Done once: if they
    # turn it off, it stays off.
    if settings.licensed_mode:
        try:
            data_dir = (settings.sqlite_path.parent if settings.is_sqlite
                        else BACKEND_DIR / "data")
            if autostart.ensure_default(data_dir):
                print("[autostart] enabled for this licensed copy")
        except Exception as e:
            print(f"[autostart] skipped: {e}")


@app.on_event("shutdown")
def _on_shutdown() -> None:
    _stop_licence.set()
    tunnelrun.stop()
    keepawake.stop()


# Content-Security-Policy for the built SPA. 'unsafe-inline' is needed for styles
# only (React writes inline style attributes); scripts stay strictly same-origin.
# blob: covers the object URLs used to render private documents.
_CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' blob: data:",
    # media-src, added when the gallery learned to hold video. Without it a
    # <video> falls back to default-src, which happens to allow 'self' — so it
    # worked, by accident, and would have broken the day default-src tightened.
    "media-src 'self' blob:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    # Named rather than left to default-src, so each says what it means and a
    # future change to the default cannot quietly widen one of them.
    "frame-src 'none'",
    "worker-src 'self'",          # the service worker, and nothing else
    "manifest-src 'self'",
])
# Anything that slipped through as http:// is fetched over https instead of
# being blocked outright. On a customer's own domain this is the difference
# between a mixed-content failure they cannot diagnose and it simply working.
#
# ONLY over https. Sent on a plain-http page — the home-network address,
# http://192.168.x.x:8080, which is how the phone reaches its own computer —
# it upgrades the page's OWN scripts to https://192.168.x.x:8080, which nothing
# answers, and the page is blank. Found 2 Dec 2026 when the phone's Sheets
# editor opened white on a LAN address: every /assets/ request failed with
# ERR_SSL_PROTOCOL_ERROR. Same rule as HSTS below.
_CSP_HTTPS = _CSP + "; upgrade-insecure-requests"


# Endpoints a licensed copy must answer even when its licence has lapsed. Without
# these the customer cannot sign in to read *why* it stopped, cannot see the
# expiry date to quote when renewing, and cannot install the replacement licence —
# a dead end that generates a support call for every renewal.
_LICENCE_OPEN = ("/api/health", "/api/auth/login", "/api/auth/me",
                 # Proves this is the household's own computer before a phone on
                 # home Wi-Fi sends it a token; reveals nothing, rate limited.
                 "/api/connect/prove",
                 "/api/licence/status", "/api/licence/activate",
                 # Whose licence a pasted key is, and "Check again" on the
                 # screen of a copy that has been offline too long.
                 "/api/licence/preview", "/api/licence/check-now",
                 # The lapsed-licence screen still has to say the app's own name
                 # and show its icon, so reading the branding stays open. It is a
                 # read of the name and colour only — never anything about data.
                 "/api/branding",
                 # The sign-in screen's connection switch (LAN vs the public
                 # domain) is on that same lapsed-licence screen, so reading the
                 # addresses stays open too. Addresses only — never any data.
                 "/api/hosting/addresses")

# Getting your own records out is never blocked, in any licence state.
#
# A lapsed licence ends someone's right to *use* the software. It does not make
# their own records ours to withhold, and holding them hostage over a renewal is
# not a position to be in — commercially or otherwise. This used to be a
# grace-period-only exemption, which meant that three days after expiry a customer
# who simply forgot to renew could no longer get their data out at all.
#
# Covers the whole export flow by prefix: POST to start, GET to poll, and the
# history list. Still behind authentication like everything else — this lets the
# signed-in owner take their own data, not a stranger.
_DATA_OUT = ("/api/system/export",)


def _app_name() -> str:
    """The app's own name, for messages shown to a customer.

    Read straight from the database rather than cached: this runs only on the
    blocked-licence path, which is rare, and a stale name on the one screen that
    tells someone their copy has stopped would be a poor place to save a query.
    Falls back to the default if anything at all goes wrong — a licence message
    must never itself fail.
    """
    try:
        from .database import SessionLocal
        from .routers.branding import current as _branding
        db = SessionLocal()
        try:
            return _branding(db)["app_name"]
        finally:
            db.close()
    except Exception:
        from .routers.branding import DEFAULT_NAME
        return DEFAULT_NAME


#: What still answers while the records folder is unusable. Health so the desktop
#: shell can tell the server is alive rather than reporting it dead, and the
#: storage endpoints themselves so the recovery screen can do its job.
_STORAGE_OPEN = ("/api/health", "/api/storage/")


def _storage_problem() -> dict | None:
    """The records-folder fault the launcher found, if it found one.

    Read from the environment on every request rather than cached at import: the
    recovery screen clears it after repointing the app, and a cached copy would
    keep the customer locked out of a folder that now works.
    """
    raw = os.environ.get("SAFENEST_STORAGE_PROBLEM", "").strip()
    if not raw:
        return None
    try:
        out = json.loads(raw)
        return out if isinstance(out, dict) else None
    except ValueError:
        # Malformed is still a fault -- it means the launcher tried to report one.
        return {"reason": "unreadable"}


def _storage_sentence(problem: dict) -> str:
    """The fault in a sentence the owner can act on.

    Names the volume, says plainly that nothing has been deleted, and gives the
    one next action. "Nothing has been deleted" is not reassurance padding -- an
    app that will not open is read as data loss, and that guess is what makes
    someone reinstall, which is the one action that can turn a recoverable
    situation into a real one.
    """
    volume = problem.get("volume") or problem.get("folder") or "another disk"
    reason = problem.get("reason")
    if problem.get("mode") == "fallback":
        return (f"Your records are kept on {volume}, which cannot be read at the "
                f"moment, so you are working from the copy on this computer. "
                f"Nothing has been deleted. Anything you change now stays here "
                f"until that drive is back.")
    if reason == "missing":
        return (f"Your records are kept on {volume}, which is not connected. "
                f"Nothing has been deleted. Plug it in and try again, or choose "
                f"to use the records on this computer.")
    if reason == "readonly":
        return (f"Your records are on {volume}, which is refusing to be written "
                f"to. Nothing has been deleted. It may be locked or need "
                f"reconnecting.")
    return (f"Your records are on {volume}, which is connected but cannot be "
            f"read. Nothing has been deleted, and nothing here has been changed. "
            f"Reconnect it or try a different cable, then try again.")



@app.middleware("http")
async def licence_gate(request: Request, call_next):
    """Stop a licensed copy that has expired, been withdrawn, or lost its licence.

    Only ever active when licensed_mode is on, which the bundler sets for copies
    handed to other people. The publisher's own installation never has it, so this
    is inert here.
    """
    if not settings.licensed_mode:
        return await call_next(request)
    path = request.url.path
    if not path.startswith("/api/") or path.startswith(_LICENCE_OPEN):
        return await call_next(request)
    # Above the blocking check on purpose: expired, withdrawn, corrupt and missing
    # all reach it, because in every one of those cases the records are still the
    # customer's.
    if path.startswith(_DATA_OUT):
        return await call_next(request)

    state = licensing.cached_status(settings.license_path,
                                    settings.license_public_key_hex)
    kind = state.get("state", licensing.INVALID)
    if licensing.is_blocked(kind):
        return JSONResponse(status_code=402, content={
            "detail": state.get("reason") or f"This copy of {_app_name()} needs a valid licence.",
            # reason and days_away are for the screen the copy shows instead of
            # the app: it said only "Activate this copy" whatever the cause, and
            # an OFFLINE copy needs "check again", not a new key.
            "licence": {"state": kind, "expires_on": state.get("expires_on"),
                        "key_id": state.get("kid"), "reason": state.get("reason"),
                        "days_away": state.get("days_away")},
        })
    # Export already returned above, so it needs no second exemption here.
    if kind == licensing.GRACE and request.method not in ("GET", "HEAD", "OPTIONS"):
        return JSONResponse(status_code=402, content={
            "detail": state.get("reason") or "This licence has expired.",
            "licence": {"state": kind, "expires_on": state.get("expires_on"),
                        "key_id": state.get("kid"), "readOnly": True},
        })
    return await call_next(request)


@app.middleware("http")
async def storage_gate(request: Request, call_next):
    """Refuse everything while the records folder cannot be read, and say why.

    ABOVE the licence gate deliberately. A folder that will not read cannot yield
    a licence either, so without this the customer is told their licence is
    missing -- which sends them chasing a licence that is fine and sitting on the
    very drive that is the actual fault. One cause should produce one message.

    503 rather than 500: this is temporary and about the machine, not the request.
    Anything written now would land in a fallback folder and become a second,
    diverging copy of records the owner believes they have one of, so writes are
    refused rather than accepted somewhere harmless-looking.
    """
    problem = _storage_problem()
    if problem is None:
        return await call_next(request)
    # "fallback" means the launcher already repaired this: the drive is not
    # readable, but this computer held a used records folder and the app opened
    # on it. There is nothing to block -- the app works. The fault is still
    # reported at /api/storage/problem so every screen can carry the banner, and
    # blocking here instead would take a working app away from somebody to tell
    # them about a drive they cannot fix from this screen anyway.
    if problem.get("mode") == "fallback":
        return await call_next(request)
    path = request.url.path
    if not path.startswith("/api/") or path.startswith(_STORAGE_OPEN):
        return await call_next(request)
    return JSONResponse(status_code=503, content={
        "detail": _storage_sentence(problem),
        "storage": problem,
    })


def _from_the_local_network(request: Request) -> bool:
    """True for a visit from another device on this computer's own network.

    Judged on the connection's own address, never on a header anybody can
    send. Visits through the copy's web address come from the connector on
    this computer, and uvicorn writes the visitor's public address in for
    those -- so loopback and public addresses are this computer and the
    internet, and only a private (home-network) address is another device
    here. Anything that is not an address at all (a test client) is local.
    """
    import ipaddress
    host = request.client.host if request.client else ""
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if addr.version == 6 and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return not (addr.is_loopback or addr.is_global)


@app.middleware("http")
async def lan_gate(request: Request, call_next):
    """Refuse other devices on this network when the owner kept the copy to
    this computer, or when a Mac is on a network it was never allowed on.

    The choice lives in lanaccess (see its docstring). Only in a licensed
    copy: the publisher's own server listens on 127.0.0.1 behind its tunnel
    and has no such choice to make.
    """
    if not settings.licensed_mode or not _from_the_local_network(request):
        return await call_next(request)
    from . import lanaccess
    if lanaccess.wanted():
        return await call_next(request)
    said = ("This computer is not letting other devices on this network in. "
            "Use its web address, or on the computer allow Phones on this Wi-Fi.")
    if request.url.path.startswith("/api/"):
        return JSONResponse(status_code=403, content={"detail": said, "lan": "off"})
    return Response(said, status_code=403, media_type="text/plain; charset=utf-8")


#: Where refused uploads are recorded, so a backup that "keeps failing" can be
#: diagnosed from the computer instead of from a description of the phone.
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.exception_handlers import http_exception_handler


UPLOAD_LOG = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                          "upload_failures.log")


@app.exception_handler(StarletteHTTPException)
async def _http_exception_with_cause(request: Request,
                                     exc: StarletteHTTPException):
    """The default handler, plus the CAUSE written down for upload failures.

    FastAPI turns a body it cannot parse into
    `HTTPException(400, "There was an error parsing the body") from e`. The
    message names nothing: a malformed boundary, a client that hung up
    mid-part and a part-size limit all read identically, and they want
    different fixes. Four of them arrived in the same second from the phone
    and there was no way to tell which.

    The original is still on `__cause__` at this point, so it is logged before
    the response goes out. The response itself is unchanged — the cause can
    name internals and belongs in a file on this machine, not in a reply to a
    phone.
    """
    if exc.status_code >= 400 and "/api/gallery/upload" in request.url.path:
        cause = exc.__cause__ or exc.__context__
        if cause is not None:
            try:
                with open(UPLOAD_LOG, "a", encoding="utf-8") as f:
                    f.write("%s  cause %s: %s\n" % (
                        ist.now().strftime("%Y-%m-%d %H:%M:%S"),
                        type(cause).__name__, str(cause)[:300]))
            except Exception:
                pass
    return await http_exception_handler(request, exc)


@app.exception_handler(Exception)
async def _unhandled_error(request: Request, exc: Exception):
    """Any exception no route handled.

    It used to reach the app as a bare "Internal Server Error", which every
    screen showed as-is and nobody could trace. Now the person gets a sentence
    with a short reference, and errors.log gets the full traceback under the
    same reference.
    """
    ref = errorlog.new_ref()
    errorlog.server_error(request, exc, ref)
    return JSONResponse(status_code=500, content={
        "detail": "Something went wrong on the computer running the app. "
                  f"Please try again. If it keeps happening, quote reference {ref}.",
        "ref": ref,
    })


@app.middleware("http")
async def log_upload_failures(request: Request, call_next):
    """Write down every upload this server REFUSES, and why.

    A backup that fails tells the owner "N photos: <reason>" on the phone, and
    that sentence is the whole diagnosis — but it lives on a screen nobody
    here can see, and three separate rounds of this were spent guessing at it.
    The server knows the half it refused; it simply never wrote it down.

    Only the upload routes, and only failures: this is a diagnostic, not an
    access log, and an access log on a machine that receives twenty thousand
    photos is its own problem. A request that never ARRIVES still cannot
    appear here — and that absence is itself the answer, because it means the
    phone gave up before sending.
    """
    # A TRANSFER THAT DIES LEAVES NO RESPONSE TO INSPECT.
    #
    # This middleware only ever looked at `resp`, so it could only see
    # failures the server chose to return. An upload whose connection drops
    # part-way — the phone moving off wifi, the tunnel hiccuping, the laptop
    # sleeping — never produces a response at all, and was therefore
    # completely invisible: the log stayed silent while a video failed over
    # and over. "Nothing in the log" was being read as "nothing was tried",
    # and those are very different conclusions to act on.
    path = request.url.path
    watched = "/api/gallery/upload" in path
    try:
        resp = await call_next(request)
    except BaseException as exc:
        # Re-raised immediately — this observes, it does not handle. A
        # ClientDisconnect is ordinary and must still reach the server's own
        # handling; swallowing it here would turn a dropped upload into a
        # phantom success.
        if watched:
            try:
                with open(UPLOAD_LOG, "a", encoding="utf-8") as f:
                    f.write("%s  DROP %s?%s  %s: %s\n" % (
                        ist.now().strftime("%Y-%m-%d %H:%M:%S"),
                        path, str(request.url.query)[:200],
                        type(exc).__name__, str(exc)[:150]))
            except Exception:
                pass
        raise

    if resp.status_code < 400 or not watched:
        return resp

    # READING THE REASON OFF A STREAMED RESPONSE.
    #
    # The previous attempt took `resp.body`, and there is never one here: a
    # middleware written this way is handed a streaming response, and the
    # payload only exists while its iterator is being consumed. So every entry
    # said "400" and nothing else — the instrument was half-built, and a bare
    # 400 is exactly as useless as the phone screen it was meant to replace.
    #
    # The body is drained here and the response rebuilt from it. That is safe
    # for these: an error from this API is a short JSON object, never a file
    # being streamed back. It is deliberately scoped to failures on the upload
    # routes so no successful download is ever buffered.
    detail = ""
    try:
        chunks = [chunk async for chunk in resp.body_iterator]
        raw = b"".join(chunks)
        detail = " " + raw.decode("utf-8", "replace")[:200]
        rebuilt = Response(
            content=raw,
            status_code=resp.status_code,
            headers={k: v for k, v in resp.headers.items()
                     if k.lower() != "content-length"},
            media_type=resp.media_type,
        )
    except Exception:
        # Could not read it back. Log what is known and hand the original on
        # — a diagnostic that breaks the thing it is diagnosing is worse than
        # no diagnostic.
        rebuilt = resp

    try:
        with open(UPLOAD_LOG, "a", encoding="utf-8") as f:
            f.write("%s  %-3d %s?%s%s\n" % (
                ist.now().strftime("%Y-%m-%d %H:%M:%S"),
                resp.status_code, path, str(request.url.query)[:200], detail))
    except Exception:
        pass
    return rebuilt


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    # HSTS and upgrade-insecure-requests only over TLS — behind
    # cloudflared/Tailscale the local hop is plain HTTP, so trust the
    # forwarded scheme they set.
    https = (request.url.scheme == "https"
             or request.headers.get("x-forwarded-proto", "").lower() == "https")
    resp.headers.setdefault("Content-Security-Policy", _CSP_HTTPS if https else _CSP)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    # Every capability this app never uses, refused up front. A browser will not
    # even prompt, so a page that somehow ran here could not ask for the
    # microphone, the location, or a payment sheet.
    resp.headers.setdefault(
        "Permissions-Policy",
        "geolocation=(), microphone=(), camera=(), payment=(), usb=(), "
        "magnetometer=(), gyroscope=(), accelerometer=(), midi=(), "
        "serial=(), bluetooth=(), display-capture=(), "
        "interest-cohort=(), browsing-topics=()")
    resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    # Nobody else's page may fetch a photo, a document or an API response from
    # here, even with a URL. The signed media links are already owner-bound and
    # expiring; this stops a leaked one being embedded elsewhere at all.
    resp.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    # The Flash-era crossdomain.xml family. Long dead, still checked by scanners,
    # and free to close.
    resp.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    # Naming the server and its version tells a scanner which exploits to try
    # first. It buys an attacker time and buys us nothing.
    # _cached: a database round-trip per response for a header would be absurd.
    from .routers.branding import app_name_cached
    resp.headers["Server"] = app_name_cached()
    # --- caching policy -----------------------------------------------------
    # Cloudflare caches by file extension unless the origin says otherwise, which
    # previously froze /sw.js at the edge for 4h and pinned phones to an old build.
    # Set these explicitly rather than relying on defaults.
    path = request.url.path
    if path.startswith("/api/"):
        # Personal data: never let a shared proxy or browser hold on to it —
        # unless the route chose its own policy. Signed media and avatars send
        # `private, max-age=…` (browser-only, owner-bound URL); overwriting that
        # with no-store made every thumbnail a fresh download on every visit and
        # forbade even ETag revalidation. A route that says nothing still gets
        # no-store, so every JSON response keeps the old behaviour.
        if "cache-control" not in resp.headers:
            resp.headers["Cache-Control"] = "no-store"
    elif path.startswith("/assets/"):
        # Vite content-hashes these, so a new build is a new URL — cache hard.
        # Only a file that was actually found: a 404 marked immutable would be
        # held for a year by the browser and the edge, so an asset requested a
        # moment before a deploy finished could never be fetched again.
        resp.headers["Cache-Control"] = ("public, max-age=31536000, immutable"
                                         if resp.status_code in (200, 206, 304)
                                         else "no-store")
    elif path in ("/", "/index.html", "/sw.js", "/manifest.webmanifest"):
        # Must be revalidated every load or a deploy can never reach the client.
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
    if https:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    # No credentials. Sign-in is a bearer token in a header, never a cookie, so
    # a cross-origin page has nothing ambient to borrow and there is no reason to
    # let one send credentials at all. (The allowed origins are the Vite dev
    # server's, which proxies /api anyway.)
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Added after CORS so it runs outermost: a plain-http visit through the tunnel
# is sent to https before anything else sees it. LAN/loopback is untouched.
from .https_guard import HttpsRedirectMiddleware  # noqa: E402
app.add_middleware(HttpsRedirectMiddleware)

for r in (alerts, auth, dashboard, briefing, loans, cards, resources, expenses, reminders, todos, habits, notes, memories, track, vault, gallery, people, documents, sheets, docs, masters, notifications, system, activity, admin, licences, search, branding, hosting, household, releases, devices, signins, autoimports, sync, welcome):
    app.include_router(r.router)
app.include_router(licences.public)   # /api/licence/... — customer-facing, separate prefix
app.include_router(alerts.public)     # /api/public/card-paid — the bill email's signed link
app.include_router(storage.router)   # /api/storage — recovery when the records folder is unreadable
app.include_router(errorlog.router)  # /api/system/client-error — web and phone report their errors
app.include_router(releases.public)   # /api/licence/update, /download
app.include_router(household.updater) # /api/update — the customer half
app.include_router(mobile.router)     # /api/mobile/... — the phone's own updates
app.include_router(connect.router)    # /api/connect/... — direct on home Wi-Fi
app.include_router(connectpage.pages) # /connect — the page a phone's camera opens from the QR code
# The storefront exists ONLY on the publisher — the box that holds the signing
# key and issues licences. Registering it behind is_publisher means a customer
# copy never even has these routes, on top of the admin+publisher gates inside.
if settings.is_publisher:
    app.include_router(storefront.public)   # /api/public/download, licence-request
    app.include_router(storefront.admin_r)  # /api/licence-requests — admin review
    app.include_router(storefront.pages)    # /get — the download page itself
    app.include_router(mail.router)         # /api/admin/mail — SMTP settings
    app.include_router(support.admin_t)     # /api/admin/tickets — manage support
    app.include_router(support.public_t)    # /api/public/support — website tickets
# Icon files and the manifest. Registered here, ahead of the SPA mount below, so
# the generated manifest wins over the one compiled into the build — otherwise a
# renamed app would keep its old name on every home screen.
app.include_router(branding.files)

# NOTE: uploaded photos are deliberately NOT exposed through a static mount. They
# are served by /api/gallery/media/{name} against a short-lived, owner-bound
# signature — see app/signing.py. Re-adding a StaticFiles mount here would make
# every photo world-readable to anyone who learns (or guesses) a filename.


@app.get("/api/health")
def health():
    return {"ok": True, "service": "finmate-api", "version": "2.0"}


@app.get("/openapi.json", include_in_schema=False)
def _local_openapi(request: Request):
    """The API schema, for tooling running on this computer only.

    Anything that arrived through the tunnel or from the LAN gets the same 404
    an unknown path gets, so the route does not even confirm it exists.
    """
    try:
        storage._at_the_machine(request)
    except HTTPException:
        raise HTTPException(404, "Not Found")
    return JSONResponse(app.openapi())


# Serve the built SPA (frontend/dist) from this same origin when it exists — used
# by the HTTPS "phone" server so the API and app share one secure origin. Mounted
# LAST so it never shadows /api. Absent in pure dev (Vite serves it).
# FRONTEND_DIST wins when set. Inside a packaged build the module path is not the
# source tree — app/ is frozen into the executable — so walking up from __file__
# lands somewhere that does not exist, and the app serves its API perfectly while
# returning 404 for the actual web page. The launcher sets this explicitly.
_dist = os.environ.get("FRONTEND_DIST") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "frontend", "dist")


def _branded_index() -> str:
    """index.html with the app's real name substituted into the head.

    The compiled index.html carries the build-time name in <title> and in
    apple-mobile-web-app-title, and those are read before any JavaScript runs. So
    a renamed app flashed the OLD name in the browser tab on every cold load, and
    an iPhone home-screen shortcut kept it permanently. branding.ts fixes the tab
    a moment later, which is exactly long enough to be seen.

    Same tactic as the generated manifest: registered ahead of the SPA mount so it
    wins over the file on disk.
    """
    import re
    from html import escape
    from .database import SessionLocal

    with open(os.path.join(_dist, "index.html"), encoding="utf-8") as fh:
        html = fh.read()
    try:
        db = SessionLocal()
        try:
            b = branding.current(db)
        finally:
            db.close()
    except Exception:
        return html      # a missing name must never cost the person their app

    name = escape(b["app_name"], quote=True)
    html = re.sub(r"<title>.*?</title>", f"<title>{name}</title>", html, count=1,
                  flags=re.S)
    html = re.sub(r'(<meta name="apple-mobile-web-app-title" content=")[^"]*(")',
                  lambda m: m.group(1) + name + m.group(2), html, count=1)
    html = re.sub(r'(<meta name="theme-color" content=")[^"]*(")',
                  lambda m: m.group(1) + escape(b["theme_color"], quote=True)
                  + m.group(2), html, count=1)
    return html


def _request_host(request: Request) -> str:
    """The hostname the visitor actually typed, lower case and without the port.

    Read from the Host header rather than from the socket: every request arrives
    over the tunnel from 127.0.0.1, so the socket only ever says "localhost" and
    could never tell the website apart from the app. cloudflared forwards the
    original Host untouched; x-forwarded-host is honoured first for the benefit
    of any other proxy put in front later.
    """
    raw = (request.headers.get("x-forwarded-host")
           or request.headers.get("host") or "")
    return raw.split(",")[0].strip().lower().split(":")[0]


if os.path.isdir(_dist):
    @app.get("/", include_in_schema=False)
    @app.get("/index.html", include_in_schema=False)
    def _index(request: Request):
        """The app at "/", or the website at "/" when the website has its own name.

        The storefront and the app share ONE origin — same FastAPI process, same
        tunnel — and differ only in what the root path returns. That keeps every
        relative URL on the storefront page (/api/public/download/meta, the
        licence form, /branding/icon-192.png) same-origin, so the split costs no
        CORS configuration and no second server.

        Falls through to the app whenever anything is off — no site host set, not
        the publisher, the page file missing. A website that is briefly the app is
        recoverable; a sign-in screen that 500s because the storefront moved is
        not.
        """
        if settings.matches_site_host(_request_host(request)) and settings.is_publisher:
            try:
                from .database import SessionLocal
                db = SessionLocal()
                try:
                    return storefront.storefront_page(db)
                finally:
                    db.close()
            except Exception as exc:
                # Logged, not swallowed. Falling through is the right behaviour —
                # the visitor still gets a working page — but a website quietly
                # serving the app instead of itself would otherwise look like a
                # DNS problem and be debugged in entirely the wrong place.
                print(f"[site] storefront at / failed, serving the app instead: {exc}")
        return HTMLResponse(_branded_index())

    app.mount("/", StaticFiles(directory=_dist, html=True), name="spa")
else:
    print(f"[spa] no built web app at {_dist} — API only")
