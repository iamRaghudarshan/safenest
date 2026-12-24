"""A free web address reserved when a licence is approved, and taken up by the
copy on its first start.

  supplier  routers/licences.py reserve_address, storefront.approve_request,
            personal_copy.forget
  copy      carried_address.py
"""
import json
from types import SimpleNamespace

import pytest

from app import carried_address, cftunnel, ist, mailer, models, personal_copy, weburl
from app.config import settings
from app.routers import licences, storefront


# ----------------------------------------------------------------- fixtures
@pytest.fixture
def cf(monkeypatch):
    """A fake Cloudflare: records what was made."""
    monkeypatch.setattr(settings, "cf_api_token", "t" * 40)
    monkeypatch.setattr(settings, "cf_account_id", "acc")
    monkeypatch.setattr(settings, "cf_zone_id", "zone")
    monkeypatch.setattr(settings, "licence_domain", "safenesthub.in")
    state = {"dns": {"app.safenesthub.in"}, "made": []}

    def provision_free(label, tunnel_name, port=8080):
        host = cftunnel.hostname_for(label)
        if host in state["dns"]:
            raise cftunnel.NameTaken(f"{host} is taken. Try another name.")
        state["dns"].add(host)
        state["made"].append((host, tunnel_name, port))
        return {"hostname": host, "url": f"https://{host}",
                "tunnel_id": f"tid-{label}", "token": f"tok-{label}", "name": tunnel_name}

    monkeypatch.setattr(cftunnel, "provision_free", provision_free)
    monkeypatch.setattr(licences, "audit", lambda *a, **k: None)
    return state


def _licence(db, kid="L-RSV1", name="Priya Sharma", email="priya@example.in", **more):
    now = ist.now()
    lic = models.License(key_id=kid, name=name, email=email, role="user",
                         issued_on=ist.today(), token="SIGNED", created_at=now,
                         updated_at=now, **more)
    db.add(lic)
    db.commit()
    return lic


# ------------------------------------------------- supplier: reserving a name
def test_the_first_free_name_is_reserved(db, cf):
    lic = _licence(db)
    first = cftunnel.free_name_candidates(lic.name, lic.email)[0]
    got = licences.reserve_address(db, lic)
    assert got == cftunnel.hostname_for(first)
    db.refresh(lic)
    assert lic.hostname == got
    assert lic.tunnel_id == f"tid-{first}" and lic.tunnel_token == f"tok-{first}"
    # Pointed at the port a new copy starts on, in a tunnel named for the licence.
    assert cf["made"] == [(got, f"safenest-L-RSV1-{first}", 8080)]


def test_a_name_taken_at_cloudflare_is_passed_over(db, cf):
    lic = _licence(db)
    names = cftunnel.free_name_candidates(lic.name, lic.email)
    assert len(names) > 1
    cf["dns"].add(cftunnel.hostname_for(names[0]))
    assert licences.reserve_address(db, lic) == cftunnel.hostname_for(names[1])


def test_a_name_another_licence_holds_is_passed_over(db, cf):
    lic = _licence(db)
    names = cftunnel.free_name_candidates(lic.name, lic.email)
    _licence(db, kid="L-OTHER", hostname=cftunnel.hostname_for(names[0]))
    got = licences.reserve_address(db, lic)
    assert got == cftunnel.hostname_for(names[1])
    assert [m[0] for m in cf["made"]] == [got]


def test_nothing_is_reserved_twice(db, cf):
    lic = _licence(db)
    first = licences.reserve_address(db, lic)
    assert licences.reserve_address(db, lic) == first
    assert len(cf["made"]) == 1


def test_no_cloudflare_set_up_reserves_nothing(db, cf, monkeypatch):
    monkeypatch.setattr(settings, "cf_api_token", "")
    lic = _licence(db)
    assert licences.reserve_address(db, lic) == ""
    assert cf["made"] == [] and not lic.hostname


def test_a_revoked_licence_gets_no_address(db, cf):
    lic = _licence(db, revoked_at=ist.now())
    assert licences.reserve_address(db, lic) == ""
    assert cf["made"] == []


def test_cloudflare_failing_never_raises(db, cf, monkeypatch):
    def boom(label, tunnel_name, port=8080):
        raise cftunnel.CloudflareError("Cloudflare is not answering")

    monkeypatch.setattr(cftunnel, "provision_free", boom)
    lic = _licence(db)
    assert licences.reserve_address(db, lic) == ""
    db.refresh(lic)
    assert not lic.hostname and not lic.tunnel_token


def test_every_name_taken_reserves_nothing(db, cf):
    lic = _licence(db)
    for label in cftunnel.free_name_candidates(lic.name, lic.email):
        cf["dns"].add(cftunnel.hostname_for(label))
    assert licences.reserve_address(db, lic) == ""


# ------------------------------------------------------ supplier: on approval
def _approve(db, monkeypatch, body):
    monkeypatch.setattr(storefront, "_require_publisher", lambda: None)
    monkeypatch.setattr(storefront, "_platforms_for", lambda platform, db: [])
    monkeypatch.setattr(storefront, "audit", lambda *a, **k: None)
    monkeypatch.setattr(storefront, "app_name", lambda db: "SafeNest")
    monkeypatch.setattr(storefront.weburl, "public_url", lambda db: "https://app.example.in/")
    monkeypatch.setattr(mailer, "is_configured", lambda db: False)

    def fake_issue(db, **kw):
        return _licence(db, kid="L-APPR1", name=kw["name"], email=kw["email"]), "SIGNED"

    monkeypatch.setattr(storefront, "issue_and_store", fake_issue)
    req = models.LicenceRequest(name="Priya Sharma", email="priya@example.in",
                                platform="windows", status="pending", created_at=ist.now())
    db.add(req)
    db.commit()
    return storefront.approve_request(req.id, None, body, SimpleNamespace(id=1), db)


def test_approving_reserves_an_address(db, cf, monkeypatch):
    out = _approve(db, monkeypatch, {})
    assert out["reserved_address"].endswith(".safenesthub.in")
    lic = db.query(models.License).filter_by(key_id="L-APPR1").one()
    assert lic.hostname == out["reserved_address"] and lic.tunnel_token


def test_approving_can_skip_the_address(db, cf, monkeypatch):
    out = _approve(db, monkeypatch, {"reserve_address": False})
    assert out["reserved_address"] == ""
    assert cf["made"] == []


def test_approval_goes_through_when_cloudflare_is_down(db, cf, monkeypatch):
    def boom(label, tunnel_name, port=8080):
        raise RuntimeError("no network")

    monkeypatch.setattr(cftunnel, "provision_free", boom)
    out = _approve(db, monkeypatch, {})
    assert out["reserved_address"] == "" and out["token"] == "SIGNED"


# ------------------------------------------------- supplier: kept downloads
def test_forget_drops_the_kept_copies_of_one_licence(tmp_path, monkeypatch):
    monkeypatch.setattr(personal_copy, "_root", lambda: tmp_path)
    mine = tmp_path / personal_copy._safe("L-RSV1")
    other = tmp_path / personal_copy._safe("L-OTHER")
    mine.mkdir()
    other.mkdir()
    (mine / "copy-9.9.zip").write_bytes(b"old")
    (other / "copy-9.9.zip").write_bytes(b"theirs")
    personal_copy._jobs[("L-RSV1", "windows", "9.9")] = "failed earlier"
    personal_copy._jobs[("L-RSV1", "macos", "9.9")] = "building"
    try:
        assert personal_copy.forget("L-RSV1") == 1
        assert not list(mine.iterdir())
        assert (other / "copy-9.9.zip").exists()
        assert ("L-RSV1", "windows", "9.9") not in personal_copy._jobs
        # One being made now is left to finish.
        assert personal_copy._jobs[("L-RSV1", "macos", "9.9")] == "building"
    finally:
        personal_copy._jobs.clear()


def test_forget_with_nothing_kept_is_quiet(tmp_path, monkeypatch):
    monkeypatch.setattr(personal_copy, "_root", lambda: tmp_path)
    assert personal_copy.forget("L-NONE") == 0


# --------------------------------------------------- the copy: reading the file
TOKEN = "eyJhIjoiYWNjIiwidCI6InRpZCIsInMiOiJzZWNyZXQifQ=="


def _carried(folder, **over):
    info = {"hostname": "priya.safenesthub.in", "url": "https://priya.safenesthub.in",
            "tunnel_token": TOKEN, **over}
    (folder / carried_address.FILE).write_text(json.dumps(info), encoding="utf-8")


def test_read_gives_the_address(tmp_path):
    _carried(tmp_path, hostname="Priya.SafeNestHub.in")
    assert carried_address.read(tmp_path) == {
        "hostname": "priya.safenesthub.in", "url": "https://priya.safenesthub.in",
        "tunnel_token": TOKEN}


@pytest.mark.parametrize("over", [
    {"hostname": ""}, {"hostname": "localhost"}, {"hostname": "bad host.in"},
    {"hostname": "evil.in/path"}, {"hostname": "a.in --flag"},
    {"tunnel_token": ""}, {"tunnel_token": "short"}, {"tunnel_token": "has space " * 5},
    {"tunnel_token": "x" * 5000},
])
def test_read_refuses_a_damaged_file(tmp_path, over):
    _carried(tmp_path, **over)
    assert carried_address.read(tmp_path) == {}


def test_read_survives_no_file_and_rubbish(tmp_path):
    assert carried_address.read(tmp_path) == {}
    (tmp_path / carried_address.FILE).write_text("not json", encoding="utf-8")
    assert carried_address.read(tmp_path) == {}
    (tmp_path / carried_address.FILE).write_text("[1, 2]", encoding="utf-8")
    assert carried_address.read(tmp_path) == {}


def test_the_url_in_the_file_is_not_trusted(tmp_path):
    """Only the hostname is read; the url is rebuilt from it."""
    _carried(tmp_path, url="https://somewhere-else.example")
    assert carried_address.read(tmp_path)["url"] == "https://priya.safenesthub.in"


# ---------------------------------------------------- the copy: taking it up
@pytest.fixture
def copy(monkeypatch):
    """A customer's licensed copy, not the supplier's."""
    monkeypatch.setattr(settings, "license_signing_key_hex", "")
    monkeypatch.setattr(settings, "licensed_mode", True)
    monkeypatch.setattr(carried_address, "ist", ist)
    import app.helpers as helpers
    monkeypatch.setattr(helpers, "audit", lambda *a, **k: None)


def test_a_new_copy_takes_up_its_address(db, tmp_path, copy):
    _carried(tmp_path)
    assert carried_address.adopt(db, port=8080, directory=tmp_path) == "priya.safenesthub.in"
    row = weburl._row(db)
    assert row.public_url == "https://priya.safenesthub.in"
    assert row.tunnel_hostname == "priya.safenesthub.in"
    assert row.tunnel_token == TOKEN
    assert (tmp_path / carried_address.MARKER).exists()


def test_it_is_taken_up_only_once(db, tmp_path, copy):
    """Given up later, it must not come back at the next start."""
    _carried(tmp_path)
    assert carried_address.adopt(db, port=8080, directory=tmp_path)
    row = weburl._row(db)
    row.public_url = row.tunnel_hostname = row.tunnel_token = ""
    db.commit()
    assert carried_address.adopt(db, port=8080, directory=tmp_path) == ""
    assert weburl._row(db).public_url == ""


def test_a_copy_with_its_own_address_keeps_it(db, tmp_path, copy):
    row = weburl._row(db)
    row.public_url = "https://photos.example.net"
    db.commit()
    _carried(tmp_path)
    assert carried_address.adopt(db, port=8080, directory=tmp_path) == ""
    assert weburl._row(db).public_url == "https://photos.example.net"
    # And it is not asked again.
    assert (tmp_path / carried_address.MARKER).exists()


def test_a_copy_on_another_port_waits_for_the_welcome_screen(db, tmp_path, copy):
    """The address points at 8080. On 8081 it would open on nothing."""
    _carried(tmp_path)
    assert carried_address.adopt(db, port=8081, directory=tmp_path) == ""
    assert weburl._row(db).public_url == ""
    # No marker: on a later start at 8080 it may still be taken up.
    assert not (tmp_path / carried_address.MARKER).exists()
    assert carried_address.adopt(db, port=8080, directory=tmp_path) == "priya.safenesthub.in"


def test_the_port_comes_from_the_launcher(db, tmp_path, copy, monkeypatch):
    _carried(tmp_path)
    monkeypatch.setenv("PORT", "8085")
    assert carried_address.adopt(db, directory=tmp_path) == ""
    monkeypatch.setenv("PORT", "8080")
    assert carried_address.adopt(db, directory=tmp_path) == "priya.safenesthub.in"


def test_the_supplier_never_takes_one_up(db, tmp_path, copy, monkeypatch):
    monkeypatch.setattr(settings, "license_signing_key_hex", "ab" * 32)
    _carried(tmp_path)
    assert carried_address.adopt(db, port=8080, directory=tmp_path) == ""
    assert weburl._row(db).public_url == ""


def test_an_unlicensed_copy_never_takes_one_up(db, tmp_path, copy, monkeypatch):
    monkeypatch.setattr(settings, "licensed_mode", False)
    _carried(tmp_path)
    assert carried_address.adopt(db, port=8080, directory=tmp_path) == ""


def test_no_file_changes_nothing(db, tmp_path, copy):
    assert carried_address.adopt(db, port=8080, directory=tmp_path) == ""
    assert not (tmp_path / carried_address.MARKER).exists()


def test_startup_never_raises(monkeypatch):
    def boom(db, port=None, directory=None):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(carried_address, "adopt", boom)
    carried_address.adopt_at_startup()      # prints, does not raise


def test_the_launcher_restores_the_file():
    """A records folder chosen elsewhere still gets the carried address."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "packaging" / "runner.py").read_text(encoding="utf-8")
    line = next(l for l in src.splitlines() if l.startswith("_SEED_ESSENTIALS"))
    assert '"hosting.json"' in line and '"licence.key"' in line
