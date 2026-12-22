"""Second security round (December 2026) — one test per decision so none regresses.

  1. hosting.can_manage is the household rule: owner / admin only.
  2. Removing a member (or an admin delete) purges every per-user table and
     their files; the owner and the last admin can never be deleted; and the
     OWNED_MODELS list cannot fall behind models.py again.
  3. A TOTP code is accepted once.
  4. Sessions last 30 days, can be refreshed, and 2FA changes retire others.
  5. Uploaded Office XML is parsed with no DTD / entities.
  6. Update archives cannot write or link outside their folder.
  7. Vault ciphertext is bound to its row (v2) and v1 still reads.
  8. Tunnelled plain-http requests are redirected to https; LAN ones are not.

Run from backend/:  venv/Scripts/python.exe -m pytest tests -q
"""
from __future__ import annotations

import base64
import io
import json
import os
import tarfile
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import crypto, ist, storage, totp
from app.config import settings
from app.models import User, VaultItem
from app.security import create_token, hash_password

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


def _bearer(u) -> dict:
    return {"Authorization": f"Bearer {create_token(u)}"}


@pytest.fixture(autouse=True)
def _clear_totp_memory():
    from app.routers import auth
    auth._TOTP_STEPS.clear()
    yield
    auth._TOTP_STEPS.clear()


@pytest.fixture
def licensed(monkeypatch):
    """A licensed copy whose licence names owner@example.com."""
    from app.routers import household
    monkeypatch.setattr(settings, "licensed_mode", True)
    monkeypatch.setattr(household, "_licence",
                        lambda: {"email": "owner@example.com", "seats": 5})


# ------------------------------------------------------- 1. hosting.can_manage

def test_household_member_cannot_touch_hosting(db, licensed):
    from app.routers import hosting
    owner = _user(db, email="owner@example.com")
    child = _user(db, email="child@example.com", name="Child")
    c = _client(hosting.router)

    assert c.get("/api/hosting", headers=_bearer(child)).json()["can_manage"] is False
    assert c.get("/api/hosting", headers=_bearer(owner)).json()["can_manage"] is True
    for method, path, body in (("put", "/api/hosting/tunnel", {"token": "x" * 40}),
                               ("post", "/api/hosting/config", {}),
                               ("get", "/api/hosting/local-network", None),
                               ("post", "/api/hosting/local-network", None),
                               ("delete", "/api/hosting/local-network", None),
                               ("post", "/api/hosting/always-on", None)):
        kw = {"headers": _bearer(child)}
        if body is not None:
            kw["json"] = body
        r = getattr(c, method)(path, **kw)
        assert r.status_code == 403, (method, path, r.status_code)


def test_admin_still_manages_hosting(db):
    from app.routers import hosting
    admin = _user(db, email="admin@example.com", role="admin")
    plain = _user(db, email="plain@example.com")
    assert hosting.can_manage(admin, db) is True
    assert hosting.can_manage(plain, db) is False      # unlicensed: admin only


# ------------------------------------------------------------- 2. data purge

def test_every_model_with_a_user_id_is_accounted_for():
    """Fails the day somebody adds a per-user table and forgets the purge."""
    from app import accounts
    from app.database import Base
    owned = {m.__tablename__ for _, m in accounts.OWNED_MODELS}
    missing = []
    for table in Base.metadata.sorted_tables:
        if "user_id" not in table.c:
            continue
        if table.name not in owned and table.name not in accounts.NOT_OWNED:
            missing.append(table.name)
    assert not missing, f"add these to accounts.OWNED_MODELS (or NOT_OWNED): {missing}"
    assert not owned & set(accounts.NOT_OWNED), "a table is in both lists"


def _dummy(col):
    """A value a NOT NULL column will accept."""
    from sqlalchemy import Date, DateTime, Float, Integer, Numeric, String, Text
    t = col.type
    py = getattr(t, "impl", t)
    if isinstance(py, (Integer,)):
        return 0
    if isinstance(py, (Float, Numeric)):
        return 0
    if isinstance(py, DateTime):
        return ist.now()
    if isinstance(py, Date):
        return ist.now().date()
    if isinstance(py, (String, Text)):
        return "x"
    try:
        if t.python_type is datetime:
            return ist.now()
    except Exception:
        pass
    return "x"


def _seed_every_owned_table(db, uid: int) -> None:
    from app import accounts
    for _label, model in accounts.OWNED_MODELS:
        kw = {"user_id": uid}
        for col in model.__table__.columns:
            if col.name in kw or col.primary_key and col.name != "user_id":
                continue
            if not col.nullable and col.default is None and col.server_default is None:
                kw[col.name] = _dummy(col)
                # A unique column (user_sessions.sid) needs a value per user, or
                # seeding the second account collides with the first.
                if col.unique and isinstance(kw[col.name], str):
                    kw[col.name] = f"{kw[col.name]}-{uid}"
        db.add(model(**kw))
        db.commit()


def test_removing_a_member_purges_every_table_and_their_files(db, licensed):
    from app import accounts
    from app.routers import household
    owner = _user(db, email="owner@example.com")
    gone = _user(db, email="gone@example.com", name="Gone")
    gid, oid = gone.id, owner.id
    _seed_every_owned_table(db, gid)
    _seed_every_owned_table(db, oid)
    for module in storage.MODULES:
        d = Path(storage.PRIVATE_ROOT) / module / str(gid) / "original"
        d.mkdir(parents=True, exist_ok=True)
        (d / "secret.bin").write_bytes(b"theirs")
    keep = Path(storage.PRIVATE_ROOT) / storage.GALLERY / str(oid) / "original"
    keep.mkdir(parents=True, exist_ok=True)
    (keep / "mine.bin").write_bytes(b"owner's")

    r = _client(household.router).delete(f"/api/household/{gid}",
                                         headers=_bearer(owner))
    assert r.status_code == 200, r.text

    db.expire_all()
    for label, model in accounts.OWNED_MODELS:
        assert db.query(model).filter(model.user_id == gid).count() == 0, label
        # ...and nobody else's rows went with them.
        assert db.query(model).filter(model.user_id == oid).count() >= 1, label
    for module in storage.MODULES:
        assert not (Path(storage.PRIVATE_ROOT) / module / str(gid)).exists()
    assert (keep / "mine.bin").exists()
    assert db.query(User).get(gid) is None


def test_the_owner_can_never_be_removed(db, licensed, monkeypatch):
    from app import accounts
    from app.routers import household
    owner = _user(db, email="owner@example.com")
    admin = _user(db, email="admin@example.com", role="admin", name="Admin")
    _user(db, email="other@example.com", role="admin", name="Other")
    # An administrator (who passes _manager) still cannot remove the owner.
    r = _client(household.router).delete(f"/api/household/{owner.id}",
                                         headers=_bearer(admin))
    assert r.status_code == 409
    # And the guard lives in purge itself, so no other path can skip it.
    with pytest.raises(Exception) as e:
        accounts.purge(db, owner.id)
    assert getattr(e.value, "status_code", None) == 409
    db.expire_all()
    assert db.query(User).get(owner.id) is not None


def test_the_last_admin_can_never_be_deleted(db):
    from app import accounts
    first = _user(db, email="first@example.com")            # the owner (earliest)
    admin = _user(db, email="admin@example.com", role="admin", name="Admin")
    assert accounts.protected_reason(db, admin) == "Cannot delete the last admin."
    assert accounts.protected_reason(db, first) is not None
    with pytest.raises(Exception) as e:
        accounts.purge(db, admin.id)
    assert getattr(e.value, "status_code", None) == 409


def test_admin_delete_purges_too(db):
    from app.routers import admin as admin_router
    me = _user(db, email="me@example.com", role="admin")
    victim = _user(db, email="v@example.com", name="Victim")
    vid = victim.id
    _seed_every_owned_table(db, vid)
    r = _client(admin_router.router).delete(f"/api/admin/users/{vid}",
                                            headers=_bearer(me))
    assert r.status_code == 200, r.text
    from app import accounts
    db.expire_all()
    for label, model in accounts.OWNED_MODELS:
        assert db.query(model).filter(model.user_id == vid).count() == 0, label


def test_security_migration_is_idempotent():
    from app import accounts
    from app.database import engine
    # Columns already exist (create_all), so nothing is added — twice.
    assert accounts.ensure_security_columns(engine) == []
    assert accounts.ensure_security_columns(engine) == []


# ------------------------------------------------------------ 3. TOTP reuse

def _two_factor_user(db, email="owner@example.com"):
    secret = totp.new_secret()
    u = _user(db, email=email, two_factor_enabled=1,
              totp_secret_enc=crypto.encrypt(secret), recovery_codes="[]")
    return u, secret


def _now_code(secret: str) -> str:
    return totp._code_at(secret, int(time.time() // totp.STEP))


def test_a_totp_code_signs_in_only_once(db):
    from app.routers import auth
    c = _client(auth.router)
    u, secret = _two_factor_user(db)
    code = _now_code(secret)

    ch = c.post("/api/auth/login", json={"email": u.email, "password": PW}).json()["challenge"]
    ok = c.post("/api/auth/login/2fa", json={"challenge": ch, "code": code})
    assert ok.status_code == 200 and ok.json()["token"]

    ch2 = c.post("/api/auth/login", json={"email": u.email, "password": PW}).json()["challenge"]
    again = c.post("/api/auth/login/2fa", json={"challenge": ch2, "code": code})
    assert again.status_code == 401
    assert "token" not in again.json()


def test_reuse_is_refused_even_after_a_restart(db):
    """The durable record is the database column, not process memory."""
    from app.routers import auth
    c = _client(auth.router)
    u, secret = _two_factor_user(db)
    code = _now_code(secret)
    ch = c.post("/api/auth/login", json={"email": u.email, "password": PW}).json()["challenge"]
    assert c.post("/api/auth/login/2fa", json={"challenge": ch, "code": code}).status_code == 200
    db.expire_all()
    assert db.query(User.totp_last_step).filter(User.id == u.id).scalar() is not None

    auth._TOTP_STEPS.clear()            # "restart"
    ch2 = c.post("/api/auth/login", json={"email": u.email, "password": PW}).json()["challenge"]
    assert c.post("/api/auth/login/2fa",
                  json={"challenge": ch2, "code": code}).status_code == 401


def test_an_older_step_is_refused_once_a_newer_one_was_used():
    secret = totp.new_secret()
    now = time.time()
    step = int(now // totp.STEP)
    prev = totp._code_at(secret, step - 1)
    assert totp.matching_step(secret, prev, at=now) == step - 1
    assert totp.matching_step(secret, prev, at=now, after=step) is None
    # The window stays one step either side.
    assert totp.WINDOW == 1
    assert totp.matching_step(secret, totp._code_at(secret, step - 2), at=now) is None


def test_the_enable_code_cannot_be_replayed_into_a_sign_in(db):
    from app.routers import auth
    c = _client(auth.router)
    u = _user(db)
    secret = c.post("/api/auth/2fa/setup", headers=_bearer(u)).json()["secret"]
    code = _now_code(secret)
    r = c.post("/api/auth/2fa/enable", json={"code": code, "password": PW}, headers=_bearer(u))
    assert r.status_code == 200, r.text
    ch = c.post("/api/auth/login", json={"email": u.email, "password": PW}).json()["challenge"]
    assert c.post("/api/auth/login/2fa",
                  json={"challenge": ch, "code": code}).status_code == 401


# ---------------------------------------------------------------- 4. sessions

def _claims(token: str) -> dict:
    return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])


def test_session_lifetime_is_at_most_30_days(db, monkeypatch):
    from app import security
    monkeypatch.setattr(settings, "jwt_expire_minutes", 60 * 24 * 365)
    u = _user(db)
    claims = _claims(create_token(u))
    assert claims["exp"] - claims["iat"] <= 30 * 24 * 3600
    assert security.MAX_SESSION_MINUTES == 30 * 24 * 60


def _forged(u, **claims) -> str:
    payload = {"sub": str(u.id), "role": u.role, "ver": int(u.token_version or 0), **claims}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def test_a_long_lived_token_older_than_30_days_is_refused(db):
    from app.routers import auth
    u = _user(db)
    now = datetime.now(timezone.utc)
    old = _forged(u, iat=now - timedelta(days=31), exp=now + timedelta(days=300))
    r = _client(auth.router).get("/api/auth/me", headers={"Authorization": f"Bearer {old}"})
    assert r.status_code == 401


def test_pre_change_tokens_work_until_the_cutoff_then_stop(db, monkeypatch):
    from app import security
    from app.routers import auth
    u = _user(db)
    legacy = _forged(u, exp=datetime.now(timezone.utc) + timedelta(days=300))  # no iat
    c = _client(auth.router)
    h = {"Authorization": f"Bearer {legacy}"}
    monkeypatch.setattr(security, "LEGACY_TOKEN_CUTOFF",
                        datetime.now(timezone.utc) + timedelta(days=1))
    assert c.get("/api/auth/me", headers=h).status_code == 200
    monkeypatch.setattr(security, "LEGACY_TOKEN_CUTOFF",
                        datetime.now(timezone.utc) - timedelta(seconds=1))
    assert c.get("/api/auth/me", headers=h).status_code == 401


def test_refresh_hands_back_a_new_token_and_needs_a_live_one(db):
    from app.routers import auth
    u = _user(db)
    c = _client(auth.router)
    r = c.post("/api/auth/refresh", headers=_bearer(u))
    assert r.status_code == 200
    new = r.json()["token"]
    assert c.get("/api/auth/me", headers={"Authorization": f"Bearer {new}"}).status_code == 200
    assert c.post("/api/auth/refresh").status_code == 401
    expired = _forged(u, iat=datetime.now(timezone.utc) - timedelta(days=2),
                      exp=datetime.now(timezone.utc) - timedelta(days=1))
    assert c.post("/api/auth/refresh",
                  headers={"Authorization": f"Bearer {expired}"}).status_code == 401


@pytest.mark.parametrize("path,body", [
    ("/api/auth/2fa/disable", {"password": PW}),
    ("/api/auth/2fa/recovery/new", {"password": PW, "adopt_token": True}),
])
def test_two_factor_changes_retire_other_sessions(db, path, body):
    from app.routers import auth
    u, _ = _two_factor_user(db)
    other_device = create_token(u)
    c = _client(auth.router)
    r = c.post(path, json=body, headers={"Authorization": f"Bearer {other_device}"})
    assert r.status_code == 200, r.text
    fresh = r.json()["token"]
    assert c.get("/api/auth/me",
                 headers={"Authorization": f"Bearer {other_device}"}).status_code == 401
    assert c.get("/api/auth/me",
                 headers={"Authorization": f"Bearer {fresh}"}).status_code == 200


def test_enabling_two_factor_retires_other_sessions(db):
    from app.routers import auth
    u = _user(db)
    c = _client(auth.router)
    other = create_token(u)
    secret = c.post("/api/auth/2fa/setup", headers=_bearer(u)).json()["secret"]
    r = c.post("/api/auth/2fa/enable", json={"code": _now_code(secret), "password": PW, "adopt_token": True},
               headers=_bearer(u))
    assert r.status_code == 200
    assert r.json()["recovery_codes"] and r.json()["token"]
    assert c.get("/api/auth/me", headers={"Authorization": f"Bearer {other}"}).status_code == 401
    assert c.get("/api/auth/me", headers={"Authorization": f"Bearer {r.json()['token']}"}
                 ).status_code == 200


def test_a_client_that_cannot_adopt_a_token_is_not_signed_out_mid_codes(db):
    """Today's web screen re-reads its status with the old token right after
    the codes appear; retiring it would wipe the codes off the screen."""
    from app.routers import auth
    u, _ = _two_factor_user(db)
    c = _client(auth.router)
    h = _bearer(u)
    r = c.post("/api/auth/2fa/recovery/new", json={"password": PW}, headers=h)
    assert r.status_code == 200 and "token" not in r.json()
    assert c.get("/api/auth/2fa", headers=h).status_code == 200


def test_password_change_still_retires_sessions(db):
    from app.routers import auth
    u = _user(db)
    c = _client(auth.router)
    other = create_token(u)
    r = c.post("/api/auth/change-password", headers=_bearer(u),
               json={"current_password": PW, "new_password": "a brand new passphrase"})
    assert r.status_code == 200
    assert c.get("/api/auth/me", headers={"Authorization": f"Bearer {other}"}).status_code == 401


# ------------------------------------------------------------ 5. XML parsing

_BOMB = (b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
         b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>'
         b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
         b'<w:body><w:p><w:r><w:t>&lol2;</w:t></w:r></w:p></w:body></w:document>')
_XXE = (b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///c:/windows/win.ini">]>'
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b'<w:body><w:p><w:r><w:t>&x;</w:t></w:r></w:p></w:body></w:document>')
_GOOD = (b'<?xml version="1.0"?>'
         b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
         b'<w:body><w:p><w:r><w:t>Dear Priya</w:t></w:r></w:p></w:body></w:document>')


def _docx(tmp_path, xml: bytes) -> str:
    p = tmp_path / "f.docx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", xml)
    return str(p)


@pytest.mark.parametrize("use_defused", [True, False])
@pytest.mark.parametrize("xml", [_BOMB, _XXE, _BOMB.decode().replace(
    'version="1.0"', 'version="1.0" encoding="utf-16"').encode("utf-16")])
def test_office_preview_refuses_dtds(tmp_path, monkeypatch, xml, use_defused):
    from app import officedoc
    if not use_defused:
        monkeypatch.setattr(officedoc, "_DefusedET", None)
    with pytest.raises(officedoc.OfficeError):
        officedoc.read(_docx(tmp_path, xml), "docx")


@pytest.mark.parametrize("use_defused", [True, False])
def test_office_preview_still_reads_real_files(tmp_path, monkeypatch, use_defused):
    from app import officedoc
    if not use_defused:
        monkeypatch.setattr(officedoc, "_DefusedET", None)
    out = officedoc.read(_docx(tmp_path, _GOOD), "docx")
    assert out["paragraphs"] == ["Dear Priya"]


def test_theme_parser_refuses_a_utf16_doctype():
    from app import excel_look
    evil = ('<?xml version="1.0" encoding="utf-16"?><!DOCTYPE t [<!ENTITY a "b">]>'
            '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"/>'
            ).encode("utf-16")
    assert excel_look.theme_colours(evil) == excel_look.OFFICE_2013_THEME


# --------------------------------------------------------- 6. update archives

def _tar(entries) -> bytes:
    """entries: (name, kind, linkname_or_bytes)"""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, kind, extra in entries:
            ti = tarfile.TarInfo(name)
            if kind == "file":
                ti.size = len(extra)
                tf.addfile(ti, io.BytesIO(extra))
            elif kind == "dir":
                ti.type = tarfile.DIRTYPE
                tf.addfile(ti)
            elif kind == "sym":
                ti.type = tarfile.SYMTYPE
                ti.linkname = extra
                tf.addfile(ti)
            elif kind == "hard":
                ti.type = tarfile.LNKTYPE
                ti.linkname = extra
                tf.addfile(ti)
            elif kind == "fifo":
                ti.type = tarfile.FIFOTYPE
                tf.addfile(ti)
    return buf.getvalue()


@pytest.mark.parametrize("entries", [
    [("../evil.txt", "file", b"x")],
    [("app/../../evil.txt", "file", b"x")],
    [("/etc/evil", "file", b"x")],
    [("C:/Windows/evil", "file", b"x")],
    [("app\\..\\..\\evil", "file", b"x")],
    [("app/file.txt:stream", "file", b"x")],
    [("out", "sym", "../../outside")],
    [("out", "sym", "/etc")],
    [("app/hard", "hard", "../../etc/passwd")],
    # The case a purely lexical check misses: a -> . then a/x -> ..
    [("a", "sym", "."), ("a/x", "sym", "..")],
    # A link that climbs via another link.
    [("deep", "sym", "x/y"), ("x", "dir", None), ("lnk", "sym", "deep/../../..")],
    [("dev", "fifo", None)],
])
def test_unsafe_tar_entries_are_refused(entries, tmp_path):
    from app import updates
    entries = [(n, k, e if e is not None else b"") for n, k, e in entries]
    blob = tmp_path / "u.tar.gz"
    blob.write_bytes(_tar(entries))
    with pytest.raises(updates.UpdateError):
        updates.unpack(blob, tmp_path / "out")


def test_a_mac_bundles_internal_links_are_allowed():
    from app import updates
    members = []
    for name, kind, extra in [
        ("App.app/Contents/Frameworks/Python.framework/Versions/3.13/Python", "file", b"x"),
        ("App.app/Contents/Frameworks/Python.framework/Versions/Current", "sym", "3.13"),
        ("App.app/Contents/Frameworks/Python.framework/Python", "sym",
         "Versions/Current/Python"),
    ]:
        ti = tarfile.TarInfo(name)
        if kind == "sym":
            ti.type = tarfile.SYMTYPE
            ti.linkname = extra
        members.append(ti)
    updates._check_tar_members(members)          # does not raise


def test_zip_symlinks_and_traversal_are_refused(tmp_path):
    from app import updates
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        info = zipfile.ZipInfo("App/link")
        info.external_attr = (0o120777 << 16)
        z.writestr(info, "../../outside")
    with pytest.raises(updates.UpdateError):
        updates.unpack(bad, tmp_path / "o1")

    trav = tmp_path / "trav.zip"
    with zipfile.ZipFile(trav, "w") as z:
        z.writestr("../evil.txt", "x")
    with pytest.raises(updates.UpdateError):
        updates.unpack(trav, tmp_path / "o2")


def test_a_normal_zip_still_unpacks(tmp_path):
    from app import updates
    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w") as z:
        z.writestr("App/App.exe", "MZ")
        z.writestr("App/_internal/base.dll", "x")
    root = updates.unpack(good, tmp_path / "o")
    assert (root / "App.exe").read_text() == "MZ"


# ----------------------------------------------------------------- 7. vault

def test_new_vault_items_are_bound_to_their_row(db):
    from app.routers import vault
    u = _user(db, role="admin")
    c = _client(vault.router)
    r = c.post("/api/vault", headers=_bearer(u),
               json={"title": "Bank", "password": "hunter2-but-longer"})
    assert r.status_code == 200, r.text
    item_id = r.json()["id"]
    db.expire_all()
    row = db.query(VaultItem).get(item_id)
    assert row.password_enc.startswith("v2:")

    assert c.post(f"/api/vault/{item_id}/reveal",
                  headers=_bearer(u)).json()["password"] == "hunter2-but-longer"
    assert c.get("/api/vault/sync", headers=_bearer(u)).json()["items"][0]["password"] \
        == "hunter2-but-longer"


def test_a_v2_blob_moved_to_another_row_will_not_open(db):
    u = _user(db)
    a = VaultItem(user_id=u.id, title="a", created_at=ist.now(), updated_at=ist.now())
    b = VaultItem(user_id=u.id, title="b", created_at=ist.now(), updated_at=ist.now())
    db.add_all([a, b])
    db.commit()
    blob = crypto.encrypt_vault("secret", u.id, a.id)
    assert crypto.decrypt_vault(blob, u.id, a.id) == "secret"
    with pytest.raises(Exception):
        crypto.decrypt_vault(blob, u.id, b.id)            # another row
    with pytest.raises(Exception):
        crypto.decrypt_vault(blob, u.id + 1, a.id)        # another owner
    with pytest.raises(Exception):
        crypto.decrypt(blob)                              # unbound read


def test_old_format_items_still_open_and_upgrade_on_save(db):
    from app.routers import vault
    u = _user(db, role="admin")
    legacy = crypto.encrypt("old-password-123")
    assert not legacy.startswith("v2:")
    row = VaultItem(user_id=u.id, title="Old", password_enc=legacy,
                    created_at=ist.now(), updated_at=ist.now())
    db.add(row)
    db.commit()
    c = _client(vault.router)
    assert c.post(f"/api/vault/{row.id}/reveal",
                  headers=_bearer(u)).json()["password"] == "old-password-123"

    c.put(f"/api/vault/{row.id}", headers=_bearer(u), json={"password": "new-one-456"})
    db.expire_all()
    assert db.query(VaultItem).get(row.id).password_enc.startswith("v2:")
    assert c.post(f"/api/vault/{row.id}/reveal",
                  headers=_bearer(u)).json()["password"] == "new-one-456"


def test_personal_export_reads_both_formats():
    from app import userexport
    import secrets
    key = secrets.token_hex(32)
    rows = [{"id": 7, "user_id": 3, "password_enc": crypto.encrypt_vault("p2", 3, 7),
             "notes_enc": None},
            {"id": 8, "user_id": 3, "password_enc": crypto.encrypt("p1"), "notes_enc": None}]
    assert userexport._reencrypt(rows, key) == 0
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    for row, want in zip(rows, ("p2", "p1")):
        raw = base64.b64decode(row["password_enc"])
        assert AESGCM(bytes.fromhex(key)).decrypt(raw[:12], raw[12:], None).decode() == want


# ------------------------------------------------------------ 8. https guard

def _guarded(hsts=None) -> TestClient:
    from app.https_guard import HttpsRedirectMiddleware
    app = FastAPI()

    @app.get("/api/thing")
    def thing():
        return {"ok": True}

    @app.post("/api/thing")
    def post_thing():
        return {"ok": True}

    app.add_middleware(HttpsRedirectMiddleware, hsts=hsts)
    return TestClient(app, base_url="http://safenesthub.in")


@pytest.mark.parametrize("hdr", [{"CF-Visitor": '{"scheme":"http"}'},
                                 {"X-Forwarded-Proto": "http"},
                                 {"X-Forwarded-Proto": "http, https"}])
def test_tunnelled_plain_http_is_redirected(hdr):
    c = _guarded()
    r = c.get("/api/thing?a=1&b=2", headers=hdr, follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"] == "https://safenesthub.in/api/thing?a=1&b=2"
    p = c.post("/api/thing", headers=hdr, follow_redirects=False)
    assert p.status_code == 308


def test_lan_and_loopback_requests_are_never_redirected():
    from app.https_guard import HttpsRedirectMiddleware
    app = FastAPI()

    @app.get("/api/thing")
    def thing():
        return {"ok": True}

    app.add_middleware(HttpsRedirectMiddleware, hsts="max-age=1")
    for base in ("http://192.168.1.20:8080", "http://127.0.0.1:8080", "http://localhost"):
        r = TestClient(app, base_url=base).get("/api/thing", follow_redirects=False)
        assert r.status_code == 200 and r.json() == {"ok": True}, base
        assert "strict-transport-security" not in r.headers


def test_https_through_the_tunnel_gets_hsts_and_no_redirect():
    from app.https_guard import hsts_header_value
    value = hsts_header_value()
    assert value == "max-age=63072000; includeSubDomains; preload"
    c = _guarded(hsts=value)
    r = c.get("/api/thing", headers={"CF-Visitor": '{"scheme":"https"}'},
              follow_redirects=False)
    assert r.status_code == 200
    assert r.headers["strict-transport-security"] == value


def test_a_hostile_host_header_is_not_echoed_into_a_redirect():
    c = _guarded()
    r = c.get("/api/thing", headers={"X-Forwarded-Proto": "http",
                                     "Host": "evil.com/@x"}, follow_redirects=False)
    assert r.status_code == 400
    r = c.get("//evil.com/x", headers={"X-Forwarded-Proto": "http"},
              follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"].startswith("https://safenesthub.in/")
