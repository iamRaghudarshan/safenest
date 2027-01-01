"""Updating a Mac copy that carries Apple's seal.

Every other Mac copy is updated from the ordinary archive and re-signed ad hoc
on the customer's Mac. Doing that to a copy Apple signed throws the seal away,
so such a copy says `seal=apple` when it checks, is offered only the archive
Apple signed, and puts it in place untouched.
"""
import hashlib
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import bundler, ist, licensing, mac_signed, models, updates
from app.config import settings
from app.routers import household, releases

SIGNED = b"the app as Apple signed it, stand-in. " * 50
BARE = b"the bare app, for updates"


@pytest.fixture
def supplier(tmp_path, monkeypatch, db):
    priv, pub = licensing.new_keypair()
    monkeypatch.setattr(settings, "license_signing_key_hex", priv)
    monkeypatch.setattr(settings, "license_public_key_hex", pub)
    monkeypatch.setattr(bundler, "PROJECT_ROOT", tmp_path)
    mac_signed._checked.clear()
    releases._SEALED.clear()
    bare = tmp_path / "releases" / "SafeNest-3.51-mac.tar.gz"
    bare.parent.mkdir(parents=True)
    bare.write_bytes(BARE)
    token, _ = updates.sign(priv, version="3.51", size=len(BARE), filename=bare.name,
                            sha256=hashlib.sha256(BARE).hexdigest())
    now = ist.now()
    db.add(models.Release(version="3.51", notes="Better", filename=bare.name, path=str(bare),
                          size_bytes=len(BARE), sha256="x", manifest=token, platform="mac",
                          is_current=1, published_at=now, published_by=None, created_at=now))
    db.add(models.License(key_id="L-MAC1", name="Asha", email="asha@example.com",
                          created_at=now))
    db.commit()
    api = FastAPI()
    api.include_router(releases.public)
    return TestClient(api), tmp_path, pub


def keep(root, version="3.51", body=SIGNED, listed=None):
    folder = root / "releases" / "mac-signed" / version
    folder.mkdir(parents=True, exist_ok=True)
    name = f"SafeNest-{version}-mac-signed.tar.gz"
    (folder / name).write_bytes(body)
    (folder / "SHA256SUMS.txt").write_text(
        f"{listed or hashlib.sha256(body).hexdigest()}  {name}\n", encoding="utf-8")


CHECK = "/api/licence/update/L-MAC1?platform=mac"
FILE = "/api/licence/download/L-MAC1?platform=mac"


def test_an_ordinary_copy_is_offered_what_it_always_was(supplier):
    c, root, _ = supplier
    keep(root)
    r = c.get(CHECK).json()
    assert r["available"] and "seal" not in r and "seal" not in r["url"]
    assert c.get(FILE).content == BARE


def test_a_sealed_copy_is_offered_the_copy_apple_signed(supplier):
    c, root, pub = supplier
    keep(root)
    r = c.get(CHECK + "&seal=apple").json()
    assert r["available"] and r["seal"] == "apple" and r["url"].endswith("&seal=apple")
    manifest = updates.verify(r["manifest"], pub)
    assert manifest["version"] == "3.51"
    assert manifest["sha256"] == hashlib.sha256(SIGNED).hexdigest()
    assert manifest["size"] == len(SIGNED)
    assert manifest["filename"].endswith("-mac-signed.tar.gz")
    assert c.get(FILE + "&seal=apple").content == SIGNED


def test_with_no_signed_copy_a_sealed_copy_waits(supplier):
    c, _, _ = supplier
    r = c.get(CHECK + "&seal=apple").json()
    assert r["available"] is False and "not ready" in r["reason"]
    assert c.get(FILE + "&seal=apple").status_code == 404


def test_a_signed_copy_that_fails_its_check_is_not_offered(supplier):
    c, root, _ = supplier
    keep(root, listed="f" * 64)
    assert c.get(CHECK + "&seal=apple").json()["available"] is False
    assert c.get(FILE + "&seal=apple").status_code == 404


def test_an_unknown_seal_and_windows_get_nothing_sealed(supplier):
    c, root, _ = supplier
    keep(root)
    assert c.get(CHECK + "&seal=other").json()["available"] is False
    assert c.get("/api/licence/update/L-MAC1?platform=windows&seal=apple").json()[
        "available"] is False


def test_a_sealed_copy_refuses_an_offer_that_is_not_sealed(monkeypatch):
    monkeypatch.setattr(updates, "seal", lambda: "apple")
    assert household._offer_params(updates)["seal"] == "apple"
    assert not household._fits_seal({"available": True}, updates)       # an old supplier
    assert household._fits_seal({"available": True, "seal": "apple"}, updates)
    assert household._fits_seal({"available": False}, updates)
    monkeypatch.setattr(updates, "seal", lambda: "")
    assert "seal" not in household._offer_params(updates)
    assert household._fits_seal({"available": True}, updates)


def test_the_sealed_swap_changes_nothing_inside_the_app():
    new, app = Path("/st/unpacked/SafeNest.app"), Path("/Applications/SafeNest.app")
    body = updates._sealed_swap_body(new, app)
    assert "ditto" in body and "codesign --verify --deep --strict" in body
    assert "--force" not in body and "xattr" not in body and "PlistBuddy" not in body
    # A copy whose seal does not hold is taken out and the old one put back.
    bad = body.split("codesign --verify")[1].split("fi\n")[0]
    assert ".old" in bad and "exit 0" in bad


def test_only_a_mac_app_can_be_sealed(monkeypatch, tmp_path):
    updates._SEAL.clear()
    assert updates.apple_sealed(tmp_path / "SafeNest.app") is False     # not a Mac
    monkeypatch.setattr(updates.sys, "platform", "darwin")
    assert updates.apple_sealed(tmp_path / "App") is False              # not a bundle

    class Ran:
        returncode = 0
        stdout = ""
        stderr = "Authority=Developer ID Application: Someone (TEAM)\n"
    monkeypatch.setattr(updates.subprocess, "run", lambda *a, **k: Ran)
    assert updates.apple_sealed(tmp_path / "A.app") is True
    Ran.stderr = "Signature=adhoc\n"
    assert updates.apple_sealed(tmp_path / "B.app") is False
    updates._SEAL.clear()
