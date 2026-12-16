"""Short-lived security state, shared by every server process.

Rate limits, unknown-email lockouts, spent 2FA challenges, handoff codes and
emailed sign-in codes used to live in Python dicts. That held only while the
app was ONE process that never restarted: a restart forgot every lockout (so a
guesser could simply wait for one), and a second uvicorn worker kept its own
counts, which halves every limit and loses any code minted on the other worker.

Each entry is one row of `security_state` (models.SecurityState): a key, a
small JSON value and an expiry. `update()` is the only way to change one, and
it is atomic: a process lock for threads in this process, and a row lock
(SELECT ... FOR UPDATE on MySQL; SQLite takes a write lock) across processes,
so two requests can never both read "3 tries" and both write "4".

If the database cannot be reached the same calls fall back to an in-process
dict and say so in the log. That keeps every limit and lockout ON, process-wide
rather than server-wide, instead of failing open.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

_lock = threading.RLock()
_mem: dict[str, tuple[float, Any]] = {}      # fallback: key -> (expires_at, value)
_MEM_MAX = 20000
_last_purge = 0.0
_PURGE_EVERY = 300.0                         # seconds between expired-row sweeps
_warned = False

Updater = Callable[[Any], tuple[Any, Any]]


def _session():
    from .database import SessionLocal
    return SessionLocal()


def _warn(exc: Exception) -> None:
    global _warned
    if not _warned:
        print(f"[shared_state] database unavailable, keeping security state in memory: {exc}")
        _warned = True


def _mem_update(key: str, fn: Updater, ttl: float, now: float):
    exp, cur = _mem.get(key, (0.0, None))
    if exp <= now:
        cur = None
    new, result = fn(cur)
    if new is None:
        _mem.pop(key, None)
    else:
        _mem[key] = (now + ttl, new)
        if len(_mem) > _MEM_MAX:
            for k in [k for k, (e, _v) in _mem.items() if e <= now]:
                _mem.pop(k, None)
            if len(_mem) > _MEM_MAX:
                for k in sorted(_mem, key=lambda k: _mem[k][0])[: len(_mem) // 2]:
                    _mem.pop(k, None)
    return result


def update(key: str, fn: Updater, ttl: float) -> Any:
    """Atomically read `key`, call fn(current) -> (new, result), store `new`.

    `current` is None when the key is absent or expired. Returning new=None
    deletes the key; otherwise it is stored for `ttl` seconds from now. `fn`
    must not raise or have side effects: it may run twice if two processes
    insert the same new key at once. Returns `result`.
    """
    from .models import SecurityState
    now = time.time()
    with _lock:
        for attempt in (1, 2):
            db = None
            try:
                db = _session()
                row = (db.query(SecurityState).filter(SecurityState.key == key)
                       .with_for_update().first())
                cur = json.loads(row.value) if row is not None and row.expires_at > now else None
                new, result = fn(cur)
                if new is None:
                    if row is not None:
                        db.delete(row)
                elif row is not None:
                    row.value = json.dumps(new)
                    row.expires_at = now + ttl
                else:
                    db.add(SecurityState(key=key, value=json.dumps(new), expires_at=now + ttl))
                db.commit()
                _maybe_purge(db, now)
                return result
            except IntegrityError:
                # Another process inserted the same key between our read and
                # our insert. Read it again and apply fn to what it wrote.
                if db is not None:
                    db.rollback()
                if attempt == 2:
                    return _mem_update(key, fn, ttl, now)
            except SQLAlchemyError as exc:
                if db is not None:
                    db.rollback()
                _warn(exc)
                return _mem_update(key, fn, ttl, now)
            finally:
                if db is not None:
                    db.close()


def get(key: str) -> Any:
    """The live value, or None. Read-only."""
    from .models import SecurityState
    now = time.time()
    with _lock:
        db = None
        try:
            db = _session()
            row = db.query(SecurityState).filter(SecurityState.key == key).first()
            return json.loads(row.value) if row is not None and row.expires_at > now else None
        except SQLAlchemyError as exc:
            _warn(exc)
            exp, v = _mem.get(key, (0.0, None))
            return v if exp > now else None
        finally:
            if db is not None:
                db.close()


def delete(key: str) -> None:
    update(key, lambda _cur: (None, None), ttl=0)


def delete_prefix(prefix: str) -> None:
    """Drop every key starting with `prefix` (tests, and "forget this user")."""
    from .models import SecurityState
    with _lock:
        for k in [k for k in _mem if k.startswith(prefix)]:
            _mem.pop(k, None)
        db = None
        try:
            db = _session()
            esc = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            (db.query(SecurityState)
             .filter(SecurityState.key.like(f"{esc}%", escape="\\"))
             .delete(synchronize_session=False))
            db.commit()
        except SQLAlchemyError as exc:
            if db is not None:
                db.rollback()
            _warn(exc)
        finally:
            if db is not None:
                db.close()


def _maybe_purge(db, now: float) -> None:
    """Drop expired rows now and then, so the table stays small."""
    global _last_purge
    if now - _last_purge < _PURGE_EVERY:
        return
    _last_purge = now
    from .models import SecurityState
    try:
        (db.query(SecurityState).filter(SecurityState.expires_at <= now)
         .delete(synchronize_session=False))
        db.commit()
    except SQLAlchemyError:
        db.rollback()
