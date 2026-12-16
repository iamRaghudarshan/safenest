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
    _user(db, "real@example.com")
    c = _client(auth_router.router)
    real = _codes(c, "real@example.com", auth_router.MAX_ATTEMPTS + 2)
    ghost = _codes(c, "nobody@example.com", auth_router.MAX_ATTEMPTS + 2)
    assert real == ghost
    assert real[: auth_router.MAX_ATTEMPTS] == [401] * auth_router.MAX_ATTEMPTS
    assert real[-1] == 423


def test_unknown_email_lock_survives_a_restart(db):
    """Lockouts for unknown emails are rows, like real accounts' counters."""
    from app import shared_state
    for _ in range(auth_router.MAX_ATTEMPTS):
        auth_router._phantom_failure("ghost@example.com")
    shared_state._mem.clear()                     # what a restart loses
    assert auth_router._phantom_failure("ghost@example.com") > 0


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


# ---------------------------------------------------------------- 4. licence bind


def _keys():
    import secrets as _s
    from cryptography.hazmat.primitives import serialization
    from app import licensing
    priv = _s.token_hex(32)
    pub = licensing._private_key(priv).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    return priv, pub


def test_bind_needs_the_signed_licence_when_one_is_sent(db, monkeypatch):
    from app import licensing
    from app.config import settings
    from app.models import License
    from app.routers import licences
    priv, pub = _keys()
    monkeypatch.setattr(settings, "license_signing_key_hex", priv)
    monkeypatch.setattr(settings, "license_public_key_hex", pub)
    now = ist.now()
    for kid in ("L-AAAA0001", "L-AAAA0002"):
        db.add(License(key_id=kid, name="C", email=f"{kid}@example.com", role="user",
                       issued_on=ist.today(), token="x", created_at=now, updated_at=now))
    db.commit()
    good, _ = licensing.issue(priv, key_id="L-AAAA0001", name="C", email="c@example.com",
                              days=30, role="user", issuer="https://x", note="", seats=1)
    other, _ = licensing.issue(priv, key_id="L-AAAA0002", name="C", email="c@example.com",
                               days=30, role="user", issuer="https://x", note="", seats=1)
    c = _client(licences.public)

    def bind(**body):
        from app import ratelimit
        ratelimit._buckets.clear()
        return c.post("/api/licence/bind", json=body).status_code

    # A licence for a DIFFERENT id, a forged one and garbage are all refused.
    assert bind(key_id="L-AAAA0001", machine_id="m1", licence=other) == 403
    assert bind(key_id="L-AAAA0001", machine_id="m1", licence=good[:-4] + "AAAA") == 403
    assert bind(key_id="L-AAAA0001", machine_id="m1", licence="nonsense") == 403
    # The real one binds; the same machine again is fine; another is refused.
    assert bind(key_id="L-AAAA0001", machine_id="m1", licence=good) == 200
    assert bind(key_id="L-AAAA0001", machine_id="m1", licence=good) == 200
    assert bind(key_id="L-AAAA0001", machine_id="m2", licence=good) == 409
    # An unknown id answers exactly like a refused proof.
    assert bind(key_id="L-FFFFFFFF", machine_id="m1") == 403


# ---------------------------------------------------------------- 5. error log


def test_client_error_cannot_forge_log_lines(tmp_path, monkeypatch):
    from app import errorlog
    log = tmp_path / "errors.log"
    monkeypatch.setattr(errorlog, "LOG", str(log))
    errorlog._recent.clear()
    c = _client(errorlog.router)
    c.post("/api/system/client-error", json=[{
        "where": "x\n2026-12-16 10:00:00  SERVER ref=deadbeef GET /api/admin",
        "message": "boom\r\nFAKE LINE", "stack": "a\nb\x1b[31m"}])
    lines = log.read_text(encoding="utf-8").splitlines()
    assert not any(l.startswith("2026-12-16 10:00:00  SERVER") for l in lines)
    assert not any(l.startswith("FAKE LINE") for l in lines)
    assert "\x1b" not in log.read_text(encoding="utf-8")
    assert lines[1].startswith("    a") and lines[2].startswith("    b")


def test_client_error_table_stays_bounded():
    from app import errorlog
    errorlog._recent.clear()
    for i in range(2500):
        errorlog._allowed(f"10.0.{i // 250}.{i % 250}")
    assert len(errorlog._recent) <= 2001
