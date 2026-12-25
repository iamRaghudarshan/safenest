"""A free web address reserved when a licence is approved, and asked for by the
copy on its first start.

  supplier  routers/licences.py reserve_address (and its version gate),
            storefront.approve_request
  copy      reserved_address.py
"""
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from app import cfbinary, cftunnel, ist, mailer, models, reserved_address, tunnelrun, weburl
from app.config import settings
from app.routers import hosting, licences, storefront


@pytest.fixture
def offered(db, tmp_path):
    """Desktop releases on offer: {platform: version}. 3.50 everywhere by default."""
    def offer(**versions):
        db.query(models.Release).delete()
        for plat, ver in versions.items():
            f = tmp_path / f"rel-{plat}-{ver}.zip"
            f.write_bytes(b"x")
            db.add(models.Release(version=ver, platform=plat, path=str(f), is_current=1,
                                  filename=f.name, created_at=ist.now()))
        db.commit()
    offer(windows=licences.ASKS_FOR_ADDRESS_FROM, mac=licences.ASKS_FOR_ADDRESS_FROM)
    return offer


# ----------------------------------------------------------------- fixtures
@pytest.fixture
def cf(monkeypatch, offered):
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




# ------------------------------------------- supplier: only for copies that ask
def test_nothing_is_reserved_while_an_older_copy_is_on_offer(db, cf, offered):
    """3.46 copies never ask for their address, and their own name box would
    then call the held name taken."""
    offered(windows="3.50", mac="3.46")
    lic = _licence(db)
    assert licences.reserve_address(db, lic) == ""
    assert cf["made"] == [] and not lic.hostname


def test_nothing_is_reserved_with_no_release_on_offer(db, cf, offered):
    offered()
    assert licences.reserve_address(db, _licence(db)) == ""
    assert cf["made"] == []


@pytest.mark.parametrize("versions", [
    {"windows": "3.50", "mac": "3.50"}, {"windows": "3.51", "mac": "4.0"},
    {"windows": "3.50"}, {"windows": "3.50.1", "mac": "3.100"},
])
def test_reserved_once_every_copy_on_offer_asks(db, cf, offered, versions):
    offered(**versions)
    assert licences.reserve_address(db, _licence(db)).endswith(".safenesthub.in")


def test_a_release_whose_file_is_gone_does_not_count(db, cf, offered, tmp_path):
    offered(windows="3.50", mac="3.46")
    rel = db.query(models.Release).filter_by(platform="mac").one()
    Path(rel.path).unlink()
    assert licences.copies_ask_for_their_address(db) is True


# ------------------------------------------------------- the copy: asking
MID = "m" * 64
TOKEN = "eyJhIjoiYWNjIiwidCI6InRpZCIsInMiOiJzZWNyZXQifQ=="
KEPT = {"ok": True, "hostname": "priya.safenesthub.in", "url": "https://priya.safenesthub.in",
        "tunnel_id": "4f3c2a10-aaaa-bbbb-cccc-0123456789ab", "tunnel_token": TOKEN}


class _Answer:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


@pytest.fixture(autouse=True)
def _reset_asker():
    yield
    t = reserved_address._thread
    if t is not None:
        t.join(5)
    reserved_address._thread = None
    reserved_address._first.update(going=False, since=0.0, host="")
    reserved_address._answered.set()


@pytest.fixture
def copy(monkeypatch, tmp_path):
    """A customer's licensed copy that can prove itself, and a stand-in supplier."""
    monkeypatch.setattr(settings, "license_signing_key_hex", "")
    monkeypatch.setattr(settings, "licensed_mode", True)
    monkeypatch.setattr(settings, "public_base_url", "")
    monkeypatch.delenv("SAFENEST_NO_TUNNEL", raising=False)
    monkeypatch.setenv("PORT", "8093")
    monkeypatch.setattr(hosting, "_licence_ctx", lambda: {
        "licence": "SIGNED", "machine_id": MID, "issuer": "https://app.safenesthub.in"})
    import app.helpers as helpers
    monkeypatch.setattr(helpers, "audit", lambda *a, **k: None)
    state = {"answer": _Answer(200, KEPT), "sent": [], "ensure": 0, "restarts": 0}

    def post(url, json=None, timeout=None):
        state["sent"].append((url, json))
        a = state["answer"]
        if isinstance(a, Exception):
            raise a
        return a

    def ensure():
        state["ensure"] += 1
        if state.get("no_connector"):
            raise cfbinary.ConnectorError("no connector")
        return "cloudflared"

    def restart():
        state["restarts"] += 1

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(cfbinary, "ensure", ensure)
    monkeypatch.setattr(tunnelrun, "restart", restart)
    state["dir"] = tmp_path
    return state


def test_a_new_copy_takes_up_the_kept_address(db, copy):
    assert reserved_address.run_once(copy["dir"]) == reserved_address.TAKEN
    url, sent = copy["sent"][0]
    assert url == "https://app.safenesthub.in/api/licence/address/mine"
    assert sent == {"licence": "SIGNED", "machine_id": MID, "port": 8093}
    row = weburl._row(db)
    db.refresh(row)
    assert row.public_url == "https://priya.safenesthub.in"
    assert row.tunnel_hostname == "priya.safenesthub.in" and row.tunnel_token == TOKEN
    assert row.tunnel_id == KEPT["tunnel_id"]
    assert copy["ensure"] == 1 and copy["restarts"] == 1
    assert reserved_address.asked(copy["dir"])
    # Answered: never asked again, even once the address is given up.
    row.public_url = row.tunnel_hostname = row.tunnel_token = ""
    db.commit()
    assert reserved_address.run_once(copy["dir"]) == reserved_address.SKIP
    assert len(copy["sent"]) == 1


def test_nothing_kept_is_remembered(db, copy):
    copy["answer"] = _Answer(200, {"ok": True, "hostname": ""})
    assert reserved_address.run_once(copy["dir"]) == reserved_address.NONE
    assert reserved_address.asked(copy["dir"]) and copy["ensure"] == 0
    assert weburl._row(db).public_url == ""


@pytest.mark.parametrize("status", [403, 404, 405, 503])
def test_a_refusal_is_not_repeated_but_not_remembered(db, copy, status):
    """Refused today (another computer has the licence) may be fine once the
    supplier moves the licence here, so nothing is written down."""
    copy["answer"] = _Answer(status, {"detail": "no"})
    assert reserved_address.run_once(copy["dir"]) == reserved_address.REFUSED
    assert not reserved_address.asked(copy["dir"]) and weburl._row(db).public_url == ""


@pytest.mark.parametrize("answer", [
    requests.ConnectionError("offline"), _Answer(500, {}), _Answer(502, {}),
    _Answer(200, ValueError("not json")), _Answer(200, [1, 2]),
    _Answer(200, {**KEPT, "hostname": "bad host.in"}),
    _Answer(200, {**KEPT, "hostname": "a.in --flag"}),
    _Answer(200, {**KEPT, "tunnel_token": "short"}),
    _Answer(200, {**KEPT, "tunnel_token": "has space " * 5}),
])
def test_no_usable_answer_is_tried_again_later(db, copy, answer):
    copy["answer"] = answer
    assert reserved_address.run_once(copy["dir"]) == reserved_address.LATER
    assert not reserved_address.asked(copy["dir"])
    assert weburl._row(db).public_url == "" and copy["ensure"] == 0


def test_the_url_and_tunnel_id_are_not_taken_on_trust(db, copy):
    copy["answer"] = _Answer(200, {**KEPT, "url": "https://elsewhere.example",
                                   "tunnel_id": "id with; stuff"})
    assert reserved_address.run_once(copy["dir"]) == reserved_address.TAKEN
    row = weburl._row(db)
    db.refresh(row)
    assert row.public_url == "https://priya.safenesthub.in" and row.tunnel_id == ""


def test_no_connector_saves_nothing_yet(db, copy):
    copy["no_connector"] = True
    assert reserved_address.run_once(copy["dir"]) == reserved_address.LATER
    assert weburl._row(db).public_url == "" and not reserved_address.asked(copy["dir"])


def test_an_address_set_by_hand_meanwhile_stands(db, copy, monkeypatch):
    def ensure():
        row = weburl._row(db)
        row.public_url = "https://photos.example.net"
        db.commit()
        return "cloudflared"

    monkeypatch.setattr(cfbinary, "ensure", ensure)
    assert reserved_address.run_once(copy["dir"]) == reserved_address.SKIP
    row = weburl._row(db)
    db.refresh(row)
    assert row.public_url == "https://photos.example.net" and copy["restarts"] == 0


def test_a_copy_with_its_own_address_never_asks(db, copy):
    row = weburl._row(db)
    row.public_url = "https://photos.example.net"
    db.commit()
    assert reserved_address.run_once(copy["dir"]) == reserved_address.SKIP
    assert copy["sent"] == [] and reserved_address.asked(copy["dir"])


def test_no_licence_installed_yet_asks_nothing(db, copy, monkeypatch):
    from fastapi import HTTPException

    def no_licence():
        raise HTTPException(409, "Activate this copy's licence first.")

    monkeypatch.setattr(hosting, "_licence_ctx", no_licence)
    assert reserved_address.run_once(copy["dir"]) == reserved_address.SKIP
    assert copy["sent"] == [] and not reserved_address.asked(copy["dir"])


@pytest.mark.parametrize("who", ["publisher", "unlicensed"])
def test_the_supplier_and_unlicensed_copies_never_ask(db, copy, monkeypatch, who):
    if who == "publisher":
        monkeypatch.setattr(settings, "license_signing_key_hex", "ab" * 32)
    else:
        monkeypatch.setattr(settings, "licensed_mode", False)
    assert reserved_address.run_once(copy["dir"]) == reserved_address.SKIP
    assert reserved_address.ask_soon(copy["dir"]) is False
    assert copy["sent"] == []


def test_no_answer_is_tried_a_few_more_times(db, copy, monkeypatch):
    outcomes = iter([reserved_address.LATER, reserved_address.LATER, reserved_address.TAKEN])
    monkeypatch.setattr(reserved_address, "run_once", lambda d: next(outcomes))
    waits = []
    reserved_address._run(copy["dir"], sleep=waits.append)
    assert waits == list(reserved_address.RETRY_AFTER[:2])


def test_it_gives_up_until_the_next_start(db, copy, monkeypatch):
    monkeypatch.setattr(reserved_address, "run_once", lambda d: reserved_address.LATER)
    waits = []
    reserved_address._run(copy["dir"], sleep=waits.append)
    assert waits == list(reserved_address.RETRY_AFTER)


def test_a_crash_inside_counts_as_no_answer(db, copy, monkeypatch):
    def boom(d):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(reserved_address, "run_once", boom)
    assert reserved_address._try(copy["dir"]) == reserved_address.LATER


def test_the_screen_is_told_while_the_address_is_on_its_way(db, copy, monkeypatch):
    asked_ev, release_ask = threading.Event(), threading.Event()
    fetching, release_fetch = threading.Event(), threading.Event()
    real_post = requests.post

    def slow_post(url, json=None, timeout=None):
        asked_ev.set()
        release_ask.wait(5)
        return real_post(url, json=json, timeout=timeout)

    def slow_ensure():
        fetching.set()
        release_fetch.wait(5)
        return "cloudflared"

    monkeypatch.setattr(requests, "post", slow_post)
    monkeypatch.setattr(cfbinary, "ensure", slow_ensure)
    assert reserved_address.ask_soon(copy["dir"]) is True
    assert reserved_address.ask_soon(copy["dir"]) is False      # one at a time
    assert asked_ev.wait(5)
    assert reserved_address.progress() == {"pending": True, "host": ""}
    release_ask.set()
    assert fetching.wait(5)
    assert reserved_address.progress(wait=2) == {"pending": True,
                                                 "host": "priya.safenesthub.in"}
    release_fetch.set()
    reserved_address._thread.join(5)
    assert reserved_address.progress() == {"pending": False, "host": ""}
    assert weburl._row(db).public_url == "https://priya.safenesthub.in"


def test_a_test_copy_never_asks(db, copy, monkeypatch):
    """SAFENEST_NO_TUNNEL: asking would tie the licence to the test computer."""
    monkeypatch.setenv("SAFENEST_NO_TUNNEL", "1")
    assert reserved_address.ask_soon(copy["dir"]) is False


def test_starting_never_raises(db, copy, monkeypatch):
    class Boom:
        def __init__(self, *a, **k):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(reserved_address.threading, "Thread", Boom)
    assert reserved_address.ask_soon(copy["dir"]) is False
    assert reserved_address.progress(wait=0.1) == {"pending": False, "host": ""}


def test_the_app_asks_at_start_and_the_launcher_carries_no_address():
    root = Path(__file__).resolve().parents[2]
    main = (root / "backend" / "app" / "main.py").read_text(encoding="utf-8")
    assert "reserved_address.ask_soon()" in main and "carried_address" not in main
    src = (root / "packaging" / "runner.py").read_text(encoding="utf-8")
    line = next(l for l in src.splitlines() if l.startswith("_SEED_ESSENTIALS"))
    assert "hosting.json" not in line and '"licence.key"' in line
