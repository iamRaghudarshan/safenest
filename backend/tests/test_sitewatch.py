"""The website watcher (sitewatch.py): what it writes down, and when.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_sitewatch.py -q
"""
from __future__ import annotations

from datetime import datetime, timedelta

from app import sitewatch
from app.config import settings
from app.models import SiteDay, SiteOutage

T0 = datetime(2026, 12, 31, 9, 30, 0)


def _at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def test_checks_that_pass_leave_no_outage(db):
    for m in range(5):
        assert sitewatch.record(db, _at(m), True) is None
    assert db.query(SiteOutage).count() == 0
    s = sitewatch.summary(db, _at(5))
    assert (s["checks"], s["failed"], s["up_pct"], s["last"], s["down_now"]) == (5, 0, 100.0, None, False)


def test_failures_in_a_row_are_one_outage_that_ends_at_the_first_pass(db):
    sitewatch.record(db, _at(0), True)
    sitewatch.record(db, _at(1), False, "outside", "No answer in 15 seconds.")
    sitewatch.record(db, _at(2), False, "outside", "HTTP 530: something else")
    sitewatch.record(db, _at(3), False, "outside", "")
    assert sitewatch.summary(db, _at(3))["down_now"] is True
    sitewatch.record(db, _at(4), True)

    rows = db.query(SiteOutage).all()
    assert len(rows) == 1
    o = rows[0]
    # The reason kept is the first one: that is what started it.
    assert (o.started_at, o.ended_at, o.checks, o.detail) == (_at(1), _at(4), 3, "No answer in 15 seconds.")
    s = sitewatch.summary(db, _at(5))
    assert (s["checks"], s["failed"], s["down_now"]) == (5, 3, False)
    assert s["up_pct"] == 40.0
    assert s["last"]["minutes"] == 3 and s["last"]["what"] == "outside"


def test_one_failed_check_is_kept_as_a_one_minute_outage(db):
    """The morning this was written for: a single miss between two passes."""
    sitewatch.record(db, _at(0), True)
    sitewatch.record(db, _at(1), False, "outside", "No answer in 15 seconds.")
    sitewatch.record(db, _at(2), True)
    last = sitewatch.summary(db, _at(3))["last"]
    assert last["minutes"] == 1 and last["open"] is False
    assert last["what_text"] == "The website did not answer from outside."


def test_a_gap_between_checks_is_written_down_as_the_server_being_off(db):
    sitewatch.record(db, _at(0), True)
    sitewatch.record(db, _at(1), True)
    # Nothing for 45 minutes: the PC was asleep. Then a check that passes.
    sitewatch.record(db, _at(46), True)
    rows = db.query(SiteOutage).all()
    assert [(o.what, o.started_at, o.ended_at) for o in rows] == [("off", _at(1), _at(46))]
    s = sitewatch.summary(db, _at(47))
    # 3 checks passed; 45 minutes nobody could check are counted as down.
    assert (s["checks"], s["failed"], s["off_minutes"]) == (3, 0, 45)
    assert s["up_pct"] == round(100.0 * 3 / 48, 2)


def test_a_short_pause_is_not_called_off(db):
    """The daily backup can hold the loop for minutes; that is not an outage."""
    sitewatch.record(db, _at(0), True)
    sitewatch.record(db, _at(9), True)
    assert db.query(SiteOutage).count() == 0


def test_an_outage_running_when_the_server_stopped_carries_on_through_the_gap(db):
    sitewatch.record(db, _at(0), True)
    sitewatch.record(db, _at(1), False, "outside", "No answer in 15 seconds.")
    sitewatch.record(db, _at(60), True)
    rows = db.query(SiteOutage).all()
    assert len(rows) == 1
    assert (rows[0].what, rows[0].started_at, rows[0].ended_at) == ("outside", _at(1), _at(60))


def test_the_week_is_counted_per_day(db):
    for d in range(10):
        sitewatch.record(db, T0 - timedelta(days=d), d != 2)
    assert db.query(SiteDay).count() == 10
    s = sitewatch.summary(db, T0, days=7)
    assert (s["checks"], s["failed"]) == (7, 1)


def test_what_a_refused_answer_means():
    assert "tunnel is not connected" in sitewatch.explain_status(530)
    assert "app did not answer" in sitewatch.explain_status(502)
    assert "could not reach this computer" in sitewatch.explain_status(522)
    assert sitewatch.explain_status(418) == "HTTP 418."


def test_probe_never_raises():
    ok, why = sitewatch.probe("http://127.0.0.1:9/api/health", timeout=2)
    assert ok is False and why


def test_run_checks_the_public_address_and_only_on_the_publisher(db, monkeypatch):
    asked = []

    def fake(url):
        asked.append(url)
        return (len(asked) != 2, "No answer in 15 seconds.")

    monkeypatch.setattr(sitewatch.weburl, "public_url", lambda _db: "https://example.test/")
    monkeypatch.setattr(settings, "license_signing_key_hex", "")
    assert sitewatch.run(db, _at(0), probe_fn=fake) == "skip"
    assert asked == [] and db.query(SiteDay).count() == 0

    monkeypatch.setattr(settings, "license_signing_key_hex", "ab" * 32)
    assert sitewatch.run(db, _at(0), probe_fn=fake) == "ok"
    assert sitewatch.run(db, _at(1), probe_fn=fake) == "outside"
    assert sitewatch.run(db, _at(2), probe_fn=fake) == "ok"
    assert asked == ["https://example.test/api/health"] * 3
    assert sitewatch.outages(db, _at(3))[0]["minutes"] == 1


def test_run_does_nothing_without_a_public_address(db, monkeypatch):
    monkeypatch.setattr(settings, "license_signing_key_hex", "ab" * 32)
    monkeypatch.setattr(sitewatch.weburl, "public_url", lambda _db: "")
    assert sitewatch.run(db, _at(0), probe_fn=lambda url: (False, "x")) == "skip"
    assert db.query(SiteDay).count() == 0


def test_a_database_that_was_away_is_written_down_when_it_is_back(db, monkeypatch):
    monkeypatch.setattr(settings, "license_signing_key_hex", "ab" * 32)
    monkeypatch.setattr(sitewatch, "_pending", None)

    def boom(_db):
        raise RuntimeError("pool timeout")

    monkeypatch.setattr(sitewatch.weburl, "public_url", boom)
    assert sitewatch.run(db, _at(0), probe_fn=lambda url: (True, "")) == "database"
    assert sitewatch.run(db, _at(1), probe_fn=lambda url: (True, "")) == "database"
    monkeypatch.setattr(sitewatch.weburl, "public_url", lambda _db: "https://example.test")
    assert sitewatch.run(db, _at(3), probe_fn=lambda url: (True, "")) == "ok"
    rows = db.query(SiteOutage).all()
    assert [(o.what, o.started_at, o.ended_at) for o in rows] == [("database", _at(0), _at(3))]
    assert "pool timeout" in rows[0].detail


def test_the_admin_route_reports_it(db):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import ist
    from app.models import User
    from app.routers import admin as admin_router
    from app.security import create_token, hash_password

    now = ist.now()
    sitewatch.record(db, now - timedelta(minutes=2), True)
    sitewatch.record(db, now - timedelta(minutes=1), False, "outside", "No answer in 15 seconds.")
    u = User(name="Owner", email="owner@example.com", password_hash=hash_password("x" * 12),
             role="admin", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    app = FastAPI()
    app.include_router(admin_router.router)
    c = TestClient(app)
    r = c.get("/api/admin/site-watch", headers={"Authorization": f"Bearer {create_token(u)}"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["down_now"] is True and body["failed"] == 1
    assert body["outages"][0]["detail"] == "No answer in 15 seconds."
    assert c.get("/api/admin/site-watch").status_code in (401, 403)
