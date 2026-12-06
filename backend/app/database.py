from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker

from .config import settings

if settings.is_sqlite:
    # SQLite runs inside this process rather than over a socket, so the MySQL pool
    # options don't apply. check_same_thread=False is required because FastAPI serves
    # requests from a thread pool and a Session may be used off the creating thread.
    engine = create_engine(settings.database_url, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(conn, _record):
        cur = conn.cursor()
        # WAL lets the daily-digest thread read while a request writes, instead of
        # the two blocking each other; FK enforcement is off by default in SQLite.
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=8000")
        # NO memory-mapped database file. This is what makes an external drive
        # survivable: with mmap on, unplugging the drive mid-run faults the mapping
        # and the process dies with a SIGBUS ("the backing vnode was force
        # unmounted") that no `except` can catch and that can corrupt the file.
        # With mmap off, the same unplug raises an ordinary "disk I/O error" that
        # is catchable, and the drive watchdog (main.py) stops the app cleanly
        # before it comes to that. Keep it 0.
        cur.execute("PRAGMA mmap_size=0")
        # Fold the WAL back into the main file often, so at any instant almost all
        # the records live in the one .db file rather than a side WAL that a yank
        # could strand.
        cur.execute("PRAGMA wal_autocheckpoint=200")
        cur.close()
else:
    # Sized to the work, not left at SQLAlchemy's 5 + 10. Sync routes run on
    # AnyIO's 40-thread pool and half a dozen background threads (indexer,
    # scheduler, mailer, autoimport, licence, tunnel) hold sessions of their own;
    # Max_used_connections on the live MySQL had hit exactly 15, i.e. the old pool
    # had been drained. MySQL's max_connections is 151, so 40 here leaves plenty.
    # pool_timeout=10: a stall now fails a request in 10 s instead of queueing it
    # for 30. LIFO keeps a few hot connections busy and lets the rest idle out.
    engine = create_engine(settings.database_url, pool_pre_ping=True, pool_recycle=1800,
                           pool_size=20, max_overflow=20, pool_timeout=10,
                           pool_use_lifo=True)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def release(db) -> None:
    """Hand this request's database connection back to the pool NOW.

    For a route that ends in a FileResponse/StreamingResponse. FastAPI closes a
    `Depends(get_db)` session only after the last byte of the response has been
    sent, so every thumbnail, video and 190 MB download used to hold a pooled
    connection for the whole transfer — a gallery grid of 150 tiles or a few
    slow downloads drained the pool and every other request then queued for a
    connection ("DB pool timeout"). Call this once the route has read what it
    needs from the database and before it returns the file.

    Objects already loaded stay readable (close() expunges, it does not
    expire), and the session remains usable — touching it again simply checks
    out a fresh connection — so a stray later query is slow, never broken. The
    dependency's own close() afterwards is a harmless no-op.
    """
    try:
        db.close()
    except Exception as exc:  # never let tidying up fail the download
        print(f"[db] release failed: {exc}")
