"""The welcome screen's three steps: address, phone, spare copy.

Pins what the screen is allowed to say. "Your phone is connected" means the
phone APP is signed in, not a browser on a phone. "Spare copy made" means a
copy that really holds this account's records exists, not a failed one, an
empty one, somebody else's, or a licensed build for a customer. And the
reminder in Profile is for the one person who can do all three, on a copy that
is still being set up.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_welcome.py -q
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import ist, signins, weburl
from app.config import settings
from app.models import AuditLog, User, UserSession
from app.routers import hosting, welcome
from app.security import create_token, hash_password

CHROME_WIN = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
CHROME_PHONE = ("Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36")
PIXEL_APP = "SafeNest/2.0.15 (Android 14; Pixel 7)"
IPHONE_APP = "SafeNest/2.0.15 (iOS 18.1; iPhone 13)"


@pytest.fixture(autouse=True)
def customer_copy(monkeypatch):
    """A copy somebody is setting up: no signing key, no address from .env."""
    monkeypatch.setattr(settings, "license_signing_key_hex", "")
    monkeypatch.setattr(settings, "public_base_url", "")


def _user(db, email="priya@example.com", name="Priya Sharma", role="admin") -> User:
    now = ist.now()
    u = User(name=name, email=email, password_hash=hash_password("pw-pw-pw-pw-pw"),
             role=role, status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


_n = 0


def _signin(db, user, agent, via="password", device=None, ago=timedelta(0),
            revoked=False) -> UserSession:
    global _n
    _n += 1
    at = ist.now() - ago
    row = UserSession(sid=f"sid-{_n}", user_id=user.id, via=via, user_agent=agent,
                      device=device, ip="192.168.1.20", token_ver=0,
                      created_at=at, last_seen_at=at,
                      revoked_at=ist.now() if revoked else None)
    db.add(row)
    db.commit()
    return row


def _copy(db, user, ago=timedelta(0), **meta) -> None:
    base = {"platform": "windows", "with_data": True, "scope": "mine", "state": "done",
            "folder": "C:/SafeNest-export"}
    db.add(AuditLog(user_id=user.id, action="export_bundle", entity="system",
                    meta=json.dumps({**base, **meta}), created_at=ist.now() - ago))
    db.commit()


def _address(db, url="https://priya.safenesthub.in") -> None:
    weburl._row(db).public_url = url
    db.commit()


# ------------------------------------------------------------- a new copy ---
def test_a_new_copy_has_three_things_left(db):
    s = welcome.state(db, _user(db))
    assert s["mine"] is True and s["show"] is True and s["all_done"] is False
    assert s["name"] == "Priya"
    assert s["address"] == {"done": False, "url": "", "host": "",
                            "pending": False, "coming": ""}
    assert s["phone"] == {"done": False, "device": "", "count": 0}
    assert s["spare"] == {"done": False, "at": None, "days": None}


def test_the_screen_is_for_whoever_can_change_the_address(db):
    owner = _user(db)
    member = _user(db, "kid@example.com", "Arjun Sharma", role="user")
    assert hosting.can_manage(owner, db) and not hosting.can_manage(member, db)
    s = welcome.state(db, member)
    assert s["mine"] is False and s["show"] is False
    # Not told about the free address either: only the owner may ask for one.
    assert s["free"] == {"available": False, "domain": ""}


def test_the_publisher_gets_no_reminder(db, monkeypatch):
    monkeypatch.setattr(settings, "license_signing_key_hex", "ab" * 32)
    s = welcome.state(db, _user(db))
    assert s["mine"] is True and s["all_done"] is False
    assert s["show"] is False


def test_the_free_address_is_offered_where_the_copy_can_have_one(db, monkeypatch):
    monkeypatch.setattr(hosting, "free_domain", lambda: "safenesthub.in")
    assert welcome.state(db, _user(db))["free"] == {"available": True, "domain": "safenesthub.in"}


# ---------------------------------------------------------------- address ---
def test_an_address_is_done_once_the_copy_has_one(db):
    u = _user(db)
    _address(db)
    assert welcome.state(db, u)["address"] == {
        "done": True, "url": "https://priya.safenesthub.in", "host": "priya.safenesthub.in",
        "pending": False, "coming": ""}
    _address(db, "")
    assert welcome.state(db, u)["address"]["done"] is False


# ------------------------------------------------------------------ phone ---
def test_a_browser_on_a_phone_is_not_a_connected_phone(db):
    u = _user(db)
    _signin(db, u, CHROME_WIN)
    _signin(db, u, CHROME_PHONE)
    assert welcome.state(db, u)["phone"]["done"] is False


def test_the_phone_app_is_a_connected_phone(db):
    u = _user(db)
    _signin(db, u, CHROME_WIN)
    _signin(db, u, PIXEL_APP, via="qr", device="Android phone")
    assert welcome.state(db, u)["phone"] == {"done": True, "device": "Pixel 7", "count": 1}


def test_an_older_app_that_names_itself_only_at_the_qr_code_counts(db):
    u = _user(db)
    _signin(db, u, "Dart/3.5 (dart:io)", via="qr", device="Priya's phone")
    assert welcome.state(db, u)["phone"] == {"done": True, "device": "Priya's phone", "count": 1}


def test_the_newest_phone_is_the_one_named(db):
    u = _user(db)
    _signin(db, u, PIXEL_APP, ago=timedelta(days=2))
    _signin(db, u, IPHONE_APP, ago=timedelta(minutes=1))
    s = welcome.state(db, u)["phone"]
    assert s["device"] == "iPhone 13" and s["count"] == 2


def test_a_removed_phone_is_not_connected_any_more(db):
    u = _user(db)
    _signin(db, u, PIXEL_APP, revoked=True)
    assert welcome.state(db, u)["phone"]["done"] is False


def test_a_phone_not_seen_for_a_long_time_is_not_connected(db):
    u = _user(db)
    _signin(db, u, PIXEL_APP, ago=timedelta(days=signins.LIVE_DAYS + 1))
    assert welcome.state(db, u)["phone"]["done"] is False


def test_somebody_elses_phone_is_not_mine(db):
    u = _user(db)
    other = _user(db, "kid@example.com", "Arjun Sharma", role="user")
    _signin(db, other, PIXEL_APP)
    assert welcome.state(db, u)["phone"]["done"] is False


# ------------------------------------------------------------- spare copy ---
def test_a_copy_with_the_records_in_it_is_a_spare_copy(db):
    u = _user(db)
    _copy(db, u, ago=timedelta(days=3))
    s = welcome.state(db, u)["spare"]
    assert s["done"] is True and s["days"] == 3 and s["at"]


@pytest.mark.parametrize("meta", [
    {"state": "error", "error": "The disk is full"},     # made nothing
    {"with_data": False},                                # an empty app
    {"scope": "licence"},                                # software for a customer
])
def test_what_is_not_a_spare_copy(db, meta):
    u = _user(db)
    _copy(db, u, **meta)
    assert welcome.state(db, u)["spare"]["done"] is False


def test_somebody_elses_copy_does_not_hold_my_records(db):
    u = _user(db)
    other = _user(db, "kid@example.com", "Arjun Sharma", role="user")
    _copy(db, other)
    assert welcome.state(db, u)["spare"]["done"] is False


def test_the_newest_good_copy_is_the_one_dated(db):
    u = _user(db)
    _copy(db, u, ago=timedelta(days=40))
    _copy(db, u, ago=timedelta(days=1))
    _copy(db, u, state="error")                 # a later one that failed
    assert welcome.state(db, u)["spare"]["days"] == 1


def test_a_damaged_history_row_is_passed_over(db):
    u = _user(db)
    _copy(db, u, ago=timedelta(days=2))
    db.add(AuditLog(user_id=u.id, action="export_bundle", entity="system",
                    meta="{not json", created_at=ist.now()))
    db.add(AuditLog(user_id=u.id, action="export_bundle", entity="system",
                    meta="[1, 2]", created_at=ist.now()))
    db.commit()
    assert welcome.state(db, u)["spare"]["days"] == 2


# ---------------------------------------------------------------- all done ---
def test_all_done_needs_the_phone_and_the_spare_copy(db):
    u = _user(db)
    _address(db)
    assert welcome.state(db, u)["all_done"] is False      # an address alone
    _signin(db, u, PIXEL_APP, via="qr")
    assert welcome.state(db, u)["all_done"] is False
    _copy(db, u)
    s = welcome.state(db, u)
    assert s["all_done"] is True and s["show"] is False


def test_a_phone_on_home_wifi_only_settles_the_address(db):
    """Skipping the address is a choice the screen offers. A phone that is
    connected without one made that choice, so the reminder still goes away."""
    u = _user(db)
    _signin(db, u, PIXEL_APP, via="qr")
    _copy(db, u)
    s = welcome.state(db, u)
    assert s["address"]["done"] is False
    assert s["all_done"] is True and s["show"] is False


# -------------------------------------------------------------- the route ---
def _client() -> TestClient:
    app = FastAPI()
    app.include_router(welcome.router)
    return TestClient(app)


def test_the_route_needs_a_sign_in(db):
    assert _client().get("/api/welcome").status_code in (401, 403)


def test_the_route_answers_for_the_account_asking(db):
    u = _user(db)
    _signin(db, u, PIXEL_APP, via="qr")
    r = _client().get("/api/welcome", headers={"Authorization": f"Bearer {create_token(u)}"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mine"] is True and body["phone"]["device"] == "Pixel 7"
    assert body["platform"] in ("windows", "mac", "")


def test_the_app_serves_the_route():
    """Registered in main.py, not only importable: a router left out of the
    list answers 404 on a customer's computer and nowhere else."""
    from app.main import app
    c = TestClient(app, base_url="http://127.0.0.1:8080")
    assert c.get("/api/welcome").status_code in (401, 403)     # asked to sign in, not 404
    assert c.get("/api/no-such-route").status_code == 404


def test_an_address_on_its_way_is_shown_until_it_lands(db, monkeypatch):
    """The copy is asking its supplier for a kept address (reserved_address.py)."""
    from app import reserved_address
    u = _user(db)
    monkeypatch.setattr(reserved_address, "progress",
                        lambda wait=0.0: {"pending": True, "host": "priya.safenesthub.in"})
    a = welcome.state(db, u)["address"]
    assert a["done"] is False and a["pending"] is True and a["coming"] == "priya.safenesthub.in"
    _address(db)            # landed: done, and no longer "on its way"
    a = welcome.state(db, u)["address"]
    assert a["done"] is True and a["pending"] is False and a["coming"] == ""
