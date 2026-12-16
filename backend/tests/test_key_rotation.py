"""Key rotation (16 Dec 2026, audit phase 7) -- docs/KEY_ROTATION.md.

  1. JWT: a session signed with the previous secret keeps working while
     JWT_SECRET_LEGACY is set, and stops when it is removed.
  2. Media URLs: same for MEDIA_SECRET_LEGACY.
  3. Vault key: the startup re-encryption also moves the authenticator-app
     secrets and the mail password, not only vault rows.

Run from backend/:  venv/Scripts/python.exe -m pytest tests -q
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import HTTPException

from app import crypto, ist, security, signing
from app.config import settings
from app.models import MailSettings, User

OLD = "old-secret-" + "x" * 40


def _user(db) -> User:
    now = ist.now()
    u = User(name="A", email="a@example.com", password_hash="x", role="user",
             status="active", token_version=0, failed_logins=0, created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    return u


def _old_token(u: User) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": str(u.id), "ver": 0, "iat": now, "exp": now + timedelta(days=1)},
                      OLD, algorithm=settings.jwt_algorithm)


def test_old_sessions_work_only_while_the_legacy_secret_is_set(db, monkeypatch):
    u = _user(db)
    tok = _old_token(u)
    monkeypatch.setattr(settings, "jwt_secret_legacy", OLD)
    assert security.get_current_user(tok, db).id == u.id
    # New tokens are signed with the live secret, never the legacy one.
    jwt.decode(security.create_token(u), settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    monkeypatch.setattr(settings, "jwt_secret_legacy", "")
    with pytest.raises(HTTPException):
        security.get_current_user(tok, db)


def test_a_forged_token_is_refused_even_during_rotation(db, monkeypatch):
    u = _user(db)
    monkeypatch.setattr(settings, "jwt_secret_legacy", OLD)
    now = datetime.now(timezone.utc)
    forged = jwt.encode({"sub": str(u.id), "ver": 0, "iat": now, "exp": now + timedelta(days=1)},
                        "y" * 48, algorithm=settings.jwt_algorithm)
    with pytest.raises(HTTPException):
        security.get_current_user(forged, db)


def test_media_urls_from_the_old_secret_last_out_their_ttl(monkeypatch):
    monkeypatch.setattr(settings, "media_secret", OLD)
    old_url = signing.sign(7, "a.jpg")
    monkeypatch.setattr(settings, "media_secret", "new-secret-" + "z" * 40)
    assert not signing.verify(7, "a.jpg", old_url)
    monkeypatch.setattr(settings, "media_secret_legacy", OLD)
    assert signing.verify(7, "a.jpg", old_url)
    assert not signing.verify(8, "a.jpg", old_url)          # still bound to its owner
    assert signing.verify(7, "a.jpg", signing.sign(7, "a.jpg"))


def test_vault_rotation_moves_2fa_secrets_and_mail_password(db, monkeypatch):
    old_key = os.urandom(32)
    u = _user(db)
    monkeypatch.setattr(crypto, "_KEY", old_key)
    u.totp_secret_enc = crypto.encrypt("JBSWY3DPEHPK3PXP")
    db.add(MailSettings(id=1, host="smtp.example.com", password_enc=crypto.encrypt("mail-pw")))
    db.commit()

    monkeypatch.setattr(crypto, "_KEY", os.urandom(32))
    monkeypatch.setattr(crypto, "_LEGACY", old_key)
    assert crypto.reencrypt_legacy_items(db) == 2
    db.expire_all()

    monkeypatch.setattr(crypto, "_LEGACY", None)              # legacy key deleted
    assert crypto.decrypt(db.query(User).get(u.id).totp_secret_enc) == "JBSWY3DPEHPK3PXP"
    assert crypto.decrypt(db.query(MailSettings).get(1).password_enc) == "mail-pw"


def test_legacy_secrets_must_be_real_ones():
    from pydantic import ValidationError
    from app.config import Settings
    with pytest.raises(ValidationError):
        Settings(jwt_secret_legacy="short")
