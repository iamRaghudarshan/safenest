"""Backups carry no readable secret (16 Dec 2026, audit phase 7).

backup.py snapshots the whole SQLite database into the user's AppData every
day and keeps fourteen. Whoever gets one of those files -- a stolen laptop, a
synced AppData folder, a support upload -- gets everything in it. These tests
put one of every kind of secret the app stores into a real database, take a
real snapshot, and search the snapshot's raw BYTES for each of them.

Run from backend/:  venv/Scripts/python.exe -m pytest tests -q
"""
from __future__ import annotations

import sqlite3

from app import backup, crypto, email_mfa, ist, mailer
from app.models import Hosting, License, MailSettings, User, VaultItem
from app.security import hash_password

PW = "Correct-Horse-Battery-77"
TOTP = "JBSWY3DPEHPK3PXPJBSWY3DP"
VAULT_PW = "vault-password-c0ffee-123"
VAULT_NOTE = "pin for the locker is 4417-9921"
MAIL_PW = "smtp-app-password-xyzzy"
TUNNEL = "eyJhIjoiZmFrZS10dW5uZWwtdG9rZW4tZm9yLXRlc3RzIn0"
LIC_TUNNEL = "eyJhIjoibGljZW5jZS10dW5uZWwtdG9rZW4tdGVzdCJ9"


def _seed(db, monkeypatch) -> str:
    now = ist.now()
    u = User(name="A", email="a@example.com", password_hash=hash_password(PW), role="user",
             status="active", token_version=0, failed_logins=0, created_at=now, updated_at=now,
             totp_secret_enc=crypto.encrypt(TOTP))
    db.add(u)
    db.commit()
    item = VaultItem(user_id=u.id, title="Bank")
    db.add(item)
    db.flush()
    item.password_enc = crypto.encrypt_vault(VAULT_PW, u.id, item.id, "password")
    item.notes_enc = crypto.encrypt_vault(VAULT_NOTE, u.id, item.id, "notes")
    db.add(MailSettings(id=1, host="smtp.example.com", password_enc=crypto.encrypt(MAIL_PW)))
    db.add(Hosting(id=1, public_url="https://a.example.com", tunnel_token=TUNNEL))
    db.add(License(key_id="L-AAAA0001", name="C", email="c@example.com", role="user",
                   issued_on=ist.today(), token="x", tunnel_token=LIC_TUNNEL,
                   created_at=now, updated_at=now))
    db.commit()

    # A live emailed sign-in code, as a real send leaves it.
    sent = []
    monkeypatch.setattr(mailer, "send", lambda db, to, s, body, html=None: (sent.append(body), (True, "sent"))[1])
    monkeypatch.setattr(mailer, "is_configured", lambda db: True)
    email_mfa._reset_for_tests()
    email_mfa.send_code(db, u, email_mfa.LOGIN)
    return sent[-1].split("code is ")[1].split()[0]


def _snapshot(tmp_path, monkeypatch) -> bytes:
    monkeypatch.setattr(backup, "safe_root", lambda: tmp_path / "backups")
    path = backup.run_backup("test")
    assert path, "the snapshot was not taken"
    return open(path, "rb").read()


def test_a_backup_holds_no_secret_in_readable_form(db, monkeypatch, tmp_path):
    code = _seed(db, monkeypatch)
    raw = _snapshot(tmp_path, monkeypatch)
    for secret in (PW, TOTP, VAULT_PW, VAULT_NOTE, MAIL_PW, TUNNEL, LIC_TUNNEL):
        assert secret.encode() not in raw, f"{secret!r} is readable in a backup"
    # The six-digit code: its digest is stored, never the code beside its key.
    assert f'"{code}"'.encode() not in raw


def test_the_app_still_reads_what_it_encrypted(db, monkeypatch):
    _seed(db, monkeypatch)
    db.expire_all()
    assert db.query(Hosting).get(1).tunnel_token == TUNNEL
    assert db.query(License).filter_by(key_id="L-AAAA0001").one().tunnel_token == LIC_TUNNEL


def test_tokens_saved_before_the_change_are_encrypted_at_startup(db):
    from sqlalchemy import text
    db.execute(text("INSERT INTO hosting (id, public_url, tunnel_token) VALUES (1, '', :t)"),
               {"t": TUNNEL})
    db.commit()
    assert db.query(Hosting).get(1).tunnel_token == TUNNEL      # plain rows still read
    assert crypto.reencrypt_legacy_items(db) == 1
    stored = db.execute(text("SELECT tunnel_token FROM hosting WHERE id = 1")).scalar()
    assert stored.startswith("enc1:") and TUNNEL not in stored
    db.expire_all()
    assert db.query(Hosting).get(1).tunnel_token == TUNNEL
    assert crypto.reencrypt_legacy_items(db) == 0                 # idempotent


def test_a_restored_backup_opens_and_reads_back(db, monkeypatch, tmp_path):
    _seed(db, monkeypatch)
    path = tmp_path / "restored.db"
    path.write_bytes(_snapshot(tmp_path, monkeypatch))
    assert backup.verify(path)
    con = sqlite3.connect(path)
    try:
        enc = con.execute("SELECT totp_secret_enc FROM users").fetchone()[0]
        tok = con.execute("SELECT tunnel_token FROM hosting").fetchone()[0]
    finally:
        con.close()
    # With the vault key (kept in .env, never in the backup) both come back.
    assert crypto.decrypt(enc) == TOTP
    assert crypto.decrypt(tok[len("enc1:"):]) == TUNNEL


def test_a_personal_copy_keeps_its_owners_2fa_readable(db, monkeypatch, tmp_path):
    """The copy gets its own vault key; the authenticator secret must move to it."""
    from app import userexport
    _seed(db, monkeypatch)
    uid = db.query(User).filter_by(email="a@example.com").one().id
    out = userexport.export_for_user(tmp_path / "copy.db", uid)
    con = sqlite3.connect(tmp_path / "copy.db")
    try:
        enc = con.execute("SELECT totp_secret_enc FROM users").fetchone()[0]
        vault = con.execute("SELECT password_enc FROM vault_items").fetchone()[0]
    finally:
        con.close()
    key = bytes.fromhex(out["vault_key"])
    assert crypto._decrypt_with(key, enc) == TOTP
    assert crypto._decrypt_with(key, vault) == VAULT_PW
    assert out["unreadable_vault_fields"] == 0
