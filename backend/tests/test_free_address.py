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
    # The address shown in the guide's pictures belongs to nobody.
    ("your-name", False), ("yourname", False),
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


def test_an_unclaimed_licence_is_tied_to_the_first_computer_that_asks(db, keys, cf):
    """A personal download has its key inside and never goes through /bind, so
    its licence arrives here unclaimed. It used to be refused, which meant such
    a copy could never have a free address at all."""
    lic, token = _licence(db, keys, bound=None)
    c = _publisher()
    r = c.post("/api/licence/address",
               json={"licence": token, "machine_id": MID, "name": "meera"})
    assert r.status_code == 200, r.text
    db.refresh(lic)
    assert lic.machine_id == MID and lic.activated_at is not None
    # The same download on a second computer: refused, and nothing changes.
    r = c.post("/api/licence/address",
               json={"licence": token, "machine_id": "o" * 64, "name": "meera-two"})
    assert r.status_code == 403
    db.refresh(lic)
    assert lic.machine_id == MID and lic.hostname == "meera.safenesthub.in"
    assert len(cf["made"]) == 1


def test_claim_refuses_a_withdrawn_or_suspended_licence(db, keys, cf):
    lic, token = _licence(db, keys, bound=None)
    c = _publisher()
    body = {"licence": token, "machine_id": MID, "name": "meera"}
    lic.suspended_at = ist.now()
    db.commit()
    assert c.post("/api/licence/address", json=body).status_code == 403
    db.refresh(lic)
    assert not lic.machine_id          # a stopped licence is not tied to anyone
    lic.suspended_at = None
    lic.revoked_at = ist.now()
    db.commit()
    assert c.post("/api/licence/address", json=body).status_code == 403
    db.refresh(lic)
    assert not lic.machine_id and cf["made"] == []


def test_two_computers_asking_at_once_cannot_both_be_tied(db, keys):
    """The tie is one UPDATE with the "still unclaimed" test inside it. Here the
    other computer's write lands after this request read the row and before it
    wrote: the row in hand still says unclaimed."""
    from sqlalchemy import text
    lic, _ = _licence(db, keys, bound=None)
    assert lic.machine_id is None
    db.execute(text("UPDATE licenses SET machine_id = :m WHERE id = :i"),
               {"m": "f" * 64, "i": lic.id})
    assert not lic.machine_id          # stale, as it would be mid-request
    assert licences._bind_first(db, lic, "s" * 64) is False
    assert lic.machine_id == "f" * 64


def test_bind_ties_once_and_knows_the_same_computer(db, keys):
    lic, token = _licence(db, keys, bound=None)
    c = _publisher()
    body = {"key_id": "K1", "machine_id": MID, "licence": token}
    assert c.post("/api/licence/bind", json=body).json() == {"ok": True, "bound": True}
    assert c.post("/api/licence/bind", json=body).json() == {"ok": True, "bound": False}
    assert c.post("/api/licence/bind",
                  json={**body, "machine_id": "o" * 64}).status_code == 409
    db.refresh(lic)
    assert lic.machine_id == MID


# ------------------------------------------- publisher: "what is my address?"
def _mine(c, token, mid=MID, **more):
    return c.post("/api/licence/address/mine",
                  json={"licence": token, "machine_id": mid, **more})


def test_mine_hands_over_the_kept_address_pointed_at_the_real_port(db, keys, cf):
    lic, token = _licence(db, keys, bound=None, hostname="meera.safenesthub.in",
                          tunnel_id="tid-meera", tunnel_token="tok-meera")
    r = _mine(_publisher(), token, port=8093)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "hostname": "meera.safenesthub.in",
                        "url": "https://meera.safenesthub.in",
                        "tunnel_id": "tid-meera", "tunnel_token": "tok-meera"}
    # Repointed, nothing made or removed, and the licence is now this computer's.
    assert cf["ingress"] == [("tid-meera", "meera.safenesthub.in", 8093)]
    assert cf["made"] == [] and cf["gone"] == []
    db.refresh(lic)
    assert lic.machine_id == MID


def test_mine_with_nothing_kept_says_so(db, keys, cf):
    lic, token = _licence(db, keys, bound=None)
    r = _mine(_publisher(), token)
    assert r.status_code == 200 and r.json() == {"ok": True, "hostname": ""}
    assert cf["ingress"] == []
    db.refresh(lic)
    assert lic.machine_id == MID       # still tied: it proved itself


def test_mine_refuses_a_second_computer_and_a_forged_licence(db, keys, cf):
    """The same download installed twice must not put two computers on one
    address: only the first is ever given the connector token."""
    _, token = _licence(db, keys, hostname="meera.safenesthub.in",
                        tunnel_id="tid-meera", tunnel_token="tok-meera")
    c = _publisher()
    for r in (_mine(c, token, mid="o" * 64), _mine(c, token + "x"),
              c.post("/api/licence/address/mine", json={"machine_id": MID})):
        assert r.status_code == 403
        assert "tok-meera" not in r.text
    assert cf["ingress"] == []


def test_mine_refuses_a_stopped_licence(db, keys, cf):
    lic, token = _licence(db, keys, hostname="meera.safenesthub.in",
                          tunnel_id="tid-meera", tunnel_token="tok-meera")
    lic.suspended_at = ist.now()
    db.commit()
    assert _mine(_publisher(), token).status_code == 403
    assert cf["ingress"] == []


def test_mine_fetches_the_token_when_the_row_has_none(db, keys, cf):
    _, token = _licence(db, keys, hostname="meera.safenesthub.in", tunnel_id="tid-meera")
    assert _mine(_publisher(), token).json()["tunnel_token"] == "tok-again"


def test_mine_says_try_later_when_cloudflare_fails(db, keys, cf, monkeypatch):
    _, token = _licence(db, keys, hostname="meera.safenesthub.in",
                        tunnel_id="tid-meera", tunnel_token="tok-meera")

    def boom(tid, host, port):
        raise cftunnel.CloudflareError("Cloudflare is not answering")

    monkeypatch.setattr(cftunnel, "set_ingress", boom)
    r = _mine(_publisher(), token)
    assert r.status_code == 502 and "tok-meera" not in r.text


def test_mine_is_unavailable_without_cloudflare_and_rejects_a_bad_port(db, keys, cf,
                                                                      monkeypatch):
    _, token = _licence(db, keys, hostname="meera.safenesthub.in",
                        tunnel_id="tid-meera", tunnel_token="tok-meera")
    c = _publisher()
    assert _mine(c, token, port=70000).status_code == 422
    assert _mine(c, token, port="eighty").status_code == 200      # falls back to 8080
    assert cf["ingress"][-1] == ("tid-meera", "meera.safenesthub.in", 8080)
    monkeypatch.setattr(settings, "cf_api_token", "")
    assert _mine(c, token).status_code == 503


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


# ---------------------------------------------------------- suggested names
def test_names_are_made_from_the_licence_name():
    got = cftunnel.free_name_candidates("Priya Sharma", "p@example.com")
    assert got[:4] == ["priya", "priyasharma", "priya-home", "priya2"]
    assert len(got) == len(set(got))
    assert all(cftunnel.free_label_problem(n) == "" for n in got)


@pytest.mark.parametrize("name,email,first", [
    ("Dr. Jose Nunez", "", "jose"),                       # a title is not the name
    ("José Núñez", "", "jose"),            # accents folded
    ("प्रिया", "priya.sharma92@gmail.com", "priya"),  # other script: the email
    ("S Raghav", "", "raghav"),                           # an initial is not the first name
])
def test_the_first_name_leads(name, email, first):
    assert cftunnel.free_name_candidates(name, email)[0] == first


def test_a_short_first_name_does_not_double_the_surname():
    got = cftunnel.free_name_candidates("Al Smith", "")
    assert got[:2] == ["smith", "alsmith"] and "smiths" not in got


def test_nothing_to_build_on_gives_no_names():
    assert cftunnel.free_name_candidates("", "") == []
    assert cftunnel.free_name_candidates("नाम", "") == []


def test_reserved_names_are_never_offered():
    got = cftunnel.free_name_candidates("Admin Support", "")
    assert "admin" not in got and "support" not in got
    assert got and all(cftunnel.free_label_problem(n) == "" for n in got)


def test_a_taken_pick_gets_names_built_on_it():
    assert cftunnel.free_name_candidates("Priya Sharma", "", typed="home")[:3] == \
        ["home-priya", "priya-home", "home2"]
    got = cftunnel.free_name_candidates("Priya Sharma", "", typed="priya-home")
    assert "priya-home" not in got
    assert all(len(set(n.split("-"))) == len(n.split("-")) for n in got)   # no priya-home-priya


def test_check_many_returns_only_free_names_in_order(db, keys, cf):
    cf["dns"].add("priya.safenesthub.in")
    _licence(db, keys, hostname="priyasharma.safenesthub.in")
    r = _publisher().post("/api/licence/address/check-many", json={
        "names": ["priya", "app", "priyasharma", "priya-home", "Priya2", "priya-home"]})
    assert r.status_code == 200, r.text
    assert r.json()["free"] == ["priya-home", "priya2"]


def test_check_many_stops_at_four_free_names(db, keys, cf, monkeypatch):
    asked = []
    monkeypatch.setattr(cftunnel, "dns_exists", lambda h: asked.append(h) or False)
    names = [f"name{i}" for i in range(9)]
    r = _publisher().post("/api/licence/address/check-many", json={"names": names})
    assert r.json()["free"] == names[:4]
    assert len(asked) == 4


def test_check_many_keeps_what_it_could_check(db, keys, cf, monkeypatch):
    def flaky(host):
        if host.startswith("bad"):
            raise cftunnel.CloudflareError("timeout")
        return False
    monkeypatch.setattr(cftunnel, "dns_exists", flaky)
    c = _publisher()
    r = c.post("/api/licence/address/check-many", json={"names": ["bad1", "good1", "bad2"]})
    assert r.json()["free"] == ["good1"]
    r = c.post("/api/licence/address/check-many", json={"names": ["bad1", "bad2"]})
    assert r.status_code == 502


def test_check_many_needs_a_list_and_cloudflare(db, keys, cf, monkeypatch):
    c = _publisher()
    assert c.post("/api/licence/address/check-many", json={"names": "priya"}).status_code == 422
    monkeypatch.setattr(settings, "cf_api_token", "")
    assert c.post("/api/licence/address/check-many",
                  json={"names": ["priya"]}).status_code == 503


def test_suggest_needs_a_licensed_copy(db):
    assert _copy(db).get("/api/hosting/free/suggest").status_code == 409


def test_suggest_offers_free_names_made_from_the_licence(db, licensed, monkeypatch):
    monkeypatch.setattr(hosting, "_holder", lambda: ("Priya Sharma", "p@example.com"))
    sent = []

    def ask(method, path, **kw):
        sent.append((method, path, kw.get("json")))
        return {"free": ["priya-home", "priyasharma", "not-asked"]}

    monkeypatch.setattr(hosting, "_ask_supplier", ask)
    c = _copy(db)
    r = c.get("/api/hosting/free/suggest")
    assert r.status_code == 200, r.text
    # In this copy's own order, and nothing it did not ask about.
    assert r.json()["names"] == ["priyasharma", "priya-home"]
    method, path, body = sent[-1]
    assert (method, path) == ("POST", "/api/licence/address/check-many")
    assert body["names"][:2] == ["priya", "priyasharma"]
    c.get("/api/hosting/free/suggest", params={"typed": "home"})
    assert sent[-1][2]["names"][:2] == ["home-priya", "priya-home"]


def test_suggest_with_nothing_to_build_on_asks_nobody(db, licensed, monkeypatch):
    monkeypatch.setattr(hosting, "_holder", lambda: ("", ""))
    assert _copy(db).get("/api/hosting/free/suggest").json() == {"names": []}
    assert licensed["supplier"] == []
