"""Fourth security round (16 Dec 2026, audit phase 3) — one test per fix.

  1. The rate limiter's clean-up judges each bucket by its own window, so a
     short-window route no longer resets a long-window sign-in counter.
  2. The limiter's table has a hard size cap.
  3. Guessing the current password through a signed-in session is limited per
     account, not only per address.

Run from backend/:  venv/Scripts/python.exe -m pytest tests -q
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import ist, ratelimit
from app.models import User
from app.routers import auth as auth_router
from app.security import create_token, hash_password

PW = "correct horse battery staple"


def _req(ip: str):
    return SimpleNamespace(client=SimpleNamespace(host=ip), headers={})


def test_short_window_cleanup_keeps_long_window_counts(monkeypatch):
    ratelimit._buckets.clear()
    clock = [1000.0]
    monkeypatch.setattr(ratelimit.time, "time", lambda: clock[0])
    for _ in range(3):
        ratelimit.rate_limit(_req("9.9.9.9"), "hourly", limit=3, window=3600)
    clock[0] += 120                       # quiet for two minutes
    for i in range(6000):                 # a 60 s route pushes the table past its prune point
        ratelimit.rate_limit(_req(f"10.0.{i // 250}.{i % 250}"), "minutely", limit=5, window=60)
    with pytest.raises(HTTPException) as e:
        ratelimit.rate_limit(_req("9.9.9.9"), "hourly", limit=3, window=3600)
    assert e.value.status_code == 429


def test_limiter_table_has_a_hard_cap(monkeypatch):
    ratelimit._buckets.clear()
    monkeypatch.setattr(ratelimit, "_MAX_BUCKETS", 1000)
    monkeypatch.setattr(ratelimit.time, "time", lambda: 5000.0)
    for i in range(6000):
        ratelimit.rate_limit(_req(f"10.1.{i // 250}.{i % 250}"), "x", limit=5, window=3600)
    assert len(ratelimit._buckets) <= 5000


def test_password_guess_limited_per_account_across_addresses(db):
    ratelimit._buckets.clear()
    now = ist.now()
    u = User(name="Owner", email="o@example.com", password_hash=hash_password(PW), role="user",
             status="active", token_version=0, failed_logins=0, created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    app = FastAPI()
    app.include_router(auth_router.router)
    c = TestClient(app, client=("127.0.0.1", 50000))   # behind the tunnel
    h = {"Authorization": f"Bearer {create_token(u)}"}
    codes = []
    for i in range(12):
        # A different address each time: the per-address limit never trips.
        r = c.post("/api/auth/2fa/disable", json={"password": "wrong guess"},
                   headers={**h, "x-forwarded-for": f"203.0.113.{i}"})
        codes.append(r.status_code)
    assert codes[:10] == [403] * 10
    assert codes[10:] == [429, 429]


# --------------------------------------------------- deleting your account ---

def _person(db, email, role="user"):
    now = ist.now()
    u = User(name=email, email=email, password_hash=hash_password(PW), role=role,
             status="active", token_version=0, failed_logins=0, created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    return u


def _authed(u):
    app = FastAPI()
    app.include_router(auth_router.router)
    return TestClient(app), {"Authorization": f"Bearer {create_token(u)}"}


def test_member_can_delete_own_account_and_data(db):
    from app.models import Note
    ratelimit._buckets.clear()
    _person(db, "owner@example.com", role="admin")
    member = _person(db, "member@example.com")
    mid = member.id
    db.add(Note(user_id=mid, title="private", created_at=ist.now(), updated_at=ist.now()))
    db.commit()
    c, h = _authed(member)
    info = c.get("/api/auth/delete-account", headers=h).json()
    assert info["allowed"] is True and info["summary"]["counts"].get("notes") == 1
    # Needs the word AND the password.
    assert c.post("/api/auth/delete-account", json={"password": PW}, headers=h).status_code == 422
    assert c.post("/api/auth/delete-account", json={"password": "nope", "confirm": "DELETE"},
                  headers=h).status_code == 403
    r = c.post("/api/auth/delete-account", json={"password": PW, "confirm": "delete"}, headers=h)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.query(User).get(mid) is None
    assert db.query(Note).filter(Note.user_id == mid).count() == 0
    # The old session is dead with the account.
    assert c.get("/api/auth/me", headers=h).status_code == 401


def test_owner_cannot_delete_the_copy_out_from_under_everyone(db):
    ratelimit._buckets.clear()
    owner = _person(db, "owner@example.com", role="admin")
    _person(db, "member@example.com")
    c, h = _authed(owner)
    info = c.get("/api/auth/delete-account", headers=h).json()
    assert info["allowed"] is False and info["reason"]
    r = c.post("/api/auth/delete-account", json={"password": PW, "confirm": "DELETE"}, headers=h)
    assert r.status_code == 409
    db.expire_all()
    assert db.query(User).get(owner.id) is not None


def test_store_required_pages_are_served():
    from app.routers import storefront
    app = FastAPI()
    app.include_router(storefront.pages)
    c = TestClient(app)
    for path, words in (("/privacy", "Privacy Policy"), ("/delete-account", "Delete your SafeNest account")):
        r = c.get(path)
        assert r.status_code == 200 and words in r.text


def test_security_status_adds_up_and_reports_the_account(db):
    from app import security_audit as sa
    a = sa.AUDIT
    assert sum(c["passed"] for c in a["categories"]) == a["passed"]
    assert sum(c["total"] for c in a["categories"]) == sa.total() == 48
    ratelimit._buckets.clear()
    u = _person(db, "someone@example.com")
    c, h = _authed(u)
    r = c.get("/api/auth/security", headers=h).json()
    assert r["account"] == {"two_factor": False, "recovery_left": None}
    assert r["audit"]["failing"] == 0 and r["audit"]["total"] == 48
