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

# ---------------------------------------------------------------- the customer's own link
KEY = "eyJrIjoiTC1NQUMxIn0.c2lnbmF0dXJlLXN0YW5kLWlu"


@pytest.fixture
def mine(site, db, monkeypatch):
    """A customer with a licence, and what their Mac link answers."""
    from app import onboarding, personal_copy
    c, root = site
    db.add(models.License(key_id="L-MAC1", name="Asha", email="asha@example.com",
                          token=KEY, created_at=ist.now()))
    db.commit()
    asked = []
    monkeypatch.setattr(personal_copy, "ensure",
                        lambda kid, platform, version: asked.append(platform) or "building")
    link = f"/api/public/my-copy/{personal_copy.make_link_token('L-MAC1')}/mac"
    return c, root, link, asked, onboarding


def test_with_no_signed_copy_the_mac_link_is_as_before(mine):
    c, _, link, asked, _ = mine
    r = c.get(link)
    assert "already inside" in r.text and asked == ["mac"]
    assert KEY not in r.text


def test_the_mac_link_shows_the_key_and_the_signed_download(mine):
    c, root, link, asked, _ = mine
    keep_signed(root)
    r = c.get(link)
    assert r.status_code == 200 and asked == []
    assert KEY in r.text and "Copy key" in r.text and "Signed by Apple" in r.text
    assert "?file=dmg" in r.text and 'src="/copy-key.js?v=1"' in r.text
    assert "<script>" not in r.text                 # the CSP allows no inline script
    r = c.get(link + "?file=dmg")
    assert r.content == DMG
    assert r.headers["content-type"] == "application/x-apple-diskimage"
    assert "SafeNest-3.50.dmg" in r.headers["content-disposition"]


def test_the_copy_with_the_licence_inside_can_still_be_asked_for(mine):
    c, root, link, asked, _ = mine
    keep_signed(root)
    r = c.get(link + "?file=inside")
    assert asked == ["mac"] and KEY not in r.text


def test_a_signed_copy_that_fails_its_check_is_not_given(mine):
    c, root, link, asked, _ = mine
    keep_signed(root, listed="f" * 64)
    assert KEY not in c.get(link).text and asked == ["mac"]


def test_a_licence_with_no_stored_key_gets_the_copy_with_it_inside(mine, db):
    c, root, link, asked, _ = mine
    keep_signed(root)
    db.query(models.License).filter_by(key_id="L-MAC1").update({"token": None})
    db.commit()
    c.get(link)
    assert asked == ["mac"]


def test_the_windows_link_is_untouched_by_a_signed_mac_copy(mine):
    c, root, link, asked, _ = mine
    keep_signed(root)
    r = c.get(link[:-3] + "windows")
    assert KEY not in r.text


def test_a_revoked_licence_gets_neither_the_page_nor_the_file(mine, db):
    c, root, link, _, _ = mine
    keep_signed(root)
    db.query(models.License).filter_by(key_id="L-MAC1").update({"revoked_at": ist.now()})
    db.commit()
    assert KEY not in c.get(link).text
    assert c.get(link + "?file=dmg").content != DMG


def test_the_emails_say_paste_once_only_for_a_signed_mac(mine, db):
    _, root, _, _, onboarding = mine
    links = {"mac": "https://x/api/public/my-copy/t/mac"}
    _, text, html = onboarding.ready_email(db, name="Asha", links=links)
    assert "no key to type" in text and "paste" not in text.lower()
    keep_signed(root)
    _, text, html = onboarding.ready_email(db, name="Asha", links=links)
    assert "no key to type" not in text and "no key to type" not in html
    assert "paste your licence key" in text.lower() and "Applications" in html
    # Windows first: nothing changes.
    _, text, _ = onboarding.ready_email(
        db, name="Asha", links={"windows": "https://x/w", "mac": "https://x/m"})
    assert "no key to type" in text


def test_the_first_email_to_a_mac_request(mine, db):
    _, root, _, _, onboarding = mine
    req = models.LicenceRequest(name="Asha", email="asha@example.com", platform="mac")
    assert "no key to paste" in onboarding.request_received(db, req)[1]
    keep_signed(root)
    assert "paste once" in onboarding.request_received(db, req)[1]
    req.platform = "windows"
    assert "no key to paste" in onboarding.request_received(db, req)[1]

def test_the_activate_button_comes_with_the_version_that_understands_it(tmp_path):
    image = tmp_path / "x.dmg"
    image.write_bytes(b"x")
    old = storefront._mac_signed_page("SafeNest", "t", KEY, image, "3.50").body.decode()
    assert "Paste your key" in old and "127.0.0.1" not in old
    new = storefront._mac_signed_page("SafeNest", "t", "a+b/c=.d", image, "3.51").body.decode()
    assert 'href="http://127.0.0.1:8080/#licence=a%2Bb%2Fc%3D.d"' in new
    assert "Copy key" in new and "a+b/c=.d" in new       # the key to paste stays
    assert storefront._takes_a_handed_key("4.0") and not storefront._takes_a_handed_key("x")
