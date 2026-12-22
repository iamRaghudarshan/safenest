"""Connect my phone: the QR code a phone scans to sign in.

Pins the promises the screen makes beside the code: it works once, it expires,
it dies with a password change, and the computer learns the moment it is used
(and nobody else's computer does).

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_pairing.py -q
"""
from __future__ import annotations

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import ist, shared_state
from app.models import User
from app.routers import auth
from app.security import create_token, hash_password


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(auth.router)
    return TestClient(app)


def _user(db, email="owner@example.com") -> User:
    now = ist.now()
    u = User(name="Owner", email=email, password_hash=hash_password("pw-pw-pw-pw"),
             role="user", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _auth(u: User) -> dict:
    return {"Authorization": f"Bearer {create_token(u)}"}


def test_code_signs_the_phone_in_once(db):
    u = _user(db)
    c = _client()
    made = c.post("/api/auth/pair", headers=_auth(u)).json()
    assert made["expires_in"] == auth.PAIR_SECONDS == 120
    assert len(made["code"]) >= 32 and made["id"]

    got = c.post("/api/auth/pair/redeem", json={"code": made["code"], "device": "Pixel 7"})
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["token"] and body["user"]["email"] == u.email
    me = c.get("/api/auth/me", headers={"Authorization": f"Bearer {body['token']}"})
    assert me.status_code == 200

    again = c.post("/api/auth/pair/redeem", json={"code": made["code"]})
    assert again.status_code == 401
    assert "expired" in again.json()["detail"]


def test_computer_sees_connected_only_for_its_own_code(db):
    u = _user(db)
    other = _user(db, "someone@example.com")
    c = _client()
    made = c.post("/api/auth/pair", headers=_auth(u)).json()

    waiting = c.post("/api/auth/pair/status", json={"id": made["id"]}, headers=_auth(u))
    assert waiting.json() == {"state": "waiting"}

    c.post("/api/auth/pair/redeem", json={"code": made["code"], "device": "iPhone"})
    done = c.post("/api/auth/pair/status", json={"id": made["id"]}, headers=_auth(u)).json()
    assert done["state"] == "connected" and done["device"] == "iPhone"

    # Another account holding the id learns nothing.
    peek = c.post("/api/auth/pair/status", json={"id": made["id"]}, headers=_auth(other))
    assert peek.json() == {"state": "waiting"}


def test_status_needs_a_session():
    assert _client().post("/api/auth/pair/status", json={"id": "x"}).status_code == 401
    assert _client().post("/api/auth/pair").status_code == 401


def test_password_change_kills_an_outstanding_code(db):
    u = _user(db)
    c = _client()
    made = c.post("/api/auth/pair", headers=_auth(u)).json()
    u.token_version = 1
    db.commit()
    assert c.post("/api/auth/pair/redeem", json={"code": made["code"]}).status_code == 401


def test_disabled_account_cannot_pair(db):
    u = _user(db)
    c = _client()
    made = c.post("/api/auth/pair", headers=_auth(u)).json()
    u.status = "disabled"
    db.commit()
    assert c.post("/api/auth/pair/redeem", json={"code": made["code"]}).status_code == 401


def test_wrong_or_missing_code_is_refused(db):
    c = _client()
    assert c.post("/api/auth/pair/redeem", json={"code": "nope"}).status_code == 401
    assert c.post("/api/auth/pair/redeem", json={}).status_code == 401


def test_expired_code_is_refused(db, monkeypatch):
    u = _user(db)
    c = _client()
    made = c.post("/api/auth/pair", headers=_auth(u)).json()
    shared_state.delete(auth._pair_key(made["code"]))      # what the TTL does
    assert c.post("/api/auth/pair/redeem", json={"code": made["code"]}).status_code == 401


def test_only_the_hash_of_the_code_is_stored(db):
    u = _user(db)
    made = _client().post("/api/auth/pair", headers=_auth(u)).json()
    from app.models import SecurityState
    keys = [r.key for r in db.query(SecurityState).all()]
    assert auth._pair_key(made["code"]) in keys
    assert not any(made["code"] in k for k in keys)


def test_device_label_is_cut_to_something_safe():
    assert auth._device_label("Pixel\x00 7\n\tPro") == "Pixel 7 Pro"
    assert len(auth._device_label("x" * 500)) == 60
    assert auth._device_label(None) == ""


def _refusals(db) -> list[tuple]:
    from app.models import AuditLog
    db.expire_all()
    rows = (db.query(AuditLog).filter(AuditLog.action == "login_pair_refused")
            .order_by(AuditLog.id).all())
    return [(r.user_id, json.loads(r.meta or "{}").get("reason", "")) for r in rows]


def test_a_refused_code_is_recorded_with_its_reason(db):
    # The phone hears "expired" whatever went wrong. The activity log says which,
    # so the next "every code says expired" needs no digging in the database.
    u = _user(db)
    c = _client()
    assert c.post("/api/auth/pair/redeem", json={"code": "nope"}).status_code == 401
    made = c.post("/api/auth/pair", headers=_auth(u)).json()
    u.token_version = 1
    db.commit()
    assert c.post("/api/auth/pair/redeem", json={"code": made["code"]}).status_code == 401
    (nobody, why_unknown), (owner, why_signed_out) = _refusals(db)
    assert nobody is None and "no live code" in why_unknown
    assert owner == u.id and "signed out everywhere" in why_signed_out


def test_a_code_that_works_is_not_recorded_as_refused(db):
    u = _user(db)
    c = _client()
    made = c.post("/api/auth/pair", headers=_auth(u)).json()
    assert c.post("/api/auth/pair/redeem", json={"code": made["code"]}).status_code == 200
    assert _refusals(db) == []
