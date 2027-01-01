"""The Mac copy signed by Apple, as the public download hands it out.

One signed disk image serves every customer, and it has an address of its own:
`?platform=mac&format=dmg`. The address without `format` keeps answering with
the unsigned tar.gz, because two things depend on exactly that: the Terminal
installer (/install-mac.sh unpacks a tar) and the signing job, which fetches the
original from that address and refuses a file with any other hash.
"""
import hashlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import bundler, ist, mac_signed, models
from app.routers import storefront

DMG = b"a signed disk image, stand-in. " * 64
TAR = b"the unsigned installer tar, stand-in"
MAC = "/api/public/download?platform=mac"


@pytest.fixture
def site(tmp_path, monkeypatch, db):
    """A published Mac release 3.50 and the public router on its own."""
    monkeypatch.setattr(bundler, "PROJECT_ROOT", tmp_path)
    mac_signed._checked.clear()
    bare = tmp_path / "releases" / "SafeNest-3.50-mac.tar.gz"
    bare.parent.mkdir(parents=True)
    bare.write_bytes(b"the bare app, for updates")
    (tmp_path / "releases" / "SafeNest-3.50-mac-installer.tar.gz").write_bytes(TAR)
    now = ist.now()
    db.add(models.Release(version="3.50", notes="", filename=bare.name, path=str(bare),
                          size_bytes=bare.stat().st_size, sha256="x", manifest="x",
                          platform="mac", is_current=1, published_at=now,
                          published_by=None, created_at=now))
    db.commit()
    api = FastAPI()
    api.include_router(storefront.public)
    return TestClient(api), tmp_path


def keep_signed(root, version="3.50", body=DMG, listed=None, sums=True):
    """What fetch_mac_signed.py leaves behind for a version."""
    folder = root / "releases" / "mac-signed" / version
    folder.mkdir(parents=True, exist_ok=True)
    name = f"SafeNest-{version}-mac-signed.dmg"
    (folder / name).write_bytes(body)
    if sums:
        digest = listed or hashlib.sha256(body).hexdigest()
        (folder / "SHA256SUMS.txt").write_text(
            f"{digest}  {name}\n{'0' * 64}  SafeNest-{version}-mac-signed.tar.gz\n",
            encoding="utf-8")
    return folder / name


def test_without_a_signed_copy_there_is_no_disk_image(site):
    c, _ = site
    r = c.get(MAC + "&format=dmg")
    assert r.status_code == 404
    assert "signed Mac copy" in r.json()["detail"]
    # ...and the download there has always been is untouched.
    r = c.get(MAC)
    assert r.status_code == 200 and r.content == TAR


def test_the_signed_disk_image_is_served_under_a_plain_name(site):
    c, root = site
    keep_signed(root)
    r = c.get(MAC + "&format=dmg")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/x-apple-diskimage"
    assert 'filename="SafeNest-3.50.dmg"' in r.headers["content-disposition"]
    assert r.content == DMG
    # A download manager asks with HEAD first.
    h = c.head(MAC + "&format=dmg")
    assert h.status_code == 200 and int(h.headers["content-length"]) == len(DMG)


def test_the_plain_address_still_gives_the_unsigned_tar(site):
    # /install-mac.sh unpacks what this address returns with `tar`, and the
    # signing job checks its sha256 before signing. A disk image here would
    # break both, silently for the customer and loudly for the job.
    c, root = site
    keep_signed(root)
    r = c.get(MAC)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/gzip"
    assert "SafeNest-3.50-mac-installer.tar.gz" in r.headers["content-disposition"]
    assert r.content == TAR


def test_a_file_that_is_not_the_one_the_job_made_is_not_served(site):
    c, root = site
    keep_signed(root, listed="ab" * 32)             # the list names another hash
    assert c.get(MAC + "&format=dmg").status_code == 404


def test_a_file_with_no_hash_list_beside_it_is_not_served(site):
    c, root = site
    keep_signed(root, sums=False)
    assert c.get(MAC + "&format=dmg").status_code == 404


def test_a_signed_copy_of_another_version_is_not_offered(site):
    # 3.49 was signed; 3.50 is what is on offer. Nobody is handed the older one.
    c, root = site
    keep_signed(root, version="3.49")
    assert c.get(MAC + "&format=dmg").status_code == 404
    assert mac_signed.disk_image("3.49") is not None


def test_the_answer_follows_the_file(site):
    # The hash is worked out once and remembered. It must not be remembered
    # past the file changing, in either direction.
    c, root = site
    image = keep_signed(root)
    assert c.get(MAC + "&format=dmg").status_code == 200
    image.write_bytes(DMG + b"and something nobody checked")
    assert c.get(MAC + "&format=dmg").status_code == 404
    # A different length on purpose: two writes can land on the same clock tick.
    keep_signed(root, body=DMG + b"a newer copy, longer, and listed properly")
    assert c.get(MAC + "&format=dmg").status_code == 200


def test_only_the_mac_has_a_disk_image(site):
    c, root = site
    keep_signed(root)
    for query in ("platform=windows&format=dmg", "format=dmg",
                  "platform=android&format=dmg", "platform=mac&format=zip",
                  "platform=mac&format=../../x"):
        r = c.get("/api/public/download?" + query)
        assert r.status_code == 404, query


def test_meta_says_whether_there_is_one(site):
    c, root = site
    mac = c.get("/api/public/download/meta").json()["platforms"]["mac"]
    assert mac["available"] and mac["version"] == "3.50" and "dmg" not in mac
    keep_signed(root)
    mac = c.get("/api/public/download/meta").json()["platforms"]["mac"]
    assert mac["dmg"] == {"size_bytes": len(DMG)}


def test_only_something_shaped_like_a_version_names_a_folder(site):
    _, root = site
    keep_signed(root)
    assert mac_signed.disk_image("3.50") is not None
    assert mac_signed.disk_image(" 3.50 ") is not None
    for bad in ("", "..", "../3.50", "3.50/..", "3.50\\x", "v3.50", "*", None):
        assert mac_signed.disk_image(bad) is None, bad
