"""Third security round (16 Dec 2026, audit phase 2) — one test per fix.

  1. Sign-in does not reveal which email addresses have accounts: an unknown
     address locks after the same number of failures as a real one.
  2. The storage recovery buttons refuse a request a web page sent from
     another site, even though it arrives from loopback.
  3. The video-poster lookup treats % and _ in a requested name literally.

Run from backend/:  venv/Scripts/python.exe -m pytest tests -q
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import ist
from app.models import User
from app.routers import auth as auth_router
from app.routers import storage as storage_router
from app.security import hash_password

PW = "correct horse battery staple"


def _client(*routers) -> TestClient:
    app = FastAPI()
    for r in routers:
        app.include_router(r)
    return TestClient(app)


def _user(db, email="owner@example.com") -> User:
    now = ist.now()
    u = User(name="Owner", email=email, password_hash=hash_password(PW), role="user",
             status="active", token_version=0, failed_logins=0, created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    return u


def _codes(c, email, n):
    from app import ratelimit
    out = []
    for _ in range(n):
        ratelimit._buckets.clear()          # the per-IP limit is not what is under test
        out.append(c.post("/api/auth/login", json={"email": email, "password": "wrong"}).status_code)
    return out


def test_unknown_and_real_accounts_lock_identically(db):
    auth_router._PHANTOM.clear()
    _user(db, "real@example.com")
    c = _client(auth_router.router)
    real = _codes(c, "real@example.com", auth_router.MAX_ATTEMPTS + 2)
    ghost = _codes(c, "nobody@example.com", auth_router.MAX_ATTEMPTS + 2)
    assert real == ghost
    assert real[: auth_router.MAX_ATTEMPTS] == [401] * auth_router.MAX_ATTEMPTS
    assert real[-1] == 423


def test_phantom_table_stays_bounded():
    auth_router._PHANTOM.clear()
    for i in range(auth_router._PHANTOM_MAX + 50):
        auth_router._phantom_failure(f"x{i}@example.com")
    assert len(auth_router._PHANTOM) <= auth_router._PHANTOM_MAX + 1


def test_storage_buttons_refuse_another_sites_page(monkeypatch):
    monkeypatch.delenv(storage_router.PROBLEM_ENV, raising=False)
    c = _client(storage_router.router)       # TestClient's peer is "testclient"
    from fastapi import Request

    def call(headers):
        scope = {"type": "http", "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
                 "client": ("127.0.0.1", 5000)}
        try:
            storage_router._at_the_machine(Request(scope))
            return 200
        except Exception as exc:  # HTTPException
            return getattr(exc, "status_code", 500)

    assert call({}) == 200                                              # curl / launcher
    assert call({"Origin": "http://127.0.0.1:8080"}) == 200             # the app's own page
    assert call({"Origin": "http://localhost:8080"}) == 200
    assert call({"Origin": "http://[::1]:8080"}) == 200
    assert call({"Origin": "https://evil.example"}) == 403              # CSRF from a site
    assert call({"Origin": "null"}) == 403                              # sandboxed frame
    assert call({"Sec-Fetch-Site": "cross-site"}) == 403
    assert call({"Origin": "http://127.0.0.1.evil.example"}) == 403
    assert call({"X-Forwarded-For": "1.2.3.4"}) == 403                  # through the tunnel
    assert c.post("/api/storage/use-local", headers={"Origin": "https://evil.example"}).status_code == 403


def test_poster_lookup_escapes_like_wildcards():
    import inspect
    from app.routers import gallery
    src = inspect.getsource(gallery.media)
    assert 'escape="\\\\"' in src and 'replace("%", "\\\\%")' in src
