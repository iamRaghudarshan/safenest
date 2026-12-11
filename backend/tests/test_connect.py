"""/api/connect: the phone's "direct on home Wi-Fi" switch.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_connect.py -q
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import ist, lanaccess
from app.config import settings
from app.models import User
from app.routers import connect
from app.security import create_token, hash_password

LAN_PEER = ("192.168.1.20", 50000)


def _client(base_url="http://192.168.1.5:8080", client=LAN_PEER) -> TestClient:
    app = FastAPI()
    app.include_router(connect.router)
    return TestClient(app, base_url=base_url, client=client)


def _user(db) -> User:
    now = ist.now()
    u = User(name="Owner", email="owner@example.com", password_hash=hash_password("pw-pw-pw-pw"),
             role="user", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _nonce() -> tuple[bytes, str]:
    n = os.urandom(32)
    return n, base64.b64encode(n).decode()


@pytest.fixture(autouse=True)
def _fixed_lan(monkeypatch):
    monkeypatch.setattr(lanaccess, "lan_address", lambda: "192.168.1.5")


# --- /addresses -----------------------------------------------------------

def test_addresses_needs_a_session():
    r = _client(base_url="https://app.example.com", client=("203.0.113.9", 1)).get(
        "/api/connect/addresses")
    assert r.status_code == 401


def test_addresses_returns_lan_public_id_and_key(db, monkeypatch):
    u = _user(db)
    monkeypatch.setattr(connect.weburl, "public_url", lambda _db: "https://app.example.com")
    r = _client(base_url="https://app.example.com", client=("127.0.0.1", 1)).get(
        "/api/connect/addresses", headers={"Authorization": f"Bearer {create_token(u)}"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["lan"].startswith("http://192.168.1.5:")
    assert d["public"] == "https://app.example.com"
    assert d["server_id"] == connect.server_id() and len(d["server_id"]) == 32
    assert base64.b64decode(d["lan_key"]) == connect.lan_key()
    assert len(connect.lan_key()) == 32


def test_addresses_name_the_computers_wifi(db, monkeypatch):
    u = _user(db)
    monkeypatch.setattr(lanaccess, "wifi_name", lambda: "Home Net")
    r = _client(client=("127.0.0.1", 1)).get(
        "/api/connect/addresses", headers={"Authorization": f"Bearer {create_token(u)}"})
    assert r.status_code == 200, r.text
    assert r.json()["wifi"] == "Home Net"


def test_wifi_name_reads_ssid_not_bssid_and_only_when_connected():
    out = ("    Name                   : Wi-Fi\n"
           "    State                  : connected\n"
           "    SSID                   : Home Net\n"
           "    BSSID                  : aa:bb:cc:dd:ee:ff\n")
    assert lanaccess.parse_wifi_name(out) == "Home Net"
    assert lanaccess.parse_wifi_name(out.replace(": connected", ": disconnected")) == ""
    assert lanaccess.parse_wifi_name("") == ""


def test_addresses_never_offers_plain_http_as_public(db, monkeypatch):
    u = _user(db)
    monkeypatch.setattr(connect.weburl, "public_url", lambda _db: "http://app.example.com")
    r = _client().get("/api/connect/addresses",
                      headers={"Authorization": f"Bearer {create_token(u)}"})
    assert r.json()["public"] == ""


def test_lan_port_comes_from_the_socket_not_the_host_header(db):
    """Through the tunnel the Host is the domain (port 443); the LAN address
    must name the port uvicorn really listens on."""
    u = _user(db)
    app = FastAPI()
    app.include_router(connect.router)
    c = TestClient(app, base_url="https://app.example.com", client=("127.0.0.1", 1))
    r = c.get("/api/connect/addresses",
              headers={"Authorization": f"Bearer {create_token(u)}"})
    # TestClient reports the server as testserver:443 here; what matters is
    # the value is read from scope["server"], so test the helper directly.
    class Req:
        scope = {"server": ("127.0.0.1", 8080)}
    assert connect._lan_port(Req()) == 8080
    assert r.status_code == 200


def test_id_and_key_are_stable_and_differ_per_install(monkeypatch):
    sid, key = connect.server_id(), connect.lan_key()
    assert connect.server_id() == sid and connect.lan_key() == key
    monkeypatch.setattr(settings, "jwt_secret", settings.jwt_secret + "-another-copy")
    assert connect.server_id() != sid and connect.lan_key() != key


def test_key_is_not_the_signing_secret():
    assert settings.jwt_secret.encode() not in connect.lan_key()
    assert connect.lan_key() != hashlib.sha256(settings.jwt_secret.encode()).digest()


# --- /prove ---------------------------------------------------------------

def test_prove_answers_the_hmac_on_the_lan():
    n, b64 = _nonce()
    r = _client().post("/api/connect/prove", json={"nonce": b64})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["server_id"] == connect.server_id()
    want = hmac.new(connect.lan_key(), n + d["server_id"].encode(), hashlib.sha256).digest()
    assert base64.b64decode(d["mac"]) == want


def test_prove_needs_no_token():
    _, b64 = _nonce()
    assert _client().post("/api/connect/prove", json={"nonce": b64}).status_code == 200


def test_each_nonce_gets_its_own_answer():
    _, a = _nonce()
    _, b = _nonce()
    c = _client()
    assert (c.post("/api/connect/prove", json={"nonce": a}).json()["mac"]
            != c.post("/api/connect/prove", json={"nonce": b}).json()["mac"])


@pytest.mark.parametrize("base,peer,headers", [
    # Through the tunnel: the domain in Host.
    ("https://app.example.com", ("127.0.0.1", 1), {}),
    # Cloudflare headers on a loopback peer = the tunnel, whatever Host says.
    ("http://192.168.1.5:8080", ("127.0.0.1", 1), {"CF-Connecting-IP": "203.0.113.9"}),
    ("http://192.168.1.5:8080", ("127.0.0.1", 1), {"CF-Ray": "abc"}),
    ("http://192.168.1.5:8080", ("127.0.0.1", 1), {"X-Forwarded-Host": "app.example.com"}),
    # A public peer, even with a private Host.
    ("http://192.168.1.5:8080", ("8.8.4.4", 1), {}),
])
def test_prove_refuses_anything_not_straight_from_the_lan(base, peer, headers):
    """Otherwise an impostor on another Wi-Fi could relay the phone's nonce to
    the real server over the internet and pass the check."""
    _, b64 = _nonce()
    r = _client(base_url=base, client=peer).post(
        "/api/connect/prove", json={"nonce": b64}, headers=headers)
    assert r.status_code == 404
    assert "mac" not in r.text


def test_prove_works_from_loopback():
    _, b64 = _nonce()
    r = _client(base_url="http://127.0.0.1:8080", client=("127.0.0.1", 1)).post(
        "/api/connect/prove", json={"nonce": b64})
    assert r.status_code == 200


@pytest.mark.parametrize("body", [
    {}, {"nonce": 5}, {"nonce": "not base64!!"},
    {"nonce": base64.b64encode(b"short").decode()},
    {"nonce": base64.b64encode(os.urandom(64)).decode()},
])
def test_prove_rejects_bad_nonces(body):
    assert _client().post("/api/connect/prove", json=body).status_code == 400


def test_prove_is_rate_limited():
    c = _client()
    codes = []
    for _ in range(35):
        _, b64 = _nonce()
        codes.append(c.post("/api/connect/prove", json={"nonce": b64}).status_code)
    assert codes[:30] == [200] * 30
    assert 429 in codes[30:]
