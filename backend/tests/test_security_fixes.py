"""Regression tests for the December 2026 security review.

Each test pins one finding so it cannot quietly come back:

  * a locked account answered a CORRECT password differently from a wrong one,
    which turned the lockout into an oracle;
  * the 2FA step reset the shared failure counter on every correct password, so
    codes could be guessed without ever reaching the lockout, and a challenge
    minted before a lock kept working through it;
  * a gallery "video" kept the uploader's extension and was served inline, so
    an .html/.js upload ran as a page/script on this origin (stored XSS);
  * /api/storage/retry|use-local trusted loopback, which is what the tunnel
    connects from;
  * any household member of a licensed copy could copy every member's records
    to a folder of their choosing;
  * SQLite reused a removed member's id for the next one added, handing the new
    person the old one's records and session.

Run from backend/:  venv/Scripts/python.exe -m pytest tests -q
"""
from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from app import ist, storage, totp
from app.crypto import encrypt
from app.models import AuditLog, GalleryPhoto, User, VaultItem
from app.security import create_2fa_challenge, create_token, hash_password

PW = "correct horse battery staple"


def _client(*routers) -> TestClient:
    app = FastAPI()
    for r in routers:
        app.include_router(r)
    return TestClient(app)


def _user(db, email="owner@example.com", **kw) -> User:
    now = ist.now()
    u = User(name=kw.pop("name", "Owner"), email=email, password_hash=hash_password(PW),
             role=kw.pop("role", "user"), status="active", token_version=0,
             failed_logins=0, created_at=now, updated_at=now, **kw)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


# ------------------------------------------------------------------ lockout --

def test_locked_account_answers_the_same_whatever_the_password(db):
    from app.routers import auth
    c = _client(auth.router)
    u = _user(db)

    for _ in range(auth.MAX_ATTEMPTS):
        r = c.post("/api/auth/login", json={"email": u.email, "password": "wrong guess 123"})
        assert r.status_code == 401

    wrong = c.post("/api/auth/login", json={"email": u.email, "password": "another wrong 1"})
    right = c.post("/api/auth/login", json={"email": u.email, "password": PW})
    # The bug: wrong -> 401, right -> 423, i.e. "you found it".
    assert wrong.status_code == right.status_code == 423
    assert "token" not in right.json()

    db.expire_all()
    fresh = db.query(User).get(u.id)
    # Guesses made during the lock neither count nor extend it.
    assert (fresh.failed_logins or 0) == 0


def test_login_still_works_when_not_locked(db):
    from app.routers import auth
    c = _client(auth.router)
    u = _user(db)
    r = c.post("/api/auth/login", json={"email": u.email, "password": PW})
    assert r.status_code == 200 and r.json()["token"]


# ---------------------------------------------------------------------- 2FA --

def _two_factor_user(db):
    secret = totp.new_secret()
    u = _user(db, two_factor_enabled=1, totp_secret_enc=encrypt(secret),
              recovery_codes="[]")
    return u, secret


def test_correct_password_does_not_reset_the_shared_failure_counter(db):
    from app.routers import auth
    c = _client(auth.router)
    u, _ = _two_factor_user(db)
    u.failed_logins = 3
    db.commit()

    r = c.post("/api/auth/login", json={"email": u.email, "password": PW})
    assert r.status_code == 200 and r.json()["two_factor"] is True

    db.expire_all()
    assert db.query(User).get(u.id).failed_logins == 3


def test_wrong_codes_across_challenges_reach_the_lockout(db):
    from app.routers import auth
    c = _client(auth.router)
    u, _ = _two_factor_user(db)

    for _ in range(auth.MAX_ATTEMPTS):
        ch = c.post("/api/auth/login", json={"email": u.email, "password": PW}).json()["challenge"]
        c.post("/api/auth/login/2fa", json={"challenge": ch, "code": "000000"})
    db.expire_all()
    fresh = db.query(User).get(u.id)
    assert fresh.locked_until and fresh.locked_until > ist.now()


def test_a_challenge_minted_before_the_lock_is_refused_during_it(db, monkeypatch):
    from app.routers import auth
    c = _client(auth.router)
    u, secret = _two_factor_user(db)
    challenge = create_2fa_challenge(u)
    u.locked_until = ist.now() + timedelta(minutes=10)
    db.commit()

    # Even the right code is refused while the account is locked.
    monkeypatch.setattr(auth.totp, "verify", lambda s, code: True)
    r = c.post("/api/auth/login/2fa", json={"challenge": challenge, "code": "123456"})
    assert r.status_code == 423
    assert "token" not in r.json()


# ------------------------------------------------------- gallery stored XSS --

def test_video_extension_is_never_the_uploaders():
    from app.routers.gallery import _video_ext
    assert _video_ext("clip.html") == ".mp4"
    assert _video_ext("clip.js") == ".mp4"
    assert _video_ext("clip.svg") == ".mp4"
    assert _video_ext("clip") == ".mp4"
    assert _video_ext("IMG_0001.MOV") == ".mov"
    assert _video_ext("holiday.webm") == ".webm"


def _stored(db, uid: int, name: str, body: bytes, kind: str = "video") -> None:
    path = storage.media_path(storage.GALLERY, uid, storage.ORIGINAL, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Path(path).write_bytes(body)
    db.add(GalleryPhoto(user_id=uid, filename=name, kind=kind, is_trashed=0,
                        created_at=ist.now(), updated_at=ist.now()))
    db.commit()


@pytest.mark.parametrize("name", ["aaaa.html", "bbbb.js", "cccc.svg", "dddd.xhtml"])
def test_media_never_serves_a_document_inline(db, name):
    from app.routers import gallery
    c = _client(gallery.router)
    u = _user(db)
    _stored(db, u.id, name, b"\x00\x00\x00\x18ftypisom<script>alert(1)</script>")

    r = c.get(gallery.media_url(u.id, storage.ORIGINAL, name))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/octet-stream")
    assert r.headers["content-disposition"].startswith("attachment")


def test_media_still_serves_photos_and_videos_inline(db):
    from app.routers import gallery
    c = _client(gallery.router)
    u = _user(db)
    _stored(db, u.id, "eeee.jpg", b"\xff\xd8\xff\xe0 not really a jpeg", kind="photo")
    _stored(db, u.id, "ffff.mp4", b"\x00\x00\x00\x18ftypisom....")

    jpg = c.get(gallery.media_url(u.id, storage.ORIGINAL, "eeee.jpg"))
    mp4 = c.get(gallery.media_url(u.id, storage.ORIGINAL, "ffff.mp4"))
    assert jpg.headers["content-type"] == "image/jpeg"
    assert mp4.headers["content-type"] == "video/mp4"
    assert "attachment" not in jpg.headers.get("content-disposition", "")


# ------------------------------------------------- storage: "at the machine" --

def _req(host: str, headers: dict | None = None) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "client": (host, 50000), "headers": raw,
                    "method": "POST", "path": "/api/storage/retry"})


def test_tunnel_traffic_is_not_at_the_machine():
    from app.routers.storage import _at_the_machine
    _at_the_machine(_req("127.0.0.1"))                       # really local: fine
    for h in ("CF-Connecting-IP", "X-Forwarded-For", "X-Real-IP", "Forwarded"):
        with pytest.raises(HTTPException) as e:
            _at_the_machine(_req("127.0.0.1", {h: "203.0.113.9"}))
        assert e.value.status_code == 403
    with pytest.raises(HTTPException):
        _at_the_machine(_req("192.168.1.20"))


# --------------------------------------------- moving the household's records --

def test_only_the_licence_holder_may_move_the_records(db, monkeypatch, tmp_path):
    from app.config import settings
    from app.routers import household, system

    owner = _user(db, email="owner@example.com")
    child = _user(db, email="child@example.com", name="Child")
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("APP_DATA_DIR", str(data))
    monkeypatch.setenv("APP_DATA_POINTER", str(tmp_path / "pointer.txt"))
    monkeypatch.setattr(settings, "licensed_mode", True)
    monkeypatch.setattr(household, "_licence", lambda: {"email": owner.email})

    c = _client(system.router)
    as_child = {"Authorization": f"Bearer {create_token(child)}"}
    as_owner = {"Authorization": f"Bearer {create_token(owner)}"}

    assert c.get("/api/system/records-location", headers=as_child).json()["can_change"] is False
    assert c.get("/api/system/records-location", headers=as_owner).json()["can_change"] is True

    target = tmp_path / "elsewhere"
    r = c.post("/api/system/records-location", json={"path": str(target)}, headers=as_child)
    assert r.status_code == 403
    r = c.post("/api/system/records-location/check", json={"path": str(target)},
               headers=as_child)
    assert r.status_code == 403
    assert not (tmp_path / "pointer.txt").exists()


# ------------------------------------------------- SQLite id reuse on re-add --

def test_a_removed_members_id_is_never_handed_out_again(db, monkeypatch):
    from app.accounts import fresh_user_id
    from app.config import settings
    from app.routers import household

    owner = _user(db, email="owner@example.com")
    gone = _user(db, email="gone@example.com", name="Gone")
    gone_id = gone.id
    db.add(VaultItem(user_id=gone_id, title="their bank", created_at=ist.now(),
                     updated_at=ist.now()))
    db.commit()
    old_session = create_token(gone)

    monkeypatch.setattr(settings, "licensed_mode", True)
    monkeypatch.setattr(household, "_licence",
                        lambda: {"email": owner.email, "seats": 5})
    c = _client(household.router)
    as_owner = {"Authorization": f"Bearer {create_token(owner)}"}

    assert c.delete(f"/api/household/{gone_id}", headers=as_owner).status_code == 200
    # What SQLite would have picked on its own:
    assert fresh_user_id(db) > gone_id

    r = c.post("/api/household", headers=as_owner,
               json={"name": "New", "email": "new@example.com",
                     "password": "a different long passphrase"})
    assert r.status_code == 200, r.text
    new_id = r.json()["id"]
    assert new_id != gone_id

    # The removed member's year-long token must not open the new account.
    from app.routers import auth
    me = _client(auth.router).get("/api/auth/me",
                                  headers={"Authorization": f"Bearer {old_session}"})
    assert me.status_code == 401


# ------------------------------------------------------ documents: replace --

def _doc(db, uid: int):
    from app.models import Document
    name = "orig0000.pdf"
    path = storage.media_path(storage.DOCUMENTS, uid, storage.ORIGINAL, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Path(path).write_bytes(b"%PDF-1.4 original")
    d = Document(user_id=uid, title="Passport", category="other", filename=name,
                 orig_name="passport.pdf", mime="application/pdf", ext="pdf",
                 size_bytes=17, has_thumb=0, is_favorite=0, is_trashed=0,
                 created_at=ist.now(), updated_at=ist.now())
    db.add(d)
    db.commit()
    db.refresh(d)
    return d


def test_replace_applies_the_same_checks_as_upload(db):
    from app.routers import documents
    c = _client(documents.router)
    u = _user(db, role="admin")
    d = _doc(db, u.id)
    auth = {"Authorization": f"Bearer {create_token(u)}"}

    # A script is refused, as it is on the way in.
    r = c.post(f"/api/documents/{d.id}/replace", headers=auth,
               files={"file": ("evil.js", b"alert(1)", "text/javascript")})
    assert r.status_code == 415
    # A "PDF" that is not one is refused, as it is on the way in.
    r = c.post(f"/api/documents/{d.id}/replace", headers=auth,
               files={"file": ("fake.pdf", b"<html>hi</html>", "application/pdf")})
    assert r.status_code == 415

    # A real replacement works, and its type comes from the allow-list, not
    # from the Content-Type the client claimed.
    r = c.post(f"/api/documents/{d.id}/replace", headers=auth,
               files={"file": ("new.pdf", b"%PDF-1.7 new", "text/html")})
    assert r.status_code == 200, r.text
    db.expire_all()
    from app.models import Document
    assert db.query(Document).get(d.id).mime == "application/pdf"

    # The old version downloads as an attachment with an allow-listed type.
    v = c.get(f"/api/documents/{d.id}/versions/1/file", headers=auth)
    assert v.status_code == 200
    assert v.headers["content-type"].startswith("application/pdf")
    assert v.headers["content-disposition"].startswith("attachment")


# --------------------------------------------- public download / update id --

def test_unknown_and_withdrawn_licences_answer_alike(db):
    from app.models import License
    from app.routers import releases
    c = _client(releases.public)
    db.add(License(key_id="WITHDRAWN0000001", revoked_at=ist.now()))
    db.commit()
    a = c.get("/api/licence/update/NOSUCHKEY0000000")
    b = c.get("/api/licence/update/WITHDRAWN0000001")
    assert a.status_code == b.status_code == 200
    assert a.json() == b.json() == {"available": False}
    assert (c.get("/api/licence/download/NOSUCHKEY0000000").status_code
            == c.get("/api/licence/download/WITHDRAWN0000001").status_code == 404)


def test_public_download_refuses_unknown_platforms(db):
    from app.routers import storefront
    c = _client(storefront.public)
    r = c.get("/api/public/download", params={"platform": "../../etc/passwd"})
    assert r.status_code == 404
    assert "platform" in r.json()["detail"]


# ------------------------------------------------------------ app-wide bits --

def test_api_schema_is_not_public():
    from app.main import app
    c = TestClient(app)
    for path in ("/docs", "/redoc", "/openapi.json"):
        r = c.get(path)
        assert r.status_code != 200 or "openapi" not in r.text[:200], path
    assert c.get("/openapi.json").status_code == 404


def test_cors_never_allows_credentials():
    from app.main import app
    c = TestClient(app)
    r = c.options("/api/health", headers={"Origin": "http://localhost:5173",
                                          "Access-Control-Request-Method": "GET"})
    assert r.headers.get("access-control-allow-credentials") != "true"


def test_fresh_user_id_counts_the_audit_trail(db):
    from app.accounts import fresh_user_id
    _user(db)
    db.add(AuditLog(user_id=1, action="household_add", entity="user", entity_id=41,
                    created_at=ist.now()))
    db.commit()
    assert fresh_user_id(db) == 42
