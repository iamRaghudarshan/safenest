"""Is the website answering? Asked once a minute, and every failure is kept.

Publisher only. On 31 December 2026 three requests to the public address got
no answer for a few seconds, and nothing anywhere could say why: the server had
not restarted, and the tunnel keeps no log file. This is the record that was
missing that morning.

One check is one GET of the public address's /api/health from this computer:
out to Cloudflare and back in through the tunnel, which is the road a
customer's request takes. A check made over the loopback address would have
passed that morning.

Three kinds of failure are told apart, because each has a different cure:

  outside    the public address did not answer (tunnel, or this PC's internet)
  database   the database did not answer, so nothing could be written
  off        the server was not running at all (PC off, asleep, restarting)

"off" cannot be seen while it happens: a watcher that is switched off records
nothing. It is noticed afterwards, as a gap between two checks.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta

from sqlalchemy import func, text

from . import ist, weburl
from .config import settings
from .models import SiteDay, SiteOutage

TIMEOUT = 15.0
#: Longer than any single pass of the scheduler loop this runs in. The daily
#: backup can hold the loop for minutes; that is not the server being off.
GAP = timedelta(minutes=10)

WHAT = {
    "outside": "The website did not answer from outside.",
    "database": "The database did not answer.",
    "off": "The server was not running.",
}

_lock = threading.Lock()
#: A failure that could not be written because the database was the thing that
#: failed. Written as soon as the database answers again.
_pending: dict | None = None


def explain_status(code: int) -> str:
    """What a non-200 answer on the public address means, in plain words."""
    if code == 530:
        return "HTTP 530: the tunnel is not connected to Cloudflare."
    if code in (502, 503, 504):
        return f"HTTP {code}: the tunnel is up, but the app did not answer it."
    if 520 <= code <= 526:
        return f"HTTP {code}: Cloudflare could not reach this computer."
    return f"HTTP {code}."


def probe(url: str, timeout: float = TIMEOUT) -> tuple[bool, str]:
    """(answered, why not). Never raises."""
    import requests
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "SafeNest-sitewatch"})
    except requests.exceptions.Timeout:
        return False, f"No answer in {int(timeout)} seconds."
    except requests.exceptions.ConnectionError as exc:
        return False, f"Could not connect: {type(exc).__name__}. {str(exc)[:160]}"
    except Exception as exc:                      # a watcher must outlive its target
        return False, f"{type(exc).__name__}: {str(exc)[:200]}"
    if r.status_code == 200:
        return True, ""
    return False, explain_status(r.status_code)


def _day(db, now: datetime) -> SiteDay:
    key = now.date().isoformat()
    row = db.query(SiteDay).filter(SiteDay.day == key).first()
    if not row:
        row = SiteDay(day=key, checks=0, failed=0)
        db.add(row)
    return row


def record(db, now: datetime, ok: bool, what: str = "outside", detail: str = "") -> SiteOutage | None:
    """Write one check down. Returns the outage it opened or lengthened, if any.

    Pure of the network, so every rule has a test: the gap that means the
    server was off, one outage per stretch of failures, and an outage ending
    at the first check that passes.
    """
    last = db.query(func.max(SiteDay.last_at)).scalar()
    running = (db.query(SiteOutage).filter(SiteOutage.ended_at.is_(None))
               .order_by(SiteOutage.id.desc()).first())
    if last and now - last > GAP and not running:
        # The server stopped while the site was fine. If an outage was already
        # running when it stopped, that one simply carries on through the gap.
        db.add(SiteOutage(started_at=last, ended_at=now, what="off", checks=0,
                          detail="No check ran in this time: the PC was off or asleep, "
                                 "or the server was restarting."))
    day = _day(db, now)
    day.checks = int(day.checks or 0) + 1
    day.last_at = now
    if ok:
        if running:
            running.ended_at = now
        db.commit()
        return None
    day.failed = int(day.failed or 0) + 1
    if running:
        running.checks = int(running.checks or 0) + 1
    else:
        running = SiteOutage(started_at=now, what=what[:16], detail=(detail or "")[:300], checks=1)
        db.add(running)
    db.commit()
    return running


def run(db, now: datetime | None = None, probe_fn=probe) -> str:
    """One check, from the scheduler. Returns "ok", the kind of failure, or "skip"."""
    global _pending
    if not settings.is_publisher:
        return "skip"
    now = now or ist.now()
    with _lock:
        try:
            base = weburl.public_url(db)
            db.execute(text("SELECT 1"))
        except Exception as exc:
            db.rollback()
            if _pending is None:
                _pending = {"at": now, "detail": f"{type(exc).__name__}: {str(exc)[:200]}"}
            return "database"
        if _pending is not None:
            # The database is back: write down the stretch it was away for.
            db.add(SiteOutage(started_at=_pending["at"], ended_at=now, what="database",
                              detail=_pending["detail"][:300], checks=1))
            db.commit()
            _pending = None
        if not base:
            return "skip"
        ok, detail = probe_fn(f"{base.rstrip('/')}/api/health")
        record(db, now, ok, "outside", detail)
        return "ok" if ok else "outside"


def _minutes(a: datetime, b: datetime) -> int:
    return max(1, round((b - a).total_seconds() / 60))


def outage_row(o: SiteOutage, now: datetime) -> dict:
    end = o.ended_at or now
    return {"id": o.id, "started_at": ist.fmt(o.started_at), "ended_at": ist.fmt(o.ended_at),
            "open": o.ended_at is None, "minutes": _minutes(o.started_at, end),
            "what": o.what, "what_text": WHAT.get(o.what or "", ""), "detail": o.detail or ""}


def summary(db, now: datetime | None = None, days: int = 7) -> dict:
    """How much of the last `days` the site was up, and the last failure.

    Each check stands for the minute it was made in. Minutes the server was off
    were never checked, so they are added from the "off" outages: leaving them
    out would let a PC that was off all night read as 100%.
    """
    now = now or ist.now()
    since_day = (now.date() - timedelta(days=days - 1)).isoformat()
    since = now - timedelta(days=days)
    rows = db.query(SiteDay).filter(SiteDay.day >= since_day).all()
    checks = sum(int(r.checks or 0) for r in rows)
    failed = sum(int(r.failed or 0) for r in rows)
    off = 0
    for o in (db.query(SiteOutage).filter(SiteOutage.what == "off",
                                           SiteOutage.ended_at >= since).all()):
        off += _minutes(max(o.started_at, since), o.ended_at)
    total = checks + off
    last = db.query(SiteOutage).order_by(SiteOutage.started_at.desc(), SiteOutage.id.desc()).first()
    return {"days": days, "checks": checks, "failed": failed, "off_minutes": off,
            "up_pct": round(100.0 * (checks - failed) / total, 2) if total else None,
            "down_now": bool(last and last.ended_at is None),
            "last": outage_row(last, now) if last else None}


def outages(db, now: datetime | None = None, limit: int = 50) -> list[dict]:
    now = now or ist.now()
    rows = (db.query(SiteOutage).order_by(SiteOutage.started_at.desc(), SiteOutage.id.desc())
            .limit(max(1, min(int(limit or 50), 200))).all())
    return [outage_row(o, now) for o in rows]
