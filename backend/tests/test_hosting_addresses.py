"""/api/hosting/addresses: the web sign-in page's connection strip.

The Wi-Fi address is private. It goes to a browser already on the LAN, or to
someone signed in (who sees it in Profile anyway) -- never to a stranger who
reached the computer through the tunnel.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_hosting_addresses.py -q
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import ist, lanaccess
from app.models import User
from app.routers import hosting
from app.security import create_token, hash_password

URL = "/api/hosting/addresses"


def _client(base_url: str) -> TestClient:
    app = FastAPI()
    app.include_router(hosting.router)
    return TestClient(app, base_url=base_url, client=("203.0.113.9", 1))


def _user(db, status="active") -> User:
    now = ist.now()
    u = User(name="Owner", email="owner@example.com", password_hash=hash_password("pw-pw-pw-pw"),
             role="user", status=status, token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


@pytest.fixture(autouse=True)
def _fixed(monkeypatch):
    monkeypatch.setattr(lanaccess, "lan_address", lambda: "192.168.1.5")
    monkeypatch.setattr(lanaccess, "wifi_name", lambda: "Home Net")
    monkeypatch.setattr(hosting.weburl, "public_url", lambda _db: "https://app.example.com")


def test_on_the_lan_the_browser_gets_the_wifi_address(db):
    d = _client("http://192.168.1.5:8080").get(URL).json()
    assert d["current"] == "lan"
    assert d["lan"] == "http://192.168.1.5:8080"
    assert d["wifi"] == "Home Net"
    assert d["public"] == "https://app.example.com"


def test_a_stranger_on_the_internet_learns_nothing_private(db):
    d = _client("https://app.example.com").get(URL).json()
    assert d["current"] == "internet"
    assert d["lan"] == "" and d["wifi"] == ""
    assert d["public"] == "https://app.example.com"


def test_signed_in_on_the_internet_gets_the_wifi_address(db):
    u = _user(db)
    # What cloudflared does: connect to the local socket, Host = the domain.
    d = _client("http://127.0.0.1:8080").get(
        URL, headers={"Host": "app.example.com",
                      "Authorization": f"Bearer {create_token(u)}"}).json()
    assert d["current"] == "internet"
    # The computer's own port, not the domain's.
    assert d["lan"] == "http://192.168.1.5:8080"
    assert d["wifi"] == "Home Net"


@pytest.mark.parametrize("header", ["Bearer nonsense", "Basic abc", ""])
def test_a_bad_token_is_a_stranger_not_an_error(db, header):
    r = _client("https://app.example.com").get(URL, headers={"Authorization": header})
    assert r.status_code == 200
    assert r.json()["lan"] == ""


def test_a_suspended_account_is_a_stranger(db):
    u = _user(db, status="suspended")
    d = _client("https://app.example.com").get(
        URL, headers={"Authorization": f"Bearer {create_token(u)}"}).json()
    assert d["lan"] == ""
