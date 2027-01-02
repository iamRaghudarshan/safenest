"""A customer's personal download: the released app with their licence inside.

Pins the link (forged, expired, revoked), and builds a real copy from a small
stand-in Windows release to prove the licence actually lands in the archive the
customer receives, which is the whole point of the feature.
"""
import time
import zipfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import bundler, ist, licensing, models, personal_copy
from app.config import settings


# ------------------------------------------------------------------ the link
def test_link_round_trip():
    tok = personal_copy.make_link_token("L-123")
    assert personal_copy.read_link_token(tok) == "L-123"


def test_link_rejects_tampering():
    tok = personal_copy.make_link_token("L-123")
    kid, exp, sig = tok.split(".")
    assert personal_copy.read_link_token(f"L-999.{exp}.{sig}") is None     # other customer
    assert personal_copy.read_link_token(f"{kid}.{int(exp) + 9999}.{sig}") is None  # longer life
    assert personal_copy.read_link_token(f"{kid}.{exp}.{sig[:-2]}AA") is None
    assert personal_copy.read_link_token("") is None
    assert personal_copy.read_link_token("a.b") is None


def test_link_expires():
    tok = personal_copy.make_link_token("L-123", days=30, now=time.time() - 31 * 86400)
    assert personal_copy.read_link_token(tok) is None


def test_a_sign_in_token_is_not_a_download_link(db):
    from app.security import create_token
    u = models.User(name="A", email="a@example.com", password_hash="x", role="admin",
                    status="active", token_version=0, failed_logins=0,
                    created_at=ist.now(), updated_at=ist.now())
    db.add(u); db.commit()
    assert personal_copy.read_link_token(create_token(u)) is None


# ------------------------------------------------------------------ fixtures
@pytest.fixture
def world(tmp_path, monkeypatch, db):
    """A licence, a stand-in Windows release, and the public router on its own."""
    if not settings.license_signing_key_hex:
        pytest.skip("no licence signing key in this environment")
    monkeypatch.setattr(bundler, "PROJECT_ROOT", tmp_path)
    # The zip form, whether or not this computer can make a Setup.exe: these pin
    # what is inside a copy. The Setup.exe has its own tests (test_installer.py).
    monkeypatch.setattr(personal_copy.installer, "available", lambda: False)
    personal_copy._jobs.clear()

    app_dir = tmp_path / "rel-src" / "App"
    (app_dir / "_internal").mkdir(parents=True)
    (app_dir / "App.exe").write_bytes(b"MZ stand-in")
    (app_dir / "_internal" / "lib.txt").write_text("library")
    rel_zip = tmp_path / "releases" / "SafeNest-9.9-windows.zip"
    rel_zip.parent.mkdir(parents=True)
    with zipfile.ZipFile(rel_zip, "w") as z:
        for f in app_dir.rglob("*"):
            z.write(f, f.relative_to(app_dir.parent).as_posix())

    lic_token, _ = licensing.issue(settings.license_signing_key_hex, key_id="L-TEST1",
                                   name="Asha", email="asha@example.com", days=30,
                                   issuer="https://example.test")
    now = ist.now()
    db.add(models.License(key_id="L-TEST1", name="Asha", email="asha@example.com",
                          role="user", issued_on=ist.today(), token=lic_token,
                          created_at=now, updated_at=now))
    db.add(models.Release(version="9.9", notes="", filename=rel_zip.name,
                          path=str(rel_zip), size_bytes=rel_zip.stat().st_size,
                          sha256="x", manifest="x", platform="windows", is_current=1,
                          published_at=now, published_by=None, created_at=now))
    db.commit()

    from app.routers import storefront
    api = FastAPI()
    api.include_router(storefront.public)
    return {"client": TestClient(api), "licence": lic_token}


def _wait(kid, plat, version, secs=120):
    end = time.time() + secs
    while time.time() < end:
        st = personal_copy.status(kid, plat, version)
        if st != "building":
            return st
        time.sleep(0.5)
    return "timeout"


# ------------------------------------------------------------------ end to end
def test_personal_copy_carries_the_licence(world):
    c = world["client"]
    url = f"/api/public/my-copy/{personal_copy.make_link_token('L-TEST1')}/windows"

    first = c.get(url)
    assert first.status_code == 200 and "Preparing your" in first.text   # building page

    assert _wait("L-TEST1", "windows", "9.9") == "ready"
    got = c.get(url)
    assert got.status_code == 200
    assert got.headers["content-type"] == "application/zip"
    assert "for-Windows.zip" in got.headers["content-disposition"]

    out = Path(bundler.PROJECT_ROOT) / "dl.zip"
    out.write_bytes(got.content)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        key = [n for n in names if n.endswith("data/licence.key")]
        assert key, names
        assert z.read(key[0]).decode().strip() == world["licence"]
        # The released program files, not dist-app's.
        assert any(n.endswith("_internal/lib.txt") for n in names)
        assert any(n.endswith(".exe") for n in names)


def test_a_personal_copy_carries_no_key_to_the_customer_s_passwords(world):
    """The copy makes its own vault key and push keys when it first starts
    (test_copy_makes_its_own_keys.py). One made here would be a key this computer,
    and every backup of it, could still hold."""
    c = world["client"]
    url = f"/api/public/my-copy/{personal_copy.make_link_token('L-TEST1')}/windows"
    c.get(url)
    assert _wait("L-TEST1", "windows", "9.9") == "ready"
    got = c.get(url)
    assert got.status_code == 200
    out = Path(bundler.PROJECT_ROOT) / "dl-keys.zip"
    out.write_bytes(got.content)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert not [n for n in names if n.endswith(("carried-secrets.env", "instance.env"))]
        for n in names:
            if "/data/" in f"/{n}":
                body = z.read(n)
                assert b"VAULT_KEY_HEX" not in body and b"VAPID_PRIVATE_KEY" not in body, n
    # The copy kept here for the link holds no key either.
    kept = personal_copy.built_path("L-TEST1", "windows", "9.9")
    with zipfile.ZipFile(kept) as z:
        assert not [n for n in z.namelist() if n.endswith("carried-secrets.env")]


def test_a_copy_of_an_older_release_gets_push_keys_but_never_a_vault_key(world, tmp_path):
    """3.51's launcher cannot make push keys, so they still travel with a copy of
    it; the vault key never does. From 3.52 nothing travels (the test above)."""
    src = Path(bundler.PROJECT_ROOT) / "rel-src" / "App"

    def carried(version: str) -> str | None:
        res = bundler.build_licensed(bundler.WINDOWS, world["licence"], source=src,
                                     out_root=tmp_path / f"out-{version}", version=version)
        with zipfile.ZipFile(res["zip"]) as z:
            hit = [n for n in z.namelist() if n.endswith("data/carried-secrets.env")]
            return z.read(hit[0]).decode() if hit else None

    old = carried("3.51")
    assert old and "VAPID_PUBLIC_KEY=" in old and "VAPID_PRIVATE_KEY=" in old
    assert "VAULT_KEY_HEX" not in old
    assert carried("3.52") is None


def test_forged_or_expired_link_gets_a_page_not_a_file(world):
    c = world["client"]
    r = c.get("/api/public/my-copy/L-TEST1.9999999999.forged/windows")
    assert r.status_code == 200 and "expired" in r.text
    assert personal_copy.status("L-TEST1", "windows", "9.9") == "missing"   # nothing built


def test_revoked_licence_cannot_download(world, db):
    lic = db.query(models.License).filter_by(key_id="L-TEST1").one()
    lic.revoked_at = ist.now(); db.commit()
    r = world["client"].get(
        f"/api/public/my-copy/{personal_copy.make_link_token('L-TEST1')}/windows")
    assert "no longer active" in r.text
    assert personal_copy.status("L-TEST1", "windows", "9.9") == "missing"


def test_unknown_platform_is_refused(world):
    r = world["client"].get(
        f"/api/public/my-copy/{personal_copy.make_link_token('L-TEST1')}/linux")
    assert "expired" in r.text


def test_personal_copy_never_carries_the_web_address(world, db):
    """The licence holds a web address; the download must not.

    The copy asks its supplier for the address on its first start instead
    (reserved_address.py). A file could be installed on two computers, which
    would then both answer on one address, or be used after the name was changed
    or given up.
    """
    lic = db.query(models.License).filter_by(key_id="L-TEST1").one()
    lic.hostname = "asha.example.test"
    lic.tunnel_id = "tid-asha"
    lic.tunnel_token = "connector-token-for-asha-0123456789"
    db.commit()
    c = world["client"]
    url = f"/api/public/my-copy/{personal_copy.make_link_token('L-TEST1')}/windows"
    c.get(url)
    assert _wait("L-TEST1", "windows", "9.9") == "ready"
    out = Path(bundler.PROJECT_ROOT) / "dl-addr.zip"
    out.write_bytes(c.get(url).content)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert not [n for n in names if n.endswith("hosting.json")], names
        # Not under another name either: the connector token is nowhere in it.
        for n in names:
            body = z.read(n)
            assert b"connector-token-for-asha" not in body, n
            assert b"asha.example.test" not in body, n
