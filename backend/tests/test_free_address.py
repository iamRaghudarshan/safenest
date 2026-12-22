"""Free addresses (<name>.safenesthub.in) a licensed copy claims for itself.

Cloudflare is stubbed out here; verify_free_address.py exercises the real
thing end to end (tunnel, DNS, a live request through it, removal).

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_free_address.py -q
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import cfbinary, cftunnel, ist, licensing, tunnelrun, weburl
from app.config import settings
from app.models import License, User
from app.routers import hosting, licences
from app.security import create_token, hash_password

MID = "m" * 64


# ----------------------------------------------------------------- fixtures
@pytest.fixture
def keys(monkeypatch):
    priv, pub = licensing.new_keypair()
    monkeypatch.setattr(settings, "license_signing_key_hex", priv)
    monkeypatch.setattr(settings, "license_public_key_hex", pub)
    return priv, pub


@pytest.fixture
def cf(monkeypatch):
    """A fake Cloudflare: records what was made and removed."""
    monkeypatch.setattr(settings, "cf_api_token", "t" * 40)
    monkeypatch.setattr(settings, "cf_account_id", "acc")
    monkeypatch.setattr(settings, "cf_zone_id", "zone")
    monkeypatch.setattr(settings, "licence_domain", "safenesthub.in")
    state = {"dns": {"app.safenesthub.in"}, "made": [], "gone": [], "ingress": []}

    def provision_free(label, tunnel_name, port=8080):
        host = cftunnel.hostname_for(label)
        if host in state["dns"]:
            raise cftunnel.NameTaken(f"{host} is taken. Try another name.")
        state["dns"].add(host)
        state["made"].append((host, tunnel_name, port))
        return {"hostname": host, "url": f"https://{host}",
                "tunnel_id": f"tid-{label}", "token": f"tok-{label}", "name": tunnel_name}

    def deprovision(hostname, tunnel_id):
        state["dns"].discard(hostname)
        state["gone"].append((hostname, tunnel_id))
        return {}

    monkeypatch.setattr(cftunnel, "provision_free", provision_free)
    monkeypatch.setattr(cftunnel, "deprovision", deprovision)
    monkeypatch.setattr(cftunnel, "dns_exists", lambda h: h in state["dns"])
    monkeypatch.setattr(cftunnel, "set_ingress",
                        lambda tid, h, p: state["ingress"].append((tid, h, p)))
    monkeypatch.setattr(cftunnel, "tunnel_token", lambda tid: "tok-again")
    return state


def _publisher() -> TestClient:
    app = FastAPI()
    app.include_router(licences.public)
    return TestClient(app)


def _licence(db, keys, *, bound=MID, **kw) -> tuple[License, str]:
    token, _ = licensing.issue(keys[0], key_id="K1", name="Meera", email="m@example.com",
                               days=30, issuer="https://app.safenesthub.in")
    now = ist.now()
    lic = License(key_id="K1", name="Meera", email="m@example.com", role="user",
                  issued_on=ist.today(), token=token, machine_id=bound,
                  created_at=now, updated_at=now, **kw)
    db.add(lic)
    db.commit()
    return lic, token


# --------------------------------------------------------------- name rules
@pytest.mark.parametrize("name,ok", [
    ("meera", True), ("meera-home", True), ("m2024", True),
    ("ab", False), ("a" * 31, False), ("-meera", False), ("meera-", False),
    ("me--era", False), ("mee ra", False), ("meera.home", False),
    ("app", False), ("www", False), ("login", False), ("safenest-help", False),
    ("xn--abc", False), ("", False),
])
def test_name_rules(name, ok):
    assert (cftunnel.free_label_problem(name) == "") is ok


# ---------------------------------------------------------- publisher side
def test_check_reports_free_taken_and_reserved(db, keys, cf):
    c = _publisher()
    r = c.get("/api/licence/address/check", params={"name": "meera"}).json()
    assert r["ok"] and r["hostname"] == "meera.safenesthub.in"
    cf["dns"].add("ravi.safenesthub.in")
    assert not c.get("/api/licence/address/check", params={"name": "ravi"}).json()["ok"]
    r = c.get("/api/licence/address/check", params={"name": "app"}).json()
    assert not r["ok"] and "reserved" in r["reason"]


def test_check_says_unavailable_when_cloudflare_is_not_set_up(db, monkeypatch):
    monkeypatch.setattr(settings, "cf_api_token", "")
    assert _publisher().get("/api/licence/address/check",
                            params={"name": "meera"}).status_code == 503


def test_claim_needs_the_signed_licence_and_the_bound_machine(db, keys, cf):
    _, token = _licence(db, keys)
    c = _publisher()
    base = {"name": "meera", "port": 8080}
    # The id alone, a forged licence, or another computer: one refusal for all.
    for body in ({"machine_id": MID}, {"licence": token + "x", "machine_id": MID},
                 {"licence": token, "machine_id": "other"}):
        r = c.post("/api/licence/address", json={**base, **body})
        assert r.status_code == 403
    assert cf["made"] == []


def test_claim_refuses_an_unbound_or_withdrawn_licence(db, keys, cf):
    lic, token = _licence(db, keys, bound=None)
    c = _publisher()
    body = {"licence": token, "machine_id": MID, "name": "meera"}
    assert c.post("/api/licence/address", json=body).status_code == 403
    lic.machine_id = MID
    lic.revoked_at = ist.now()
    db.commit()
    assert c.post("/api/licence/address", json=body).status_code == 403


def test_claim_makes_the_address_and_returns_the_connector_token(db, keys, cf):
    lic, token = _licence(db, keys)
    r = _publisher().post("/api/licence/address", json={
        "licence": token, "machine_id": MID, "name": "Meera", "port": 8123})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["hostname"] == "meera.safenesthub.in"
    assert got["tunnel_token"] == "tok-meera"
    assert cf["made"] == [("meera.safenesthub.in", "safenest-K1-meera", 8123)]
    db.refresh(lic)
    assert lic.hostname == "meera.safenesthub.in" and lic.tunnel_id == "tid-meera"


def test_claim_cannot_take_a_name_that_already_exists(db, keys, cf):
    _, token = _licence(db, keys)
    cf["dns"].add("ravi.safenesthub.in")
    r = _publisher().post("/api/licence/address", json={
        "licence": token, "machine_id": MID, "name": "ravi"})
    assert r.status_code == 409


def test_same_name_again_repoints_instead_of_creating(db, keys, cf):
    _licence(db, keys, hostname="meera.safenesthub.in", tunnel_id="tid-meera",
             tunnel_token="tok-meera")
    token = db.query(License).first().token
    r = _publisher().post("/api/licence/address", json={
        "licence": token, "machine_id": MID, "name": "meera", "port": 9000})
    assert r.status_code == 200
    assert cf["made"] == [] and cf["gone"] == []
    assert cf["ingress"] == [("tid-meera", "meera.safenesthub.in", 9000)]


def test_rename_makes_the_new_one_before_removing_the_old(db, keys, cf):
    lic, token = _licence(db, keys, hostname="meera.safenesthub.in",
                          tunnel_id="tid-meera", tunnel_token="tok-meera")
    cf["dns"].add("meera.safenesthub.in")
    r = _publisher().post("/api/licence/address", json={
        "licence": token, "machine_id": MID, "name": "meera-home"})
    assert r.status_code == 200
    assert cf["made"][0][0] == "meera-home.safenesthub.in"
    assert cf["gone"] == [("meera.safenesthub.in", "tid-meera")]
    db.refresh(lic)
    assert lic.hostname == "meera-home.safenesthub.in"


def test_a_failed_rename_keeps_the_working_address(db, keys, cf):
    lic, token = _licence(db, keys, hostname="meera.safenesthub.in",
                          tunnel_id="tid-meera", tunnel_token="tok-meera")
    cf["dns"].update({"meera.safenesthub.in", "ravi.safenesthub.in"})
    r = _publisher().post("/api/licence/address", json={
        "licence": token, "machine_id": MID, "name": "ravi"})
    assert r.status_code == 409
    assert cf["gone"] == []
    db.refresh(lic)
    assert lic.hostname == "meera.safenesthub.in"


def test_release_removes_it(db, keys, cf):
    lic, token = _licence(db, keys, hostname="meera.safenesthub.in",
                          tunnel_id="tid-meera", tunnel_token="tok-meera")
    r = _publisher().post("/api/licence/address/release",
                          json={"licence": token, "machine_id": MID})
    assert r.status_code == 200
    assert cf["gone"] == [("meera.safenesthub.in", "tid-meera")]
    db.refresh(lic)
    assert lic.hostname is None and lic.tunnel_token is None


# ----------------------------------------------------------- customer side
def _owner(db) -> User:
    now = ist.now()
    u = User(name="Meera", email="m@example.com", password_hash=hash_password("pw-pw-pw-pw"),
             role="admin", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _copy(db) -> TestClient:
    app = FastAPI()
    app.include_router(hosting.router)
    c = TestClient(app, base_url="http://127.0.0.1:8080")
    c.headers["Authorization"] = f"Bearer {create_token(_owner(db))}"
    return c


def test_an_unlicensed_server_is_told_to_use_its_own_domain(db):
    r = _copy(db).get("/api/hosting/free/check", params={"name": "meera"})
    assert r.status_code == 409


@pytest.fixture
def licensed(monkeypatch):
    monkeypatch.setattr(settings, "licensed_mode", True)
    ctx = {"licence": "LIC", "machine_id": MID, "issuer": "https://app.safenesthub.in"}
    monkeypatch.setattr(hosting, "_licence_ctx", lambda: dict(ctx))
    calls = {"supplier": [], "restarts": 0, "ensure": 0}

    def ask(method, path, **kw):
        calls["supplier"].append((method, path, kw.get("json")))
        if path == "/api/licence/address":
            n = kw["json"]["name"]
            return {"ok": True, "hostname": f"{n}.safenesthub.in",
                    "url": f"https://{n}.safenesthub.in",
                    "tunnel_id": f"tid-{n}", "tunnel_token": f"tok-{n}"}
        return {"ok": True}

    def ensure():
        calls["ensure"] += 1
        return "cloudflared"

    def restart():
        calls["restarts"] += 1

    monkeypatch.setattr(hosting, "_ask_supplier", ask)
    monkeypatch.setattr(cfbinary, "ensure", ensure)
    monkeypatch.setattr(tunnelrun, "restart", restart)
    monkeypatch.setattr(hosting, "_wait_public_dns", lambda host: True)
    return calls


def test_claiming_stores_the_tunnel_and_starts_the_connector(db, licensed):
    c = _copy(db)
    assert c.get("/api/hosting/free").json()["available"] is True
    r = c.post("/api/hosting/free", json={"name": "meera"})
    assert r.status_code == 200, r.text
    assert licensed["ensure"] == 1 and licensed["restarts"] == 1
    sent = licensed["supplier"][-1][2]
    assert sent["licence"] == "LIC" and sent["machine_id"] == MID and sent["port"] == 8080
    row = weburl._row(db)
    db.refresh(row)
    assert row.public_url == "https://meera.safenesthub.in"
    assert row.tunnel_token == "tok-meera"
    assert r.json()["dns_ready"] is True
    info = c.get("/api/hosting/free").json()
    assert info["active"] and info["hostname"] == "meera.safenesthub.in"


def test_no_connector_means_nothing_is_claimed(db, licensed, monkeypatch):
    def fail():
        raise cfbinary.ConnectorError("no connector")
    monkeypatch.setattr(cfbinary, "ensure", fail)
    r = _copy(db).post("/api/hosting/free", json={"name": "meera"})
    assert r.status_code == 422
    assert licensed["supplier"] == []


def test_turning_it_off_gives_the_name_back(db, licensed):
    c = _copy(db)
    c.post("/api/hosting/free", json={"name": "meera"})
    r = c.delete("/api/hosting/free")
    assert r.status_code == 200
    assert licensed["supplier"][-1][1] == "/api/licence/address/release"
    row = weburl._row(db)
    db.refresh(row)
    assert not row.public_url and not row.tunnel_token
    assert c.delete("/api/hosting/free").status_code == 409


# --------------------------------------------------------------- connector
def test_connector_file_per_computer():
    assert cfbinary.asset_name("Windows", "AMD64") == "cloudflared-windows-amd64.exe"
    assert cfbinary.asset_name("Darwin", "arm64") == "cloudflared-darwin-arm64.tgz"
    assert cfbinary.asset_name("Darwin", "x86_64") == "cloudflared-darwin-amd64.tgz"
    assert cfbinary.asset_name("Linux", "x86_64") == ""


@pytest.mark.skipif(sys.platform != "win32", reason="Authenticode is Windows")
def test_a_file_signed_by_someone_else_is_refused():
    # python.exe is validly signed -- by the Python Software Foundation.
    assert not cfbinary.signed_by_cloudflare(Path(sys.executable).resolve())


def test_an_unsigned_file_is_refused(tmp_path):
    f = tmp_path / "cloudflared.exe"
    f.write_bytes(b"MZ not really")
    assert not cfbinary.signed_by_cloudflare(f)
